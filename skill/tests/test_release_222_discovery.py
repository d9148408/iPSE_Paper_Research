"""Resume option spellings share the parser's accepted aliases and remain offline."""
import contextlib
from io import StringIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import requests
import env_loader
import paper_research as B
import research_records as R


class Discovery222(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {**{k: '' for k in env_loader.CONFIG_KEYS},
            'USERPROFILE': str(self.root), 'HOME': str(self.root), 'IPSE_ORIGIN_COOLDOWNS': '{}',
            'PYTHONDONTWRITEBYTECODE': '1'}))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', env_loader.config_path(home=self.root)))
        env_loader.ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(requests.sessions.Session, 'send', side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(patch.object(socket, 'getaddrinfo', side_effect=AssertionError('Unexpected DNS')))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected socket')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))

    def saved_batch(self, name, formats=('json',)):
        manifest = self.root / (name + '.json')
        paths = {fmt: str(self.root / (name + '-delivered.' + ('bib' if fmt == 'bibtex' else fmt))) for fmt in formats}
        record = R.normalize_record({'title': 'Complete reactor design article', 'doi': '10.1234/reactor',
                                     'authors': [{'given': 'Alice', 'family': 'Writer'}], 'year': 2024}, 'crossref_search')
        request = dict(run_id=name, count=1, download=False, version_policy='any', max_pdf_mb=100,
                       export_formats=list(formats), export_paths=paths)
        report = dict(schema_version=1, kind='batch', output_dir=str(self.root), request=request,
                      jobs=[dict(id='saved', source='crossref', mode='query', value='reactor design', status='ok',
                                 result=dict(exit_code=0, records=[record], downloads=[]))])
        manifest.write_text(json.dumps(report), encoding='utf-8')
        return manifest

    def test_resume_adds_export_for_long_abbreviated_and_equals_spellings(self):
        spellings = [('--export', 'ris'), ('--ex', 'ris'), ('--exp=ris',), ('--export=ris',), ('--ex=ris',)]
        for index, spelling in enumerate(spellings):
            with self.subTest(spelling=spelling):
                manifest = self.saved_batch('export-' + str(index))
                with patch.object(B, 'execute_job') as execute:
                    self.assertEqual(B.main(['--resume', str(manifest), *spelling]), 0)
                execute.assert_not_called()
                request = json.loads(manifest.read_text(encoding='utf-8'))['request']
                self.assertEqual(request['export_formats'], ['json', 'ris'])
                self.assertIn('Complete reactor design article', Path(request['export_paths']['ris']).read_text(encoding='utf-8'))

    def test_abbreviated_multiple_exports_refresh_saved_custom_destinations(self):
        manifest = self.saved_batch('multiple', ('json', 'bibtex'))
        before = json.loads(manifest.read_text(encoding='utf-8'))['request']
        for path in before['export_paths'].values():
            Path(path).write_text('stale fixture', encoding='utf-8')
        self.assertEqual(B.main(['--resume', str(manifest), '--exp', 'ris', 'csv']), 0)
        request = json.loads(manifest.read_text(encoding='utf-8'))['request']
        self.assertEqual(request['export_formats'], ['json', 'bibtex', 'ris', 'csv'])
        for fmt, path in before['export_paths'].items():
            self.assertEqual(request['export_paths'][fmt], path)
        for path in request['export_paths'].values():
            self.assertIn('Complete reactor design article', Path(path).read_text(encoding='utf-8'))

    def test_resume_without_explicit_export_keeps_only_saved_formats(self):
        manifest = self.saved_batch('saved-ris', ('ris',))
        self.assertEqual(B.main(['--resume', str(manifest)]), 0)
        request = json.loads(manifest.read_text(encoding='utf-8'))['request']
        self.assertEqual(request['export_formats'], ['ris'])

    def test_resume_rejects_all_accepted_spellings_of_saved_policy_options(self):
        manifest = self.saved_batch('immutable')
        before = manifest.read_bytes()
        spellings = [('-n2',), ('-n=2',), ('--cou=2',), ('--count', '2'),
                     ('--version-p', 'accepted'), ('--max-p=8',), ('--s2-anon',),
                     ('--s2-max-a=1',), ('--s2-retry-b=0',), ('--s2-fallback-s', 'arxiv'),
                     ('--openalex-anon',)]
        for spelling in spellings:
            with self.subTest(spelling=spelling), patch.object(B, 'execute_job') as execute:
                with self.assertRaises(SystemExit) as error:
                    B.main(['--resume', str(manifest), *spelling])
                self.assertEqual(error.exception.code, 2)
                self.assertEqual(manifest.read_bytes(), before)
                execute.assert_not_called()

    def test_sys_argv_entry_uses_the_same_explicit_option_resolution(self):
        manifest = self.saved_batch('argv')
        with patch.object(sys, 'argv', [B.__file__, '--resume', str(manifest), '--exp=ris']):
            self.assertEqual(B.main(), 0)
        self.assertEqual(json.loads(manifest.read_text(encoding='utf-8'))['request']['export_formats'], ['json', 'ris'])

    def test_resume_plan_with_abbreviated_export_does_not_write(self):
        manifest = self.saved_batch('plan')
        before = manifest.read_bytes()
        with contextlib.redirect_stdout(StringIO()) as output:
            self.assertEqual(B.main(['--resume', str(manifest), '--plan', '--ex=ris']), 0)
        self.assertEqual(json.loads(output.getvalue())['kind'], 'execution_plan')
        self.assertEqual(manifest.read_bytes(), before)
        self.assertFalse(manifest.with_suffix('.ris').exists())

    def test_capabilities_and_plan_run_without_site_packages_or_requests(self):
        # -S removes third-party dependencies; the stdlib bootstrap forbids any
        # socket/DNS use before importing the installed CLI and checks imports.
        script = str(Path(B.__file__).resolve())
        bootstrap = '''import json,runpy,socket,sys
def deny(*args, **kwargs): raise AssertionError("Unexpected offline network")
socket.getaddrinfo=deny
socket.socket.connect=deny
socket.socket.connect_ex=deny
socket.create_connection=deny
script=sys.argv[1]
sys.path.insert(0,str(__import__('pathlib').Path(script).parent))
sys.argv=sys.argv[1:]
try: runpy.run_path(script,run_name="__main__")
except SystemExit as error:
 assert "requests" not in sys.modules, "Offline CLI imported requests"
 raise
'''
        for flags, expected in [(['--capabilities'], 0), (['--plan', '-q', 'reactor design', '--source', 'crossref'], 2)]:
            with self.subTest(flags=flags):
                result = subprocess.run([sys.executable, '-S', '-X', 'utf8', '-c', bootstrap, script, *flags],
                    env=dict(os.environ), cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=15)
                self.assertEqual(result.returncode, expected, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report['offline'])
                self.assertFalse(report['runtime']['ready'])
                if '--plan' in flags:
                    self.assertIn('runtime_not_ready', report['jobs'][0]['blocking_reasons'])


if __name__ == '__main__':
    unittest.main()
