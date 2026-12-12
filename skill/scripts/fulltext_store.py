"""Stored full-text XML: evidence sidecars, HTML reading copies and reuse.

A full-text XML is kept byte for byte beside the PDF filename stem, with an
evidence sidecar (`.xml.json`) and a derived, script-free HTML reading copy.
Each source format supplies a handler module that parses, judges and renders;
this module stores, records and reuses the result for every format alike.
"""
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
import importlib
import json
import re
import tempfile

from research_common import (ResearchError, _ARTICLE_CONTEXT, _DOWNLOAD_ARTIFACTS, _atomic_write,
                             _cleanup_temporary, _preserve_replaced, _replace_file, safe_data, safe_error,
                             version_allowed)

# Sidecar kind -> handler module. A handler defines KIND, FORMAT, VALIDATION_PREFIX,
# VALIDATION_VERSION, RENDERER_VERSION, NO_BODY, parse_xml(data), article_facts(root),
# judge(facts, expected, identity), provenance(facts, source_url, context) and
# render_html(root, facts, source_name).
HANDLERS = {'elsevier_fulltext_xml': 'elsevier_fulltext', 'pmc_jats_xml': 'pmc_fulltext'}
MML = 'http://www.w3.org/1998/Math/MathML'
XLINK = 'http://www.w3.org/1999/xlink'


class InvalidFullTextError(ResearchError):
    """The XML is not a usable full text of the requested article."""


# ── XML helpers ───────────────────────────────────────────────────────────────

def local(tag):
    return tag.rpartition('}')[2] if isinstance(tag, str) else ''


def space(tag):
    return tag[1:].partition('}')[0] if isinstance(tag, str) and tag.startswith('{') else ''


def flat(element):
    return ' '.join(''.join(element.itertext()).split()) if element is not None else ''


def words(elements):
    return sum(len(''.join(element.itertext()).split()) for element in elements)


def comparable(text):
    return re.sub(r'[\W_]+', '', str(text or '').casefold())


def usable(validation: dict) -> bool:
    return (validation.get('identity_status') in ('identity_verified', 'needs_review')
            and validation.get('document_kind') == 'article_full_text' and validation.get('body_words', 0) > 0)


# ── HTML helpers shared by the renderers ──────────────────────────────────────

MATH_ELEMENTS = {'math', 'mi', 'mn', 'mo', 'ms', 'mtext', 'mspace', 'mrow', 'mfrac', 'msqrt', 'mroot', 'mstyle',
                 'merror', 'mpadded', 'mphantom', 'menclose', 'msub', 'msup', 'msubsup', 'munder', 'mover',
                 'munderover', 'mmultiscripts', 'mprescripts', 'none', 'mtable', 'mtr', 'mtd', 'mlabeledtr', 'semantics'}
MATH_TOKENS = {'mi', 'mn', 'mo', 'ms', 'mtext'}
MATH_ATTRIBUTES = {'mathvariant', 'display', 'fence', 'separator', 'stretchy', 'symmetric', 'largeop',
                   'movablelimits', 'accent', 'accentunder', 'linethickness', 'columnalign', 'rowalign',
                   'columnspan', 'rowspan', 'lspace', 'rspace', 'width', 'height', 'depth', 'scriptlevel',
                   'displaystyle', 'notation', 'form'}
CSP = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'


def safe_id(value):
    value = str(value or '').split()[0] if str(value or '').split() else ''
    return value if re.fullmatch(r'[A-Za-z][\w.-]{0,80}', value) else ''


def id_attr(element):
    value = safe_id(element.get('id'))
    return f' id="{value}"' if value else ''


def text(value):
    return escape(value or '', quote=False)


def safe_href(value):
    """Only absolute http(s) links survive; everything else is rendered as text."""
    value = str(value or '').strip()
    return value if re.match(r'https?://[^\s"<>]+$', value) else ''


