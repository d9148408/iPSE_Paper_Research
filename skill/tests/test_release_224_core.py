"""2.2.4 core regressions: isolated real PDF workers and raw HTTP bodies."""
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
TITLE = 'Thermal control of a continuous separation process'
LONG_TITLE = 'Long-term stability of a continuous separation process'
DOI = '10.5555/core.target'
EXPECTED = {'title': TITLE, 'doi': DOI, 'authors': ['Alice Smith']}
CONFIG_KEYS = ('CROSSREF_EMAIL OPENALEX_API_KEY CORE_API_KEY ELSEVIER_API_KEY '
    'GITHUB_TOKEN IEEE_API_KEY NCBI_API_KEY NCBI_EMAIL S2_API_KEY SERPAPI_KEY '
    'SPRINGER_API_KEY SPRINGER_META_API_KEY SPRINGER_OA_API_KEY TANDF_API_KEY '
    'UNPAYWALL_EMAIL WILEY_TDM_TOKEN').split()

# Exact original 2.2.3 audit fixture bytes, copied without local audit paths.
# Each digest is checked before the fixture reaches the real validation worker.
FROZEN = {
    'positive_identity': ('045fc9e96a0253096a8936fe13f67e65338991b59790f8c61e53a09e3c9a2567',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAyMDkKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKERPSTogMTAuNTU1NS9jb3JlLnRhcmdldCkgVGogMCAtMTggVGQKKFRoZXJtYWwgY29udHJvbCBvZiBhIGNvbnRpbnVvdXMgc2VwYXJhdGlvbiBwcm9jZXNzKSBUaiAwIC0xOCBUZAooQS4gU21pdGgpIFRqIDAgLTE4IFRkCihBYnN0cmFjdCkgVGogMCAtMTggVGQKKEEgdmFsaWQgZXhwZXJpbWVudC4pIFRqIDAgLTE4IFRkCkVUCmVuZHN0cmVhbQo+PgplbmRvYmoKeHJlZgowIDUKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNTQgMDAwMDAgbiAKMDAwMDAwMDExMyAwMDAwMCBuIAowMDAwMDAwMTYyIDAwMDAwIG4gCnRyYWlsZXIKPDwKL1NpemUgNQovUm9vdCAzIDAgUgovSW5mbyAxIDAgUgo+PgpzdGFydHhyZWYKNTgyCiUlRU9GCg=='),
    'surname_only_in_title': ('a802c407a5be4527e0bc07a4c0b3bca913338d77e4036d0bcfe87813b7bfe9f3',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAxNzUKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKExvbmctdGVybSBzdGFiaWxpdHkgb2YgYSBjb250aW51b3VzIHNlcGFyYXRpb24gcHJvY2VzcykgVGogMCAtMTggVGQKKEJvYiBKb25lcykgVGogMCAtMTggVGQKKEFic3RyYWN0KSBUaiAwIC0xOCBUZAooQSB2YWxpZCBleHBlcmltZW50LikgVGogMCAtMTggVGQKRVQKZW5kc3RyZWFtCj4+CmVuZG9iagp4cmVmCjAgNQowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwMTUgMDAwMDAgbiAKMDAwMDAwMDA1NCAwMDAwMCBuIAowMDAwMDAwMTEzIDAwMDAwIG4gCjAwMDAwMDAxNjIgMDAwMDAgbiAKdHJhaWxlcgo8PAovU2l6ZSA1Ci9Sb290IDMgMCBSCi9JbmZvIDEgMCBSCj4+CnN0YXJ0eHJlZgo1NDgKJSVFT0YK'),
    'wrapped_body_citation': ('abf90f2af3f62d99ddb0777996876b5c0ce296ed2951396ee9f003ff5f9e50c3',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAzMjQKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKERPSTogMTAuNTU1NS9jb3JlLnRhcmdldCkgVGogMCAtMTggVGQKKFRoZXJtYWwgY29udHJvbCBvZiBhIGNvbnRpbnVvdXMgc2VwYXJhdGlvbiBwcm9jZXNzKSBUaiAwIC0xOCBUZAooQS4gU21pdGgpIFRqIDAgLTE4IFRkCihJbnRyb2R1Y3Rpb24pIFRqIDAgLTE4IFRkCihUaGUgYmFzZWxpbmUgbWV0aG9kIGlzIGRlc2NyaWJlZCBhdCkgVGogMCAtMTggVGQKKGh0dHBzOi8vZG9pLm9yZy8xMC41NTU1L2NvcmUub3RoZXIpIFRqIDAgLTE4IFRkCihhbmQgd2FzIHVzZWQgaW4gb3VyIGV4cGVyaW1lbnQuKSBUaiAwIC0xOCBUZApFVAplbmRzdHJlYW0KPj4KZW5kb2JqCnhyZWYKMCA1CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU0IDAwMDAwIG4gCjAwMDAwMDAxMTMgMDAwMDAgbiAKMDAwMDAwMDE2MiAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDUKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKPj4Kc3RhcnR4cmVmCjY5NwolJUVPRgo='),
    'inline_body_citation': ('9e80d527af0044b69bb15bfdf9847b4a4e7717eaffb5d627e31dc45c29a02e33',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAyNDAKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKERPSTogMTAuNTU1NS9jb3JlLnRhcmdldCkgVGogMCAtMTggVGQKKFRoZXJtYWwgY29udHJvbCBvZiBhIGNvbnRpbnVvdXMgc2VwYXJhdGlvbiBwcm9jZXNzKSBUaiAwIC0xOCBUZAooQS4gU21pdGgpIFRqIDAgLTE4IFRkCihJbnRyb2R1Y3Rpb24pIFRqIDAgLTE4IFRkCihUaGUgcHJpb3IgbWV0aG9kIGlzIGF0IERPSTogMTAuNTU1NS9jb3JlLm90aGVyKSBUaiAwIC0xOCBUZApFVAplbmRzdHJlYW0KPj4KZW5kb2JqCnhyZWYKMCA1CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU0IDAwMDAwIG4gCjAwMDAwMDAxMTMgMDAwMDAgbiAKMDAwMDAwMDE2MiAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDUKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKPj4Kc3RhcnR4cmVmCjYxMwolJUVPRgo='),
    'primary_conflict': ('4ad30de06d7bc563650f36edaecd3682fae4d2a19ba4f235a37b0f0102cd5218',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAxNTEKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKERPSTogMTAuNTU1NS9jb3JlLm90aGVyKSBUaiAwIC0xOCBUZAooVGhlcm1hbCBjb250cm9sIG9mIGEgY29udGludW91cyBzZXBhcmF0aW9uIHByb2Nlc3MpIFRqIDAgLTE4IFRkCihBLiBTbWl0aCkgVGogMCAtMTggVGQKRVQKZW5kc3RyZWFtCj4+CmVuZG9iagp4cmVmCjAgNQowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwMTUgMDAwMDAgbiAKMDAwMDAwMDA1NCAwMDAwMCBuIAowMDAwMDAwMTEzIDAwMDAwIG4gCjAwMDAwMDAxNjIgMDAwMDAgbiAKdHJhaWxlcgo8PAovU2l6ZSA1Ci9Sb290IDMgMCBSCi9JbmZvIDEgMCBSCj4+CnN0YXJ0eHJlZgo1MjQKJSVFT0YK'),
    'reference_only': ('f6fb20227a674f421ddef7e27c0456988728b4596505da476f0176364c43bb80',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAyNTgKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKEEgZGlmZmVyZW50IHN0dWR5IG9mIGNhdGFseXN0IHBvaXNvbmluZykgVGogMCAtMTggVGQKKEJvYiBKb25lcykgVGogMCAtMTggVGQKKFJlZmVyZW5jZXMpIFRqIDAgLTE4IFRkCihBbGljZSBTbWl0aCkgVGogMCAtMTggVGQKKFRoZXJtYWwgY29udHJvbCBvZiBhIGNvbnRpbnVvdXMgc2VwYXJhdGlvbiBwcm9jZXNzKSBUaiAwIC0xOCBUZAooRE9JOiAxMC41NTU1L2NvcmUudGFyZ2V0KSBUaiAwIC0xOCBUZApFVAplbmRzdHJlYW0KPj4KZW5kb2JqCnhyZWYKMCA1CjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU0IDAwMDAwIG4gCjAwMDAwMDAxMTMgMDAwMDAgbiAKMDAwMDAwMDE2MiAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDUKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKPj4Kc3RhcnR4cmVmCjYzMQolJUVPRgo='),
    'comma_surname_positive': ('ec1af15fffdc354a14e930f6bb65081eb56d6df9f62841a4f0c557f94cef2766',
        'JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgKHB5cGRmKQo+PgplbmRvYmoKMiAwIG9iago8PAovVHlwZSAvUGFnZXMKL0NvdW50IDEKL0tpZHMgWyA0IDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9DYXRhbG9nCi9QYWdlcyAyIDAgUgo+PgplbmRvYmoKNCAwIG9iago8PAovVHlwZSAvUGFnZQovUmVzb3VyY2VzIDw8Ci9Gb250IDw8Ci9GMSA8PAovVHlwZSAvRm9udAovU3VidHlwZSAvVHlwZTEKL0Jhc2VGb250IC9IZWx2ZXRpY2EKPj4KPj4KPj4KL01lZGlhQm94IFsgMC4wIDAuMCA2MTIgNzkyIF0KL1BhcmVudCAyIDAgUgovQ29udGVudHMgPDwKL0xlbmd0aCAxMTMKPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiAzMCA3NjAgVGQKKFRoZXJtYWwgY29udHJvbCBvZiBhIGNvbnRpbnVvdXMgc2VwYXJhdGlvbiBwcm9jZXNzKSBUaiAwIC0xOCBUZAooQS4gU21pdGgpIFRqIDAgLTE4IFRkCkVUCmVuZHN0cmVhbQo+PgplbmRvYmoKeHJlZgowIDUKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNTQgMDAwMDAgbiAKMDAwMDAwMDExMyAwMDAwMCBuIAowMDAwMDAwMTYyIDAwMDAwIG4gCnRyYWlsZXIKPDwKL1NpemUgNQovUm9vdCAzIDAgUgovSW5mbyAxIDAgUgo+PgpzdGFydHhyZWYKNDg2CiUlRU9GCg=='),
}

STARTUP = r'''
import os, socket, sys
from pathlib import Path
root = Path(__file__).resolve().parent
os.environ['HOME'] = os.environ['USERPROFILE'] = str(root / 'fake-home')
sys.dont_write_bytecode = True
def deny(*args, **kwargs):
    raise AssertionError('Offline core regression forbids external network')
for name in ('connect', 'connect_ex', 'sendto'):
    setattr(socket.socket, name, deny)
for name in ('create_connection', 'getaddrinfo', 'gethostbyname', 'gethostbyname_ex'):
    setattr(socket, name, deny)
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' and not path.resolve().is_relative_to(root):
            raise AssertionError('Real private configuration access forbidden')
sys.addaudithook(guard)
'''


def run_case(spec, root):
    """Executed only in a guarded subprocess, before any toolkit import."""
    import io
    from unittest.mock import patch
    sys.path.insert(0, str(SCRIPTS))
    import env_loader
    env_loader.ENV_FILE = root / 'fixture.settings'
    env_loader.ENV_FILE.write_text('', encoding='utf-8')
    for key in env_loader.CONFIG_KEYS:
        os.environ.pop(key, None)
    import requests
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    import research_common as C
    import research_cli as CLI
    import core_search as CORE

    def make_pdf(pages):
        writer = PdfWriter()
        for text in pages:
            page = writer.add_blank_page(width=612, height=792)
            codes = {char: index + 1 for index, char in enumerate(dict.fromkeys(text.replace('\n', '')))}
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

    def data_for(item):
        if item.get('frozen'):
            digest, encoded = FROZEN[item['frozen']]
            data = base64.b64decode(encoded)
            assert hashlib.sha256(data).hexdigest() == digest
            return data
        return make_pdf(item['pages'])

    ledger = []
    payload = data_for(spec)
    class Body(io.BytesIO):
        def __init__(self, data, entry):
            super().__init__(data)
            self.entry = entry
        def stream(self, amt, decode_content=True):
            while part := self.read(amt):
                self.entry['read_bytes'] += len(part)
                yield part
        def close(self):
            self.entry['close_calls'] += 1
            super().close()
        def release_conn(self):
            pass
    def send(session, request, **kwargs):
        allowed = {'https://pdf.fixture.invalid/core.pdf'}
        if spec.get('current', {}).get('arxiv_id'):
            allowed.add('https://arxiv.org/pdf/' + spec['current']['arxiv_id'])
        assert request.url in allowed, request.url
        entry = {'url': request.url, 'read_bytes': 0, 'bytes': len(payload), 'close_calls': 0}
        ledger.append(entry)
        response = requests.Response()
        response.status_code = 200
        response.headers['Content-Type'] = 'application/pdf'
        response.url, response.request, response.raw = request.url, request, Body(payload, entry)
        return response

    expected = spec.get('expected', EXPECTED)
    output = root / 'output'
    output.mkdir()
    with patch.object(requests.sessions.Session, 'send', send):
        if spec.get('mode') != 'cache':
            fixture = root / 'fixture.pdf'
            fixture.write_bytes(payload)
            validation = C.validate_pdf_file(fixture, expected)['validation']
            path = output / 'paper.pdf'
            token = C._ARTICLE_CONTEXT.set(expected)
            try:
                reply = C.safe_get('https://pdf.fixture.invalid/core.pdf')
                reply.raise_for_status()
                record = C.save_pdf(reply.content, path, reply.url, expected.get('doi') or expected.get('arxiv_id', ''))
                result = {'success': True, 'record': record, 'bytes_preserved': path.read_bytes() == payload}
            except C.InvalidPdfError as error:
                result = {'success': False, 'error': str(error), 'pdf_exists': path.exists(),
                          'sidecar_exists': path.with_suffix('.pdf.json').exists()}
            finally:
                C._ARTICLE_CONTEXT.reset(token)
            result['validation'] = validation
        else:
            row = {'core_id': '987654321', 'download_url': 'https://pdf.fixture.invalid/core.pdf', **expected}
            first = CORE.download_pdf(row, output)
            path = C.pdf_path(output, row['title'], 'core-work:987654321')
            before = path.read_bytes()
            sidecar = path.with_suffix('.pdf.json')
            if spec.get('old_revision'):
                record = json.loads(sidecar.read_text(encoding='utf-8'))
                record['validation_version'] = 'article-evidence-v4'
                sidecar.write_text(json.dumps(record), encoding='utf-8')
            sidecar_before = sidecar.read_bytes()
            http_before = len(ledger)
            if spec.get('second_payload'):
                payload = data_for(spec['second_payload'])
            if spec.get('policy'):
                C.SETTINGS['version_policy'] = spec['policy']
            if spec.get('resume') or spec.get('registered_metadata'):
                C._PDF_EXPECTED.clear()
                CLI.METADATA.clear()
                if spec.get('registered_metadata'):
                    CLI.METADATA['core-work:987654321'] = spec['current']
                artifacts = []
                token = C._DOWNLOAD_ARTIFACTS.set(artifacts)
                try:
                    second = C.cached_pdf(path)
                finally:
                    C._DOWNLOAD_ARTIFACTS.reset(token)
                current_result = {'artifacts': artifacts}
            else:
                second = CORE.download_pdf({**row, **spec.get('current', {})}, output)
                current_result = C.DOWNLOAD_RESULTS[-1]
            result = {'first': first, 'second': second, 'second_http_calls': len(ledger) - http_before,
                'current': current_result, 'pdf_unchanged': path.read_bytes() == before,
                'sidecar_unchanged': sidecar.read_bytes() == sidecar_before,
                'record': json.loads(sidecar.read_text(encoding='utf-8'))}
        result['ledger'] = ledger
        result['temporary_files'] = [item.name for item in output.glob('.ipse-*')]
        return result


class Core224(unittest.TestCase):
    def case(self, **spec):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'sitecustomize.py').write_text(STARTUP, encoding='utf-8')
            (root / 'input.json').write_text(json.dumps(spec), encoding='utf-8')
            environment = {key: value for key, value in os.environ.items() if key not in CONFIG_KEYS}
            environment.update(HOME=str(root / 'fake-home'), USERPROFILE=str(root / 'fake-home'),
                PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', IPSE_ORIGIN_COOLDOWNS='{}')
            run = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()),
                '--case', str(root)], env=environment, cwd=root, capture_output=True,
                text=True, encoding='utf-8', timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            result = json.loads((root / 'result.json').read_text(encoding='utf-8'))
            self.assertEqual(result['temporary_files'], [])
            for entry in result['ledger']:
                self.assertEqual(entry['read_bytes'], entry['bytes'])
                self.assertGreaterEqual(entry['close_calls'], 1)
            return result

    def test_frozen_core_current_doi_conflict_misses_and_preserves_old_artifacts(self):
        result = self.case(mode='cache', frozen='positive_identity', current={'doi': '10.5555/corrected-target'})
        self.assertTrue(result['first'])
        self.assertFalse(result['second'])
        self.assertEqual(result['second_http_calls'], 1)
        self.assertEqual(result['current']['artifacts'], [])
        self.assertTrue(result['pdf_unchanged'] and result['sidecar_unchanged'])

    def test_same_metadata_reuses_real_core_download_without_http(self):
        result = self.case(mode='cache', frozen='positive_identity')
        self.assertTrue(result['first'] and result['second'])
        self.assertEqual(result['second_http_calls'], 0)
        self.assertTrue(result['current']['artifacts'][0]['cache_hit'])
        self.assertTrue(result['pdf_unchanged'] and result['sidecar_unchanged'])

    def test_current_author_enrichment_reuses_cache_with_current_evidence(self):
        result = self.case(mode='cache', frozen='positive_identity', expected={**EXPECTED, 'authors': []},
                           current={'authors': ['Smith, Alice']})
        self.assertTrue(result['second'])
        self.assertEqual(result['second_http_calls'], 0)
        self.assertFalse(result['record']['validation']['first_author_match'])
        self.assertTrue(result['current']['artifacts'][0]['validation']['first_author_match'])
        self.assertTrue(result['sidecar_unchanged'])

    def test_contextless_resume_uses_historical_evidence(self):
        result = self.case(mode='cache', frozen='positive_identity', resume=True)
        self.assertTrue(result['second'])
        self.assertEqual(result['second_http_calls'], 0)
        self.assertEqual(result['current']['artifacts'][0]['validation'], result['record']['validation'])
        self.assertTrue(result['sidecar_unchanged'])

    def test_registered_current_metadata_is_not_ignored(self):
        result = self.case(mode='cache', frozen='positive_identity', registered_metadata=True,
                           current={**EXPECTED, 'doi': '10.5555/corrected-target'})
        self.assertFalse(result['second'])
        self.assertEqual(result['current']['artifacts'], [])
        self.assertTrue(result['pdf_unchanged'] and result['sidecar_unchanged'])

    def test_current_title_author_downgrade_is_reported_as_needs_review(self):
        result = self.case(mode='cache', frozen='comma_surname_positive', expected={**EXPECTED, 'doi': ''},
                           current={'authors': ['Bob Jones']})
        self.assertTrue(result['second'])
        artifact = result['current']['artifacts'][0]
        self.assertEqual(artifact['validation']['identity_status'], 'needs_review')
        self.assertEqual(artifact['resolved_id'], '')
        self.assertTrue(result['sidecar_unchanged'])

    def test_changed_arxiv_version_cannot_reuse_cache(self):
        expected = {**EXPECTED, 'doi': '', 'arxiv_id': '2401.12345v1'}
        result = self.case(mode='cache', pages=['arXiv: 2401.12345v1\n' + TITLE + '\nA. Smith'],
                           expected=expected, current={'arxiv_id': '2401.12345v2'})
        self.assertFalse(result['second'])
        self.assertEqual(result['second_http_calls'], 2)
        self.assertTrue(result['pdf_unchanged'] and result['sidecar_unchanged'])

    def test_old_revision_is_judged_again_instead_of_refreshed(self):
        result = self.case(mode='cache', frozen='positive_identity', old_revision=True,
                           second_payload={'frozen': 'primary_conflict'})
        # 2.2.8: the unchanged file passes the current rules, so the conflicting
        # second response is never fetched; the sidecar records the new judgement.
        self.assertTrue(result['second'])
        self.assertEqual(result['second_http_calls'], 0)
        self.assertTrue(result['pdf_unchanged'])
        self.assertNotEqual(result['record']['validation_version'], 'article-evidence-v4')
        self.assertEqual(result['record']['earlier_validation_version'], 'article-evidence-v4')

    def test_exact_version_policy_still_blocks_unknown_cache(self):
        result = self.case(mode='cache', frozen='positive_identity', policy='published')
        self.assertFalse(result['second'])
        self.assertEqual(result['second_http_calls'], 1)
        self.assertTrue(result['pdf_unchanged'] and result['sidecar_unchanged'])

    def test_frozen_surname_only_in_title_remains_needs_review(self):
        result = self.case(frozen='surname_only_in_title',
                           expected={**EXPECTED, 'title': LONG_TITLE, 'authors': ['Jane Long']})
        self.assertTrue(result['success'] and result['bytes_preserved'])
        self.assertEqual(result['validation']['identity_status'], 'needs_review')
        self.assertTrue(result['validation']['title_match'])
        self.assertFalse(result['validation']['first_author_match'])
        self.assertEqual(result['record']['resolved_id'], '')

    def test_wrapped_title_does_not_supply_author_but_real_byline_does(self):
        for byline, status in (('Bob Jones', 'needs_review'), ('J. Long', 'identity_verified')):
            with self.subTest(byline=byline):
                result = self.case(pages=['Long-term stability of a continuous\nseparation process\n' + byline],
                    expected={**EXPECTED, 'title': LONG_TITLE, 'authors': ['Long, Jane']})
                self.assertEqual(result['validation']['identity_status'], status)
                self.assertEqual(result['validation']['first_author_match'], status == 'identity_verified')

    def test_unicode_title_surname_needs_independent_byline(self):
        title = 'García method for continuous separation process control'
        for byline, status in (('Bob Jones', 'needs_review'), ('M. García', 'identity_verified')):
            with self.subTest(byline=byline):
                result = self.case(pages=[title + '\n' + byline],
                    expected={'title': title, 'authors': ['Garci\u0301a, Mari\u0301a']})
                self.assertEqual(result['validation']['identity_status'], status)

    def test_frozen_wrapped_and_inline_body_citations_both_store_verified(self):
        for frozen in ('wrapped_body_citation', 'inline_body_citation'):
            with self.subTest(frozen=frozen):
                result = self.case(frozen=frozen)
                self.assertTrue(result['success'] and result['bytes_preserved'])
                self.assertEqual(result['validation']['identity_status'], 'identity_verified')
                self.assertIn('10.5555/core.other', result['validation']['observed_dois'])

    def test_abstract_introduction_and_body_only_citation_controls(self):
        for heading in ('Abstract', '1. Introduction', 'II. Background', 'Methods'):
            with self.subTest(heading=heading):
                result = self.case(pages=['DOI: ' + DOI + '\n' + TITLE + '\nA. Smith\n' + heading +
                    '\nThe baseline method is described at\nDOI: 10.5555/core.other\nand was used.'])
                self.assertTrue(result['success'])
                self.assertEqual(result['validation']['identity_status'], 'identity_verified')
        result = self.case(pages=['A different study\nBob Jones\nIntroduction\nThe baseline is at\n'
                                  'https://doi.org/10.5555/core.other'])
        self.assertTrue(result['success'])
        self.assertEqual(result['validation']['identity_status'], 'needs_review')

    def test_genuine_conflicting_publication_headers_still_reject(self):
        for header in ('https://doi.org/10.5555/core.other',
                'Research Article | DOI: 10.5555/core.other',
                'Published online 2026 | https://doi.org/10.5555/core.other',
                'Process Science | DOI: 10.5555/core.other'):
            with self.subTest(header=header):
                result = self.case(pages=[header + '\n' + TITLE + '\nA. Smith\nAbstract\nThe experiment.'],
                                   expected={**EXPECTED, 'journal': 'Process Science'})
                self.assertFalse(result['success'])
                self.assertFalse(result['pdf_exists'] or result['sidecar_exists'])
                self.assertEqual(result['validation']['identity_status'], 'identity_mismatch')
        result = self.case(pages=[TITLE + '\nA. Smith\nIntroduction\nResearch Article | DOI: 10.5555/core.other'])
        self.assertFalse(result['success'])

    def test_identifier_and_reference_controls_remain_intact(self):
        for frozen, status in (('positive_identity', 'identity_verified'),
                               ('reference_only', 'needs_review'), ('primary_conflict', 'identity_mismatch')):
            with self.subTest(frozen=frozen):
                result = self.case(frozen=frozen)
                self.assertEqual(result['validation']['identity_status'], status)
        result = self.case(pages=['arXiv: 2401.12345v2\nA different title\nBob Jones'],
                           expected={'arxiv_id': '2401.12345v2'})
        self.assertEqual(result['validation']['identity_status'], 'identity_verified')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--case':
        root = Path(sys.argv[2])
        result = run_case(json.loads((root / 'input.json').read_text(encoding='utf-8')), root)
        (root / 'result.json').write_text(json.dumps(result), encoding='utf-8')
    else:
        unittest.main()
