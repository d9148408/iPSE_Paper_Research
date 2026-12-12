"""PMC JATS full text: checks and a readable HTML copy.

NLM's PMC Article Datasets hold some articles, notably author manuscripts under
the `TDM` licence, as JATS XML and plain text without a PDF. The XML is stored
by `fulltext_store`; this module parses, judges and renders it.
"""
from html import escape
import re
import sys
import xml.etree.ElementTree as ET

import fulltext_store
from fulltext_store import (InvalidFullTextError, render_math, safe_id, id_attr, text, safe_href, local, space,
                            flat, words, comparable, document, MML, XLINK)
from research_common import SETTINGS, doi_path, safe_error
from research_identifiers import normalize_doi

KIND = 'pmc_jats_xml'
FORMAT = 'pmc-jats-xml'
VALIDATION_PREFIX = 'pmc-jats-evidence-'
VALIDATION_VERSION = VALIDATION_PREFIX + 'v1'
RENDERER_VERSION = 'pmc-jats-html-v1'
NO_BODY = 'the PMC record has no article body'
XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
HREF = '{%s}href' % XLINK
# A JATS file names its public DTD; an internal subset or entity declaration is refused.
_DOCTYPE = re.compile(rb'<!DOCTYPE\s+article\s+PUBLIC\s+"[^"<>\[\]]*"\s+"[^"<>\[\]]*"\s*>')
_INLINE = {'italic': 'i', 'bold': 'b', 'sup': 'sup', 'sub': 'sub', 'underline': 'u', 'monospace': 'code',
           'sc': 'span class="sc"', 'overline': 'span class="over"', 'strike': 's', 'roman': 'span'}
_SKIP = {'processing-meta', 'object-id', 'alt-text', 'long-desc', 'permissions', 'custom-meta-group'}
_TABLE = {'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td', 'col', 'colgroup'}
_STYLE = """
body{font:16px/1.6 Georgia,'Times New Roman',serif;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#1d1d1f}
h1{font-size:1.7rem;line-height:1.25}h2{font-size:1.3rem;margin-top:2rem}h3{font-size:1.1rem}h4,h5,h6{font-size:1rem}
.notice{font:14px/1.5 system-ui,sans-serif;background:#fff6dd;border:1px solid #e6cf8a;padding:.6rem .8rem;border-radius:6px}
.meta,.authors,.affiliations{font-family:system-ui,sans-serif;font-size:.95rem}.affiliations{color:#555}
.p{margin:.7rem 0;text-align:justify}.label{font-weight:bold}.sc{font-variant:small-caps}.over{text-decoration:overline}
.formula{margin:1rem 0;overflow-x:auto;display:flex;justify-content:space-between;gap:1rem}
figure{margin:1.4rem 0;padding:.6rem;border:1px solid #ddd;border-radius:6px;overflow-x:auto}
figcaption{font-family:system-ui,sans-serif;font-size:.92rem}.missing{color:#8a5a00;font:13px system-ui,sans-serif}
table{border-collapse:collapse;font:13px/1.4 system-ui,sans-serif;margin-top:.5rem}th,td{border:1px solid #ccc;padding:.25rem .45rem;vertical-align:top}
th{background:#f3f3f3}.tfn,.notes{font-size:.88rem;color:#444}.tfn .p{display:inline}
ol.refs{list-style:none;padding-left:0}ol.refs li{margin:.35rem 0;font-size:.92rem}.keywords{font-family:system-ui,sans-serif}
blockquote{margin:1rem 2rem;color:#333}.box{border:1px solid #ccc;padding:.5rem 1rem;margin:1rem 0}
"""


def _pmcid(value):
    value = str(value or '').strip().upper()
    return value if re.fullmatch(r'PMC\d+', value) else ('PMC' + value if re.fullmatch(r'\d+', value) else '')


