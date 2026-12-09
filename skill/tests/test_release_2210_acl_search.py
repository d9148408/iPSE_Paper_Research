"""Offline checks for the 2.2.10 ACL Anthology Scrapling search parser.

The Anthology search page renders Google Programmable Search results
(`.gsc-webResult` rows with `.gs-title` links). These fixtures are synthetic
HTML read with `scrapling.parser.Selector`; no request leaves the machine.
"""
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import os
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests
try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML fixture tests')


def row(href, title, *, extra='', ctorig=None, css='gsc-webResult gsc-result'):
    original = f' data-ctorig="{ctorig}"' if ctorig else ''
    return (f'<div class="{css}"><div class="gs-webResult gs-result"><div class="gsc-thumbnail-inside">'
            f'<div class="gs-title"><a class="gs-title" href="{href}"{original} target="_top">{title}</a>'
            f'</div></div><div class="gs-bidi-start-align gs-snippet">{extra}</div></div></div>')


def page(*rows, ads=''):
    return ('<html><head><title>Search - ACL Anthology</title></head><body>'
            f'<div class="gsc-results-wrapper-visible">{ads}<div class="gsc-results gsc-webResult">'
            + ''.join(rows) + '</div></div></body></html>')


def detail(title, authors=('Ada Lovelace',), abstract='A study.', doi='', venue='Proceedings'):
    meta = f'<meta name="citation_title" content="{title}">' if title else '<h2 id="title">x</h2>'
    meta += ''.join(f'<meta name="citation_author" content="{a}">' for a in authors)
    if doi:
        meta += f'<meta name="citation_doi" content="{doi}">'
    meta += f'<meta name="citation_conference_title" content="{venue}">'
    return f'<html><head>{meta}</head><body><div class="acl-abstract"><h5>Abstract</h5><span>{abstract}</span></div></body></html>'


def reply(text):
    result = requests.Response()
    result.status_code = 200
    result.url = 'https://aclanthology.org/fixture/'
    result.headers['Content-Type'] = 'text/html; charset=utf-8'
    result._content = text.encode('utf-8')
    result._content_consumed = True
    return result


