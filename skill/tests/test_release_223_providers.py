"""2.2.3 provider boundaries, through real CLI/exports and PDF guards, offline."""
from pathlib import Path
from io import StringIO
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import csv
import importlib
import json
import os
import socket
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
from test_release_222_providers import response, article_pdf, DOI, TITLE
from scrapling.parser import Selector
from scrapling.fetchers import StealthyFetcher
import curl_cffi.requests as cffi

NAMES = ['Smith, Alice', 'Jones, Bob']
PUBLISHERS = ('springer_search', 'tandf_search', 'wiley_search')
SUPPLIED = 'https://supplied.invalid/article.pdf'


class ProviderRepairs223(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.output = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        fake_home = self.output / 'fake-home'
        fake_env = fake_home / 'AppData/Local/ipse-paper-research/.env'
        fake_env.parent.mkdir(parents=True)
        fake_env.write_text('UNPAYWALL_EMAIL=offline@example.invalid\nSERPAPI_KEY=fixture-key\n', encoding='utf-8')
        os.environ.update(USERPROFILE=str(fake_home), HOME=str(fake_home))
        for key in env_loader.CONFIG_KEYS:
            os.environ.pop(key, None)
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', fake_env))
        env_loader.load_env()
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(patch.object(socket, 'create_connection', side_effect=AssertionError('Unexpected socket')))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected socket')))
        self.stack.enter_context(patch.object(cffi.Session, 'request', side_effect=AssertionError('Unexpected curl HTTP')))
        self.stack.enter_context(patch('time.sleep'))
        self.stdout, self.stderr = StringIO(), StringIO()
        self.stack.enter_context(redirect_stdout(self.stdout))
        self.stack.enter_context(redirect_stderr(self.stderr))
        self.modules = {name: importlib.import_module(name) for name in (
            'hf_search', 's2_search', 'gscholar_search', *PUBLISHERS, 'unpaywall', 'research_common')}
        for provider, key, value in [('gscholar_search', 'SERPAPI_KEY', 'fixture-key'),
                                    ('unpaywall', 'UNPAYWALL_EMAIL', 'offline@example.invalid'),
                                    ('wiley_search', 'WILEY_TDM_TOKEN', ''), ('tandf_search', 'TANDF_API_KEY', ''),
                                    ('springer_search', 'SPRINGER_API_KEY', ''), ('springer_search', 'SPRINGER_OA_API_KEY', ''),
                                    ('springer_search', 'SPRINGER_META_API_KEY', '')]:
            if hasattr(self.modules[provider], key):
                self.stack.enter_context(patch.object(self.modules[provider], key, value))
        self.C = self.modules['research_common']
        self.C._RETRY_NOT_BEFORE.clear()
        self.C.DEFERRED_RETRIES.clear()
        self.invocations = 0

    def cli(self, provider, args):
        self.invocations += 1
        folder = self.output / str(self.invocations)
        manifest = folder / 'run.json'
        argv = [str(Path(self.modules[provider].__file__)), *args, '--output-dir', str(folder),
                '--manifest', str(manifest), '--export', 'json', 'jsonl', 'bibtex', 'ris', 'csv']
        code = 0
        with patch.object(sys, 'argv', argv):
            try:
                self.C.run_cli(self.modules[provider].main)
            except SystemExit as error:
                code = error.code
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(report['exit_code'], code)
        stem = folder / ('catalog-' + report['run_id'])
        exported = json.loads(stem.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(exported, report['records'])
        self.assertEqual([json.loads(line) for line in stem.with_suffix('.jsonl').read_text(encoding='utf-8').splitlines()], exported)
        names = [name for record in exported for name in record['authors']]
        self.assertEqual([line[6:] for line in stem.with_suffix('.ris').read_text(encoding='utf-8').splitlines() if line.startswith('AU  - ')], names)
        with stem.with_suffix('.csv').open(encoding='utf-8', newline='') as stream:
            self.assertEqual([row['authors'] for row in csv.DictReader(stream)], ['; '.join(record['authors']) for record in exported])
        bib = stem.with_suffix('.bib').read_text(encoding='utf-8')
        for record in exported:
            if record['authors']:
                self.assertIn('author = {' + ' and '.join(record['authors']) + '}', bib)
        return report, folder

    def assert_authors(self, report, names, complete):
        self.assertEqual(report['exit_code'], 0, self.stderr.getvalue())
        self.assertEqual(report['records'][0]['authors'], names)
        self.assertEqual(report['records'][0]['authors_complete'], complete)

    def api_authors(self, provider, route, names):
        authors = [{'name': name} for name in names]
        args = ['-q', 'study', '-n', '1']
        if provider == 'hf_search':
            payload = [{'paper': {'id': '2601.01234', 'title': TITLE, 'authors': authors}}]
            if route == 'daily': args = ['--daily', '-n', '1']
        elif provider == 's2_search':
            paper = {'paperId': 'fixture001', 'title': TITLE, 'authors': authors, 'externalIds': {'DOI': DOI}}
            payload = paper if route == 'doi' else {'total': 1, 'data': [paper]}
            args = (['--doi', DOI] if route == 'doi' else args) + ['--anonymous']
        else:
            payload = {'organic_results': [{'title': TITLE, 'publication_info': {'authors': authors}}]}
        with patch.object(requests, 'get', side_effect=lambda url, **kw: response(url, payload)):
            return self.cli(provider, args)

    def test_api_author_objects_preserve_person_boundaries(self):
        for provider, route in [('hf_search', 'query'), ('hf_search', 'daily'), ('s2_search', 'query'), ('s2_search', 'doi'), ('gscholar_search', 'serpapi')]:
            for names in (NAMES, ['Alice Smith', 'Bob Jones']):
                with self.subTest(provider=provider, route=route, names=names):
                    report, _ = self.api_authors(provider, route, names)
                    # Scholar's list only holds authors with a profile, so it never proves completeness.
                    self.assert_authors(report, names, provider != 'gscholar_search')
        self.assertIn('Smith, Alice, Jones, Bob', self.stdout.getvalue())
        self.assertNotIn("['Smith", self.stdout.getvalue())

    def test_api_long_lists_are_complete_but_missing_and_empty_are_not(self):
        many = [f'Surname{i}, Given{i}' for i in range(7)]
        for provider, route in [('hf_search', 'query'), ('hf_search', 'daily'), ('s2_search', 'query'), ('s2_search', 'doi'), ('gscholar_search', 'serpapi')]:
            for names, expected, complete in [(many, many, True), ([NAMES[0], ' '], [NAMES[0]], False), ([], [], False)]:
                with self.subTest(provider=provider, route=route, names=names):
                    report, _ = self.api_authors(provider, route, names)
                    self.assert_authors(report, expected, complete and provider != 'gscholar_search')
        self.assertIn(' et al.', self.stdout.getvalue())

    def html(self, provider, names):
        spans = ''.join('<span class="author">' + name + '</span>' for name in names)
        pages = {
            'hf_search': '<article><h3><a href="/papers/2601.01234">'+TITLE+'</a></h3>'+spans+'</article>',
            's2_search': '<div data-test-id="paper-row"><h2><a href="/paper/study/abc">'+TITLE+'</a></h2><div data-test-id="author-list">'+''.join('<a>'+name+'</a>' for name in names)+'</div></div>',
            'springer_search': '<li data-test="search-result-item"><h2><a href="/article/'+DOI+'">'+TITLE+'</a></h2><ol class="c-author-list">'+''.join('<li class="c-author-list__item"><span>'+name+'</span></li>' for name in names)+'</ol></li>',
            'tandf_search': '<article class="search__result-item"><h3 class="art_title"><a href="/doi/full/'+DOI+'">'+TITLE+'</a></h3>'+''.join('<span class="NLM_string-name">'+name+'</span>' for name in names)+'</article>',
            'wiley_search': '<li class="search__item"><h3 class="item__title"><a href="/doi/'+DOI+'">'+TITLE+'</a></h3><div class="author-list">'+''.join('<span>'+name+'</span>' for name in names)+'</div></li>'}
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(pages[provider])):
            return self.cli(provider, ['-q', 'study', '-n', '1', '--scrapling'])

    def test_html_individual_authors_preserve_boundaries(self):
        for provider in ('hf_search', 's2_search', *PUBLISHERS):
            with self.subTest(provider=provider):
                report, _ = self.html(provider, NAMES)
                self.assert_authors(report, NAMES, True)
        self.assertNotIn("['Smith", self.stdout.getvalue())

    def test_html_long_lists_are_complete_but_missing_elements_are_not(self):
        many = [f'Surname{i}, Given{i}' for i in range(7)]
        for provider in ('hf_search', 's2_search', *PUBLISHERS):
            for names, expected, complete in [(many, many, True), ([NAMES[0], ' '], [NAMES[0]], False), ([], [], False)]:
                with self.subTest(provider=provider, names=names):
                    report, _ = self.html(provider, names)
                    self.assert_authors(report, expected, complete)

    def test_s2_embedded_json_author_boundaries_and_all_names(self):
        for names, complete in [(NAMES, True), ([f'Family{i}, Given{i}' for i in range(7)], True), ([NAMES[0], ' '], False)]:
            payload = {'results': [{'paperId': 'fixture001', 'title': TITLE, 'authors': [{'name': n} for n in names]}]}
            html = '<script id="__NEXT_DATA__">' + json.dumps(payload) + '</script>'
            with self.subTest(names=names), patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
                report, _ = self.cli('s2_search', ['-q', 'study', '-n', '1', '--scrapling'])
            self.assert_authors(report, [name for name in names if name.strip()], complete)

    def test_scholarly_typed_author_names_keep_individual_boundaries(self):
        # scholarly drops the ellipsis of a truncated list, so its names are never marked complete.
        for names in (NAMES, [f'Family{i}, Given{i}' for i in range(7)], [NAMES[0], ' '], []):
            sch = Mock()
            sch.search_pubs.return_value = iter([{'bib': {'title': TITLE, 'author': names}}])
            with self.subTest(names=names), patch.dict(sys.modules, scholarly=types.SimpleNamespace(scholarly=sch)), patch.object(self.modules['gscholar_search'], 'SERPAPI_KEY', ''):
                report, _ = self.cli('gscholar_search', ['-q', 'study', '-n', '1'])
            self.assert_authors(report, [name for name in names if name.strip()], False)

    def crossref(self, authors=None):
        return {'DOI': DOI, 'title': [TITLE], 'author': authors if authors is not None else [{'given':'Alice','family':'Smith'}],
                'published': {'date-parts': [[2026]]}, 'link': [{'content-type': 'application/pdf', 'URL': SUPPLIED}]}

    def test_publisher_crossref_collectives_preserved_in_query_and_doi(self):
        authors = [{'given': 'Alice', 'family': 'Smith'}, {'name': 'Catalysis, Research Consortium'}, {'given': 'Bob', 'family': 'Jones'}]
        for provider in PUBLISHERS:
            for single in (True, False):
                item = self.crossref(authors)
                payload = {'message': item if single else {'items': [item], 'total-results': 1}}
                with self.subTest(provider=provider, single=single), patch.object(requests, 'get', side_effect=lambda url, **kw: response(url, payload)):
                    report, _ = self.cli(provider, ['--doi', DOI] if single else ['-q', 'study', '-n', '1'])
                self.assert_authors(report, ['Alice Smith', 'Catalysis, Research Consortium', 'Bob Jones'], True)

    def test_publisher_crossref_unparseable_authors_do_not_claim_complete(self):
        scenarios = [([{'name':'Group, One'}, {}, None], ['Group, One'], False),
                     ([{'name':f'Group, {i}'} for i in range(7)], [f'Group, {i}' for i in range(7)], True), ([], [], False)]
        for provider in PUBLISHERS:
            for single in (True, False):
                for authors, expected, complete in scenarios:
                    item = self.crossref(authors)
                    payload = {'message': item if single else {'items': [item], 'total-results': 1}}
                    with self.subTest(provider=provider, single=single, authors=authors), patch.object(requests, 'get', side_effect=lambda url, **kw: response(url, payload)):
                        report, _ = self.cli(provider, ['--doi', DOI] if single else ['-q', 'study', '-n', '1'])
                    self.assert_authors(report, expected, complete)

    def publisher_pdf(self, provider, kind='ok', native=False, version='any'):
        self.C._RETRY_NOT_BEFORE.clear()
        calls, responses = [], []
        pdf = article_pdf()
        def get(url, **kwargs):
            self.assertIsNot(kwargs.get('verify'), False)
            self.assertIs(kwargs.get('allow_redirects'), False)
            if url.startswith('https://api.crossref.org/'):
                result = response(url, {'message': self.crossref()})
            elif url == SUPPLIED:
                calls.append(url)
                if kind == 'redirect': result = response(url, status=302, headers={'Location':'https://cdn.invalid/paper.pdf'})
                elif kind == 'deferred': result = response(url, status=429, headers={'Retry-After':'120'})
                elif kind == 'denied': result = response(url, status=403)
                elif kind == 'invalid': result = response(url, content=b'%PDF-broken', headers={'Content-Type':'application/pdf'})
                elif kind == 'identity': result = response(url, content=pdf.replace(DOI.encode(), DOI.replace('repair', 'wrongx').encode()), headers={'Content-Type':'application/pdf'})
                else: result = response(url, content=pdf, headers={'Content-Type':'application/pdf'})
            elif url == 'https://cdn.invalid/paper.pdf':
                calls.append(url)
                self.assertFalse(any(key.lower() in {'authorization', 'x-api-key'} for key in kwargs.get('headers', {})))
                result = response(url, content=pdf, headers={'Content-Type':'application/pdf'})
            elif ('/content/pdf/' in url or '/doi/pdf/' in url or '/doi/epdf/' in url or '/doi/pdfdirect/' in url or url.endswith('fulltext.pdf')):
                calls.append(url)
                result = (response(url, content=pdf, headers={'Content-Type':'application/pdf'}) if kind in {'denied', 'invalid'} else response(url, status=404))
            elif 'api.unpaywall.org' in url:
                raise AssertionError('Known supplied PDF must not depend on Unpaywall')
            else: result = response(url, text='<html>Article</html>')
            responses.append(result)
            return result
        class Session:
            headers = {}
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def get(self, url, **kwargs): return get(url, **kwargs)
            def close(self): pass
        args = ['--doi', DOI, '--download', '--version-policy', version] + ([] if native else ['--scrapling'])
        with patch.object(requests, 'get', side_effect=get), patch.object(cffi, 'Session', Session), patch.dict(os.environ, UNPAYWALL_EMAIL=''), patch.object(self.modules['unpaywall'], 'UNPAYWALL_EMAIL', ''):
            report, folder = self.cli(provider, args)
        self.assertTrue(all(result.close.called for result in responses))
        return report, folder, calls

    def test_supplied_pdf_first_candidate_both_transports_and_identity(self):
        for provider in PUBLISHERS:
            for native in (True, False):
                with self.subTest(provider=provider, native=native):
                    report, folder, calls = self.publisher_pdf(provider, native=native)
                    self.assertEqual(report['exit_code'], 0, self.stderr.getvalue())
                    self.assertEqual(calls, [SUPPLIED])
                    side = json.loads(next(folder.glob('*.pdf.json')).read_text(encoding='utf-8'))
                    self.assertEqual(side['validation']['identity_status'], 'identity_verified')
                    self.assertEqual(side['source_url'], SUPPLIED)
                    self.assertEqual(side['provenance']['publication_version'], 'unknown')

    def test_supplied_pdf_redirect_uses_shared_tls_and_redirect_guards(self):
        for provider in PUBLISHERS:
            with self.subTest(provider=provider):
                report, folder, calls = self.publisher_pdf(provider, kind='redirect')
                self.assertEqual(report['exit_code'], 0)
                self.assertEqual(calls, [SUPPLIED, 'https://cdn.invalid/paper.pdf'])
                side = json.loads(next(folder.glob('*.pdf.json')).read_text(encoding='utf-8'))
                self.assertEqual(side['source_url'], 'https://cdn.invalid/paper.pdf')

    def test_supplied_pdf_denial_or_bad_structure_continues_in_native_order(self):
        for provider in PUBLISHERS:
            for kind in ('denied', 'invalid'):
                with self.subTest(provider=provider, kind=kind):
                    native, _, native_calls = self.publisher_pdf(provider, kind=kind, native=True)
                    optional, _, optional_calls = self.publisher_pdf(provider, kind=kind)
                    self.assertEqual(native['exit_code'], 0)
                    self.assertEqual(optional['exit_code'], 0)
                    self.assertEqual(optional_calls, native_calls)
                    self.assertEqual(len(optional_calls), 2)

    def test_supplied_pdf_identity_and_version_rejection_are_not_bypassed(self):
        for provider in PUBLISHERS:
            for kind, version in [('identity', 'any'), ('ok', 'published')]:
                with self.subTest(provider=provider, kind=kind, version=version):
                    report, folder, calls = self.publisher_pdf(provider, kind=kind, version=version)
                    self.assertEqual(report['exit_code'], 3)
                    self.assertEqual(calls[0], SUPPLIED)
                    self.assertFalse(report['downloads'][0]['success'])
                    self.assertEqual(list(folder.glob('*.pdf')), [])

    def test_supplied_pdf_origin_deadline_is_preserved(self):
        for provider in PUBLISHERS:
            with self.subTest(provider=provider):
                report, folder, calls = self.publisher_pdf(provider, kind='deferred')
                self.assertEqual(report['exit_code'], 3)
                self.assertEqual(calls.count(SUPPLIED), 1)
                self.assertTrue(any(entry['origin'] == 'https://supplied.invalid:443' for entry in report['deferred_retries']))
                self.assertEqual(list(folder.glob('*.pdf')), [])

    def unpaywall(self, statuses, save=False, single=False):
        dois = [f'10.5555/outcome-{i}' for i in range(len(statuses))]
        file = self.output / 'dois.txt'
        file.write_text('\n'.join(dois), encoding='utf-8')
        def get(url, **kwargs):
            index = dois.index(url.split('/v2/', 1)[1])
            return response(url, {'doi':dois[index], 'title':f'Article {index}', 'is_oa':False, 'oa_locations':[]}, status=statuses[index])
        args = ['--doi', dois[0]] if single else ['--doi-list', str(file)]
        if save: args += ['--save']
        with patch.object(requests, 'get', side_effect=get):
            report, folder = self.cli('unpaywall', args)
        outcomes = report['provider_evidence']['unpaywall']['lookup_outcomes']
        self.assertEqual([outcome['requested_id'] for outcome in outcomes], dois)
        expected = ['found' if status == 200 else 'not_found' if status == 404 else 'metadata_error' for status in statuses]
        self.assertEqual([outcome['status'] for outcome in outcomes], expected)
        self.assertEqual(len(report['records']), statuses.count(200))
        self.assertEqual(report['exit_code'], 2 if 500 in statuses else 0)
        self.assertEqual(report['downloads'], [])
        for outcome in outcomes:
            if outcome['status'] == 'metadata_error': self.assertIn('500', outcome['error'])
        if save:
            legacy = json.loads(next(folder.glob('unpaywall_*.json')).read_text(encoding='utf-8'))
            self.assertEqual(len(legacy), len(statuses))
            self.assertTrue(any(row.get('status') == 'metadata_error' for row in legacy))
        return report

    def test_unpaywall_default_manifest_retains_success_error_and_not_found(self):
        self.unpaywall([200, 500, 404])

    def test_unpaywall_legacy_save_and_manifest_both_retain_failures(self):
        self.unpaywall([200, 500, 404], save=True)

    def test_unpaywall_all_success_and_all_not_found_remain_legitimate_results(self):
        self.unpaywall([200, 200])
        self.unpaywall([404, 404])

    def test_unpaywall_single_failure_and_not_found_have_default_outcomes(self):
        self.unpaywall([500], single=True)
        self.unpaywall([404], single=True)


if __name__ == '__main__':
    unittest.main()