def parse_xml(data: bytes):
    """Parse a PMC JATS article. Only a public DOCTYPE line is allowed; no entity is declared."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise InvalidFullTextError('PMC returned an empty XML file')
    data = bytes(data)
    if len(data) > SETTINGS['max_bytes']:
        raise InvalidFullTextError('Full-text XML exceeds configured byte limit')
    if re.search(rb'<!\s*ENTITY', data, re.I):
        raise InvalidFullTextError('Full-text XML declares an entity; it was not parsed')
    declarations = re.findall(rb'<!\s*DOCTYPE[^>]*>?', data, re.I)
    if len(declarations) > 1 or (declarations and not _DOCTYPE.search(data)):
        raise InvalidFullTextError('Full-text XML has an unsupported DTD declaration; it was not parsed')
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, RecursionError) as error:
        raise InvalidFullTextError('PMC full text is not well-formed XML: ' + safe_error(error)[:200]) from None
    if root.tag != 'article' or root.find('front/article-meta') is None:
        raise InvalidFullTextError('XML is not a JATS article')
    return root


def _ids(meta):
    found = {}
    for node in meta.findall('article-id'):
        kind, value = node.get('pub-id-type', ''), (node.text or '').strip()
        if value and kind not in found:
            found[kind] = value
    return found


def article_facts(root) -> dict:
    meta = root.find('front/article-meta')
    journal = root.find('front/journal-meta')
    ids = _ids(meta)
    body = root.find('body')
    bodies = [body] if body is not None else []
    count = lambda name: sum(1 for element in bodies for _ in element.iter(name))
    authors = []
    for contrib in meta.findall('contrib-group/contrib'):
        if contrib.get('contrib-type', 'author') != 'author':
            continue
        name = contrib.find('name')
        if name is not None:
            authors.append(' '.join(filter(None, (flat(name.find('given-names')), flat(name.find('surname'))))))
        elif contrib.find('collab') is not None:
            authors.append(flat(contrib.find('collab')))
    licence = meta.find('permissions/license')
    licence_text = ''
    if licence is not None:
        licence_text = licence.get(HREF) or licence.get('license-type') or flat(licence)[:200]
    year = next((flat(date.find('year')) for date in meta.findall('pub-date') if date.find('year') is not None), '')
    pages = '–'.join(filter(None, (flat(meta.find('fpage')), flat(meta.find('lpage'))))) or flat(meta.find('elocation-id'))
    body_words = words(bodies)
    return {
        'doi': ids.get('doi', ''), 'pmcid': _pmcid(ids.get('pmcid') or ids.get('pmc')), 'pmid': ids.get('pmid', ''),
        'manuscript_id': ids.get('manuscript-id', ''), 'title': flat(meta.find('title-group/article-title')),
        'authors': [author for author in authors if author.strip()],
        'journal': flat(journal.find('journal-title-group/journal-title')) if journal is not None else '',
        'volume': flat(meta.find('volume')), 'issue': flat(meta.find('issue')), 'pages': pages, 'year': year,
        'licence': licence_text, 'article_type': root.get('article-type', ''),
        'body': 'structured' if body_words else 'none', 'body_words': body_words,
        'paragraphs': count('p'), 'sections': count('sec'),
        'figures': sum(1 for _ in root.iter('fig')), 'tables': sum(1 for _ in root.iter('table-wrap')),
        'formulas': sum(1 for _ in root.iter('disp-formula')), 'references': sum(1 for _ in root.iter('ref')),
    }


def judge(facts: dict, expected: dict, identity: str) -> dict:
    """The DOI and PMCID the XML states decide; a conflict in either rejects it."""
    wanted_doi = normalize_doi(expected.get('doi') or (identity if re.match(r'^(?:doi:)?10\.\d+/', str(identity), re.I) else ''))
    wanted_pmcid = _pmcid(expected.get('pmcid'))
    observed_doi, observed_pmcid = normalize_doi(facts['doi']), facts['pmcid']
    doi_match = bool(wanted_doi and observed_doi and wanted_doi == observed_doi)
    pmcid_match = bool(wanted_pmcid and observed_pmcid and wanted_pmcid == observed_pmcid)
    conflict = ((wanted_doi and observed_doi and not doi_match)
                or (wanted_pmcid and observed_pmcid and not pmcid_match))
    title = str(expected.get('title') or '').strip()
    title_match = bool(title and title.upper() not in ('N/A', 'PAPER') and comparable(title) == comparable(facts['title']))
    status = 'identity_mismatch' if conflict else 'identity_verified' if doi_match or pmcid_match else 'needs_review'
    return {'structure': 'valid', 'format': FORMAT, 'identity_status': status,
            'document_kind': 'article_full_text' if facts['body'] != 'none' else 'metadata_only',
            'doi_match': doi_match, 'pmcid_match': pmcid_match, 'title_match': title_match,
            'observed_dois': [facts['doi']] if facts['doi'] else [],
            'observed_pmcids': [facts['pmcid']] if facts['pmcid'] else [],
            'author_manuscript': bool(facts['manuscript_id']),
            **{key: facts[key] for key in ('body', 'body_words', 'paragraphs', 'sections', 'figures',
                                            'tables', 'formulas', 'references')}}


def provenance(facts, source_url, context):
    manuscript = context.get('is_manuscript')
    manuscript = bool(facts['manuscript_id']) if manuscript is None else manuscript in (True, 'yes', 'true')
    return {'source': 'NLM PMC Article Datasets', 'host_type': 'repository', 'format': 'application/xml (JATS)',
            'pmcid': facts['pmcid'], 'pmc_version': context.get('version'),
            'license': context.get('license_code') or facts['licence'], 'license_code': context.get('license_code'),
            'is_manuscript': manuscript, 'is_pmc_openaccess': context.get('is_pmc_openaccess'),
            'publication_version': 'accepted' if manuscript else 'published',
            'source_md5': context.get('source_md5', ''), 'fallback_from': context.get('fallback_from', 'no_pmc_pdf'),
            'access_note': 'Public PMC copy. A TDM licence allows reading and text mining; other reuse may need permission.'}


class _Renderer:
    def __init__(self, root, facts):
        self.root, self.facts = root, facts
        self.placed, self.notes = set(), []

    def children(self, element):
        out = [text(element.text)]
        for child in element:
            out.append(self.node(child))
            out.append(text(child.tail))
        return ''.join(out)

    def node(self, element):
        name = local(element.tag)
        if space(element.tag) == MML:
            return render_math(element)
        if space(element.tag) or name in _SKIP:
            return '' if name in _SKIP else self.children(element)
        if name in _INLINE:
            tag = _INLINE[name]
            return f'<{tag}>{self.children(element)}</{tag.split()[0]}>'
        if name == 'break':
            return '<br>'
        if name == 'xref':
            target = safe_id(element.get('rid'))
            return f'<a href="#{target}">{self.children(element)}</a>' if target else self.children(element)
        if name in ('ext-link', 'uri', 'self-uri'):
            href = safe_href(element.get(HREF) or (element.text if name == 'uri' else ''))
            return (f'<a href="{escape(href)}" rel="noopener noreferrer">{self.children(element)}</a>' if href
                    else self.children(element))
        if name == 'p':
            return f'<div class="p"{id_attr(element)}>{self.children(element)}</div>'
        if name in ('sec', 'app', 'boxed-text', 'ack', 'notes', 'glossary'):
            return self.section(element, 3)
        if name == 'list':
            tag = 'ol' if element.get('list-type') in ('order', 'alpha-lower', 'alpha-upper', 'roman-lower', 'roman-upper') else 'ul'
            items = ''.join(f'<li{id_attr(item)}>{self.children(item)}</li>' for item in element if local(item.tag) == 'list-item')
            return f'<{tag}{id_attr(element)}>{items}</{tag}>'
        if name == 'disp-formula':
            label = element.find('label')
            body = ''.join(self.node(child) for child in element if local(child.tag) != 'label')
            mark = f'<span class="label">{self.children(label)}</span>' if label is not None else ''
            return f'<div class="formula"{id_attr(element)}><div>{body}</div>{mark}</div>'
        if name == 'tex-math':
            return f'<code>{text(flat(element))}</code>'
        if name == 'inline-formula':
            return self.children(element)
        if name == 'fig':
            return self.figure(element, 'Image not included in this reading copy; see the article page for figures.')
        if name in ('supplementary-material', 'media'):
            return self.figure(element, 'Supplementary file not included.')
        if name == 'table-wrap':
            return self.table(element)
        if name in ('graphic', 'inline-graphic'):
            return '<span class="missing">[image not included]</span>'
        if name == 'disp-quote':
            return f'<blockquote>{self.children(element)}</blockquote>'
        if name == 'fn':
            return self.footnote(element)
        if name == 'label':
            return f'<span class="label">{self.children(element)}</span> '
        if name == 'title':
            return f'<b>{self.children(element)}</b> '
        if name == 'name':
            return text(' '.join(filter(None, (flat(element.find('surname')), flat(element.find('given-names'))))))
        if name in ('def-list',):
            return '<dl>' + ''.join(f'<dt>{self.children(item.find("term")) if item.find("term") is not None else ""}</dt>'
                                    f'<dd>{self.children(item.find("def")) if item.find("def") is not None else ""}</dd>'
                                    for item in element.findall('def-item')) + '</dl>'
        return self.children(element)

    def heading(self, element, level, fallback=''):
        label, title = element.find('label'), element.find('title')
        content = ' '.join(part for part in (self.children(label) if label is not None else '',
                                             self.children(title) if title is not None else fallback) if part.strip())
        level = min(max(level, 2), 6)
        return f'<h{level}>{content}</h{level}>' if content.strip() else ''

    def section(self, element, level, fallback=''):
        out = [f'<section{id_attr(element)}>', self.heading(element, level, fallback)]
        for child in element:
            name = local(child.tag)
            if name in ('label', 'title'):
                continue
            out.append(self.section(child, level + 1) if name in ('sec', 'app') else self.node(child))
        out.append('</section>')
        return ''.join(out)

    def caption(self, element):
        label, caption = element.find('label'), element.find('caption')
        parts = [f'<b>{self.children(label)}</b>' if label is not None else '',
                 self.children(caption) if caption is not None else '']
        content = ' '.join(part for part in parts if part.strip())
        return f'<figcaption>{content}</figcaption>' if content else ''

    def figure(self, element, note):
        self.placed.add(safe_id(element.get('id')))
        return f'<figure{id_attr(element)}>{self.caption(element)}<div class="missing">{note}</div></figure>'

    def table(self, element):
        self.placed.add(safe_id(element.get('id')))
        out = [f'<figure class="table"{id_attr(element)}>', self.caption(element)]
        for child in element:
            name = local(child.tag)
            if name == 'table':
                out.append(self.table_markup(child))
            elif name == 'graphic' and element.find('table') is None:
                out.append('<div class="missing">Table supplied only as an image; not included.</div>')
            elif name == 'table-wrap-foot':
                out.append(f'<div class="tfn">{self.children(child)}</div>')
        out.append('</figure>')
        return ''.join(out)

    def table_markup(self, element):
        name = local(element.tag)
        if name not in _TABLE or space(element.tag):
            return self.node(element)
        attributes = ''
        for key in ('colspan', 'rowspan'):
            value = str(element.get(key) or '')
            if value.isdigit() and 1 < int(value) <= 1000:
                attributes += f' {key}="{int(value)}"'
        if name in ('th', 'td'):
            return f'<{name}{attributes}>{self.children(element)}</{name}>'
        inner = ''.join(self.table_markup(child) for child in element)
        return f'<{name}{attributes}>{inner}</{name}>' if name not in ('col',) else ''

    def footnote(self, element):
        target = safe_id(element.get('id'))
        label = element.find('label')
        mark = self.children(label) if label is not None else str(len(self.notes) + 1)
        body = ''.join(self.node(child) for child in element if local(child.tag) != 'label')
        self.notes.append(f'<li{id_attr(element)}>{body}</li>')
        return f'<sup><a href="#{target}">{mark}</a></sup>' if target else f'<sup>{mark}</sup>'

    def reference(self, ref):
        label = ref.find('label')
        lead = f'<span class="label">{self.children(label)}</span> ' if label is not None else ''
        parts = []
        for citation in ref:
            name = local(citation.tag)
            if name == 'mixed-citation':
                parts.append(self.children(citation))
            elif name in ('element-citation', 'citation'):
                parts.append(self.element_citation(citation))
        return f'<li{id_attr(ref)}>{lead}{" ".join(part for part in parts if part.strip())}</li>'

    def element_citation(self, citation):
        names = []
        for group in citation.findall('person-group') or [citation]:
            for person in group.findall('name'):
                names.append(' '.join(filter(None, (flat(person.find('surname')), flat(person.find('given-names'))))))
            names += [flat(collab) for collab in group.findall('collab')]
            if group.find('etal') is not None:
                names.append('et al.')
        pieces = [text(', '.join(name for name in names if name))]
        if citation.find('year') is not None:
            pieces.append(f'({text(flat(citation.find("year")))})')
        for field in ('article-title', 'chapter-title'):
            if citation.find(field) is not None:
                pieces.append(self.children(citation.find(field)) + '.')
        detail = []
        if citation.find('source') is not None:
            detail.append(f'<i>{self.children(citation.find("source"))}</i>')
        volume, issue = flat(citation.find('volume')), flat(citation.find('issue'))
        if volume:
            detail.append(text(volume) + (f'({text(issue)})' if issue else ''))
        first, last = flat(citation.find('fpage')), flat(citation.find('lpage'))
        if first:
            detail.append(text(first) + (f'–{text(last)}' if last else ''))
        pieces.append(', '.join(part for part in detail if part))
        doi = next((flat(pub) for pub in citation.findall('pub-id') if pub.get('pub-id-type') == 'doi'), '')
        if doi:
            pieces.append('doi:' + text(doi))
        return ' '.join(piece for piece in pieces if piece.strip())

    def document(self, source_name):
        facts, root = self.facts, self.root
        meta = root.find('front/article-meta')
        title = meta.find('title-group/article-title')
        manuscript = 'Author manuscript (accepted version), not the publisher\'s typeset article. ' if facts['manuscript_id'] else ''
        links = []
        if facts['pmcid']:
            links.append(f'<a href="https://pmc.ncbi.nlm.nih.gov/articles/{facts["pmcid"]}/">{facts["pmcid"]}</a>')
        if facts['doi']:
            links.append(f'DOI <a href="https://doi.org/{escape(doi_path(facts["doi"]))}">{text(facts["doi"])}</a>')
        notice = ('Reading copy generated from the PMC JATS XML (NLM PMC Article Datasets). ' + manuscript
                  + 'Figures, images and supplementary files are not included, and the layout differs from any PDF. '
                  + (f'Licence: {text(facts["licence"])}. ' if facts['licence'] else '')
                  + f'Source XML: {text(source_name)}. ' + ' · '.join(links))
        body = [f'<article><h1>{self.children(title) if title is not None else text(facts["title"])}</h1>']
        if facts['authors']:
            body.append('<p class="authors">' + ', '.join(text(author) for author in facts['authors']) + '</p>')
        affiliations = [text(flat(aff)) for aff in meta.iter('aff') if flat(aff)]
        if affiliations:
            body.append('<p class="affiliations">' + '<br>'.join(affiliations) + '</p>')
        detail = ', '.join(part for part in (
            f'<i>{text(facts["journal"])}</i>' if facts['journal'] else '',
            text(facts['volume']) + (f'({text(facts["issue"])})' if facts['issue'] else '') if facts['volume'] else '',
            text(facts['pages']), text(facts['year'])) if part)
        if detail:
            body.append(f'<p class="meta">{detail}</p>')
        for abstract in meta.findall('abstract'):
            kind = abstract.get('abstract-type', '')
            body.append(self.section(abstract, 2, 'Abstract' if not kind else kind.replace('-', ' ').capitalize()))
        for group in meta.findall('kwd-group'):
            keywords = [text(flat(keyword)) for keyword in group.findall('kwd')]
            if keywords:
                body.append(f'<p class="keywords"><b>Keywords:</b> {"; ".join(keywords)}</p>')
        main = root.find('body')
        if main is not None:
            for child in main:
                body.append(self.section(child, 2) if local(child.tag) == 'sec' else self.node(child))
        floats = [item for group in root.iter('floats-group') for item in group
                  if safe_id(item.get('id')) not in self.placed or not safe_id(item.get('id'))]
        if floats:
            body.append('<section><h2>Figures and tables</h2>' + ''.join(self.node(item) for item in floats) + '</section>')
        back = root.find('back')
        if back is not None:
            for child in back:
                name = local(child.tag)
                if name == 'ref-list':
                    heading = self.heading(child, 2, 'References')
                    refs = ''.join(self.reference(ref) for ref in child.iter('ref'))
                    body.append(f'<section>{heading}<ol class="refs">{refs}</ol></section>')
                elif name == 'ack':
                    body.append(self.section(child, 2, 'Acknowledgements'))
                elif name == 'app-group':
                    body.append('<h2>Appendices</h2>' + ''.join(self.section(app, 2) for app in child if local(app.tag) == 'app'))
                elif name == 'fn-group':
                    body.append('<section class="notes"><h2>Notes</h2><ol>'
                                + ''.join(f'<li{id_attr(fn)}>{self.children(fn)}</li>' for fn in child.findall('fn'))
                                + '</ol></section>')
                else:
                    body.append(self.section(child, 2) if name in ('sec', 'notes', 'glossary') else self.node(child))
        if self.notes:
            body.append('<section class="notes"><h2>Notes</h2><ol>' + ''.join(self.notes) + '</ol></section>')
        body.append('</article>')
        return document(title=facts['title'] or 'PMC article', language=root.get(XML_LANG, ''),
                        generator=RENDERER_VERSION, style=_STYLE, notice=notice, body=body)


def render_html(root, facts, source_name) -> str:
    """Render deterministic, script-free HTML; the same XML gives the same bytes."""
    return _Renderer(root, facts).document(source_name)


def save_fulltext(data: bytes, pdf_target, identity: str, source_url='', expected=None, context=None) -> dict:
    """Validate and store the XML, its sidecar and the HTML reading copy."""
    return fulltext_store.save(sys.modules[__name__], data, pdf_target, identity, source_url=source_url,
                               expected=expected, context=context)
