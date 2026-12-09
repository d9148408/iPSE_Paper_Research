"""Offline regressions for the medium and low findings of the second 2.2.8 review.

All fixtures are synthetic. No live provider, key or entitlement is tested.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile
from unittest.mock import patch

import requests

import test_release_228_followup as base
import test_release_224_batch as batch224
import test_release_223_core as core

TITLE = base.TITLE
DOI = '10.1234/abc'


def response(status=200, body=b'', headers=None, url='https://fixture.invalid/'):
    made = requests.Response()
    made.status_code = status
    made._content = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    made._content_consumed = True
    made.headers.update(headers or {})
    made.url = url
    return made


class LowMedium228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider

    # ── Process runner, retries and batch state ──────────────────────────────
    def test_child_exit_decides_completion_when_a_grandchild_keeps_the_pipe(self):
        runner = self.module('process_runner')
        child = textwrap.dedent('''
            import subprocess, sys
            subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
            print('child done', flush=True)
        ''')
        started = time.monotonic()
        result = runner.run_tree([sys.executable, '-c', child], 25)
        self.assertEqual(result.returncode, 0)
        self.assertIn('child done', result.stdout)
        self.assertLess(time.monotonic() - started, 20)

    def test_child_pipes_are_closed(self):
        import gc
        import warnings
        runner = self.module('process_runner')
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', ResourceWarning)
            runner.run_tree([sys.executable, '-c', 'print(1)'], 25)
            gc.collect()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_retry_after_is_capped_and_never_crashes(self):
        common = self.module('research_common')
        for value in (999999999, 1e300, float('inf')):
            with self.subTest(value=value):
                error = common.RetryDeferred(value)
                self.assertEqual(error.retry_after, common.MAX_RETRY_DEFERRAL)
                self.assertEqual(common.DEFERRED_RETRIES[-1]['requested_retry_after'], repr(value))
        with self.assertRaises(common.RetryDeferred) as caught:
            common.retry_delay('Fri, 31 Dec 9999 23:59:59 GMT', maximum=30)
        self.assertEqual(caught.exception.retry_after, common.MAX_RETRY_DEFERRAL)

    def test_future_or_invalid_arxiv_schedule_waits_once_instead_of_failing(self):
        state_module, env_loader = self.module('http_state'), self.module('env_loader')
        state = env_loader.ENV_FILE.parent / 'http-state' / 'arxiv.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        for value in (time.time() + 8 * 3600, 'soon', -5, True):
            state.write_text(json.dumps({'started_at': value}), encoding='utf-8')
            with self.subTest(value=value), patch.object(state_module.time, 'sleep') as sleep:
                with state_module.arxiv_api_slot('https://export.arxiv.org/api/query'):
                    pass
                self.assertLessEqual(max([call.args[0] for call in sleep.call_args_list] or [0]), 3.5)
            self.assertLess(json.loads(state.read_text())['started_at'], time.time() + 1)

    def test_abbreviated_download_option_still_requires_a_download(self):
        common, cli = self.module('research_common'), self.module('research_cli')
        manifest = self.folder / 'run-abbrev.json'

        def main():
            parser = argparse.ArgumentParser()
            parser.add_argument('--download', action='store_true')
            cli.add_common_arguments(parser)
            args = parser.parse_args(['--downl', '--output-dir', str(self.folder), '--manifest', str(manifest)])
            cli.configure_common(args, {'__file__': 'fixture_search.py'})

        with patch.object(sys, 'argv', ['x', '--downl']), self.assertRaises(SystemExit) as caught:
            common.run_cli(main)
        self.assertEqual(caught.exception.code, 3)


class Batch228(unittest.TestCase):
    setUp = batch224.Batch224.setUp
    record = batch224.Batch224.record
    report = batch224.Batch224.report
    write = batch224.Batch224.write
    evidence = batch224.Batch224.evidence

    def test_interrupted_attempt_keeps_records_of_the_earlier_attempt(self):
        B = batch224.B
        report = self.report(); job = report['jobs'][0]
        job.update(status='failed', result={'exit_code': 2, 'records': [self.record()], 'downloads': []})
        orphan = self.evidence(report); orphan.parent.mkdir(parents=True)
        orphan.write_text(json.dumps({'exit_code': 2, 'records': [], 'downloads': []}), encoding='utf-8')
        B.next_evidence(job, report['request'], self.output)
        self.assertEqual([r['title'] for r in job['result']['records']], [self.record()['title']])

    def test_blocked_source_keeps_records_of_the_earlier_attempt(self):
        B = batch224.B
        report = self.report(); job = report['jobs'][0]
        when = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        job.update(status='failed', history=[{'manifest': 'm', 'exit_code': 2}],
                   result={'exit_code': 2, 'records': [self.record()], 'downloads': [],
                           'deferred_retries': [{'retry_at': when}]})
        self.write(report)
        with patch.object(B, 'run_tree', side_effect=AssertionError('Must respect the source deadline')):
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 3)
        result = json.loads(self.manifest.read_text())['jobs'][0]['result']
        self.assertEqual([r['title'] for r in result['records']], [self.record()['title']])

    def test_second_run_of_one_batch_is_refused_while_the_first_holds_it(self):
        B = batch224.B
        self.write(self.report())
        with B.batch_lock(self.manifest.resolve()), \
                patch.object(B, 'run_tree', side_effect=AssertionError('Second run must not execute jobs')):
            with self.assertRaises(RuntimeError):
                B.main(['--resume', str(self.manifest)])
            self.assertEqual(B.cli(['--resume', str(self.manifest)]), 2)

    def test_lock_files_are_not_left_by_refused_requests(self):
        B = batch224.B
        missing = self.root / 'typo' / 'deep' / 'b.json'
        with self.assertRaises(OSError):
            B.main(['--resume', str(missing)])
        self.assertFalse((self.root / 'typo').exists())
        self.write(self.report())
        with self.assertRaises(SystemExit):
            B.main(['-q', 'membrane', '--source', 'crossref', '--manifest', str(self.manifest)])
        self.assertFalse(self.manifest.with_name(self.manifest.name + '.lock').exists())

    def test_job_timeout_must_stay_within_one_week(self):
        B = batch224.B
        self.write(self.report())
        for value in (str(B.MAX_JOB_TIMEOUT + 1), '0'):
            with self.subTest(value=value), self.assertRaises(SystemExit) as caught:
                B.main(['--resume', str(self.manifest), '--job-timeout', value])
            self.assertEqual(caught.exception.code, 2)


class Config228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider

    def test_comments_blanks_quotes_and_placeholders(self):
        parse = self.module('env_loader')._parse_env_line
        cases = {'S2_API_KEY=  # paste key here': '', 'S2_API_KEY=abc123 # note': 'abc123',
                 'S2_API_KEY="abc#123"': 'abc#123', "S2_API_KEY='abc 123' # note": 'abc 123',
                 'S2_API_KEY=abc#123': 'abc#123', 'S2_API_KEY="abc123': None, "S2_API_KEY=abc123'": None,
                 'S2_API_KEY="abc" trailing': None, 'S2_API_KEY=your_s2_key': None, 'S2_API_KEY=<key>': None,
                 'S2_API_KEY=xxxxxxxx': None}
        for line, value in cases.items():
            with self.subTest(line=line):
                self.assertEqual(parse(line), ('S2_API_KEY', value))

    def test_doctor_reports_an_unusable_value_as_an_issue(self):
        env_loader, capabilities = self.module('env_loader'), self.module('research_capabilities')
        env_loader.ENV_FILE.write_text('S2_API_KEY=your_s2_key\n', encoding='utf-8')
        report = capabilities.inspect_config()
        public = report[0] if isinstance(report, tuple) else report
        self.assertIn('unusable_value', json.dumps(public))
        # The loader reads it as blank, so it does not block a plan.
        self.assertEqual(public['state'], 'ok')

    def test_email_addresses_are_never_template_text(self):
        parse = self.module('env_loader')._parse_env_line
        for value in ('your_name@gmail.com', 'your-lab@uni.edu', 'paste.lab@x.org'):
            with self.subTest(value=value):
                self.assertEqual(parse('UNPAYWALL_EMAIL=' + value), ('UNPAYWALL_EMAIL', value))

    def test_a_fixed_configuration_is_read_again_and_other_tools_are_unaffected(self):
        env_loader, cli = self.module('env_loader'), self.module('research_cli')
        args = argparse.Namespace(output_dir=str(self.folder), manifest=None, export=[], version_policy='any',
                                  max_pdf_mb=100)
        env_loader.ENV_FILE.unlink()
        try:
            env_loader.load_env(strict=False)
            self.assertTrue(env_loader.LOAD_ERROR)
            cli.configure_common(args, {'__file__': 'arxiv_download.py'})  # never reads the file
            env_loader.ENV_FILE.write_text('', encoding='utf-8')
            cli.configure_common(args, {'__file__': 'pubmed_search.py', 'load_env': env_loader.load_env})
            self.assertIsNone(env_loader.LOAD_ERROR)
        finally:
            env_loader.ENV_FILE.write_text('', encoding='utf-8')
            env_loader.load_env(strict=False)

    def test_unreadable_configuration_ends_with_exit_2_and_a_manifest(self):
        env_loader, pubmed = self.module('env_loader'), self.module('pubmed_search')
        for name, data in (('cp950', '# 設定\nS2_API_KEY=\n'.encode('cp950')),
                           ('utf16', 'S2_API_KEY=\n'.encode('utf-16')), ('missing', None)):
            with self.subTest(name=name):
                if data is None:
                    env_loader.ENV_FILE.unlink(missing_ok=True)
                else:
                    env_loader.ENV_FILE.write_bytes(data)
                try:
                    env_loader.load_env(strict=False)
                    self.assertTrue(env_loader.LOAD_ERROR)
                    code, report = self.run_provider(pubmed, '-q', 'columns', '-n', '1')
                finally:
                    env_loader.ENV_FILE.write_text('', encoding='utf-8')
                    env_loader.load_env(strict=False)
                self.assertEqual(code, 2)
                self.assertIn('manage_skill.py', report['error']['message'])
        with self.assertRaises(env_loader.ConfigError):
            env_loader.ENV_FILE.write_bytes('￾\x00x'.encode('utf-16-le'))
            try:
                env_loader.load_env()
            finally:
                env_loader.ENV_FILE.write_text('', encoding='utf-8')
                env_loader.load_env(strict=False)

    def test_package_scan_ignores_template_text_and_unusable_lines(self):
        manage, env_loader = self.module('manage_skill'), self.module('env_loader')
        env_loader.ENV_FILE.write_text('S2_API_KEY=your_s2_key\nCORE_API_KEY="unterminated-secret-value\n',
                                       encoding='utf-8')
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'pkg.zip'
            with patch.object(manage, 'package_files', return_value=[]), \
                    patch.object(manage, 'verify_archive', side_effect=lambda path: path):
                manage.build_package(output)
            with zipfile.ZipFile(output) as archive:
                info = archive.getinfo('ipse-paper-research/package-manifest.json')
        self.assertEqual((info.create_system, info.external_attr >> 16), (3, 0o100644))


class Pdf228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module

    def evidence(self, page, expected=None):
        evidence = self.module('pdf_evidence')
        expected = expected or {'title': TITLE, 'authors': ['Ada Lovelace'], 'doi': DOI}
        with patch.object(evidence, 'read_pdf', return_value=([page], 1)):
            return evidence.article_evidence(b'', expected)

    def test_correction_and_retraction_notices_are_not_the_article(self):
        body = f'{TITLE}\nAda Lovelace\nhttps://doi.org/{DOI}\nAbstract: We study columns.'
        self.assertEqual(self.evidence(body)['identity_status'], 'identity_verified')
        for label in ('Author Correction: ', 'Publisher Correction\n', 'Retraction Note: ', 'Erratum to: ',
                      'Editorial Expression of Concern\n', 'Corrigendum\n'):
            with self.subTest(label=label):
                result = self.evidence(label + body)
                self.assertEqual((result['identity_status'], result['document_kind']), ('needs_review', 'notice'))
        title = 'Correction of systematic errors in column models'
        result = self.evidence(f'{title}\nAda Lovelace\nAbstract: x', {'title': title, 'authors': ['Ada Lovelace']})
        self.assertEqual(result['document_kind'], 'article_candidate')

    def test_save_rejects_a_notice(self):
        common = self.module('research_common')
        data = core.text_pdf(f'Author Correction: {TITLE}\nAda Lovelace\nhttps://doi.org/{DOI}\nAbstract: x')
        token = common._ARTICLE_CONTEXT.set({'doi': DOI, 'title': TITLE, 'authors': ['Ada Lovelace']})
        try:
            with self.assertRaises(common.InvalidPdfError):
                common.save_pdf(data, self.folder / 'notice.pdf', 'https://fixture.invalid/x', 'doi:' + DOI)
        finally:
            common._ARTICLE_CONTEXT.reset(token)
        self.assertFalse((self.folder / 'notice.pdf').exists())

    def test_arxiv_own_stamp_outweighs_a_cited_identifier(self):
        expected = {'title': 'Sparse attention for long sequences', 'authors': ['Kim Lee'], 'arxiv_id': '2301.00001'}
        own = 'arXiv:2301.00001v2 [cs.LG] 3 Feb 2023\nSparse attention for long sequences\nKim Lee\nAbstract: x'
        other = 'arXiv:2402.00002v1 [cs.CL] 1 Feb 2024\nOther paper\nPat Doe\nAbstract: x\narXiv:2301.00001 is cited'
        self.assertEqual(self.evidence(own, expected)['identity_status'], 'identity_verified')
        self.assertEqual(self.evidence(other, expected)['identity_status'], 'identity_mismatch')

    def test_doi_marks_glued_words_wrapped_lines_and_prefixes(self):
        cases = (f'{TITLE}\nAda Lovelace\nhttps://doi.org/10.1234/abc⟩\nAbstract: x',
                 f'{TITLE}\nAda Lovelace\nhttps://doi.org/10.1234/abcReceived 1 May 2020\nAbstract: x',
                 f'{TITLE}\nAda Lovelace\nhttps://doi.org/10.1234/\nabc\nAbstract: x')
        for page in cases:
            with self.subTest(page=page[-40:]):
                self.assertEqual(self.evidence(page)['identity_status'], 'identity_verified')
        # A header DOI cut at a separator is the expected one, not a conflict.
        page = f'https://doi.org/10.1234/abc\n{TITLE}\nAda Lovelace\nAbstract: x'
        result = self.evidence(page, {'doi': '10.1234/abc.def', 'title': TITLE, 'authors': ['Ada Lovelace']})
        self.assertEqual(result['identity_status'], 'identity_verified')
        page = f'https://doi.org/10.1234/zzz\n{TITLE}\nAda Lovelace\nAbstract: x'
        self.assertEqual(self.evidence(page)['identity_status'], 'identity_mismatch')
        # A sibling whose DOI is a prefix of the expected one is another work.
        for header, wanted in (('10.18653/v1/2020.acl-main.1', '10.18653/v1/2020.acl-main.10'),
                               ('10.1007/978-3-030-58452-8_1', '10.1007/978-3-030-58452-8_12')):
            with self.subTest(header=header):
                page = f'DOI: {header}\nOther Title\nPat Doe\nAbstract: x'
                result = self.evidence(page, {'doi': wanted, 'title': TITLE, 'authors': ['Ada Lovelace']})
                self.assertEqual(result['identity_status'], 'identity_mismatch')
        # Rejoining is linear: a long unbroken DOI-like run stays fast.
        started = time.monotonic()
        self.module('pdf_evidence').joined_doi_lines(('10.1234/' * 6000) + '\nabc')
        self.assertLess(time.monotonic() - started, 1)

    def test_title_forms_and_other_languages_bibliographies(self):
        import unicodedata
        title = 'Thermodynamic analysis of café effluent recovery'
        page = unicodedata.normalize('NFD', title) + '\nAda Lovelace\nAbstract: x'
        self.assertTrue(self.evidence(page, {'title': title, 'authors': ['Ada Lovelace']})['title_match'])
        for heading in ('参考文献', 'Références', 'Literaturverzeichnis', '참고문헌', 'Referencias bibliográficas'):
            page = f'Another study\nPat Doe\nAbstract: x\n{heading}\n[1] Lovelace A. {TITLE}. doi:{DOI}'
            with self.subTest(heading=heading):
                result = self.evidence(page)
                self.assertFalse(result['doi_match'] or result['title_match'])

    def test_long_cjk_titles_keep_names_within_255_bytes(self):
        common = self.module('research_common')
        path = common.pdf_path(self.folder, '連續製程之動態最適化與模型預測控制' * 5, 'doi:10.1234/' + 'a' * 40)
        self.assertLessEqual(len(path.with_suffix('.pdf.json').name.encode('utf-8')), 255)


class Records228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider

    def record(self, source='crossref', **row):
        return self.module('research_records').normalize_record({'title': TITLE, **row}, source)

    def test_identifier_spellings_merge(self):
        merge = self.module('research_records').merge_records
        for first, second in (({'pmcid': '12345'}, {'pmcid': 'pmc12345'}),
                              ({'arxiv_id': 'arXiv:2301.00001'}, {'arxiv_id': '2301.00001v2'}),
                              ({'doi': 'https://www.doi.org/10.1234/ABC'}, {'doi': 'doi.org/10.1234/abc'}),
                              ({'doi': 'DOI 10.1234/abc'}, {'doi': '10.1234/abc'})):
            with self.subTest(first=first):
                self.assertEqual(len(merge([self.record(**first), self.record('pubmed', **second)])), 1)
        self.assertEqual(self.module('research_common').clean_doi('https://www.doi.org/10.1234/a%3Cb'), '10.1234/a<b')

    def test_weak_merge_compares_authors_and_unicode_forms(self):
        merge = self.module('research_records').merge_records
        first = self.record(title='Ａ study of ﬁlters in reactors', authors=['Smith, John'], year=2020)
        second = self.record('s2', title='A study of filters in reactors', authors=['John Smith'], year=2020)
        self.assertEqual(len(merge([first, second])), 1)

    def test_initials_never_replace_full_names(self):
        # Kept from 2.2.2: "Smith J" need not be John Smith, so a complete list
        # of initials does not replace an earlier incomplete list of full names.
        # The conflict is recorded; the result depends on which came first.
        merge = self.module('research_records').merge_records
        short = self.record('s2', doi=DOI, authors='John Smith, Jane Doe et al.')
        initials = self.record('pubmed', doi=DOI, authors=['Smith J', 'Doe J', 'Lee K'])
        merged = merge([short, initials])[0]
        self.assertEqual((merged['authors'], merged['authors_complete']), (['John Smith', 'Jane Doe'], False))
        self.assertTrue(merged['conflicts'])
        merged = merge([initials, short])[0]
        self.assertEqual((merged['authors'], merged['authors_complete']), (['Smith J', 'Doe J', 'Lee K'], True))

    def test_author_strings_and_placeholders(self):
        split = self.module('research_records').split_author_text
        self.assertEqual(split('Food and Drug Administration'), ['Food and Drug Administration'])
        self.assertEqual(split('Smith, John; Doe, Jane'), ['Smith, John', 'Doe, Jane'])
        self.assertEqual(split('Smith, John and Doe, Jane'), ['Smith, John', 'Doe, Jane'])
        self.assertEqual(split('A Smith, B Jones, and C Lee'), ['A Smith', 'B Jones', 'C Lee'])
        record = self.record(venue='N/A', journal='Real Journal', authors=['N/A', 'Ada Lovelace'], year='N/A')
        self.assertEqual((record['venue'], record['authors'], record['year']), ('Real Journal', ['Ada Lovelace'], None))
        cli = self.module('research_cli')
        cli.STATE.update(records=[])
        cli.capture_records({'results': [{'title': 'N/A', 'doi': DOI}]}, 'gscholar_search')
        self.assertEqual(cli.STATE['records'], [])

    def test_exports_neutralise_formulas_and_line_separators(self):
        export = self.module('research_records').export_records
        for value in ('\t=1+1', '\r=1+1'):
            with self.subTest(value=repr(value)):
                self.assertIn("'" + value, export([self.record(venue=value)], 'csv'))
        ris = export([self.record(title='Title ER  - \x0bTY  - JOUR')], 'ris')
        self.assertEqual([line for line in ris.splitlines() if line.startswith('ER  -')], ['ER  - '])

    def test_metadata_text_drops_repeated_formula_forms_and_abstract_heading(self):
        plain = self.module('provider_metadata').plain_text
        mathml = ('<jats:title>Abstract</jats:title><jats:p>We find <mml:math><mml:semantics><mml:msup>'
                  '<mml:mi>x</mml:mi><mml:mn>2</mml:mn></mml:msup><mml:annotation encoding="application/x-tex">'
                  'x^2</mml:annotation></mml:semantics></mml:math> grows.</jats:p>')
        self.assertEqual(plain(mathml), 'We find x2 grows.')
        alternatives = ('<jats:p>Value <jats:alternatives><mml:math><mml:mi>y</mml:mi></mml:math>'
                        '<jats:tex-math>y_tex</jats:tex-math></jats:alternatives> ok. <jats:sec><jats:title>'
                        'Methods</jats:title><jats:p>m</jats:p></jats:sec></jats:p>')
        self.assertEqual(plain(alternatives), 'Value y ok. Methods m')
        self.assertEqual(plain('Title with <i>E. coli</i> and a < b'), 'Title with E. coli and a < b')
        # An unclosed annotation does not swallow the rest of the text.
        self.assertEqual(plain('a <mml:annotation>x^2 b'), 'a x^2 b')
        abstract = self.module('provider_metadata').abstract_text
        self.assertEqual(abstract('<abstract><p>Hello <xref ref-type="bibr">1</xref> world, p<0.05.</p></abstract>'),
                         'Hello 1 world, p<0.05.')
        self.assertEqual(self.record(authors=['Na', 'Li Na'])['authors'], ['Na', 'Li Na'])

    def test_openalex_keeps_usable_works_beside_a_malformed_one(self):
        discovery, common = self.module('discovery_search'), self.module('research_common')
        works = {'meta': {'count': 2}, 'results': [{'id': 'https://openalex.org/W1', 'title': TITLE,
                                                    'publication_year': 2020},
                                                   {'id': 'https://openalex.org/W2', 'title': 'Other',
                                                    'authorships': 'not a list'}]}
        with patch.object(discovery, 'safe_get', return_value=response(body=works)):
            code, report = self.run_provider(type('M', (), {'main': staticmethod(
                lambda: discovery.main('openalex')), 'time': time})(), '-q', 'columns', '-n', '2')
        self.assertEqual(code, 2)
        self.assertEqual([r['title'] for r in report['records']], [TITLE])

    def test_percent_encoded_credentials_are_masked(self):
        common = self.module('research_common')
        url = ('https://idp.invalid/login?next=https%3A%2F%2Fapi.invalid%2Fpdf%3Ftoken%3Dabc123secret%26id%3D7')
        self.assertNotIn('abc123secret', common.safe_error('failed ' + url))
        masked = common.safe_data({'url': url})['url']
        self.assertNotIn('abc123secret', masked)
        self.assertIn('%26id%3D7', masked)


class Providers228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider

    def test_core_rejected_key_switches_the_rest_of_the_run_to_anonymous(self):
        core = self.module('core_search')
        calls = []

        def fetch(url, params=None, headers=None, **kwargs):
            calls.append((dict(params), dict(headers)))
            if 'Authorization' in headers:
                return response(401, {'message': 'Invalid key'})
            rows = [{'id': len(calls) * 100 + n, 'title': f'{TITLE} {len(calls)} {n}'} for n in range(params['limit'])]
            return response(body={'totalHits': 100, 'results': rows})

        with patch.object(core, 'CORE_API_KEY', 'fixture-core-key'), patch.object(core, '_KEY_REJECTED', False), \
                patch.object(core, 'safe_get', side_effect=fetch):
            code, report = self.run_provider(core, '-q', 'columns', '-n', '40')
            interval = core._req_interval()  # anonymous pacing for the rest of the run
        self.assertEqual((code, len(report['records'])), (0, 40))
        self.assertEqual(report['provider_evidence']['core']['authentication'], 'key_rejected_anonymous_retry')
        self.assertIn('Authorization', calls[0][1])
        later = calls[2:]
        self.assertTrue(later)
        self.assertTrue(all('Authorization' not in headers for _, headers in later))
        self.assertEqual(later[0][0]['limit'], 10)
        self.assertEqual(interval, 6.5)

    def test_core_cache_identity_falls_back_to_arxiv_and_output_ids(self):
        core = self.module('core_search')
        base_row = {'title': TITLE, 'core_id': '', 'doi': '', 'download_url': '', 'source_urls': []}
        self.assertEqual(core._core_identity({**base_row, 'arxiv_id': '2301.00001'}), 'core-work:2301.00001')
        first = core._core_identity({**base_row, 'output_ids': [101]})
        second = core._core_identity({**base_row, 'output_ids': [202]})
        self.assertEqual((first, second), ('core-work:101', 'core-work:202'))
        common = self.module('research_common')
        self.assertNotEqual(common.pdf_path(self.folder, TITLE, first), common.pdf_path(self.folder, TITLE, second))
        self.assertEqual(core._core_identity(base_row), '')

    def test_github_rate_limit_incomplete_results_and_saved_files(self):
        github = self.module('github_search')
        reset = str(int(time.time()) + 600)
        limited = response(403, {'message': 'API rate limit exceeded'},
                           {'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': reset})
        with patch.object(github, 'safe_get', return_value=limited):
            code, report = self.run_provider(github, '-q', 'columns')
        self.assertEqual(code, 2)
        self.assertGreater(report['deferred_retries'][0]['retry_after'], 500)
        rows = {'total_count': 1, 'incomplete_results': True,
                'items': [{'full_name': 'fixture/columns', 'html_url': 'https://github.invalid/c'}]}
        with patch.object(github, 'safe_get', return_value=response(body=rows)):
            code, report = self.run_provider(github, '-q', 'columns', '--save')
            self.run_provider(github, '-q', 'other topic', '--save')
        self.assertEqual((code, len(report['records'])), (2, 1))
        self.assertIn('incomplete', report['provider_evidence']['github'])
        # Each query's file goes to --output-dir under its own name.
        self.assertEqual(len(list(self.folder.glob('repositories-*.json'))), 2)

    def test_scholar_keeps_citation_rows_without_a_link(self):
        try:
            from scrapling.parser import Selector
        except ImportError:
            self.skipTest('Install scripts/requirements-test.txt for HTML fixture tests')
        scholar = self.module('gscholar_search')
        card = ('<div class="gs_r gs_or"><h3 class="gs_rt"><span class="gs_ctu"><span class="gs_ct1">[CITATION]'
                f'</span><span class="gs_ct2">[C]</span></span> {TITLE}</h3><div class="gs_a">A Lovelace - 2020</div></div>')
        rows = scholar._parse_scholar_page(Selector(f'<html><body>{card}</body></html>'))
        self.assertEqual([row['title'] for row in rows], [TITLE])

    def test_unread_download_responses_are_closed(self):
        closed = []
        for name, call in (('wiley_search', lambda m: m.download_pdf_tdm(DOI, TITLE, self.folder)),
                           ('tandf_search', lambda m: m.download_pdf_tdm('10.1080/x', TITLE, self.folder)),
                           ('ieee_search', lambda m: m.download_pdf_ieee('123', TITLE, self.folder))):
            module = self.module(name)
            reply = response(403, b'denied')
            reply.close = lambda name=name: closed.append(name)
            token_patch = {'wiley_search': 'WILEY_TDM_TOKEN', 'tandf_search': 'TANDF_API_KEY'}.get(name)
            with self.subTest(name=name), patch.object(module, 'safe_get', return_value=reply), \
                    patch.object(module, token_patch, 'fixture') if token_patch else patch.object(module, 'time'):
                self.assertFalse(call(module))
        self.assertEqual(sorted(set(closed)), ['ieee_search', 'tandf_search', 'wiley_search'])

    def test_ieee_download_is_recorded_as_the_article_attempt(self):
        ieee, common = self.module('ieee_search'), self.module('research_common')
        sign_in = response(200, b'<html>sign in</html>', {'Content-Type': 'text/html'},
                           url='https://ieeexplore.ieee.org/servlet/Login?url=x')
        with patch.object(ieee, 'safe_get', return_value=sign_in):
            self.assertFalse(ieee.download_pdf_ieee('123', TITLE, self.folder))
        result = common.DOWNLOAD_RESULTS[-1]
        self.assertEqual((result['success'], result['title'], result['attempts'][0]['source']),
                         (False, TITLE, 'download_pdf_ieee'))

    def test_ieee_sign_in_page_and_null_page_records(self):
        ieee = self.module('ieee_search')
        self.assertTrue(ieee._sign_in_page(response(url='https://ieeexplore.ieee.org/servlet/Login?url=x')))
        self.assertFalse(ieee._sign_in_page(response(url='https://ieeexplore.ieee.org/document/1')))
        try:
            from scrapling.parser import Selector
        except ImportError:
            return
        script = '{"records": [null, {"articleNumber": "1", "articleTitle": "%s", "authors": [null]}]}' % TITLE
        page = Selector(f'<html><body><script>var x = {script};</script></body></html>')
        rows = [name for name in dir(ieee) if name.startswith('_extract') or name.startswith('_parse')]
        parsed = None
        for name in rows:
            try:
                parsed = getattr(ieee, name)(page, 5)
            except TypeError:
                continue
            if parsed:
                break
        self.assertEqual([row['title'] for row in parsed or []], [TITLE])

    def test_scopus_rows_without_a_doi_name_the_missing_doi(self):
        elsevier, common = self.module('elsevier_search'), self.module('research_common')
        rows = {'total': 1, 'results': [{'title': TITLE, 'doi': '', 'journal': 'J', 'elsevier': False,
                                         'authors': [], 'year': '2020'}]}
        with patch.object(elsevier, 'API_KEY', 'fixture'), patch.object(elsevier, 'search_scopus', return_value=rows), \
                patch.object(elsevier, 'print_results'):
            code, report = self.run_provider(elsevier, '-q', 'columns', '--download')
        self.assertEqual(report['downloads'][0]['reason'], 'Scopus record has no DOI')


if __name__ == '__main__':
    unittest.main()
