"""Offline regressions for the 2.2.13 PMC JATS full-text fallback and shared XML store."""
from hashlib import md5
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests

PMCID = 'PMC1234567'
DOI = '10.1000/fixture.2024.17'
TITLE = 'Nickel transport in a fixture organism'
BUCKET = 'https://pmc-oa-opendata.s3.amazonaws.com/'
DOCTYPE = ('<!DOCTYPE article PUBLIC "-//NLM//DTD JATS (Z39.96) Journal Archiving and Interchange DTD with '
           'MathML3 v1.4 20241031//EN" "JATS-archivearticle1-4-mathml3.dtd">')


def jats(doi=DOI, pmcid=PMCID, body=True, extra='', manuscript=True, doctype=DOCTYPE):
    """A synthetic JATS article in the PMC Article Datasets layout."""
    ids = (f'<article-id pub-id-type="pmcid">{pmcid}</article-id>' if pmcid else '') + \
          (f'<article-id pub-id-type="doi">{doi}</article-id>' if doi else '') + \
          ('<article-id pub-id-type="manuscript-id">NIHMS100</article-id>' if manuscript else '')
    text = (f'<body><sec id="s1"><label>1.</label><title>Introduction</title><p>Nickel <italic>uptake</italic> '
            f'<xref ref-type="bibr" rid="r1">1</xref> was measured.{extra}</p>'
            f'<disp-formula id="e1"><label>(1)</label><mml:math><mml:mfrac><mml:mi>a</mml:mi><mml:mn>2</mml:mn>'
            f'</mml:mfrac></mml:math></disp-formula>'
            f'<table-wrap id="t1"><label>Table 1</label><caption><p>Rates.</p></caption><table><thead><tr><th>A</th>'
            f'<th>B</th></tr></thead><tbody><tr><td colspan="2">both</td></tr></tbody></table></table-wrap>'
            f'</sec></body>') if body else ''
    return f'''<?xml version="1.0" encoding="UTF-8"?>
{doctype}<article xmlns:mml="http://www.w3.org/1998/Math/MathML" xmlns:xlink="http://www.w3.org/1999/xlink" xml:lang="en" article-type="research-article">
<processing-meta base-tagset="archiving"/><front><journal-meta><journal-title-group><journal-title>Fixture Journal</journal-title>
</journal-title-group></journal-meta><article-meta>{ids}<title-group><article-title>{TITLE}</article-title></title-group>
<contrib-group><contrib contrib-type="author"><name><surname>Doe</surname><given-names>Jane</given-names></name></contrib>
</contrib-group><aff id="a1">Fixture Institute</aff><pub-date><year>2024</year></pub-date><volume>9</volume><fpage>1</fpage>
<lpage>9</lpage><abstract><p>Short abstract.</p></abstract></article-meta></front>{text}
<back><ref-list><title>References</title><ref id="r1"><label>1</label><element-citation><person-group>
<name><surname>Smith</surname><given-names>A</given-names></name></person-group><article-title>Prior work</article-title>
<source>J Fixture</source><year>2001</year><volume>3</volume><fpage>1</fpage><lpage>5</lpage></element-citation></ref>
</ref-list></back><floats-group><fig id="f1"><label>Figure 1</label><caption><p>A fixture figure.</p></caption>
<graphic xlink:href="nihms-f1.jpg"/></fig></floats-group></article>'''.encode('utf-8')


def response(body=b'', status=200, headers=None, url='https://fixture.invalid/'):
    reply = requests.Response()
    reply.status_code = status
    reply._content = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    reply._content_consumed = True
    reply.headers.update(headers or {})
    reply.url = url
    return reply


