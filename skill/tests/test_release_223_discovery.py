"""Historical bibliography years and dependency-free CLI mode dispatch."""
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import env_loader
import research_records as R


BOOTSTRAP = '''import json, os, runpy, socket, sys
from pathlib import Path
def deny(*args, **kwargs): raise AssertionError('Unexpected offline network')
socket.getaddrinfo=deny
socket.create_connection=deny
socket.socket.connect=deny
socket.socket.connect_ex=deny
if os.environ.get('IPSE_TEST_RESPONSE'):
 import requests
 def send(self, request, **kwargs):
  expected=json.loads(os.environ['IPSE_TEST_RESPONSE'])
  assert request.url.startswith(expected['endpoint']), request.url
  assert '1899' in request.url, request.url
  response=requests.Response()
  response.status_code=200
  response.url=request.url
  response.request=request
  response._content=json.dumps(expected['body']).encode()
  response._content_consumed=True
  response.headers['Content-Type']='application/json'
  return response
 requests.sessions.Session.send=send
sys.argv=sys.argv[1:]
sys.path.insert(0,str(Path(sys.argv[0]).parent))
try: runpy.run_path(sys.argv[0], run_name='__main__')
finally:
 if os.environ.get('IPSE_TEST_STDLIB_ONLY'):
  assert 'requests' not in sys.modules, 'Offline CLI imported third-party requests'
'''


class Discovery223(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, USERPROFILE=str(self.root), HOME=str(self.root),
                        PYTHONDONTWRITEBYTECODE='1', IPSE_ORIGIN_COOLDOWNS='{}')
        self.env.pop('PYTHONPATH', None)
        self.env.pop('IPSE_TEST_RESPONSE', None)
        self.env.pop('IPSE_TEST_STDLIB_ONLY', None)
        for key in env_loader.CONFIG_KEYS:
            self.env.pop(key, None)
        self.config = env_loader.config_path(home=self.root)

    def cli(self, script, arguments, response=None, stdlib=False):
        env = dict(self.env)
        if response is not None:
            env['IPSE_TEST_RESPONSE'] = json.dumps(response)
        if stdlib:
            env['IPSE_TEST_STDLIB_ONLY'] = '1'
        command = [sys.executable, *(['-S'] if stdlib else []), '-X', 'utf8', '-c', BOOTSTRAP,
                   str(SCRIPTS / script), *arguments]
        return subprocess.run(command, cwd=self.root, env=env, capture_output=True,
                              text=True, encoding='utf-8', timeout=20)

    def historical_cli(self, provider):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text('', encoding='utf-8')
        if provider == 'crossref':
            body = {'status': 'ok', 'message': {'total-results': 1, 'items': [{
                'DOI': '10.1234/historical', 'title': ['Historical studies of molecular motion'],
                'author': [{'given': 'Alice', 'family': 'Smith'}],
                'published': {'date-parts': [[1899, 6, 1]]}}]}}
        else:
            body = {'meta': {'count': 1}, 'results': [{
                'id': 'https://openalex.org/W1234', 'doi': 'https://doi.org/10.1234/historical',
                'title': 'Historical studies of molecular motion', 'publication_year': 1899,
                'authorships': [{'author': {'display_name': 'Alice Smith'}}]}]}
        result = self.cli(provider + '_search.py', ['-q', 'molecular motion', '--year', '1899',
            '--manifest', 'run.json', '--output-dir', 'out', '--export', 'json', 'jsonl', 'csv', 'bibtex', 'ris'],
            {'endpoint': 'https://api.' + provider + '.org/works', 'body': body})
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads((self.root / 'run.json').read_text(encoding='utf-8'))
        row = report['records'][0]
        self.assertEqual(row['year'], 1899)
        self.assertEqual(row['sources'][0]['record']['year'], 1899)
        self.assertEqual(self.config.read_bytes(), b'')
        files = list((self.root / 'out').glob('catalog-*'))
        self.assertEqual(len(files), 5)
        for path in files:
            text = path.read_text(encoding='utf-8')
            if path.suffix in {'.json', '.jsonl'}:
                parsed = json.loads(text)
                self.assertEqual((parsed[0] if isinstance(parsed, list) else parsed)['year'], 1899)
            elif path.suffix == '.csv':
                self.assertEqual(next(csv.DictReader(io.StringIO(text)))['year'], '1899')
            elif path.suffix == '.bib':
                self.assertIn('year = {1899}', text)
            else:
                self.assertIn('PY  - 1899', text)

    def test_crossref_historical_year_survives_original_cli_and_all_exports(self):
        self.historical_cli('crossref')

    def test_openalex_historical_year_survives_original_cli_and_all_exports(self):
        self.historical_cli('openalex')

    def test_four_digit_year_boundaries_and_existing_date_inputs(self):
        with patch.dict(os.environ, {key: '' for key in env_loader.CONFIG_KEYS}):
            for year in (1000, 1500, 1899, 1900, 2024, 2099, 2100, 9999):
                for field, value in [('year', year), ('published', str(year) + '-01-02'),
                                     ('publication_date', str(year) + '-06'), ('date', str(year))]:
                    with self.subTest(year=year, field=field):
                        row = R.normalize_record({'title': 'Historical research record', field: value}, 'crossref_search')
                        self.assertEqual(row['year'], year)
                        self.assertIn(f'PY  - {year}', R.export_records([row], 'ris'))

    def test_invalid_or_missing_year_does_not_invent_a_year(self):
        with patch.dict(os.environ, {key: '' for key in env_loader.CONFIG_KEYS}):
            for value in (None, '', 999, 10000, '0123', '12024', 'unknown', 'year2024suffix'):
                with self.subTest(value=value):
                    self.assertIsNone(R.normalize_record({'title': 'Undated article', 'year': value}, 'crossref_search')['year'])

    def test_capabilities_all_accepted_spellings_work_before_config_and_dependencies(self):
        for flag in ('--capabilities', '--cap', '--capabil'):
            with self.subTest(flag=flag):
                result = self.cli('paper_research.py', [flag], stdlib=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report['offline'])
                self.assertFalse(report['runtime']['ready'])
                self.assertFalse(self.config.exists())

    def test_plan_abbreviation_reports_local_blockers_without_config_or_dependencies(self):
        for flag in ('--plan', '--pl'):
            with self.subTest(flag=flag):
                result = self.cli('paper_research.py', [flag, '-q', 'molecular motion', '--source', 'crossref', '--output-dir', 'absent'], stdlib=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report['offline'])
                self.assertIn('runtime_not_ready', report['jobs'][0]['blocking_reasons'])
                self.assertFalse((self.root / 'absent').exists())

    def test_offline_error_path_for_abbreviated_resume_does_not_import_requests(self):
        for flag in ('--plan', '--pl'):
            with self.subTest(flag=flag):
                result = self.cli('paper_research.py', [flag, '--resume', 'missing-batch.json'], stdlib=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('Offline inspection failed: FileNotFoundError', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_invalid_offline_spellings_fail_in_parser_before_config_load(self):
        for flags in (['--c'], ['--pl=1'], ['--cap', '--doi', '10.1234/example']):
            with self.subTest(flags=flags):
                result = self.cli('paper_research.py', flags, stdlib=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_query_value_named_like_offline_flag_does_not_bypass_config(self):
        result = self.cli('paper_research.py', ['--query=--plan', '--source', 'crossref'])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('.env', result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertFalse((self.root / 'paper_results').exists())


if __name__ == '__main__':
    unittest.main()
