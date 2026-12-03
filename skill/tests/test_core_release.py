"""Regression cases from the final distribution's independent core review."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch
import requests

import paper_research as B
import research_cli as CLI
import research_common as C
import research_records as R


class CoreReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        CLI.STATE.clear()
        CLI.METADATA.clear()
        C.DOWNLOAD_RESULTS.clear()

    def test_non_json_manifest_survives_same_suffix_export_and_resume(self):
        def execute(job, *args):
            record = R.normalize_record({'title': 'Research study', 'doi': job['value']}, job['source'])
            job.update(status='ok', result={'exit_code': 0, 'records': [record], 'downloads': []})
        for format, suffix in [('ris', 'ris'), ('bibtex', 'bib'), ('csv', 'csv'), ('jsonl', 'jsonl')]:
            with self.subTest(format=format):
                manifest = self.root / ('batch.' + suffix)
                with patch.object(B, 'execute_job', side_effect=execute) as run:
                    self.assertEqual(B.main(['--doi', '10.1234/test', '--source', 's2', '--output-dir', str(self.root),
                                             '--manifest', str(manifest), '--export', format]), 0)
                    self.assertEqual(json.loads(manifest.read_text())['kind'], 'batch')
                    self.assertTrue((self.root / ('batch-catalog.' + suffix)).is_file())
                    self.assertEqual(B.main(['--resume', str(manifest)]), 0)
                    self.assertEqual(run.call_count, 1)

    def test_filled_authors_keep_source_completeness(self):
        first = R.normalize_record({'title': 'Study', 'doi': '10.1234/test'}, 'one')
        second = R.normalize_record({'title': 'Study', 'doi': '10.1234/test',
                                     'authors': 'Alice Researcher, et al.'}, 'two')
        merged = R.merge_records([first, second])[0]
        self.assertEqual(merged['authors'], ['Alice Researcher'])
        self.assertFalse(merged['authors_complete'])

    def test_provider_specific_bibliography_fields_are_retained(self):
        ieee = R.normalize_record({'title': 'Article', 'date': '2024', 'doi': '10.5555/ieee'}, 'ieee')
        self.assertEqual(ieee['year'], 2024)
        pubmed = R.normalize_record({'title': 'Article', 'pmid': '123', 'pmc_id': 'PMC123',
                                     'pubmed_url': 'https://pubmed.ncbi.nlm.nih.gov/123/'}, 'pubmed')
        self.assertEqual(pubmed['identifiers']['pmcid'], 'PMC123')
        self.assertEqual(pubmed['url'], 'https://pubmed.ncbi.nlm.nih.gov/123/')

    def test_native_identifier_namespaces_and_urls_are_retained(self):
        cases = [('acl_search', 'paper_id', 'N19-1423', 'acl', 'acl_url'),
                 ('s2_search', 'paper_id', '123abc', 's2', 's2_url'),
                 ('ieee_search', 'article_id', '123456', 'ieee', 'url'),
                 ('elsevier_search', 'pii', 'S1234567890123456', 'pii', 'sd_url'),
                 ('springer_search', None, None, None, 'springer_url'),
                 ('tandf_search', None, None, None, 'tandf_url'),
                 ('wiley_search', None, None, None, 'wiley_url')]
        for source, key, value, identity, url_key in cases:
            with self.subTest(source=source):
                row = {'title': 'Study', url_key: 'https://fixture.invalid/article'}
                if key:
                    row[key] = value
                result = R.normalize_record(row, source)
                if identity:
                    self.assertEqual(result['identifiers'][identity], value)
                if source != 's2_search':
                    self.assertNotIn('s2', result['identifiers'])
                self.assertEqual(result['url'], 'https://fixture.invalid/article')

    def test_truncated_author_suffix_is_not_exported_as_a_person(self):
        for value in ('Alice Researcher, Bob Scientist et al.', ['Alice Researcher', 'Bob Scientist et al.']):
            with self.subTest(value=value):
                record = R.normalize_record({'title': 'Study', 'authors': value}, 'fixture')
                self.assertEqual(record['authors'], ['Alice Researcher', 'Bob Scientist'])
                self.assertFalse(record['authors_complete'])
                self.assertNotIn('et al', R.export_records([record], 'bibtex'))
                self.assertNotIn('et al', R.export_records([record], 'ris'))

    def test_second_cli_help_does_not_rewrite_first_manifest(self):
        def first():
            CLI.STATE.update(run_id='first', started_at='fixture', source='fixture', options={},
                             output=self.root, manifest=self.root/'first.json', export=[], records=[])
        with patch.object(sys, 'argv', ['fixture.py']):
            C.run_cli(first)
        before = (self.root/'first.json').read_bytes()
        def help_exit():
            raise SystemExit(0)
        with patch.object(sys, 'argv', ['fixture.py', '--help']):
            C.run_cli(help_exit)
        self.assertEqual((self.root/'first.json').read_bytes(), before)
        self.assertEqual(CLI.STATE, {})

    def test_inline_markup_preserves_complete_selected_text(self):
        from xml.etree import ElementTree
        class Node:
            def __init__(self, element):
                self.element = element
                self.attrib = element.attrib
            def xpath(self, query):
                values = list(self.element.itertext())
                class Values:
                    def getall(self): return values
                return Values()
        node = Node(ElementTree.fromstring('<span>Heat <em>and mass</em> transfer: H<sub>2</sub>O</span>'))
        self.assertEqual(C.selector_text([node]), 'Heat and mass transfer: H2O')
        self.assertEqual(C.selector_text(node), 'Heat and mass transfer: H2O')
        self.assertEqual(C.selector_text([], 'missing'), 'missing')

    def test_session_cookie_jar_cannot_cross_redirect_origins(self):
        class Adapter(requests.adapters.BaseAdapter):
            def __init__(self): self.requests = []
            def send(self, request, **kwargs):
                self.requests.append(request)
                result = requests.Response()
                result.request = request
                result.url = request.url
                result._content = b''
                result._content_consumed = True
                result.status_code = 302 if len(self.requests) == 1 else 200
                if result.status_code == 302:
                    result.headers['Location'] = 'https://cdn.fixture.invalid/data'
                return result
            def close(self): pass
        with requests.Session() as session:
            session.trust_env = False
            session.cookies.set('session', 'fixture-cookie', domain='.fixture.invalid', path='/')
            adapter = Adapter()
            session.mount('https://', adapter)
            C.safe_session_get(session, 'https://api.fixture.invalid/start').close()
            self.assertIn('session=fixture-cookie', adapter.requests[0].headers['Cookie'])
            self.assertNotIn('Cookie', adapter.requests[1].headers)
            self.assertEqual(session.cookies.get('session'), 'fixture-cookie')

    def test_session_default_auth_is_rejected_before_request(self):
        with requests.Session() as session:
            session.auth = ('fixture-user', 'fixture-password')
            with patch.object(session, 'get') as request:
                with self.assertRaises(C.ResearchError):
                    C.safe_session_get(session, 'https://fixture.invalid/')
                request.assert_not_called()

    def test_curl_session_uses_separate_cookie_jars_per_origin(self):
        try:
            from curl_cffi.requests import Session
        except ImportError:
            self.skipTest('Install requirements-test.txt for optional curl transport coverage')
        with Session() as session:
            session.cookies.set('session', 'fixture-cookie', domain='.fixture.invalid')
            seen = []
            def get(url, **kwargs):
                seen.append(session.cookies.get('session'))
                response = requests.Response()
                response._content = b''
                response._content_consumed = True
                response.status_code = 302 if len(seen) == 1 else 200
                if response.status_code == 302:
                    response.headers['Location'] = 'https://cdn.fixture.invalid/data'
                return response
            with patch.object(session, 'get', side_effect=get):
                C.safe_session_get(session, 'https://api.fixture.invalid/start').close()
            self.assertEqual(seen, ['fixture-cookie', None])
            self.assertEqual(session.cookies.get('session'), 'fixture-cookie')


if __name__ == '__main__':
    unittest.main()
