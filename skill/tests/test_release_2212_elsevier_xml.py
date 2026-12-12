"""Offline regressions for the 2.2.12 Elsevier full-text XML fallback."""
from pathlib import Path
import contextlib
import importlib
from io import StringIO
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import env_loader
import requests

DOI = '10.1016/j.fixture.2024.001'
TITLE = 'Solubility of fixture sulfate in acidic solutions'
PREVIEW = 'WARNING - Response limited to first page because requestor not entitled to resource'
NAMESPACES = ('xmlns="http://www.elsevier.com/xml/svapi/article/dtd" '
              'xmlns:ce="http://www.elsevier.com/xml/common/dtd" xmlns:ja="http://www.elsevier.com/xml/ja/dtd" '
              'xmlns:xocs="http://www.elsevier.com/xml/xocs/dtd" '
              'xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/" '
              'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:sb="http://www.elsevier.com/xml/common/struct-bib/dtd" '
              'xmlns:cals="http://www.elsevier.com/xml/common/cals/dtd" xmlns:mml="http://www.w3.org/1998/Math/MathML" '
              'xmlns:xlink="http://www.w3.org/1999/xlink"')


def article(doi=DOI, title=TITLE, body=True, extra='', stage='S300', raw=''):
    """A synthetic full-text response in the Elsevier article API layout."""
    text = (f'<ja:body><ce:sections><ce:section id="s1"><ce:label>1</ce:label>'
            f'<ce:section-title>Introduction</ce:section-title>'
            f'<ce:para id="p1">NiSO<ce:inf>4</ce:inf> dissolves <ce:italic>slowly</ce:italic> '
            f'<ce:cross-ref refid="b1">[1]</ce:cross-ref>.<ce:float-anchor refid="t1"/>{extra}</ce:para>'
            f'<ce:display><ce:formula id="e1"><ce:label>(1)</ce:label><mml:math><mml:mfenced>'
            f'<mml:mi>x</mml:mi><mml:mn>2</mml:mn></mml:mfenced></mml:math></ce:formula></ce:display>'
            f'</ce:section></ce:sections></ja:body>') if body else ''
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<full-text-retrieval-response {NAMESPACES}><coredata>
<prism:doi>{doi}</prism:doi><dc:title>{title}</dc:title><prism:publicationName>Fixture Journal</prism:publicationName>
<prism:volume>12</prism:volume><prism:pageRange>1-9</prism:pageRange><prism:coverDate>2024-01-01</prism:coverDate>
<dc:creator>Doe, J.</dc:creator><openaccess>0</openaccess><openaccessUserLicense/></coredata>
<originalText><xocs:doc><xocs:meta><xocs:item-stage>{stage}</xocs:item-stage>{raw}</xocs:meta><xocs:serial-item>
<ja:article xml:lang="en"><ce:floats>
<ce:table id="t1"><ce:label>Table 1</ce:label><ce:caption><ce:simple-para>Fixture values.</ce:simple-para></ce:caption>
<cals:tgroup cols="2"><cals:colspec colname="col1"/><cals:colspec colname="col2"/>
<cals:thead><cals:row><ce:entry>A</ce:entry><ce:entry>B</ce:entry></cals:row></cals:thead>
<cals:tbody><cals:row><ce:entry namest="col1" nameend="col2">spanning</ce:entry></cals:row></cals:tbody></cals:tgroup></ce:table>
<ce:figure id="f1"><ce:label>Fig. 1</ce:label><ce:caption><ce:simple-para>Fixture figure.</ce:simple-para></ce:caption>
<ce:link locator="gr1"/></ce:figure></ce:floats>
<ja:head><ce:title>{title}</ce:title><ce:author-group><ce:author><ce:given-name>Jane</ce:given-name>
<ce:surname>Doe</ce:surname></ce:author><ce:affiliation><ce:textfn>Fixture University</ce:textfn></ce:affiliation>
</ce:author-group><ce:abstract class="author"><ce:section-title>Abstract</ce:section-title><ce:abstract-sec>
<ce:simple-para>Short abstract.</ce:simple-para></ce:abstract-sec></ce:abstract></ja:head>{text}
<ja:tail><ce:bibliography><ce:section-title>References</ce:section-title><ce:bibliography-sec>
<ce:bib-reference id="b1"><ce:label>[1]</ce:label><sb:reference><sb:contribution><sb:authors><sb:author>
<ce:given-name>A.</ce:given-name><ce:surname>Smith</ce:surname></sb:author></sb:authors><sb:title>
<sb:maintitle>Prior work</sb:maintitle></sb:title></sb:contribution><sb:host><sb:issue><sb:series><sb:title>
<sb:maintitle>J. Fixture</sb:maintitle></sb:title><sb:volume-nr>3</sb:volume-nr></sb:series><sb:date>2001</sb:date>
</sb:issue><sb:pages><sb:first-page>1</sb:first-page><sb:last-page>5</sb:last-page></sb:pages></sb:host>
</sb:reference></ce:bib-reference></ce:bibliography-sec></ce:bibliography></ja:tail>
</ja:article></xocs:serial-item></xocs:doc></originalText></full-text-retrieval-response>'''.encode('utf-8')


def response(body=b'', status=200, headers=None, url='https://api.elsevier.com/content/article/doi/fixture'):
    reply = requests.Response()
    reply.status_code = status
    reply._content = body if isinstance(body, bytes) else body.encode('utf-8')
    reply._content_consumed = True
    reply.headers.update(headers or {})
    reply.url = url
    return reply


class ElsevierFullTextXml(unittest.TestCase):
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
        self.elsevier = self.module('elsevier_search')
        self.fulltext = self.module('elsevier_fulltext')
        self.stack.enter_context(patch.object(self.elsevier, 'API_KEY', 'fixture-key'))
        self.oa = self.stack.enter_context(patch.object(self.common, 'download_oa_fallback', return_value=False))
        self.out = self.folder / 'papers'
        self.calls = []

    def module(self, name):
        return importlib.import_module(name)

    def api(self, xml=None, status=200, xml_headers=None, pdf_status=PREVIEW):
        """Elsevier answers: a PDF (first page only by default) and an XML reply."""
        def get(url, **kwargs):
            self.calls.append((url, kwargs))
            if kwargs['headers']['Accept'] == 'application/pdf':
                return response(b'%PDF-1.7 preview', headers={'Content-Type': 'application/pdf', 'X-ELS-Status': pdf_status})
            return response(xml if xml is not None else article(), status=status,
                            headers=xml_headers or {'Content-Type': 'text/xml;charset=UTF-8', 'X-ELS-Status': 'OK'})
        return patch.object(self.elsevier, 'safe_get', side_effect=get)

    def download(self):
        return self.elsevier.download_pdf(DOI, TITLE, self.out)

    def last(self):
        return self.common.DOWNLOAD_RESULTS[-1]

    # Retrieval
    def test_first_page_pdf_falls_back_to_full_text_xml(self):
        with self.api():
            self.assertTrue(self.download())
        url, kwargs = self.calls[-1]
        self.assertEqual(url, 'https://api.elsevier.com/content/article/doi/' + DOI)
        self.assertEqual(kwargs['params'], {'view': 'FULL'})
        self.assertEqual(kwargs['headers'], {'X-ELS-APIKey': 'fixture-key', 'Accept': 'text/xml'})
        result = self.last()
        self.assertTrue(result['success'])
        self.assertEqual([attempt['source'] for attempt in result['attempts']], ['download_fulltext_xml', 'download_pdf'])
        artifact, = result['artifacts']
        self.assertEqual(artifact['artifact_kind'], 'fulltext_xml')
        self.assertEqual(artifact['validation']['identity_status'], 'identity_verified')
        self.assertEqual(artifact['provenance']['publication_version'], 'published')
        self.assertEqual(artifact['provenance']['fallback_from'], 'pdf_first_page_only')
        self.assertEqual(result['resolved_id'], 'doi:' + DOI)
        xml_path, html_path = Path(artifact['artifact']), Path(artifact['readable_html'])
        self.assertEqual(xml_path.read_bytes(), article())
        self.assertTrue(xml_path.with_suffix('.xml.json').is_file())
        self.assertIn('Introduction', html_path.read_text(encoding='utf-8'))
        self.assertEqual(list(self.out.glob('*.pdf')), [])
        self.oa.assert_not_called()

    def test_unentitled_full_view_is_unavailable_and_oa_fallback_runs(self):
        headers = {'Content-Type': 'text/xml;charset=UTF-8',
                   'X-ELS-Status': 'INVALID_INPUT - View parameter specified in request is not valid'}
        with self.api(xml=b'<service-error/>', status=400, xml_headers=headers):
            self.assertFalse(self.download())
        self.assertEqual([(attempt['source'], attempt['success']) for attempt in self.last()['attempts']],
                         [('download_fulltext_xml', False), ('download_pdf', False), ('OA fallback', False)])
        self.oa.assert_called_once()
        self.assertEqual(list(self.out.glob('*')) if self.out.exists() else [], [])

    def test_abstract_only_xml_is_not_saved(self):
        with self.api(xml=article(body=False)):
            self.assertFalse(self.download())
        self.assertIn('no article body', self.last()['attempts'][0]['reason'])
        self.assertEqual(list(self.out.glob('*.xml')), [])

    def test_xml_of_another_doi_is_rejected(self):
        with self.api(xml=article(doi='10.1016/j.other.2024.009')):
            self.assertFalse(self.download())
        self.assertIn('different DOI', self.last()['attempts'][0]['reason'])
        self.assertEqual(list(self.out.glob('*')), [])

    def test_full_pdf_is_still_saved_as_pdf_without_xml_request(self):
        with self.api(pdf_status='OK'), patch.object(self.elsevier, 'save_pdf') as save:
            self.assertTrue(self.download())
        save.assert_called_once()
        self.assertEqual(len(self.calls), 1)

    def test_xml_needs_the_api_key(self):
        with self.api(), patch.object(self.elsevier, 'API_KEY', ''):
            self.assertFalse(self.download())
        self.assertIn('ELSEVIER_API_KEY', self.last()['attempts'][0]['reason'])

    def test_version_policy_applies_to_xml(self):
        self.common.SETTINGS['version_policy'] = 'accepted'
        with self.api():
            self.assertFalse(self.download())
        self.assertIn('--version-policy', self.last()['attempts'][0]['reason'])
        self.oa.assert_called_once()

    def test_accepted_manuscript_stage_is_recorded_as_accepted(self):
        self.common.SETTINGS['version_policy'] = 'accepted'
        with self.api(xml=article(stage='S100')):
            self.assertTrue(self.download())
        self.assertEqual(self.last()['artifacts'][0]['provenance']['publication_version'], 'accepted')

    def test_xml_without_a_stated_doi_needs_review(self):
        with self.api(xml=article(doi='')):
            self.assertTrue(self.download())
        artifact = self.last()['artifacts'][0]
        self.assertEqual(artifact['validation']['identity_status'], 'needs_review')
        self.assertTrue(artifact['validation']['title_match'])
        self.assertEqual(self.last()['resolved_id'], '')

    def test_scrapling_route_also_falls_back_to_xml(self):
        import curl_cffi.requests as cffi
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response(b'%PDF-1.7 preview', headers={
            'Content-Type': 'application/pdf', 'X-ELS-Status': PREVIEW})
        with patch.object(cffi, 'Session', return_value=session), self.api():
            self.assertTrue(self.elsevier.download_pdf_scrapling(DOI, TITLE, self.out))
        self.assertEqual(self.last()['artifacts'][0]['artifact_kind'], 'fulltext_xml')
        self.assertIn('首頁預覽', self.stdout.getvalue())

    def test_pii_only_scrapling_preview_has_no_xml_fallback(self):
        import curl_cffi.requests as cffi
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = response(b'%PDF-1.7 preview', headers={
            'Content-Type': 'application/pdf', 'X-ELS-Status': PREVIEW})
        with patch.object(cffi, 'Session', return_value=session), self.api():
            self.assertFalse(self.elsevier.download_pdf_scrapling('', TITLE, self.out, pii='S1234567890123456'))
        self.assertEqual(self.calls, [])

    # Reuse and evidence
    def test_stored_xml_is_reused_without_network_and_html_restored(self):
        with self.api():
            self.assertTrue(self.download())
        html = Path(self.last()['artifacts'][0]['readable_html'])
        original = html.read_bytes()
        html.unlink()
        with patch.object(self.elsevier, 'safe_get', side_effect=AssertionError('no request expected')):
            self.assertTrue(self.download())
        artifact = self.last()['artifacts'][0]
        self.assertTrue(artifact['cache_hit'])
        self.assertEqual(html.read_bytes(), original)

    def test_changed_xml_is_not_reused(self):
        with self.api():
            self.assertTrue(self.download())
        xml_path = Path(self.last()['artifacts'][0]['artifact'])
        xml_path.write_bytes(article(extra=' edited'))
        self.assertIsNone(self.fulltext.fulltext_record(xml_path))
        self.calls.clear()
        with self.api():
            self.assertTrue(self.download())
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.last()['artifacts'][0]['cache_hit'])
        self.assertEqual(xml_path.read_bytes(), article())
        kept = list(self.out.glob('*.previous-*.xml'))
        self.assertEqual([path.read_bytes() for path in kept], [article(extra=' edited')])

    def test_batch_reuses_only_intact_xml_results(self):
        batch = self.module('paper_research')
        with self.api():
            self.assertTrue(self.download())
        job = {'status': 'ok', 'result': {'exit_code': 0, 'downloads': [self.last()]}}
        self.assertTrue(batch.reusable(job, True))
        html = Path(self.last()['artifacts'][0]['readable_html'])
        html.unlink()
        self.assertFalse(batch.reusable(job, True))
        with self.api():
            self.download()
        job = {'status': 'ok', 'result': {'exit_code': 0, 'downloads': [self.last()]}}
        Path(self.last()['artifacts'][0]['artifact']).write_bytes(article(extra=' changed'))
        self.assertFalse(batch.reusable(job, True))

    def test_summary_names_xml_results(self):
        def main():
            with self.api():
                self.download()
        self.common.run_cli(main)
        self.assertIn('1/1 articles succeeded (1 as full-text XML with an HTML reading copy, not PDF)',
                      self.stdout.getvalue())

    # Parsing and HTML
    def test_declarations_and_foreign_documents_are_refused(self):
        F = self.fulltext
        for data in (b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', b'<html><body/></html>', b'<unclosed', b''):
            with self.subTest(data=data), self.assertRaises(F.InvalidFullTextError):
                F.parse_xml(data)

    def test_html_is_script_free_and_deterministic(self):
        F = self.fulltext
        hostile = ('<ce:inter-ref xlink:href="javascript:alert(1)">bad link</ce:inter-ref>'
                   '&lt;script&gt;alert(2)&lt;/script&gt;<script xmlns="http://www.w3.org/1999/xhtml">evil()</script>'
                   '<ce:inter-ref xlink:href="https://example.invalid/data">data set</ce:inter-ref>'
                   '<mml:math><mml:mi href="javascript:x" onclick="y" mathvariant="bold">z</mml:mi></mml:math>')
        root = F.parse_xml(article(extra=hostile))
        html = F.render_html(root, F.article_facts(root), 'fixture.xml')
        self.assertEqual(html, F.render_html(root, F.article_facts(root), 'fixture.xml'))
        lowered = html.lower()
        for forbidden in ('<script', 'javascript:', 'onclick', '<img', 'src='):
            self.assertNotIn(forbidden, lowered)
        self.assertIn("content=\"default-src 'none'; style-src 'unsafe-inline'\"", html)
        self.assertIn('&lt;script&gt;alert(2)&lt;/script&gt;', html)
        self.assertIn('<a href="https://example.invalid/data" rel="noopener noreferrer">data set</a>', html)
        self.assertIn('<mi mathvariant="bold">z</mi>', html)
        self.assertIn('NiSO<sub>4</sub>', html)
        self.assertIn('<td colspan="2">spanning</td>', html)
        self.assertIn('<mo fence="true">(</mo><mi>x</mi><mo separator="true">,</mo><mn>2</mn><mo fence="true">)</mo>', html)
        self.assertIn('Image not included', html)
        self.assertIn('Smith', html)
        self.assertIn('href="https://doi.org/10.1016/j.fixture.2024.001"', html)

    def test_raw_text_article_is_rendered(self):
        F = self.fulltext
        raw = '<xocs:rawtext>Scanned article text from an old volume.</xocs:rawtext>'
        root = F.parse_xml(article(body=False, raw=raw))
        facts = F.article_facts(root)
        validation = F.judge(facts, {'doi': DOI}, 'doi:' + DOI)
        self.assertTrue(F.usable(validation))
        self.assertEqual(validation['body'], 'raw_text')
        self.assertIn('Scanned article text', F.render_html(root, facts, 'raw.xml'))

    def test_existing_pdf_backup_keeps_its_suffix(self):
        common = self.common
        path = self.folder / 'article.pdf'
        path.write_bytes(b'old')
        common._preserve_replaced(path, b'new')
        self.assertEqual([p.suffix for p in self.folder.glob('article.previous-*')], ['.pdf'])


if __name__ == '__main__':
    unittest.main()
