"""Observable regressions for the 2.2.1 core repairs; no external services."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import argparse
import contextlib
from datetime import datetime, timezone
from io import StringIO
import itertools
import json
import os
import tempfile
import unittest
from unittest.mock import patch
import requests
import env_loader
import research_common as C
import research_cli as CLI
import research_records as R
import pdf_evidence as PDF
import http_state as H
from test_portable_features import pdf, response


class Core221(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.root/'fixture.settings'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.dict(os.environ, {**{k:'' for k in env_loader.CONFIG_KEYS}, 'IPSE_ORIGIN_COOLDOWNS':'{}'}))
        self.stack.enter_context(patch.object(requests.sessions.Session, 'send', side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        C._RETRY_NOT_BEFORE.clear(); C.DEFERRED_RETRIES.clear(); C.DOWNLOAD_RESULTS.clear()
        CLI.STATE.clear(); CLI.METADATA.clear()
        C.SETTINGS.update(max_bytes=100*1024*1024, version_policy='any', validation_seconds=30)
        self.expected={'title':'Thermal optimization of a continuous separation process','authors':['Alice Example'],'doi':'10.1234/target'}

    def document(self, header, tail='Main article body.'):
        return pdf(header+'\n'+self.expected['title']+'\nAlice Example\n'+tail)

    def test_inline_publication_doi_conflicts_are_rejected_before_storage(self):
        for index, header in enumerate(('Research Article | DOI: 10.1234/other',
                'DOI: 10.1234/other | Published online 2026',
                'Published online 2026 | https://doi.org/10.1234/other')):
            with self.subTest(header=header):
                data=self.document(header)
                self.assertEqual(PDF.article_evidence(data,self.expected)['identity_status'],'identity_mismatch')
                token=C._ARTICLE_CONTEXT.set(self.expected)
                try:
                    with self.assertRaises(C.InvalidPdfError):
                        C.save_pdf(data,self.root/f'{index}.pdf','https://fixture.invalid/paper','doi:10.1234/target')
                finally: C._ARTICLE_CONTEXT.reset(token)
                self.assertFalse((self.root/f'{index}.pdf').exists())

    def test_correct_inline_doi_with_cited_other_doi_is_verified(self):
        for citation in ('References\nDOI: 10.1234/other',
                         'Smith (2024). Other paper. DOI: 10.1234/other',
                         'For background see DOI: 10.1234/other'):
            with self.subTest(citation=citation):
                data=self.document('Research Article | DOI: 10.1234/target',citation)
                self.assertEqual(PDF.article_evidence(data,self.expected)['identity_status'],'identity_verified')

    def test_conflicting_header_cannot_hide_behind_another_matching_header(self):
        data=self.document('DOI: 10.1234/target\nDOI: 10.1234/other')
        self.assertEqual(PDF.article_evidence(data,self.expected)['identity_status'],'identity_mismatch')

    def test_fallback_success_preserves_primary_failure_order_and_reason(self):
        @C.checked_download
        def primary(doi,title,output_dir): raise C.ResearchError('Primary HTTP 403')
        with patch.object(C,'download_oa_fallback',return_value=True):
            self.assertTrue(primary('10.1234/target','Target',self.root))
        result=C.DOWNLOAD_RESULTS[-1]
        self.assertTrue(result['success'])
        self.assertEqual([(a['source'],a['success']) for a in result['attempts']], [('primary',False),('OA fallback',True)])
        self.assertIn('403',result['attempts'][0]['reason'])

    def test_primary_success_never_calls_fallback(self):
        @C.checked_download
        def primary(doi,title,output_dir): return True
        with patch.object(C,'download_oa_fallback') as fallback:
            self.assertTrue(primary('10.1234/target','Target',self.root))
        fallback.assert_not_called()
        self.assertEqual(len(C.DOWNLOAD_RESULTS[-1]['attempts']),1)

    def test_nested_failure_and_fallback_failure_preserve_all_attempts(self):
        @C.checked_download
        def nested(): return False
        @C.checked_download
        def primary(doi,title,output_dir): return nested()
        with patch.object(C,'download_oa_fallback',side_effect=C.ResearchError('Fallback unavailable')):
            self.assertFalse(primary('10.1234/target','Target',self.root))
        self.assertEqual(len(C.DOWNLOAD_RESULTS),1)
        self.assertEqual([(a['source'],a['success']) for a in C.DOWNLOAD_RESULTS[0]['attempts']], [('nested',False),('primary',False),('OA fallback',False)])

    def record(self,**fields):
        return R.normalize_record({'title':'Short title',**fields},'fixture')

    def test_identifier_bridge_merges_all_input_orders_and_keeps_sources(self):
        records=[self.record(doi='10.1234/bridge'),self.record(pmid='12345'),self.record(doi='10.1234/bridge',pmid='12345')]
        original=json.dumps(records)
        for permutation in itertools.permutations(records):
            merged=R.merge_records(permutation)
            self.assertEqual(len(merged),1)
            self.assertEqual(merged[0]['identifiers'],{'doi':'10.1234/bridge','pmid':'12345'})
            self.assertEqual(len(merged[0]['sources']),3)
        self.assertEqual(json.dumps(records),original)

    def test_bridge_does_not_merge_conflicting_doi_or_kind(self):
        records=[self.record(doi='10.1234/a'),self.record(doi='10.1234/b',pmid='12345'),self.record(doi='10.1234/a',pmid='12345')]
        for permutation in itertools.permutations(records):
            self.assertEqual(len(R.merge_records(permutation)),2)
        self.assertEqual(len(R.merge_records([self.record(doi='10.1234/a'),self.record(doi='10.1234/a',kind='repository')])),2)

    def test_author_completion_is_promoted_in_either_order_and_exports(self):
        short=self.record(doi='10.1234/a',authors=['Alice Example'],authors_complete=False)
        complete=self.record(doi='10.1234/a',authors=['Alice Example','Bob Sample'],authors_complete=True)
        for sequence in ([short,complete],[complete,short]):
            result=R.merge_records(sequence)[0]
            self.assertEqual(result['authors'],['Alice Example','Bob Sample'])
            self.assertTrue(result['authors_complete'])
            self.assertIn('Bob Sample',R.export_records([result],'bibtex'))
            self.assertIn('AU  - Bob Sample',R.export_records([result],'ris'))
            self.assertEqual(len(result['sources']),2)

    def test_author_conflict_never_promotes_incompatible_complete_list(self):
        short=self.record(doi='10.1234/a',authors=['Alice Example'],authors_complete=False)
        other=self.record(doi='10.1234/a',authors=['Carol Other','Bob Sample'],authors_complete=True)
        result=R.merge_records([short,other])[0]
        self.assertEqual(result['authors'],['Alice Example'])
        self.assertFalse(result['authors_complete'])
        self.assertTrue(any(c['field']=='authors' for c in result['conflicts']))

    def test_same_author_names_can_upgrade_completeness(self):
        a=self.record(doi='10.1234/a',authors=['Alice Example'],authors_complete=False)
        b=self.record(doi='10.1234/a',authors=['Alice Example'],authors_complete=True)
        self.assertTrue(R.merge_records([a,b])[0]['authors_complete'])

    def test_compact_and_abbreviated_flags_cannot_bypass_single_lookup(self):
        parser=argparse.ArgumentParser()
        parser.add_argument('--doi'); parser.add_argument('-n','--count',type=int,default=1)
        parser.add_argument('-y','--year'); parser.add_argument('-d','--download',action='store_true')
        for options in (['-n1'],['--count','1'],['--cou=1'],['-y2024'],['-dn1']):
            argv=['--doi','10.1234/a',*options]
            args=parser.parse_args(argv)
            with self.subTest(options=options), patch.object(sys,'argv',['fixture.py',*argv]),self.assertRaises(SystemExit) as cm:
                C.validate_cli(parser,args,'fixture')
            self.assertEqual(cm.exception.code,2)

    def test_defaults_remain_valid_for_single_lookup(self):
        parser=argparse.ArgumentParser(); parser.add_argument('--doi'); parser.add_argument('-n','--count',type=int,default=1)
        with patch.object(sys,'argv',['fixture.py','--doi','10.1234/a']):
            C.validate_cli(parser,parser.parse_args(sys.argv[1:]),'fixture')

    def test_inherited_origin_deadline_stops_only_matching_origin(self):
        deadline=datetime.fromtimestamp(4102444800,timezone.utc).isoformat()
        with patch.dict(os.environ,{'IPSE_ORIGIN_COOLDOWNS':json.dumps({'https://api.crossref.org:443':deadline})}),patch.object(requests,'get',return_value=response(b'{}')) as get:
            with self.assertRaises(C.RetryDeferred) as cm:C.safe_get('https://api.crossref.org/works')
            self.assertEqual(cm.exception.origin,'https://api.crossref.org:443')
            get.assert_not_called()
            C.safe_get('https://other.fixture.invalid/works').close()
            self.assertEqual(get.call_count,1)

    def test_redirect_obeys_inherited_destination_deadline(self):
        deadline=datetime.fromtimestamp(4102444800,timezone.utc).isoformat()
        reply=response(code=302,headers={'Location':'https://blocked.fixture.invalid/target'})
        with patch.dict(os.environ,{'IPSE_ORIGIN_COOLDOWNS':json.dumps({'https://blocked.fixture.invalid:443':deadline})}),patch.object(requests,'get',return_value=reply) as get:
            with self.assertRaises(C.RetryDeferred):C.safe_get('https://fixture.invalid/start')
        self.assertEqual(get.call_count,1)

    def test_http_deferred_manifest_records_response_origin(self):
        reply=response(code=429,headers={'Retry-After':'600'}); reply.url='https://api.crossref.org/works'
        with patch.object(requests,'get',return_value=reply):
            with self.assertRaises(C.RetryDeferred):C.safe_get(reply.url)
        self.assertEqual(C.DEFERRED_RETRIES[-1]['origin'],'https://api.crossref.org:443')

    def test_arxiv_success_and_retry_calls_are_paced_at_least_three_seconds(self):
        clock=[1000.0]; starts=[]; statuses=[200,503,200]
        def sleep(seconds):clock[0]+=seconds
        def get(url,**kwargs):
            starts.append(clock[0]); reply=response(b'<feed/>',code=statuses.pop(0)); reply.url=url; return reply
        with patch.object(H.time,'time',side_effect=lambda:clock[0]),patch.object(H.time,'monotonic',side_effect=lambda:clock[0]),patch.object(H.time,'sleep',side_effect=sleep),patch.object(C.random,'uniform',return_value=0),patch.object(requests,'get',side_effect=get):
            C.safe_get('https://export.arxiv.org/api/query').close()
            C.safe_get('https://export.arxiv.org/api/query').close()
        self.assertEqual(len(starts),3)
        self.assertTrue(all(b-a>=3 for a,b in zip(starts,starts[1:])),starts)

    def test_arxiv_long_retry_after_defers_without_extra_request(self):
        reply=response(code=429,headers={'Retry-After':'120'}); reply.url='https://export.arxiv.org/api/query'
        with patch.object(requests,'get',return_value=reply) as get:
            with self.assertRaises(C.RetryDeferred) as cm:C.safe_get(reply.url)
        self.assertEqual(cm.exception.retry_after,120)
        self.assertEqual(get.call_count,1)

    def test_pdf_urls_do_not_use_arxiv_api_scheduler(self):
        with patch.object(requests,'get',return_value=response(b'%PDF-fixture')):
            C.safe_get('https://arxiv.org/pdf/2401.12345').close()
        self.assertFalse((self.root/'http-state').exists())


if __name__=='__main__':unittest.main()
