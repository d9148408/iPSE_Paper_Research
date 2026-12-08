"""Offline regressions for the ten repairs of the second 2.2.8 review."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_release_228_followup as base
import test_release_223_core as core

TITLE = base.TITLE
DOI = '10.1234/abc'


class Review228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module
    run_provider = base.Followup228.run_provider
    supplement = base.Followup228.supplement

    # 1. Supplements named by their kind or number
    def test_supplement_labels_of_more_journals_are_detected(self):
        for heading in ('Supplementary Methods', 'Supplementary Figures', 'Supplementary Tables',
                        'Supplementary Note 1', 'Supplementary Text', 'Supplementary Figures and Tables',
                        'Supplemental Figures', 'Supplementary Figures S1-S5', 'Supplementary Online Content',
                        'Additional file 1', 'Additional file 1: Table S1. Raw data', 'S1 Appendix', 'S1 Text',
                        'S1 Fig', 'SI Appendix', 'Appendix S1', 'ESM 1', 'Online Appendix', 'Extended Data',
                        'S1 Dataset', 'S1 Figure', 'S1 APPENDIX', 'Supplementary Texts',
                        'Supplementary Table S1. Raw data', 'Appendix S1. Supporting Information',
                        'Online Data Supplement', 'Data Supplement', 'Supplemental Digital Content 1', 'Web Appendix 1'):
            with self.subTest(heading=heading):
                self.assertTrue(self.supplement(heading, TITLE, 'Ada Lovelace'))

    def test_body_lines_of_pages_without_an_abstract_heading_are_not_headings(self):
        body = [f'Sentence {n} of the opening paragraph about column dynamics.' for n in range(14)]
        for lines in (
                ('Data Availability Statement: All relevant data are within the manuscript and its', 'S1 Dataset.'),
                ('Model parameters are derived from', 'Supplementary Table 1.'),
                ('(Table 1;', 'Additional file 1: Table S1).'),
                ('Online resource: https://github.com/fixture/columns',),
                (*body, 'Supplementary Note 2.'),
                (*body, 'SI Appendix.')):
            with self.subTest(lines=lines[-2:]):
                self.assertFalse(self.supplement('RESEARCH ARTICLE', TITLE, 'Ada Lovelace', *lines))

    def test_article_lines_that_mention_supplements_are_not_headings(self):
        for line in ('Supplemental content', 'Supplementary Methods describe the column model in detail',
                     'SI Appendix, Fig. S1).', 'Extended Data Fig. 2 shows the profile.',
                     'Additional file 1 lists the data.', 'Online appendix tables are given below.'):
            with self.subTest(line=line):
                self.assertFalse(self.supplement('Journal of Process Control', TITLE, 'Ada Lovelace', line,
                                                 'Abstract', 'We study columns.'))

    # 2. PubMed matches that no longer answer the query
    def test_pubmed_rejects_matches_for_the_filters_alone(self):
        pubmed, common = self.module('pubmed_search'), self.module('research_common')
        for query, errors, warnings in (
                ('xyzzyqq', {'phrasesnotfound': ['xyzzyqq']}, {}),
                ('deep learning', {'fieldsnotfound': ['pdat']}, {}),
                ('cancer', ['unexpected shape'], {}),
                ('xyzzyqq AND 2020[dp]', {'phrasesnotfound': ['xyzzyqq']}, {}),
                ('xyzzyqq AND humans[mh]', {'phrasesnotfound': ['xyzzyqq']}, {}),
                ('the Müllerxyzq', {'phrasesnotfound': ['mullerxyzq']}, {'phrasesignored': ['the']}),
                ('"xyzzy qqqq"', {}, {'quotedphrasesnotfound': ['"xyzzy qqqq"']})):
            found = base.reply({'esearchresult': {'count': '2', 'idlist': ['1', '2'], 'errorlist': errors,
                                                  'warninglist': warnings}})
            with self.subTest(query=query), patch.object(pubmed, '_get', return_value=found), \
                    patch.object(pubmed.time, 'sleep'):
                with self.assertRaises(common.ResearchError):
                    pubmed.search_pubmed(query, count=2, year='2023')
        # A dropped word among topic words, or a NOT branch, only warns.
        for query in ('deep xyzzyqq learning', 'cancer NOT xyzzyqq', 'cancer[tiab] OR xyzzyqq AND therapy'):
            found = base.reply({'esearchresult': {'count': '2', 'idlist': ['1', '2'],
                                                  'errorlist': {'phrasesnotfound': ['xyzzyqq']}}})
            with self.subTest(query=query), patch.object(pubmed, '_get', return_value=found), \
                    patch.object(pubmed.time, 'sleep'):
                self.assertEqual(pubmed.search_pubmed(query, count=2), ['1', '2'])

    def test_pubmed_year_must_be_a_year_or_a_range(self):
        pubmed = self.module('pubmed_search')
        for value in ('2O23', '2022-', '2024-2022', '20234'):
            argv = ['x', '-q', 'cancer', '--year', value, '--output-dir', str(self.folder)]
            with self.subTest(year=value), patch.object(sys, 'argv', argv), \
                    patch.object(pubmed, 'search_pubmed', side_effect=AssertionError('searched')):
                with self.assertRaises(SystemExit) as caught:
                    pubmed.main()
                self.assertEqual(caught.exception.code, 2)
        with patch.object(pubmed, 'search_pubmed', return_value=[]) as search:
            code, _ = self.run_provider(pubmed, '-q', 'cancer', '--year', ' 2022 - 2024 ')
        self.assertEqual((code, search.call_args.kwargs['year']), (0, '2022-2024'))

    # 8. S2 fields sent as null
    def test_s2_null_fields_do_not_end_the_search(self):
        s2 = self.module('s2_search')
        paper = {'paperId': 'p1', 'title': TITLE, **{key: None for key in (
            'authors', 'externalIds', 'openAccessPdf', 'influentialCitationCount', 'citationCount', 'year',
            'venue', 'journal', 'tldr', 'fieldsOfStudy', 'abstract', 'isOpenAccess')}}
        with patch.object(s2, '_get_with_retry', return_value={'total': 1, 'data': [paper]}):
            code, report = self.run_provider(s2, '-q', 'columns', '-n', '1')
        self.assertEqual((code, len(report['records'])), (0, 1))
        row = s2._parse_paper(paper)
        self.assertEqual((row['authors'], row['influential'], row['year'], row['doi']), ([], 0, 'N/A', ''))

    def test_s2_bulk_page_reads_only_the_requested_rows(self):
        s2 = self.module('s2_search')
        rows = [{'paperId': f'p{i}', 'title': f'{TITLE} {i}'} for i in range(50)]
        rows[30] = {'paperId': 'untitled'}
        with patch.object(s2, '_get_with_retry', return_value={'total': 50, 'data': rows}):
            result = s2.search_papers('columns', count=10, sort='citations')
        self.assertEqual(len(result['results']), 10)
        self.assertNotIn('incomplete', result)

    # 4. One job failing inside a batch
    def job(self, name):
        return {'id': name, 'source': 'crossref', 'mode': 'query', 'value': 'columns'}

    def test_a_job_that_cannot_start_fails_alone(self):
        batch = self.module('paper_research')
        request = {'run_id': 'r1', 'version_policy': 'any', 'max_pdf_mb': 10, 'download': False, 'count': 1}
        job = self.job('j1')
        with patch.object(batch, 'run_tree', side_effect=OSError(206, 'command line too long')):
            batch.execute_job(job, request, self.folder, 5)
        self.assertEqual((job['status'], job['result']['exit_code']), ('failed', 2))
        self.assertIn('command line too long', job['result']['error']['message'])

    def test_unusable_child_evidence_fails_the_job_and_stays_resumable(self):
        batch, state = self.module('paper_research'), self.module('batch_state')
        request = {'run_id': 'r2', 'version_policy': 'any', 'max_pdf_mb': 10, 'download': False, 'count': 1}
        contents = ('[]', '{"records": []}', '{"exit_code": 0, "records": "x"}', 'not json', '[' * 200000,
                    json.dumps({'exit_code': 0, 'provider_evidence': {'fallback_attempts': [
                        {'source': 'arxiv', 'retry_at': '2030-01-01T00:00:00'}]}}))
        for number, content in enumerate(contents):
            def child(command, timeout, env):
                evidence = Path(command[command.index('--manifest') + 1])
                evidence.parent.mkdir(parents=True, exist_ok=True)
                evidence.write_text(content, encoding='utf-8')
                return subprocess.CompletedProcess(command, 0, '', '')

            job = self.job(f'j{number}')
            with self.subTest(content=content), patch.object(batch, 'run_tree', side_effect=child):
                batch.execute_job(job, request, self.folder, 5)
                self.assertEqual(job['status'], 'failed')
                state.validate_result(job['result'])

    def test_s2_rows_survive_a_resume_that_only_used_the_alternate_source(self):
        batch, records = self.module('paper_research'), self.module('research_records')
        s2_row = records.normalize_record({'title': TITLE, 'doi': DOI}, 's2_search')
        other = records.normalize_record({'title': 'Another study of reactive columns', 'arxiv_id': '2401.00001'},
                                         'arxiv_download')
        earlier = {'exit_code': 2, 'records': [s2_row, other],
                   'provider_evidence': {'s2': {'status': 'incomplete'}}}
        # Waiting out the S2 deadline, the next attempt used arXiv alone and exited 0.
        later = {'exit_code': 0, 'records': [copy.deepcopy(other)], 'downloads': [],
                 'provider_evidence': {'s2': {'status': 'failed'}, 'fallback_used': True}}
        result = batch.keep_earlier(earlier, later)
        self.assertEqual(result['exit_code'], 2)
        self.assertEqual(sorted(row['title'] for row in result['records']), sorted([TITLE, other['title']]))
        self.assertFalse(batch.reusable({'status': 'failed', 'result': result}, False))
        complete = {**later, 'provider_evidence': {'s2': {'status': 'ok'}}}
        self.assertEqual(batch.keep_earlier(earlier, complete)['exit_code'], 0)

    # 6, 7. Stored PDFs after an upgrade or a change of title case
    def test_a_title_differing_only_in_case_reuses_the_stored_pdf(self):
        common = self.module('research_common')
        title = 'Sharing Detailed Research Data Is Associated with Increased Citation Rate'
        data = core.text_pdf(f'{title}\nHeather Piwowar, Roger Day\ndoi:{DOI}\nAbstract')
        first = common.pdf_path(self.folder, title, 'doi:' + DOI)
        common.save_pdf(data, first, 'https://fixture.invalid/a.pdf', 'doi:' + DOI)
        again = common.pdf_path(self.folder, title.lower(), 'doi:' + DOI)
        self.assertEqual(again.name, first.name)
        self.assertTrue(common.cached_pdf(again))

    def test_evidence_of_an_earlier_revision_is_judged_again(self):
        common = self.module('research_common')
        title = 'Sharing Detailed Research Data Is Associated with Increased Citation Rate'
        path = common.pdf_path(self.folder, title, 'doi:' + DOI)
        common.save_pdf(core.text_pdf(f'{title}\nHeather Piwowar\ndoi:{DOI}\nAbstract'), path,
                        'https://fixture.invalid/a.pdf', 'doi:' + DOI)
        sidecar = path.with_suffix('.pdf.json')
        record = json.loads(sidecar.read_text(encoding='utf-8'))
        record['validation_version'] = 'article-evidence-v5'
        record['validation']['identity_status'] = 'needs_review'  # the old decision
        sidecar.write_text(json.dumps(record), encoding='utf-8')
        before = sidecar.read_bytes()
        hit = common._cached_pdf_record(path)
        self.assertEqual((hit['validation']['identity_status'], hit['earlier_validation_version']),
                         ('identity_verified', 'article-evidence-v5'))
        self.assertEqual(sidecar.read_bytes(), before)  # a check alone writes nothing
        self.assertTrue(common.cached_pdf(path))
        stored = json.loads(sidecar.read_text(encoding='utf-8'))
        self.assertEqual((stored['validation_version'], stored['validation']['identity_status']),
                         (common.PDF_VALIDATION_VERSION, 'identity_verified'))
        self.assertNotIn('_judged_again', stored)
        # A newer revision than this code knows is left alone.
        sidecar.write_text(json.dumps({**stored, 'validation_version': 'article-evidence-v999'}), encoding='utf-8')
        self.assertIsNone(common._cached_pdf_record(path))
        # Different bytes are no longer the file the evidence describes.
        sidecar.write_text(json.dumps(record), encoding='utf-8')
        path.write_bytes(core.text_pdf('Another article\nBo Chen'))
        self.assertIsNone(common._cached_pdf_record(path))

    def test_resume_does_not_reuse_a_result_decided_by_earlier_rules(self):
        common, batch = self.module('research_common'), self.module('paper_research')
        title = 'Sharing Detailed Research Data Is Associated with Increased Citation Rate'
        path = common.pdf_path(self.folder, title, 'doi:' + DOI)
        saved = common.save_pdf(core.text_pdf(f'{title}\nHeather Piwowar\ndoi:{DOI}\nAbstract'), path,
                                'https://fixture.invalid/a.pdf', 'doi:' + DOI)
        job = {'status': 'ok', 'result': {'exit_code': 0, 'downloads': [{'success': True, 'artifacts': [
            {'artifact': str(path), 'validation': saved['validation']}]}]}}
        self.assertTrue(batch.reusable(job, True))
        sidecar = path.with_suffix('.pdf.json')
        sidecar.write_text(json.dumps({**saved, 'validation_version': 'article-evidence-v5'}), encoding='utf-8')
        before = sidecar.read_bytes()
        # The job runs again (and then reuses the file under the current rules).
        self.assertFalse(batch.reusable(job, True))
        self.assertEqual(sidecar.read_bytes(), before)

    # 5. Author lists
    def test_a_fuller_author_list_replaces_initials_in_either_order(self):
        records = self.module('research_records')

        def row(authors, complete, source):
            return records.normalize_record({'title': TITLE, 'doi': DOI, 'authors': authors,
                                             'authors_complete': complete}, source)

        full = row(['John Smith', 'Ann Lee', 'Bo Chen'], True, 's2_search')
        for short in (row(['J Smith', 'A Lee'], False, 'gscholar_search'), row(['Smith J.'], False, 'elsevier_search'),
                      row(['Smith, John'], False, 'crossref_search')):
            for order in ([short, full], [full, short]):
                merged = records.merge_records(copy.deepcopy(order))
                with self.subTest(short=short['authors'], first=order[0]['authors']):
                    self.assertEqual((len(merged), merged[0]['authors'], merged[0]['authors_complete']),
                                     (1, full['authors'], True))
        pubmed = row(['Smith J', 'Lee A', 'Chen B'], True, 'pubmed_search')
        for order in ([pubmed, full], [full, pubmed]):
            merged = records.merge_records(copy.deepcopy(order))
            with self.subTest(first=order[0]['authors']):
                self.assertEqual(merged[0]['authors'], full['authors'])
        other = row(['K Wong'], False, 'gscholar_search')
        self.assertEqual(records.merge_records([other, copy.deepcopy(full)])[0]['authors'], ['K Wong'])

    # 9, 10. What the console says about access
    def test_console_never_calls_a_closed_article_downloadable(self):
        elsevier, springer = self.module('elsevier_search'), self.module('springer_search')
        elsevier.print_results({'total': 1, 'results': [{
            'title': TITLE, 'author': 'Ada Lovelace', 'journal': 'J', 'date': '2024', 'doi': DOI,
            'cited_by': 3, 'open_access': False, 'elsevier': True, 'abstract': ''}]})
        springer.print_results({'total': 1, 'results': [{
            'title': TITLE, 'authors': ['Ada Lovelace'], 'journal': 'J', 'year': 2024, 'doi': DOI,
            'cited_by': 0, 'is_oa': False, 'pdf_link': 'https://fixture.invalid/a.pdf',
            'springer_url': 'https://fixture.invalid/a'}]})
        output = self.stdout.getvalue()
        self.assertNotIn('可下載', output)
        self.assertNotIn('可直接下載', output)
        self.assertEqual(output.count('需相應授權') + output.count('需 API Key'), 2)

    def test_elsevier_scrapling_download_without_a_key_sends_nothing(self):
        elsevier, common = self.module('elsevier_search'), self.module('research_common')
        with patch.object(elsevier, 'API_KEY', ''):
            self.assertFalse(elsevier.download_pdf_scrapling('', TITLE, self.folder, pii='S0957417424001234'))
        self.assertIn('ELSEVIER_API_KEY', self.stdout.getvalue())


if __name__ == '__main__':
    unittest.main()