class PmcFullTextXml(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', self.folder / '.env'))
        env_loader.ENV_FILE.write_text('', encoding='utf-8')
        for key in env_loader.CONFIG_KEYS:
            os.environ.pop(key, None)
        self.stack.enter_context(patch.object(requests.sessions.Session, 'request',
                                              side_effect=AssertionError('Unexpected network')))
        self.stdout = self.stack.enter_context(contextlib.redirect_stdout(StringIO()))
        self.stack.enter_context(contextlib.redirect_stderr(StringIO()))
        self.common, cli = self.module('research_common'), self.module('research_cli')
        for state in (self.common._RETRY_NOT_BEFORE, self.common.DOWNLOAD_RESULTS, self.common.DEFERRED_RETRIES,
                      cli.STATE, cli.METADATA):
            state.clear()
            self.addCleanup(state.clear)
        self.stack.enter_context(patch.dict(self.common.SETTINGS))
        self.store, self.pmc = self.module('fulltext_store'), self.module('pmc_fulltext')
        self.out = self.folder / 'papers'
        self.calls = []

    def module(self, name):
        return importlib.import_module(name)

    def bucket(self, xml=None, metadata=None, unpaywall=None, idconv=None):
        """The PMC Article Datasets bucket (and optionally Unpaywall/ID converter) as fixtures."""
        xml = jats() if xml is None else xml
        meta = {'pmcid': PMCID, 'version': 1, 'doi': DOI, 'is_pmc_openaccess': False, 'is_manuscript': True,
                'license_code': 'TDM', 'pdf_url': None,
                'xml_url': f's3://pmc-oa-opendata/{PMCID}.1/{PMCID}.1.xml?md5={md5(xml).hexdigest()}',
                **(metadata or {})}

        def get(url, **kwargs):
            self.calls.append(url)
            if url == BUCKET:
                return response(b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false'
                                b'</IsTruncated><CommonPrefixes><Prefix>' + PMCID.encode() + b'.1/</Prefix></CommonPrefixes>'
                                b'</ListBucketResult>')
            if url == f'{BUCKET}metadata/{PMCID}.1.json':
                return response(meta)
            if url == f'{BUCKET}{PMCID}.1/{PMCID}.1.xml':
                return response(xml, headers={'Content-Type': 'application/xml'})
            if url.startswith('https://api.unpaywall.org/') and unpaywall is not None:
                return response(unpaywall)
            if 'idconv' in url and idconv is not None:
                return response(idconv)
            raise AssertionError('Unexpected URL ' + url)
        return patch.object(self.common, 'safe_get', side_effect=get)

    def target(self, identity='doi:' + DOI):
        return self.common.pdf_path(self.out, TITLE, identity)

    # Retrieval through the shared helper
    def test_tdm_manuscript_without_pdf_is_saved_as_xml(self):
        with self.bucket():
            self.assertFalse(self.common.download_pmc_pdf(PMCID, self.target(), expected_doi=DOI))
            self.assertTrue(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        xml_path = self.target().with_suffix('.xml')
        record = json.loads(xml_path.with_suffix('.xml.json').read_text(encoding='utf-8'))
        self.assertEqual(record['kind'], 'pmc_jats_xml')
        self.assertEqual(record['validation']['identity_status'], 'identity_verified')
        self.assertTrue(record['validation']['doi_match'] and record['validation']['pmcid_match'])
        self.assertEqual(record['provenance']['publication_version'], 'accepted')
        self.assertEqual(record['provenance']['license'], 'TDM')
        self.assertEqual(xml_path.read_bytes(), jats())
        html = xml_path.with_suffix('.html').read_text(encoding='utf-8')
        self.assertIn('Author manuscript (accepted version)', html)
        self.assertIn('Introduction', html)

    def test_md5_mismatch_is_refused(self):
        with self.bucket(metadata={'xml_url': f's3://pmc-oa-opendata/{PMCID}.1/{PMCID}.1.xml?md5=' + '0' * 32}):
            self.assertFalse(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.assertFalse(self.target().with_suffix('.xml').exists())
        self.assertIn('MD5', self.stdout.getvalue())

    def test_xml_path_of_another_article_is_refused(self):
        with self.bucket(metadata={'xml_url': 's3://pmc-oa-opendata/PMC9.1/PMC9.1.xml'}):
            self.assertFalse(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.assertNotIn(f'{BUCKET}PMC9.1/PMC9.1.xml', self.calls)

    def test_xml_naming_another_doi_is_refused(self):
        other = jats(doi='10.1000/other.9')
        with self.bucket(xml=other, metadata={'doi': DOI}):
            self.assertFalse(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.assertIn('different DOI', self.stdout.getvalue())
        self.assertFalse(self.out.exists() and any(self.out.glob('*.xml')))

    def test_metadata_naming_another_doi_is_refused_before_download(self):
        with self.bucket(metadata={'doi': '10.1000/other.9'}):
            self.assertFalse(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.assertNotIn(f'{BUCKET}{PMCID}.1/{PMCID}.1.xml', self.calls)

    def test_version_policy_published_refuses_a_manuscript(self):
        self.common.SETTINGS['version_policy'] = 'published'
        with self.bucket():
            self.assertFalse(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.assertIn('--version-policy', self.stdout.getvalue())

    def test_stored_xml_is_reused_without_network(self):
        with self.bucket():
            self.assertTrue(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        self.calls.clear()
        with patch.object(self.common, 'safe_get', side_effect=AssertionError('no request expected')):
            self.assertTrue(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))

    # Provider routes
    def test_pubmed_tries_pmc_xml_after_the_pdf(self):
        pubmed = self.module('pubmed_search')
        paper = {'title': TITLE, 'pmid': '42', 'pmc_id': PMCID, 'doi': DOI}
        with self.bucket(), patch.object(self.common, 'download_oa_fallback', return_value=False) as fallback:
            self.assertTrue(pubmed.download_pdf(paper, self.out))
        fallback.assert_not_called()
        result = self.common.DOWNLOAD_RESULTS[-1]
        self.assertTrue(result['success'])
        artifact, = result['artifacts']
        self.assertEqual((artifact['artifact_kind'], artifact['format']), ('fulltext_xml', 'pmc-jats-xml'))
        self.assertTrue(Path(artifact['readable_html']).is_file())

    def test_oa_fallback_prefers_an_unpaywall_pdf_over_pmc_xml(self):
        os.environ['UNPAYWALL_EMAIL'] = 'reader@example.invalid'
        unpaywall = {'doi': DOI, 'is_oa': True, 'oa_locations': [
            {'url_for_pdf': 'https://publisher.invalid/a.pdf', 'version': 'publishedVersion', 'host_type': 'publisher'},
            {'url_for_landing_page': f'https://pmc.ncbi.nlm.nih.gov/articles/{PMCID}/', 'version': 'acceptedVersion'}]}
        with self.bucket(unpaywall=unpaywall) as get:
            original = get.side_effect

            def with_pdf(url, **kwargs):
                if url == 'https://publisher.invalid/a.pdf':
                    self.calls.append(url)
                    return response(b'%PDF-1.7', headers={'Content-Type': 'application/pdf'}, url=url)
                return original(url, **kwargs)
            get.side_effect = with_pdf
            with patch.object(self.common, 'save_pdf', return_value={}) as save:
                self.assertTrue(self.common.download_oa_fallback(DOI, TITLE, self.out))
        save.assert_called_once()
        self.assertNotIn(f'{BUCKET}{PMCID}.1/{PMCID}.1.xml', self.calls)

    def test_oa_fallback_ends_with_pmc_xml(self):
        os.environ['UNPAYWALL_EMAIL'] = 'reader@example.invalid'
        unpaywall = {'doi': DOI, 'is_oa': True, 'oa_locations': [
            {'url_for_landing_page': f'https://pmc.ncbi.nlm.nih.gov/articles/{PMCID}/', 'version': 'acceptedVersion'}]}
        idconv = {'records': [{'doi': DOI, 'pmcid': PMCID}]}
        with self.bucket(unpaywall=unpaywall, idconv=idconv):
            self.assertTrue(self.common.download_oa_fallback(DOI, TITLE, self.out))
        self.assertTrue(self.target().with_suffix('.xml').is_file())

    def test_oa_fallback_finds_the_pmcid_through_the_id_converter(self):
        os.environ['UNPAYWALL_EMAIL'] = 'reader@example.invalid'
        unpaywall = {'doi': DOI, 'is_oa': True, 'oa_locations': []}
        idconv = {'records': [{'doi': DOI, 'pmcid': PMCID}]}
        with self.bucket(unpaywall=unpaywall, idconv=idconv):
            self.assertTrue(self.common.download_oa_fallback(DOI, TITLE, self.out))
        record = json.loads(self.target().with_suffix('.xml.json').read_text(encoding='utf-8'))
        self.assertEqual(record['requested_id'], 'doi:' + DOI)

    def test_oa_fallback_still_tries_xml_when_the_id_converter_fails(self):
        os.environ['UNPAYWALL_EMAIL'] = 'reader@example.invalid'
        unpaywall = {'doi': DOI, 'is_oa': True, 'oa_locations': [
            {'url_for_landing_page': f'https://europepmc.org/articles/{PMCID}', 'version': 'acceptedVersion'}]}
        with self.bucket(unpaywall=unpaywall) as get:
            original = get.side_effect

            def failing_idconv(url, **kwargs):
                if 'idconv' in url:
                    raise requests.ConnectionError('fixture outage')
                return original(url, **kwargs)
            get.side_effect = failing_idconv
            self.assertTrue(self.common.download_oa_fallback(DOI, TITLE, self.out))
        self.assertIn('fixture outage', self.stdout.getvalue())
        self.assertTrue(self.target().with_suffix('.xml').is_file())

    def test_batch_reuses_intact_pmc_xml_results(self):
        batch, pubmed = self.module('paper_research'), self.module('pubmed_search')
        paper = {'title': TITLE, 'pmid': '42', 'pmc_id': PMCID, 'doi': DOI}
        with self.bucket():
            pubmed.download_pdf(paper, self.out)
        job = {'status': 'ok', 'result': {'exit_code': 0, 'downloads': [self.common.DOWNLOAD_RESULTS[-1]]}}
        self.assertTrue(batch.reusable(job, True))
        Path(self.common.DOWNLOAD_RESULTS[-1]['artifacts'][0]['artifact']).write_bytes(jats(extra=' changed'))
        self.assertFalse(batch.reusable(job, True))

    # Parsing, identity and HTML
    def test_declarations_beyond_a_public_doctype_are_refused(self):
        P = self.pmc
        for data in (jats(doctype='<!DOCTYPE article [<!ENTITY x "y">]>'),
                     jats(doctype='<!DOCTYPE article SYSTEM "file:///etc/passwd">'),
                     b'<html/>', b'<article/>', b'', b'<unclosed'):
            with self.subTest(data=data[:60]), self.assertRaises(self.store.InvalidFullTextError):
                P.parse_xml(data)
        self.assertEqual(P.parse_xml(jats()).tag, 'article')

    def test_identity_rules(self):
        P = self.pmc
        facts = P.article_facts(P.parse_xml(jats()))
        self.assertEqual(P.judge(facts, {'doi': DOI, 'pmcid': PMCID}, 'x')['identity_status'], 'identity_verified')
        self.assertEqual(P.judge(facts, {'pmcid': PMCID}, 'pmid:42')['identity_status'], 'identity_verified')
        self.assertEqual(P.judge(facts, {'pmcid': 'PMC9'}, 'pmid:42')['identity_status'], 'identity_mismatch')
        self.assertEqual(P.judge(facts, {}, 'pmid:42')['identity_status'], 'needs_review')
        no_ids = P.article_facts(P.parse_xml(jats(doi='', pmcid='')))
        self.assertEqual(P.judge(no_ids, {'doi': DOI, 'pmcid': PMCID}, 'x')['identity_status'], 'needs_review')
        empty = P.article_facts(P.parse_xml(jats(body=False)))
        self.assertFalse(self.store.usable(P.judge(empty, {'doi': DOI}, 'x')))

    def test_html_is_script_free_and_deterministic(self):
        P = self.pmc
        hostile = ('<ext-link xlink:href="javascript:alert(1)">bad</ext-link>&lt;script&gt;x&lt;/script&gt;'
                   '<ext-link xlink:href="https://example.invalid/d">data</ext-link>'
                   '<mml:math><mml:mi onclick="y" mathvariant="bold">z</mml:mi></mml:math>')
        root = P.parse_xml(jats(extra=hostile))
        html = P.render_html(root, P.article_facts(root), 'a.xml')
        self.assertEqual(html, P.render_html(root, P.article_facts(root), 'a.xml'))
        for forbidden in ('<script', 'javascript:', 'onclick', '<img', 'src='):
            self.assertNotIn(forbidden, html.lower())
        for expected in ("default-src 'none'", '<a href="https://example.invalid/d" rel="noopener noreferrer">data</a>',
                         '<mi mathvariant="bold">z</mi>', '<td colspan="2">both</td>', '<a href="#r1">1</a>',
                         'Image not included', 'Smith A', f'https://pmc.ncbi.nlm.nih.gov/articles/{PMCID}/'):
            self.assertIn(expected, html)

    # Shared store
    def test_unknown_sidecar_kind_is_never_reused(self):
        with self.bucket():
            self.assertTrue(self.common.download_pmc_xml(PMCID, self.target(), expected_doi=DOI))
        sidecar = self.target().with_suffix('.xml.json')
        record = json.loads(sidecar.read_text(encoding='utf-8'))
        sidecar.write_text(json.dumps({**record, 'kind': 'unknown_xml'}), encoding='utf-8')
        self.assertIsNone(self.store.fulltext_record(self.target().with_suffix('.xml')))
        sidecar.write_text(json.dumps({**record, 'validation_version': 'elsevier-xml-evidence-v1'}), encoding='utf-8')
        self.assertIsNone(self.store.fulltext_record(self.target().with_suffix('.xml')))

    def test_elsevier_handler_is_unchanged_on_the_shared_store(self):
        elsevier = self.module('elsevier_fulltext')
        self.assertIs(elsevier.InvalidFullTextError, self.store.InvalidFullTextError)
        self.assertEqual((elsevier.KIND, elsevier.VALIDATION_VERSION), ('elsevier_fulltext_xml', 'elsevier-xml-evidence-v1'))
        self.assertEqual(self.store.handler('elsevier_fulltext_xml'), elsevier)


if __name__ == '__main__':
    unittest.main()
