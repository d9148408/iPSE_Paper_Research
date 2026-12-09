"""Offline regressions for provider robustness, interruption and resume safety."""
from pathlib import Path
import argparse
import contextlib
import importlib
from io import BytesIO, StringIO
import json
import os
import sys
import tempfile
import time
import types
import unittest
import zlib
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (DictionaryObject, EncodedStreamObject, NameObject, NumberObject,
                           StreamObject)
try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for HTML fixture tests')

SICI = '10.1002/(SICI)1097-0142(19960101)77:1<102::AID-CNCR18>3.0.CO;2-#'
TITLE = 'Dynamic optimisation of reactive distillation columns'


def response(body='', status=200, headers=None, url='https://fixture.invalid/'):
    reply = requests.Response()
    reply.status_code = status
    reply._content = (json.dumps(body) if isinstance(body, (dict, list)) else body).encode('utf-8') \
        if not isinstance(body, bytes) else body
    reply._content_consumed = True
    reply.headers.update(headers or {})
    reply.url = url
    return reply


def one_page_pdf(extra, *more):
    """A minimal PDF with a correct cross-reference table and extra page keys."""
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] ' + extra + b'>>', *more]
    body, offsets = b'%PDF-1.7\n', []
    for number, value in enumerate(objects, 1):
        offsets.append(len(body))
        body += b'%d 0 obj\n' % number + value + b'\nendobj\n'
    table = b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    size = len(objects) + 1
    return (body + b'xref\n0 %d\n0000000000 65535 f \n' % size + table
            + b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (size, len(body)))