class AclGoogleSearch2210(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', folder / '.env'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request',
                                              side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(patch.object(socket, 'create_connection',
                                              side_effect=AssertionError('Unexpected connection')))
        self.stdout = self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.acl = importlib.import_module('acl_search')
        self.stack.enter_context(patch.object(self.acl.time, 'sleep'))
        self.details = {}
        self.fetched = []

    def get(self, url):
        self.fetched.append(url)
        paper_id = url.rstrip('/').rsplit('/', 1)[-1]
        value = self.details.get(paper_id)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise AssertionError('Unexpected detail request: ' + url)
        return reply(value)

    def search(self, html, count=10, **kwargs):
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)), \
                patch.object(self.acl, '_get', side_effect=self.get):
            return self.acl.search_scrapling('named entity recognition', count=count, **kwargs)

    def test_google_rows_become_article_records_with_details(self):
        self.details = {
            '2024.acl-long.12': detail('Named Entity Recognition at Scale', ('Ada Lovelace', 'Alan Turing'),
                                       'We study NER.', '10.18653/v1/2024.acl-long.12',
                                       'Proceedings of the 62nd Annual Meeting of the ACL'),
            'N19-1423': detail('BERT: Pre-training of Deep Bidirectional Transformers'),
        }
        html = page(row('https://aclanthology.org/2024.acl-long.12/',
                        '<b>Named Entity Recognition</b> at Scale - ACL Anthology'),
                    row('https://aclanthology.org/N19-1423.pdf', 'BERT: Pre-training of Deep ...'))
        data = self.search(html)
        self.assertEqual(data['total'], 2)
        first, second = data['results']
        self.assertEqual(first, {
            'paper_id': '2024.acl-long.12', 'title': 'Named Entity Recognition at Scale',
            'authors': ['Ada Lovelace', 'Alan Turing'], 'year': '2024',
            'venue': 'Proceedings of the 62nd Annual Meeting of the ACL',
            'doi': '10.18653/v1/2024.acl-long.12', 'abstract': 'We study NER.',
            'pdf_url': 'https://aclanthology.org/2024.acl-long.12.pdf',
            'acl_url': 'https://aclanthology.org/2024.acl-long.12/'})
        # A PDF hit resolves to its article; the detail page restores a cut title.
        self.assertEqual(second['paper_id'], 'N19-1423')
        self.assertEqual(second['title'], 'BERT: Pre-training of Deep Bidirectional Transformers')
        self.assertEqual(second['year'], '2019')
        self.assertEqual(self.fetched, ['https://aclanthology.org/2024.acl-long.12/',
                                        'https://aclanthology.org/N19-1423/'])
        self.assertNotIn('detail_errors', data)

    def test_ads_promotions_and_nonarticle_hits_are_skipped(self):
        self.details = {'2023.emnlp-main.5': detail('Kept')}
        ads = ('<div class="gsc-adBlock"><div class="gsc-webResult gsc-result">'
               '<a class="gs-title" href="https://aclanthology.org/2023.acl-long.7/">Ad</a></div></div>')
        html = page(
            row('https://aclanthology.org/2023.acl-long.8/', 'Promotion', css='gsc-webResult gsc-promotion'),
            row('https://aclanthology.org/people/ada-lovelace/', 'Ada Lovelace - ACL Anthology'),
            row('https://aclanthology.org/volumes/2023.emnlp-main/', 'Proceedings volume'),
            row('https://aclanthology.org/events/emnlp-2023/', 'EMNLP 2023'),
            row('https://aclanthology.org/2023.emnlp-main.0/', 'Front matter'),
            row('https://aclanthology.org/2023.emnlp-main.5.bib', 'BibTeX'),
            row('https://example.invalid/2023.emnlp-main.5/', 'Mirror'),
            row('https://aclanthology.org.example.invalid/2023.emnlp-main.5/', 'Lookalike host'),
            row('javascript:void(0)', 'Script'),
            row('https://aclanthology.org/2023.emnlp-main.5/', 'Kept'),
            row('https://aclanthology.org/2023.emnlp-main.5.pdf', 'Kept (PDF)'),
            '<div class="gsc-webResult gsc-result"><div class="gs-no-results-result">'
            '<div class="gs-snippet">No Results</div></div></div>',
            ads=ads)
        data = self.search(html)
        self.assertEqual([r['paper_id'] for r in data['results']], ['2023.emnlp-main.5'])
        self.assertEqual(self.fetched, ['https://aclanthology.org/2023.emnlp-main.5/'])

    def test_google_redirect_and_original_url_attributes_are_read(self):
        self.details = {'2022.naacl-main.3': detail('Via redirect'), '2021.eacl-main.4': detail('Via original')}
        redirect = ('https://www.google.com/url?q=https://aclanthology.org/2022.naacl-main.3/'
                    '&amp;sa=U&amp;ved=x&amp;usg=y')
        html = page(row(redirect, 'Via redirect'),
                    row('https://www.google.com/url?sa=t', 'Via original',
                        ctorig='https://aclanthology.org/2021.eacl-main.4/'))
        data = self.search(html)
        self.assertEqual([r['paper_id'] for r in data['results']], ['2022.naacl-main.3', '2021.eacl-main.4'])

    def test_search_title_is_kept_without_the_site_suffix_when_detail_has_none(self):
        self.details = {'2024.acl-short.2': detail('', authors=())}
        html = page(row('https://aclanthology.org/2024.acl-short.2/', 'A <em>short</em> paper | ACL Anthology'))
        result = self.search(html)['results'][0]
        self.assertEqual(result['title'], 'A short paper')
        self.assertEqual(result['authors'], [])

    def test_venue_and_year_filter_the_hosted_results(self):
        ids = ['2023.emnlp-main.5', '2023.findings-emnlp.3', '2023.acl-long.9', '2022.emnlp-main.1',
               'D18-1001', 'P18-1001', 'D19-1001']
        self.details = {pid: detail('T ' + pid) for pid in ids}
        html = page(*(row(f'https://aclanthology.org/{pid}/', pid) for pid in ids))
        cases = [
            ({'venue': 'emnlp', 'year': 2023}, ['2023.emnlp-main.5']),
            ({'venue': 'findings', 'year': 2023}, ['2023.findings-emnlp.3']),
            ({'venue': 'emnlp', 'year': 2018}, ['D18-1001']),
            ({'year': 2018}, ['D18-1001', 'P18-1001']),
            ({'venue': 'emnlp'}, ['2023.emnlp-main.5', '2022.emnlp-main.1', 'D18-1001', 'D19-1001']),
        ]
        for kwargs, expected in cases:
            with self.subTest(**kwargs):
                data = self.search(html, **kwargs)
                self.assertEqual([r['paper_id'] for r in data['results']], expected)
                for result in data['results']:
                    self.assertEqual(result['year'], self.acl._acl_id_year(result['paper_id']))

    def test_count_limits_detail_requests(self):
        ids = [f'2024.acl-long.{i}' for i in range(1, 6)]
        self.details = {pid: detail('T ' + pid) for pid in ids}
        data = self.search(page(*(row(f'https://aclanthology.org/{pid}/', pid) for pid in ids)), count=2)
        self.assertEqual([r['paper_id'] for r in data['results']], ids[:2])
        self.assertEqual(len(self.fetched), 2)

    def test_one_failed_detail_page_keeps_the_other_hit(self):
        self.details = {'2024.acl-long.1': detail('One'),
                        '2024.acl-long.2': requests.ConnectionError('fixture outage')}
        data = self.search(page(row('https://aclanthology.org/2024.acl-long.1/', 'One'),
                                row('https://aclanthology.org/2024.acl-long.2/', 'Two - ACL Anthology')))
        self.assertEqual([r['title'] for r in data['results']], ['One', 'Two'])
        self.assertEqual(data['results'][1]['authors'], '')
        self.assertEqual([e['paper_id'] for e in data['detail_errors']], ['2024.acl-long.2'])

    def test_all_failed_detail_pages_are_an_error(self):
        common = importlib.import_module('research_common')
        self.details = {'2024.acl-long.1': requests.ConnectionError('fixture outage')}
        with self.assertRaises(common.ResearchError):
            self.search(page(row('https://aclanthology.org/2024.acl-long.1/', 'One')))

    def test_no_article_rows_falls_back_to_the_standard_search(self):
        fallback = {'total': 0, 'scanned': 0, 'results': []}
        html = page(row('https://aclanthology.org/people/ada-lovelace/', 'Ada'),
                    '<div class="gsc-webResult gsc-result"><div class="gs-no-results-result">No Results</div></div>')
        for markup in (html, '<html><head><title>ACL Anthology</title></head><body>Loading</body></html>'):
            with self.subTest(markup=markup[:40]), \
                    patch.object(self.acl, 'search_papers', return_value=fallback) as standard:
                self.assertIs(self.search(markup, count=3, venue='acl', year=2024), fallback)
                standard.assert_called_once_with('named entity recognition', count=3, venue='acl', year=2024)
        self.assertEqual(self.fetched, [])

    def test_result_snippet_wording_is_not_read_as_a_challenge(self):
        self.details = {'2024.acl-long.1': detail('Access control')}
        html = page(row('https://aclanthology.org/2024.acl-long.1/', 'Access control',
                        extra='When access denied errors occur, verify you are human ...'))
        self.assertEqual(self.search(html)['results'][0]['paper_id'], '2024.acl-long.1')

    def test_detail_title_is_read_from_citation_metadata(self):
        self.details = {'2024.acl-long.1': detail('A  spaced\n title')}
        with patch.object(self.acl, '_get', side_effect=self.get):
            self.assertEqual(self.acl.parse_paper_detail('2024.acl-long.1')['title'], 'A spaced title')

    def test_result_container_is_not_read_as_a_row(self):
        self.details = {'2024.acl-long.2': detail('Second')}
        html = page(row('https://aclanthology.org/2024.acl-long.1/', 'Promotion', css='gsc-webResult gsc-promotion'),
                    row('https://aclanthology.org/2024.acl-long.2/', 'Second'))
        self.assertEqual([r['paper_id'] for r in self.search(html)['results']], ['2024.acl-long.2'])


if __name__ == '__main__':
    unittest.main()
