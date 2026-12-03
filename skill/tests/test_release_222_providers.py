"""Observable offline regressions for the three 2.2.2 provider repairs.

Real CLI parsing, normalization, exports, candidate traversal and PDF validation;
only external transports and waiting are replaced.
"""
from pathlib import Path
from io import BytesIO, StringIO
import contextlib
import importlib
import json
import os
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

import requests
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader

try:
    from scrapling.parser import Selector
    from scrapling.fetchers import StealthyFetcher
    import curl_cffi.requests as cffi
except ImportError:
    raise unittest.SkipTest('Install scripts/requirements-test.txt for optional transport fixtures')

DOI = '10.5555/provider-repair'
TITLE = 'A complete study of catalytic signal control'
NAMES = ['Smith, Alice', 'Jones, Bob']


def response(url, payload=None, text=None, content=None, status=200, headers=None):
    result = requests.Response()
    result.status_code = status
    result.url = url
    result.headers.update(headers or {})
    result._content = content if content is not None else (text.encode() if text is not None else json.dumps(payload).encode())
    result._content_consumed = True
    result.close = Mock(wraps=result.close)
    return result


def article_pdf(arxiv_id=''):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(f'BT /F1 12 Tf 40 750 Td ({TITLE}) Tj 0 -20 Td (Alice Smith) Tj 0 -20 Td (DOI: {DOI}) Tj 0 -20 Td (arXiv: {arxiv_id}) Tj ET'.encode())
    page[NameObject('/Contents')] = writer._add_object(content)
    stream = BytesIO(); writer.write(stream)
    return stream.getvalue()


