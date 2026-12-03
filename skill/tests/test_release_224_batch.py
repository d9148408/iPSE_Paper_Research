"""Real child interruption recovery and saved-state boundary regressions."""
import contextlib
import copy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import env_loader
import paper_research as B
import research_common as C
import research_records as R
from batch_state import InvalidBatch, validate_saved_batch


class Batch224(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            **{key: '' for key in env_loader.CONFIG_KEYS}, 'HOME': str(self.root),
            'USERPROFILE': str(self.root), 'IPSE_ORIGIN_COOLDOWNS': '{}',
            'PYTHONDONTWRITEBYTECODE': '1'}))
        config = env_loader.config_path(home=self.root)
        config.parent.mkdir(parents=True)
        config.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', config))
        self.stack.enter_context(patch.object(socket, 'getaddrinfo', side_effect=AssertionError('Unexpected DNS')))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        C.DEFERRED_RETRIES.clear(); C._RETRY_NOT_BEFORE.clear()
        self.manifest = self.root / 'batch.json'
        self.output = self.root / 'output'

    def record(self):
        return R.normalize_record({'title': 'Membrane reactor separation study',
            'authors': ['Alice Smith'], 'doi': '10.5555/batch224', 'year': 2026}, 'crossref')

    def report(self):
        return dict(schema_version=1, kind='batch', output_dir=str(self.output),
            request=dict(run_id='original-run', count=1, download=False, version_policy='any', max_pdf_mb=100),
            jobs=[dict(id='original-job', source='crossref', mode='query', value='membrane', status='pending')])

    def write(self, report):
        self.manifest.write_text(json.dumps(report), encoding='utf-8')
        return self.manifest.read_bytes()

    def evidence(self, report, number=1):
        return self.output / 'runs' / report['request']['run_id'] / ('original-job-' + str(number) + '.json')

    def fixture_provider(self):
        path = self.root / 'fixture_provider.py'
        result = dict(exit_code=0, records=[self.record()], downloads=[])
        path.write_text('import json,sys,os\nfrom pathlib import Path\n'
            'p=Path(sys.argv[sys.argv.index("--manifest")+1])\np.parent.mkdir(parents=True,exist_ok=True)\n'
            'p.write_text('+repr(json.dumps(result))+',encoding="utf-8")\n'
            'p.with_suffix(".env.json").write_text(os.environ.get("IPSE_ORIGIN_COOLDOWNS","{}"))\n'
            'print("real fixture child completed",flush=True)\n', encoding='utf-8')
        self.stack.enter_context(patch.object(B, '__file__', str(self.root / 'dispatcher.py')))
        self.stack.enter_context(patch.dict(B.SOURCES, {'crossref': 'fixture_provider'}))

    def test_real_child_commit_interruption_then_two_resumes_preserve_exports(self):
        self.fixture_provider()
        original = B.run_tree
        captured = []
        def interrupted(command, **kwargs):
            original(command, **kwargs)
            captured.append(Path(command[command.index('--manifest') + 1]))
            raise KeyboardInterrupt('Between child commit and parent checkpoint')
        with patch.object(B, 'run_tree', side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                B.main(['-q', 'membrane', '--source', 'crossref', '--manifest', str(self.manifest),
                    '--output-dir', str(self.output), '--export', 'json', 'jsonl', 'csv', 'bibtex', 'ris'])
        orphan = captured[0]
        before = orphan.read_bytes()
        self.assertEqual(json.loads(self.manifest.read_text())['jobs'][0]['status'], 'pending')
        with patch.object(B, 'run_tree', wraps=original) as calls:
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 0)
            self.assertEqual(calls.call_count, 1)
        report = json.loads(self.manifest.read_text())
        history = report['jobs'][0]['history']
        self.assertEqual([h['exit_code'] for h in history], [2, 0])
        self.assertEqual(history[0]['status'], 'interrupted')
        self.assertEqual(history[0]['observed_exit_code'], 0)
        self.assertNotEqual(history[0]['manifest'], history[1]['manifest'])
        self.assertTrue(Path(history[1]['manifest']).name.endswith('-2.json'))
        self.assertEqual(orphan.read_bytes(), before)
        for format, name in report['request']['export_paths'].items():
            self.assertIn('Membrane reactor separation study', Path(name).read_text(encoding='utf-8'), format)
        with patch.object(B, 'run_tree', side_effect=AssertionError('Committed work must not run again')):
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 0)

    def test_retry_failed_recovers_pending_orphan_without_overwriting_it(self):
        report = self.report(); self.write(report); self.fixture_provider()
        orphan = self.evidence(report); orphan.parent.mkdir(parents=True)
        orphan.write_text('{truncated json', encoding='utf-8')
        before = orphan.read_bytes()
        self.assertEqual(B.main(['--resume', str(self.manifest), '--retry-failed']), 0)
        self.assertEqual(orphan.read_bytes(), before)
        self.assertEqual(json.loads(self.manifest.read_text())['jobs'][0]['history'][0]['status'], 'interrupted')

    def test_log_only_and_multiple_orphans_are_reserved_and_never_adopted(self):
        report = self.report(); job = report['jobs'][0]
        first = self.evidence(report); first.parent.mkdir(parents=True)
        first.with_suffix('.log').write_text('partial first attempt', encoding='utf-8')
        second = self.evidence(report, 2)
        second.write_text(json.dumps({'exit_code': 0, 'records': [self.record()], 'downloads': []}))
        before = {p.name: sha256(p.read_bytes()).hexdigest() for p in first.parent.iterdir()}
        next_path = B.next_evidence(job, report['request'], self.output)
        self.assertEqual(next_path, self.evidence(report, 3))
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['result']['exit_code'], 2)
        self.assertEqual(len(job['history']), 2)
        self.assertEqual(job['result']['records'][0]['title'], self.record()['title'])
        self.assertEqual(before, {p.name: sha256(p.read_bytes()).hexdigest() for p in first.parent.iterdir()})

    def test_orphan_source_deadline_survives_repeated_resume(self):
        report = self.report(); self.write(report)
        orphan = self.evidence(report); orphan.parent.mkdir(parents=True)
        when = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        orphan.write_text(json.dumps({'exit_code': 2, 'records': [], 'downloads': [], 'deferred_retries': [{'retry_at': when}]}))
        with patch.object(B, 'run_tree', side_effect=AssertionError('Must respect preserved source deadline')):
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 3)
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 3)
        result = json.loads(self.manifest.read_text())['jobs'][0]['result']
        self.assertEqual(result['error']['retry_at'], when)

    def test_orphan_origin_deadline_reaches_real_child_environment(self):
        report = self.report(); self.write(report); self.fixture_provider()
        orphan = self.evidence(report); orphan.parent.mkdir(parents=True)
        when = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        origin = 'https://api.fixture.invalid:443'
        orphan.write_text(json.dumps({'exit_code': 2, 'records': [], 'downloads': [],
            'deferred_retries': [{'origin': origin, 'retry_at': when}]}))
        self.assertEqual(B.main(['--resume', str(self.manifest)]), 0)
        second = self.evidence(report, 2)
        self.assertEqual(json.loads(second.with_suffix('.env.json').read_text())[origin], when)

    def test_plan_does_not_reconcile_or_change_orphan_evidence(self):
        report = self.report(); before = self.write(report)
        orphan = self.evidence(report); orphan.parent.mkdir(parents=True)
        orphan.write_text('{}')
        with contextlib.redirect_stdout(StringIO()) as output:
            self.assertEqual(B.main(['--plan', '--resume', str(self.manifest)]), 0)
        self.assertTrue(json.loads(output.getvalue())['offline'])
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertEqual(orphan.read_text(), '{}')
        self.assertFalse(self.evidence(report, 2).exists())

    def cli(self, arguments):
        return subprocess.run([sys.executable, '-B', '-S', '-X', 'utf8', str(SCRIPTS / 'paper_research.py'),
            *arguments], capture_output=True, text=True, encoding='utf-8', timeout=15)

    def test_original_malformed_shapes_fail_cleanly_in_true_cli_without_dependencies(self):
        missing = self.report(); missing.pop('request')
        jobs = self.report(); jobs['jobs'] = None
        for value in ([], missing, jobs):
            for mode in ([], ['--plan'], ['--pl']):
                with self.subTest(value=value, mode=mode):
                    before = self.write(value)
                    result = self.cli([*mode, '--resume', str(self.manifest)])
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn('Invalid batch manifest:', result.stderr)
                    self.assertNotIn('Traceback', result.stderr)
                    self.assertEqual(self.manifest.read_bytes(), before)
                    self.assertFalse(self.output.exists())

    def test_nested_malformed_fields_fail_before_state_or_output_mutation(self):
        cases = []
        for key, value in [('run_id', '../escape'), ('count', True), ('download', 'yes'),
            ('max_pdf_mb', 0), ('version_policy', []), ('export_formats', 'json'),
            ('export_paths', {'json': []}), ('s2_fallback_sources', ['missing']), ('s2_max_attempts', 0)]:
            report = self.report(); report['request'][key] = value; cases.append(report)
        for key, value in [('source', []), ('mode', {}), ('value', None), ('status', []),
            ('id', '../escape'), ('history', [None]), ('extra_arguments', {}), ('result', []),
            ('result', {'records': None}), ('result', {'records': [{}]}),
            ('result', {'downloads': [None]}), ('result', {'downloads': [{'artifacts': [{}]}]}),
            ('result', {'provider_evidence': {'s2': []}}), ('result', {'deferred_retries': [None]}),
            ('origin_cooldowns', {'https://fixture.invalid': []})]:
            report = self.report(); report['jobs'][0][key] = value; cases.append(report)
        duplicate = self.report(); duplicate['jobs'].append(copy.deepcopy(duplicate['jobs'][0])); cases.append(duplicate)
        for value in cases:
            with self.subTest(value=value):
                before = self.write(value)
                with patch.object(B, 'run_tree', side_effect=AssertionError('Invalid state cannot dispatch')):
                    self.assertEqual(B.cli(['--resume', str(self.manifest)]), 2)
                self.assertEqual(self.manifest.read_bytes(), before)
                self.assertFalse(self.output.exists())

    def test_malformed_record_and_retry_nested_shapes_are_rejected(self):
        for key, value in [('authors', {}), ('identifiers', []), ('sources', [{}]),
                           ('conflicts', None), ('authors_complete', 'yes'), ('title', [])]:
            report = self.report(); record = self.record(); record[key] = value
            report['jobs'][0]['result'] = dict(exit_code=0, records=[record], downloads=[])
            with self.subTest(field=key), self.assertRaises(InvalidBatch):
                validate_saved_batch(report, B.SOURCES)

    def test_schema_error_messages_do_not_echo_saved_values(self):
        report = self.report(); report['jobs'][0]['source'] = 'synthetic-private-value'
        self.write(report)
        result = self.cli(['--plan', '--resume', str(self.manifest)])
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('synthetic-private-value', result.stderr + result.stdout)

    def test_valid_legacy_minimal_options_remain_accepted_in_stdlib_plan(self):
        report = self.report(); report['extra_future_field'] = {'arbitrary': 'preserved'}
        before = self.write(report)
        result = self.cli(['--plan', '--resume', str(self.manifest)])
        self.assertEqual(result.returncode, 2)  # -S runtime lacks dependencies.
        self.assertEqual(json.loads(result.stdout)['kind'], 'execution_plan')
        self.assertNotIn('Invalid batch manifest', result.stderr)
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
