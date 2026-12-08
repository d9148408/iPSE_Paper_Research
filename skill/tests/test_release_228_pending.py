"""Offline regressions for the lower-priority items still open after the 2.2.8 reviews.

All fixtures are synthetic. No live provider, key or entitlement is tested.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_release_228_followup as base
import test_release_224_batch as batch224
from test_release_228_lowmed import response


class Pending228(unittest.TestCase):
    setUp = base.Followup228.setUp
    module = base.Followup228.module

    # ── Logs of a timed-out job ──────────────────────────────────────────────
    def test_timed_out_job_keeps_what_the_child_printed(self):
        batch, runner = self.module('paper_research'), self.module('process_runner')
        child = "import time\nprint('found 3 records')\ntime.sleep(60)\n"
        seen = {}

        def run(command, timeout, env):
            seen.update(env)
            # The child's own output, under the environment the batch gives it.
            return runner.run_tree([sys.executable, '-X', 'utf8', '-c', child], 3, env=env)

        output = self.folder / 'output'
        request = {'run_id': 'run1', 'download': False, 'count': 1, 'version_policy': 'any', 'max_pdf_mb': 10}
        job = {'id': 'job1', 'source': 'crossref', 'mode': 'query', 'value': 'membrane', 'status': 'pending'}
        with patch.object(batch, 'run_tree', side_effect=run):
            batch.execute_job(job, request, output, 3)
        self.assertEqual(seen.get('PYTHONUNBUFFERED'), '1')
        self.assertEqual(job['result']['status'], 'timeout')
        log = (output / 'runs' / 'run1' / 'job1-1.log').read_text(encoding='utf-8')
        self.assertIn('found 3 records', log)

    # ── POST requests and Retry-After ────────────────────────────────────────
    def test_post_waits_for_a_short_retry_after(self):
        common = self.module('research_common')
        replies = [response(429, headers={'Retry-After': '1'}), response(200, {'records': []})]
        with patch.object(common.requests, 'post', side_effect=replies) as post, \
                patch.object(common.time, 'sleep') as sleep:
            result = common.safe_post('https://fixture.invalid/search', json={'q': 'x'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(post.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1.0])

    def test_post_defers_a_long_retry_after_and_records_the_origin(self):
        common = self.module('research_common')
        with patch.object(common.requests, 'post', return_value=response(429, headers={'Retry-After': '3600'})), \
                patch.object(common.time, 'sleep'), self.assertRaises(common.RetryDeferred) as caught:
            common.safe_post('https://fixture.invalid/search', json={'q': 'x'})
        self.assertEqual(caught.exception.retry_after, 3600)
        self.assertEqual(caught.exception.origin, 'https://fixture.invalid:443')
        # The deadline holds for later requests to the same origin, GET or POST.
        with patch.object(common.requests, 'post', side_effect=AssertionError('Deadline ignored')), \
                self.assertRaises(common.RetryDeferred):
            common.safe_post('https://fixture.invalid/search', json={'q': 'x'})

    # ── Scrapling result pages ───────────────────────────────────────────────
    def scrapling_search(self, module, found):
        common, cli = self.module('research_common'), self.module('research_cli')

        def search_scrapling(query, count=10):
            return {'total': found, 'results': [{'title': f'Paper {i}'} for i in range(found)]}
        search_scrapling.__module__ = module
        cli.STATE.update(records=[])
        result = common.validate_count(search_scrapling)('membrane', count=20)
        return result, (cli.STATE.get('provider_evidence') or {}).get('first_page_only')

    def test_scrapling_search_reports_results_short_of_the_count(self):
        result, note = self.scrapling_search('tandf_search', 12)
        self.assertEqual(len(result['results']), 12)
        self.assertEqual((note['requested'], note['returned']), (20, 12))
        self.assertIn('first results page', self.stdout.getvalue())

    def test_no_shortfall_note_when_the_count_is_met_or_pages_are_followed(self):
        self.assertIsNone(self.scrapling_search('tandf_search', 20)[1])
        # Google Scholar's Scrapling route follows the next-page links itself.
        self.assertIsNone(self.scrapling_search('gscholar_search', 12)[1])

    # ── Titles broken across a line ──────────────────────────────────────────
    def evidence(self, page, expected):
        evidence = self.module('pdf_evidence')
        with patch.object(evidence, 'read_pdf', return_value=([page], 1)):
            return evidence.article_evidence(b'', expected)

    def test_title_hyphenated_across_a_line_break_matches(self):
        expected = {'title': 'Model predictive control of distillation systems', 'authors': ['Ada Lovelace']}
        for broken in ('Model predictive control of dis-\ntillation systems',
                       'Model predictive control of dis\u00ad\ntillation systems',
                       'Model predictive control of dis\u2010 \n tillation systems'):
            with self.subTest(broken=broken):
                result = self.evidence(broken + '\nAda Lovelace\nAbstract We study.', expected)
                self.assertEqual((result['title_match'], result['identity_status']), (True, 'identity_verified'))

    def test_real_hyphens_at_a_line_break_still_match(self):
        expected = {'title': 'Self-Supervised Learning for Process Monitoring', 'authors': ['Ada Lovelace']}
        page = 'Self-\nSupervised Learning for Process Monitoring\nAda Lovelace\nAbstract We study.'
        self.assertEqual(self.evidence(page, expected)['identity_status'], 'identity_verified')

    def test_joining_a_line_break_does_not_create_a_different_title(self):
        expected = {'title': 'Model predictive control of distillation systems', 'authors': ['Ada Lovelace']}
        page = 'Model predictive control of dis-\nsolved oxygen systems\nAda Lovelace\nAbstract We study.'
        self.assertEqual(self.evidence(page, expected)['title_match'], False)


class Relocation228(unittest.TestCase):
    setUp = batch224.Batch224.setUp
    record = batch224.Batch224.record

    def saved_batch(self, folder, output=None, history=True):
        output = output or folder
        manifest = folder / 'batch.json'
        artifact = output / 'crossref' / 'paper.pdf'
        result = {'exit_code': 0, 'records': [self.record()],
                  'downloads': [{'success': True, 'artifacts': [{'artifact': str(artifact)}]}]}
        job = {'id': 'job1', 'source': 'crossref', 'mode': 'query', 'value': 'membrane', 'status': 'ok',
               'result': result}
        if history:
            job['history'] = [{'manifest': str(output / 'runs' / 'run1' / 'job1-1.json'), 'exit_code': 0}]
        report = {'schema_version': 1, 'kind': 'batch', 'output_dir': str(output),
                  'request': {'run_id': 'run1', 'count': 1, 'download': False, 'version_policy': 'any',
                              'max_pdf_mb': 100, 'export_formats': ['json', 'csv'],
                              'export_paths': {'json': str(folder / 'batch-catalog.json'),
                                               'csv': str(folder / 'batch.csv')}},
                  'jobs': [job]}
        folder.mkdir(parents=True, exist_ok=True)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(b'%PDF-1.4 fixture')
        manifest.write_text(json.dumps(report), encoding='utf-8')
        return manifest

    def resume(self, manifest, *arguments):
        B = batch224.B
        with patch.object(B, 'run_tree', side_effect=AssertionError('Completed jobs must not run again')):
            return B.main(['--resume', str(manifest), *arguments])

    def test_resume_follows_a_moved_batch_folder(self):
        old, new = (self.root / 'first').resolve(), (self.root / 'moved' / 'batch').resolve()
        self.saved_batch(old)
        new.parent.mkdir()
        shutil.move(str(old), str(new))
        self.assertEqual(self.resume(new / 'batch.json'), 0)
        report = json.loads((new / 'batch.json').read_text(encoding='utf-8'))
        self.assertEqual(Path(report['output_dir']), new)
        self.assertEqual({Path(p).parent for p in report['request']['export_paths'].values()}, {new})
        job = report['jobs'][0]
        self.assertEqual(Path(job['result']['downloads'][0]['artifacts'][0]['artifact']),
                         new / 'crossref' / 'paper.pdf')
        self.assertEqual(Path(job['history'][0]['manifest']).parent.parent.parent, new)
        self.assertEqual(report['relocations'][-1]['from'], str(old))
        self.assertTrue((new / 'batch.csv').is_file())
        self.assertFalse(old.exists())

    def test_moved_output_outside_the_manifest_folder_needs_its_new_location(self):
        folder = (self.root / 'manifests').resolve()
        old_output, new_output = (self.root / 'pdfs').resolve(), (self.root / 'pdfs-moved').resolve()
        manifest = self.saved_batch(folder, output=old_output)
        shutil.move(str(old_output), str(new_output))
        with self.assertRaises(SystemExit) as caught:
            self.resume(manifest)
        self.assertEqual(caught.exception.code, 2)
        self.assertFalse(old_output.exists())
        self.assertEqual(self.resume(manifest, '--output-dir', str(new_output)), 0)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(Path(report['output_dir']), new_output)
        self.assertEqual(Path(report['jobs'][0]['result']['downloads'][0]['artifacts'][0]['artifact']),
                         new_output / 'crossref' / 'paper.pdf')

    def test_a_different_output_dir_is_still_refused_while_the_saved_one_exists(self):
        manifest = self.saved_batch((self.root / 'kept').resolve())
        with self.assertRaises(SystemExit) as caught:
            self.resume(manifest, '--output-dir', str(self.root / 'elsewhere'))
        self.assertEqual(caught.exception.code, 2)

    def test_a_copy_whose_original_folder_still_exists_is_refused(self):
        old, copy = (self.root / 'original').resolve(), (self.root / 'copy').resolve()
        self.saved_batch(old)
        shutil.copytree(old, copy)
        before = (old / 'batch.json').read_bytes()
        with self.assertRaises(batch224.InvalidBatch):
            self.resume(copy / 'batch.json')
        self.assertEqual((old / 'batch.json').read_bytes(), before)
        self.assertFalse((old / 'batch.csv').exists())

    def test_export_paths_in_different_folders_are_never_rebased(self):
        folder = (self.root / 'odd').resolve()
        manifest = self.saved_batch(folder)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        report['request']['export_paths']['csv'] = str(self.root / 'elsewhere' / 'batch.csv')
        manifest.write_text(json.dumps(report), encoding='utf-8')
        with self.assertRaises(batch224.InvalidBatch):
            self.resume(manifest)


if __name__ == '__main__':
    unittest.main()
