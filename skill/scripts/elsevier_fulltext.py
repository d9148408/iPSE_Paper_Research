"""Elsevier full-text XML: checks, a readable HTML copy and stored evidence.

The Elsevier article API may serve a subscribed article's full text as XML while
its PDF answer is limited to the first page. The XML is kept byte for byte; the
HTML beside it is a derived reading copy that has no figures or images.
"""
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
import json
import re
import tempfile
import xml.etree.ElementTree as ET

from research_common import (ResearchError, SETTINGS, _ARTICLE_CONTEXT, _DOWNLOAD_ARTIFACTS, _atomic_write,
                             _cleanup_temporary, _preserve_replaced, _replace_file, doi_path, safe_data,
                             safe_error, version_allowed)
from research_identifiers import normalize_doi

KIND = 'elsevier_fulltext_xml'
VALIDATION_VERSION = 'elsevier-xml-evidence-v1'
RENDERER_VERSION = 'elsevier-xml-html-v1'
FORMAT = 'elsevier-fulltext-xml'

NS = {
    'sv': 'http://www.elsevier.com/xml/svapi/article/dtd',
    'ce': 'http://www.elsevier.com/xml/common/dtd',
    'ja': 'http://www.elsevier.com/xml/ja/dtd',
    'xocs': 'http://www.elsevier.com/xml/xocs/dtd',
    'prism': 'http://prismstandard.org/namespaces/basic/2.0/',
    'dc': 'http://purl.org/dc/elements/1.1/',
    'sb': 'http://www.elsevier.com/xml/common/struct-bib/dtd',
    'mml': 'http://www.w3.org/1998/Math/MathML',
    'xlink': 'http://www.w3.org/1999/xlink',
}
CE, JA, SB, MML = NS['ce'], NS['ja'], NS['sb'], NS['mml']
XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
# Final stages of an Elsevier item; S100 is the accepted manuscript.
_STAGES = {'S100': 'accepted', 'S200': 'published', 'S250': 'published', 'S300': 'published', 'S350': 'published'}


class InvalidFullTextError(ResearchError):
    """The XML is not a usable full text of the requested article."""


def _local(tag):
    return tag.rpartition('}')[2] if isinstance(tag, str) else ''


def _space(tag):
    return tag[1:].partition('}')[0] if isinstance(tag, str) and tag.startswith('{') else ''


def _flat(element):
    return ' '.join(''.join(element.itertext()).split()) if element is not None else ''


def _words(elements):
    return sum(len(''.join(element.itertext()).split()) for element in elements)


def _comparable(text):
    return re.sub(r'[\W_]+', '', str(text or '').casefold())


