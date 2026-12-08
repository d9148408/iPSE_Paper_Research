"""Offline regressions for the items left open by the 2.2.8 reviews.

All fixtures are synthetic. No live provider, key or entitlement is tested.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

import test_release_228_followup as base
from test_release_228_lowmed import response

TITLE = base.TITLE
DOI = '10.1234/abc'


def selector(html):
    try:
        from scrapling.parser import Selector
    except ImportError:
        raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML fixture tests')
    return Selector(html)


class Identity228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module

    def evidence(self, page, expected):
        evidence = self.module('pdf_evidence')
        with patch.object(evidence, 'read_pdf', return_value=([page], 1)):
            return evidence.article_evidence(b'', expected)

    def test_title_match_needs_whole_words(self):
        expected = {'title': 'Process control of distillation columns Part I', 'authors': ['Ada Lovelace']}
        part_two = 'Process control of distillation columns Part II: Dynamics\nAda Lovelace\nAbstract: x'
        result = self.evidence(part_two, expected)
        self.assertEqual((result['title_match'], result['identity_status']), (False, 'needs_review'))
        part_one = part_two.replace('Part II: Dynamics', 'Part I')
        self.assertEqual(self.evidence(part_one, expected)['identity_status'], 'identity_verified')

    def test_title_and_author_without_identifier_must_head_page_one(self):
        expected = {'title': 'Robust Policy Learning for Security Games', 'authors': ['Bo An']}
        citing = ('Adaptive Patrol Scheduling under Uncertainty\nLaura Bianchi, Marco Rossi\n'
                  'Abstract We propose an adaptive approach.\n1 Introduction\n'
                  'Building on Robust Policy Learning for Security Games [4], we study patrols.')
        self.assertEqual(self.evidence(citing, expected)['identity_status'], 'needs_review')
        own = 'Robust Policy Learning for Security Games\nBo An1, Ada Lovelace2\n1 University\nAbstract We study.'
        self.assertEqual(self.evidence(own, expected)['identity_status'], 'identity_verified')

    def test_wrapped_titles_marks_and_masthead_words_still_verify(self):
        for title, page_title in (
                ('Cross-lingual Transfer Learning for Abstract Meaning Representation Parsing',
                 'Cross-lingual Transfer Learning for\nAbstract Meaning Representation Parsing'),
                ('Unsupervised Multilingual Keyword Extraction from Scientific Text',
                 'Unsupervised Multilingual\nKeyword Extraction from Scientific Text'),
                ('Deep Residual Learning for Image Recognition', 'Deep Residual Learning for Image Recognition¹'),
                ('Towards Automatic Generation of Comments on Source Code Changes',
                 'Towards Automatic Generation of\nComments on Source Code Changes'),
                ('Learning When to Reply to Customer Reviews Online',
                 'Learning When to\nReply to Customer Reviews Online')):
            with self.subTest(title=title):
                page = f'{page_title}\nAda Lovelace1\n1 University\nAbstract We study this.'
                result = self.evidence(page, {'title': title, 'authors': ['Ada Lovelace']})
                self.assertEqual((result['identity_status'], result['document_kind']),
                                 ('identity_verified', 'article_candidate'))

    def test_comments_and_replies_are_notices(self):
        expected = {'title': TITLE, 'authors': ['Ada Lovelace'], 'doi': DOI}
        body = f'{TITLE}\nAda Lovelace\nhttps://doi.org/{DOI}\nAbstract: x'
        for label in ('Comment on "', 'Reply to comment on ', "Authors' reply to ", 'Commentary: ',
                      'Response to: '):
            with self.subTest(label=label):
                self.assertEqual(self.evidence(label + body, expected)['document_kind'], 'notice')
        title = 'Comment networks in online communities'
        result = self.evidence(f'{title}\nAda Lovelace\nAbstract: x', {'title': title, 'authors': ['Ada Lovelace']})
        self.assertEqual(result['document_kind'], 'article_candidate')


class Exports228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module

    def record(self, source='crossref', **row):
        return self.module('research_records').normalize_record({'title': TITLE, **row}, source)

    def test_bibtex_keeps_identifiers_corporate_authors_and_unique_keys(self):
        export = self.module('research_records').export_records
        record = self.record(doi='10.1000/a_b%c#d', url='https://x.invalid/a_b?q=1%2F',
                             authors=['Food and Drug Administration', 'Ada Lovelace'])
        text = export([record, record], 'bibtex')
        self.assertIn('doi = {10.1000/a_b%c#d}', text)
        self.assertIn('url = {https://x.invalid/a_b?q=1%2F}', text)
        self.assertIn('author = {{Food and Drug Administration} and Ada Lovelace}', text)
        keys = [line.split('{', 1)[1].rstrip(',') for line in text.splitlines() if line.startswith('@')]
        self.assertEqual(len(keys), len(set(keys)))
        # BibTeX counts every brace, escaped or not: a stray one must stay balanced.
        braced = export([self.record(title='Sets {a, b without a close')], 'bibtex')
        title_line = next(line for line in braced.splitlines() if line.strip().startswith('title'))
        self.assertEqual(title_line.count('{'), title_line.count('}'))

    def test_journal_article_with_an_arxiv_copy_is_not_a_preprint(self):
        self.assertEqual(self.record(arxiv_id='2301.00001', doi='10.1000/j')['publication_version'], 'unknown')
        self.assertEqual(self.record(arxiv_id='2301.00001')['publication_version'], 'preprint')
        self.assertEqual(self.record(arxiv_id='2301.00001', doi='10.48550/arXiv.2301.00001')['publication_version'],
                         'preprint')

    def test_abstract_and_title_text(self):
        springer = self.module('springer_search')
        raw = {'h1': 'Abstract', 'p': ['<p>For k<1 and Re>2000 we find &alpha; &amp; more.</p>', '<p>Second.</p>']}
        self.assertEqual(springer._abstract_text(raw), 'For k<1 and Re>2000 we find α & more. Second.')
        abstract = self.module('provider_metadata').abstract_text
        self.assertEqual(abstract('<jats:p>Stable when T&lt;Tc and P&gt;Pc; see <xref>1</xref>.</jats:p>'),
                         'Stable when T<Tc and P>Pc; see 1 .')
        discovery = self.module('discovery_search')
        work = discovery.openalex_record({'id': 'W1', 'title': 'Growth of <i>E. coli</i> in H<sub>2</sub>O'})
        self.assertEqual(work['title'], 'Growth of E. coli in H2O')

    def test_sciencedirect_rows_list_each_author(self):
        elsevier = self.module('elsevier_search')
        card = ('<li class="ResultItem"><h2><a href="/science/article/pii/S0001">' + TITLE + '</a></h2>'
                '<ol class="Authors"><li><span class="author">Ada Lovelace</span></li>'
                '<li><span class="author">Bo An</span></li><li><span class="author">Xin Li</span></li>'
                '<li><span class="author">Xin Liu</span></li></ol></li>')
        page = selector(f'<html><head><title>Search</title></head><body><ol>{card}</ol></body></html>')
        from scrapling.fetchers import StealthyFetcher
        with patch.object(StealthyFetcher, 'fetch', return_value=page):
            data = elsevier.search_scrapling('columns', count=1)
        self.assertEqual(data['results'][0]['authors'], ['Ada Lovelace', 'Bo An', 'Xin Li', 'Xin Liu'])


class Queries228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module

    def test_arxiv_every_plain_word_is_searched_in_all_fields(self):
        terms = self.module('arxiv_download').arxiv_terms
        self.assertEqual(terms('deep learning'), 'all:deep AND all:learning')
        self.assertEqual(terms('"graph neural" networks'), 'all:"graph neural" AND all:networks')
        self.assertEqual(terms('ti:transformer AND au:smith'), '(ti:transformer AND au:smith)')
        self.assertEqual(terms('graph neural networks (GNN)'),
                         'all:graph AND all:neural AND all:networks AND all:GNN')
        self.assertEqual(terms('COVID-19: -negation'), 'all:COVID-19: AND all:negation')
        arxiv = self.module('arxiv_download')
        seen = {}

        def fetch(url, params=None, **kwargs):
            seen.update(params)
            return response(body=b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>')

        with patch.object(arxiv, 'safe_get', side_effect=fetch):
            arxiv.search_arxiv_api('deep learning', count=1, category='cs.LG', year=2020)
        self.assertEqual(seen['search_query'],
                         '(cat:cs.LG AND all:deep AND all:learning) AND submittedDate:[202001010000 TO 202012312359]')

    def test_core_and_springer_group_or_queries_before_the_year(self):
        core = self.module('core_search')
        seen = []
        with patch.object(core, '_core_page', side_effect=lambda params: seen.append(params['q']) or
                          response(body={'totalHits': 0, 'results': []})):
            core.search_core('a OR b', count=1, year=2020)
        self.assertEqual(seen, ['(a OR b) AND yearPublished:2020'])
        springer = self.module('springer_search')
        asked = []
        with patch.object(springer, '_springer_page', side_effect=lambda url, key, label, q, size, start:
                          asked.append(q) or ([], 0)):
            springer._springer_records('https://api.invalid', 'k', 'Meta API', 'a OR b', 1, 2020)
        self.assertEqual(asked, ['(a OR b) datefrom:2020-01-01 dateto:2020-12-31'])

    def test_scopus_date_sort_uses_cover_date(self):
        elsevier = self.module('elsevier_search')
        seen = {}
        reply = response(body={'search-results': {'opensearch:totalResults': '0', 'entry': []}})
        with patch.object(elsevier, 'safe_get', side_effect=lambda *a, params=None, **k: seen.update(params) or reply):
            elsevier.search_scopus('x', count=1, sort='date')
        self.assertEqual(seen['sort'], 'coverDate')

    def test_acl_stopwords_do_not_count_as_matches(self):
        acl = self.module('acl_search')
        titles = [('2024.acl-1', 'On the weather of a city'), ('2024.acl-2', 'Transformers for parsing')]
        with patch.object(acl, 'get_titles_from_event', return_value=titles), \
                patch.object(acl, 'parse_paper_detail', return_value={'authors': ['Ada Lovelace']}):
            data = acl.search_papers('the transformers of a parser', count=5, venue='acl', year=2024)
        self.assertEqual([row['title'] for row in data['results']], ['Transformers for parsing'])


class Stability228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider

    def test_malformed_unpaywall_locations_are_skipped(self):
        common = self.module('research_common')
        data = {'best_oa_location': None, 'oa_locations': [None, 'x', {'url_for_pdf': 7},
                                                            {'url_for_pdf': 'https://x.invalid/a.pdf'}]}
        # A non-text URL field is dropped from its location; the location stays.
        self.assertEqual(common.oa_locations(data), [{}, {'url_for_pdf': 'https://x.invalid/a.pdf'}])
        self.assertEqual(common.oa_locations({'oa_locations': None}), [])
        unpaywall = self.module('unpaywall')
        body = {'doi': DOI, 'title': TITLE, 'is_oa': True, 'oa_locations': None, 'z_authors': []}
        with patch.object(unpaywall, 'UNPAYWALL_EMAIL', 'fixture@example.invalid'), \
                patch.object(unpaywall, 'safe_get', return_value=response(body=body)):
            result = unpaywall.query_unpaywall(DOI)
        self.assertEqual((result['found'], result['all_pdf_count']), (True, 0))
        # A 200 reply that is not JSON is that DOI's error, not a crash.
        common = self.module('research_common')
        with patch.object(unpaywall, 'UNPAYWALL_EMAIL', 'fixture@example.invalid'), \
                patch.object(unpaywall, 'safe_get', return_value=response(body=b'<html>busy</html>')), \
                self.assertRaises(common.ResearchError):
            unpaywall.query_unpaywall(DOI)

    def test_one_malformed_record_keeps_the_others(self):
        common = self.module('research_common')
        springer = self.module('springer_search')
        records = [{'title': 'Good', 'doi': '10.1007/x', 'creators': None}, {'title': 'Also', 'creators': [None]}, 'x']
        with patch.object(springer, '_springer_records', return_value=(records, 3, '')), \
                self.assertRaises(common.ResearchError):
            springer.search_springer_api('q', count=3)
        captured = self.module('research_cli').STATE
        elsevier = self.module('elsevier_search')
        entries = [{'dc:title': 'Good', 'prism:doi': None}, {'dc:title': None}]
        reply = response(body={'search-results': {'opensearch:totalResults': '2', 'entry': entries}})
        with patch.object(elsevier, 'safe_get', return_value=reply), self.assertRaises(common.ResearchError) as caught:
            elsevier.search_scopus('q', count=2)
        self.assertIn('1 usable record(s) retained', str(caught.exception))
        self.assertIsNotNone(captured)

    def test_utf8_redirect_location_is_encoded_once(self):
        common = self.module('research_common')
        asked = []

        def requester(url, **kwargs):
            asked.append(url)
            if len(asked) == 1:
                return response(302, b'', {'Location': '/論文.pdf'.encode('utf-8').decode('latin-1')},
                                url=url)
            return response(200, b'%PDF', url=url)

        common.redirect_request(requester, 'https://example.invalid/start')
        self.assertEqual(requests.Request('GET', asked[1]).prepare().url,
                         'https://example.invalid/%E8%AB%96%E6%96%87.pdf')

    def test_package_refuses_run_evidence(self):
        manage = self.module('manage_skill')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'scripts' / 'paper_results').mkdir(parents=True)
            (root / 'SKILL.md').write_text('skill', encoding='utf-8')
            (root / 'scripts' / 'paper_results' / 'run-20260101T000000Z-abc.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Run evidence'):
                manage.package_files(root)

    def test_ieee_search_without_matches_is_empty(self):
        ieee = self.module('ieee_search')
        with patch.object(ieee, 'IEEE_API_KEY', 'fixture'), \
                patch.object(ieee, 'safe_get', return_value=response(body={'total_records': 0})):
            self.assertEqual(ieee.search_ieee_api('nothing', count=1)['results'], [])


if __name__ == '__main__':
    unittest.main()