class Robustness228(unittest.TestCase):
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
        common = self.module('research_common')
        for state in (common._RETRY_NOT_BEFORE, common.DOWNLOAD_RESULTS, common.DEFERRED_RETRIES,
                      self.module('research_cli').STATE, self.module('research_cli').METADATA):
            state.clear()
            self.addCleanup(state.clear)

    def module(self, name):
        return importlib.import_module(name)

    # PubMed
    def test_pubmed_book_chapter_does_not_discard_the_batch(self):
        pubmed = self.module('pubmed_search')
        xml = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article>'
               f'<ArticleTitle>{TITLE}</ArticleTitle></Article></MedlineCitation></PubmedArticle>'
               '<PubmedBookArticle><BookDocument><PMID>2</PMID><ArticleIdList>'
               '<ArticleId IdType="bookaccession">NBK1</ArticleId></ArticleIdList>'
               '<Book><BookTitle>StatPearls</BookTitle><PubDate><Year>2024</Year></PubDate></Book>'
               '<ArticleTitle>Process safety</ArticleTitle><AuthorList Type="authors"><Author>'
               '<LastName>Lovelace</LastName><ForeName>Ada</ForeName></Author></AuthorList>'
               '<Abstract><AbstractText>Summary.</AbstractText></Abstract></BookDocument></PubmedBookArticle>'
               '</PubmedArticleSet>')
        with patch.object(pubmed, '_get', return_value=response(xml)), patch.object(pubmed.time, 'sleep'):
            rows = pubmed.fetch_details(['1', '2'])
        book = next(row for row in rows if row['pmid'] == '2')
        self.assertEqual((book['title'], book['journal'], book['year'], book['authors'], book['abstract']),
                         ('Process safety', 'StatPearls', '2024', ['Ada Lovelace'], 'Summary.'))
        self.assertEqual((book['doi'], book['pmc_id']), ('', ''))

    def test_pubmed_does_not_retry_after_the_shared_layer_gives_up(self):
        pubmed, common = self.module('pubmed_search'), self.module('research_common')
        with patch.object(requests, 'get', side_effect=lambda *a, **k: response(status=503, headers={'Retry-After': '0'})) as call, \
                patch.object(common.time, 'sleep'):
            with self.assertRaises(common.RetryDeferred):
                pubmed._get(pubmed.ESEARCH_URL, {})
        self.assertEqual(call.call_count, 3)

    def test_pubmed_pmc_link_ignores_citing_articles(self):
        pubmed = self.module('pubmed_search')
        citing = {'linkname': 'pubmed_pmc_refs', 'links': ['999']}
        for sets, expected in (([citing], ''), ([citing, {'linkname': 'pubmed_pmc', 'links': ['111']}], 'PMC111')):
            with patch.object(pubmed, '_get', return_value=response({'linksets': [{'linksetdbs': sets}]})):
                self.assertEqual(pubmed.get_pmc_id('1'), expected)

    # Google Scholar
    def test_scholar_year_is_not_taken_from_an_arxiv_number(self):
        scholar = self.module('gscholar_search')
        summary = 'EJ Hu, Y Shen - arXiv preprint arXiv:2106.09685, 2021 - arxiv.org'
        row = scholar._parse_serpapi_result({'title': TITLE, 'publication_info': {'summary': summary}})
        self.assertEqual((row['year'], row['journal']), ('2021', 'arXiv preprint arXiv:2106.09685'))
        self.assertEqual(scholar._parse_gs_meta(summary)[2], '2021')

    def test_elided_author_lists_are_incomplete_without_ellipsis_names(self):
        records = self.module('research_records')
        for authors in ('A Vaswani, N Shazeer, N Parmar…', 'A Vaswani, N Shazeer, N Parmar, ...'):
            record = records.normalize_record({'title': TITLE, 'authors': authors}, 'gscholar_search')
            self.assertEqual(record['authors'], ['A Vaswani', 'N Shazeer', 'N Parmar'])
            self.assertFalse(record['authors_complete'])

    def test_serpapi_empty_result_with_error_text_is_a_successful_no_match(self):
        scholar = self.module('gscholar_search')
        payload = {'search_information': {'organic_results_state': 'Fully empty'},
                   'error': "Google hasn't returned any results for this query."}
        with patch.object(requests, 'get', return_value=response(payload)):
            self.assertEqual(scholar.search_serpapi('nothing', count=5)['results'], [])
        with patch.object(requests, 'get', return_value=response({'error': 'Invalid API key'})):
            with self.assertRaisesRegex(self.module('research_common').ResearchError, 'Invalid API key'):
                scholar.search_serpapi('nothing', count=5)

    # DOI handling
    def test_publisher_lookups_keep_reserved_characters_in_the_request_path(self):
        for name, function in (('springer_search', 'get_by_doi'), ('wiley_search', 'get_by_doi'),
                               ('tandf_search', 'get_by_doi'), ('unpaywall', 'query_unpaywall')):
            module = self.module(name)
            with self.subTest(provider=name), \
                    patch.object(module, 'safe_get', return_value=response(status=404)) as call, \
                    patch.object(module, 'UNPAYWALL_EMAIL', 'fixture@example.invalid', create=True):
                getattr(module, function)(SICI)
                url = urlsplit(call.call_args.args[0])
                self.assertEqual(url.fragment, '')
                self.assertTrue(url.path.endswith('3.0.CO;2-%23'), url.path)

    def test_doi_url_prefix_is_removed_before_lookup(self):
        common = self.module('research_common')
        parser = argparse.ArgumentParser()
        parser.add_argument('--doi')
        args = parser.parse_args(['--doi', 'https://doi.org/10.1000/ABC'])
        common.validate_cli(parser, args, 'wiley_search')
        self.assertEqual(args.doi, '10.1000/ABC')

    # ACL
    def test_acl_prefers_whole_word_titles_over_earlier_substring_matches(self):
        acl = self.module('acl_search')
        titles = [(f'2024.acl-long.{i}', f'Text generation study {i}') for i in range(1, 30)]
        titles.append(('2024.acl-long.30', 'A NER benchmark'))
        with patch.object(acl, 'get_titles_from_event', return_value=titles), \
                patch.object(acl, 'parse_paper_detail', return_value={}), patch.object(acl.time, 'sleep'):
            data = acl.search_papers('NER', count=2, venue='acl', year=2024)
        self.assertEqual(data['results'][0]['title'], 'A NER benchmark')

    def test_acl_proceedings_front_matter_is_not_a_paper(self):
        acl = self.module('acl_search')
        html = ''.join(f'<span class="d-block"><strong><a href="/{pid}/">T {pid}</a></strong></span>'
                       for pid in ('2024.acl-long.0', '2024.acl-long.10', 'N19-1000', 'N19-1423'))
        with patch.object(acl, '_get', return_value=response(html)):
            ids = [pid for pid, _ in acl.get_titles_from_event('acl', 2024)]
        self.assertEqual(ids, ['2024.acl-long.10', 'N19-1423'])

    # Other providers
    def test_core_unrelated_loose_match_means_doi_not_found(self):
        core = self.module('core_search')
        replies = [response({'results': []}), response({'results': [{'id': 1, 'title': 'Other', 'doi': '10.1/other'}]})]
        with patch.object(core, 'safe_get', side_effect=replies):
            self.assertIsNone(core.get_by_doi('10.1000/missing'))

    def test_core_scraped_author_preview_is_not_complete(self):
        core = self.module('core_search')
        html = ('<article><h3><a href="/works/1">' + TITLE + '</a></h3>'
                '<span class="author">Ada Lovelace</span><span class="author">Alan Turing</span></article>')
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            rows = core.search_scrapling(TITLE, count=1)['results']
        self.assertFalse(self.module('research_records').normalize_record(rows[0], 'core_search')['authors_complete'])

    def test_springer_meta_tolerates_null_date_and_object_abstract(self):
        springer = self.module('springer_search')
        payload = {'records': [{'title': TITLE, 'publicationDate': None, 'openaccess': None,
                                'abstract': {'h1': 'Abstract', 'p': ['One.', 'Two.']}}], 'result': [{'total': '1'}]}
        with patch.object(springer, 'safe_get', return_value=response(payload)):
            row = springer.search_springer_api('study', count=1)['results'][0]
        self.assertEqual((row['abstract'], row['is_oa']), ('One. Two.', False))
        self.assertIsNone(self.module('research_records').normalize_record(row, 'springer_search')['year'])

    def test_ieee_highlight_markers_are_removed_everywhere(self):
        ieee = self.module('ieee_search')
        entry = {'articleTitle': '[::Reactor::] study', 'articleNumber': '1', 'doi': '10.1000/x',
                 'abstract': 'A [::reactor::] model', 'authors': [{'preferredName': 'Ada [::Reactor::]'}]}
        with patch.object(requests, 'post', return_value=response({'records': [entry], 'totalRecords': 1})):
            rows = [ieee.search_ieee_open('reactor', count=1)['results'][0], ieee.search_ieee_by_doi('10.1000/x')]
        for row in rows:
            self.assertEqual((row['abstract'], row['authors']), ('A reactor model', ['Ada Reactor']))

    def test_publisher_crossref_search_prefers_the_crossref_address(self):
        names = ('springer_search', 'wiley_search', 'tandf_search')
        modules = [self.module(name) for name in names]  # Import reloads settings first.
        os.environ.update(CROSSREF_EMAIL='crossref@example.invalid', NCBI_EMAIL='ncbi@example.invalid')
        for name, module in zip(names, modules):
            search = getattr(module, 'search_crossref', None) or getattr(module, f'search_{name.split("_")[0]}_crossref')
            with self.subTest(provider=name), patch.object(requests, 'get', return_value=response(
                    {'message': {'items': [], 'total-results': 0}})) as call:
                search('study', count=1)
                self.assertEqual(call.call_args.kwargs['params']['mailto'], 'crossref@example.invalid')

    def test_elsevier_first_page_preview_is_not_saved_as_the_article(self):
        elsevier = self.module('elsevier_search')
        stream, writer = BytesIO(), PdfWriter()
        writer.add_blank_page(200, 200)
        writer.write(stream)
        preview = response(stream.getvalue(), headers={
            'Content-Type': 'application/pdf',
            'X-ELS-Status': 'WARNING - Response limited to first page because requestor not entitled to resource'})
        with patch.object(elsevier, 'safe_get', return_value=preview):
            self.assertFalse(elsevier.download_pdf.__wrapped__('10.1016/x', TITLE, self.folder / 'pdf'))
        self.assertEqual(list((self.folder / 'pdf').glob('*.pdf')), [])

    # PDF structure
    def test_scanned_pdf_with_jbig2_images_passes_without_the_external_decoder(self):
        writer = PdfWriter()
        page = writer.add_blank_page(200, 200)
        image = StreamObject()
        image._data = b'\x00' * 32
        image.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                      NameObject('/Width'): NumberObject(8), NameObject('/Height'): NumberObject(8),
                      NameObject('/ColorSpace'): NameObject('/DeviceGray'),
                      NameObject('/BitsPerComponent'): NumberObject(1),
                      NameObject('/Filter'): NameObject('/JBIG2Decode')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject(
            {NameObject('/Im0'): writer._add_object(image)})})
        stream = BytesIO()
        writer.write(stream)
        from pypdf.errors import DependencyError
        with patch('pypdf.filters.JBIG2Decode.decode', side_effect=DependencyError('jbig2dec is not available')):
            self.assertEqual(self.module('research_common').pdf_info(stream.getvalue())['pages'], 1)

    # Interruption, batch and resume
    def test_interrupted_run_is_not_recorded_as_successful(self):
        common, cli = self.module('research_common'), self.module('research_cli')

        def main():
            parser = argparse.ArgumentParser()
            cli.add_common_arguments(parser)
            args = parser.parse_args(['--output-dir', str(self.folder), '--manifest', str(self.folder / 'run.json')])
            cli.configure_common(args, {'__file__': 'arxiv_download.py'})
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            common.run_cli(main)
        report = json.loads((self.folder / 'run.json').read_text(encoding='utf-8'))
        self.assertEqual((report['status'], report['exit_code'], report['error']['type']),
                         ('error', 130, 'KeyboardInterrupt'))

    def test_arxiv_scheduler_recovers_from_a_truncated_timestamp_file(self):
        state = self.folder / 'http-state'
        state.mkdir()
        (state / 'arxiv.json').write_text('', encoding='utf-8')
        http_state = self.module('http_state')
        with patch.object(http_state.time, 'sleep') as sleep:
            with http_state.arxiv_api_slot('https://export.arxiv.org/api/query'):
                pass
        self.assertTrue(sleep.called)
        self.assertIn('started_at', json.loads((state / 'arxiv.json').read_text(encoding='utf-8')))

    def test_batch_passes_a_query_that_starts_with_a_hyphen(self):
        batch = self.module('paper_research')
        commands = []

        def run_tree(command, **kwargs):
            commands.append(command)
            return __import__('subprocess').CompletedProcess(command, 2, '', '')

        with patch.object(batch, 'run_tree', side_effect=run_tree):
            batch.main(['--query=-omics', '--source', 'github', '--output-dir', str(self.folder)])
        self.assertIn('--query=-omics', commands[0])

    def saved(self, export_path=None, extra=None):
        manifest = self.folder / 'batch' / 'saved.json'
        manifest.parent.mkdir(exist_ok=True)
        request = dict(run_id='r1', download=False, count=1, max_pdf_mb=100, version_policy='any',
                       export_formats=['json'], export_paths={'json': str(export_path or manifest.parent / 'out.json')})
        job = dict(id='j1', source='crossref', mode='query', value='q', status='ok',
                   result=dict(exit_code=0, records=[], downloads=[]), **(extra or {}))
        manifest.write_text(json.dumps(dict(schema_version=1, kind='batch', output_dir=str(manifest.parent),
                                            request=request, jobs=[job])), encoding='utf-8')
        return manifest

    def test_resume_refuses_export_paths_outside_the_manifest_folder(self):
        batch = self.module('paper_research')
        for victim in (self.folder / 'victim.json', self.folder / 'batch' / 'victim.txt'):
            victim.parent.mkdir(exist_ok=True)
            victim.write_text('ORIGINAL', encoding='utf-8')
            with self.subTest(victim=victim.name):
                self.assertEqual(batch.cli(['--resume', str(self.saved(victim))]), 2)
                self.assertEqual(victim.read_text(encoding='utf-8'), 'ORIGINAL')
        self.assertEqual(batch.main(['--resume', str(self.saved())]), 0)

    def test_resume_refuses_injected_child_arguments(self):
        batch = self.module('paper_research')
        manifest = self.saved(extra={'extra_arguments': ['--output-dir', str(self.folder)]})
        self.assertEqual(batch.cli(['--resume', str(manifest)]), 2)

    def test_run_manifest_reports_the_packaged_version(self):
        cli = self.module('research_cli')
        cli.STATE.update(run_id='r1', started_at='2026-01-01T00:00:00+00:00', output=self.folder,
                         manifest=self.folder / 'run.json', export=[], source='fixture', records=[], options={})
        manage = self.module('manage_skill')
        with patch.object(manage, 'VERSION', '9.9.9'):
            cli.finish_run([], 0)
        self.assertEqual(json.loads((self.folder / 'run.json').read_text(encoding='utf-8'))['runtime']['skill_version'], '9.9.9')

    # Review of the 2.2.8 changes
    def test_doi_that_is_only_a_prefix_is_rejected(self):
        common = self.module('research_common')
        for value in ('doi:', 'https://doi.org/', '   '):
            with self.subTest(value=value), self.assertRaises(SystemExit) as stop:
                common.validate_cli(argparse.ArgumentParser(), argparse.Namespace(doi=value), 'unpaywall')
            self.assertEqual(stop.exception.code, 2)

    def test_scholar_keeps_publication_years_before_1900(self):
        scholar = self.module('gscholar_search')
        row = scholar._parse_serpapi_result(
            {'title': TITLE, 'publication_info': {'summary': 'S Arrhenius - Zeitschrift, 1889 - degruyter.com'}})
        self.assertEqual((row['year'], row['journal']), ('1889', 'Zeitschrift'))

    def test_percent_encoded_doi_is_not_encoded_twice(self):
        common = self.module('research_common')
        self.assertEqual(common.clean_doi('10.1002/%28SICI%291097-0142'), '10.1002/(SICI)1097-0142')
        self.assertEqual(common.doi_path('10.1000%2Fabc'), '10.1000/abc')

    def test_url_credentials_in_unusual_forms_are_masked(self):
        safe_data = self.module('research_common').safe_data
        for text in ('https://h.invalid/a?x=1&#38;token=hidden1', 'https://h.invalid/a?x=1&#x26;Signature=hidden1',
                     'https://h.invalid/r?next=https://h.invalid/pdf%3Ftoken=hidden1',
                     'https://h.invalid/a;token=hidden1', 'api_key=hidden1&page=2',
                     'See https://h.invalid/a;token=hidden1 for the file', '/download?token=hidden1'):
            with self.subTest(text=text):
                self.assertNotIn('hidden1', safe_data(text))
        for prose in ('We set policy=0.9; token=abc stays literal', 'x=1&y=2 and policy=greedy'):
            self.assertEqual(safe_data(prose), prose)

    def test_core_scraped_single_author_is_not_shown_as_et_al(self):
        core = self.module('core_search')
        html = ('<article><h3><a href="/works/1">' + TITLE + '</a></h3>'
                '<span class="author">Ada Lovelace</span></article>')
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            core.print_results(core.search_scrapling(TITLE, count=1))
        self.assertIn('Ada Lovelace', self.stdout.getvalue())
        self.assertNotIn('et al.', self.stdout.getvalue())

    # Defects found by live testing
    def test_acl_directory_link_is_not_an_author(self):
        acl = self.module('acl_search')
        head = f'<meta name="citation_title" content="{TITLE}"><a href="/people/">Author directory</a>'
        people = ('<p class="lead"><a href="/people/ada/">Ada Lovelace</a></p>'
                  '<dl><dt>Editors:</dt><dd><a href="/people/grace/">Grace Editor</a></dd></dl>')
        meta = '<meta name="citation_author" content="Ada Lovelace"><meta name="citation_author" content="Alan Turing">'
        for html, expected in ((head + meta + people, ['Ada Lovelace', 'Alan Turing']),
                               (head + people, ['Ada Lovelace'])):
            with patch.object(acl, '_get', return_value=response(html)):
                self.assertEqual(acl.parse_paper_detail('2024.acl-long.1')['authors'], expected)

    def test_acl_case_protection_spans_do_not_split_words(self):
        acl = self.module('acl_search')
        word = '<span class="acl-fixed-case">D</span>i<span class="acl-fixed-case">NER</span>: a study'
        listing = f'<span class="d-block"><strong><a href="/2024.acl-long.1/">{word}</a></strong></span>'
        detail = (f'<meta name="citation_title" content="x"><div class="card-body acl-abstract">'
                  f'<h5 class="card-title">Abstract</h5><span>We present {word}.</span></div>')
        with patch.object(acl, '_get', side_effect=[response(listing), response(detail)]):
            self.assertEqual(acl.get_titles_from_event('acl', 2024)[0][1], 'DiNER: a study')
            self.assertEqual(acl.parse_paper_detail('2024.acl-long.1')['abstract'], 'We present DiNER: a study.')

    def acl_run(self, failing):
        acl, common = self.module('acl_search'), self.module('research_common')
        listing = ''.join(f'<span class="d-block"><strong><a href="/2024.acl-long.{i}/">Study {i}</a></strong></span>'
                          for i in (1, 2))

        def get(url):
            if '/events/' in url:
                return response(listing)
            if any(url.endswith(f'.{i}/') for i in failing):
                raise requests.ConnectionError('fixture outage')
            return response(f'<meta name="citation_title" content="x"><meta name="citation_author" content="Ada Lovelace">')

        manifest = self.folder / 'acl.json'
        argv = ['acl_search.py', '-q', 'study', '-n', '2', '--venue', 'acl', '--year', '2024',
                '--output-dir', str(self.folder), '--manifest', str(manifest)]
        code = 0
        with patch.object(acl, '_get', side_effect=get), patch.object(acl.time, 'sleep'), patch.object(sys, 'argv', argv):
            try:
                common.run_cli(acl.main)
            except SystemExit as error:
                code = error.code
        return code, json.loads(manifest.read_text(encoding='utf-8'))

    def test_acl_one_failed_detail_page_keeps_the_other_results(self):
        code, report = self.acl_run(failing=[2])
        self.assertNotEqual(code, 0)
        self.assertEqual({r['title']: r['authors'] for r in report['records']},
                         {'Study 1': ['Ada Lovelace'], 'Study 2': []})
        self.assertIn('2024.acl-long.2', json.dumps(report['provider_evidence']))
        self.assertIn('Study 1', self.stdout.getvalue())

    def test_acl_all_detail_pages_failing_is_still_an_error(self):
        acl, common = self.module('acl_search'), self.module('research_common')
        with patch.object(acl, 'get_titles_from_event', return_value=[('2024.acl-long.1', 'Study')]), \
                patch.object(acl, '_get', side_effect=requests.ConnectionError('fixture outage')), \
                patch.object(acl.time, 'sleep'):
            with self.assertRaises(common.ResearchError):
                acl.search_papers('study', count=1, venue='acl', year=2024)

    def test_pubmed_link_service_error_is_not_read_as_no_full_text(self):
        pubmed, common = self.module('pubmed_search'), self.module('research_common')
        for payload in ({'linksets': [], 'ERROR': "Couldn't resolve #exLinkSrv2"}, {'linksets': []}):
            with patch.object(pubmed, '_get', return_value=response(payload)):
                with self.assertRaises(common.ResearchError):
                    pubmed.get_pmc_id('1')
        with patch.object(pubmed, '_get', return_value=response({'linksets': [{'dbfrom': 'pubmed', 'ids': ['1']}]})):
            self.assertEqual(pubmed.get_pmc_id('1'), '')

    def test_pubmed_single_lookup_survives_a_link_service_error(self):
        pubmed, common = self.module('pubmed_search'), self.module('research_common')
        manifest = self.folder / 'pmid.json'
        paper = {'pmid': '1', 'title': TITLE, 'authors': ['Ada Lovelace'], 'year': '2024', 'journal': 'J',
                 'doi': '', 'pmc_id': '', 'abstract': '', 'keywords': [], 'mesh': [],
                 'pubmed_url': 'https://fixture.invalid/', 'pmc_url': '', 'pdf_url': ''}
        argv = ['pubmed_search.py', '--pmid', '1', '--output-dir', str(self.folder), '--manifest', str(manifest)]
        with patch.object(pubmed, 'fetch_single', return_value=paper), patch.object(sys, 'argv', argv), \
                patch.object(pubmed, '_get', return_value=response({'linksets': [], 'ERROR': 'down'})):
            common.run_cli(pubmed.main)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual((report['exit_code'], len(report['records'])), (0, 1))
        self.assertEqual(report['provider_evidence']['pubmed']['pmc_link_lookup'], 'failed')

    def test_publisher_titles_lose_markup_but_keep_comparisons(self):
        record = self.module('provider_metadata').crossref_record(
            {'title': ['Growth of <i>Pan troglodytes</i> at p &lt; 0.05 and x<y>z'], 'DOI': '10.1000/a',
             'container-title': ['Control &amp; Automation']}, 'wiley', 'https://fixture.invalid/{doi}')
        self.assertEqual(record['title'], 'Growth of Pan troglodytes at p < 0.05 and x<y>z')
        self.assertEqual(record['journal'], 'Control & Automation')
        self.assertIn('<i>', record['provider_record']['title'][0])

    # PDF validation and dependencies
    def test_repeated_page_group_is_the_only_tolerated_duplicate(self):
        common, evidence = self.module('research_common'), self.module('pdf_evidence')
        group = b'/Group << /S /Transparency >> '
        turned = b'/Rotate 0 /Rotate 90 '
        accepted = one_page_pdf(group + group)
        self.assertEqual(common.pdf_info(accepted)['pages'], 1)
        evidence.article_evidence(accepted, {'title': TITLE})
        for extra in (turned, group + group + turned):
            with self.subTest(extra=extra), self.assertRaises(common.InvalidPdfError):
                common.pdf_info(one_page_pdf(extra))

    def test_scholarly_page_without_results_or_notice_is_not_success(self):
        scholar, common = self.module('gscholar_search'), self.module('research_common')

        class Pages:
            def __init__(self, html, publications):
                self._soup = BeautifulSoup(html, 'html.parser')
                self._rows = publications

            def __iter__(self):
                return iter(self._rows)

        def search(pages):
            client = types.SimpleNamespace(set_retries=lambda n: None, set_timeout=lambda n: None,
                                           search_pubs=lambda *a, **k: pages)
            with patch.dict(sys.modules, scholarly=types.SimpleNamespace(scholarly=client)):
                return scholar.search_scholarly('query', count=1)

        with self.assertRaises(common.ResearchError):
            search(Pages('<title>Verifying...</title>', []))
        empty = search(Pages('<p>Your search - x - did not match any articles.</p>', []))
        self.assertEqual(empty['results'], [])
        self.assertEqual(len(search(Pages('', [{'bib': {'title': TITLE}}]))['results']), 1)

    def test_pins_keep_the_bibtexparser_api_scholarly_imports(self):
        scripts = Path(__file__).resolve().parents[1] / 'scripts'
        pins = [line.split('==')[1] for name in ('requirements.txt', 'requirements-lock.txt')
                for line in (scripts / name).read_text(encoding='utf-8').splitlines()
                if line.startswith('bibtexparser==')]
        self.assertEqual(len(pins), 2)
        self.assertEqual(pins[0], pins[1])
        self.assertTrue(pins[0].startswith('1.'))

    # SpringerLink download and Springer API search
    def test_springer_handshake_cookies_stay_on_the_two_springer_hosts(self):
        common = self.module('research_common')

        def reply(status, location='', cookies=()):
            made = response(b'', status, {'Location': location} if location else None)
            for name, domain in cookies:
                made.cookies.set(name, 'fixture', domain=domain)
            return made

        script = [reply(303, 'https://idp.springer.com/authorize',
                        [('track', '.springer.com'), ('hostonly', 'link.springer.com')]),
                  reply(302, 'https://link.springer.com/a.pdf', [('idp', '.springer.com')]),
                  reply(302, 'https://other.springer.com/b'), reply(200)]
        seen = []

        def get(url, **kwargs):
            seen.append((urlsplit(url).hostname, sorted(kwargs.get('cookies') or {})))
            return script.pop(0)

        with patch.object(requests, 'get', side_effect=get):
            common.safe_get('https://link.springer.com/a.pdf', cookies={'caller': 'fixture'})
        self.assertEqual(seen, [('link.springer.com', ['caller']), ('idp.springer.com', ['track']),
                                ('link.springer.com', ['idp', 'track']), ('other.springer.com', [])])

    def test_springer_search_asks_keywords_first_with_basic_plan_options(self):
        springer = self.module('springer_search')
        calls = []

        def get(url, params=None, **kwargs):
            calls.append(dict(params))
            if params['q'].startswith('keyword:'):
                return response({'result': [{'total': '1'}], 'records': [{'title': 'Keyword hit', 'doi': '10.1/k'}]})
            if params['q'].startswith('"'):
                return response({'status': 'Fail', 'message': 'No data was found for the given query.'}, 404)
            return response({'result': [{'total': '2'}], 'records': [
                {'title': 'Unrelated', 'doi': '10.1/u'}, {'title': 'Reactive distillation study', 'doi': '10.1/r'}]})

        with patch.object(springer, 'safe_get', side_effect=get):
            data = springer.search_springer_oa('reactive distillation', count=3, year=2025)
        self.assertEqual([row['title'] for row in data['results']],
                         ['Keyword hit', 'Reactive distillation study', 'Unrelated'])
        self.assertEqual(len(calls), 3)
        for params in calls:
            self.assertEqual(params['p'], 25)
            self.assertTrue(params['q'].endswith(' datefrom:2025-01-01 dateto:2025-12-31'))

    def test_springer_written_queries_pass_through_and_page_past_25(self):
        springer = self.module('springer_search')
        calls = []

        def get(url, params=None, **kwargs):
            calls.append((params['q'], params['p'], params['s']))
            rows = range(params['s'], params['s'] + params['p'])
            return response({'result': [{'total': '40'}],
                             'records': [{'title': f'Study {i}', 'doi': f'10.1/{i}'} for i in rows]})

        with patch.object(springer, 'safe_get', side_effect=get):
            data = springer.search_springer_api('keyword:"x"', count=30)
        self.assertEqual(len(data['results']), 30)
        self.assertEqual(calls, [('keyword:"x"', 25, 1), ('keyword:"x"', 5, 26)])

    # Defects found by independent review
    def test_springer_handshake_reads_curl_cffi_cookie_jars(self):
        from curl_cffi.requests import Cookies
        common = self.module('research_common')
        seen = []

        def reply(status, location='', domain=''):
            jar = Cookies()
            if domain:
                jar.set('track', 'fixture', domain=domain)
            return types.SimpleNamespace(status_code=status, cookies=jar, close=lambda: None,
                                         headers={'Location': location} if location else {})

        script = [reply(303, 'https://idp.springer.com/authorize', 'springer.com'),
                  reply(302, 'https://link.springer.com/a.pdf'), reply(200)]

        def get(url, **kwargs):
            seen.append(sorted(kwargs.get('cookies') or {}))
            return script.pop(0)

        common.redirect_request(get, 'https://link.springer.com/a.pdf')
        self.assertEqual(seen, [[], ['track'], ['track']])

    def test_repeated_group_keeps_every_other_strict_check(self):
        common = self.module('research_common')
        group = b'/Group << /Type /Group /S /Transparency >> '
        self.assertEqual(common.pdf_info(one_page_pdf(group + group))['pages'], 1)
        body = b'BT ET\n' * 5
        for length in (len(body), 3, len(body) + 40):
            figure = (b'<< /Length %d ' % length + group + group + b'>>\nstream\n' + body + b'\nendstream')
            data = one_page_pdf(b'/Contents 4 0 R ', figure)
            with self.subTest(length=length):
                if length == len(body):
                    self.assertEqual(common.pdf_info(data)['pages'], 1)
                else:
                    with self.assertRaises(common.InvalidPdfError):
                        common.pdf_info(data)

    def test_masking_a_long_encoded_query_does_not_backtrack(self):
        common = self.module('research_common')
        text = 'a=1' + '&amp;b=1' * 200 + ' end'
        started = time.monotonic()
        self.assertEqual(common.safe_data(text), text)
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(common.safe_data('a=1&amp;token=2'), 'a=1&amp;token=[REDACTED]')

    def test_titles_keep_text_after_an_unclosed_angle_bracket(self):
        plain = self.module('provider_metadata').plain_text
        for title in ('Cases where x<y', 'Flow at Re<Re_c in pipes'):
            self.assertEqual(plain(title), title)
        self.assertEqual(plain('If a<b then <i>stop</i>'), 'If a<b then stop')
        self.assertEqual(plain('A <scp>DNA</scp> study'), 'A DNA study')
        for literal in ('n<p and q>0', 'x<i and j>k', 'The <a> mean', 'Mean charge <q> in plasmas', 'A <foo/> B'):
            self.assertEqual(plain(literal), literal)
        self.assertEqual(plain('<jats:p>A <mml:math display="inline"><mml:mi>x</mml:mi></mml:math></jats:p>'), 'A x')
        self.assertEqual(plain('Line<br/>two <span class="x">words</span>'), 'Line two words')
        self.assertEqual(plain('<jats:tex-math><![CDATA[$a<b$]]></jats:tex-math> end'), '$a<b$ end')
        self.assertEqual(plain('<!-- a<b --> text'), 'text')
        self.assertEqual(plain('<span data-x>word</span> end'), 'word end')
        self.assertEqual(plain('x<br clear>y'), 'x y')
        for name in ('script', 'style', 'xmp', 'iframe', 'plaintext', 'title'):
            with self.subTest(name=name):
                self.assertNotIn('&lt;', plain(f'Detecting <{name}> when n < 5 &amp; more'))
                self.assertIn('n < 5 & more', plain(f'Detecting <{name}> when n < 5 &amp; more'))
        # Unterminated openings are text on every Python version.
        self.assertEqual(plain('A <!--x> B'), 'A <!--x> B')
        self.assertEqual(plain('A <![CDATA[x> B'), 'A <![CDATA[x> B')
        for hostile in ('<!--' * 40000, '<![CDATA[' * 20000, '<!--x>' * 20000):
            started = time.monotonic()
            plain(hostile)
            self.assertLess(time.monotonic() - started, 3)

    # Found by the follow-up checks
    def test_springer_running_mark_is_not_part_of_the_printed_doi(self):
        evidence = self.module('pdf_evidence')
        mark = '10.1007/s11101-026-10292-0(0123456789().,-volV)('
        self.assertEqual(evidence.doi_evidence_token(mark), '10.1007/s11101-026-10292-0')
        self.assertEqual(evidence.doi_evidence_token(SICI + '.'), SICI.casefold())

    def test_predictor_images_are_checked_without_rebuilding_pixels(self):
        common, evidence = self.module('research_common'), self.module('pdf_evidence')

        def image(predictor, rows):
            packed = zlib.compress(rows)
            return (b'<< /Type /XObject /Subtype /Image /Width 3 /Height 2 /ColorSpace /DeviceGray '
                    b'/BitsPerComponent 8 /Filter /FlateDecode /DecodeParms << /Predictor %d /Columns 3 >> '
                    b'/Length %d >>\nstream\n' % (predictor, len(packed)) + packed + b'\nendstream')

        def document(value):
            return one_page_pdf(b'/Resources << /XObject << /I 4 0 R >> >> ', value)

        for predictor, rows in ((15, b'\x04abc\x02def'), (2, b'abcdef')):
            data = document(image(predictor, rows))
            stream = PdfReader(BytesIO(data), strict=True).get_object(4)
            self.assertEqual(evidence.predictor_image_length(stream), 6)
            self.assertEqual(len(stream.get_data()), 6)
            with patch.object(StreamObject, 'get_data', side_effect=AssertionError('rebuilt')), \
                    patch.object(EncodedStreamObject, 'get_data', side_effect=AssertionError('rebuilt')):
                self.assertEqual(common.pdf_info(data)['pages'], 1)
        with self.assertRaises(common.InvalidPdfError):
            common.pdf_info(document(image(15, b'\x09abc\x02def')))

    def test_springer_later_failure_keeps_the_rows_already_found(self):
        springer, common = self.module('springer_search'), self.module('research_common')
        first = response({'result': [{'total': '1'}], 'records': [{'title': 'Keyword hit', 'doi': '10.1/k'}]})
        with patch.object(springer, 'safe_get', side_effect=[first, requests.ConnectionError('fixture outage')]):
            data = springer.search_springer_oa('reactive distillation', count=3)
        self.assertEqual([row['title'] for row in data['results']], ['Keyword hit'])
        self.assertIn('不完整', data['incomplete'])
        for broken in (response('<html>maintenance</html>'), response({'result': [{'total': ''}], 'records': []})):
            with patch.object(springer, 'safe_get', side_effect=[first, broken]):
                data = springer.search_springer_oa('reactive distillation', count=3)
            self.assertEqual(len(data['results']), 1)
            self.assertTrue(data['incomplete'])
        with patch.object(springer, 'safe_get', side_effect=requests.ConnectionError('fixture outage')):
            with self.assertRaises((requests.ConnectionError, common.ResearchError)):
                springer.search_springer_oa('reactive distillation', count=3)

    def test_scholarly_later_blank_page_keeps_the_rows_already_found(self):
        scholar = self.module('gscholar_search')
        pages = types.SimpleNamespace(_rows=[], _soup=BeautifulSoup('<title>Verifying...</title>', 'html.parser'))
        self.assertIn('不完整', scholar._require_result_page(pages, [{'title': TITLE}], 5, 'query'))

    def test_partial_springer_search_keeps_records_and_is_not_reusable(self):
        springer, common = self.module('springer_search'), self.module('research_common')
        first = response({'result': [{'total': '1'}], 'records': [{'title': 'Keyword hit', 'doi': '10.1/k'}]})
        manifest = self.folder / 'springer.json'
        argv = ['springer_search.py', '-q', 'reactive distillation', '-n', '3', '--oa',
                '--output-dir', str(self.folder), '--manifest', str(manifest)]
        with patch.object(springer, 'safe_get', side_effect=[first, requests.ConnectionError('fixture outage')]), \
                patch.object(springer, 'SPRINGER_OA_API_KEY', 'fixture-key'), patch.object(sys, 'argv', argv):
            with self.assertRaises(SystemExit) as stopped:
                common.run_cli(springer.main)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertNotEqual(stopped.exception.code, 0)
        self.assertEqual([row['title'] for row in report['records']], ['Keyword hit'])
        self.assertIn('incomplete', report['provider_evidence']['springer'])
        reusable = self.module('paper_research').reusable
        self.assertFalse(reusable({'status': report['status'], 'result': report}, False))

    def test_scholarly_failure_after_rows_keeps_them_and_is_not_complete(self):
        scholar, common = self.module('gscholar_search'), self.module('research_common')

        class Blocked(Exception):
            pass

        def pages(rows):
            yield from rows
            raise Blocked('Cannot Fetch from Google Scholar.')

        def client(rows):
            return types.SimpleNamespace(scholarly=types.SimpleNamespace(
                set_retries=lambda n: None, set_timeout=lambda n: None,
                search_pubs=lambda *a, **k: pages(rows)))

        manifest = self.folder / 'scholar.json'
        argv = ['gscholar_search.py', '-q', 'query', '-n', '3', '--output-dir', str(self.folder),
                '--manifest', str(manifest)]
        blocked = {'scholarly._proxy_generator': types.SimpleNamespace(MaxTriesExceededException=Blocked)}
        with patch.dict(sys.modules, blocked, scholarly=client([{'bib': {'title': TITLE}}])), \
                patch.object(scholar.time, 'sleep'), patch.object(scholar, 'SERPAPI_KEY', ''), \
                patch.object(sys, 'argv', argv):
            with self.assertRaises(SystemExit) as stopped:
                common.run_cli(scholar.main)
            report = json.loads(manifest.read_text(encoding='utf-8'))
            self.assertNotEqual(stopped.exception.code, 0)
            self.assertEqual([row['title'] for row in report['records']], [TITLE])
            self.assertIn('incomplete', report['provider_evidence']['gscholar'])
            with patch.dict(sys.modules, scholarly=client([])), self.assertRaises(common.ResearchError):
                scholar.search_scholarly('query', count=3)
            with patch.dict(sys.modules, scholarly=client([{'bib': {'title': TITLE}}, None])):
                data = scholar.search_scholarly('query', count=3)
            self.assertEqual((len(data['results']), bool(data['incomplete'])), (1, True))

    def test_affiliation_number_after_the_full_author_name_still_matches(self):
        evidence = self.module('pdf_evidence')
        expected = {'title': TITLE, 'authors': ['Yuxiang Cai', 'Qiao Liu']}

        def status(byline, authors=expected['authors']):
            with patch.object(evidence, 'read_pdf', return_value=([TITLE + '\n' + byline], 1)):
                return evidence.article_evidence(b'', {**expected, 'authors': authors})['identity_status']

        for byline in ('Yuxiang Cai1, Qiao Liu1*', 'Yuxiang Cai1,2', 'Yuxiang Cai¹', 'Yuxiang Cai, Qiao Liu'):
            with self.subTest(byline=byline):
                self.assertEqual(status(byline), 'identity_verified')
        self.assertEqual(status('Yuxiang Cai1', ['Cai, Yuxiang']), 'identity_verified')
        for byline in ('Cai1 reagent', 'Other Cai2', 'Yuxiang Caibration'):
            with self.subTest(byline=byline):
                self.assertEqual(status(byline), 'needs_review')
        for name, byline in (('Smith, Alice', 'Alice B. Smith1'), ('Wei LI', 'W. Li'), ('Taro ITO', 'T. Ito'),
                             ('John P. LEE', 'J. P. Lee'), ('Smith A.', 'Alice Smith'), ('Smith J.H.', 'J. H. Smith'),
                             ('Petrov Yu.A.', 'Yuri A. Petrov'), ('Ana Maria Garcia Lopez', 'Ana Maria Garcia Lopez1'),
                             ('王小明', '王小明'), ('Shilin Zhou (周仕林)', 'Shilin Zhou, Zhenghua Li'),
                             ('Yu Hong (洪宇)', 'Yu Hong1'), ('(周仕林)', '周仕林')):
            with self.subTest(name=name, byline=byline):
                self.assertEqual(status(byline, [name]), 'identity_verified')
        for name, byline in (("O'Brien", "O'Brien1"), ('Cai,', 'Cai1 reagent'), ('Wei LI', 'Wei Zhang'),
                             ('John DOE', 'John Miller'), ('Li W.', 'excess Li2 CO3'), ('W. Li', 'We report Li2'),
                             ('Li, W.', 'water soluble Li2'), ('A. Li', 'a Li2 anode'), ('Co M.', 'methane and Co2'),
                             ('He S.', 'He1 lines'), ('Smith A.', 'this is a text'),
                             ('Smith J.H.', 'cells j h were used')):
            with self.subTest(name=name, byline=byline):
                self.assertEqual(status(byline, [name]), 'needs_review')

    def test_a_very_long_author_name_does_not_stall_identity_checks(self):
        evidence = self.module('pdf_evidence')
        expected = {'title': TITLE, 'authors': ['aa ' + 'a ' * 40 + 'bb']}
        started = time.monotonic()
        with patch.object(evidence, 'read_pdf', return_value=([TITLE + '\naa ' + 'a ' * 85], 1)):
            evidence.article_evidence(b'', expected)
        self.assertLess(time.monotonic() - started, 2)
        started = time.monotonic()
        evidence._author_tokens('a' + ' ' * 80000 + 'b')
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(evidence._author_tokens('Cai, (x)'), ['Cai'])

    def test_a_string_that_is_only_a_credential_assignment_is_masked(self):
        safe_data = self.module('research_common').safe_data
        self.assertEqual(safe_data('token=hidden1'), 'token=[REDACTED]')
        self.assertEqual(safe_data('rate=0.9'), 'rate=0.9')


if __name__ == '__main__':
    unittest.main()