def parse_xml(data: bytes):
    """Parse an Elsevier full-text response; no DTD or entity declaration is accepted."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise InvalidFullTextError('Elsevier returned an empty full-text response')
    if len(data) > SETTINGS['max_bytes']:
        raise InvalidFullTextError('Full-text XML exceeds configured byte limit')
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)', bytes(data), re.I):
        raise InvalidFullTextError('Full-text XML declares a DTD or entity; it was not parsed')
    try:
        root = ET.fromstring(bytes(data))
    except (ET.ParseError, RecursionError) as error:
        raise InvalidFullTextError('Elsevier full text is not well-formed XML: ' + safe_error(error)[:200]) from None
    if root.tag != '{%s}full-text-retrieval-response' % NS['sv']:
        raise InvalidFullTextError('Response is not an Elsevier full-text retrieval document')
    return root


def article_facts(root) -> dict:
    """Bibliographic facts and body counts of a parsed full-text response."""
    core = root.find('sv:coredata', NS)
    if core is None:
        raise InvalidFullTextError('Full-text XML has no coredata')
    bodies = [element for element in root.iter() if _space(element.tag) == JA and _local(element.tag) in ('body', 'simple-body')]
    raw = [element for element in root.iter('{%s}rawtext' % NS['xocs'])]
    body_words, raw_words = _words(bodies), _words(raw)
    count = lambda name: sum(1 for body in bodies for _ in body.iter('{%s}%s' % (CE, name)))
    return {
        'doi': (core.findtext('prism:doi', '', NS) or '').strip(),
        'title': _flat(core.find('dc:title', NS)),
        'creators': [_flat(creator) for creator in core.findall('dc:creator', NS) if _flat(creator)],
        'journal': _flat(core.find('prism:publicationName', NS)),
        'volume': _flat(core.find('prism:volume', NS)),
        'issue': _flat(core.find('prism:issueIdentifier', NS)),
        'pages': _flat(core.find('prism:pageRange', NS)),
        'cover_date': _flat(core.find('prism:coverDate', NS)),
        'pii': _flat(core.find('sv:pii', NS)),
        'pub_type': _flat(core.find('sv:pubType', NS)),
        'open_access': _flat(core.find('sv:openaccess', NS)) == '1',
        'licence': _flat(core.find('sv:openaccessUserLicense', NS)),
        'item_stage': _flat(root.find('.//xocs:meta/xocs:item-stage', NS)),
        'body': 'structured' if body_words else 'raw_text' if raw_words else 'none',
        'body_words': body_words or raw_words,
        'paragraphs': count('para'),
        'sections': count('section'),
        'figures': sum(1 for _ in root.iter('{%s}figure' % CE)),
        'tables': sum(1 for _ in root.iter('{%s}table' % CE)),
        'formulas': sum(1 for _ in root.iter('{%s}formula' % CE)),
        'references': sum(1 for _ in root.iter('{%s}bib-reference' % CE)),
    }


def judge(facts: dict, expected: dict, identity: str) -> dict:
    """Identity evidence: the DOI the publisher states decides."""
    wanted = normalize_doi(expected.get('doi') or (identity if re.match(r'^(?:doi:)?10\.\d+/', str(identity), re.I) else ''))
    observed = normalize_doi(facts['doi'])
    title = str(expected.get('title') or '').strip()
    title_match = bool(title and title.upper() not in ('N/A', 'PAPER') and _comparable(title) == _comparable(facts['title']))
    doi_match = bool(wanted and observed and wanted == observed)
    status = ('identity_mismatch' if wanted and observed and not doi_match
              else 'identity_verified' if doi_match else 'needs_review')
    return {'structure': 'valid', 'format': FORMAT, 'identity_status': status,
            'document_kind': 'article_full_text' if facts['body'] != 'none' else 'metadata_only',
            'doi_match': doi_match, 'title_match': title_match,
            'observed_dois': [facts['doi']] if facts['doi'] else [],
            **{key: facts[key] for key in ('body', 'body_words', 'paragraphs', 'sections', 'figures',
                                            'tables', 'formulas', 'references')}}


def usable(validation: dict) -> bool:
    return (validation.get('identity_status') in ('identity_verified', 'needs_review')
            and validation.get('document_kind') == 'article_full_text' and validation.get('body_words', 0) > 0)


def _provenance(facts, source_url, fallback_from):
    return {'source': 'api.elsevier.com', 'host_type': 'publisher', 'format': 'text/xml',
            'license': facts['licence'], 'open_access': facts['open_access'], 'item_stage': facts['item_stage'],
            'publication_version': _STAGES.get(facts['item_stage'], 'unknown'),
            'pub_type': facts['pub_type'], 'fallback_from': fallback_from,
            'access_note': 'Served by the Elsevier article API to this requester (open access or subscription).'}


# ── Readable HTML ─────────────────────────────────────────────────────────────

_MATH_ELEMENTS = {'math', 'mi', 'mn', 'mo', 'ms', 'mtext', 'mspace', 'mrow', 'mfrac', 'msqrt', 'mroot', 'mstyle',
                  'merror', 'mpadded', 'mphantom', 'menclose', 'msub', 'msup', 'msubsup', 'munder', 'mover',
                  'munderover', 'mmultiscripts', 'mprescripts', 'none', 'mtable', 'mtr', 'mtd', 'mlabeledtr', 'semantics'}
_MATH_TOKENS = {'mi', 'mn', 'mo', 'ms', 'mtext'}
_MATH_ATTRIBUTES = {'mathvariant', 'display', 'fence', 'separator', 'stretchy', 'symmetric', 'largeop',
                    'movablelimits', 'accent', 'accentunder', 'linethickness', 'columnalign', 'rowalign',
                    'columnspan', 'rowspan', 'lspace', 'rspace', 'width', 'height', 'depth', 'scriptlevel',
                    'displaystyle', 'notation', 'form'}
_INLINE = {'italic': 'i', 'bold': 'b', 'sup': 'sup', 'inf': 'sub', 'underline': 'u', 'monospace': 'code',
           'small-caps': 'span class="sc"', 'sans-serif': 'span', 'chem': 'span class="chem"'}
_ABSTRACTS = {'author-highlights': 'Highlights', 'graphical': 'Graphical abstract', 'author': 'Abstract'}
_STYLE = """
body{font:16px/1.6 Georgia,'Times New Roman',serif;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#1d1d1f}
h1{font-size:1.7rem;line-height:1.25}h2{font-size:1.3rem;margin-top:2rem}h3{font-size:1.1rem}h4,h5,h6{font-size:1rem}
.notice{font:14px/1.5 system-ui,sans-serif;background:#fff6dd;border:1px solid #e6cf8a;padding:.6rem .8rem;border-radius:6px}
.meta,.authors,.affiliations{font-family:system-ui,sans-serif;font-size:.95rem}.affiliations{color:#555}
.p{margin:.7rem 0;text-align:justify}.label{font-weight:bold}.sc{font-variant:small-caps}
.display,.formula{margin:1rem 0;overflow-x:auto}.formula{display:flex;justify-content:space-between;gap:1rem}
figure{margin:1.4rem 0;padding:.6rem;border:1px solid #ddd;border-radius:6px;overflow-x:auto}
figcaption{font-family:system-ui,sans-serif;font-size:.92rem}.missing{color:#8a5a00;font:13px system-ui,sans-serif}
table{border-collapse:collapse;font:13px/1.4 system-ui,sans-serif;margin-top:.5rem}th,td{border:1px solid #ccc;padding:.25rem .45rem;vertical-align:top}
th{background:#f3f3f3}.tfn,.notes{font-size:.88rem;color:#444}.tfn .p{display:inline}
ol.refs{list-style:none;padding-left:0}ol.refs li{margin:.35rem 0;font-size:.92rem}
.raw{white-space:pre-wrap}.keywords{font-family:system-ui,sans-serif}
"""


def _safe_id(value):
    value = str(value or '').split()[0] if str(value or '').split() else ''
    return value if re.fullmatch(r'[A-Za-z][\w.-]{0,80}', value) else ''


def _id(element):
    value = _safe_id(element.get('id'))
    return f' id="{value}"' if value else ''


def _text(value):
    return escape(value or '', quote=False)


class _Renderer:
    def __init__(self, root, facts):
        self.root, self.facts = root, facts
        self.floats, self.placed, self.anchors, self.notes = {}, set(), [], []
        for holder in root.iter('{%s}floats' % CE):
            for item in holder:
                if _safe_id(item.get('id')):
                    self.floats[_safe_id(item.get('id'))] = item

    # Inline content and generic elements.
    def children(self, element):
        out = [_text(element.text)]
        for child in element:
            out.append(self.node(child))
            out.append(_text(child.tail))
        return ''.join(out)

    def node(self, element):
        name, space = _local(element.tag), _space(element.tag)
        if element.get('view') == 'compact':
            return ''
        if space == MML:
            return self.math(element)
        if space not in (CE, SB, JA):
            return self.children(element)
        if name in _INLINE:
            tag = _INLINE[name]
            return f'<{tag}>{self.children(element)}</{tag.split()[0]}>'
        if name == 'hsp':
            return ' '
        if name == 'vsp':
            return ''
        if name == 'br':
            return '<br>'
        if name in ('cross-ref', 'cross-refs'):
            target = _safe_id(element.get('refid'))
            return f'<a href="#{target}">{self.children(element)}</a>' if target else self.children(element)
        if name == 'inter-ref':
            href = str(element.get('{%s}href' % NS['xlink']) or '')
            if re.match(r'https?://[^\s"<>]+$', href):
                return f'<a href="{escape(href)}" rel="noopener noreferrer">{self.children(element)}</a>'
            return self.children(element)
        if name == 'float-anchor':
            target = _safe_id(element.get('refid'))
            if target and target not in self.anchors:
                self.anchors.append(target)
            return ''
        if name in ('para', 'simple-para', 'note-para'):
            return f'<div class="p"{_id(element)}>{self.children(element)}</div>'
        if name == 'section':
            return self.section(element, 3)
        if name == 'list':
            return self.listing(element)
        if name == 'display':
            return f'<div class="display">{self.children(element)}</div>'
        if name == 'formula':
            return self.formula(element)
        if name == 'figure':
            return self.figure(element)
        if name == 'table':
            return self.table(element)
        if name == 'e-component':
            return self.component(element)
        if name == 'footnote':
            return self.footnote(element)
        if name == 'label':
            return f'<span class="label">{self.children(element)}</span> '
        if name in ('inline-figure', 'link'):
            return '<span class="missing">[image not included]</span>' if name == 'inline-figure' else ''
        if name == 'glyph':
            return '<span class="missing">[' + _text(element.get('name') or 'glyph') + ']</span>'
        return self.children(element)

    def math(self, element):
        name = _local(element.tag)
        if _space(element.tag) != MML:
            return _text(''.join(element.itertext()))
        if name in ('annotation', 'annotation-xml'):
            return ''
        if name == 'mfenced':
            opening, closing = element.get('open', '('), element.get('close', ')')
            separators = ''.join(str(element.get('separators', ',')).split())
            parts = []
            for index, child in enumerate(element):
                if index and separators:
                    parts.append(f'<mo separator="true">{_text(separators[min(index - 1, len(separators) - 1)])}</mo>')
                parts.append(self.math(child))
            return f'<mrow><mo fence="true">{_text(opening)}</mo>{"".join(parts)}<mo fence="true">{_text(closing)}</mo></mrow>'
        token = name in _MATH_TOKENS

        def text(value):
            return _text(value) if token else _text(value) if (value or '').strip() else ''
        inner = text(element.text) + ''.join(self.math(child) + text(child.tail) for child in element)
        if name not in _MATH_ELEMENTS:
            return inner
        attributes = ''.join(f' {key}="{escape(str(value))}"' for key, value in sorted(element.attrib.items())
                             if key in _MATH_ATTRIBUTES)
        return f'<{name}{attributes}>{inner}</{name}>'

    # Blocks.
    def heading(self, element, level, fallback=''):
        label = element.find('ce:label', NS)
        title = element.find('ce:section-title', NS)
        text = ' '.join(part for part in (self.children(label) if label is not None else '',
                                          self.children(title) if title is not None else fallback) if part.strip())
        level = min(max(level, 2), 6)
        return f'<h{level}>{text}</h{level}>' if text.strip() else ''

    def section(self, element, level, fallback=''):
        out = [f'<section{_id(element)}>', self.heading(element, level, fallback)]
        for child in element:
            name = _local(child.tag)
            if name in ('label', 'section-title'):
                continue
            out.append(self.section(child, level + 1) if name == 'section' and _space(child.tag) == CE else self.node(child))
        out.append('</section>')
        return ''.join(out)

    def listing(self, element):
        items = []
        for child in element:
            if _local(child.tag) != 'list-item':
                if _local(child.tag) != 'label':
                    items.append(f'<li>{self.node(child)}</li>')
                continue
            items.append(f'<li{_id(child)}>{self.children(child)}</li>')
        return f'<ul{_id(element)}>{"".join(items)}</ul>'

    def formula(self, element):
        label = element.find('ce:label', NS)
        body = ''.join(self.node(child) for child in element if _local(child.tag) != 'label')
        mark = f'<span class="label">{self.children(label)}</span>' if label is not None else ''
        return f'<div class="formula"{_id(element)}><div>{body}</div>{mark}</div>'

    def caption(self, element):
        label = element.find('ce:label', NS)
        caption = element.find('ce:caption', NS)
        parts = [f'<b>{self.children(label)}</b>' if label is not None else '',
                 self.children(caption) if caption is not None else '']
        text = ' '.join(part for part in parts if part.strip())
        return f'<figcaption>{text}</figcaption>' if text else ''

    def figure(self, element):
        self.placed.add(_safe_id(element.get('id')))
        return (f'<figure class="figure"{_id(element)}>{self.caption(element)}'
                '<div class="missing">Image not included in this reading copy; see the article page for figures.</div></figure>')

    def component(self, element):
        self.placed.add(_safe_id(element.get('id')))
        return (f'<figure class="component"{_id(element)}>{self.caption(element)}'
                '<div class="missing">Supplementary file not included.</div></figure>')

    def table(self, element):
        self.placed.add(_safe_id(element.get('id')))
        out = [f'<figure class="table"{_id(element)}>', self.caption(element)]
        for group in element:
            if _local(group.tag) != 'tgroup':
                continue
            columns = [spec.get('colname') for spec in group if _local(spec.tag) == 'colspec']
            out.append('<table>')
            for part in group:
                kind = _local(part.tag)
                if kind not in ('thead', 'tbody', 'tfoot'):
                    continue
                cell = 'th' if kind == 'thead' else 'td'
                out.append(f'<{kind}>')
                for row in part:
                    if _local(row.tag) != 'row':
                        continue
                    out.append('<tr>')
                    for entry in row:
                        if _local(entry.tag) != 'entry':
                            continue
                        attributes = ''
                        start, end = entry.get('namest'), entry.get('nameend')
                        if start in columns and end in columns and columns.index(end) > columns.index(start):
                            attributes += f' colspan="{min(columns.index(end) - columns.index(start) + 1, 1000)}"'
                        more = str(entry.get('morerows') or '')
                        if more.isdigit() and 0 < int(more) < 1000:
                            attributes += f' rowspan="{int(more) + 1}"'
                        out.append(f'<{cell}{attributes}>{self.children(entry)}</{cell}>')
                    out.append('</tr>')
                out.append(f'</{kind}>')
            out.append('</table>')
        for child in element:
            if _local(child.tag) in ('table-footnote', 'legend', 'source'):
                out.append(f'<div class="tfn">{self.children(child)}</div>')
        out.append('</figure>')
        return ''.join(out)

    def footnote(self, element):
        target = _safe_id(element.get('id'))
        label = element.find('ce:label', NS)
        mark = self.children(label) if label is not None else str(len(self.notes) + 1)
        text = ''.join(self.node(child) for child in element if _local(child.tag) != 'label')
        self.notes.append(f'<li{_id(element)}>{text}</li>')
        return f'<sup><a href="#{target}">{mark}</a></sup>' if target else f'<sup>{mark}</sup>'

    # Front matter and references.
    def authors(self, head):
        names, places = [], []
        for group in head.findall('ce:author-group', NS):
            for author in group.findall('ce:author', NS):
                name = ' '.join(_text(_flat(author.find('ce:' + part, NS)))
                                for part in ('given-name', 'surname', 'suffix') if author.find('ce:' + part, NS) is not None)
                if name.strip():
                    names.append(name)
            for collaboration in group.findall('ce:collaboration', NS):
                names.append(_text(_flat(collaboration.find('ce:text', NS)) or _flat(collaboration)))
            for affiliation in group.findall('ce:affiliation', NS):
                text = affiliation.find('ce:textfn', NS)
                places.append(_text(_flat(text if text is not None else affiliation)))
        return names, [place for place in places if place]

    def reference(self, item):
        parts = []
        for child in item:
            name = _local(child.tag)
            if name == 'label':
                continue
            if name == 'reference' and _space(child.tag) == SB:
                parts.append(self.structured_reference(child))
            elif name == 'other-ref':
                parts.append(self.children(child.find('ce:textref', NS)) if child.find('ce:textref', NS) is not None
                             else self.children(child))
            else:
                parts.append(self.node(child))
        label = item.find('ce:label', NS)
        lead = f'<span class="label">{self.children(label)}</span> ' if label is not None else ''
        return f'<li{_id(item)}>{lead}{" ".join(part for part in parts if part.strip())}</li>'

    def structured_reference(self, reference):
        def names(holder):
            found = []
            for person in (holder.findall('sb:authors/sb:author', NS) + holder.findall('sb:editors/sb:editor', NS)
                           if holder is not None else []):
                found.append(' '.join(_text(_flat(person.find('ce:' + part, NS)))
                                      for part in ('given-name', 'surname') if person.find('ce:' + part, NS) is not None))
            if holder is not None:
                found += [_text(_flat(group)) for group in holder.findall('sb:authors/sb:collaboration', NS)]
                if holder.find('sb:authors/sb:et-al', NS) is not None:
                    found.append('et al.')
            return ', '.join(name for name in found if name.strip())

        contribution = reference.find('sb:contribution', NS)
        host = reference.find('sb:host', NS)
        title = contribution.find('sb:title/sb:maintitle', NS) if contribution is not None else None
        pieces = [names(contribution)]
        date = host.find('.//sb:date', NS) if host is not None else None
        if date is not None:
            pieces.append(f'({_text(_flat(date))})')
        if title is not None:
            pieces.append(self.children(title) + '.')
        if host is not None:
            source = host.find('.//sb:series/sb:title/sb:maintitle', NS)
            if source is None:
                source = host.find('.//sb:title/sb:maintitle', NS)
            detail = [f'<i>{self.children(source)}</i>' if source is not None else '']
            volume, issue = _flat(host.find('.//sb:volume-nr', NS)), _flat(host.find('.//sb:issue-nr', NS))
            if volume:
                detail.append(_text(volume) + (f'({_text(issue)})' if issue else ''))
            first, last = _flat(host.find('.//sb:pages/sb:first-page', NS)), _flat(host.find('.//sb:pages/sb:last-page', NS))
            if first:
                detail.append(_text(first) + (f'–{_text(last)}' if last else ''))
            publisher = host.find('.//sb:publisher', NS)
            if publisher is not None:
                detail.append(_text(', '.join(filter(None, (_flat(publisher.find('sb:name', NS)),
                                                            _flat(publisher.find('sb:location', NS)))))))
            pieces.append(', '.join(part for part in detail if part.strip()))
        comment = reference.find('sb:comment', NS)
        if comment is not None:
            pieces.append(_text(_flat(comment)))
        return ' '.join(piece for piece in pieces if piece.strip())

    def document(self, source_name):
        facts, root = self.facts, self.root
        head = next((element for element in root.iter() if _space(element.tag) == JA
                     and _local(element.tag) in ('head', 'simple-head')), None)
        title_element = head.find('ce:title', NS) if head is not None else None
        title_html = self.children(title_element) if title_element is not None else _text(facts['title'])
        article = next((element for element in root.iter() if _space(element.tag) == JA and element.get(XML_LANG)), None)
        language = str(article.get(XML_LANG) if article is not None else '')
        language = f' lang="{language}"' if re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?', language) else ''
        doi = facts['doi']
        doi_link = (f'<a href="https://doi.org/{escape(doi_path(doi))}">{_text(doi)}</a>' if doi else 'not stated')
        out = ['<!DOCTYPE html>', f'<html{language}><head><meta charset="utf-8">',
               '<meta name="viewport" content="width=device-width, initial-scale=1">',
               '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
               f'<meta name="generator" content="ipse-paper-research {RENDERER_VERSION}">',
               f'<title>{_text(facts["title"]) or "Elsevier article"}</title><style>{_STYLE}</style></head><body>',
               '<p class="notice">Reading copy generated from the Elsevier full-text XML (article API). '
               'It is not the publisher PDF: page layout and numbering differ, and figures and images are not '
               f'included. Source XML: {_text(source_name)}. DOI: {doi_link}</p>',
               f'<article><h1>{title_html}</h1>']
        names, places = self.authors(head) if head is not None else ([_text(name) for name in facts['creators']], [])
        if names:
            out.append(f'<p class="authors">{", ".join(names)}</p>')
        if places:
            out.append('<p class="affiliations">' + '<br>'.join(places) + '</p>')
        meta = ', '.join(part for part in (
            f'<i>{_text(facts["journal"])}</i>' if facts['journal'] else '',
            _text(facts['volume']) + (f'({_text(facts["issue"])})' if facts['issue'] else '') if facts['volume'] else '',
            _text(facts['pages']), _text(facts['cover_date'])) if part)
        if meta:
            out.append(f'<p class="meta">{meta}</p>')
        if head is not None:
            for abstract in head.findall('ce:abstract', NS):
                if abstract.get('view') == 'compact':
                    continue
                fallback = _ABSTRACTS.get(abstract.get('class', 'author'), 'Abstract')
                out.append(self.section(abstract, 2, fallback))
            for keywords in head.findall('ce:keywords', NS):
                words = [_text(_flat(keyword)) for keyword in keywords.findall('ce:keyword', NS)]
                if words:
                    heading = keywords.find('ce:section-title', NS)
                    name = self.children(heading) if heading is not None else 'Keywords'
                    out.append(f'<p class="keywords"><b>{name}:</b> {"; ".join(words)}</p>')
        bodies = [element for element in root.iter() if _space(element.tag) == JA and _local(element.tag) in ('body', 'simple-body')]
        for body in bodies:
            for child in body:
                name = _local(child.tag)
                if name == 'sections':
                    out.extend(self.section(section, 2) if _local(section.tag) == 'section' else self.node(section)
                               for section in child)
                elif name == 'acknowledgment':
                    out.append(self.section(child, 2, 'Acknowledgements'))
                elif name == 'appendices':
                    out.append('<h2>Appendices</h2>')
                    out.extend(self.section(section, 2) if _local(section.tag) == 'section' else self.node(section)
                               for section in child)
                else:
                    out.append(self.node(child))
        if not any(_words([body]) for body in bodies):
            raw = ' '.join(''.join(element.itertext()) for element in root.iter('{%s}rawtext' % NS['xocs']))
            out.append(f'<section><h2>Full text (unstructured)</h2><div class="raw">{_text(raw.strip())}</div></section>')
        waiting = [key for key in self.anchors if key in self.floats and key not in self.placed]
        waiting += [key for key in self.floats if key not in waiting and key not in self.placed]
        if waiting:
            out.append('<section><h2>Figures and tables</h2>')
            out.extend(self.node(self.floats[key]) for key in waiting)
            out.append('</section>')
        for tail in (element for element in root.iter() if _space(element.tag) == JA and _local(element.tag) == 'tail'):
            for bibliography in tail.iter('{%s}bibliography' % CE):
                out.append('<section>' + self.heading(bibliography, 2, 'References'))
                for part in bibliography:
                    if _local(part.tag) != 'bibliography-sec':
                        continue
                    out.append(self.heading(part, 3))
                    out.append('<ol class="refs">' + ''.join(self.reference(item) for item in part
                                                             if _local(item.tag) == 'bib-reference') + '</ol>')
                out.append('</section>')
        if self.notes:
            out.append('<section class="notes"><h2>Notes</h2><ol>' + ''.join(self.notes) + '</ol></section>')
        out.append('</article></body></html>\n')
        return '\n'.join(part for part in out if part)


def render_html(root, facts, source_name) -> str:
    """Render deterministic, script-free HTML; the same XML gives the same bytes."""
    return _Renderer(root, facts).document(source_name)


# ── Storage, evidence and reuse ───────────────────────────────────────────────

def paths(pdf_target: Path):
    pdf_target = Path(pdf_target)
    return pdf_target.with_suffix('.xml'), pdf_target.with_suffix('.xml.json'), pdf_target.with_suffix('.html')


def _write(path: Path, data: bytes):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ipse-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        _preserve_replaced(path, data)
        _replace_file(temporary, path)
    finally:
        _cleanup_temporary(temporary)


def _artifact(xml_path, html_path, record, cache_hit):
    if _DOWNLOAD_ARTIFACTS.get() is not None:
        _DOWNLOAD_ARTIFACTS.get().append({
            'artifact': str(xml_path.resolve()), 'artifact_kind': 'fulltext_xml', 'format': FORMAT,
            'readable_html': str(html_path.resolve()), 'resolved_id': record.get('resolved_id', ''),
            'sha256': record['sha256'], 'pages': None, 'cache_hit': cache_hit,
            'validation': record['validation'], 'provenance': record['provenance']})


def save_fulltext(data: bytes, pdf_target: Path, identity: str, source_url='', expected=None,
                  fallback_from='pdf_first_page_only') -> dict:
    """Validate and store the XML, its sidecar and the HTML reading copy."""
    xml_path, sidecar, html_path = paths(pdf_target)
    expected = {**(expected or {}), **(_ARTICLE_CONTEXT.get() or {})}
    root = parse_xml(data)
    facts = article_facts(root)
    validation = judge(facts, expected, identity)
    if validation['identity_status'] == 'identity_mismatch':
        raise InvalidFullTextError('Full-text XML states a different DOI: ' + safe_error(facts['doi']))
    if not usable(validation):
        raise InvalidFullTextError('Full-text XML holds no article body; the API did not serve the full text')
    provenance = _provenance(facts, source_url, fallback_from)
    if not version_allowed(provenance['publication_version']):
        raise ResearchError('Full-text version does not satisfy --version-policy: ' + provenance['publication_version'])
    html_bytes = render_html(root, facts, xml_path.name).encode('utf-8')
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    resolved = safe_error(identity) if validation['identity_status'] == 'identity_verified' else ''
    record = safe_data({
        'schema_version': 1, 'kind': KIND, 'validation_version': VALIDATION_VERSION,
        'renderer_version': RENDERER_VERSION, 'identity_sha256': sha256(str(identity).strip().encode()).hexdigest(),
        'sha256': sha256(data).hexdigest(), 'bytes': len(data), 'artifact': xml_path.name,
        'readable_html': html_path.name, 'html_sha256': sha256(html_bytes).hexdigest(),
        'requested_id': safe_error(identity), 'resolved_id': resolved, 'source_url': safe_error(source_url),
        'saved_at': datetime.now(timezone.utc).isoformat(), 'expected': expected,
        'validation': validation, 'provenance': provenance})
    # The sidecar is written last: without it a stored XML is never reused.
    _write(xml_path, bytes(data))
    _write(html_path, html_bytes)
    _atomic_write(sidecar, json.dumps(record, ensure_ascii=False, indent=2).encode())
    _artifact(xml_path, html_path, record, False)
    return record


def _shape(record):
    try:
        return (isinstance(record, dict) and record.get('schema_version') == 1 and record.get('kind') == KIND
                and isinstance(record.get('validation_version'), str)
                and re.fullmatch(r'elsevier-xml-evidence-v[1-9]\d*', record['validation_version']) is not None
                and all(isinstance(record.get(key), str) for key in ('identity_sha256', 'sha256', 'artifact',
                                                                       'readable_html', 'requested_id', 'resolved_id'))
                and type(record.get('bytes')) is int and isinstance(record.get('expected'), dict)
                and isinstance(record.get('validation'), dict) and isinstance(record.get('provenance'), dict)
                and isinstance(record['provenance'].get('publication_version'), str))
    except TypeError:
        return False


def fulltext_record(xml_path: Path, identity=None, expected=None):
    """Current evidence for a stored XML full text, or None. Never writes."""
    try:
        xml_path = Path(xml_path)
        sidecar = xml_path.with_suffix('.xml.json')
        if xml_path.is_symlink() or sidecar.is_symlink() or not xml_path.is_file() or not sidecar.is_file():
            return None
        record = json.loads(sidecar.read_text(encoding='utf-8'))
        if not _shape(record) or record['artifact'] != xml_path.name:
            return None
        if int(record['validation_version'].rpartition('v')[2]) > int(VALIDATION_VERSION.rpartition('v')[2]):
            return None
        if identity is not None and record['identity_sha256'] != sha256(str(identity).strip().encode()).hexdigest():
            return None
        if not version_allowed(record['provenance']['publication_version']):
            return None
        data = xml_path.read_bytes()
        if len(data) != record['bytes'] or sha256(data).hexdigest() != record['sha256']:
            return None
        current = {**record['expected'], **(expected or {}), **(_ARTICLE_CONTEXT.get() or {})}
        root = parse_xml(data)
        facts = article_facts(root)
        validation = judge(facts, current, record['requested_id'])
        if not usable(validation):
            return None
        judged = {**record, 'validation': validation,
                  'resolved_id': record['requested_id'] if validation['identity_status'] == 'identity_verified' else ''}
        if record['validation_version'] != VALIDATION_VERSION:
            judged['validation_version'] = VALIDATION_VERSION
            judged['_judged_again'] = True
        judged['_root'], judged['_facts'] = root, facts
        return judged
    except (OSError, ValueError, ResearchError, RecursionError):
        return None


def _candidates(pdf_target: Path):
    xml_path = paths(pdf_target)[0]
    tail = pdf_target.name.rpartition('__')[2][:-len(pdf_target.suffix) or None]
    found = [xml_path]
    if tail and '__' in pdf_target.name:
        try:
            found += sorted((path for path in pdf_target.parent.glob('*__' + glob_escape(tail) + '.xml')
                             if path.name != xml_path.name), key=lambda path: path.name)
        except OSError:
            pass
    return found


def glob_escape(text):
    return re.sub(r'([*?\[])', r'[\1]', text)


def cached_fulltext(pdf_target: Path, identity: str) -> bool:
    """Reuse a stored, still valid XML full text; refresh its HTML copy if needed."""
    for xml_path in _candidates(Path(pdf_target)):
        record = fulltext_record(xml_path, identity)
        if record is None:
            continue
        root, facts = record.pop('_root'), record.pop('_facts')
        judged_again = record.pop('_judged_again', False)
        html_path = xml_path.with_suffix('.html')
        html_bytes = render_html(root, facts, xml_path.name).encode('utf-8')
        changed = judged_again or record.get('renderer_version') != RENDERER_VERSION
        try:
            if html_path.is_symlink():
                continue
            if not html_path.is_file() or html_path.read_bytes() != html_bytes:
                _write(html_path, html_bytes)
                changed = True
            if changed:
                record.update({'readable_html': html_path.name, 'html_sha256': sha256(html_bytes).hexdigest(),
                               'renderer_version': RENDERER_VERSION})
                _atomic_write(xml_path.with_suffix('.xml.json'),
                              json.dumps(safe_data(record), ensure_ascii=False, indent=2).encode())
        except (OSError, ResearchError) as error:
            print('  ⚠️  無法更新可閱讀 HTML：' + safe_error(error))
        print(f'  ✅ 已存在全文 XML：{xml_path.name}')
        _artifact(xml_path, html_path, record, True)
        return True
    return False


def retrieve(doi: str, pdf_target: Path, api_key: str, requester, url: str,
             fallback_from='pdf_first_page_only') -> bool:
    """Request the FULL view as XML; store it only when it holds the article body."""
    identity = 'doi:' + doi.lower()
    if cached_fulltext(pdf_target, identity):
        return True
    print('  📄 改向 Elsevier API 取全文 XML（view=FULL）...')
    reply = requester(url, params={'view': 'FULL'}, timeout=60,
                      headers={'X-ELS-APIKey': api_key, 'Accept': 'text/xml'})
    try:
        status = str(reply.headers.get('X-ELS-Status', ''))
        if reply.status_code == 200 and 'xml' in str(reply.headers.get('Content-Type', '')).lower():
            record = save_fulltext(reply.content, pdf_target, identity, source_url=getattr(reply, 'url', '') or url,
                                   fallback_from=fallback_from)
            validation = record['validation']
            print(f'  ✅ 已儲存全文 XML（{record["bytes"] / 1024:.1f} KB，正文 {validation["body_words"]} 字，'
                  f'{validation["paragraphs"]} 段）：{record["artifact"]}')
            print(f'     可閱讀 HTML（不含圖片）：{record["readable_html"]}')
            return True
        if reply.status_code == 400 and 'INVALID_INPUT' in status.upper():
            print('  🔒 API 未提供全文 XML（此請求端沒有全文授權）')
        elif reply.status_code == 401:
            print('  🔒 全文 XML 未授權（請確認 API Key 有效）')
        elif reply.status_code == 403:
            print('  🔒 全文 XML 存取拒絕（請確認文章與 API 的存取授權）')
        elif reply.status_code == 404:
            print(f'  ❌ 全文 XML 不在 Elsevier 平台：{doi}')
        else:
            print(f'  ❌ 全文 XML 回應 HTTP {reply.status_code}：{doi}')
    finally:
        reply.close()
    return False
