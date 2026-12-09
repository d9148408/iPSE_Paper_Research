"""2.2.3 core regressions with real PDF workers/CLIs and offline transports."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import contextlib
import base64
import copy
import hashlib
import io
import json
import os
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import requests
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
import env_loader
import research_common as C
import research_cli as CLI


# Exact 754-byte forward-evaluation fixture, retained without a machine path.
FWD_HEADER_PDF = base64.b64decode(
    'JVBERi0xLjQKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA1OTUgODQyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVudHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUxIC9CYXNlRm9udCAvSGVsdmV0aWNhID4+CmVuZG9iago1IDAgb2JqCjw8IC9MZW5ndGggMjAzID4+CnN0cmVhbQpCVAovRjEgMTIgVGYKNDUgNzkwIFRkCihUaGVybWFsIFByb2Nlc3MgTGVhcm5pbmcgd2l0aCBIMikgVGoKMCAtMjMgVGQKKEFkYSBIYXJ0IGFuZCBCZW4gTGkpIFRqCjAgLTIzIFRkCihQcm9jZXNzIFNjaWVuY2UgfCBET0k6IDEwLjU1NTUvZm9yd2FyZC5mb3JlaWduKSBUagowIC0yMyBUZAooQSBkaWZmZXJlbnQgcHVibGlzaGVkIGFydGljbGUuKSBUagpFVAplbmRzdHJlYW0KZW5kb2JqCnhyZWYKMCA2CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDY0IDAwMDAwIG4gCjAwMDAwMDAxMjEgMDAwMDAgbiAKMDAwMDAwMDI0NyAwMDAwMCBuIAowMDAwMDAwMzE3IDAwMDAwIG4gCnRyYWlsZXIKPDwgL1NpemUgNiAvUm9vdCAxIDAgUiA+PgpzdGFydHhyZWYKNTcxCiUlRU9GCg==')


def text_pdf(*pages):
    """Tiny PDF with explicit Unicode mapping; exercises real extraction."""
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        chars = list(dict.fromkeys(text.replace('\n', '')))
        codes = {char: index + 1 for index, char in enumerate(chars)}
        cmap = DecodedStreamObject()
        mappings = '\n'.join(f'<{code:04x}> <{char.encode("utf-16-be").hex()}>' for char, code in codes.items())
        cmap.set_data(('/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n'
            '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n'
            '/CMapName /Fixture def /CMapType 2 def\n'
            '1 begincodespacerange <0000> <ffff> endcodespacerange\n'
            f'{len(codes)} beginbfchar\n{mappings}\nendbfchar\n'
            'endcmap CMapName currentdict /CMap defineresource pop end end').encode())
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type0'), NameObject('/BaseFont'): NameObject('/Fixture'),
            NameObject('/Encoding'): NameObject('/Identity-H'), NameObject('/ToUnicode'): cmap})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        stream = DecodedStreamObject()
        lines = ['<' + ''.join(f'{codes[c]:04x}' for c in line) + '> Tj 0 -20 Td' for line in text.splitlines()]
        stream.set_data(('BT /F1 12 Tf 40 740 Td ' + ' '.join(lines) + ' ET').encode())
        page[NameObject('/Contents')] = stream
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


# The child has its own fake home/config and socket guards; neither the CLI nor
# PDF worker inherits test-process mocks. Only Session.send supplies HTTP data.
CHILD_STARTUP = r'''
import atexit, io, json, os, socket, sys
from pathlib import Path
root = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, SCRIPTS)
import env_loader
env_loader.ENV_FILE = root / 'fixture.settings'
for key in env_loader.CONFIG_KEYS:
    os.environ.pop(key, None)
def deny(*args, **kwargs):
    raise AssertionError('Offline fixture: network forbidden')
for name in ('connect', 'connect_ex', 'sendto'):
    setattr(socket.socket, name, deny)
for name in ('create_connection', 'getaddrinfo', 'gethostbyname', 'gethostbyname_ex'):
    setattr(socket, name, deny)
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' and not path.resolve().is_relative_to(root):
            raise AssertionError('Real configuration access forbidden')
sys.addaudithook(guard)
if os.environ.get('IPSE_CORE_FIXTURE'):
    import requests
    spec = json.loads(Path(os.environ['IPSE_CORE_FIXTURE']).read_text(encoding='utf-8'))
    ledger, bodies = [], []
    class Body(io.BytesIO):
        def __init__(self, data, entry):
            super().__init__(data)
            self.entry = entry
        def stream(self, amt, decode_content=True):
            while data := self.read(amt):
                self.entry['read_bytes'] += len(data)
                yield data
        def close(self):
            self.entry['close_calls'] += 1
            super().close()
        def release_conn(self):
            self.entry['release_calls'] += 1
    def send(session, request, **kwargs):
        from urllib.parse import urlsplit
        url = urlsplit(request.url)._replace(query='', fragment='').geturl()
        item = spec['routes'].get(url)
        if item is None:
            raise AssertionError('Unregistered HTTP fixture: ' + url)
        data = Path(item['file']).read_bytes() if 'file' in item else json.dumps(item.get('json', {})).encode()
        result = requests.Response()
        result.status_code = item.get('status', 200)
        result.url, result.request = request.url, request
        result.headers.update(item.get('headers', {}))
        entry = {'url': url, 'status': result.status_code, 'bytes': len(data),
                 'read_bytes': 0, 'close_calls': 0, 'release_calls': 0}
        result.raw = Body(data, entry)
        bodies.append(result.raw)
        ledger.append(entry)
        return result
    requests.sessions.Session.send = send
    atexit.register(lambda: Path(os.environ['IPSE_CORE_LEDGER']).write_text(json.dumps(ledger), encoding='utf-8'))
'''


class Core223(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.scripts = Path(__file__).resolve().parents[1] / 'scripts'
        self.config = self.root / 'fixture.settings'
        self.config.write_text('SPRINGER_OA_API_KEY=offline-fixture-key\n', encoding='utf-8')
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.config))
        self.stack.enter_context(patch.dict(os.environ, {
            **{key: '' for key in env_loader.CONFIG_KEYS}, 'HOME': str(self.root), 'USERPROFILE': str(self.root),
            'PYTHONPATH': str(self.root), 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1',
            'IPSE_ORIGIN_COOLDOWNS': '{}', 'IPSE_CORE_FIXTURE': '', 'IPSE_CORE_LEDGER': ''}))
        for name in ('connect', 'connect_ex', 'sendto'):
            self.stack.enter_context(patch.object(socket.socket, name, side_effect=AssertionError('Network forbidden')))
        for name in ('create_connection', 'getaddrinfo', 'gethostbyname', 'gethostbyname_ex'):
            self.stack.enter_context(patch.object(socket, name, side_effect=AssertionError('Network forbidden')))
        self.stack.enter_context(patch.object(requests.sessions.Session, 'send', side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(patch.dict(C.SETTINGS, max_bytes=100*1024*1024, version_policy='any', validation_seconds=30))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        C._RETRY_NOT_BEFORE.clear()
        C.DEFERRED_RETRIES.clear()
        C.DOWNLOAD_RESULTS.clear()
        CLI.STATE.clear()
        CLI.METADATA.clear()
        (self.root / 'sitecustomize.py').write_text('SCRIPTS = ' + repr(str(self.scripts)) + '\n' + CHILD_STARTUP, encoding='utf-8')
        self.title = 'Thermal optimization of a continuous separation process'
        self.doi = '10.1007/offline-target'
        self.expected = {'title': self.title, 'doi': self.doi, 'authors': ['Smith, Alice']}
        self.body = 'Catalyst deactivation during methane reforming\nBob Jones and Carol Lee\nAbstract\nCatalyst activity decreased.\nResults\nThe experiment measured conversion.'

    def worker(self, pages, expected=None):
        path = self.root / 'worker.pdf'
        path.write_bytes(text_pdf(*pages))
        return C.validate_pdf_file(path, self.expected if expected is None else expected)['validation']

    def test_worker_comma_names_wrong_family_and_initials(self):
        for author in ('Smith, Alice', 'Alice Smith'):
            for observed, wanted in (('Alice Jones', 'needs_review'), ('A. Smith', 'identity_verified')):
                with self.subTest(author=author, observed=observed):
                    result = self.worker([self.title + '\n' + observed], {**self.expected, 'authors': [author]})
                    self.assertEqual(result['identity_status'], wanted)
                    self.assertEqual(result['first_author_match'], wanted == 'identity_verified')

    def test_worker_unicode_names_and_combining_characters(self):
        for author, shown, wanted in (('García, María', 'M. García', True),
                ('Garci\u0301a, Mari\u0301a', 'M. García', True),
                ('García, María', 'María Jones', False), ('王小明', '王小明', True), ('王小明', '李小明', False)):
            with self.subTest(author=author, shown=shown):
                result = self.worker([self.title + '\n' + shown], {**self.expected, 'authors': [author]})
                self.assertEqual(result['first_author_match'], wanted)

    def test_worker_references_exclude_all_positive_evidence_but_keep_observed_doi(self):
        for heading in ('References', '7. REFERENCES:', 'Bibliography', 'Literature Cited', 'References and Notes', '參考文獻'):
            with self.subTest(heading=heading):
                result = self.worker([self.body + '\n' + heading + '\nAlice Smith\n' + self.title + '\nDOI: ' + self.doi])
                self.assertEqual(result['identity_status'], 'needs_review')
                for key in ('doi_match', 'title_match', 'first_author_match'):
                    self.assertFalse(result[key])
                self.assertIn(self.doi, result['observed_dois'])

    def test_worker_references_cutoff_persists_on_second_page(self):
        result = self.worker([self.body + '\nReferences\nAlice Smith', self.title + '\nDOI: ' + self.doi])
        self.assertEqual(result['checked_pages'], 2)
        self.assertEqual(result['identity_status'], 'needs_review')
        self.assertFalse(result['title_match'])

    def test_worker_body_header_controls_and_primary_conflict(self):
        tail = '\nReferences\nAlice Smith\n' + self.title + '\nDOI: ' + self.doi
        result = self.worker([self.title + '\nA. Smith\nDOI: ' + self.doi + '\nReferences\nDOI: 10.1007/other'])
        self.assertEqual(result['identity_status'], 'identity_verified')
        result = self.worker(['DOI: 10.1007/other\n' + self.body + tail])
        self.assertEqual(result['identity_status'], 'identity_mismatch')
        result = self.worker([self.title + '\nA. Smith\nReferences improve the discussion.'])
        self.assertEqual(result['identity_status'], 'identity_verified')
        result = self.worker(['Cover page\nA. Smith', self.title])
        self.assertEqual(result['identity_status'], 'identity_verified')

    def test_worker_arxiv_in_references_cannot_verify_or_conflict(self):
        expected = {'arxiv_id': '2401.12345v2'}
        result = self.worker([self.body + '\nReferences\narXiv: 2401.12345v2'], expected)
        self.assertEqual(result['identity_status'], 'needs_review')
        self.assertFalse(result['arxiv_match'])
        result = self.worker(['arXiv: 2401.12345v2\n' + self.body + '\nReferences\narXiv: 2401.12345v1'], expected)
        self.assertEqual(result['identity_status'], 'identity_verified')
        result = self.worker(['arXiv: 2401.12345v1\n' + self.body], expected)
        self.assertEqual(result['identity_status'], 'identity_mismatch')

    def saved(self):
        path = self.root / 'cached.pdf'
        data = text_pdf(self.title + '\nA. Smith\nDOI: ' + self.doi)
        token = C._ARTICLE_CONTEXT.set(self.expected)
        try:
            record = C.save_pdf(data, path, 'https://fixture.invalid/paper.pdf', self.doi)
        finally:
            C._ARTICLE_CONTEXT.reset(token)
        return path, record

    def test_cache_invalid_nested_shapes_are_misses_without_touching_pdf(self):
        path, original = self.saved()
        data = path.read_bytes()
        mutations = [(key, value) for key in ('provenance', 'expected', 'validation') for value in (None, [], 'invalid', 3)]
        mutations += [('provenance.publication_version', v) for v in (None, [], {}, 'bad')]
        mutations += [('expected.authors', v) for v in ({}, [None], [{}], 3)]
        mutations += [('expected.' + key, []) for key in ('doi', 'title', 'arxiv_id', 'journal', 'venue', 'publicationName')]
        mutations += [('validation.' + key, None) for key in ('observed_dois', 'observed_arxiv_ids', 'checked_pages', 'doi_match')]
        mutations += [('expected.all_pdfs', [None]), ('provenance.oa_location', []), ('validation.observed_dois', [None]),
                      ('pages', True), ('bytes', '123'), ('sha256', []), ('resolved_id', None), ('schema_version', 2)]
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                record = copy.deepcopy(original)
                target = record
                parts = field.split('.')
                for part in parts[:-1]:
                    target = target[part]
                target[parts[-1]] = value
                path.with_suffix('.pdf.json').write_text(json.dumps(record), encoding='utf-8')
                with patch.object(C, 'validate_pdf_file', side_effect=AssertionError('Malformed metadata reached worker')):
                    self.assertFalse(C.cached_pdf(path))
                self.assertEqual(path.read_bytes(), data)

    def test_cache_valid_policy_hash_and_unrelated_error_controls(self):
        path, record = self.saved()
        self.assertTrue(C.cached_pdf(path))
        C.SETTINGS['version_policy'] = 'published'
        self.assertFalse(C.cached_pdf(path))
        C.SETTINGS['version_policy'] = 'any'
        with patch.object(C, 'validate_pdf_file', side_effect=AttributeError('programming error')):
            with self.assertRaisesRegex(AttributeError, 'programming error'):
                C.cached_pdf(path)
        path.write_bytes(text_pdf(self.title + '\nA. Smith\nDOI: ' + self.doi + '\nChanged bytes'))
        self.assertFalse(C.cached_pdf(path))
        self.assertEqual(json.loads(path.with_suffix('.pdf.json').read_text(encoding='utf-8')), record)

    def cli(self, text, author='Smith, Alice', output=None, status=200):
        output = output or self.root / 'cli'
        output.mkdir(exist_ok=True)
        source = self.root / 'download.pdf'
        source.write_bytes(text_pdf(text))
        fixture = {'routes': {'https://api.springernature.com/openaccess/json': {'status': status,
            'json': {'result': [{'total': '1'}], 'records': [{'title': self.title, 'doi': self.doi,
                'creators': [{'creator': author}], 'publicationDate': '2024-01-01', 'contentType': 'Article',
                'url': [{'format': 'pdf', 'value': 'https://fixture.invalid/paper.pdf'}]}]}}}}
        for url in ('https://fixture.invalid/paper.pdf', 'https://link.springer.com/content/pdf/' + self.doi + '.pdf',
                    'https://link.springer.com/article/' + self.doi + '/fulltext.pdf'):
            fixture['routes'][url] = {'file': str(source), 'headers': {'Content-Type': 'application/pdf'}}
        fixture_path = self.root / 'http.json'
        fixture_path.write_text(json.dumps(fixture), encoding='utf-8')
        ledger_path = output / 'transport.json'
        manifest_path = output / 'manifest.json'
        command = [sys.executable, '-B', '-X', 'utf8', str(self.scripts / 'springer_search.py'),
            '-q', 'offline core fixture', '--oa', '-n', '1', '--download', '--output-dir', str(output), '--manifest', str(manifest_path)]
        environment = dict(os.environ, IPSE_CORE_FIXTURE=str(fixture_path), IPSE_CORE_LEDGER=str(ledger_path))
        run = subprocess.run(command, env=environment, cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=45)
        self.assertTrue(manifest_path.exists(), run.stderr)
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        ledger = json.loads(ledger_path.read_text(encoding='utf-8'))
        self.assertEqual(run.returncode, manifest['exit_code'], run.stderr)
        return run, manifest, ledger, output

    def test_cli_author_mismatch_and_initials_controls(self):
        for index, (author, shown, wanted) in enumerate((('Smith, Alice', 'Alice Jones', 'needs_review'),
                ('Alice Smith', 'Alice Jones', 'needs_review'), ('Smith, Alice', 'A. Smith', 'identity_verified'),
                ('Alice Smith', 'A. Smith', 'identity_verified'))):
            with self.subTest(author=author, shown=shown):
                run, manifest, ledger, output = self.cli(self.title + '\n' + shown, author, self.root / str(index))
                self.assertEqual(run.returncode, 0, run.stderr)
                sidecar = json.loads(next(output.glob('*.pdf.json')).read_text(encoding='utf-8'))
                self.assertEqual(sidecar['validation']['identity_status'], wanted)
                self.assertEqual(bool(sidecar['resolved_id']), wanted == 'identity_verified')
                self.assertEqual(manifest['downloads'][0]['artifacts'][0]['validation'], sidecar['validation'])

    def test_cli_reference_only_evidence_and_conflict_controls(self):
        text = self.body + '\nReferences\nAlice Smith\n' + self.title + '\nDOI: ' + self.doi
        run, _, _, output = self.cli(text)
        self.assertEqual(run.returncode, 0, run.stderr)
        sidecar = json.loads(next(output.glob('*.pdf.json')).read_text(encoding='utf-8'))
        self.assertEqual(sidecar['validation']['identity_status'], 'needs_review')
        self.assertEqual(sidecar['resolved_id'], '')
        run, _, _, output = self.cli('DOI: 10.1007/different\n' + text, output=self.root / 'conflict')
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertFalse(list(output.glob('*.pdf')))

    def test_cli_malformed_cache_recovers_then_reuses_valid_cache(self):
        text = self.title + '\nAlice Smith\nDOI: ' + self.doi
        run, _, _, output = self.cli(text)
        self.assertEqual(run.returncode, 0, run.stderr)
        pdf_path = next(output.glob('*.pdf'))
        before = pdf_path.read_bytes()
        sidecar_path = next(output.glob('*.pdf.json'))
        for key, value in (('provenance', None), ('provenance', []), ('expected', []), ('validation', None)):
            with self.subTest(key=key, value=value):
                record = json.loads(sidecar_path.read_text(encoding='utf-8'))
                record[key] = value
                sidecar_path.write_text(json.dumps(record), encoding='utf-8')
                run, _, ledger, _ = self.cli(text, output=output)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertTrue(any(item['url'].endswith('.pdf') for item in ledger))
                self.assertEqual(pdf_path.read_bytes(), before)
                self.assertIsInstance(json.loads(sidecar_path.read_text(encoding='utf-8'))[key], dict)
        run, manifest, ledger, _ = self.cli(text, output=output)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(ledger), 1)
        self.assertTrue(manifest['downloads'][0]['artifacts'][0]['cache_hit'])

    def test_cli_http_error_closes_unconsumed_stream_and_success_consumes(self):
        run, _, ledger, _ = self.cli('', status=403)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]['read_bytes'], 0)
        self.assertGreaterEqual(ledger[0]['close_calls'], 1)
        self.assertGreaterEqual(ledger[0]['release_calls'], 1)
        run, _, ledger, _ = self.cli('DOI: ' + self.doi, output=self.root / 'success')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(ledger[0]['read_bytes'], ledger[0]['bytes'])

    def test_cli_old_false_verified_cache_is_revalidated_under_new_rules(self):
        text = self.title + '\nAlice Jones'
        run, _, _, output = self.cli(text)
        self.assertEqual(run.returncode, 0, run.stderr)
        sidecar_path = next(output.glob('*.pdf.json'))
        record = json.loads(sidecar_path.read_text(encoding='utf-8'))
        record['validation_version'] = 'article-evidence-v3'
        record['validation']['identity_status'] = 'identity_verified'
        record['validation']['first_author_match'] = True
        record['resolved_id'] = record['requested_id']
        sidecar_path.write_text(json.dumps(record), encoding='utf-8')
        pdf_path = next(output.glob('*.pdf'))
        original = pdf_path.read_bytes()
        # 2.2.8: the old decision is never reused; the unchanged file is judged
        # again under the current rules instead of being downloaded again.
        self.assertEqual(C._cached_pdf_record(pdf_path)['validation']['identity_status'], 'needs_review')
        self.assertEqual(pdf_path.read_bytes(), original)
        run, manifest, ledger, _ = self.cli(text, output=output)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(any(item['url'].endswith('.pdf') for item in ledger))
        revised = json.loads(sidecar_path.read_text(encoding='utf-8'))
        self.assertEqual(revised['validation_version'], C.PDF_VALIDATION_VERSION)
        self.assertEqual(revised['validation']['identity_status'], 'needs_review')
        self.assertEqual(revised['resolved_id'], '')
        artifact = manifest['downloads'][0]['artifacts'][0]
        self.assertTrue(artifact['cache_hit'])
        self.assertEqual(artifact['validation']['identity_status'], 'needs_review')

    def test_cli_invalid_cache_and_failed_refresh_preserve_existing_pdf(self):
        text = self.title + '\nAlice Smith\nDOI: ' + self.doi
        run, _, _, output = self.cli(text)
        self.assertEqual(run.returncode, 0, run.stderr)
        pdf_path = next(output.glob('*.pdf'))
        before = pdf_path.read_bytes()
        sidecar_path = next(output.glob('*.pdf.json'))
        record = json.loads(sidecar_path.read_text(encoding='utf-8'))
        record['provenance'] = None
        damaged = json.dumps(record)
        sidecar_path.write_text(damaged, encoding='utf-8')
        run, manifest, ledger, _ = self.cli('DOI: 10.1007/different\n' + self.title + '\nA. Smith', output=output)
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertTrue(any(item['url'].endswith('.pdf') for item in ledger))
        self.assertEqual(pdf_path.read_bytes(), before)
        self.assertEqual(sidecar_path.read_text(encoding='utf-8'), damaged)
        self.assertFalse(manifest['downloads'][0]['success'])

    def test_http_error_retains_masked_response_and_releases_repeated_failures(self):
        replies = []
        for _ in range(5):
            raw = io.BytesIO(b'not consumed')
            response = requests.Response()
            response.status_code = 403
            response.url = 'https://fixture.invalid/data?api_key=fixture-secret'
            response.raw = raw
            replies.append(response)
            with self.assertRaises(requests.HTTPError) as raised:
                C.SafeResponse(response).raise_for_status()
            self.assertIs(raised.exception.response, response)
            self.assertNotIn('fixture-secret', str(raised.exception))
            self.assertTrue(all(reply.raw.closed for reply in replies))

    def test_fwd_original_journal_header_worker_rejects_conflict(self):
        self.assertEqual(hashlib.sha256(FWD_HEADER_PDF).hexdigest(), 'd0845d34694173edebc3b5f4acf5096759301fadc8ee32f403783d3e167ea5cd')
        path = self.root / 'original-forward.pdf'
        path.write_bytes(FWD_HEADER_PDF)
        expected = {'doi': '10.5555/forward.chem', 'title': 'Thermal Process Learning with H2', 'journal': 'Process Science'}
        result = C.validate_pdf_file(path, expected)['validation']
        self.assertEqual(result['identity_status'], 'identity_mismatch')
        self.assertIn('10.5555/forward.foreign', result['observed_dois'])

    def test_fwd_known_venue_fields_and_header_identifier_controls(self):
        for field in ('journal', 'venue', 'publicationName'):
            for label in ('DOI: ', 'https://doi.org/'):
                for doi, wanted in ((self.doi, 'identity_verified'), ('10.1007/foreign', 'identity_mismatch')):
                    with self.subTest(field=field, label=label, doi=doi):
                        result = self.worker([self.title + '\nA. Smith\nProcess Science | ' + label + doi],
                                             {**self.expected, field: 'Process Science'})
                        self.assertEqual(result['identity_status'], wanted)

    def test_fwd_known_venue_does_not_promote_prose_or_reference_dois(self):
        expected = {**self.expected, 'journal': 'Process Science'}
        tails = ('For background see DOI: 10.1007/foreign',
                 'See Process Science | DOI: 10.1007/foreign',
                 'Smith (2024). Process Science | DOI: 10.1007/foreign',
                 'References\nProcess Science | DOI: 10.1007/foreign',
                 'Introduction\nProcess Science | DOI: 10.1007/foreign',
                 '1. Introduction\nProcess Science | DOI: 10.1007/foreign',
                 'Abstract: We cite prior work.\nProcess Science | DOI: 10.1007/foreign',
                 'Process Science DOI: 10.1007/foreign',
                 'Different Journal | DOI: 10.1007/foreign')
        for tail in tails:
            with self.subTest(tail=tail):
                result = self.worker([self.title + '\nA. Smith\nDOI: ' + self.doi + '\n' + tail], expected)
                self.assertEqual(result['identity_status'], 'identity_verified')
        # Without a supplied matching venue, an arbitrary title is not guessed.
        result = self.worker([self.title + '\nA. Smith\nProcess Science | DOI: 10.1007/foreign'])
        self.assertEqual(result['identity_status'], 'identity_verified')

    def unpaywall_cli(self, data, name):
        output = self.root / name
        output.mkdir()
        source = output / 'source.fixture'
        source.write_bytes(data)
        self.config.write_text('UNPAYWALL_EMAIL=offline@example.invalid\n', encoding='utf-8')
        doi = '10.5555/forward.chem'
        location = {'url_for_pdf': 'https://fixture.invalid/target.pdf', 'host_type': 'publisher',
                    'version': 'publishedVersion', 'license': 'cc-by'}
        metadata = {'doi': doi, 'title': 'Thermal Process Learning with H2', 'journal_name': 'Process Science',
                    'year': 2025, 'is_oa': True, 'oa_status': 'gold', 'oa_locations': [location], 'best_oa_location': location}
        fixture = {'routes': {'https://api.unpaywall.org/v2/' + doi: {'json': metadata},
            'https://fixture.invalid/target.pdf': {'file': str(source), 'headers': {'Content-Type': 'application/pdf'}},
            'https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/': {'json': {'records': []}}}}
        fixture_path = output / 'http.json'
        fixture_path.write_text(json.dumps(fixture), encoding='utf-8')
        ledger_path = output / 'transport.json'
        manifest_path = output / 'manifest.json'
        command = [sys.executable, '-B', '-X', 'utf8', str(self.scripts / 'unpaywall.py'), '--doi', doi,
                   '--download', '--output-dir', str(output), '--manifest', str(manifest_path)]
        environment = dict(os.environ, IPSE_CORE_FIXTURE=str(fixture_path), IPSE_CORE_LEDGER=str(ledger_path))
        run = subprocess.run(command, env=environment, cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=45)
        self.assertTrue(manifest_path.exists(), run.stderr)
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(run.returncode, manifest['exit_code'], run.stderr)
        return run, manifest, output

    def test_fwd_unpaywall_original_header_rejection_and_matching_header_control(self):
        run, manifest, output = self.unpaywall_cli(FWD_HEADER_PDF, 'original-header')
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertFalse(list(output.glob('*.pdf')))
        self.assertFalse(manifest['downloads'][0]['success'])
        self.assertIn('different article', run.stdout)
        data = text_pdf('Thermal Process Learning with H2\nAda Hart and Ben Li\nProcess Science | DOI: 10.5555/forward.chem')
        run, manifest, output = self.unpaywall_cli(data, 'matching-header')
        self.assertEqual(run.returncode, 0, run.stderr)
        record = json.loads(next(output.glob('*.pdf.json')).read_text(encoding='utf-8'))
        self.assertEqual(record['expected']['journal'], 'Process Science')
        self.assertEqual(record['validation']['identity_status'], 'identity_verified')

    def test_fwd_unpaywall_prose_reference_and_body_controls(self):
        for index, tail in enumerate(('For background see DOI: 10.5555/forward.foreign',
                'See Process Science | DOI: 10.5555/forward.foreign',
                'Smith (2024). Process Science | DOI: 10.5555/forward.foreign',
                'References\nProcess Science | DOI: 10.5555/forward.foreign',
                'Introduction\nProcess Science | DOI: 10.5555/forward.foreign')):
            with self.subTest(tail=tail):
                data = text_pdf('Thermal Process Learning with H2\nAda Hart and Ben Li\nDOI: 10.5555/forward.chem\n' + tail)
                run, manifest, output = self.unpaywall_cli(data, 'citation-' + str(index))
                self.assertEqual(run.returncode, 0, run.stderr)
                record = json.loads(next(output.glob('*.pdf.json')).read_text(encoding='utf-8'))
                self.assertEqual(record['validation']['identity_status'], 'identity_verified')


if __name__ == '__main__':
    unittest.main()
