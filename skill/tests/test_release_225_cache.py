"""Cross-title PDF cache discovery: real CLIs, workers and guarded raw HTTP."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
DOI = '10.5555/chemeng.2026.001'
TITLE = 'Heat integration of multicomponent distillation systems'
CORRECTED = TITLE + ' (corrected metadata)'
PDF_URL = 'https://pdf.fixture.invalid/published.pdf'
# Exact 2.2.4 independent forward fixture. Verify its digest before every use.
FROZEN_SHA = 'a58c88b171fa599feb512bfa1f93ca030d559e60f1a77d0500dda7187d73a7d2'
FROZEN_PDF = 'JVBERi0xLjQKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA2MTIgNzkyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVudHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUxIC9CYXNlRm9udCAvSGVsdmV0aWNhID4+CmVuZG9iago1IDAgb2JqCjw8IC9MZW5ndGggMzM5ID4+CnN0cmVhbQpCVCAvRjEgMTIgVGYgNTAgNzYwIFRkCihIZWF0IGludGVncmF0aW9uIG9mIG11bHRpY29tcG9uZW50IGRpc3RpbGxhdGlvbiBzeXN0ZW1zKSBUagowIC0yMCBUZAooQW5hIE1hcmlhIEdhcmNpYSBMb3BleiBhbmQgY29sbGFib3JhdG9ycykgVGoKMCAtMjAgVGQKKERPSTogMTAuNTU1NS9jaGVtZW5nLjIwMjYuMDAxKSBUagowIC0yMCBUZAooQWJzdHJhY3QpIFRqCjAgLTIwIFRkCihIZWF0IGludGVncmF0aW9uIHJlZHVjZXMgcmVib2lsZXIgZW5lcmd5IGRlbWFuZC4pIFRqCjAgLTIwIFRkCihUaGlzIHN5bnRoZXRpYyBhcnRpY2xlIGNvbnRhaW5zIG5vIHNjaWVudGlmaWMgcmVzdWx0LikgVGoKRVQKZW5kc3RyZWFtCmVuZG9iagp4cmVmCjAgNgowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwMTUgMDAwMDAgbiAKMDAwMDAwMDA2NCAwMDAwMCBuIAowMDAwMDAwMTIxIDAwMDAwIG4gCjAwMDAwMDAyNDcgMDAwMDAgbiAKMDAwMDAwMDMxNyAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDYgL1Jvb3QgMSAwIFIgPj4Kc3RhcnR4cmVmCjcwNwolJUVPRgo='

STARTUP = r'''
import io, json, os, socket, sys
from pathlib import Path
root = Path(os.environ['IPSE_CACHE225_ROOT']).resolve()
os.environ['HOME'] = os.environ['USERPROFILE'] = str(root / 'home')
sys.dont_write_bytecode = True
def deny(*args, **kwargs):
    raise AssertionError('Cache fixture forbids external network')
for name in ('connect', 'connect_ex', 'sendto'):
    setattr(socket.socket, name, deny)
for name in ('create_connection', 'getaddrinfo', 'gethostbyname', 'gethostbyname_ex'):
    setattr(socket, name, deny)
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = Path(os.fsdecode(args[0]))
        if p.name == '.env' and not p.resolve().is_relative_to(root):
            raise AssertionError('Cache fixture forbids real private configuration access')
sys.addaudithook(guard)
sys.path.insert(0, os.environ['IPSE_CACHE225_SCRIPTS'])
import env_loader
for key in env_loader.CONFIG_KEYS:
    os.environ.pop(key, None)
import requests
spec = json.loads((root / 'case.json').read_text(encoding='utf-8'))
class Body(io.BytesIO):
    def stream(self, amt, decode_content=True):
        while chunk := self.read(amt):
            yield chunk
    def release_conn(self):
        pass
def send(adapter, request, **kwargs):
    from urllib.parse import urlsplit
    host = urlsplit(request.url).hostname
    status, content_type = 200, 'application/json'
    if host == 'eutils.ncbi.nlm.nih.gov':
        from xml.sax.saxutils import escape
        title = escape(spec['metadata']['title'])
        doi = '' if spec.get('pubmed_no_doi') else '<ArticleId IdType="doi">10.5555/chemeng.2026.001</ArticleId>'
        data = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article>'
                '<ArticleTitle>'+title+'</ArticleTitle><AuthorList CompleteYN="Y"><Author>'
                '<ForeName>Ana Maria</ForeName><LastName>Garcia Lopez</LastName></Author></AuthorList>'
                '<Journal><Title>Synthetic Chemistry</Title><JournalIssue><PubDate><Year>2026</Year>'
                '</PubDate></JournalIssue></Journal></Article></MedlineCitation><PubmedData>'
                '<ArticleIdList><ArticleId IdType="pmc">PMC123</ArticleId>'+doi+
                '</ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>').encode()
        content_type = 'application/xml'
    elif host == 'pmc-oa-opendata.s3.amazonaws.com':
        if spec.get('pmc_status', 200) != 200:
            status, data = spec['pmc_status'], b'Denied'
        elif '/metadata/' in request.url:
            data = json.dumps({'pmcid':'PMC123','doi':'10.5555/chemeng.2026.001','version':'1',
                'is_pmc_openaccess':True,'is_manuscript':False,'license_code':'cc-by',
                'pdf_url':'s3://pmc-oa-opendata/PMC123.1/article.pdf'}).encode()
        elif '/PMC123.1/article.pdf' in request.url:
            data,content_type=(root/'fixture.pdf').read_bytes(),'application/pdf'
        else:
            data = b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>PMC123.1/</Prefix></CommonPrefixes></ListBucketResult>'
            content_type = 'application/xml'
    elif host == 'api.unpaywall.org':
        data = json.dumps(spec['metadata']).encode()
    elif host == 'pdf.fixture.invalid':
        status, content_type = spec.get('pdf_status', 200), 'application/pdf'
        data = (root / 'fixture.pdf').read_bytes() if status == 200 else b'Denied'
    elif host == 'pmc.ncbi.nlm.nih.gov':
        data = b'{"records": []}'
    else:
        raise AssertionError('Unexpected fixture URL: ' + request.url)
    with (root / os.environ['IPSE_CACHE225_TRACE']).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'url': request.url, 'status': status}) + '\n')
    reply = requests.Response()
    reply.status_code = status
    reply.url = request.url
    reply.request = request
    reply.headers = {'Content-Type': content_type}
    reply.raw = Body(data)
    return reply
requests.adapters.HTTPAdapter.send = send
'''


def probe(root, spec):
    """Only invoked in the guarded subprocess; no toolkit imports at collection."""
    import io
    from unittest.mock import patch
    import research_common as C
    import research_cli as CLI
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    output = root / 'direct'
    output.mkdir(exist_ok=True)
    payload = (root / 'fixture.pdf').read_bytes()
    identity = 'doi:' + DOI
    C.SETTINGS.update(version_policy='any', max_bytes=100 * 1024 * 1024)
    def reserve(title, key=identity):
        return C.pdf_path(output, title, key)
    def seed(path, key=identity, version='published', data=payload):
        C.save_pdf(data, path, PDF_URL, key, provenance={'publication_version': version})
        return path.with_suffix('.pdf.json')
    def hashes(paths):
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}
    mode = spec['mode']
    paths = [reserve(title) for title in ('A old title', 'B old title', CORRECTED)]
    first, second, current = paths
    if mode == 'current_priority':
        seed(first); seed(current)
        before = hashes([first, current, first.with_suffix('.pdf.json'), current.with_suffix('.pdf.json')])
        chosen = reserve(CORRECTED)
        return {'chosen_current': chosen == current, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'bad_then_good':
        seed(first); seed(second)
        first.write_bytes(b'not a PDF')
        before = hashes([first, second, first.with_suffix('.pdf.json'), second.with_suffix('.pdf.json')])
        chosen = reserve(CORRECTED)
        return {'chosen_good': chosen == second, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'bad_current_good_old':
        seed(first); seed(current)
        current.write_bytes(b'not a PDF')
        before = hashes([first, current, current.with_suffix('.pdf.json')])
        return {'chosen_old': reserve(CORRECTED) == first, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'policy':
        seed(first, version='accepted'); seed(second, version='published')
        C.SETTINGS['version_policy'] = 'published'
        selected = reserve(CORRECTED)
        second.unlink(); second.with_suffix('.pdf.json').unlink()
        missed = reserve(CORRECTED)
        return {'published_chosen': selected == second, 'accepted_rejected': missed == current}
    if mode == 'malformed':
        side = seed(first)
        record = json.loads(side.read_text(encoding='utf-8'))
        change = spec['change']
        if change == 'revision': record['validation_version'] = 'article-evidence-v4'
        elif change == 'identity': record['identity_sha256'] = '0' * 64
        elif change == 'requested_id': record['requested_id'] = 'doi:10.5555/other'
        elif change == 'artifact': record['artifact'] = '../outside.pdf'
        elif change == 'sha': record['sha256'] = '0' * 64
        elif change == 'expected': record['expected'] = []
        elif change == 'json': record = []
        side.write_text(json.dumps(record), encoding='utf-8')
        before = hashes([first, side])
        with patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
            chosen = reserve(CORRECTED)
        return {'miss': chosen == current, 'unchanged': before == hashes(map(Path, before)),
                'worker_calls': validate.call_count}
    if mode == 'current_metadata_conflict':
        side = seed(first)
        before = hashes([first, side])
        token = C._ARTICLE_CONTEXT.set({'doi': '10.5555/other', 'title': CORRECTED})
        try: chosen = reserve(CORRECTED)
        finally: C._ARTICLE_CONTEXT.reset(token)
        return {'miss': chosen == current, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'identity_isolation':
        seed(first)
        other = reserve('A old title', 'doi:10.5555/different')
        return {'miss': other != first, 'other_exists': other.exists()}
    if mode == 'orphans':
        side = seed(first)
        if spec['missing'] == 'pdf': first.unlink()
        else: side.unlink()
        before = hashes([first, side])
        return {'miss': reserve(CORRECTED) == current, 'unchanged': before == hashes(map(Path, before))}
    if mode in ('symlink', 'outside'):
        side = seed(first)
        before = hashes([first, side])
        target = first if spec.get('target') == 'pdf' else side
        native = False
        if mode == 'symlink':
            external = root / 'external' / target.name
            external.parent.mkdir(exist_ok=True)
            saved = target.read_bytes(); external.write_bytes(saved); target.unlink()
            try:
                target.symlink_to(external)
                native = True
            except OSError:
                target.write_bytes(saved)
            if native:
                with patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
                    chosen = reserve(CORRECTED)
                    direct_hit = C.cached_pdf(first)
            else:
                real = Path.is_symlink
                with patch.object(Path, 'is_symlink', lambda p: p == target or real(p)), patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
                    chosen = reserve(CORRECTED)
                    direct_hit = C.cached_pdf(first)
        else:
            real = Path.resolve
            with patch.object(Path, 'resolve', lambda p, *a, **kw: root / 'outside' / p.name if p == target else real(p, *a, **kw)), patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
                chosen = reserve(CORRECTED)
        result = {'miss': chosen == current, 'worker_calls': validate.call_count,
                  'unchanged': before == hashes(map(Path, before))}
        if mode == 'symlink':
            result.update(native_symlink=native, direct_cache_rejected=not direct_hit)
        return result
    if mode == 'no_duplicate_artifacts':
        side = seed(first)
        before = hashes([first, side])
        token = C._DOWNLOAD_ARTIFACTS.set([])
        try:
            chosen = reserve(CORRECTED)
            discovered = list(C._DOWNLOAD_ARTIFACTS.get())
            hit = C.cached_pdf(chosen)
            artifacts = list(C._DOWNLOAD_ARTIFACTS.get())
        finally: C._DOWNLOAD_ARTIFACTS.reset(token)
        return {'chosen_old': chosen == first, 'discovery_artifacts': discovered,
                'hit': hit, 'artifacts': artifacts, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'unrelated':
        seed(first)
        with patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
            selected = reserve(CORRECTED, 'doi:10.5555/unrelated')
        return {'miss': selected != first, 'worker_calls': validate.call_count}
    if mode == 'unchanged_cost':
        seed(first)
        with patch.object(C, 'validate_pdf_file', wraps=C.validate_pdf_file) as validate:
            selected = reserve('A old title')
            lookup_calls = validate.call_count
            hit = C.cached_pdf(selected)
        return {'same': selected == first, 'hit': hit, 'lookup_calls': lookup_calls, 'total_calls': validate.call_count}
    if mode == 'byte_budget':
        side = seed(first);before = hashes([first, side])
        C.SETTINGS['max_bytes'] = len(payload) - 1
        return {'miss': reserve(CORRECTED) == current, 'unchanged': before == hashes(map(Path, before))}
    if mode == 'url_identity':
        url='https://repository.fixture.invalid/papers/42'
        original=reserve('Old URL article',url);seed(original,url)
        return {'same_reused':reserve('Changed URL article',url)==original,
                'other_isolated':reserve('Old URL article',url+'0')!=original}
    if mode == 'arxiv':
        writer = PdfWriter(); page = writer.add_blank_page(width=612,height=792)
        font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
        stream = DecodedStreamObject(); stream.set_data(b'BT /F1 12 Tf 30 760 Td (arXiv: 1706.03762v7) Tj 0 -20 Td (Attention Is All You Need) Tj ET')
        page[NameObject('/Contents')] = stream
        out = io.BytesIO();writer.write(out)
        original = reserve('Attention Is All You Need', 'arxiv:1706.03762v7')
        seed(original, 'arxiv:1706.03762v7', 'preprint', out.getvalue())
        C.SETTINGS['version_policy'] = 'preprint'
        same = reserve('Attention Is All You Need corrected', 'arxiv:1706.03762v7')
        other = reserve('Attention Is All You Need corrected', 'arxiv:1706.03762v8')
        return {'same_reused': same == original, 'revision_isolated': other != original and not other.exists()}
    if mode == 'pmc_alias_negative':
        lookup=spec.get('lookup','pmid:123')
        first=reserve('A old title',lookup);current=reserve(CORRECTED,lookup)
        C.save_pdf(payload,first,PDF_URL,spec.get('stored',DOI),provenance={
            'publication_version':'published','source':'NLM PMC Article Datasets','pmcid':'PMC123'})
        side=first.with_suffix('.pdf.json');record=json.loads(side.read_text())
        change=spec['change']
        current_metadata={'title':CORRECTED,'doi':DOI,'pmid':'123','pmc_id':'PMC123'}
        if change=='source':record['provenance']['source']='Other provider'
        elif change=='identity':record['expected']['identity']='pmid:999'
        elif change=='identity_shape':record['expected']['identity']=[]
        elif change=='requested':
            record['requested_id']='10.5555/other';record['identity_sha256']=hashlib.sha256(b'10.5555/other').hexdigest()
        elif change=='hash':record['identity_sha256']='0'*64
        elif change=='old_doi':record['expected']['doi']='10.5555/other'
        elif change=='old_pmc':record['expected']['pmc_id']='PMC999'
        elif change=='old_pmc_shape':record['expected']['pmc_id']={}
        elif change=='pmc_shape':record['provenance']['pmcid']=[]
        elif change=='pmc_invalid':record['provenance']['pmcid']='not-pmc'
        elif change=='current_doi':current_metadata['doi']='10.5555/other'
        elif change=='current_doi_shape':current_metadata['doi']=[]
        elif change=='current_pmc':current_metadata['pmc_id']='PMC999'
        elif change=='current_pmc_shape':current_metadata['pmc_id']={}
        elif change=='current_pmid':
            record['expected']['pmid']='123';current_metadata['pmid']='999'
        elif change=='opaque':
            record['requested_id']='opaque:123';record['identity_sha256']=hashlib.sha256(b'opaque:123').hexdigest()
        elif change!='doi_path_pmc':raise AssertionError(change)
        side.write_text(json.dumps(record),encoding='utf-8');before=hashes([first,side])
        token=C._ARTICLE_CONTEXT.set(current_metadata)
        try:
            with patch.object(C,'validate_pdf_file',wraps=C.validate_pdf_file) as validate:
                selected=reserve(CORRECTED,lookup)
        finally:C._ARTICLE_CONTEXT.reset(token)
        return {'miss':selected==current,'unchanged':before==hashes(map(Path,before)),'worker_calls':validate.call_count}
    raise AssertionError('Unknown scenario')


class Cache225(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / 'output'
        self.output.mkdir()
        self.payload = base64.b64decode(FROZEN_PDF)
        self.assertEqual(hashlib.sha256(self.payload).hexdigest(), FROZEN_SHA)
        (self.root/'fixture.pdf').write_bytes(self.payload)
        (self.root/'sitecustomize.py').write_text(STARTUP,encoding='utf-8')
        config = self.root/'home/AppData/Local/ipse-paper-research/.env'
        config.parent.mkdir(parents=True)
        config.write_text('UNPAYWALL_EMAIL=cache225@example.invalid\n',encoding='utf-8')
        self.environment = dict(os.environ,HOME=str(self.root/'home'),USERPROFILE=str(self.root/'home'),
            PYTHONPATH=str(self.root),PYTHONDONTWRITEBYTECODE='1',IPSE_ORIGIN_COOLDOWNS='{}',
            IPSE_CACHE225_ROOT=str(self.root),IPSE_CACHE225_SCRIPTS=str(SCRIPTS),IPSE_CACHE225_TRACE='http.jsonl')
        self.counter = 0

    def metadata(self,title=TITLE):
        loc={'url_for_pdf':PDF_URL,'host_type':'publisher','version':'publishedVersion','license':'cc-by'}
        return {'doi':DOI,'title':title,'year':2026,'journal_name':'Synthetic Chemistry',
            'is_oa':True,'oa_status':'gold','oa_locations':[loc],'best_oa_location':loc,
            'z_authors':[{'given':'Ana María','family':'García López'}]}

    def execute(self,spec,command):
        self.counter += 1
        (self.root/'case.json').write_text(json.dumps({'metadata':self.metadata(),**spec}),encoding='utf-8')
        trace=f'http-{self.counter}.jsonl'
        env=dict(self.environment,IPSE_CACHE225_TRACE=trace)
        result=subprocess.run([sys.executable,'-B','-X','utf8',*command],cwd=self.root,env=env,
            capture_output=True,text=True,encoding='utf-8',timeout=90)
        ledger=[json.loads(line) for line in (self.root/trace).read_text().splitlines()] if (self.root/trace).exists() else []
        return result,ledger

    def cli(self,title=TITLE,status=200,policy='published'):
        manifest=self.root/f'run-{self.counter+1}.json'
        result,ledger=self.execute({'metadata':self.metadata(title),'pdf_status':status},[
            str(SCRIPTS/'unpaywall.py'),'--doi',DOI,'--download','--version-policy',policy,
            '--output-dir',str(self.output),'--manifest',str(manifest),'--export','json','jsonl','csv','bibtex','ris'])
        self.assertTrue(manifest.exists(),result.stdout+result.stderr)
        return result,json.loads(manifest.read_text(encoding='utf-8')),ledger

    def pubmed_cli(self,title=TITLE,no_doi=False,pmc_status=200):
        manifest=self.root/f'run-{self.counter+1}.json'
        result,ledger=self.execute({'metadata':self.metadata(title),'pubmed_no_doi':no_doi,'pmc_status':pmc_status},[
            str(SCRIPTS/'pubmed_search.py'),'--pmid','123','--download','--version-policy','published',
            '--output-dir',str(self.output),'--manifest',str(manifest),'--export','json','jsonl','csv','bibtex','ris'])
        self.assertTrue(manifest.exists(),result.stdout+result.stderr)
        return result,json.loads(manifest.read_text(encoding='utf-8')),ledger

    def direct(self,mode,**kwargs):
        result,ledger=self.execute(dict(mode=mode,**kwargs),[str(Path(__file__).resolve()),'--probe',str(self.root)])
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(ledger,[])
        return json.loads(result.stdout)

    def test_true_cli_corrected_title_reuses_original_frozen_pdf_without_http(self):
        first,one,_=self.cli()
        self.assertEqual(first.returncode,0,first.stdout+first.stderr)
        artifact=one['downloads'][0]['artifacts'][0]
        pdf=Path(artifact['artifact']);side=pdf.with_suffix('.pdf.json')
        before=(pdf.read_bytes(),side.read_bytes())
        for title in (CORRECTED,TITLE,CORRECTED+' again'):
            result,run,ledger=self.cli(title,403)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(any('pdf.fixture.invalid' in row['url'] for row in ledger))
            self.assertEqual(len(run['downloads']),1)
            artifacts=run['downloads'][0]['artifacts']
            self.assertEqual(len(artifacts),1)
            self.assertEqual(artifacts[0]['artifact'],str(pdf))
            self.assertEqual(artifacts[0]['sha256'],FROZEN_SHA)
            self.assertTrue(artifacts[0]['cache_hit'])
            self.assertEqual(artifacts[0]['validation']['identity_status'],
                             'identity_verified' if title == TITLE else 'needs_review')
            self.assertTrue(artifacts[0]['validation']['doi_match'])
            self.assertEqual(artifacts[0]['validation']['title_match'], title == TITLE)
            self.assertEqual(run['records'][0]['title'],title)
            self.assertEqual(before,(pdf.read_bytes(),side.read_bytes()))
            for suffix in ('json','jsonl','csv','bib','ris'):
                filename=self.output/f"catalog-{run['run_id']}.{suffix}"
                self.assertIn(title,filename.read_text(encoding='utf-8'))
        self.assertEqual(len(list(self.output.glob('*.pdf'))),1)

    def test_true_cli_legacy_evidence_is_judged_again_without_fetch(self):
        # 2.2.8: evidence of an earlier revision no longer forces a new download
        # (which a 403 here would refuse); the unchanged PDF is judged again.
        first,one,_=self.cli();self.assertEqual(first.returncode,0)
        pdf=Path(one['downloads'][0]['artifacts'][0]['artifact']);side=pdf.with_suffix('.pdf.json')
        record=json.loads(side.read_text());record['validation_version']='article-evidence-v4'
        side.write_text(json.dumps(record),encoding='utf-8');before=pdf.read_bytes()
        result,run,ledger=self.cli(CORRECTED,403)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertFalse(any('pdf.fixture.invalid' in row['url'] for row in ledger))
        self.assertTrue(run['downloads'][0]['success'])
        self.assertTrue(run['downloads'][0]['artifacts'][0]['cache_hit'])
        self.assertEqual(before,pdf.read_bytes())
        stored=json.loads(side.read_text(encoding='utf-8'))
        self.assertEqual(stored['earlier_validation_version'],'article-evidence-v4')
        self.assertNotEqual(stored['validation_version'],'article-evidence-v4')

    def test_valid_current_filename_wins_over_older_names(self):
        self.assertEqual(self.direct('current_priority'),{'chosen_current':True,'unchanged':True})
    def test_bad_first_candidate_does_not_hide_later_good_candidate(self):
        self.assertEqual(self.direct('bad_then_good'),{'chosen_good':True,'unchanged':True})
    def test_bad_current_filename_can_reuse_good_older_name(self):
        self.assertEqual(self.direct('bad_current_good_old'),{'chosen_old':True,'unchanged':True})
    def test_exact_policy_filters_all_candidates(self):
        self.assertEqual(self.direct('policy'),{'published_chosen':True,'accepted_rejected':True})
    def test_invalid_sidecars_fail_without_historical_mutation(self):
        for change in ('revision','identity','requested_id','artifact','sha','expected','json'):
            with self.subTest(change=change):
                try:
                    result=self.direct('malformed',change=change)
                    if change=='revision':
                        # 2.2.8: an earlier revision is judged again, never trusted; a check writes nothing.
                        self.assertFalse(result['miss']);self.assertTrue(result['unchanged'])
                        self.assertGreater(result['worker_calls'],0)
                        continue
                    self.assertTrue(result['miss']);self.assertTrue(result['unchanged'])
                    if change!='sha':self.assertEqual(result['worker_calls'],0)
                finally:
                    # Every direct invocation starts with the same names but must seed fresh bytes.
                    for p in (self.root/'direct').iterdir():p.unlink()
    def test_current_metadata_conflict_cannot_select_historical_success(self):
        self.assertEqual(self.direct('current_metadata_conflict'),{'miss':True,'unchanged':True})
    def test_equal_title_different_doi_stays_separate(self):
        self.assertEqual(self.direct('identity_isolation'),{'miss':True,'other_exists':False})
    def test_orphan_pdf_or_sidecar_is_not_a_cache_hit(self):
        for missing in ('pdf','sidecar'):
            with self.subTest(missing=missing):
                self.assertEqual(self.direct('orphans',missing=missing),{'miss':True,'unchanged':True})
                for p in (self.root/'direct').iterdir():p.unlink()
    def test_symlink_pdf_and_sidecar_are_rejected_before_worker(self):
        for target in ('pdf','sidecar'):
            with self.subTest(target=target):
                result=self.direct('symlink',target=target)
                self.assertTrue(result['miss'] and result['unchanged'] and result['direct_cache_rejected'])
                self.assertEqual(result['worker_calls'],0)
                for p in (self.root/'direct').iterdir():p.unlink()
    def test_resolved_outside_pdf_and_sidecar_are_rejected_before_worker(self):
        for target in ('pdf','sidecar'):
            with self.subTest(target=target):
                self.assertEqual(self.direct('outside',target=target),{'miss':True,'worker_calls':0,'unchanged':True})
                for p in (self.root/'direct').iterdir():p.unlink()
    def test_discovery_has_no_artifact_side_effect_and_actual_hit_records_once(self):
        result=self.direct('no_duplicate_artifacts')
        self.assertTrue(result['chosen_old'] and result['hit'] and result['unchanged'])
        self.assertEqual(result['discovery_artifacts'],[])
        self.assertEqual(len(result['artifacts']),1)
        self.assertTrue(result['artifacts'][0]['cache_hit'])
    def test_unrelated_identifier_does_not_start_pdf_worker(self):
        self.assertEqual(self.direct('unrelated'),{'miss':True,'worker_calls':0})
    def test_unchanged_only_filename_keeps_lookup_without_extra_validation(self):
        self.assertEqual(self.direct('unchanged_cost'),{'same':True,'hit':True,'lookup_calls':0,'total_calls':1})
    def test_cross_title_candidates_obey_current_byte_budget(self):
        self.assertEqual(self.direct('byte_budget'),{'miss':True,'unchanged':True})
    def test_exact_source_url_identity_reuses_without_title_matching(self):
        self.assertEqual(self.direct('url_identity'),{'same_reused':True,'other_isolated':True})
    def test_pinned_arxiv_revision_is_preserved_across_titles(self):
        self.assertEqual(self.direct('arxiv'),{'same_reused':True,'revision_isolated':True})
    def test_true_pubmed_cli_reuses_pmc_doi_and_pmcid_aliases(self):
        for no_doi in (False,True):
            with self.subTest(no_doi=no_doi):
                self.output=self.root/('pubmed-pmcid' if no_doi else 'pubmed-doi');self.output.mkdir()
                first,one,_=self.pubmed_cli(no_doi=no_doi)
                self.assertEqual(first.returncode,0,first.stdout+first.stderr)
                pdf=Path(one['downloads'][0]['artifacts'][0]['artifact']);side=pdf.with_suffix('.pdf.json')
                before=(pdf.read_bytes(),side.read_bytes())
                self.assertEqual(json.loads(before[1])['requested_id'],'PMC123' if no_doi else DOI)
                # When the first lookup lacks DOI, also verify later DOI enrichment.
                for later_no_doi in ([True,False] if no_doi else [False]):
                    result,run,ledger=self.pubmed_cli(CORRECTED,no_doi=later_no_doi,pmc_status=403)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertFalse(any('s3.amazonaws.com' in row['url'] for row in ledger))
                    self.assertEqual(len(run['downloads'][0]['artifacts']),1)
                    artifact=run['downloads'][0]['artifacts'][0]
                    self.assertEqual(artifact['artifact'],str(pdf));self.assertTrue(artifact['cache_hit'])
                    self.assertEqual(before,(pdf.read_bytes(),side.read_bytes()))
                    self.assertEqual(run['records'][0]['title'],CORRECTED)
    def test_true_cli_oa_fallback_pmc_alias_reuses_without_new_pdf_requests(self):
        metadata=self.metadata()
        metadata['oa_locations'].append({'url_for_landing_page':'https://pmc.ncbi.nlm.nih.gov/articles/PMC123/',
            'url_for_pdf':None,'host_type':'repository','version':'publishedVersion'})
        def run(title):
            metadata['title']=title;manifest=self.root/f'run-{self.counter+1}.json'
            result,ledger=self.execute({'metadata':metadata,'pdf_status':403},[
                str(SCRIPTS/'unpaywall.py'),'--doi',DOI,'--download','--version-policy','published',
                '--output-dir',str(self.output),'--manifest',str(manifest),'--export','json','jsonl','csv','bibtex','ris'])
            return result,json.loads(manifest.read_text()),ledger
        first,one,ledger=run(TITLE);self.assertEqual(first.returncode,0,first.stdout+first.stderr)
        pdf=Path(one['downloads'][0]['artifacts'][0]['artifact']);side=pdf.with_suffix('.pdf.json')
        before=(pdf.read_bytes(),side.read_bytes());self.assertEqual(json.loads(before[1])['requested_id'],DOI)
        second,two,ledger=run(CORRECTED);self.assertEqual(second.returncode,0,second.stdout+second.stderr)
        self.assertFalse(any('pdf.fixture.invalid' in row['url'] or 's3.amazonaws.com' in row['url'] for row in ledger))
        self.assertEqual(len(two['downloads'][0]['artifacts']),1)
        self.assertTrue(two['downloads'][0]['artifacts'][0]['cache_hit'])
        self.assertEqual(two['downloads'][0]['artifacts'][0]['artifact'],str(pdf))
        self.assertEqual(before,(pdf.read_bytes(),side.read_bytes()))
    def test_pmc_alias_requires_full_historical_binding_and_valid_shapes(self):
        for change in ('source','identity','identity_shape','requested','hash','old_doi','old_pmc',
                       'old_pmc_shape','pmc_shape','pmc_invalid','opaque'):
            with self.subTest(change=change):
                self.assertEqual(self.direct('pmc_alias_negative',change=change),{'miss':True,'unchanged':True,'worker_calls':0})
                for p in (self.root/'direct').iterdir():p.unlink()
    def test_pmc_alias_rejects_current_identifier_conflicts_and_shapes(self):
        for change in ('current_doi','current_doi_shape','current_pmc','current_pmc_shape','current_pmid'):
            with self.subTest(change=change):
                self.assertEqual(self.direct('pmc_alias_negative',change=change),{'miss':True,'unchanged':True,'worker_calls':0})
                for p in (self.root/'direct').iterdir():p.unlink()
    def test_doi_path_cannot_adopt_a_pmcid_without_doi_binding(self):
        self.assertEqual(self.direct('pmc_alias_negative',change='doi_path_pmc',lookup='doi:'+DOI,stored='PMC123'),
                         {'miss':True,'unchanged':True,'worker_calls':0})


if __name__=='__main__':
    if sys.argv[1:2]==['--probe']:
        root=Path(sys.argv[2])
        print(json.dumps(probe(root,json.loads((root/'case.json').read_text(encoding='utf-8')))))
    else:
        unittest.main()
