"""Offline regressions for the 2.2.11 repairs of the 2.2.10 deep review."""
from pathlib import Path
import argparse
import contextlib
import importlib
from io import StringIO
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests
try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML fixture tests')

PDF = b'%PDF-1.7\n%fixture\n'


def response(body='', status=200, headers=None, url='https://fixture.invalid/'):
    reply = requests.Response()
    reply.status_code = status
    reply._content = (json.dumps(body) if isinstance(body, (dict, list)) else body).encode('utf-8') \
        if not isinstance(body, bytes) else body
    reply._content_consumed = True
    reply.headers.update(headers or {})
    reply.url = url
    return reply


class Review2211(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.folder / '.env'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        for key in env_loader.CONFIG_KEYS:
            os.environ.pop(key, None)
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request',
                                              side_effect=AssertionError('Unexpected network')))
        self.stdout = self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stderr = self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        common, cli = self.module('research_common'), self.module('research_cli')
        for state in (common._RETRY_NOT_BEFORE, common.DOWNLOAD_RESULTS, common.DEFERRED_RETRIES,
                      cli.STATE, cli.METADATA):
            state.clear()
            self.addCleanup(state.clear)

    def module(self, name):
        return importlib.import_module(name)

    # Shared HTTP layer
    def test_non_json_reply_is_a_recoverable_per_item_error(self):
        common = self.module('research_common')
        reply = common.SafeResponse(response('<html>busy</html>', headers={'Content-Type': 'text/html'}))
        with self.assertRaises(common.InvalidJsonError) as caught:
            reply.json()
        self.assertIsInstance(caught.exception, common.RECOVERABLE_ERRORS)
        self.assertIsInstance(caught.exception, ValueError)

    def test_unpaywall_batch_continues_after_a_non_json_reply(self):
        unpaywall, common = self.module('unpaywall'), self.module('research_common')
        busy = lambda *a, **k: common.SafeResponse(response('<html>busy</html>'))
        with patch.object(unpaywall, 'UNPAYWALL_EMAIL', 'reader@example.invalid'), \
                patch.object(unpaywall, 'safe_get', side_effect=busy) as get, patch.object(unpaywall.time, 'sleep'):
            rows = unpaywall.query_batch(['10.1000/one', '10.1000/two'])
        self.assertEqual(get.call_count, 2)
        self.assertEqual([row['status'] for row in rows], ['metadata_error', 'metadata_error'])

    def test_malformed_port_fails_only_that_request(self):
        common = self.module('research_common')
        for url in ('https://example.org:80a/x.pdf', 'https://example.org:99999/x.pdf'):
            with self.subTest(url=url), self.assertRaises(common.InvalidUrlError) as caught:
                common.safe_get(url)
            self.assertIsInstance(caught.exception, common.RECOVERABLE_ERRORS)

    def test_redirect_to_a_malformed_port_is_refused_as_recoverable(self):
        common = self.module('research_common')
        hop = response(status=302, headers={'Location': 'https://evil.example:99999/x'}, url='https://example.org/a')
        with patch.object(requests, 'get', return_value=hop):
            with self.assertRaises(common.InvalidUrlError) as caught:
                common.safe_get('https://example.org/a')
        self.assertIsInstance(caught.exception, common.RECOVERABLE_ERRORS)

    def test_session_transport_errors_keep_their_type(self):
        common = self.module('research_common')

        class CurlTimeout(OSError):
            pass

        class Session:
            headers, cookies = {}, None

            def get(self, *args, **kwargs):
                raise CurlTimeout('curl: (28) Operation timed out')
        with self.assertRaises(CurlTimeout) as caught:
            common.safe_session_get(Session(), 'https://link.springer.com/content/pdf/10.1000/x.pdf')
        self.assertNotIn('ArXiv', str(caught.exception))

    def test_run_cli_reports_string_exits_and_treats_none_as_success(self):
        common = self.module('research_common')
        common.run_cli(lambda: sys.exit())   # success: returns without raising
        with self.assertRaises(SystemExit) as failed:
            common.run_cli(lambda: sys.exit('beautifulsoup4 is required'))
        self.assertEqual(failed.exception.code, 2)
        self.assertIn('beautifulsoup4 is required', self.stderr.getvalue())

    # Configuration
    def test_loader_and_inspector_agree_on_repeated_keys(self):
        capabilities = self.module('research_capabilities')
        for text in ('S2_API_KEY=\nS2_API_KEY=FAKEKEY123\n', 'S2_API_KEY=your_s2_key\nS2_API_KEY=FAKEKEY123\n'):
            with self.subTest(text=text):
                env_loader.ENV_FILE.write_text(text, encoding='utf-8')
                env_loader.load_env()
                self.assertEqual(os.environ.get('S2_API_KEY'), 'FAKEKEY123')
                report, values = capabilities.inspect_config()
                self.assertEqual(report['settings']['S2_API_KEY'], 'configured')
                self.assertEqual(values['S2_API_KEY'], 'FAKEKEY123')
                self.assertIn('duplicate_setting', {issue['code'] for issue in report['issues']})

    def test_plan_lists_doi_fulltext_routes_from_the_providers(self):
        capabilities = self.module('research_capabilities')
        expected = sorted(name for name, spec in capabilities.PROVIDERS.items()
                          if 'doi' in spec['modes'] and spec['pdf_download'])
        self.assertIn('unpaywall', expected)
        self.assertNotIn('pubmed', expected)
        source = Path(capabilities.__file__).read_text(encoding='utf-8')
        self.assertNotIn("'pubmed (PMID)'", source)

    # Identifiers
    def test_doi_cleaning_is_one_rule_and_repeatable(self):
        common = self.module('research_common')
        identifiers = self.module('research_identifiers')
        cases = {'https%3A%2F%2Fdoi.org%2F10.1000%2Fabc': '10.1000/abc',
                 ' 10.1000/abc%20': '10.1000/abc',
                 'doi: 10.1000/ABC': '10.1000/ABC',
                 '10.1002/%28SICI%291097-0142': '10.1002/(SICI)1097-0142',
                 '10.1000/a%2525b': '10.1000/a%2525b'}
        for raw, clean in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(common.clean_doi(raw), clean)
                self.assertEqual(common.clean_doi(common.clean_doi(raw)), clean)
                self.assertEqual(identifiers.normalize_doi(raw), clean.casefold())
                self.assertEqual(identifiers.normalize_doi(common.clean_doi(raw)), clean.casefold())

    # Crossref licences
    def test_open_access_needs_a_started_licence_for_the_published_version(self):
        metadata = self.module('provider_metadata')
        now = time.time()
        future = {'date-parts': [[2099, 6, 1]], 'timestamp': (now + 10 ** 8) * 1000}
        past = {'date-parts': [[2020, 1, 1]], 'timestamp': (now - 10 ** 8) * 1000}
        cc = 'https://creativecommons.org/licenses/by/4.0/'
        self.assertFalse(metadata.open_licence({'URL': cc, 'content-version': 'am', 'start': past}, now))
        self.assertFalse(metadata.open_licence({'URL': cc, 'content-version': 'vor', 'start': future}, now))
        self.assertFalse(metadata.open_licence({'URL': cc, 'start': {'date-parts': [[2099]]}}, now))
        self.assertTrue(metadata.open_licence({'URL': cc, 'content-version': 'vor', 'start': past}, now))
        self.assertTrue(metadata.open_licence({'URL': cc}, now))
        self.assertFalse(metadata.open_licence({'URL': 'https://www.tandfonline.com/terms', 'content-version': 'vor'}, now))
        item = {'title': ['Embargoed'], 'DOI': '10.1080/x',
                'license': [{'URL': 'https://www.tandfonline.com/action/showCopyRight', 'content-version': 'vor'},
                            {'URL': 'http://creativecommons.org/licenses/by-nc/4.0/', 'content-version': 'am',
                             'start': future}]}
        self.assertFalse(metadata.crossref_record(item, 'tandf', 'https://doi.org/{doi}')['is_oa'])

    # PubMed
    def pubmed_article(self, pmid, title='<ArticleTitle>Process safety</ArticleTitle>', dates=''):
        return (f'<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>'
                f'<Journal><Title>Journal</Title><JournalIssue>{dates}</JournalIssue></Journal>'
                f'{title}</Article></MedlineCitation></PubmedArticle>')

    def test_pubmed_keeps_usable_articles_beside_a_malformed_one(self):
        pubmed, cli = self.module('pubmed_search'), self.module('research_cli')
        cli.STATE.update(records=[])
        xml = ('<PubmedArticleSet>' + self.pubmed_article(1)
               + self.pubmed_article(2, '<ArticleTitle/>') + '</PubmedArticleSet>')
        with patch.object(pubmed, '_get', return_value=response(xml)), patch.object(pubmed.time, 'sleep'):
            with self.assertRaises(pubmed.ResearchError) as caught:
                pubmed.fetch_details(['1', '2'])
        self.assertIn('1 usable record', str(caught.exception))
        errors = cli.STATE['provider_evidence']['pubmed']['metadata_errors']
        self.assertEqual([(e['index'], e['identifiers']['pmid']) for e in errors], [(1, '2')])
        self.assertEqual([row['title'] for row in cli.STATE['records']], ['Process safety'])

    def test_pubmed_uses_the_vernacular_title_and_the_issue_year(self):
        pubmed = self.module('pubmed_search')
        dates = '<PubDate><MedlineDate>2019 Jan-Feb</MedlineDate></PubDate>'
        article = self.pubmed_article(3, '<ArticleTitle/><VernacularTitle>Sicherheit</VernacularTitle>'
                                      '<ArticleDate><Year>2018</Year></ArticleDate>', dates)
        row = pubmed._parse_pubmed_xml('<PubmedArticleSet>' + article + '</PubmedArticleSet>')[0]
        self.assertEqual((row['title'], row['year']), ('Sicherheit', '2019'))

    def test_unknown_pmid_reaches_the_not_found_path(self):
        pubmed = self.module('pubmed_search')
        with patch.object(pubmed, '_get', return_value=response('<PubmedArticleSet></PubmedArticleSet>')), \
                patch.object(pubmed.time, 'sleep'):
            self.assertIsNone(pubmed.fetch_single('99999999'))
            with self.assertRaises(pubmed.ResearchError):
                pubmed.fetch_details(['1', '2'])

    def test_pubmed_rejects_a_non_numeric_pmid(self):
        pubmed = self.module('pubmed_search')
        with patch.object(sys, 'argv', ['pubmed_search.py', '--pmid', 'PMID123']), \
                self.assertRaises(SystemExit) as caught:
            pubmed.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('--pmid must be a numeric', self.stderr.getvalue())

    # ACL
    def test_acl_detail_meta_without_content_is_blank(self):
        acl = self.module('acl_search')
        html = ('<html><head><meta name="citation_doi"><meta name="citation_conference_title">'
                '<meta name="citation_title" content="Title"></head><body></body></html>')
        with patch.object(acl, 'safe_get', return_value=response(html, headers={'Content-Type': 'text/html; charset=utf-8'})):
            detail = acl.parse_paper_detail('2023.acl-long.1')
        self.assertEqual((detail['doi'], detail['venue_full'], detail['title']), ('', '', 'Title'))

    def test_acl_legacy_layout_reads_ids_and_filters_like_the_current_one(self):
        acl = self.module('acl_search')
        row = ('<p class="d-sm-flex"><span><a class="badge" href="/{id}.pdf">pdf</a>'
               '<a class="badge" href="/{id}.bib">bib</a></span>'
               '<span class="d-block"><strong><a href="/{id}/">{title}</a></strong></span></p>')
        html = ('<html><head><title>Search</title></head><body>'
                + row.format(id='P19-1001', title='An ACL paper') + row.format(id='D19-1002', title='An EMNLP paper')
                + '</body></html>')
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            data = acl.search_scrapling('parsing', count=5, venue='emnlp', year=2019)
            unfiltered = acl.search_scrapling('parsing', count=5)
        self.assertEqual([(r['paper_id'], r['title'], r['year'], r['venue']) for r in data['results']],
                         [('D19-1002', 'An EMNLP paper', '2019', 'EMNLP')])
        self.assertEqual([(r['paper_id'], r['title'], r['year'], r['venue']) for r in unfiltered['results']],
                         [('P19-1001', 'An ACL paper', '2019', 'ACL'), ('D19-1002', 'An EMNLP paper', '2019', 'EMNLP')])

    def test_acl_scrapling_fallback_is_recorded_not_called_first_page(self):
        acl, cli = self.module('acl_search'), self.module('research_cli')
        cli.STATE.update(records=[])
        html = '<html><head><title>Search</title></head><body><p>No results</p></body></html>'
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)), \
                patch.object(acl, 'search_papers', return_value={'total': 1, 'results': [{'title': 'x'}]}):
            data = acl.search_scrapling('parsing', count=5)
        evidence = cli.STATE['provider_evidence']
        self.assertEqual(evidence['transport_fallback']['to'], 'standard')
        self.assertNotIn('first_page_only', evidence)
        self.assertTrue(data['transport_fallback'])

    # S2
    def test_s2_page_data_with_nulls_uses_the_typed_parser(self):
        s2 = self.module('s2_search')
        data = {'props': {'pageProps': {'results': [
            {'paperId': 'a' * 40, 'title': 'Typed', 'year': None, 'citationCount': None,
             'authors': None, 'externalIds': None, 'openAccessPdf': None},
            {'paperId': None, 'title': None}]}}}
        html = '<html><body><script id="__NEXT_DATA__">' + json.dumps(data) + '</script></body></html>'
        with patch.object(s2, '_find_paper_list', return_value=data['props']['pageProps']['results']):
            rows = s2._parse_s2_next_data(Selector(html), count=5)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['year'], rows[0]['citations']), ('N/A', 0))
        s2.print_results(rows)

    def test_s2_old_style_arxiv_ids_get_the_prefix(self):
        s2 = self.module('s2_search')
        paper = {'paperId': 'b' * 40, 'title': 'Old'}
        with patch.object(s2, '_get_with_retry', return_value=paper) as get:
            s2.get_paper_by_id('hep-th/9901001')
            s2.get_paper_by_id('2401.00001v2')
        urls = [call.args[0] for call in get.call_args_list]
        self.assertTrue(urls[0].endswith('/ARXIV:hep-th/9901001'), urls[0])
        self.assertTrue(urls[1].endswith('/ARXIV:2401.00001v2'), urls[1])

    def test_s2_empty_search_without_data_is_empty(self):
        s2 = self.module('s2_search')
        with patch.object(s2, '_get_with_retry', return_value={'total': 0, 'offset': 0}):
            data = s2.search_papers('nothing matches', count=5)
        self.assertEqual(data['results'], [])

    # arXiv
    def test_arxiv_scrapling_transport_failure_falls_back_to_requests(self):
        arxiv = self.module('arxiv_download')
        with patch.object(arxiv, 'safe_session_get', side_effect=OSError('curl: (28) timed out')), \
                patch.object(arxiv, 'safe_get', return_value=response(PDF, headers={'Content-Type': 'application/pdf'})) as get, \
                patch.object(arxiv, 'save_pdf') as save, patch.object(arxiv, 'cached_pdf', return_value=False):
            self.assertTrue(arxiv.download_pdf('2401.00001v1', 'A title', self.folder, use_scrapling=True))
        self.assertEqual(get.call_count, 1)
        save.assert_called_once()

    # Packaging
    def archive(self, manifest, extra=()):
        path = self.folder / ('a%d.zip' % len(list(self.folder.glob('*.zip'))))
        with zipfile.ZipFile(path, 'w') as archive:
            if manifest is not None:
                archive.writestr('ipse-paper-research/package-manifest.json', json.dumps(manifest))
            for name in extra:
                archive.writestr(name, b'x')
        return path

    def test_verify_rejects_malformed_manifests_cleanly(self):
        manage = self.module('manage_skill')
        for manifest in (None, {'version': 'x'}, [], {'version': '2.2.11', 'files': {'a': {'bytes': '1'}}}):
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                manage.verify_archive(self.archive(manifest))

    def test_generic_home_does_not_reject_every_file(self):
        manage = self.module('manage_skill')
        with patch.object(manage.Path, 'home', return_value=Path(Path.cwd().anchor)):
            self.assertIsNone(manage._home_marker())
            self.assertTrue(manage.package_files(manage.ROOT))
        with patch.object(manage.Path, 'home', return_value=Path('/home/a')):
            marker = manage._home_marker()
            self.assertIsNone(marker.search('/home/abc/x'.casefold()))
            self.assertIsNotNone(marker.search(str(Path('/home/a')).casefold() + '/x'))

    def test_package_order_is_the_archive_path_text(self):
        manage = self.module('manage_skill')
        names = [path.relative_to(manage.ROOT).as_posix() for path in manage.package_files(manage.ROOT)]
        self.assertEqual(names, sorted(names, key=lambda name: (name.casefold(), name)))


if __name__ == '__main__':
    unittest.main()