def render_math(element):
    """MathML restricted to presentation elements and harmless attributes."""
    name = local(element.tag)
    if space(element.tag) != MML:
        return text(''.join(element.itertext()))
    if name in ('annotation', 'annotation-xml'):
        return ''
    if name == 'mfenced':
        opening, closing = element.get('open', '('), element.get('close', ')')
        separators = ''.join(str(element.get('separators', ',')).split())
        parts = []
        for index, child in enumerate(element):
            if index and separators:
                parts.append(f'<mo separator="true">{text(separators[min(index - 1, len(separators) - 1)])}</mo>')
            parts.append(render_math(child))
        return f'<mrow><mo fence="true">{text(opening)}</mo>{"".join(parts)}<mo fence="true">{text(closing)}</mo></mrow>'
    token = name in MATH_TOKENS

    def content(value):
        return text(value) if token else text(value) if (value or '').strip() else ''
    inner = content(element.text) + ''.join(render_math(child) + content(child.tail) for child in element)
    if name not in MATH_ELEMENTS:
        return inner
    attributes = ''.join(f' {key}="{escape(str(value))}"' for key, value in sorted(element.attrib.items())
                         if key in MATH_ATTRIBUTES)
    return f'<{name}{attributes}>{inner}</{name}>'


# ── Storage, evidence and reuse ───────────────────────────────────────────────

def handler(kind):
    name = HANDLERS.get(kind)
    return importlib.import_module(name) if name else None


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


def _artifact(module, xml_path, html_path, record, cache_hit):
    if _DOWNLOAD_ARTIFACTS.get() is not None:
        _DOWNLOAD_ARTIFACTS.get().append({
            'artifact': str(xml_path.resolve()), 'artifact_kind': 'fulltext_xml', 'format': module.FORMAT,
            'readable_html': str(html_path.resolve()), 'resolved_id': record.get('resolved_id', ''),
            'sha256': record['sha256'], 'pages': None, 'cache_hit': cache_hit,
            'validation': record['validation'], 'provenance': record['provenance']})


def save(module, data: bytes, pdf_target: Path, identity: str, source_url='', expected=None, context=None) -> dict:
    """Validate and store the XML, its sidecar and the HTML reading copy."""
    xml_path, sidecar, html_path = paths(pdf_target)
    expected = {**(expected or {}), **(_ARTICLE_CONTEXT.get() or {})}
    root = module.parse_xml(data)
    facts = module.article_facts(root)
    validation = module.judge(facts, expected, identity)
    if validation['identity_status'] == 'identity_mismatch':
        stated = ', '.join(filter(None, (facts.get('doi'), facts.get('pmcid')))) or 'unknown'
        raise InvalidFullTextError('Full-text XML states a different DOI or article ID: ' + safe_error(stated))
    if not usable(validation):
        raise InvalidFullTextError('Full-text XML holds no article body; ' + module.NO_BODY)
    provenance = module.provenance(facts, source_url, context or {})
    if not version_allowed(provenance['publication_version']):
        raise ResearchError('Full-text version does not satisfy --version-policy: ' + provenance['publication_version'])
    html_bytes = module.render_html(root, facts, xml_path.name).encode('utf-8')
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    resolved = safe_error(identity) if validation['identity_status'] == 'identity_verified' else ''
    record = safe_data({
        'schema_version': 1, 'kind': module.KIND, 'validation_version': module.VALIDATION_VERSION,
        'renderer_version': module.RENDERER_VERSION, 'identity_sha256': sha256(str(identity).strip().encode()).hexdigest(),
        'sha256': sha256(data).hexdigest(), 'bytes': len(data), 'artifact': xml_path.name,
        'readable_html': html_path.name, 'html_sha256': sha256(html_bytes).hexdigest(),
        'requested_id': safe_error(identity), 'resolved_id': resolved, 'source_url': safe_error(source_url),
        'saved_at': datetime.now(timezone.utc).isoformat(), 'expected': expected,
        'validation': validation, 'provenance': provenance})
    # The sidecar is written last: without it a stored XML is never reused.
    _write(xml_path, bytes(data))
    _write(html_path, html_bytes)
    _atomic_write(sidecar, json.dumps(record, ensure_ascii=False, indent=2).encode())
    _artifact(module, xml_path, html_path, record, False)
    return record


def _shape(record):
    """The handler module for a well-formed sidecar, otherwise None."""
    try:
        module = handler(record.get('kind')) if isinstance(record, dict) and record.get('schema_version') == 1 else None
        if module is None:
            return None
        valid = (isinstance(record.get('validation_version'), str)
                 and re.fullmatch(re.escape(module.VALIDATION_PREFIX) + r'v[1-9]\d*', record['validation_version']) is not None
                 and all(isinstance(record.get(key), str) for key in ('identity_sha256', 'sha256', 'artifact',
                                                                        'readable_html', 'requested_id', 'resolved_id'))
                 and type(record.get('bytes')) is int and isinstance(record.get('expected'), dict)
                 and isinstance(record.get('validation'), dict) and isinstance(record.get('provenance'), dict)
                 and isinstance(record['provenance'].get('publication_version'), str))
        return module if valid else None
    except (TypeError, AttributeError):
        return None