class ProviderRepairs222(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.output = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        fake_env = self.output / '.env'
        fake_env.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', fake_env))
        env_loader.load_env()
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Unexpected network')))
        self.stack.enter_context(patch.object(socket, 'create_connection', side_effect=AssertionError('Unexpected socket')))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected socket')))
        self.stack.enter_context(patch('time.sleep'))
        self.stdout = StringIO()
        self.stack.enter_context(contextlib.redirect_stdout(self.stdout))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        self.modules = {name: importlib.import_module(name) for name in (
            'core_search', 'ieee_search', 'acl_search', 'pubmed_search',
            'springer_search', 'tandf_search', 'wiley_search', 'arxiv_download', 'research_common', 'research_cli')}
        self.C = self.modules['research_common']
        self.C._RETRY_NOT_BEFORE.clear()
        self.C.DEFERRED_RETRIES.clear()
        self.C.SETTINGS.update(version_policy='any', max_bytes=100 * 1024 * 1024)
        self.stack.enter_context(patch.object(self.modules['ieee_search'], 'IEEE_API_KEY', 'fixture-key'))
        for name, key in (('wiley_search', 'WILEY_TDM_TOKEN'), ('tandf_search', 'TANDF_API_KEY')):
            self.stack.enter_context(patch.object(self.modules[name], key, ''))
        self.invocations = 0

    def cli(self, provider, args):
        self.invocations += 1
        folder = self.output / str(self.invocations)
        manifest = folder / 'run.json'
        argv = [str(Path(provider.__file__)), *args, '--output-dir', str(folder), '--manifest', str(manifest), '--export', 'json', 'bibtex', 'ris', 'csv']
        code = 0
        with patch.object(sys, 'argv', argv):
            try:
                self.C.run_cli(provider.main)
            except SystemExit as error:
                code = error.code
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(report['exit_code'], code)
        return report, folder

    def assert_authors(self, report, folder, names, complete=True):
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(report['records'][0]['authors'], names)
        self.assertEqual(report['records'][0]['authors_complete'], complete)
        exported = json.loads(next(folder.glob('catalog-*.json')).read_text(encoding='utf-8'))
        self.assertEqual(exported[0]['authors'], names)
        bib = next(folder.glob('*.bib')).read_text(encoding='utf-8')
        ris = next(folder.glob('*.ris')).read_text(encoding='utf-8')
        if names:
            self.assertIn('author = {' + ' and '.join(names) + '}', bib)
        else:
            self.assertNotIn('author = {', bib)
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('AU  - ')], names)
        import csv
        with next(folder.glob('*.csv')).open(encoding='utf-8', newline='') as stream:
            self.assertEqual(next(csv.DictReader(stream))['authors'], '; '.join(names))

    def arxiv(self, names, route='id', download=False):
        from xml.sax.saxutils import escape
        arxiv_id = '2511.12345v2'
        atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                f'<id>https://arxiv.org/abs/{arxiv_id}</id><title>{TITLE}</title>'
                '<published>2025-11-11T00:00:00Z</published><summary>Measured balances.</summary>'
                + ''.join('<author><name>' + escape(name) + '</name></author>' for name in names)
                + '</entry></feed>')
        args = ['--arxiv-id', arxiv_id] if route == 'id' else ['-q', 'study', '-n', '1']
        if route == 'api': args += ['--api']
        if download: args += ['--download']
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            return (response(url, content=article_pdf(arxiv_id), headers={'Content-Type': 'application/pdf'})
                    if '/pdf/' in url else response(url, text=atom))
        with patch.object(requests, 'get', side_effect=get):
            report, folder = self.cli(self.modules['arxiv_download'], args)
        return report, folder, calls

    def test_arxiv_atom_id_download_and_both_search_routes_preserve_people(self):
        names = ['Chen, Mei', 'Patel, Asha']
        for route in ('id', 'default', 'api'):
            with self.subTest(route=route):
                report, folder, calls = self.arxiv(names, route, download=route == 'id')
                self.assert_authors(report, folder, names)
                if route == 'id':
                    self.assertTrue(report['downloads'][0]['success'])
                    self.assertEqual(len(calls), 2)
                    sidecar = json.loads(next(folder.glob('*.pdf.json')).read_text(encoding='utf-8'))
                    self.assertEqual(sidecar['validation']['identity_status'], 'identity_verified')
                    self.assertTrue(sidecar['validation']['arxiv_match'])
                    self.assertEqual(sidecar['source_url'], 'https://arxiv.org/pdf/2511.12345v2')
        self.assertIn('Chen, Mei, Patel, Asha', self.stdout.getvalue())
        self.assertNotIn("['Chen", self.stdout.getvalue())

    def test_arxiv_atom_retains_cap_and_reports_missing_names(self):
        many = [f'Surname{i}, Given{i}' for i in range(7)]
        for route in ('id', 'default', 'api'):
            for names, expected in ((many, many[:5]), (['Chen, Mei', ' '], ['Chen, Mei']), ([], [])):
                with self.subTest(route=route, names=names):
                    report, folder, _ = self.arxiv(names, route)
                    self.assert_authors(report, folder, expected, complete=False)
        self.assertIn(' et al.', self.stdout.getvalue())

    def test_arxiv_scrapling_person_links_preserve_boundaries_and_cap(self):
        cases = [(['Chen, Mei', 'Patel, Asha'], ['Chen, Mei', 'Patel, Asha'], True),
                 ([f'Surname{i}, Given{i}' for i in range(7)], [f'Surname{i}, Given{i}' for i in range(5)], False),
                 (['Chen, Mei', ' '], ['Chen, Mei'], False)]
        for names, expected, complete in cases:
            with self.subTest(names=names):
                html = ('<li class="arxiv-result"><p class="title">' + TITLE + '</p>'
                        '<a href="https://arxiv.org/abs/2511.12345v2">arXiv</a><p class="authors">Authors: '
                        + ', '.join('<a>' + name + '</a>' for name in names) + '</p></li>')
                with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
                    report, folder = self.cli(self.modules['arxiv_download'], ['-q', 'study', '--scrapling'])
                self.assert_authors(report, folder, expected, complete=complete)

    def test_arxiv_scrapling_text_fallback_and_empty_authors_remain_compatible(self):
        for text, names, complete in (('Alice Chen, Bob Patel', ['Alice Chen', 'Bob Patel'], True),
                                      ('Alice Chen et al.', ['Alice Chen'], False), ('', [], False)):
            with self.subTest(text=text):
                html = ('<li class="arxiv-result"><p class="title">' + TITLE + '</p>'
                        '<a href="https://arxiv.org/abs/2511.12345v2">arXiv</a><p class="authors">' + text + '</p></li>')
                with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
                    report, folder = self.cli(self.modules['arxiv_download'], ['-q', 'study', '--scrapling'])
                self.assert_authors(report, folder, names, complete=complete)

    def core(self, names, doi=False):
        payload = {'totalHits': 1, 'results': [{'id': 123, 'title': TITLE, 'doi': DOI, 'authors': [{'name': n} for n in names]}]}
        with patch.object(requests, 'get', side_effect=lambda url, **kw: response(url, payload)):
            return self.cli(self.modules['core_search'], ['--doi', DOI] if doi else ['-q', 'study', '-n', '1'])

    def test_core_query_preserves_comma_author_boundaries_in_all_exports(self):
        report, folder = self.core(NAMES)
        self.assert_authors(report, folder, NAMES)

    def test_core_doi_preserves_comma_author_boundaries_in_all_exports(self):
        report, folder = self.core(NAMES, doi=True)
        self.assert_authors(report, folder, NAMES)

    def test_core_missing_name_does_not_claim_complete_authors(self):
        report, folder = self.core(['Smith, Alice', ''])
        self.assert_authors(report, folder, ['Smith, Alice'], complete=False)

    def test_core_existing_five_author_limit_remains_explicitly_incomplete(self):
        names = [f'Surname{i}, Given{i}' for i in range(7)]
        report, folder = self.core(names)
        self.assert_authors(report, folder, names[:5], complete=False)
        self.assertIn(' et al.', self.stdout.getvalue())

    def test_core_embedded_json_keeps_person_boundaries(self):
        html = '<script id="__NEXT_DATA__">' + json.dumps({'results':[{'id':123, 'title':TITLE, 'authors':[{'name':n} for n in NAMES]}]}) + '</script>'
        with patch.object(StealthyFetcher, 'fetch', return_value=Selector(html)):
            report, folder = self.cli(self.modules['core_search'], ['-q','study','-n','1','--scrapling'])
        self.assert_authors(report, folder, NAMES)

    def ieee(self, names, route='api'):
        author_key = 'full_name' if route=='api' else 'preferredName'
        authors = [{author_key:n} for n in names]
        record = ({'title':TITLE, 'article_number':'123', 'authors':{'authors':authors}, 'doi':DOI} if route=='api'
                  else {'articleTitle':TITLE, 'articleNumber':'123', 'authors':authors, 'doi':DOI})
        payload = {'total_records':1,'articles':[record]} if route=='api' else {'totalRecords':1,'records':[record]}
        args = ['--doi', DOI] if route=='doi' else ['-q','study','-n','1']
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(requests,'get',side_effect=lambda url,**kw: response(url,payload)))
            stack.enter_context(patch.object(requests,'post',side_effect=lambda url,**kw: response(url,payload)))
            if route=='open': stack.enter_context(patch.object(self.modules['ieee_search'],'IEEE_API_KEY',''))
            if route=='embedded':
                stack.enter_context(patch.object(StealthyFetcher,'fetch',return_value=Selector('<script>var results='+json.dumps(payload)+';</script>')))
                args += ['--scrapling']
            return self.cli(self.modules['ieee_search'], args)

    def test_ieee_api_preserves_comma_author_boundaries_in_all_exports(self):
        report, folder = self.ieee(NAMES)
        self.assert_authors(report, folder, NAMES)

    def test_ieee_open_doi_and_embedded_routes_keep_boundaries(self):
        for route in ('open','doi','embedded'):
            with self.subTest(route=route):
                report, folder = self.ieee(NAMES,route)
                self.assert_authors(report,folder,NAMES)

    def test_ieee_missing_author_names_remain_incomplete(self):
        for route in ('api','open','doi','embedded'):
            with self.subTest(route=route):
                report, folder = self.ieee(['Smith, Alice',''],route)
                self.assert_authors(report,folder,['Smith, Alice'],complete=False)

    def test_ieee_empty_author_array_does_not_invent_person(self):
        report, folder = self.ieee([])
        self.assert_authors(report, folder, [], complete=False)

    def test_ieee_html_person_links_preserve_boundaries_and_truncation(self):
        names = NAMES + [f'Surname{i}, Given{i}' for i in range(5)]
        html = '<div class="List-results-items"><h2><a href="/document/123">'+TITLE+'</a></h2><p class="author">'+''.join('<a>'+n+'</a>' for n in names)+'</p></div>'
        with patch.object(StealthyFetcher,'fetch',return_value=Selector(html)):
            report, folder = self.cli(self.modules['ieee_search'],['-q','study','-n','1','--scrapling'])
        self.assert_authors(report,folder,names[:5],complete=False)

    def acl(self,names):
        def get(url,**kwargs):
            html = ('<span class="d-block"><strong><a href="/2024.acl-long.1/">'+TITLE+'</a></strong></span>' if '/events/' in url
                    else '<meta name="citation_title" content="'+TITLE+'">'+''.join(f'<a href="/people/{i}/">{name}</a>' for i,name in enumerate(names)))
            return response(url,text=html,headers={'Content-Type':'text/html'})
        with patch.object(requests,'get',side_effect=get):
            return self.cli(self.modules['acl_search'],['-q','study','-n','1','--venue','acl','--year','2024'])

    def test_acl_native_person_links_preserve_comma_boundaries_in_all_exports(self):
        report,folder=self.acl(NAMES)
        self.assert_authors(report,folder,NAMES)
        self.assertIn('Smith, Alice, Jones, Bob',self.stdout.getvalue())
        self.assertNotIn("['Smith",self.stdout.getvalue())

    def test_acl_missing_people_does_not_invent_authors(self):
        report,folder=self.acl([])
        self.assert_authors(report,folder,[],complete=False)

    def pubmed(self,author_xml,complete='Y'):
        xml = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>'+TITLE+'</ArticleTitle>'
               f'<AuthorList CompleteYN="{complete}">{author_xml}</AuthorList></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')
        def get(url,**kwargs):
            return response(url,text=xml) if 'efetch' in url else response(url,{'esearchresult':{'count':'1','idlist':['123']}})
        with patch.object(requests,'get',side_effect=get):
            return self.cli(self.modules['pubmed_search'],['-q','study','-n','1'])

    def test_pubmed_initials_only_author_retains_source_initials_in_all_exports(self):
        report,folder=self.pubmed('<Author><LastName>Smith</LastName><Initials>AJ</Initials></Author><Author><CollectiveName>Signal Study Group</CollectiveName></Author>')
        self.assert_authors(report,folder,['AJ Smith','Signal Study Group'])

    def test_pubmed_fore_name_takes_precedence_over_initials(self):
        report,folder=self.pubmed('<Author><LastName>Smith</LastName><ForeName>Alice Jane</ForeName><Initials>AJ</Initials></Author>')
        self.assert_authors(report,folder,['Alice Jane Smith'])

    def test_pubmed_empty_fore_name_uses_initials_and_retains_incomplete_flag(self):
        report,folder=self.pubmed('<Author><LastName>Smith</LastName><ForeName> </ForeName><Initials>AJ</Initials></Author>',complete='N')
        self.assert_authors(report,folder,['AJ Smith'],complete=False)

    def test_pubmed_no_initials_does_not_invent_given_name(self):
        report,folder=self.pubmed('<Author><LastName>Smith</LastName></Author>')
        self.assert_authors(report,folder,['Smith'])

    def test_pubmed_no_authors_remains_empty(self):
        report,folder=self.pubmed('')
        self.assert_authors(report,folder,[],complete=False)

    def publisher(self,name,kind):
        self.C._RETRY_NOT_BEFORE.clear()
        calls,responses=[],[]
        pdf=article_pdf()
        class Session:
            headers={}
            def __init__(session, *args, **kwargs): pass
            def __enter__(session): return session
            def __exit__(session,*args): pass
            def get(session,url,**kwargs):
                warmup=('/article/' in url and not url.endswith('fulltext.pdf')) or ('/doi/full/' in url) or (url.endswith('/doi/'+DOI))
                if warmup:
                    result=response(url,text='<html>Article</html>')
                else:
                    calls.append(url)
                    if kind=='429': result=response(url,status=429,text='Later',headers={'Retry-After':'120'})
                    elif kind=='all403' or (len(calls)==1 and kind=='403'): result=response(url,status=403,text='Denied')
                    elif len(calls)==1 and kind=='bad_pdf': result=response(url,content=b'%PDF-1.7 invalid',headers={'Content-Type':'application/pdf'})
                    else: result=response(url,content=pdf,headers={'Content-Type':'application/pdf'})
                responses.append(result)
                return result
        metadata={'message':{'DOI':DOI,'title':[TITLE],'author':[{'given':'Alice','family':'Smith'}]}}
        with patch.object(cffi,'Session',Session),patch.object(requests,'get',side_effect=lambda url,**kw:response(url,metadata)):
            report,folder=self.cli(self.modules[name],['--doi',DOI,'--scrapling','--download'])
        self.assertTrue(all(r.close.called for r in responses),'All warm-up and candidate responses must close')
        return report,folder,calls

    def test_all_scrapling_publishers_continue_after_ordinary_403(self):
        for name in ('springer_search','tandf_search','wiley_search'):
            with self.subTest(provider=name):
                report,folder,calls=self.publisher(name,'403')
                self.assertEqual(report['exit_code'],0)
                self.assertEqual(len(calls),2)
                self.assertTrue(report['downloads'][0]['success'])
                sidecar=json.loads(next(folder.glob('*.pdf.json')).read_text(encoding='utf-8'))
                self.assertEqual(sidecar['validation']['structure'],'valid')
                self.assertEqual(sidecar['validation']['identity_status'],'identity_verified')
                self.assertEqual(sidecar['source_url'],calls[1])

    def test_all_scrapling_publishers_reject_invalid_pdf_then_continue(self):
        for name in ('springer_search','tandf_search','wiley_search'):
            with self.subTest(provider=name):
                report,folder,calls=self.publisher(name,'bad_pdf')
                self.assertEqual(report['exit_code'],0)
                self.assertEqual(len(calls),2)
                self.assertEqual(len(list(folder.glob('*.pdf'))),1)

    def test_all_scrapling_publishers_exhaust_denials_without_false_success(self):
        for name in ('springer_search','tandf_search','wiley_search'):
            with self.subTest(provider=name):
                report,folder,calls=self.publisher(name,'all403')
                self.assertEqual(report['exit_code'],3)
                self.assertEqual(len(calls),2 if name=='springer_search' else 3)
                self.assertFalse(report['downloads'][0]['success'])
                self.assertEqual(list(folder.glob('*.pdf')),[])

    def test_all_scrapling_publishers_respect_origin_retry_deadline(self):
        for name in ('springer_search','tandf_search','wiley_search'):
            with self.subTest(provider=name):
                report,folder,calls=self.publisher(name,'429')
                self.assertEqual(report['exit_code'],3)
                self.assertEqual(len(calls),1)
                self.assertTrue(report['deferred_retries'])
                self.assertEqual(list(folder.glob('*.pdf')),[])


if __name__=='__main__':
    unittest.main()
