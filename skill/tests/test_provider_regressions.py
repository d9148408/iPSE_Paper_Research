"""Behavioral regressions for F01-F16 and every standard PDF downloader."""
from pathlib import Path
from datetime import datetime, timezone
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import patch, Mock
import contextlib
import importlib
import json
import os
import sys
import tempfile
import unittest
import requests
from hashlib import md5
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[1] / 'scripts'
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import env_loader
_config = tempfile.TemporaryDirectory()
env_loader.ENV_FILE = Path(_config.name) / '.env'
env_loader.ENV_FILE.write_text('UNPAYWALL_EMAIL=test@example.invalid\n', encoding='utf-8')
M = {p.stem: importlib.import_module(p.stem) for p in ROOT.glob('*.py')}
C = M['research_common']
try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
except ImportError:
    raise unittest.SkipTest('Optional legacy fixture dependencies: scripts/requirements-test.txt')

stream = BytesIO()
writer = PdfWriter()
writer.add_blank_page(width=100, height=100)
writer.write(stream)
PDF = stream.getvalue()


def response(data=None, status=200, content=None, headers=None):
    r = requests.Response()
    r.status_code = status
    r.url = 'https://fixture.invalid/paper.pdf'
    r.headers.update(headers or {})
    r._content = content if content is not None else json.dumps(data or {}).encode()
    r._content_consumed = True
    return r


