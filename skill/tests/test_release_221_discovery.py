"""Offline regressions for saved exports, plans, scientific titles and deadlines."""
import contextlib
from io import StringIO
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import requests
import env_loader
import paper_research as B
import research_capabilities as CAP
import discovery_search as D
import research_records as R
import research_common as C
import research_cli as CLI
import s2_fallback as F


class Discovery221(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {**{k: '' for k in env_loader.CONFIG_KEYS}, 'IPSE_ORIGIN_COOLDOWNS': '{}'}))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.root / 'fixture.settings'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(requests.sessions.Session, 'send', side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(patch.object(socket, 'getaddrinfo', side_effect=AssertionError('Unexpected DNS')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        C.DEFERRED_RETRIES.clear(); C._RETRY_NOT_BEFORE.clear(); C.DOWNLOAD_RESULTS.clear()
        CLI.STATE.clear(); CLI.METADATA.clear()
        self.manifest = self.root / 'batch.json'

    def result(self, source='crossref', title='Alpha paper', code=0):
        return {'exit_code': code, 'downloads': [], 'records': [] if code else [R.normalize_record(
            {'title': title, 'doi': '10.1234/' + title.split()[0].lower(), 'authors': 'A. Writer'}, source)]}

    def dispatch(self, result):
        def run(job, request, output, timeout):
            job.update(result=result, status='ok' if result['exit_code'] == 0 else 'failed',
                       history=[{'manifest': str(self.root / 'child.json')}])
        return run

    def initial_partial(self):
        def run(job, *args):
            self.dispatch(self.result(code=2) if job['source'] == 'openalex' else self.result())(job, *args)
        with patch.object(B, 'execute_job', side_effect=run):
            code = B.main(['-q', 'fixture', '--source', 'crossref', 'openalex', '--manifest', str(self.manifest),
                           '--output-dir', str(self.root), '--export', 'json', 'bibtex', 'ris', 'csv', 'jsonl'])
        self.assertEqual(code, 3)
        return json.loads(self.manifest.read_text(encoding='utf-8'))

    def resume(self, extra=()):
        with patch.object(B, 'execute_job', side_effect=self.dispatch(self.result('openalex', 'Beta paper'))) as run:
            self.assertEqual(B.main(['--resume', str(self.manifest), *extra]), 0)
        self.assertEqual(run.call_count, 1)
        return json.loads(self.manifest.read_text(encoding='utf-8'))

    def assert_all_exports(self, report):
        self.assertEqual(len(report['records']), 2)
        for format, path in report['request']['export_paths'].items():
            self.assertIn('Beta paper', Path(path).read_text(encoding='utf-8'), format)

    def test_D01_resume_refreshes_all_saved_formats_and_destinations(self):
        before = self.initial_partial()
        after = self.resume()
        self.assertEqual(before['request']['export_paths'], after['request']['export_paths'])
        self.assert_all_exports(after)

    def test_D01_explicit_resume_formats_are_additive_and_refresh_originals(self):
        self.initial_partial()
        report = self.resume(['--export', 'json'])
        self.assertEqual(set(report['request']['export_formats']), {'json', 'jsonl', 'csv', 'bibtex', 'ris'})
        self.assert_all_exports(report)

    def test_D01_resume_honors_saved_nondefault_destination(self):
        report = self.initial_partial()
        destination = self.root / 'delivered-bibliography.bib'
        report['request']['export_paths']['bibtex'] = str(destination)
        self.manifest.write_text(json.dumps(report), encoding='utf-8')
        self.assert_all_exports(self.resume())
        self.assertIn('Beta paper', destination.read_text(encoding='utf-8'))

    def test_D01_legacy_manifest_recovers_existing_formats(self):
        report = self.initial_partial()
        report['request'].pop('export_paths'); report['request'].pop('export_formats')
        self.manifest.write_text(json.dumps(report), encoding='utf-8')
        after = self.resume()
        self.assertEqual(set(after['request']['export_formats']), {'json', 'jsonl', 'csv', 'bibtex', 'ris'})
        self.assert_all_exports(after)

    def test_D01_legacy_without_exports_defaults_to_json(self):
        request = {}
        B.configure_exports(request, self.manifest, legacy=True)
        self.assertEqual(request['export_formats'], ['json'])
        self.assertEqual(request['export_paths']['json'], str(self.root / 'batch-catalog.json'))
        self.assertFalse(self.root.joinpath('batch-catalog.json').exists())

    def planned(self, arguments):
        with contextlib.redirect_stdout(StringIO()) as out:
            code = B.main(arguments + ['--plan', '--output-dir', str(self.root / 'must-not-exist')])
        self.assertFalse((self.root / 'must-not-exist').exists())
        return code, json.loads(out.getvalue())

    def test_D02_missing_fallback_setting_does_not_hide_ready_primary(self):
        before = env_loader.ENV_FILE.read_bytes()
        code, report = self.planned(['--doi', '10.1234/fixture', '--source', 's2', '--s2-anonymous', '--s2-fallback-sources', 'unpaywall'])
        self.assertEqual(code, 2); self.assertFalse(report['locally_ready'])
        primary = report['jobs'][0]
        self.assertTrue(primary['locally_ready']); self.assertEqual(primary['blocking_reasons'], [])
        self.assertFalse(primary['requested_routes_ready'])
        self.assertEqual(primary['fallbacks'][0]['missing_settings'], ['UNPAYWALL_EMAIL'])
        self.assertEqual(before, env_loader.ENV_FILE.read_bytes())

    def test_D02_configured_fallback_is_ready_and_does_not_disclose_email(self):
        env_loader.ENV_FILE.write_text('UNPAYWALL_EMAIL=fixture@example.invalid\n', encoding='utf-8')
        code, report = self.planned(['--doi', '10.1234/fixture', '--source', 's2', '--s2-fallback-sources', 'unpaywall', '--download'])
        self.assertEqual(code, 0); self.assertTrue(report['jobs'][0]['fallbacks'][0]['locally_ready'])
        self.assertNotIn('fixture@example.invalid', json.dumps(report))

    def test_D02_query_count_validates_each_requested_fallback(self):
        code, report = self.planned(['-q', 'fixture', '--source', 's2', '-n', '101', '--s2-fallback-sources', 'arxiv', 'pubmed'])
        self.assertEqual(code, 2); self.assertTrue(report['jobs'][0]['locally_ready'])
        self.assertEqual(len(report['jobs'][0]['fallbacks']), 2)
        for row in report['jobs'][0]['fallbacks']:
            self.assertIn('count_exceeds_supported_maximum', row['blocking_reasons'])

    def test_D02_fallback_count_boundary_is_ready(self):
        code, report = self.planned(['-q', 'fixture', '--source', 's2', '-n', '100', '--s2-fallback-sources', 'arxiv', 'pubmed'])
        self.assertEqual(code, 0)
        self.assertTrue(all(r['locally_ready'] for r in report['jobs'][0]['fallbacks']))

    def test_D02_plan_reports_invalid_fallback_mode(self):
        code, report = self.planned(['--doi', '10.1234/fixture', '--source', 's2', '--s2-fallback-sources', 'arxiv'])
        self.assertEqual(code, 2)
        self.assertIn('lookup_mode_unsupported', report['jobs'][0]['fallbacks'][0]['blocking_reasons'])

    def test_D02_download_capability_is_checked_for_fallback(self):
        with patch.dict(CAP.PROVIDERS['arxiv'], {'pdf_download': False}):
            code, report = self.planned(['-q', 'fixture', '--source', 's2', '--s2-fallback-sources', 'arxiv', '--download'])
        self.assertEqual(code, 2)
        self.assertIn('pdf_download_unsupported', report['jobs'][0]['fallbacks'][0]['blocking_reasons'])

    def test_D03_comparisons_survive_both_providers_and_bibliographies(self):
        for title in ('Control of x < y > z in reactors', 'Control x<y>z', 'Rate x < 3 and y > 1', 'x &lt; y &gt; z'):
            expected = D.unescape(title)
            for provider, record in [('crossref', D.crossref_record({'title': [title]})), ('openalex', D.openalex_record({'title': title}))]:
                with self.subTest(title=title, provider=provider):
                    self.assertEqual(record['title'], expected)
                    row = R.normalize_record(record, provider)
                    for format in ('json', 'bibtex', 'ris', 'csv'):
                        self.assertIn(expected, R.export_records([row], format))

    def test_D03_real_jats_html_and_mathml_keep_text(self):
        record = D.crossref_record({'title': ['<jats:italic>CO</jats:italic><sub>2</sub> &amp; <b>H</b><sup>+</sup>'],
                                   'abstract': '<jats:p>A &lt; B.</jats:p><jats:p><mml:math><mml:mi>x</mml:mi><mml:mo>&gt;</mml:mo><mml:mn>2</mml:mn></mml:math></jats:p>'})
        self.assertEqual(record['title'], 'CO2 & H+')
        self.assertEqual(record['abstract'], 'A < B. x>2')
        self.assertEqual(D.text('<jats:article-title><small>A</small> <jats:named-content>B</jats:named-content></jats:article-title>', markup=True), 'A B')

    def test_D03_openalex_plaintext_is_never_parsed_as_markup(self):
        self.assertEqual(D.openalex_record({'title': 'Signal <i> + <x>'})['title'], 'Signal <i> + <x>')

    def test_D03_encoded_markup_stays_text_after_single_entity_decode(self):
        self.assertEqual(D.crossref_record({'title': ['Literal &lt;i&gt; and &amp;lt;']})['title'], 'Literal <i> and &lt;')

    def test_D07_merges_all_nested_origin_deadlines_by_time(self):
        result = {'deferred_retries': [{'origin': 'https://API.CROSSREF.ORG', 'retry_at': '2099-01-01T01:00:00+02:00'}],
                  'provider_evidence': {'fallback_attempts': [{'error': {'origin': 'https://api.crossref.org:443', 'retry_at': '2099-01-01T00:00:00+00:00'},
                      'origin_cooldowns': {'https://cdn.invalid:443': '2099-02-01T00:00:00+00:00'}}]}}
        origins = {}; B.collect_origin_cooldowns(result, origins)
        self.assertEqual(origins['https://api.crossref.org:443'], '2099-01-01T00:00:00+00:00')
        self.assertIn('https://cdn.invalid:443', origins)

    def test_D07_ignores_invalid_or_record_supplied_origin_evidence(self):
        result = {'origin_cooldowns': {'https://host.invalid/path': '2099-01-01T00:00:00+00:00',
                                     'https://valid.invalid': 'no-date', 'https://naive.invalid': '2099-01-01T00:00:00'},
                  'records': [{'origin': 'https://injected.invalid', 'retry_at': '2099-01-01T00:00:00+00:00'}]}
        origins = {}; B.collect_origin_cooldowns(result, origins)
        self.assertEqual(origins, {})

    def test_D07_origin_delay_does_not_become_provider_wide_block(self):
        result = {'error': {'origin': 'https://cdn.invalid:443', 'retry_at': '2099-01-01T00:00:00+00:00'},
                  'deferred_retries': [{'origin': 'https://cdn.invalid:443', 'retry_at': '2099-01-01T00:00:00+00:00'}]}
        self.assertIsNone(B.future_deferral(result))
        cooldowns = {}
        B.collect_fallback_cooldowns({'provider_evidence': {'fallback_attempts': [dict(result, source='unpaywall', retry_at='2099-01-01T00:00:00+00:00')]}}, cooldowns)
        self.assertEqual(cooldowns, {})

    def test_D07_legacy_without_origin_keeps_source_cooldown(self):
        self.assertEqual(B.future_deferral({'deferred_retries': [{'retry_at': '2099-01-01T00:00:00+00:00'}]})['retry_at'], '2099-01-01T00:00:00+00:00')

    def test_D07_child_environment_merges_parent_and_job_latest_deadlines(self):
        parent = {'https://api.crossref.org:443': '2099-02-01T00:00:00+00:00'}
        job = {'id': 'fixture', 'source': 'springer', 'mode': 'query', 'value': 'fixture',
               'origin_cooldowns': {'https://api.crossref.org:443': '2099-01-01T00:00:00+00:00', 'https://cdn.invalid:443': '2099-03-01T00:00:00+00:00'}}
        request = dict(run_id='fixture', download=False, count=1, version_policy='any', max_pdf_mb=100)
        with patch.dict(os.environ, {'IPSE_ORIGIN_COOLDOWNS': json.dumps(parent)}), patch.object(B, 'run_tree', return_value=SimpleNamespace(stdout='', stderr='', returncode=2)) as run:
            B.execute_job(job, request, self.root, 10)
        sent = json.loads(run.call_args.kwargs['env']['IPSE_ORIGIN_COOLDOWNS'])
        self.assertEqual(sent['https://api.crossref.org:443'], parent['https://api.crossref.org:443'])
        self.assertIn('https://cdn.invalid:443', sent)

    def test_D07_batch_persists_and_forwards_deadline_across_alias_and_resume(self):
        observed = []
        origin = 'https://api.crossref.org:443'; deadline = '2099-01-01T00:00:00+00:00'
        def run(job, *args):
            observed.append((job['source'], dict(job.get('origin_cooldowns', {}))))
            result = self.result(code=2)
            if job['source'] == 'crossref':
                result['deferred_retries'] = [{'origin': origin, 'retry_at': deadline}]
            self.dispatch(result)(job, *args)
        with patch.object(B, 'execute_job', side_effect=run):
            self.assertEqual(B.main(['-q', 'fixture', '--source', 'crossref', 'springer', '--manifest', str(self.manifest), '--output-dir', str(self.root)]), 3)
            self.assertEqual(B.main(['--resume', str(self.manifest)]), 3)
        self.assertEqual(observed[1][1][origin], deadline)
        self.assertEqual(observed[2][1][origin], deadline)
        report = json.loads(self.manifest.read_text(encoding='utf-8'))
        self.assertEqual(report['origin_cooldowns'][origin], deadline)

    def test_D07_fallback_passes_primary_and_previous_attempt_origin_evidence(self):
        CLI.STATE.update(provider_evidence={'s2': {}}, run_id='fixture', output=self.root, records=[])
        args = SimpleNamespace(fallback_sources=['arxiv', 'pubmed'], fallback_cooldowns=None,
            download=False, count=1, version_policy='any', max_pdf_mb=100, doi=None, query='fixture', year=None, save=False)
        origin = 'https://cdn.invalid:443'; deadline = '2099-01-01T00:00:00+00:00'
        seen = []
        def run(job, *args):
            seen.append(dict(job['origin_cooldowns']))
            result = self.result(code=2) if job['source'] == 'arxiv' else self.result('pubmed', 'Alternate paper')
            if job['source'] == 'arxiv':
                result['deferred_retries'] = [{'origin': origin, 'retry_at': deadline}]
            self.dispatch(result)(job, *args)
        primary = C.RetryDeferred(600, origin='https://api.semanticscholar.org:443')
        with patch.object(B, 'execute_job', side_effect=run):
            F.run_fallback(args, primary)
        evidence = CLI.STATE['provider_evidence']
        self.assertIn('https://api.semanticscholar.org:443', seen[0])
        self.assertEqual(seen[1][origin], deadline)
        self.assertEqual(evidence['fallback_attempts'][0]['origin_cooldowns'][origin], deadline)
        self.assertEqual(evidence['s2']['error']['origin'], 'https://api.semanticscholar.org:443')


if __name__ == '__main__':
    unittest.main()
