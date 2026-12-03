"""2.2.2 boundary regressions: original PDF worker, HTTP transport, and exports."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import contextlib
import io
import json
import os
import socket
import tempfile
import unittest
from unittest.mock import patch
import requests
import env_loader
import research_common as C
import research_records as R
import pdf_evidence as P
from test_portable_features import pdf, response


class Core222(unittest.TestCase):
    def setUp(self):
        self.stack=contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(env_loader,'ENV_FILE',self.root/'fixture.settings'))
        env_loader.ENV_FILE.write_text('',encoding='utf-8')
        self.stack.enter_context(patch.dict(os.environ,{**{k:'' for k in env_loader.CONFIG_KEYS},'IPSE_ORIGIN_COOLDOWNS':'{}'}))
        self.stack.enter_context(patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')))
        self.stack.enter_context(patch.object(requests.sessions.Session,'send',side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        C._RETRY_NOT_BEFORE.clear(); C.DEFERRED_RETRIES.clear(); C.DOWNLOAD_RESULTS.clear()
        C.SETTINGS.update(max_bytes=100*1024*1024,version_policy='any',validation_seconds=30)
        self.title='Thermal optimization of a continuous separation process'

    def save(self, doi, displayed=None, tail='Main text.', index=0):
        data=pdf('DOI: '+(doi if displayed is None else displayed)+'\n'+self.title+'\nAlice Smith\n'+tail)
        path=self.root/f'paper-{index}.pdf'
        token=C._ARTICLE_CONTEXT.set({'doi':doi,'title':self.title,'authors':['Alice Smith']})
        try:C.save_pdf(data,path,'https://fixture.invalid/paper','doi:'+doi)
        finally:C._ARTICLE_CONTEXT.reset(token)
        sidecar=json.loads(path.with_suffix('.pdf.json').read_text(encoding='utf-8'))
        return path,sidecar

    def test_special_doi_suffixes_survive_real_pdf_worker_and_storage(self):
        for index,doi in enumerate(('10.1234/a:b(c)','10.1234/a<47>b','10.1234/a[b]',
                                    '10.1234/a(b(c))','10.1234/a.','10.1234/a;')):
            with self.subTest(doi=doi):
                path,sidecar=self.save(doi,index=index)
                self.assertTrue(path.exists())
                self.assertEqual(sidecar['validation']['identity_status'],'identity_verified')
                self.assertTrue(sidecar['validation']['doi_match'])
                self.assertIn(doi,sidecar['validation']['observed_dois'])

    def test_trailing_presentation_marks_do_not_damage_balanced_doi(self):
        for index,display in enumerate(('10.1234/a:b(c).','10.1234/a:b(c);','10.1234/a:b(c))','10.1234/a:b(c)>')):
            with self.subTest(display=display):
                _,sidecar=self.save('10.1234/a:b(c)',display,index=index)
                self.assertTrue(sidecar['validation']['doi_match'])

    def test_url_doi_encoded_suffix_is_recognized(self):
        expected={'doi':'10.1234/a<47>b','title':self.title,'authors':['Alice Smith']}
        data=pdf('https://doi.org/10.1234/a%3C47%3Eb\n'+self.title+'\nAlice Smith')
        result=P.article_evidence(data,expected)
        self.assertEqual(result['identity_status'],'identity_verified')
        self.assertTrue(result['doi_match'])

    def test_shared_prefix_does_not_hide_a_different_doi(self):
        for index,(wanted,observed) in enumerate((('10.1234/a','10.1234/a(b)'),
                    ('10.1234/a<47>b','10.1234/a<48>b'),('10.1234/a:b(c)','10.1234/a:b(c)-extra'))):
            with self.subTest(observed=observed),self.assertRaises(C.InvalidPdfError):
                self.save(wanted,observed,index=index)
            self.assertFalse((self.root/f'paper-{index}.pdf').exists())

    def test_citation_control_keeps_matching_punctuated_doi(self):
        _,sidecar=self.save('10.1234/a:b(c)',tail='References\nDOI: 10.1234/another')
        self.assertEqual(sidecar['validation']['identity_status'],'identity_verified')

    def test_primary_header_without_expected_keeps_balanced_delimiters(self):
        self.assertEqual(P.primary_doi_evidence('DOI: 10.1234/a:b(c)'),['10.1234/a:b(c)'])
        self.assertEqual(P.primary_doi_evidence('DOI: 10.1234/a<47>b'),['10.1234/a<47>b'])

    def transport_case(self, delay):
        calls=[]
        def send(session,request,**kwargs):
            calls.append(request.url)
            if request.url.endswith('/download'):
                result=response(code=302,headers={'Location':'https://cdn.fixture.invalid/paper.pdf'})
            elif request.url.startswith('https://cdn.fixture.invalid/'):
                result=response(code=429,headers={'Retry-After':str(delay)})
            else:result=response(b'{}')
            result.url=request.url; result.request=request
            return result
        with patch.object(requests.sessions.Session,'send',send),patch.object(C.time,'sleep'):
            with self.assertRaises(C.RetryDeferred) as error:C.safe_get('https://metadata.fixture.invalid/download')
            self.assertEqual(error.exception.origin,'https://cdn.fixture.invalid:443')
            self.assertNotIn(C._origin('https://metadata.fixture.invalid'),C._RETRY_NOT_BEFORE)
            C.safe_get('https://metadata.fixture.invalid/works').close()
            before=len(calls)
            with self.assertRaises(C.RetryDeferred):C.safe_get('https://metadata.fixture.invalid/download')
            self.assertEqual(calls[before:],['https://metadata.fixture.invalid/download'])
            with self.assertRaises(C.RetryDeferred):C.safe_get('https://cdn.fixture.invalid/other.pdf')
            C.safe_get('https://independent.fixture.invalid/works').close()
        self.assertTrue(all(r['origin']=='https://cdn.fixture.invalid:443' for r in C.DEFERRED_RETRIES))
        return calls

    def test_redirect_long_deadline_only_blocks_actual_origin(self):
        calls=self.transport_case(600)
        self.assertEqual(calls.count('https://cdn.fixture.invalid/paper.pdf'),1)

    def test_redirect_retry_exhaustion_only_blocks_actual_origin(self):
        calls=self.transport_case(2)
        self.assertEqual(calls.count('https://cdn.fixture.invalid/paper.pdf'),3)

    def test_same_origin_rate_limit_still_blocks_other_paths(self):
        def send(session,request,**kwargs):
            result=response(code=429,headers={'Retry-After':'600'});result.url=request.url;return result
        with patch.object(requests.sessions.Session,'send',send):
            with self.assertRaises(C.RetryDeferred):C.safe_get('https://fixture.invalid/pdf')
        with self.assertRaises(C.RetryDeferred):C.safe_get('https://fixture.invalid/works')

    def record(self,authors,complete):
        return R.normalize_record({'doi':'10.1234/authors','title':self.title,'authors':authors,
                                   'authors_complete':complete},'fixture')

    def test_clear_comma_names_complete_lists_in_both_record_orders_and_exports(self):
        short=self.record(['Alice Smith'],False)
        full=self.record(['Smith, Alice','Jones, Bob'],True)
        for records in ((short,full),(full,short)):
            merged=R.merge_records(records)
            self.assertEqual(merged[0]['authors'],['Smith, Alice','Jones, Bob'])
            self.assertTrue(merged[0]['authors_complete'])
            self.assertEqual(len(merged[0]['sources']),2)
            for format in ('json','jsonl','csv','ris','bibtex'):
                self.assertIn('Jones',R.export_records(merged,format))
                self.assertIn('Bob',R.export_records(merged,format))

    def test_comma_form_in_incomplete_list_can_match_plain_complete_list(self):
        merged=R.merge_records([self.record(['Smith, Alice'],False),self.record(['Alice Smith','Bob Jones'],True)])
        self.assertEqual(merged[0]['authors'],['Alice Smith','Bob Jones'])

    def test_conflicts_initials_and_changed_author_order_are_not_promoted(self):
        cases=[(['Alice Smith'],['Smith, Carol','Jones, Bob']),
               (['Alice Smith'],['Smith, A.','Jones, Bob']),
               (['Alice Smith','Bob Jones'],['Jones, Bob','Smith, Alice','Other, Eve']),
               (['Alice Smith'],['Smith, Jr., Alice','Jones, Bob'])]
        for old,new in cases:
            with self.subTest(old=old,new=new):
                merged=R.merge_records([self.record(old,False),self.record(new,True)])[0]
                self.assertEqual(merged['authors'],old)
                self.assertFalse(merged['authors_complete'])
                self.assertTrue(merged['conflicts'])

    def test_preserved_comma_person_matches_arxiv_fallback_surname(self):
        xml=('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2401.12345v1</id>'
             '<title>'+self.title+'</title><published>2024-01-01</published><author><name>Alice Smith</name></author></entry></feed>').encode()
        data=pdf('arXiv: 2401.12345v1\n'+self.title+'\nAlice Smith')
        def send(session,request,**kwargs):
            result=response(xml if '/api/query' in request.url else data);result.url=request.url;return result
        with patch.object(requests.sessions.Session,'send',send):
            self.assertTrue(C.download_exact_arxiv_match({'title':self.title,'year':2024,'authors':['Smith, Alice']},self.root))
        self.assertEqual(len(list(self.root.glob('*.pdf'))),1)


if __name__=='__main__':unittest.main()
