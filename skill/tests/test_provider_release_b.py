"""Offline release checks for complete provider metadata and nested HTML text."""
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import os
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
        MODULES = {name: importlib.import_module(name) for name in (
            'ieee_search', 'pubmed_search', 's2_search', 'springer_search',
            'tandf_search', 'wiley_search', 'research_records')}

try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML parser fixtures')


class ProviderReleaseB(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request',
            side_effect=AssertionError('Unexpected network in offline release test')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(patch('time.sleep'))

    @staticmethod
    def pubmed_xml(count=8, complete='Y'):
        authors = ''.join(f'<Author><LastName>Author{i}</LastName><ForeName>A</ForeName></Author>' for i in range(count))
        return ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article>'
                '<ArticleTitle>Complete author metadata</ArticleTitle>'
                f'<AuthorList CompleteYN="{complete}">{authors}</AuthorList>'
                '</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')

    def test_pubmed_retains_all_available_authors(self):
        row = MODULES['pubmed_search']._parse_pubmed_xml(self.pubmed_xml())[0]
        normalized = MODULES['research_records'].normalize_record(row, 'pubmed_search')
        self.assertEqual(len(normalized['authors']), 8)
        self.assertIn('A Author7', normalized['authors'])
        self.assertTrue(normalized['authors_complete'])

    def test_pubmed_source_incomplete_author_list_is_flagged(self):
        row = MODULES['pubmed_search']._parse_pubmed_xml(self.pubmed_xml(3, 'N'))[0]
        normalized = MODULES['research_records'].normalize_record(row, 'pubmed_search')
        self.assertFalse(normalized['authors_complete'])

    def test_nested_html_titles_and_abstracts(self):
        fixtures = {
            'ieee_search': '<div class="List-results-items"><h2><a href="/document/123">Nested <em>signal</em> study</a></h2></div>',
            'pubmed_search': '<article class="article-overview"><a data-article-id="123">Nested <em>signal</em> study</a><div class="abstract-content">Useful <b>signal</b> results</div></article>',
            's2_search': '<div data-test-id="paper-row"><h2><a href="/paper/title/abc">Nested <em>signal</em> study</a></h2><div class="cl-paper-abstract">Useful <b>signal</b> results</div></div>',
            'springer_search': '<li data-test="search-result-item"><h2><a href="/article/10.5555/fixture">Nested <em>signal</em> study</a></h2><p itemprop="description">Useful <b>signal</b> results</p></li>',
            'tandf_search': '<article class="search__result-item"><h3 class="art_title"><a href="/doi/full/10.5555/fixture">Nested <em>signal</em> study</a></h3><div class="abstract"><p>Useful <b>signal</b> results</p></div></article>',
            'wiley_search': '<li class="search__item"><h3 class="item__title"><a href="/doi/10.5555/fixture">Nested <em>signal</em> study</a></h3><div class="item__abstract">Useful <b>signal</b> results</div></li>',
        }
        for name, html in fixtures.items():
            with self.subTest(provider=name), patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)), patch.object(MODULES['pubmed_search'], 'fetch_details', return_value=[]):
                data = MODULES[name].search_scrapling('fixture', count=1)
                row = data[0] if isinstance(data, list) else data['results'][0]
                self.assertEqual(row['title'], 'Nested signal study')
                if name != 'ieee_search':
                    self.assertEqual(row['abstract'], 'Useful signal results')

    def test_s2_html_long_author_list_is_kept(self):
        authors = ''.join(f'<a>Author {i}</a>' for i in range(6))
        html = f'<div data-test-id="paper-row"><h2><a href="/paper/title/abc">Study</a></h2><div data-test-id="author-list">{authors}</div></div>'
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            row = MODULES['s2_search'].search_scrapling('fixture', count=1)['results'][0]
        record = MODULES['research_records'].normalize_record(row, 's2_search')
        self.assertEqual(len(record['authors']), 6)
        self.assertTrue(record['authors_complete'])

    def test_wiley_full_and_abstract_links_keep_doi(self):
        for route in ('', 'full/', 'abs/', 'pdf/'):
            with self.subTest(route=route):
                html = f'<li class="search__item"><h3 class="item__title"><a href="/doi/{route}10.5555/fixture">Study</a></h3></li>'
                with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
                    row = MODULES['wiley_search'].search_scrapling('fixture', count=1)['results'][0]
                self.assertEqual(row['doi'], '10.5555/fixture')


if __name__ == '__main__':
    unittest.main()
