"""Replayable authentication, rate-limit, provenance, and resume contracts."""
from datetime import datetime, timezone
import importlib
import json
from pathlib import Path
import sys
from unittest.mock import patch
import unittest

import test_portable_features as fixtures
response = fixtures.response
import paper_research as B
import research_cli as CLI
import research_common as C
import research_records as R
import s2_access as A


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.waits = []
    def sleep(self, delay):
        self.now += delay
        if delay:
            self.waits.append(delay)


class S2Resilience(unittest.TestCase):
    setUp = fixtures.PortableFeatures.setUp

    def client(self, **options):
        C.DEFERRED_RETRIES.clear()
        client = A.S2Access()
        client.configure(**options)
        clock = Clock()
        self.stack.enter_context(patch.object(A.time, 'time', side_effect=lambda: clock.now))
        self.stack.enter_context(patch.object(A.time, 'monotonic', side_effect=lambda: clock.now))
        self.stack.enter_context(patch.object(A.time, 'sleep', side_effect=clock.sleep))
        return client, clock

    def get(self, client, key='fixture-key', **kwargs):
        return client.get('https://api.semanticscholar.org/graph/v1/paper/search', {'query': 'fixture'}, key, **kwargs)

    def test_anonymous_never_sends_configured_key(self):
        client, _ = self.client(anonymous=True)
        with patch.object(A.requests, 'get', return_value=response(b'{}')) as get:
            self.get(client)
        self.assertNotIn('x-api-key', get.call_args.kwargs['headers'])
        self.assertIsNotNone(get.call_args.kwargs['auth'])
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertEqual(client.events[0]['mode'], 'anonymous')

    def test_403_switch_is_visible_and_within_attempt_limit(self):
        client, clock = self.client()
        with patch.object(A.requests, 'get', side_effect=[response(code=403), response(b'{}')]) as get:
            self.get(client)
        self.assertEqual(get.call_count, 2)
        self.assertIn('x-api-key', get.call_args_list[0].kwargs['headers'])
        self.assertNotIn('x-api-key', get.call_args_list[1].kwargs['headers'])
        self.assertEqual(clock.waits, [5])
        self.assertEqual(client.events[0]['outcome'], 'key_rejected_reason_unknown')

    def test_one_attempt_does_not_add_anonymous_retry(self):
        client, _ = self.client(max_attempts=1)
        with patch.object(A.requests, 'get', return_value=response(code=403)) as get:
            with self.assertRaises(C.ResearchError):
                self.get(client)
        self.assertEqual(get.call_count, 1)

    def test_429_three_attempts_no_nested_retry(self):
        client, clock = self.client(anonymous=True)
        with patch.object(A.requests, 'get', side_effect=lambda *a, **kw: response(code=429)) as get:
            with self.assertRaises(C.RetryDeferred) as error:
                self.get(client)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(clock.waits, [15, 30])
        self.assertEqual(error.exception.retry_after, 60)
        self.assertEqual(C.DEFERRED_RETRIES[-1]['source'], 's2')

    def test_four_attempts_with_105_second_budget(self):
        client, clock = self.client(anonymous=True, max_attempts=4, retry_budget=105)
        with patch.object(A.requests, 'get', side_effect=lambda *a, **kw: response(code=429)) as get:
            with self.assertRaises(C.RetryDeferred):
                self.get(client)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(clock.waits, [15, 30, 60])

    def test_zero_budget_defers_without_sleep_or_retry(self):
        client, clock = self.client(retry_budget=0)
        with patch.object(A.requests, 'get', return_value=response(code=429)) as get:
            with self.assertRaises(C.RetryDeferred):
                self.get(client)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(clock.waits, [])

    def test_long_retry_after_preserved(self):
        client, clock = self.client()
        with patch.object(A.requests, 'get', return_value=response(code=503, headers={'Retry-After': '900'})) as get:
            with self.assertRaises(C.RetryDeferred) as error:
                self.get(client)
        self.assertEqual(error.exception.retry_after, 900)
        self.assertEqual(clock.waits, [])
        self.assertEqual(get.call_count, 1)

    def test_http_date_retry_after_preserved(self):
        client, _ = self.client()
        with patch.object(A.requests, 'get', return_value=response(code=429, headers={'Retry-After': 'Thu, 01 Jan 2099 00:00:00 GMT'})):
            with self.assertRaises(C.RetryDeferred) as error:
                self.get(client)
        # 2.2.8: a server delay is kept up to the 24-hour deferral cap.
        self.assertEqual(error.exception.retry_after, C.MAX_RETRY_DEFERRAL)

    def test_zero_retry_after_still_paces_anonymous(self):
        client, clock = self.client(anonymous=True)
        with patch.object(A.requests, 'get', side_effect=[response(code=429, headers={'Retry-After': '0'}), response(b'{}')]):
            self.get(client)
        self.assertEqual(clock.waits, [5])

    def test_timeout_is_retried_but_ssl_error_is_not(self):
        client, clock = self.client()
        with patch.object(A.requests, 'get', side_effect=[A.requests.Timeout('fixture timeout'), response(b'{}')]):
            self.get(client)
        self.assertEqual(clock.waits, [15])
        with patch.object(A.requests, 'get', side_effect=A.requests.exceptions.SSLError('fixture TLS')) as get:
            with self.assertRaises(A.requests.exceptions.SSLError):
                self.get(client)
        self.assertEqual(get.call_count, 1)

    def test_metadata_redirect_is_not_followed(self):
        client, _ = self.client()
        with patch.object(A.requests, 'get', return_value=response(code=302, headers={'Location': 'https://elsewhere.invalid'})) as get:
            with self.assertRaises(C.ResearchError):
                self.get(client)
        self.assertEqual(get.call_count, 1)

    def test_active_deadline_prevents_network(self):
        client, clock = self.client()
        C._RETRY_NOT_BEFORE[C._origin('https://api.semanticscholar.org')] = clock.now + 900
        with patch.object(A.requests, 'get') as get:
            with self.assertRaises(C.RetryDeferred):
                self.get(client)
        get.assert_not_called()

    def test_anonymous_calls_are_paced_across_pages(self):
        client, clock = self.client(anonymous=True)
        with patch.object(A.requests, 'get', side_effect=[response(b'{}'), response(b'{}')]):
            self.get(client)
            self.get(client)
        self.assertEqual(clock.waits, [5])

    def setup_cli(self, arguments):
        S = importlib.import_module('s2_search')
        self.stack.enter_context(patch.object(S, 'S2_API_KEY', 'fixture-key'))
        self.stack.enter_context(patch.object(S, 'ACCESS', A.S2Access()))
        self.manifest = self.root/'run.json'
        self.stack.enter_context(patch.object(sys, 'argv', ['s2_search.py', *arguments,
            '--output-dir', str(self.root), '--manifest', str(self.manifest)]))
        return S

    def child(self, source, records=True, code=0, downloads=None):
        return {'exit_code': code,
                'records': [R.normalize_record({'title': 'Alternate article', 'doi': '10.1234/fixture'}, source)] if records else [],
                'downloads': downloads or [], 'error': None if code == 0 else {'message': 'fixture failure'}}

    def dispatch(self, result):
        def run(job, request, output, timeout):
            job['result'] = result
            job['status'] = 'ok' if result['exit_code'] == 0 else 'failed'
            job['history'] = [{'manifest': str(self.root/'child.json')}]
        return run

    def test_cli_fallback_retains_failure_and_real_provenance(self):
        S = self.setup_cli(['-q', 'fixture', '--anonymous', '--fallback-sources', 'arxiv', '--export', 'json', 'csv', 'bibtex', 'ris', 'jsonl'])
        with patch.object(S, 'search_papers', side_effect=C.ResearchError('S2 fixture failure')), \
             patch.object(B, 'execute_job', side_effect=self.dispatch(self.child('arxiv_download'))):
            C.run_cli(S.main)
        result = json.loads(self.manifest.read_text(encoding='utf-8'))
        self.assertEqual(result['status'], 'fallback_success')
        self.assertEqual(result['provider_evidence']['s2']['status'], 'failed')
        self.assertIn('S2 fixture failure', result['provider_evidence']['s2']['error']['message'])
        self.assertEqual(result['records'][0]['sources'][0]['provider'], 'arxiv_download')
        self.assertEqual(result['provider_evidence']['effective_sources'], ['arxiv_download'])
        self.assertEqual(len(list(self.root.glob('catalog-*'))), 5)
        self.assertEqual(S.S2_API_KEY, 'fixture-key')

    def test_valid_empty_s2_does_not_trigger_alternate_query(self):
        S = self.setup_cli(['-q', 'fixture', '--fallback-sources', 'arxiv'])
        with patch.object(S, 'search_papers', return_value={'total': 0, 'results': []}), patch.object(B, 'execute_job') as job:
            C.run_cli(S.main)
        job.assert_not_called()
        self.assertEqual(json.loads(self.manifest.read_text(encoding='utf-8'))['status'], 'ok')

    def test_all_fallbacks_empty_is_failure(self):
        S = self.setup_cli(['-q', 'fixture', '--fallback-sources', 'arxiv', 'pubmed'])
        with patch.object(S, 'search_papers', side_effect=C.ResearchError('S2 unavailable')), \
             patch.object(B, 'execute_job', side_effect=self.dispatch(self.child('arxiv_download', records=False))) as job:
            with self.assertRaises(SystemExit) as error:
                C.run_cli(S.main)
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(job.call_count, 2)

    def test_fallback_rejects_non_equivalent_filters(self):
        for arguments in (['--sort', 'citations'], ['--field', 'Chemistry'], ['--year', '2020-2024']):
            with self.subTest(arguments=arguments), patch.object(sys, 'argv', ['s2_search.py', '-q', 'fixture', '--fallback-sources', 'arxiv', *arguments]):
                S = importlib.import_module('s2_search')
                with self.assertRaises(SystemExit):
                    S.main()

    def test_doi_fallback_forwards_download_policy_and_evidence(self):
        S = self.setup_cli(['--doi', '10.1234/fixture', '--fallback-sources', 'unpaywall', '--download', '--version-policy', 'published', '--max-pdf-mb', '12'])
        with patch.object(S, 'get_paper_by_doi', side_effect=C.ResearchError('S2 unavailable')), \
             patch.object(B, 'execute_job', side_effect=self.dispatch(self.child('unpaywall', downloads=[{'success': True, 'artifacts': [{'artifact': 'fixture.pdf'}]}]))) as job:
            C.run_cli(S.main)
        request = job.call_args.args[1]
        self.assertTrue(request['download'])
        self.assertEqual(request['version_policy'], 'published')
        self.assertEqual(request['max_pdf_mb'], 12)
        self.assertEqual(json.loads(self.manifest.read_text(encoding='utf-8'))['downloads'][0]['success'], True)

    def test_batch_saves_options_and_rejects_resume_changes(self):
        manifest = self.root/'batch.json'
        with patch.object(B, 'execute_job', side_effect=self.dispatch(self.child('arxiv_download'))):
            self.assertEqual(B.main(['-q', 'fixture', '--source', 's2', '--s2-anonymous', '--s2-max-attempts', '1', '--s2-retry-budget', '0', '--s2-fallback-sources', 'arxiv', '--manifest', str(manifest), '--output-dir', str(self.root)]), 0)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertTrue(report['request']['s2_anonymous'])
        self.assertEqual(report['request']['s2_max_attempts'], 1)
        self.assertEqual(report['request']['s2_retry_budget'], 0)
        self.assertEqual(report['request']['s2_fallback_sources'], ['arxiv'])
        with self.assertRaises(SystemExit):
            B.main(['--resume', str(manifest), '--s2-anonymous'])
        with patch.object(B, 'execute_job') as job:
            self.assertEqual(B.main(['--resume', str(manifest)]), 0)
        job.assert_not_called()

    def test_batch_forwards_s2_options_to_child(self):
        job = {'id': 'fixture', 'source': 's2', 'mode': 'query', 'value': 'fixture', 's2_not_before': '2099-01-01T00:00:00+00:00'}
        request = dict(run_id='fixture', download=False, count=1, version_policy='any', max_pdf_mb=100,
                       s2_anonymous=True, s2_max_attempts=1, s2_retry_budget=0, s2_fallback_sources=['arxiv'])
        with patch.object(B, 'run_tree') as run:
            run.return_value.stdout = ''; run.return_value.stderr = ''; run.return_value.returncode = 2
            B.execute_job(job, request, self.root, 30)
        command = run.call_args.args[0]
        self.assertIn('--anonymous', command)
        self.assertEqual(command[command.index('--retry-budget')+1], '0')
        self.assertEqual(command[command.index('--not-before')+1], job['s2_not_before'])

    def test_batch_cooldown_allows_alternate_source_and_persists(self):
        manifest = self.root/'batch.json'
        doi_file = self.root/'dois.txt'
        doi_file.write_text('10.1234/one\n10.1234/two\n', encoding='utf-8')
        result = self.child('unpaywall')
        result['provider_evidence'] = {'s2': {'deferred_retries': [{'retry_at': '2099-01-01T00:00:00+00:00'}]},
            'fallback_attempts': [{'source': 'unpaywall', 'retry_at': '2099-01-02T00:00:00+00:00'}]}
        with patch.object(B, 'execute_job', side_effect=self.dispatch(result)) as job:
            self.assertEqual(B.main(['--doi-list', str(doi_file), '--source', 's2', '--s2-fallback-sources', 'unpaywall', '--manifest', str(manifest), '--output-dir', str(self.root)]), 0)
        self.assertEqual(job.call_count, 2)
        second = job.call_args_list[1].args[0]
        self.assertEqual(second['s2_not_before'], '2099-01-01T00:00:00+00:00')
        self.assertEqual(second['fallback_cooldowns']['unpaywall'], '2099-01-02T00:00:00+00:00')

    def test_deferred_fallback_does_not_launch_child(self):
        S = self.setup_cli(['-q', 'fixture', '--fallback-sources', 'arxiv', '--fallback-cooldowns', '{"arxiv":"2099-01-01T00:00:00+00:00"}'])
        with patch.object(S, 'search_papers', side_effect=C.ResearchError('S2 unavailable')), patch.object(B, 'execute_job') as job:
            with self.assertRaises(SystemExit):
                C.run_cli(S.main)
        job.assert_not_called()

    def test_direct_and_fallback_paths_share_provider_deadlines(self):
        for source_order in (['s2', 'unpaywall'], ['unpaywall', 's2']):
            with self.subTest(source_order=source_order):
                manifest = self.root/('-'.join(source_order)+'.json')
                calls = []
                def run(job, request, output, timeout):
                    calls.append(job['source'])
                    result = self.child('unpaywall', records=False, code=2)
                    if job['source'] == 's2':
                        result['provider_evidence'] = {'s2': {'deferred_retries': []},
                            'fallback_attempts': [{'source': 'unpaywall', 'retry_at': '2099-01-01T00:00:00+00:00'}]}
                        if source_order[0] == 'unpaywall':
                            self.assertEqual(job['fallback_cooldowns']['unpaywall'], '2099-01-01T00:00:00+00:00')
                    else:
                        result['deferred_retries'] = [{'retry_at': '2099-01-01T00:00:00+00:00'}]
                    self.dispatch(result)(job, request, output, timeout)
                with patch.object(B, 'execute_job', side_effect=run):
                    self.assertEqual(B.main(['--doi', '10.1234/fixture', '--source', *source_order, '--s2-fallback-sources', 'unpaywall', '--manifest', str(manifest), '--output-dir', str(self.root)]), 3)
                self.assertEqual(calls, ['s2'] if source_order[0] == 's2' else ['unpaywall', 's2'])

    def test_netrc_cannot_add_authorization(self):
        client, _ = self.client(anonymous=True)
        prepared = A.requests.Session().prepare_request(A.requests.Request('GET', 'https://api.semanticscholar.org', auth=lambda request: request))
        with patch.object(A.requests.sessions, 'get_netrc_auth', return_value=('fixture-user', 'fixture-pass')):
            with patch.object(A.requests, 'get', return_value=response(b'{}')) as get:
                self.get(client)
            req = A.requests.Session().prepare_request(A.requests.Request('GET', 'https://api.semanticscholar.org',
                headers=get.call_args.kwargs['headers'], auth=get.call_args.kwargs['auth']))
        self.assertNotIn('Authorization', prepared.headers)
        self.assertNotIn('Authorization', req.headers)
        self.assertNotIn('Cookie', req.headers)
        self.assertNotIn('x-api-key', req.headers)

    def test_rejected_key_is_not_reused_on_next_page(self):
        client, _ = self.client()
        with patch.object(A.requests, 'get', side_effect=[response(code=403), response(b'{}'), response(b'{}')]) as get:
            self.get(client)
            self.get(client)
        self.assertNotIn('x-api-key', get.call_args_list[2].kwargs['headers'])


if __name__ == '__main__':
    unittest.main()
