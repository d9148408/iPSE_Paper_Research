"""Offline regressions for supplements, partial results, retries and console output."""
from pathlib import Path
import contextlib
import importlib
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import env_loader
import requests
from pypdf import PdfWriter

TITLE = 'Dynamic optimisation of reactive distillation columns'


def reply(body, status=200):
    made = requests.Response()
    made.status_code = status
    made._content = json.dumps(body).encode('utf-8')
    made._content_consumed = True
    made.url = 'https://fixture.invalid/'
    return made


def pdf_bytes(width):
    writer, stream = PdfWriter(), BytesIO()
    writer.add_blank_page(width, 200)
    writer.write(stream)
    return stream.getvalue()


class Followup228(unittest.TestCase):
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
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        common, cli = self.module('research_common'), self.module('research_cli')
        for state in (common._RETRY_NOT_BEFORE, common.DOWNLOAD_RESULTS, common.DEFERRED_RETRIES,
                      cli.STATE, cli.METADATA):
            state.clear()
            self.addCleanup(state.clear)

    def module(self, name):
        return importlib.import_module(name)

    def run_provider(self, module, *arguments):
        manifest = self.folder / f'run-{len(list(self.folder.glob("run-*.json")))}.json'
        argv = ['x', *arguments, '--output-dir', str(self.folder), '--manifest', str(manifest)]
        code = 0
        with patch.object(sys, 'argv', argv), patch.object(module.time, 'sleep'):
            try:
                self.module('research_common').run_cli(module.main)
            except SystemExit as error:
                code = error.code
        return code, json.loads(manifest.read_text(encoding='utf-8'))

    # Supplementary material
    def supplement(self, *lines, title=TITLE):
        records = self.module('research_records')
        return self.module('pdf_evidence').supplement_heading('\n'.join(lines), records.normalize_text(title))

    def test_supplement_headings_of_common_publishers_are_detected(self):
        for heading in ('Supporting Information', 'Supporting Information for', 'Supporting Information for:',
                        'Supporting Information: ' + TITLE, 'Supplementary Materials for',
                        'Electronic Supplementary Information (ESI)', 'SUPPLEMENTAL MATERIAL',
                        'Electronic Supplementary Material (ESI) for Chemical Communications.',
                        'Online Resource 1', 'Supplementary Appendix', 'S1 Supporting Information.',
                        'Supporting Information (SI)', 'Supplementary Materials (SM) for',
                        'Supporting Information*', 'Supplementary Information of', 'ELECTRONIC SUPPLEMENTARY MATERIAL'):
            with self.subTest(heading=heading):
                self.assertTrue(self.supplement(heading, TITLE, 'Ada Lovelace'))
        self.assertTrue(self.supplement('Journal of Research', TITLE, 'Ada Lovelace', 'Supplementary Material'))
        self.assertTrue(self.supplement(TITLE, *[f'Department {n}, University' for n in range(45)],
                                        'Supporting Information'))
        self.assertTrue(self.supplement('Supporting Information', 'Electronic structure of available on-surface sites'))

    def test_statements_about_supplements_do_not_reject_the_article(self):
        for lines in (
                ('Abstract', 'Results: it works.',
                 'Supplementary information: Supplementary data are available at', 'Bioinformatics online.'),
                ('Supplementary information: Supplementary data are available at', 'Bioinformatics online.'),
                ('Read Online', 'Supporting Information', 'ABSTRACT: we show.'),
                ('ABSTRACT: we show.', 'Supporting Information'),
                ('Supplementary material for this article is available at https://doi.org/x',),
                ('Supplementary material for this article', 'is available online.'),
                ('Supporting Information', 'The Supporting Information is available free of charge at'),
                ('Supplementary Information', 'The online version contains supplementary material',
                 'available at https://doi.org/x'),
                ('Supplementary Information The online version contains supplementary material',),
                ('Supporting information for this article is on the WWW under http://dx.doi.org/x',),
                ('Supporting information for this article is given via a link at the end of the document.',),
                ('Supplementary material for this article is provided online.',),
                ('Supporting information for this article can be viewed at https://x.invalid',),
                ('We report details of the columns in the', 'Supporting Information.'),
                ('Our dashboards give', 'supporting information to plant operators during'),
                ('A study of', 'supporting information for maintenance planning.'),
                ('a b s t r a c t', 'Supporting Information'),
                ('Supporting information: see https://doi.org/10.1002/x',),
                ('\u2020 Electronic supplementary information (ESI): experimental details, NMR',
                 'spectra and crystallographic data, and computational', 'details. See DOI: 10.1039/x'),
                ('The spectra are collected in the electronic', 'Supplementary Material.'),
                ('Supporting information', 'for this article is given via a link at the end.'),
                ('Supplementary material for this article, including all raw spectra and the fitted '
                 'parameters, is available online.',)):
            with self.subTest(lines=lines):
                self.assertFalse(self.supplement(TITLE, 'Ada Lovelace', *lines))
        self.assertFalse(self.supplement('Decision tools', 'Supporting Information for Process Safety',
                                         title='Decision tools supporting information for process safety'))
        own = 'Supporting information for decision makers in process plants'
        self.assertFalse(self.supplement('Supporting information for decision makers', 'in process plants', title=own))

    # PubMed
    def test_pubmed_keeps_matches_when_ncbi_cannot_use_part_of_a_query(self):
        pubmed, common = self.module('pubmed_search'), self.module('research_common')
        found = {'esearchresult': {'count': '2', 'idlist': ['1', '2'],
                                   'errorlist': {'phrasesnotfound': ['zzqq'], 'fieldsnotfound': []}}}
        with patch.object(pubmed, '_get', return_value=reply(found)), patch.object(pubmed.time, 'sleep'):
            self.assertEqual(pubmed.search_pubmed('cancer OR zzqq', count=2), ['1', '2'])
        self.assertIn('zzqq', self.stdout.getvalue())
        failed = {'esearchresult': {'ERROR': 'Search Backend failed'}}
        with patch.object(pubmed, '_get', return_value=reply(failed)):
            with self.assertRaises(common.ResearchError):
                pubmed.search_pubmed('cancer', count=2)

    # Google Scholar authors
    def test_serpapi_takes_authors_in_order_from_the_summary(self):
        scholar = self.module('gscholar_search')
        profiles = [{'name': 'N Shazeer'}]
        for summary, names, complete in (
                ('A Vaswani, N Shazeer, N Parmar… - Advances, 2017 - x', ['A Vaswani', 'N Shazeer', 'N Parmar'], False),
                ('A Vaswani, N Shazeer - Advances, 2017 - x', ['A Vaswani', 'N Shazeer'], True),
                ('', ['N Shazeer'], False)):
            row = scholar._parse_serpapi_result(
                {'title': TITLE, 'publication_info': {'summary': summary, 'authors': profiles}})
            with self.subTest(summary=summary):
                self.assertEqual((row['authors'], row['authors_complete']), (names, complete))
                self.assertEqual(row['authors_truncated'], '…' in summary)

    # Partial result pages
    def assert_partial(self, code, report, provider, count):
        self.assertEqual(code, 2)
        self.assertEqual(len(report['records']), count)
        self.assertIn('不完整', report['provider_evidence'][provider]['incomplete'])

    def s2_pages(self, s2):
        paper = {'paperId': 'p1', 'title': TITLE, 'authors': [{'name': 'Ada Lovelace'}]}

        def page(url, params):
            if not params['offset']:
                return {'total': 200, 'next': 1, 'data': [paper]}
            # Raised on call: the deadline is registered when the error is built.
            raise self.module('research_common').RetryDeferred(3600, 'S2 HTTP 429')

        return patch.object(s2, '_get_with_retry', side_effect=page)

    def test_s2_later_page_failure_keeps_rows_and_the_deadline(self):
        s2 = self.module('s2_search')
        with self.s2_pages(s2):
            code, report = self.run_provider(s2, '-q', 'columns', '-n', '2')
        self.assert_partial(code, report, 's2', 1)
        self.assertEqual(report['provider_evidence']['s2']['status'], 'incomplete')
        self.assertTrue(report['provider_evidence']['s2']['deferred_retries'])
        self.assertTrue(self.module('paper_research').future_deferral(report))

    def test_s2_fallback_still_runs_and_keeps_both_sets_of_rows(self):
        s2, batch = self.module('s2_search'), self.module('paper_research')
        other = self.module('research_records').normalize_record(
            {'title': 'Another study of reactive columns', 'authors': ['Bo Chen']}, 'arxiv_download')
        requested = []

        def execute(job, request, output, timeout):
            requested.append(request['count'])
            job.update(status='ok', history=[{'manifest': 'm'}],
                       result={'exit_code': 0, 'records': [other], 'downloads': []})

        with self.s2_pages(s2), patch.object(batch, 'execute_job', side_effect=execute):
            code, report = self.run_provider(s2, '-q', 'columns', '-n', '3', '--save',
                                             '--fallback-sources', 'arxiv')
        # The alternate rows fill in, but S2 stays incomplete so that a batch retries it.
        self.assertEqual((code, len(report['records']), requested), (2, 2, [2]))
        evidence = report['provider_evidence']
        self.assertEqual((evidence['s2']['status'], evidence['fallback_used']), ('incomplete', True))
        self.assertIn('s2_search', evidence['effective_sources'])
        self.assertFalse(batch.reusable({'status': 'failed', 'result': report}, False))
        saved = [path for path in self.folder.glob('*.json') if path.name.startswith('s2')]
        self.assertEqual(len(saved), 1, sorted(path.name for path in self.folder.glob('*.json')))

    def test_s2_rows_are_attributed_when_the_fallback_also_fails(self):
        s2, batch = self.module('s2_search'), self.module('paper_research')

        def execute(job, request, output, timeout):
            job.update(status='failed', history=[{'manifest': 'm'}],
                       result={'exit_code': 2, 'records': [], 'downloads': []})

        with self.s2_pages(s2), patch.object(batch, 'execute_job', side_effect=execute):
            code, report = self.run_provider(s2, '-q', 'columns', '-n', '2', '--fallback-sources', 'arxiv')
        self.assertEqual((code, len(report['records'])), (2, 1))
        self.assertIn('s2_search', report['provider_evidence']['effective_sources'])

    def test_core_later_page_failure_keeps_rows(self):
        core, common = self.module('core_search'), self.module('research_common')
        first = reply({'totalHits': 50, 'results': [{'id': n, 'title': f'{TITLE} {n}'} for n in range(10)]})
        with patch.object(core, '_core_page', side_effect=[first, common.ResearchError('boom')]):
            code, report = self.run_provider(core, '-q', 'columns', '-n', '20')
        self.assert_partial(code, report, 'core', 10)
        with patch.object(core, '_core_page', side_effect=common.ResearchError('boom')):
            code, report = self.run_provider(core, '-q', 'columns', '-n', '20')
        self.assertEqual((code, report['records']), (2, []))

    def test_serpapi_later_page_failure_keeps_rows(self):
        scholar, common = self.module('gscholar_search'), self.module('research_common')
        rows = [{'title': f'{TITLE} {n}'} for n in range(10)]
        with patch.object(scholar, 'SERPAPI_KEY', 'fixture'), \
                patch.object(scholar, '_serpapi_page', side_effect=[({}, rows), common.ResearchError('boom')]):
            code, report = self.run_provider(scholar, '-q', 'columns', '-n', '20')
        self.assert_partial(code, report, 'gscholar', 10)

    def test_scholar_scrapling_later_page_failure_keeps_rows(self):
        try:
            from scrapling.parser import Selector
            from scrapling.fetchers import StealthyFetcher
        except ImportError:
            self.skipTest('Install scripts/requirements-test.txt for HTML fixture tests')
        scholar = self.module('gscholar_search')
        card = f'<div class="gs_r gs_or"><h3 class="gs_rt"><a href="https://x.invalid/1">{TITLE}</a></h3></div>'
        first = Selector(f'<html><body>{card}<a href="/scholar?start=10&q=x">Next</a></body></html>')
        blocked = Selector('<html><head><title>Verifying</title></head><body>captcha</body></html>')
        with patch.object(StealthyFetcher, 'fetch', side_effect=[first, blocked]), patch.object(scholar.time, 'sleep'):
            data = scholar.search_scrapling('columns', count=20)
        self.assertEqual(len(data['results']), 1)
        self.assertIn('不完整', data['incomplete'])

    # Resume
    def test_failed_retry_keeps_records_and_exports(self):
        batch = self.module('paper_research')
        record = self.module('research_records').normalize_record(
            {'title': TITLE, 'doi': '10.1000/own'}, 'crossref_search')
        outcomes = iter([[record], []])

        def child(command, **kwargs):
            evidence = Path(command[command.index('--manifest') + 1])
            evidence.parent.mkdir(parents=True, exist_ok=True)
            evidence.write_text(json.dumps({'exit_code': 2, 'records': next(outcomes), 'downloads': []}),
                                encoding='utf-8')
            return subprocess.CompletedProcess(command, 2, '', '')

        manifest = self.folder / 'batch.json'
        with patch.object(batch, 'run_tree', side_effect=child):
            self.assertEqual(batch.main(['-q', 'columns', '--source', 'crossref', '--manifest', str(manifest),
                                         '--output-dir', str(self.folder), '--export', 'bibtex']), 3)
            self.assertEqual(batch.main(['--resume', str(manifest)]), 3)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(len(report['records']), 1)
        self.assertTrue(report['jobs'][0]['result']['records_from_earlier_attempt'])
        self.assertIn('10.1000/own', (self.folder / 'batch.bib').read_text(encoding='utf-8'))

    def test_successful_retry_replaces_earlier_results(self):
        keep = self.module('paper_research').keep_earlier
        previous = {'records': [{'title': 'old'}], 'downloads': [{'success': True}]}
        done = {'exit_code': 0, 'records': [], 'downloads': []}
        self.assertEqual(keep(previous, done), done)
        failed = keep(previous, {'exit_code': 2, 'records': [], 'downloads': [{'success': False}]})
        self.assertEqual((failed['records'], failed['downloads']), (previous['records'], previous['downloads']))

    def test_failed_retry_combines_downloads_of_both_attempts(self):
        def row(identity, success):
            return {'requested_id': identity, 'title': identity, 'success': success}

        result = self.module('paper_research').keep_earlier(
            {'downloads': [row('a', True), row('b', True), row('c', False)]},
            {'exit_code': 3, 'downloads': [row('a', False), row('c', True)]})
        self.assertEqual(sorted((item['requested_id'], item['success']) for item in result['downloads']),
                         [('a', True), ('b', True), ('c', True)])
        gone = {**row('a', True), 'artifacts': [{'artifact': str(self.folder / 'deleted.pdf')}]}
        result = self.module('paper_research').keep_earlier(
            {'downloads': [gone]}, {'exit_code': 3, 'downloads': [row('a', False)]})
        self.assertEqual([item['success'] for item in result['downloads']], [False])

    # Existing PDFs
    def test_a_different_existing_pdf_is_kept_under_another_name(self):
        common = self.module('research_common')
        path = self.folder / 'article.pdf'
        original, newer = pdf_bytes(200), pdf_bytes(300)
        path.write_bytes(original)
        for _ in range(2):
            common.save_pdf(newer, path, identity='https://fixture.invalid/a.pdf')
        self.assertEqual(path.read_bytes(), newer)
        copies = list(self.folder.glob('article*.previous-*.pdf'))
        self.assertEqual([copy.read_bytes() for copy in copies], [original])
        # A copy that was edited afterwards must not stand in for the original.
        copies[0].write_bytes(b'edited')
        path.write_bytes(original)
        common.save_pdf(newer, path, identity='https://fixture.invalid/a.pdf')
        self.assertIn(original, [copy.read_bytes() for copy in self.folder.glob('article*.previous-*.pdf')])

    def test_a_briefly_locked_existing_pdf_is_still_read(self):
        common = self.module('research_common')
        attempts = iter([PermissionError('locked'), b'old'])

        def read():
            value = next(attempts)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(common.sys, 'platform', 'win32'), patch.object(common.time, 'sleep'):
            self.assertEqual(common._read_existing(type('P', (), {'read_bytes': staticmethod(read)})()), b'old')

    def test_a_rejected_download_leaves_no_extra_copy(self):
        common = self.module('research_common')
        path = self.folder / 'article.pdf'
        path.write_bytes(pdf_bytes(200))
        with self.assertRaises(common.InvalidPdfError):
            common.save_pdf(b'%PDF-broken', path, identity='https://fixture.invalid/a.pdf')
        self.assertEqual(sorted(item.name for item in self.folder.glob('*.pdf')), ['article.pdf'])

    # Console encoding
    def test_characters_outside_the_code_page_are_escaped_not_fatal(self):
        raw = BytesIO()
        stream = TextIOWrapper(raw, encoding='cp950')
        with patch.object(sys, 'stdout', stream):
            self.module('research_cli').tolerate_console_encoding()
        text = 'Müller 甲烷 \U0001f600'
        stream.write(json.dumps(text, ensure_ascii=False))
        stream.flush()
        self.assertEqual(json.loads(raw.getvalue().decode('cp950')), text)

    def test_plan_output_survives_a_legacy_code_page(self):
        environment = dict(os.environ, PYTHONIOENCODING='cp950', PYTHONUTF8='0',
                           USERPROFILE=str(self.folder), HOME=str(self.folder))
        done = subprocess.run(
            [sys.executable, '-B', str(SCRIPTS / 'paper_research.py'), '--plan', '-q', 'Müller reactor',
             '--source', 'crossref', '--output-dir', str(self.folder)],
            capture_output=True, env=environment, timeout=60)
        self.assertNotIn(b'UnicodeEncodeError', done.stdout + done.stderr)
        self.assertIsInstance(json.loads(done.stdout.decode('cp950')), dict)


if __name__ == '__main__':
    unittest.main()