def _revision(version):
    return int(version.rpartition('v')[2])


def fulltext_record(xml_path: Path, identity=None, expected=None):
    """Current evidence for a stored XML full text, or None. Never writes."""
    try:
        xml_path = Path(xml_path)
        sidecar = xml_path.with_suffix('.xml.json')
        if xml_path.is_symlink() or sidecar.is_symlink() or not xml_path.is_file() or not sidecar.is_file():
            return None
        record = json.loads(sidecar.read_text(encoding='utf-8'))
        module = _shape(record)
        if module is None or record['artifact'] != xml_path.name:
            return None
        if _revision(record['validation_version']) > _revision(module.VALIDATION_VERSION):
            return None
        if identity is not None and record['identity_sha256'] != sha256(str(identity).strip().encode()).hexdigest():
            return None
        if not version_allowed(record['provenance']['publication_version']):
            return None
        data = xml_path.read_bytes()
        if len(data) != record['bytes'] or sha256(data).hexdigest() != record['sha256']:
            return None
        current = {**record['expected'], **(expected or {}), **(_ARTICLE_CONTEXT.get() or {})}
        root = module.parse_xml(data)
        facts = module.article_facts(root)
        validation = module.judge(facts, current, record['requested_id'])
        if not usable(validation):
            return None
        judged = {**record, 'validation': validation,
                  'resolved_id': record['requested_id'] if validation['identity_status'] == 'identity_verified' else ''}
        if record['validation_version'] != module.VALIDATION_VERSION:
            judged['validation_version'] = module.VALIDATION_VERSION
            judged['_judged_again'] = True
        judged['_root'], judged['_facts'], judged['_module'] = root, facts, module
        return judged
    except (OSError, ValueError, ResearchError, RecursionError):
        return None


def glob_escape(value):
    return re.sub(r'([*?\[])', r'[\1]', value)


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


def cached_fulltext(pdf_target: Path, identity: str) -> bool:
    """Reuse a stored, still valid XML full text of any format; refresh its HTML copy if needed."""
    for xml_path in _candidates(Path(pdf_target)):
        record = fulltext_record(xml_path, identity)
        if record is None:
            continue
        root, facts, module = record.pop('_root'), record.pop('_facts'), record.pop('_module')
        judged_again = record.pop('_judged_again', False)
        html_path = xml_path.with_suffix('.html')
        if html_path.is_symlink():
            continue
        html_bytes = module.render_html(root, facts, xml_path.name).encode('utf-8')
        changed = judged_again or record.get('renderer_version') != module.RENDERER_VERSION
        try:
            if not html_path.is_file() or html_path.read_bytes() != html_bytes:
                _write(html_path, html_bytes)
                changed = True
            if changed:
                record.update({'readable_html': html_path.name, 'html_sha256': sha256(html_bytes).hexdigest(),
                               'renderer_version': module.RENDERER_VERSION})
                _atomic_write(xml_path.with_suffix('.xml.json'),
                              json.dumps(safe_data(record), ensure_ascii=False, indent=2).encode())
        except (OSError, ResearchError) as error:
            print('  ⚠️  無法更新可閱讀 HTML：' + safe_error(error))
        print(f'  ✅ 已存在全文 XML：{xml_path.name}')
        _artifact(module, xml_path, html_path, record, True)
        return True
    return False


def document(*, title, language, generator, style, notice, body):
    """The common HTML page: strict CSP, no scripts, inline style only."""
    language = f' lang="{language}"' if re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?', language or '') else ''
    out = ['<!DOCTYPE html>', f'<html{language}><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">', CSP,
           f'<meta name="generator" content="ipse-paper-research {generator}">',
           f'<title>{text(title) or "Article"}</title><style>{style}</style></head><body>',
           f'<p class="notice">{notice}</p>', *body, '</body></html>\n']
    return '\n'.join(part for part in out if part)
