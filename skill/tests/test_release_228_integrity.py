"""Offline regressions for article identifiers, authors, dedup, caches and masking."""
from pathlib import Path
import contextlib
import importlib
from io import BytesIO, StringIO
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests
from pypdf import PdfWriter

NAMES = [f'Given{i} Family{i}' for i in range(8)]
TITLE = 'Dynamic optimisation of reactive distillation columns'


def response(text):
    reply = requests.Response()
    reply.status_code = 200
    reply._content = text.encode('utf-8')
    reply._content_consumed = True
    return reply


def pdf_bytes(width):
    writer, stream = PdfWriter(), BytesIO()
    writer.add_blank_page(width, 200)
    writer.write(stream)
    return stream.getvalue()


class Release228(unittest.TestCase):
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

    def module(self, name):
        return importlib.import_module(name)

    def record(self, **row):
        base = {'title': TITLE, 'authors': ['Ada Lovelace'], 'year': 2024}
        return self.module('research_records').normalize_record({**base, **row}, 'fixture')

    # PubMed: only the article's own identifier list may describe the article.
    def pubmed(self, own_ids):
        xml = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article>'
               f'<ArticleTitle>{TITLE}</ArticleTitle></Article></MedlineCitation><PubmedData>'
               '<ReferenceList><Reference><ArticleIdList>'
               '<ArticleId IdType="doi">10.1000/cited</ArticleId>'
               '<ArticleId IdType="pmc">PMC999</ArticleId>'
               f'</ArticleIdList></Reference></ReferenceList><ArticleIdList>{own_ids}</ArticleIdList>'
               '</PubmedData></PubmedArticle></PubmedArticleSet>')
        return self.module('pubmed_search')._parse_pubmed_xml(xml)[0]

    def test_pubmed_never_adopts_identifiers_of_cited_references(self):
        row = self.pubmed('<ArticleId IdType="pubmed">111</ArticleId>')
        self.assertEqual((row['doi'], row['pmc_id'], row['pdf_url'], row['pmc_url']), ('', '', '', ''))

    def test_pubmed_keeps_own_identifiers_listed_after_references(self):
        row = self.pubmed('<ArticleId IdType="doi">10.1000/own</ArticleId>'
                          '<ArticleId IdType="pmc">PMC111</ArticleId>')
        self.assertEqual((row['doi'], row['pmc_id']), ('10.1000/own', 'PMC111'))

    # Authors: every supplied person reaches the record and the exports.
    def assert_all_authors(self, row, source):
        records = self.module('research_records')
        record = records.normalize_record(row, source)
        self.assertEqual(record['authors'], NAMES)
        self.assertTrue(record['authors_complete'])
        bibtex = records.export_records([record], 'bibtex')
        self.assertIn(NAMES[-1], bibtex)
        self.assertEqual(records.export_records([record], 'ris').count('AU  - '), len(NAMES))

    def atom(self):
        authors = ''.join(f'<author><name>{name}</name></author>' for name in NAMES)
        return ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2401.00001v1</id>'
                f'<title>{TITLE}</title><published>2024-01-01T00:00:00Z</published>'
                f'<summary>s</summary>{authors}</entry></feed>')

    def test_arxiv_search_and_single_lookup_keep_every_author(self):
        arxiv = self.module('arxiv_download')
        with patch.object(arxiv, 'safe_get', return_value=response(self.atom())):
            data = arxiv.search_arxiv_api('study', count=1)
            self.assert_all_authors(data['results'][0], 'arxiv_download')
            self.assert_all_authors(arxiv.get_by_arxiv_id('2401.00001'), 'arxiv_download')
        arxiv.print_results(data)
        self.assertIn(NAMES[4] + ' et al.', self.stdout.getvalue())
        self.assertNotIn(NAMES[5], self.stdout.getvalue())

    def test_api_parsers_keep_every_author(self):
        people = [{'name': name} for name in NAMES]
        rows = {
            's2_search': self.module('s2_search')._parse_paper(
                {'paperId': 'p1', 'title': TITLE, 'authors': people}),
            'hf_search': self.module('hf_search')._parse_hf_item(
                {'paper': {'id': '2401.00001', 'title': TITLE, 'authors': people}}),
            'core_search': self.module('core_search')._parse_core_item(
                {'id': 1, 'title': TITLE, 'authors': people}),
            'wiley_search': self.module('provider_metadata').crossref_record(
                {'title': [TITLE], 'DOI': '10.1000/own', 'author': people}, 'wiley', 'https://example.invalid/'),
        }
        for source, row in rows.items():
            with self.subTest(source=source):
                self.assert_all_authors(row, source)

    def test_scholar_rows_keep_names_without_claiming_a_complete_list(self):
        gscholar = self.module('gscholar_search')
        people = [{'name': name} for name in NAMES]
        for row in (gscholar._parse_scholarly_pub({'bib': {'title': TITLE, 'author': NAMES}}),
                    gscholar._parse_serpapi_result({'title': TITLE, 'publication_info': {'authors': people}})):
            record = self.module('research_records').normalize_record(row, 'gscholar_search')
            self.assertEqual(record['authors'], NAMES)
            self.assertFalse(record['authors_complete'])

    # ArXiv version suffixes name revisions of one work, not different works.
    def test_versioned_and_unversioned_arxiv_ids_merge_in_either_order(self):
        merge = self.module('research_records').merge_records
        rows = [self.record(arxiv_id='2401.00001v2'), self.record(arxiv_id='2401.00001', title='Other spelling')]
        for ordered in (rows, rows[::-1]):
            merged = merge(ordered)
            self.assertEqual(len(merged), 1)
            self.assertEqual(merged[0]['identifiers']['arxiv'], '2401.00001v2')

    def test_different_arxiv_versions_merge_with_latest_id_and_evidence(self):
        merged = self.module('research_records').merge_records(
            [self.record(arxiv_id='math/0211159v10'), self.record(arxiv_id='math/0211159v2')])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['identifiers']['arxiv'], 'math/0211159v10')
        self.assertIn({'field': 'arxiv_version', 'values': ['math/0211159v10', 'math/0211159v2']},
                      merged[0]['conflicts'])

    def test_different_arxiv_works_or_dois_still_stay_apart(self):
        merge = self.module('research_records').merge_records
        self.assertEqual(len(merge([self.record(arxiv_id='2401.00001v1'), self.record(arxiv_id='2401.00002')])), 2)
        self.assertEqual(len(merge([self.record(arxiv_id='2401.00001v1', doi='10.1000/a'),
                                    self.record(arxiv_id='2401.00001', doi='10.1000/b')])), 2)

    # CORE: an empty identifier must not become a cache key shared by all works.
    def core_row(self, title, **extra):
        return {'title': title, 'core_id': '', 'doi': '', 'download_url': '', 'arxiv_id': '',
                'source_urls': [], **extra}

    def test_core_works_without_primary_ids_do_not_share_a_cached_pdf(self):
        core = self.module('core_search')
        replies = {'https://example.invalid/a.pdf': pdf_bytes(200), 'https://example.invalid/b.pdf': pdf_bytes(300)}

        def fetch(url, **kwargs):
            reply = response('')
            reply._content, reply.url = replies[url], url
            reply.headers['Content-Type'] = 'application/pdf'
            return reply

        with patch.object(core, 'safe_get', side_effect=fetch):
            for letter in 'ab':
                row = self.core_row(TITLE, source_urls=[f'https://example.invalid/{letter}.pdf'])
                self.assertTrue(core.download_pdf(row, self.folder / 'pdf'))
        saved = sorted(path.read_bytes() for path in (self.folder / 'pdf').glob('*.pdf'))
        self.assertEqual(saved, sorted(replies.values()))

    def test_core_work_without_any_identifier_is_unavailable(self):
        core = self.module('core_search')
        # Earlier releases gave every such work the identity "core-work:", so one
        # cached file answered for all of them. A cache hit must not be possible.
        with patch.object(core, 'cached_pdf', return_value=True), \
                patch.object(core, 'safe_get', side_effect=AssertionError('No request without an identity')):
            self.assertFalse(core.download_pdf(self.core_row(TITLE), self.folder / 'pdf'))
        self.assertEqual(list((self.folder / 'pdf').glob('*.pdf')), [])

    # Masking works on values, so it cannot damage JSON or rewrite prose.
    def test_bibliographic_text_resembling_assignments_is_preserved(self):
        for text in ('Parsers reading token="abc" values', 'Headers with policy="strict"',
                     'A greedy policy=0.9 study', 'Set email=\\n then signature={x}'):
            with self.subTest(text=text):
                record = self.record(title=text, abstract=text)
                self.assertEqual((record['title'], record['abstract']), (text, text))
                self.assertEqual(record['sources'][0]['record']['abstract'], text)

    def test_configured_values_and_url_credentials_are_still_masked(self):
        os.environ['CORE_API_KEY'] = 'configured"secret\\value'
        url = 'https://example.invalid/a?refresh_token=abc123&page=2&amp;X-Amz-Signature=def456#api_key=ghi789'
        record = self.record(abstract='Echo ' + os.environ['CORE_API_KEY'], url=url,
                             provider_record={os.environ['CORE_API_KEY']: [url]})
        dumped = json.dumps(record)
        for secret in ('configured', 'abc123', 'def456', 'ghi789'):
            self.assertNotIn(secret, dumped)
        self.assertEqual(record['abstract'], 'Echo [REDACTED]')
        self.assertIn('&page=2', record['url'])

    def test_error_messages_keep_broad_masking(self):
        safe_error = self.module('research_common').safe_error
        self.assertEqual(safe_error('rejected api_key=abc123'), 'rejected api_key=[REDACTED]')

    def test_run_and_batch_manifests_stay_readable_with_assignment_text(self):
        common, cli, batch = (self.module(name) for name in ('research_common', 'research_cli', 'paper_research'))
        text = 'Headers with policy="strict" and token="abc"'
        record = self.record(title=text)
        cli.STATE.clear()
        cli.STATE.update(run_id='r1', started_at='2026-01-01T00:00:00+00:00', output=self.folder,
                         manifest=self.folder / 'run.json', export=['json'], source='fixture',
                         records=[record], options={'query': text})
        self.addCleanup(cli.STATE.clear)
        cli.finish_run([], 0)
        run = json.loads((self.folder / 'run.json').read_text(encoding='utf-8'))
        self.assertEqual((run['records'][0]['title'], run['options']['query']), (text, text))
        report = {'jobs': [{'result': {'records': [record]}}], 'request': {}}
        batch.write_manifest(self.folder / 'batch.json', report)
        saved = json.loads((self.folder / 'batch.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['records'][0]['title'], text)
        common.DOWNLOAD_RESULTS.clear()
        self.addCleanup(common.DOWNLOAD_RESULTS.clear)
        common.record_unavailable('fixture', text)
        self.assertEqual(common.DOWNLOAD_RESULTS[0]['title'], text)


if __name__ == '__main__':
    unittest.main()
