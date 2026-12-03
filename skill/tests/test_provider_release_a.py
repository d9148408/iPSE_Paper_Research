"""Offline regressions for preserved HTML metadata and publisher identifiers."""
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import os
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


class ProviderReleaseA(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', folder / '.env'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))

    def search(self, module, html, **kwargs):
        provider = importlib.import_module(module)
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            return provider.search_scrapling('catalytic', count=1, **kwargs)

    def test_acl_modern_and_legacy_identifiers_remain_downloadable(self):
        for paper_id in ('N19-1423', '2024.acl-long.1'):
            with self.subTest(paper_id=paper_id):
                row = self.search('acl_search', '<span class="d-block"><strong>'
                    f'<a href="/{paper_id}/?source=search">A study</a></strong></span>')['results'][0]
                self.assertEqual(row['paper_id'], paper_id)
                self.assertEqual(row['pdf_url'], f'https://aclanthology.org/{paper_id}.pdf')

    def test_acl_nonarticle_link_does_not_create_pdf_identity(self):
        row = self.search('acl_search', '<span class="d-block"><strong>'
            '<a href="/people/author/">Author</a></strong></span>')['results'][0]
        self.assertEqual(row['paper_id'], '')
        self.assertEqual(row['pdf_url'], '')

    def test_nested_markup_preserves_complete_titles(self):
        title = 'A study of <em>catalytic</em> control'
        cases = {
            'acl_search': f'<span class="d-block"><strong><a href="/2024.acl-long.1/">{title}</a></strong></span>',
            'arxiv_download': f'<li class="arxiv-result"><p class="title">{title}</p><a href="https://arxiv.org/abs/2401.12345">arXiv</a></li>',
            'core_search': f'<article><a href="/works/12345">{title}</a></article>',
            'elsevier_search': f'<li class="result-list-item"><h2><a href="/science/article/pii/S1234567890123456">{title}</a></h2></li>',
            'gscholar_search': f'<div class="gs_r gs_or"><h3 class="gs_rt"><a href="https://fixture.invalid/paper">{title}</a></h3></div>',
            'hf_search': f'<article><h3><a href="/papers/2401.12345">{title}</a></h3></article>',
        }
        for module, html in cases.items():
            with self.subTest(module=module):
                row = self.search(module, html)['results'][0]
                self.assertEqual(row['title'], 'A study of catalytic control')

    def test_nested_markup_preserves_complete_abstracts(self):
        abstract = 'A study of <b>catalytic</b> control.'
        cases = {
            'arxiv_download': (f'<li class="arxiv-result"><p class="title">A study</p><span class="abstract-full">{abstract}</span></li>', 'abstract'),
            'elsevier_search': (f'<li class="result-list-item"><h2><a href="/science/article/pii/S1234">A study</a></h2><div class="result-snippet">{abstract}</div></li>', 'abstract'),
            'gscholar_search': (f'<div class="gs_r gs_or"><h3 class="gs_rt"><a href="https://fixture.invalid/paper">A study</a></h3><div class="gs_rs">{abstract}</div></div>', 'abstract'),
            'hf_search': (f'<article><h3><a href="/papers/2401.12345">A study</a></h3><p class="abstract">{abstract}</p></article>', 'summary'),
        }
        for module, (html, key) in cases.items():
            with self.subTest(module=module):
                self.assertEqual(self.search(module, html)['results'][0][key], 'A study of catalytic control.')

    def test_elsevier_span_title_retains_anchor_pii(self):
        html = '<li class="result-list-item"><a href="/science/article/pii/S0957417424001234">' \
               '<span class="result-list-title-link">A <em>catalytic</em> study</span></a></li>'
        row = self.search('elsevier_search', html)['results'][0]
        self.assertEqual(row['pii'], 'S0957417424001234')
        self.assertEqual(row['sd_url'], 'https://www.sciencedirect.com/science/article/pii/S0957417424001234')
        self.assertEqual(row['doi'], '')

    def test_arxiv_summary_uses_total_instead_of_first_page_offset(self):
        html = '<h1 class="title">Showing 1–50 of <strong>1,104</strong> results for all: catalytic</h1>' \
               '<li class="arxiv-result"><p class="title">A study</p>' \
               '<p class="is-size-7">Submitted <strong>14 January 2024</strong></p></li>'
        result = self.search('arxiv_download', html, year=2024)
        self.assertEqual(result['total'], 1104)
        self.assertEqual(result['results'][0]['year'], '2024')

    def test_hf_truncated_author_list_is_marked_in_exports(self):
        import research_records
        authors = ''.join(f'<span class="author">Author {i}</span>' for i in range(6))
        row = self.search('hf_search', '<article><h3><a href="/papers/2401.12345">A study</a></h3>' + authors + '</article>')['results'][0]
        normalized = research_records.normalize_record(row, 'hf_search')
        self.assertEqual(row['authors'], [f'Author {i}' for i in range(5)])
        self.assertTrue(row['authors_truncated'])
        self.assertFalse(row['authors_complete'])
        self.assertFalse(normalized['authors_complete'])

    def test_core_embedded_json_authors_are_names_not_python_representations(self):
        import json
        import core_search
        payload = {'results': [{'id': 123, 'title': 'A study',
                                'authors': [{'name': 'Alice Author'}, {'name': 'Bob Author'}]}]}
        page = Selector('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + '</script>')
        row = core_search._extract_json_from_page(page, count=1)[0]
        self.assertEqual(row['authors'], ['Alice Author', 'Bob Author'])


if __name__ == '__main__':
    unittest.main()