class Regressions(unittest.TestCase):
    def setUp(self):
        C._RETRY_NOT_BEFORE.clear()
        C.SETTINGS.update(version_policy='any', max_bytes=100*1024*1024)
        M['research_cli'].STATE.clear()
        M['research_cli'].METADATA.clear()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        output_root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for name, module in M.items():
            if hasattr(module, 'OUTPUT_DIR'):
                self.stack.enter_context(patch.object(module, 'OUTPUT_DIR', output_root / name))
        self.stack.enter_context(patch.object(M['core_search'], 'CORE_API_KEY', 'fixture-core-key'))
        self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Unexpected network in offline regression')))
        self.stack.enter_context(patch('time.sleep'))

    def test_F01_pii_is_not_invented_doi(self):
        html = '<li class="result-list-item"><h2><a href="/science/article/pii/S0957417424001234">Fixture</a></h2></li>'
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            r = M['elsevier_search'].search_scrapling('fixture', count=1)['results'][0]
        self.assertEqual(r['doi'], '')
        self.assertEqual(r['pii'], 'S0957417424001234')

    def test_F02_scopus_year_forwarded(self):
        m = M['elsevier_search']
        with patch.object(m, 'search_scopus', return_value={'total':0, 'results':[]}) as call, patch.object(sys, 'argv', ['elsevier_search.py','-q','fixture','--year','2024']):
            m.main()
        self.assertIn('PUBYEAR = 2024', call.call_args.args[0])

    def test_F03_publisher(self):
        m = M['elsevier_search']
        self.assertFalse(m.is_elsevier_doi('10.1007/s10994-024-06619-7'))
        self.assertTrue(m.is_elsevier_doi('10.1016/j.test.2024.123'))

    def test_F04_relevance_preserves_provider_order_and_offset(self):
        calls = []
        pages = [{'total':3,'next':2,'data':[{'paperId':'a','title':'A','citationCount':1},{'paperId':'b','title':'B','citationCount':999}]},
                 {'total':3,'data':[{'paperId':'c','title':'C','citationCount':10000}]}]
        def fetch(url, params):
            calls.append((url, dict(params)))
            return pages.pop(0)
        with patch.object(M['s2_search'], '_get_with_retry', side_effect=fetch):
            result = M['s2_search'].search_papers('fixture', count=3, sort='relevance')
        self.assertEqual([r['title'] for r in result['results']], ['A','B','C'])
        self.assertTrue(calls[0][0].endswith('/paper/search'))
        self.assertEqual([c[1]['offset'] for c in calls], [0,2])

    def test_F04_citations_uses_bulk_sort(self):
        m = M['s2_search']
        with patch.object(m, '_get_with_retry', return_value={'total':1,'data':[{'paperId':'a','title':'A'}]}) as f:
            m.search_papers('fixture', count=1, sort='citations')
        self.assertTrue(f.call_args.args[0].endswith('/bulk'))
        self.assertEqual(f.call_args.args[1]['sort'], 'citationCount:desc')

    def test_F05_output_id_survives_both_normalizers(self):
        m = M['core_search']
        item = {'id':111,'outputs':[222], 'title':'Fixture', 'doi':'10.1/fixture'}
        with patch.object(requests,'get', return_value=response({'totalHits':1,'results':[item]})):
            results = [m.search_core('fixture',count=1)['results'][0], m.get_by_doi('10.1/fixture')]
        for result in results:
            self.assertEqual(result['output_ids'], [222])
            urls = [url for _,url in m._resolve_pdf_urls(result)]
            self.assertTrue(any('/outputs/222/' in u for u in urls))
            self.assertFalse(any('/outputs/111/' in u for u in urls))
        urls = m._resolve_pdf_urls({'core_id':111,'output_ids':['https://api.core.ac.uk/v3/outputs/222']})
        self.assertTrue(any('/outputs/222/' in u for _,u in urls))

    def test_F06_core_429_iso_then_success(self):
        items = [response(status=429,headers={'X-RateLimit-Retry-After':'2026-10-30T19:32:27+0000'}), response({'totalHits':1,'results':[{'id':1,'title':'Recovered'}]})]
        with patch.object(requests,'get',side_effect=items):
            data = M['core_search'].search_core('fixture',count=1)
        self.assertEqual(data['results'][0]['title'],'Recovered')
        now = datetime(2026,10,30,19,32,0,tzinfo=timezone.utc)
        self.assertEqual(C.retry_delay('2026-10-30T19:32:27+0000',now=now),27)
        self.assertEqual(C.retry_delay('Fri, 30 Oct 2026 19:32:27 GMT',now=now),27)
        with self.assertRaises(C.RetryDeferred): C.retry_delay('99999')

    def test_F07_distinct_ids_and_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            a = C.pdf_path(out, 'A'*100, 'doi:10.1/a')
            b = C.pdf_path(out, 'A'*100, 'doi:10.1/b')
            self.assertNotEqual(a,b)
            a.write_bytes(b'')
            self.assertFalse(C.cached_pdf(a))
            C.save_pdf(PDF,a,identity='doi:10.1/a')
            self.assertTrue(C.cached_pdf(a))
            original = a.read_bytes()
            for bad in [b'<html>not a PDF</html>',b'%PDF-1.7\ntruncated']:
                with self.assertRaises(C.InvalidPdfError): C.save_pdf(bad,a)
                self.assertEqual(a.read_bytes(),original)
            a.write_bytes(PDF+b'mutated')
            self.assertFalse(C.cached_pdf(a))

    def test_F08_cli_email_explicitly_rejected(self):
        with patch.object(sys,'argv',['unpaywall.py','--doi','10.1/fixture','--email','override@example.test']):
            with self.assertRaises(SystemExit) as result: M['unpaywall'].main()
        self.assertEqual(result.exception.code,2)

    def test_F09_full_structured_abstract(self):
        xml = '<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article><ArticleTitle>Fixture</ArticleTitle><Abstract><AbstractText Label="BACKGROUND">'+'X'*1000+'</AbstractText><AbstractText Label="RESULTS">Important results</AbstractText><AbstractText Label="CONCLUSIONS">Final conclusion</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'
        abstract = M['pubmed_search']._parse_pubmed_xml(xml)[0]['abstract']
        for text in ['X'*1000,'RESULTS: Important results','CONCLUSIONS: Final conclusion']:
            self.assertIn(text,abstract)

    def test_F10_pmc_subset(self):
        m = M['pubmed_search']
        with patch.object(m,'_get',return_value=response({'esearchresult':{'idlist':[],'count':'0'}})) as f:
            m.search_pubmed('fixture',count=1,pmc_only=True)
        self.assertIn('"pubmed pmc"[sb]',f.call_args.args[1]['term'])
        self.assertNotIn('free full text[filter]',f.call_args.args[1]['term'])

    def test_F11_http_and_transport_error_redaction(self):
        r=response(status=401);r.url='https://fixture.invalid/api?api_key=SYNTHETIC_SENTINEL_ONLY'
        with patch.object(requests,'get',return_value=r):
            with self.assertRaises(C.ResearchError) as e: M['pubmed_search']._get(r.url,{},retries=1)
        self.assertNotIn('SYNTHETIC_SENTINEL_ONLY',str(e.exception))
        with patch.object(requests,'get',side_effect=requests.Timeout(r.url)):
            with self.assertRaises(requests.Timeout) as e: C.safe_get(r.url)
        self.assertNotIn('SYNTHETIC_SENTINEL_ONLY',str(e.exception))

    def test_F12_provider_timeout_is_not_empty(self):
        for name in ['wiley_search','tandf_search']:
            with self.subTest(module=name), patch.object(requests,'get',side_effect=requests.Timeout('synthetic timeout')):
                with self.assertRaises(C.ResearchError):M[name].search_crossref('fixture',count=1)

    def test_F13_nested_ieee_json(self):
        payload={'totalRecords':1,'records':[{'articleNumber':123,'articleTitle':'Fixture','authors':[{'preferredName':'Author'}]}]}
        page=Selector('<script>var data='+json.dumps(payload)+';</script>')
        result=M['ieee_search']._parse_ieee_json_in_page(page,1)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['authors'],['Author'])

    def test_F14_current_year(self):
        m=M['acl_search']
        with patch.object(m,'get_titles_from_event',return_value=[]) as f:
            m.search_papers('fixture',count=1)
        years={c.args[1] for c in f.call_args_list}
        self.assertEqual(years,{datetime.now().year,datetime.now().year-1})

    def test_acl_legacy_and_modern_ids(self):
        page='<span class="d-block"><strong><a href="/N19-1423/">BERT</a></strong></span><span class="d-block"><strong><a href="/2024.acl-long.1/">Modern</a></strong></span>'
        with patch.object(requests,'get',return_value=response(content=page.encode())):
            entries=M['acl_search'].get_titles_from_event('naacl',2019)
        self.assertEqual([pid for pid,title in entries],['N19-1423','2024.acl-long.1'])

    def test_http_200_error_envelope_fails(self):
        with patch.object(requests,'get',return_value=response({'error':'provider failed'})):
            with self.assertRaises(C.ResearchError):C.safe_get('https://fixture.invalid/api').json()

    def test_download_with_no_attempts_is_unavailable(self):
        with patch.object(sys,'argv',['fixture.py','--download']):
            with self.assertRaises(SystemExit) as result:C.run_cli(lambda:None)
        self.assertEqual(result.exception.code,3)

    def test_exact_arxiv_match_requires_title_year_and_author(self):
        def entry(title='Attention Is All You Need',author='Ashish Vaswani',year='2017'):
            return f'<entry><id>https://arxiv.org/abs/1706.03762v1</id><title>{title}</title><author><name>{author}</name></author><published>{year}-06-01</published></entry>'
        for entries,expected in [(entry(),True),(entry(author='Someone Else'),False),(entry(year='2018'),False),(entry()+entry(),False)]:
            body=('<feed xmlns="http://www.w3.org/2005/Atom">'+entries+'</feed>').encode()
            def get(url,**kwargs):return response(content=PDF if '/pdf/' in url else body)
            with tempfile.TemporaryDirectory() as d,patch.object(requests,'get',side_effect=get):
                result=C.download_exact_arxiv_match({'title':'Attention Is All You Need','authors':'A Vaswani, N Shazeer','year':'2017'},Path(d))
                self.assertEqual(result,expected)
                self.assertEqual(bool(list(Path(d).glob('*.pdf'))),expected)

    def test_core_wrong_doi_is_rejected(self):
        with patch.object(requests,'get',return_value=response({'results':[{'id':1,'title':'Different','doi':'10.1/different'}]})):
            with self.assertRaises(C.ResearchError):M['core_search'].get_by_doi('10.1/requested')

    def test_pmc_cloud_checks_identity_and_md5(self):
        for doi,checksum,expected in [('10.1/fixture',md5(PDF).hexdigest(),True),('10.1/different',md5(PDF).hexdigest(),False),('10.1/fixture','0'*32,False)]:
            with self.subTest(doi=doi,valid_checksum=checksum!='0'*32),tempfile.TemporaryDirectory() as d,patch.object(requests,'get',side_effect=lambda url,**kwargs:pmc_response(url,PDF,doi,checksum)):
                path=C.pdf_path(Path(d),'Fixture','pmid:1')
                result=C.download_pmc_pdf('PMC1',path,expected_doi='10.1/fixture')
                self.assertEqual(result,expected)
                self.assertEqual(path.exists(),expected)

    def test_crossref_polite_pool_and_bounded_retry(self):
        with patch.object(requests,'get',side_effect=[response(status=429),response({'status':'ok'})]) as call:
            self.assertEqual(C.safe_get('https://api.crossref.org/works').json()['status'],'ok')
        self.assertEqual(call.call_count,2)
        self.assertTrue(bool(call.call_args.kwargs['params'].get('mailto')))

    def test_F15_arxiv_xml_year_and_sort(self):
        m=M['arxiv_download']
        with patch.object(requests,'get',return_value=response(content=b'<feed xmlns="http://www.w3.org/2005/Atom"/>')) as f:
            m.search_arxiv_api('fixture',count=1,year=2024,sort_by='date')
        params=f.call_args.kwargs['params']
        self.assertIn('submittedDate:[202401010000 TO 202412312359]',params['search_query'])
        self.assertEqual(params['sortBy'],'submittedDate')
        with patch.object(m,'search_arxiv_api',return_value={'total':0,'results':[]}) as f,patch.object(sys,'argv',['arxiv_download.py','-q','fixture','--api','--sort','date']):
            m.main()
        self.assertEqual(f.call_args.kwargs['sort_by'],'date')

    def test_F15_arxiv_library_year(self):
        with patch.object(requests,'get',return_value=response(content=b'<feed xmlns="http://www.w3.org/2005/Atom"/>')) as call:
            M['arxiv_download'].search_arxiv_lib('fixture',count=1,year=2024)
        self.assertIn('submittedDate:[202401010000 TO 202412312359]',call.call_args.kwargs['params']['search_query'])
        self.assertEqual(call.call_args.kwargs['timeout'],30)

    def test_F16_core_scrapling_authorization(self):
        import curl_cffi.requests as cffi
        session=Mock(headers={});session.get.return_value=response(content=PDF,headers={'Content-Type':'application/pdf'})
        with tempfile.TemporaryDirectory() as d,patch.object(cffi,'Session',return_value=session),patch.object(M['core_search'],'CORE_API_KEY','fixture-core-key'):
            ok=M['core_search'].download_pdf_scrapling({'core_id':111,'output_ids':[222],'title':'Fixture'},Path(d))
        self.assertTrue(ok)
        self.assertIn('/outputs/222/',session.get.call_args.args[0])
        self.assertTrue(session.get.call_args.kwargs.get('headers',{}).get('Authorization','').startswith('Bearer '))

    def test_F01_native_pii_download_without_invented_doi(self):
        from unittest.mock import MagicMock
        import curl_cffi.requests as cffi
        session=MagicMock();session.__enter__.return_value=session
        session.get.return_value=response(content=PDF,headers={'Content-Type':'application/pdf'})
        # 2.2.8: the full-text API needs a key even in --scrapling mode.
        with tempfile.TemporaryDirectory() as d,patch.object(cffi,'Session',return_value=session), \
                patch.object(M['elsevier_search'],'API_KEY','fixture-key'):
            ok=M['elsevier_search'].download_pdf_scrapling('', 'Fixture', Path(d), pii='S1234567890123456')
            manifests=list(Path(d).glob('*.pdf.json'))
            self.assertEqual(json.loads(manifests[0].read_text(encoding='utf-8'))['requested_id'],'pii:S1234567890123456')
        self.assertTrue(ok)
        self.assertEqual(session.get.call_args.args[0],'https://api.elsevier.com/content/article/pii/S1234567890123456')

    def test_serpapi_429_bounded(self):
        with patch.object(requests,'get',return_value=response(status=429)) as f:
            with self.assertRaises(C.ResearchError):M['gscholar_search'].search_serpapi('fixture',count=1)
        self.assertEqual(f.call_count,3)

    def test_download_failure_exit_code(self):
        @C.checked_download
        def failed():return False
        with self.assertRaises(SystemExit) as e:C.run_cli(failed)
        self.assertEqual(e.exception.code,3)


