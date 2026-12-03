"""Behavioral regression coverage for identity, transport, process trees and discovery."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import contextlib
from io import StringIO
import json
import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import requests

import env_loader
import research_common as C
import research_cli as CLI
import research_records as R
import pdf_evidence as PDF
import paper_research as B
import research_capabilities as CAP
import discovery_search as D
import arxiv_download as AR
import process_runner as PR
import manage_skill as M
from test_portable_features import pdf, response


class Release220(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ,{key:'' for key in env_loader.CONFIG_KEYS}))
        self.stack.enter_context(patch.object(env_loader,'ENV_FILE',self.root/'fixture.settings'))
        env_loader.ENV_FILE.write_text('',encoding='utf-8')
        self.stack.enter_context(patch.object(requests.sessions.Session,'send',side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        C._RETRY_NOT_BEFORE.clear(); C.DEFERRED_RETRIES.clear(); C.DOWNLOAD_RESULTS.clear()
        CLI.STATE.clear(); CLI.METADATA.clear()
        C.SETTINGS.update(max_bytes=100*1024*1024,version_policy='any',validation_seconds=30)

    def test_primary_doi_conflict_overrides_matching_title_and_author(self):
        expected = {'title':'Reliable fixture article title','authors':'Alice Example','doi':'10.1234/target'}
        data = pdf('Reliable fixture article title\nAlice Example\nDOI: 10.1234/other')
        self.assertEqual(PDF.article_evidence(data,expected)['identity_status'],'identity_mismatch')
        with patch.object(C,'_ARTICLE_CONTEXT') as ctx:
            ctx.get.return_value=expected
            with self.assertRaises(C.ResearchError):
                C.save_pdf(data,self.root/'article.pdf','https://fixture.invalid/paper','doi:10.1234/target')
        self.assertFalse((self.root/'article.pdf').exists())

    def test_correct_primary_doi_is_verified(self):
        data=pdf('Reliable fixture article title\nAlice Example\nDOI: 10.1234/target')
        result=PDF.article_evidence(data,{'title':'Reliable fixture article title','authors':'Alice Example','doi':'10.1234/target'})
        self.assertEqual(result['identity_status'],'identity_verified')

    def test_arxiv_revision_conflict_cannot_be_overridden_by_title(self):
        data=pdf('Reliable fixture article title\nAlice Example\narXiv:2401.12345v2 [cs.CL]')
        expected={'title':'Reliable fixture article title','authors':'Alice Example','arxiv_id':'2401.12345v3'}
        self.assertEqual(PDF.article_evidence(data,expected)['identity_status'],'identity_mismatch')
        expected['arxiv_id']='2401.12345v2'
        self.assertEqual(PDF.article_evidence(data,expected)['identity_status'],'identity_verified')

    def test_reference_doi_alone_does_not_verify_unrelated_article(self):
        data=pdf('Unrelated document about another topic\nBob Writer\nReferences include 10.1234/target')
        result=PDF.article_evidence(data,{'title':'Reliable fixture article title','authors':'Alice Example','doi':'10.1234/target'})
        self.assertEqual(result['identity_status'],'needs_review')

    def redirect_case(self,session=False,explicit=False,same_origin=False):
        seen=[]
        target='https://fixture.invalid/next' if same_origin else 'https://fixture.invalid:444/next'
        def send(client,request,**kwargs):
            seen.append((request.url,request.headers.get('Authorization'),kwargs.get('verify')))
            reply=response(b'{}',code=302,headers={'Location':target}) if len(seen)==1 else response(b'{}')
            reply.url=request.url; reply.request=request
            return reply
        with patch.object(requests.sessions.Session,'send',new=send), \
             patch.object(requests.sessions,'get_netrc_auth',return_value=('fixture','private-netrc')) as netrc:
            opts={'auth':('explicit','secret')} if explicit else {}
            if session:
                with requests.Session() as client: C.safe_session_get(client,'https://fixture.invalid/start',**opts).close()
            else:
                C.safe_get('https://fixture.invalid/start',**opts).close()
            netrc.assert_not_called()
        self.assertEqual(len(seen),2)
        return seen

    def test_plain_requests_do_not_restore_netrc_across_port(self):
        self.assertTrue(all(row[1] is None for row in self.redirect_case()))

    def test_session_requests_do_not_restore_netrc_across_port(self):
        self.assertTrue(all(row[1] is None for row in self.redirect_case(session=True)))

    def test_explicit_auth_stays_only_on_original_origin(self):
        for session in (False,True):
            seen=self.redirect_case(session=session,explicit=True)
            self.assertTrue(seen[0][1]); self.assertIsNone(seen[1][1])

    def test_same_origin_explicit_auth_is_preserved(self):
        seen=self.redirect_case(explicit=True,same_origin=True)
        self.assertEqual(seen[0][1],seen[1][1]); self.assertTrue(seen[0][1])

    def test_environment_ca_is_preserved_with_no_netrc(self):
        with patch.dict(os.environ,{'REQUESTS_CA_BUNDLE':str(self.root/'fixture-ca.pem')}):
            seen=self.redirect_case()
        self.assertEqual(seen[0][2],str(self.root/'fixture-ca.pem'))

    def test_redirect_429_blocks_destination_and_new_redirects(self):
        seen=[]
        def send(client,request,**kwargs):
            seen.append(request.url)
            result=(response(code=429,headers={'Retry-After':'180'}) if 'limited.invalid' in request.url
                    else response(code=302,headers={'Location':'https://limited.invalid/api'}))
            result.url=request.url;result.request=request
            return result
        with patch.object(requests.sessions.Session,'send',new=send):
            with self.assertRaises(C.RetryDeferred): C.safe_get('https://origin.invalid/api')
            with self.assertRaises(C.RetryDeferred): C.safe_get('https://limited.invalid/api')
            with self.assertRaises(C.RetryDeferred): C.safe_get('https://another.invalid/api')
        self.assertEqual(seen,['https://origin.invalid/api','https://limited.invalid/api','https://another.invalid/api'])

    def test_default_arxiv_honors_long_retry_after_without_sleeping_early(self):
        with patch.object(requests,'get',return_value=response(code=429,headers={'Retry-After':'120'})) as call, \
             patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(C.RetryDeferred): AR.search_arxiv_lib('fixture',count=1)
        self.assertEqual(call.call_count,1); sleep.assert_not_called()
        self.assertEqual(call.call_args.kwargs['timeout'],30)
        self.assertTrue(call.call_args.kwargs['stream'])
        self.assertGreaterEqual(C.DEFERRED_RETRIES[-1]['retry_after'],120)

    def test_default_arxiv_obeys_body_limit(self):
        C.SETTINGS['max_bytes']=16
        with patch.object(requests,'get',return_value=response(b'x'*17)):
            with self.assertRaises(C.ResearchError): AR.search_arxiv_lib('fixture',count=1)

    def test_arxiv_query_success_preserves_identity_and_filters(self):
        atom=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2401.12345v2</id><title>Fixture Article</title><published>2024-01-02</published><author><name>Alice Smith</name></author><summary>Abstract text</summary></entry></feed>'
        with patch.object(requests,'get',return_value=response(atom)) as call:
            result=AR.search_arxiv_lib('fixture',count=1,year=2024,sort_by='date')
        self.assertEqual(result['results'][0]['arxiv_id'],'2401.12345v2')
        self.assertIn('202401010000',call.call_args.kwargs['params']['search_query'])

    def test_process_tree_timeout_stops_descendant_and_preserves_evidence(self):
        marker=self.root/'descendant.txt'
        parent_ready=self.root/'parent-ready'
        leaf_ready=self.root/'leaf-ready'
        release_leaf=self.root/'release-leaf'
        leaf=self.root/'leaf.py'
        leaf.write_text('import time\nfrom pathlib import Path\nPath('+repr(str(leaf_ready))+').touch()\n'
                        'while not Path('+repr(str(release_leaf))+').exists(): time.sleep(0.01)\n'
                        'time.sleep(3)\nPath('+repr(str(marker))+').write_text("survived")\n',encoding='utf-8')
        parent=self.root/'fixture_provider.py'
        parent.write_text('import json,sys,subprocess,time\nfrom pathlib import Path\np=Path(sys.argv[sys.argv.index("--manifest")+1]);p.parent.mkdir(parents=True,exist_ok=True)\np.write_text(json.dumps({"exit_code":0,"records":[],"downloads":[],"progress":"metadata complete"}))\nsubprocess.Popen([sys.executable,'+repr(str(leaf))+'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\nprint("fixture-started fake-private-key",flush=True)\nPath('+repr(str(parent_ready))+').touch()\ntime.sleep(30)\n',encoding='utf-8')
        # Establish that the evidence was emitted and the descendant exists
        # before testing the after-start timeout path. The production runner's
        # actual communicate/timeout/Job Object cleanup remain in use.
        real_popen=PR.subprocess.Popen
        observed_timeouts=[]
        def ready_process(*args,**kwargs):
            process=real_popen(*args,**kwargs)
            real_communicate=process.communicate
            first=True
            def communicate(input=None,timeout=None):
                nonlocal first
                observed_timeouts.append(timeout)
                if first:
                    first=False
                    # Windows worker waits for this existing assignment gate.
                    if input is not None:
                        process.stdin.write(input)
                        process.stdin.flush()
                        process.stdin.close()
                        process.stdin=None
                        input=None
                    deadline=time.monotonic()+15
                    while not (parent_ready.exists() and leaf_ready.exists()):
                        self.assertIsNone(process.poll(),'Fixture exited before readiness')
                        self.assertLess(time.monotonic(),deadline,'Fixture readiness deadline exceeded')
                        time.sleep(0.01)
                    release_leaf.touch()
                return real_communicate(input=input,timeout=timeout)
            process.communicate=communicate
            return process
        job={'id':'timeout','source':'s2','mode':'query','value':'fixture'}
        request=dict(run_id='run',download=False,count=1,version_policy='any',max_pdf_mb=100)
        with patch.object(B,'__file__',str(self.root/'dispatcher.py')), patch.dict(B.SOURCES,{'s2':'fixture_provider'}), \
             patch.dict(os.environ,{'S2_API_KEY':'fake-private-key'}), patch.object(PR.subprocess,'Popen',side_effect=ready_process):
            B.execute_job(job,request,self.root,1.5)
        self.assertTrue(parent_ready.exists() and leaf_ready.exists())
        self.assertEqual(observed_timeouts,[1.5,5])
        self.assertEqual(job['result']['status'],'timeout')
        self.assertEqual(job['result']['progress'],'metadata complete')
        log=(self.root/'runs/run/timeout-1.log').read_text()
        self.assertIn('fixture-started',log); self.assertNotIn('fake-private-key',log)
        time.sleep(2)
        self.assertFalse(marker.exists())

    def test_process_tree_timeout_before_output_can_have_empty_evidence(self):
        # Startup is part of the real budget; a child need not emit anything
        # before it expires. This path deliberately has no readiness wrapper.
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            PR.run_tree([sys.executable,'-I','-S','-c','import time; time.sleep(30)'],0.1)
        self.assertEqual(raised.exception.timeout,0.1)
        self.assertEqual(raised.exception.stdout,'')
        self.assertEqual(raised.exception.stderr,'')

    def test_tree_runner_returns_utf8_output_on_success(self):
        result=PR.run_tree([sys.executable,'-X','utf8','-c','print("測試完成")'],5)
        self.assertEqual(result.returncode,0); self.assertIn('測試完成',result.stdout)

    @unittest.skipUnless(os.name=='nt','Windows Job Object gate')
    def test_failed_job_assignment_cannot_start_provider(self):
        marker=self.root/'must-not-run.txt'
        with patch.object(PR._WindowsJob,'assign',side_effect=OSError('assignment refused')):
            with self.assertRaises(OSError):
                PR.run_tree([sys.executable,'-c','from pathlib import Path; Path('+repr(str(marker))+').write_text("bad")'],3)
        self.assertFalse(marker.exists())

    def planned(self,args):
        with contextlib.redirect_stdout(StringIO()) as output:
            code=B.main(args+['--plan'])
        return code,json.loads(output.getvalue())

    def test_plan_is_offline_and_does_not_create_output_or_modify_config(self):
        output=self.root/'untouched'
        before=env_loader.ENV_FILE.read_bytes()
        code,result=self.planned(['-q','process optimization','--source','crossref','openalex','--output-dir',str(output)])
        self.assertEqual(code,0); self.assertTrue(result['locally_ready'])
        self.assertEqual([j['route'] for j in result['jobs']],['default-api','anonymous'])
        self.assertFalse(output.exists()); self.assertEqual(env_loader.ENV_FILE.read_bytes(),before)
        self.assertEqual(result['key_validity'],'not_tested')

    def test_plan_identifies_required_settings_without_inherited_key_fallback(self):
        with patch.dict(os.environ,{'ELSEVIER_API_KEY':'inherited-should-not-count'}):
            code,result=self.planned(['-q','fixture','--source','elsevier'])
        self.assertEqual(code,2)
        self.assertEqual(result['jobs'][0]['missing_settings'],['ELSEVIER_API_KEY'])

    def test_plan_without_config_is_actionable_and_nonmutating(self):
        env_loader.ENV_FILE.unlink()
        code,result=self.planned(['-q','fixture','--source','crossref'])
        self.assertEqual(code,2); self.assertEqual(result['config']['state'],'missing')
        self.assertFalse(env_loader.ENV_FILE.exists())

    def test_plan_reports_metadata_only_and_unsupported_doi_routes(self):
        code,result=self.planned(['--doi','10.1234/example','--source','crossref','arxiv','--download'])
        self.assertEqual(code,2)
        self.assertIn('pdf_download_unsupported',result['jobs'][0]['blocking_reasons'])
        self.assertIn('lookup_mode_unsupported',result['jobs'][1]['blocking_reasons'])

    def test_plan_masks_secrets_and_respects_explicit_anonymous(self):
        env_loader.ENV_FILE.write_text('OPENALEX_API_KEY=fixture-openalex-secret\n',encoding='utf-8')
        code,result=self.planned(['-q','fixture-openalex-secret','--source','openalex','--openalex-anonymous'])
        self.assertEqual(code,0); self.assertEqual(result['jobs'][0]['route'],'anonymous')
        self.assertNotIn('fixture-openalex-secret',json.dumps(result))

    def test_plan_rejects_blank_query_and_metadata_version_filter(self):
        for extra in (['-q','   '],['-q','fixture','--version-policy','published']):
            code,result=self.planned(extra+['--source','crossref','openalex'])
            self.assertEqual(code,2)
            self.assertTrue(all(not row['locally_ready'] for row in result['jobs']))

    def test_unknown_config_setting_is_warning_and_not_execution_blocker(self):
        env_loader.ENV_FILE.write_text('LEGACY_UNUSED_SETTING=private-ignored-value\n',encoding='utf-8')
        report,_=CAP.inspect_config()
        self.assertEqual(report['state'],'ok'); self.assertEqual(report['issues'][0]['code'],'unknown_setting')
        self.assertNotIn('private-ignored-value',json.dumps(report))

    def test_plan_without_site_packages_reports_missing_runtime(self):
        # Isolate HOME so this genuinely dependency-free child cannot read real settings.
        env=dict(os.environ,USERPROFILE=str(self.root),HOME=str(self.root),PYTHONDONTWRITEBYTECODE='1')
        result=PR.run_tree([sys.executable,'-S','-X','utf8',str(Path(B.__file__)),'--plan','-q','fixture','--source','crossref'],10,env=env)
        self.assertEqual(result.returncode,2)
        report=json.loads(result.stdout)
        self.assertFalse(report['runtime']['ready'])
        self.assertIn('runtime_not_ready',report['jobs'][0]['blocking_reasons'])

    def test_capabilities_cover_every_batch_source(self):
        result=CAP.capabilities()
        self.assertEqual({r['source'] for r in result['providers']},set(B.SOURCES))
        self.assertEqual(len(result['providers']),16)
        self.assertEqual(sum(r['pdf_download'] for r in result['providers']),13)

    def test_doctor_reports_invalid_config_without_values(self):
        env_loader.ENV_FILE.write_text('OPENALEX_API_KEY=do-not-print-this\nOPENALEX_API_KEY=duplicate-secret\nBAD ENTRY\n',encoding='utf-8')
        with patch.object(sys,'argv',['manage_skill.py','doctor','--check-config']),contextlib.redirect_stdout(StringIO()) as output:
            code=M.main()
        self.assertEqual(code,1)
        self.assertNotIn('do-not-print-this',output.getvalue()); self.assertNotIn('duplicate-secret',output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['config_check']['state'],'invalid')

    def test_doctor_rejects_incompatible_runtime_version(self):
        with patch.object(CAP.metadata,'version',return_value='0.0.0'):
            self.assertFalse(CAP.runtime_status()['ready'])

    def crossref_payload(self):
        return {'status':'ok','message':{'total-results':100,'items':[{'DOI':'10.1234/fixture',
            'title':['Fixture process paper'],'author':[{'given':'Alice','family':'Smith'},{'given':'Bob','family':'Jones'}],
            'published':{'date-parts':[[2024,1,1]]},'container-title':['Fixture Journal'],
            'abstract':'<jats:p>Original &amp; complete abstract.</jats:p>','volume':'12','page':'1-9'}]}}

    def openalex_payload(self):
        return {'meta':{'count':40},'results':[{'id':'https://openalex.org/W123','doi':'https://doi.org/10.1234/fixture',
            'title':'Fixture process paper','publication_year':2024,
            'authorships':[{'author':{'display_name':'Alice Smith'}}],
            'abstract_inverted_index':{'Research':[0],'methods':[1]},'is_authors_truncated':True,
            'best_oa_location':{'pdf_url':'https://fixture.invalid/article.pdf','version':'submittedVersion','license':'cc-by'}}]}

    def test_crossref_search_fields_sort_year_and_author_boundaries(self):
        with patch.object(requests,'get',return_value=response(json.dumps(self.crossref_payload()).encode())) as call:
            result=D.fetch('crossref',query='process optimization',count=1,year=2024,sort='citations')
        normalized=R.normalize_record(result['results'][0],'crossref_search')
        self.assertEqual(normalized['authors'],['Alice Smith','Bob Jones'])
        self.assertEqual(normalized['abstract'],'Original & complete abstract.')
        self.assertTrue(result['truncated']); self.assertEqual(call.call_args.kwargs['params']['sort'],'is-referenced-by-count')
        self.assertIn('2024-01-01',call.call_args.kwargs['params']['filter'])

    def test_openalex_abstract_ids_and_oa_hints_preserved(self):
        with patch.object(requests,'get',return_value=response(json.dumps(self.openalex_payload()).encode())):
            result=D.fetch('openalex',query='fixture',count=1)
        record=R.normalize_record(result['results'][0],'openalex_search')
        self.assertEqual(record['abstract'],'Research methods')
        self.assertFalse(record['authors_complete'])
        self.assertEqual(record['identifiers']['openalex'],'https://openalex.org/W123')
        self.assertEqual(record['publication_version'],'unknown')
        self.assertEqual(record['sources'][0]['record']['oa_pdf_url'],'https://fixture.invalid/article.pdf')

    def test_openalex_anonymous_omits_key_without_changing_environment(self):
        with patch.dict(os.environ,{'OPENALEX_API_KEY':'fixture-token'}), \
             patch.object(requests,'get',return_value=response(json.dumps(self.openalex_payload()).encode())) as call:
            D.fetch('openalex',query='fixture',anonymous=True)
            self.assertNotIn('Authorization',call.call_args.kwargs['headers'])
            self.assertEqual(os.environ['OPENALEX_API_KEY'],'fixture-token')
            D.fetch('openalex',query='fixture')
            self.assertEqual(call.call_args.kwargs['headers']['Authorization'],'Bearer fixture-token')

    def test_new_provider_doi_mismatch_rejected(self):
        for source in ('crossref','openalex'):
            payload={'status':'ok','message':self.crossref_payload()['message']['items'][0]} if source=='crossref' else self.openalex_payload()['results'][0]
            with patch.object(requests,'get',return_value=response(json.dumps(payload).encode())):
                with self.assertRaises(C.ResearchError): D.fetch(source,doi='10.1234/wrong')

    def test_new_provider_404_is_not_an_authentication_failure(self):
        for source in ('crossref','openalex'):
            with patch.object(requests,'get',return_value=response(code=404)):
                self.assertEqual(D.fetch(source,doi='10.1234/missing')['results'],[])

    def test_new_provider_429_defers_and_403_does_not_loop(self):
        for source in ('crossref','openalex'):
            C._RETRY_NOT_BEFORE.clear()
            with patch.object(requests,'get',return_value=response(code=429,headers={'Retry-After':'3600'})) as call:
                with self.assertRaises(C.RetryDeferred): D.fetch(source,query='fixture')
                self.assertEqual(call.call_count,1)
            C._RETRY_NOT_BEFORE.clear()
            with patch.object(requests,'get',return_value=response(code=403)) as call:
                with self.assertRaises(requests.HTTPError): D.fetch(source,query='fixture')
                self.assertEqual(call.call_count,1)

    def test_malformed_discovery_metadata_is_not_success(self):
        with patch.object(requests,'get',return_value=response(b'{"message":"wrong"}')):
            with self.assertRaises(C.ResearchError): D.fetch('crossref',query='fixture')
        with self.assertRaises(C.ResearchError): D.abstract_from_index({'huge':[1000000000]})

    def test_invalid_nested_discovery_fields_fail_as_service_errors(self):
        crossref=self.crossref_payload();crossref['message']['items'][0]['published']='invalid'
        openalex=self.openalex_payload();openalex['results'][0]['primary_location']=['invalid']
        for source,payload in [('crossref',crossref),('openalex',openalex)]:
            with patch.object(requests,'get',return_value=response(json.dumps(payload).encode())):
                with self.assertRaises(C.ResearchError): D.fetch(source,query='fixture')

    def test_doi_rejects_attached_count_before_http(self):
        with patch.object(requests,'get') as call:
            for source in ('crossref','openalex'):
                with self.assertRaises(SystemExit) as error:
                    D.main(source,['--doi','10.1234/example','-n1'])
                self.assertEqual(error.exception.code,2)
            call.assert_not_called()

    def test_discovery_reports_local_truncation_when_server_overreturns(self):
        payload=self.crossref_payload()
        payload['message']['items']*=4;payload['message']['total-results']=4
        with patch.object(requests,'get',return_value=response(json.dumps(payload).encode())):
            result=D.fetch('crossref',query='fixture',count=1)
        self.assertTrue(result['truncated']);self.assertEqual(result['returned'],1)

    def test_discovery_cli_produces_all_exports_and_source_evidence(self):
        for source,payload in [('crossref',self.crossref_payload()),('openalex',self.openalex_payload())]:
            output=self.root/source
            with patch.object(requests,'get',return_value=response(json.dumps(payload).encode())):
                D.main(source,['-q','fixture','-n','1','--output-dir',str(output),'--export','json','jsonl','csv','bibtex','ris'])
                CLI.finish_run([],0)
            manifest=json.loads(next(output.glob('run-*.json')).read_text())
            self.assertEqual(manifest['records'][0]['sources'][0]['provider'],source+'_search')
            self.assertEqual(len(list(output.glob('catalog-*'))),5)
            self.assertEqual(manifest['provider_evidence'][source]['pages_fetched'],1)

    def test_batch_executes_new_sources_and_resumes_metadata(self):
        calls=[]
        def fake_run(command,**kwargs):
            calls.append(command)
            path=Path(command[command.index('--manifest')+1]);path.parent.mkdir(parents=True,exist_ok=True)
            provider=Path(command[3]).stem
            record=R.normalize_record({'title':'Fixture paper','doi':'10.1234/example'},provider)
            path.write_text(json.dumps({'exit_code':0,'records':[record],'downloads':[]}))
            return subprocess.CompletedProcess(command,0,'','')
        manifest=self.root/'batch.json'
        with patch.object(B,'run_tree',side_effect=fake_run):
            self.assertEqual(B.main(['-q','fixture','--source','crossref','openalex','--openalex-anonymous','--output-dir',str(self.root),'--manifest',str(manifest)]),0)
            self.assertEqual(B.main(['--resume',str(manifest)]),0)
        self.assertEqual(len(calls),2);self.assertIn('--anonymous',calls[1])
        self.assertEqual(len(json.loads(manifest.read_text())['records']),1)


if __name__=='__main__': unittest.main()
