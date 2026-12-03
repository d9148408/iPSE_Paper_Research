"""Offline behavior and boundary checks for the seven 2.2.1 provider repairs."""
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import json
import os
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader

_config = tempfile.TemporaryDirectory()
with patch.object(env_loader, 'ENV_FILE', Path(_config.name) / '.env'):
    env_loader.ENV_FILE.write_text('UNPAYWALL_EMAIL=test@example.invalid\n', encoding='utf-8')
    with patch.dict(os.environ):
        M = {name: importlib.import_module(name) for name in (
            'acl_search', 'pubmed_search', 'springer_search', 'elsevier_search',
            'hf_search', 'tandf_search', 'wiley_search', 'research_common',
            'research_cli', 'research_records')}
C = M['research_common']
R = M['research_records']

try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML parser fixtures')


def response(data=None, text=None, status=200, url='https://fixture.invalid/metadata', headers=None):
    result = requests.Response()
    result.status_code = status
    result.url = url
    result.headers.update(headers or {})
    result._content = text.encode() if text is not None else json.dumps(data or {}).encode()
    result._content_consumed = True
    return result


class ProviderRepairs221(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.output = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        self.stack.enter_context(patch('time.sleep'))
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request',
            side_effect=AssertionError('Unexpected HTTP in offline provider test')))
        self.stack.enter_context(patch.object(socket, 'create_connection',
            side_effect=AssertionError('Unexpected connection in offline provider test')))
        C.DOWNLOAD_RESULTS.clear()
        C.DEFERRED_RETRIES.clear()
        C._RETRY_NOT_BEFORE.clear()
        C.SETTINGS.update(version_policy='any', max_bytes=100 * 1024 * 1024)
        M['research_cli'].STATE.clear()
        M['research_cli'].METADATA.clear()
        self.stack.enter_context(patch.object(C, 'download_oa_fallback', return_value=False))

    def scrape(self, provider, html):
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            result = M[provider].search_scrapling('study', count=1)
        return result[0] if isinstance(result, list) else result['results'][0]

    def test_acl_native_and_scrapling_preserve_inline_title_words(self):
        html = '<span class="d-block"><strong><a href="/2024.acl-long.1/">A study of <em>catalytic</em> control</a></strong></span>'
        with patch.object(M['acl_search'], '_get', return_value=response(text=html)):
            native = M['acl_search'].get_titles_from_event('acl', 2024)
        scraped = self.scrape('acl_search', html)
        self.assertEqual(native, [('2024.acl-long.1', 'A study of catalytic control')])
        self.assertEqual(scraped['title'], native[0][1])

    def test_acl_native_abstract_and_author_keep_word_boundaries(self):
        html = '<meta name="citation_title" content="Study"><a href="/people/a/">Alice <b>Author</b></a><div class="acl-abstract">Abstract<p>A study of <b>catalytic</b> control.</p></div>'
        with patch.object(M['acl_search'], '_get', return_value=response(text=html)):
            row = M['acl_search'].parse_paper_detail('2024.acl-long.1')
        self.assertEqual(row['authors'], ['Alice Author'])
        self.assertEqual(row['abstract'], 'A study of catalytic control.')

    def test_acl_does_not_strip_abstract_word_inside_content(self):
        for body, expected in (('Useful Abstract methods.', 'Useful Abstract methods.'),
                               ('Abstractness matters.', 'Abstractness matters.'), ('', '')):
            with self.subTest(body=body):
                html = '<meta name="citation_title" content="Study"><div class="acl-abstract">' + body + '</div>'
                with patch.object(M['acl_search'], '_get', return_value=response(text=html)):
                    self.assertEqual(M['acl_search'].parse_paper_detail('2024.acl-long.1')['abstract'], expected)

    @staticmethod
    def pubmed_xml(pmid='123', count=7, complete='Y'):
        authors = ''.join(f'<Author><LastName>Author{i}</LastName><ForeName>A</ForeName></Author>' for i in range(count))
        return ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>' + pmid + '</PMID><Article>'
                '<ArticleTitle>Complete study</ArticleTitle>'
                f'<AuthorList CompleteYN="{complete}">{authors}</AuthorList>'
                '<Abstract><AbstractText Label="BACKGROUND">Full background.</AbstractText>'
                '<AbstractText Label="RESULTS">Complete result.</AbstractText>'
                '<AbstractText Label="CONCLUSIONS">Complete conclusion.</AbstractText></Abstract>'
                '<ELocationID EIdType="doi">10.5555/pubmed</ELocationID>'
                '</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')

    @staticmethod
    def pubmed_html(pmid='123'):
        return (f'<article class="article-overview"><a data-article-id="{pmid}">Preview study</a>'
                '<span class="authors-list-item">Alice A</span><span class="authors-list-item">Bob B</span>'
                '<div class="abstract-content">BACKGROUND: Short preview...</div></article>')

    def pubmed_row(self, xml):
        with patch.object(M['pubmed_search'], '_get', return_value=response(text=xml)):
            return self.scrape('pubmed_search', self.pubmed_html())

    def test_pubmed_scrapling_uses_efetch_complete_authors_and_sections(self):
        row = self.pubmed_row(self.pubmed_xml())
        normalized = R.normalize_record(row, 'pubmed_search')
        self.assertEqual(normalized['authors'], [f'A Author{i}' for i in range(7)])
        self.assertTrue(normalized['authors_complete'])
        self.assertEqual(row['title'], 'Complete study')
        self.assertEqual(normalized['abstract'], 'BACKGROUND: Full background.\n\nRESULTS: Complete result.\n\nCONCLUSIONS: Complete conclusion.')

    def test_pubmed_keeps_html_and_efetch_source_differences(self):
        row = self.pubmed_row(self.pubmed_xml())
        evidence = R.normalize_record(row, 'pubmed_search')['sources'][0]['record']['source_metadata']
        self.assertEqual(evidence['pubmed_html']['authors'], 'Alice A, Bob B')
        self.assertEqual(evidence['pubmed_html']['abstract'], 'BACKGROUND: Short preview...')
        self.assertIn('Complete conclusion.', evidence['pubmed_efetch']['provider_record']['xml'])

    def test_pubmed_incomplete_efetch_remains_incomplete_after_merge(self):
        row = self.pubmed_row(self.pubmed_xml(count=3, complete='N'))
        normalized = R.normalize_record(row, 'pubmed_search')
        self.assertEqual(len(normalized['authors']), 3)
        self.assertFalse(normalized['authors_complete'])

    def test_pubmed_wrong_efetch_pmid_cannot_replace_preview(self):
        with self.assertRaisesRegex(C.ResearchError, 'PMIDs'):
            self.pubmed_row(self.pubmed_xml(pmid='999'))

    def test_pubmed_no_efetch_preview_cannot_claim_complete_authors(self):
        with patch.object(M['pubmed_search'], 'fetch_details', return_value=[]):
            row = self.scrape('pubmed_search', self.pubmed_html())
        self.assertEqual(row['abstract'], 'BACKGROUND: Short preview...')
        self.assertFalse(R.normalize_record(row, 'pubmed_search')['authors_complete'])

    def test_pubmed_missing_authors_do_not_inherit_preview_completeness(self):
        row = self.pubmed_row(self.pubmed_xml(count=0))
        self.assertEqual(row['authors'], [])
        self.assertFalse(R.normalize_record(row, 'pubmed_search')['authors_complete'])
        self.assertEqual(row['source_metadata']['pubmed_html']['authors'], 'Alice A, Bob B')

    def springer_row(self, route, record):
        payload = {'records': [record], 'result': [{'total': '1'}]}
        with patch.object(M['springer_search'], 'safe_get', return_value=response(payload)):
            return getattr(M['springer_search'], route)('study', count=1)['results'][0]

    def test_springer_both_apis_preserve_comma_names_as_two_authors(self):
        source = {'title': 'Study', 'creators': [{'creator': 'Smith, Alice'}, {'creator': 'Jones, Bob'}]}
        for route in ('search_springer_oa', 'search_springer_api'):
            with self.subTest(route=route):
                row = self.springer_row(route, source)
                normalized = R.normalize_record(row, 'springer_search')
                self.assertEqual(normalized['authors'], ['Smith, Alice', 'Jones, Bob'])
                self.assertTrue(normalized['authors_complete'])
                self.assertEqual(normalized['sources'][0]['record']['provider_record'], source)

    def test_springer_preserves_all_available_creators(self):
        source = {'title': 'Study', 'creators': [{'creator': f'Author{i}, A'} for i in range(8)]}
        for route in ('search_springer_oa', 'search_springer_api'):
            row = self.springer_row(route, source)
            self.assertEqual(len(R.normalize_record(row, 'springer_search')['authors']), 8)

    def test_springer_missing_creator_cannot_claim_complete_authors(self):
        for creators in ([], [{'creator': 'Smith, Alice'}, {'creator': ''}]):
            for route in ('search_springer_oa', 'search_springer_api'):
                row = self.springer_row(route, {'title': 'Study', 'creators': creators})
                self.assertFalse(R.normalize_record(row, 'springer_search')['authors_complete'])

    def test_springer_meta_preserves_pdf_and_html_links(self):
        links = [{'format': 'pdf', 'value': 'https://cdn.example.invalid/article.pdf'},
                 {'format': 'html', 'value': 'https://publisher.example.invalid/article'}]
        row = self.springer_row('search_springer_api', {'title': 'Study', 'url': links})
        self.assertEqual(row['pdf_link'], links[0]['value'])
        self.assertEqual(row['springer_url'], links[1]['value'])
        self.assertEqual(row['provider_record']['url'], links)

    def test_springer_meta_does_not_invent_pdf_from_html_or_unsafe_link(self):
        for links in ([], [{'format': 'html', 'value': 'https://example.invalid/paper.pdf'}],
                      [{'format': 'pdf', 'value': 'javascript:invalid'}]):
            with self.subTest(links=links):
                row = self.springer_row('search_springer_api', {'title': 'Study', 'url': links})
                self.assertEqual(row['pdf_link'], '')

    def test_springer_meta_pdf_is_the_first_download_candidate(self):
        link = 'https://cdn.example.invalid/supplied.pdf'
        row = self.springer_row('search_springer_api', {'title': 'Study', 'doi': '10.5555/study',
            'url': [{'format': 'pdf', 'value': link}]})
        module = M['springer_search']
        with patch.object(module, 'cached_pdf', return_value=False), patch.object(module, 'save_pdf') as save, \
             patch.object(module, 'safe_get', return_value=response(text='%PDF fixture', url=link)) as get:
            self.assertTrue(module.download_pdf(row['doi'], row['title'], row['is_oa'], row['pdf_link'], self.output))
        self.assertEqual(get.call_args.args[0], link)
        self.assertEqual(save.call_args.kwargs['source_url'], link)

    def scopus_row(self, creator='Smith, Alice', single=False):
        entry = {'dc:title': 'Study', 'prism:doi': '10.1016/study'}
        if creator is not None:
            entry['dc:creator'] = creator
        payload = {'search-results': {'opensearch:totalResults': '1', 'entry': [entry]}}
        with patch.object(M['elsevier_search'], 'safe_get', return_value=response(payload)):
            row = (M['elsevier_search'].search_scopus_by_doi('10.1016/study') if single
                   else M['elsevier_search'].search_scopus('study', count=1)['results'][0])
        return row

    def test_scopus_search_first_creator_is_incomplete(self):
        row = self.scopus_row()
        normalized = R.normalize_record(row, 'elsevier_search')
        self.assertEqual(normalized['authors'], ['Smith, Alice'])
        self.assertFalse(normalized['authors_complete'])
        self.assertEqual(row['provider_record']['dc:creator'], 'Smith, Alice')

    def test_scopus_doi_first_creator_is_incomplete(self):
        row = self.scopus_row(single=True)
        normalized = R.normalize_record(row, 'elsevier_search')
        self.assertEqual(normalized['authors'], ['Smith, Alice'])
        self.assertFalse(normalized['authors_complete'])

    def test_scopus_missing_first_creator_does_not_invent_author(self):
        for single in (False, True):
            normalized = R.normalize_record(self.scopus_row(None, single), 'elsevier_search')
            self.assertEqual(normalized['authors'], [])
            self.assertFalse(normalized['authors_complete'])

    def hf_row(self, route, paper):
        payload = [{'paper': paper}]
        with patch.object(M['hf_search'], 'safe_get', return_value=response(payload)):
            return getattr(M['hf_search'], route)(*(['study'] if route == 'search_hf_papers' else []), count=1)['results'][0]

    def test_hf_search_maps_original_summary_to_abstract(self):
        paper = {'id': '2401.12345', 'title': 'Study', 'summary': 'Original\nabstract', 'ai_summary': 'AI rewrite'}
        row = self.hf_row('search_hf_papers', paper)
        self.assertEqual(R.normalize_record(row, 'hf_search')['abstract'], 'Original abstract')
        self.assertEqual(row['summary'], row['abstract'])
        self.assertEqual(row['provider_record']['paper'], paper)

    def test_hf_daily_maps_original_summary_to_abstract(self):
        row = self.hf_row('get_daily_papers', {'id': '2401.12345', 'title': 'Study', 'summary': 'Daily abstract'})
        self.assertEqual(R.normalize_record(row, 'hf_search')['abstract'], 'Daily abstract')

    def test_hf_ai_summary_never_becomes_article_abstract(self):
        for route in ('search_hf_papers', 'get_daily_papers'):
            row = self.hf_row(route, {'id': '2401.12345', 'title': 'Study', 'ai_summary': 'Generated rewrite'})
            self.assertEqual(R.normalize_record(row, 'hf_search')['abstract'], '')
            self.assertEqual(row['ai_summary'], 'Generated rewrite')

    def test_hf_scrapling_summary_reaches_canonical_abstract(self):
        row = self.scrape('hf_search', '<article><h3><a href="/papers/2401.12345">Study</a></h3><p class="abstract">Useful <b>signal</b> results.</p></article>')
        self.assertEqual(R.normalize_record(row, 'hf_search')['abstract'], 'Useful signal results.')
        self.assertEqual(row['abstract'], row['summary'])

    PUBLISHERS = {'springer_search': 'https://link.springer.com',
                  'tandf_search': 'https://www.tandfonline.com',
                  'wiley_search': 'https://onlinelibrary.wiley.com'}

    def publisher_download(self, name, first_url, request):
        module = M[name]
        # Real safe_get/retry/origin logic; mock only the network and PDF validation boundary.
        with patch.object(module, 'cached_pdf', return_value=False), patch.object(module, 'save_pdf') as save, \
             patch.object(requests, 'get', side_effect=request) as get:
            success = module.download_pdf('10.5555/study', 'Study', True, first_url, self.output / name)
        return success, get, save

    def test_publishers_continue_after_cross_origin_candidate_403(self):
        for name in self.PUBLISHERS:
            with self.subTest(provider=name):
                calls = []
                def request(url, **kwargs):
                    calls.append(url)
                    return response(text='%PDF fixture' if len(calls) > 1 else '',
                                    status=403 if len(calls) == 1 else 200, url=url)
                success, get, save = self.publisher_download(name, 'https://first.invalid/a.pdf', request)
                self.assertTrue(success)
                self.assertEqual(get.call_count, 2)
                self.assertTrue(calls[1].startswith(self.PUBLISHERS[name]))
                self.assertEqual(save.call_args.kwargs['source_url'], calls[1])

    def test_publishers_continue_after_same_origin_candidate_403(self):
        for name, origin in self.PUBLISHERS.items():
            with self.subTest(provider=name):
                calls = []
                def request(url, **kwargs):
                    calls.append(url)
                    return response(text='%PDF fixture', status=403 if len(calls) == 1 else 200, url=url)
                success, get, save = self.publisher_download(name, origin + '/denied.pdf', request)
                self.assertTrue(success)
                self.assertEqual(get.call_count, 2)
                self.assertEqual(save.call_count, 1)

    def test_publishers_all_403_fail_without_saving(self):
        for name in self.PUBLISHERS:
            with self.subTest(provider=name):
                success, get, save = self.publisher_download(name, 'https://first.invalid/a.pdf',
                    lambda url, **kwargs: response(status=403, url=url))
                self.assertFalse(success)
                self.assertEqual(get.call_count, 3 if name == 'springer_search' else 4)
                self.assertEqual(save.call_count, 0)

    def test_publishers_retry_after_blocks_same_origin_candidates(self):
        for name, origin in self.PUBLISHERS.items():
            with self.subTest(provider=name):
                C._RETRY_NOT_BEFORE.clear()
                success, get, save = self.publisher_download(name, origin + '/limited.pdf',
                    lambda url, **kwargs: response(status=429, url=url, headers={'Retry-After': '120'}))
                self.assertFalse(success)
                self.assertEqual(get.call_count, 1)
                self.assertEqual(save.call_count, 0)
                self.assertIn(C._origin(origin), C._RETRY_NOT_BEFORE)

    def test_publishers_retry_after_keeps_other_origin_available(self):
        for name in self.PUBLISHERS:
            with self.subTest(provider=name):
                C._RETRY_NOT_BEFORE.clear()
                def request(url, **kwargs):
                    return (response(status=429, url=url, headers={'Retry-After': '120'})
                            if url.startswith('https://first.invalid/') else response(text='%PDF fixture', url=url))
                success, get, save = self.publisher_download(name, 'https://first.invalid/a.pdf', request)
                self.assertTrue(success)
                self.assertEqual(get.call_count, 2)
                self.assertEqual(save.call_count, 1)

    def test_publishers_non_pdf_candidate_never_reaches_save(self):
        for name in self.PUBLISHERS:
            with self.subTest(provider=name):
                success, get, save = self.publisher_download(name, 'https://first.invalid/a.pdf',
                    lambda url, **kwargs: response(text='<html>Access page</html>', url=url, headers={'Content-Type': 'text/html'}))
                self.assertFalse(success)
                self.assertEqual(save.call_count, 0)


if __name__ == '__main__':
    unittest.main()