ADAPTERS = {
 'arxiv_download':('download_pdf',lambda out:('1706.03762v1','Fixture',out)),
 'hf_search':('download_pdf',lambda out:('1706.03762','Fixture',out)),
 'acl_search':('download_pdf',lambda out:('https://fixture.invalid/paper.pdf','Fixture',out)),
 's2_search':('download_pdf',lambda out:('https://fixture.invalid/paper.pdf','Fixture',out)),
 'elsevier_search':('download_pdf',lambda out:('10.1016/fixture','Fixture',out)),
 'ieee_search':('download_pdf_ieee',lambda out:('123','Fixture',out)),
 'pubmed_search':('download_pdf',lambda out:({'pmid':'1','pmc_id':'PMC1','doi':'10.1/fixture','title':'Fixture'},out)),
 'core_search':('download_pdf',lambda out:({'core_id':1,'download_url':'https://fixture.invalid/paper.pdf','title':'Fixture'},out)),
 'gscholar_search':('download_pdf',lambda out:({'eprint_url':'https://fixture.invalid/paper.pdf','title':'Fixture'},out)),
 'springer_search':('download_pdf',lambda out:('10.1/fixture','Fixture',True,'https://fixture.invalid/paper.pdf',out)),
 'tandf_search':('download_pdf',lambda out:('10.1/fixture','Fixture',True,'https://fixture.invalid/paper.pdf',out)),
 'wiley_search':('download_pdf',lambda out:('10.1/fixture','Fixture',True,'https://fixture.invalid/paper.pdf',out)),
 'unpaywall':('download_pdf',lambda out:('https://fixture.invalid/paper.pdf','10.1/fixture','Fixture',out)),
}


