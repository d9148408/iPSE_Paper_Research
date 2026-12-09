"""Offline behavior tests for portable configuration, transport, evidence, and batches."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import contextlib
from datetime import datetime, timezone
from io import BytesIO, StringIO
import json
import importlib
import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
import requests

import env_loader
import research_common as C
import research_cli as CLI
import research_records as R
import paper_research as B
import manage_skill as P


def pdf(text=''):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    lines = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)').splitlines()
    stream.set_data(('BT /F1 12 Tf 40 740 Td ' + ' '.join('(' + line + ') Tj 0 -20 Td' for line in lines) + ' ET').encode())
    page[NameObject('/Contents')] = stream
    out = BytesIO(); writer.write(out)
    return out.getvalue()


def response(data=b'', code=200, headers=None):
    r = requests.Response(); r.status_code = code; r.url = 'https://fixture.invalid/data'
    r._content = data; r._content_consumed = True; r.headers.update(headers or {})
    return r


class PortableFeatures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(patch.dict(os.environ))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.root / '.env'))
        env_loader.ENV_FILE.write_text('UNPAYWALL_EMAIL=test@example.invalid\n', encoding='utf-8')
        C.SETTINGS.update(max_bytes=100*1024*1024, version_policy='any', validation_seconds=30)
        C._RETRY_NOT_BEFORE.clear(); C.DOWNLOAD_RESULTS.clear(); CLI.STATE.clear(); CLI.METADATA.clear()

    def test_configuration_platforms(self):
        self.assertEqual(env_loader.config_path(self.root, 'win32'), self.root/'AppData/Local/ipse-paper-research/.env')
        self.assertEqual(env_loader.config_path(self.root, 'darwin'), self.root/'Library/Application Support/ipse-paper-research/.env')
        self.assertEqual(env_loader.config_path(self.root, 'linux'), self.root/'.config/ipse-paper-research/.env')

    def test_config_is_authoritative(self):
        os.environ['S2_API_KEY'] = 'inherited-test-value'
        env_loader.load_env()
        self.assertNotIn('S2_API_KEY', os.environ)
        self.assertEqual(os.environ['UNPAYWALL_EMAIL'], 'test@example.invalid')

    def test_config_initializer_preserves_file(self):
        before = env_loader.ENV_FILE.read_bytes()
        with patch.object(sys, 'argv', ['manage_skill.py', 'init-config']): P.main()
        self.assertEqual(env_loader.ENV_FILE.read_bytes(), before)

    def test_retry_never_shortens_server_delay(self):
        for value in ('120', '99999'):
            with self.subTest(value=value), self.assertRaises(C.RetryDeferred) as cm:
                C.retry_delay(value, maximum=30)
            # A server delay is kept as asked, up to the 24-hour deferral cap.
            self.assertEqual(cm.exception.retry_after, min(float(value), C.MAX_RETRY_DEFERRAL))
        self.assertEqual(C.retry_delay('invalid', default=3), 3)

    def test_retry_http_date(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(C.retry_delay('Thu, 01 Jan 2026 00:00:20 GMT', now=now), 20)

    def test_rate_limit_defer_blocks_origin(self):
        with patch.object(requests, 'get', return_value=response(code=429, headers={'Retry-After':'120'})) as request, patch.object(C.time, 'sleep') as sleep:
            for url in ('https://fixture.invalid/a', 'https://fixture.invalid/b'):
                with self.assertRaises(C.RetryDeferred): C.safe_get(url)
            self.assertEqual(request.call_count, 1); sleep.assert_not_called()

    def test_transient_retry_success(self):
        with patch.object(requests, 'get', side_effect=[response(code=503, headers={'Retry-After':'2'}), response(b'{"ok":true}')]), patch.object(C.time, 'sleep') as sleep:
            self.assertEqual(C.safe_get('https://fixture.invalid/a').json(), {'ok':True})
            sleep.assert_called_once_with(2)

    def test_stream_limit_counts_actual_bytes_and_closes(self):
        r = Mock(headers={}); r.iter_content.return_value = [b'a'*6, b'b'*6]
        C.SETTINGS['max_bytes'] = 10
        with self.assertRaises(C.ResearchError): _ = C.SafeResponse(r).content
        r.close.assert_called_once()

    def test_stream_digest_and_single_read(self):
        r = Mock(headers={}); r.iter_content.return_value = [b'one', b'two']
        wrapped = C.SafeResponse(r)
        self.assertEqual(wrapped.content, b'onetwo'); self.assertEqual(wrapped.content, b'onetwo')
        self.assertEqual(wrapped.transfer_sha256, C.sha256(b'onetwo').hexdigest())
        r.iter_content.assert_called_once()

    def test_pdf_identity_and_original_bytes(self):
        data = pdf('Process optimization study\nAlice Researcher\nDOI: 10.1234/target')
        path = C.pdf_path(self.root, 'Process optimization study', 'doi:10.1234/target')
        record = C.save_pdf(data, path, identity='doi:10.1234/target')
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(record['validation']['identity_status'], 'identity_verified')
        self.assertTrue(C.cached_pdf(path))

    def test_pdf_unknown_identity_is_not_claimed_verified(self):
        path = C.pdf_path(self.root, 'Unknown study', 'doi:10.1234/unknown')
        record = C.save_pdf(pdf(), path, identity='doi:10.1234/unknown')
        self.assertEqual(record['validation']['identity_status'], 'needs_review')
        self.assertEqual(record['resolved_id'], '')

    def test_wrong_article_does_not_replace_good_file(self):
        path = C.pdf_path(self.root, 'Process optimization study', 'doi:10.1234/target')
        good = pdf('DOI: 10.1234/target')
        C.save_pdf(good, path, identity='doi:10.1234/target')
        with self.assertRaises(C.InvalidPdfError): C.save_pdf(pdf('Other unrelated research\nDOI: 10.1234/other'), path, identity='doi:10.1234/target')
        self.assertEqual(path.read_bytes(), good)

    def test_supplement_is_not_article(self):
        with self.assertRaises(C.InvalidPdfError):
            C.save_pdf(pdf('Supporting Information\nDOI: 10.1234/target'), self.root/'supplement.pdf', identity='doi:10.1234/target')
        with self.assertRaises(C.InvalidPdfError):
            C.save_pdf(pdf('Journal of Research\nSupporting Information\nDOI: 10.1234/target'), self.root/'supplement2.pdf', identity='doi:10.1234/target')

    def test_cited_doi_is_not_article_identity(self):
        path = C.pdf_path(self.root, 'Expected target research article', 'doi:10.1234/target')
        record = C.save_pdf(pdf('An unrelated paper\nA previous study used DOI: 10.1234/target'), path, identity='doi:10.1234/target')
        self.assertEqual(record['validation']['identity_status'], 'needs_review')

    def test_version_filter_and_cache(self):
        path = self.root/'article.pdf'
        record = C.save_pdf(pdf(), path, identity='doi:10.1234/test', provenance={'version':'acceptedVersion', 'license':'cc-by'})
        self.assertEqual(record['provenance']['publication_version'], 'accepted')
        C.SETTINGS['version_policy'] = 'published'
        self.assertFalse(C.cached_pdf(path))
        with self.assertRaises(C.ResearchError): C.save_pdf(pdf(), path, identity='doi:10.1234/test')
        C.SETTINGS['version_policy'] = 'accepted'
        self.assertTrue(C.cached_pdf(path))

    def test_worker_timeout(self):
        path = self.root/'pdf'; path.write_bytes(pdf())
        with patch.object(C.subprocess, 'run', side_effect=C.subprocess.TimeoutExpired('worker', 30)):
            with self.assertRaises(C.InvalidPdfError): C.validate_pdf_file(path)

    def test_record_dedup_preserves_sources(self):
        a = R.normalize_record({'doi':'https://doi.org/10.1234/TEST','title':'Study', 'authors':['A']}, 'one')
        b = R.normalize_record({'doi':'10.1234/test','title':'Revised Study','authors':['B']}, 'two')
        rows = R.merge_records([a,b])
        self.assertEqual(len(rows), 1); self.assertEqual(len(rows[0]['sources']), 2)
        self.assertTrue(rows[0]['conflicts'])

    def test_merge_fills_missing_metadata(self):
        a = R.normalize_record({'doi':'10.1234/test','title':'Study'}, 'one')
        b = R.normalize_record({'doi':'10.1234/test','title':'Study','authors':['A B'],'abstract':'Abstract','journal':'Journal'}, 'two')
        result = R.merge_records([a,b])[0]
        self.assertEqual(result['authors'], ['A B']); self.assertEqual(result['abstract'], 'Abstract')

    def test_repository_export_type(self):
        row = R.normalize_record({'kind':'repository','title':'owner/repo'}, 'github')
        self.assertIn('TY  - COMP', R.export_records([row], 'ris'))
        self.assertIn('@misc{', R.export_records([row], 'bibtex'))

    def test_conflicting_dois_not_merged(self):
        row = {'title':'A sufficiently detailed research title', 'year':2024, 'authors':['A B']}
        rows = [R.normalize_record({**row,'doi':'10.1234/'+d}, d) for d in ['a','b']]
        self.assertEqual(len(R.merge_records(rows)), 2)

    def test_exports_and_redaction(self):
        os.environ['S2_API_KEY'] = 'fixture-secret-never-export'
        row = R.normalize_record({'title':'Heat & mass {transfer}', 'authors':['A B'], 'year':2024,
                                  'url':'https://fixture.invalid/?token=fixture-secret-never-export'}, 'fixture')
        for format in ('json','jsonl','csv','bibtex','ris'):
            text = R.export_records([row], format)
            self.assertNotIn('fixture-secret-never-export', text)
            self.assertTrue(text)

    def test_batch_resume_and_export(self):
        manifest = self.root/'batch.json'
        def execute(job, request, output, timeout):
            job.update(status='ok', result={'exit_code':0, 'records':[R.normalize_record({'doi':job['value'], 'title':'Study'},job['source'])], 'downloads':[]})
        args = ['--doi','10.1234/test','--source','s2','unpaywall','--output-dir',str(self.root),'--manifest',str(manifest),'--export','json','ris']
        with patch.object(B, 'execute_job', side_effect=execute) as run:
            self.assertEqual(B.main(args), 0); self.assertEqual(run.call_count, 2)
            self.assertEqual(B.main(['--resume',str(manifest)]), 0); self.assertEqual(run.call_count, 2)
        report = json.loads(manifest.read_text())
        self.assertEqual(len(report['records']),1); self.assertTrue(manifest.with_suffix('.ris').exists())

    def test_batch_evidence_is_unique_and_children_use_utf8(self):
        commands = []
        def child(command, **kwargs):
            commands.append(command)
            evidence = Path(command[command.index('--manifest')+1]); evidence.parent.mkdir(parents=True, exist_ok=True)
            evidence.write_text(json.dumps({'exit_code':0,'records':[],'downloads':[]}))
            return Mock(returncode=0, stdout='', stderr='')
        with patch.object(B, 'run_tree', side_effect=child):
            for name in ('first.json','second.json'):
                self.assertEqual(B.main(['-q','fixture','--source','s2','--output-dir',str(self.root),'--manifest',str(self.root/name)]),0)
        paths = [c[c.index('--manifest')+1] for c in commands]
        self.assertEqual(len(set(paths)),2)
        self.assertEqual(commands[0][1:3], ['-X','utf8'])

    def test_all_provider_help_has_common_options(self):
        for module in B.SOURCES.values():
            with self.subTest(module=module), patch.object(sys,'argv',[module+'.py','--help']), contextlib.redirect_stdout(StringIO()) as output:
                with self.assertRaises(SystemExit) as cm:
                    importlib.import_module(module).main()
                self.assertEqual(cm.exception.code,0)
                for option in ('--output-dir','--manifest','--export','--version-policy'):
                    self.assertIn(option,output.getvalue())

    def test_pmc_version_not_overwritten_by_oa_location(self):
        CLI.METADATA['10.1234/test'] = {'all_pdfs':[{'url':'https://fixture.invalid/paper.pdf','version':'publishedVersion','license':'cc-by','host':'repository'}]}
        r = C.save_pdf(pdf(), self.root/'pmc.pdf', 'https://fixture.invalid/paper.pdf', 'doi:10.1234/test',
                       provenance={'source':'PMC','version':2,'pmc_version':2,'is_manuscript':False})
        self.assertEqual(r['provenance']['version'],2)
        self.assertEqual(r['provenance']['oa_location']['version'],'publishedVersion')

    def test_batch_retries_failed_only(self):
        manifest = self.root/'batch.json'
        def execute(job, *args):
            job.update(status='failed' if job['source']=='s2' else 'ok', result={'exit_code':2 if job['source']=='s2' else 0,'records':[],'downloads':[]})
        with patch.object(B, 'execute_job', side_effect=execute):
            self.assertEqual(B.main(['--doi','10.1234/test','--source','s2','unpaywall','--output-dir',str(self.root),'--manifest',str(manifest)]), 3)
        with patch.object(B, 'execute_job', side_effect=execute) as run:
            B.main(['--resume',str(manifest),'--retry-failed'])
            self.assertEqual(run.call_count,1); self.assertEqual(run.call_args.args[0]['source'],'s2')

    def test_batch_deferral_survives_wrapped_errors(self):
        dois = self.root/'dois.txt'; dois.write_text('10.1234/one\n10.1234/two\n')
        def execute(job, *args):
            job.update(status='failed', result={'exit_code':2, 'records':[], 'downloads':[],
                'deferred_retries':[{'retry_at':'2099-01-01T00:00:00+00:00'}]})
        with patch.object(B, 'execute_job', side_effect=execute) as run:
            manifest = self.root/'deferred.json'
            self.assertEqual(B.main(['--doi-list',str(dois),'--source','unpaywall','--output-dir',str(self.root),'--manifest',str(manifest)]), 3)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(B.main(['--resume',str(manifest)]), 3)
            self.assertEqual(run.call_count, 1)

    def test_resume_policy_changes_rejected(self):
        with self.assertRaises(SystemExit) as cm:
            B.main(['--resume',str(self.root/'absent.json'),'--version-policy','published'])
        self.assertEqual(cm.exception.code, 2)

    def test_package_rejects_private_env(self):
        (self.root/'scripts').mkdir(); (self.root/'scripts/.env').write_text('S2_API_KEY=private')
        with self.assertRaises(ValueError): P.package_files(self.root)

    def test_package_empty_template_and_hash_roundtrip(self):
        package = self.root/'skill'; package.mkdir()
        (package/'SKILL.md').write_text('---\nname: fixture\ndescription: fixture\n---\n')
        (package/'references').mkdir(); (package/'references/env-template.env').write_text('S2_API_KEY=\n')
        (package/'package-manifest.json').write_text('{}')
        output = self.root.parent / (self.root.name + '.zip')
        self.addCleanup(lambda: output.unlink(missing_ok=True))
        with patch.object(P, 'ROOT', package):
            built = P.build_package(output)
        self.assertEqual(P.verify_archive(output), built)


if __name__ == '__main__':
    unittest.main()