def pmc_response(url,body,doi='10.1/fixture',checksum=None):
    if '/metadata/' in url:
        return response({'pmcid':'PMC1','version':1,'doi':doi,'is_pmc_openaccess':True,'is_manuscript':False,'license_code':'CC BY',
                         'pdf_url':'s3://pmc-oa-opendata/PMC1.1/PMC1.1.pdf?md5='+(checksum or md5(body).hexdigest())})
    if url.endswith('.pdf'):
        return response(content=body,headers={'Content-Type':'application/pdf'})
    return response(content=b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>PMC1.1/</Prefix></CommonPrefixes></ListBucketResult>')


def adapter_test(name, valid):
    def test(self):
        function, arguments=ADAPTERS[name]
        body=PDF if valid else b'<html>not PDF</html>'
        def get(url,**kwargs):
            return pmc_response(url,body) if 'pmc-oa-opendata' in url else response(content=body,headers={'Content-Type':'application/pdf'})
        with tempfile.TemporaryDirectory() as d,patch.object(requests,'get',side_effect=get) as network,patch.object(C,'download_oa_fallback',return_value=False):
            out=Path(d)
            result=getattr(M[name],function)(*arguments(out))
            self.assertEqual(result,valid)
            if valid:
                paths=list(out.glob('*.pdf'))
                self.assertEqual(len(paths),1)
                self.assertTrue(C.cached_pdf(paths[0]))
                before=network.call_count
                self.assertTrue(getattr(M[name],function)(*arguments(out)))
                self.assertEqual(network.call_count,before)
            else:self.assertEqual(list(out.glob('*.pdf')),[])
    return test


for name in ADAPTERS:
    setattr(Regressions,'test_pdf_valid_cache_'+name,adapter_test(name,True))
    setattr(Regressions,'test_pdf_reject_html_'+name,adapter_test(name,False))


class RecordingResult(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);self.records=[]
    def addSuccess(self,test):super().addSuccess(test);self.records.append({'test':test.id(),'passed':True})
    def addFailure(self,test,error):super().addFailure(test,error);self.records.append({'test':test.id(),'passed':False,'error':C.safe_error(self._exc_info_to_string(error,test))})
    def addError(self,test,error):super().addError(test,error);self.records.append({'test':test.id(),'passed':False,'error':C.safe_error(self._exc_info_to_string(error,test))})


if __name__ == '__main__':
    unittest.main()
