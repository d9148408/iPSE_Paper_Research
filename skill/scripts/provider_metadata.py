"""Item-level metadata boundaries; imports neither configuration nor transports."""
from html import escape
from html.parser import HTMLParser
import re


class _MetadataText(HTMLParser):
    """Extract actual HTML/JATS text without treating '< y >' as a tag."""
    inline_tags = {'i', 'b', 'em', 'strong', 'u', 's', 'sub', 'sup', 'span', 'a',
                   'small', 'big', 'del', 'ins', 'tt', 'q', 'cite', 'code',
                   'italic', 'bold', 'sc', 'scp', 'underline', 'monospace', 'roman',
                   'styled-content', 'inline-formula', 'tex-math', 'math', 'mi',
                   'mn', 'mo', 'mrow', 'msub', 'msup', 'msubsup', 'mfrac',
                   'mtext', 'semantics', 'annotation'}
    block_tags = {'p', 'div', 'br', 'sec', 'title'}
    # A formula's TeX source repeats the MathML it annotates.
    hidden_tags = {'annotation', 'annotation-xml'}
    def __init__(self, closed):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.closed = closed
        self.skip = 0  # depth inside text that would repeat what is shown
        self.alternatives = []  # per <alternatives>: one rendering already kept
        self.title_start = None

    def set_cdata_mode(self, *args, **kwargs):
        # A title naming <script> or <title> is text: keep decoding what follows.
        pass

    def _markup(self, tag):
        # Only a tag that is closed somewhere can end a skipped region.
        return tag in self.closed

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        # Block boundaries need whitespace; inline tags (sub/sup/italic and
        # MathML tokens) must not split a scientific symbol or word.
        name = tag.split(':')[-1]
        if self._markup(tag):
            if self.skip or name in self.hidden_tags:
                self.skip += 1
                return
            # JATS <alternatives> holds one formula in several forms: keep one.
            if name in ('math', 'tex-math') and self.alternatives:
                if self.alternatives[-1]:
                    self.skip += 1
                    return
                self.alternatives[-1] = True
            if name == 'alternatives':
                self.alternatives.append(False)
            if name == 'title':
                self.title_start = len(self.parts)
        prefixed = tag.startswith(('jats:', 'mml:'))
        # "n<p and q>0" has bare words for attributes, and an expectation value
        # written "<q>" never closes: neither is markup.
        if not prefixed and tag != 'br' and tag not in self.closed and (
                name in self.inline_tags or any(value is None for _, value in attrs)):
            self.parts.append(self.get_starttag_text())
        elif name in self.block_tags:
            self.parts.append(' ')
        elif name not in self.inline_tags and not prefixed:
            self.parts.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        name = tag.split(':')[-1]
        if self.skip:
            return
        if name in self.block_tags:
            self.parts.append(' ')
        elif name not in self.inline_tags and not tag.startswith(('jats:', 'mml:')):
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        name = tag.split(':')[-1]
        if self._markup(tag):
            if self.skip:
                self.skip -= 1
                return
            if name == 'alternatives' and self.alternatives:
                self.alternatives.pop()
            # A JATS abstract opens with the heading "Abstract": not its text.
            if name == 'title' and self.title_start is not None:
                if re.fullmatch(r'\s*(?:abstract|summary)\s*[:.]?\s*', ''.join(self.parts[self.title_start:]), re.I):
                    del self.parts[self.title_start:]
                self.title_start = None
        if name in self.block_tags:
            self.parts.append(' ')
        elif name not in self.inline_tags and not tag.startswith(('jats:', 'mml:')):
            self.parts.append('</' + tag + '>')


def _unwrap_declarations(value):
    """Drop comments and keep the text of CDATA sections, in one pass."""
    parts, done, unterminated = [], 0, set()
    for opening in re.finditer(r'<!--|<!\[CDATA\[', value):
        if opening.start() < done or opening[0] in unterminated:
            continue
        closing = '-->' if opening[0] == '<!--' else ']]>'
        end = value.find(closing, opening.end())
        if end < 0:
            unterminated.add(opening[0])
            continue
        parts.append(value[done:opening.start()])
        if closing == ']]>':
            parts.append(escape(value[opening.end():end], quote=False))
        done = end + len(closing)
    return ''.join(parts) + value[done:]


def plain_text(value):
    # Before '<' inside a comment or CDATA section can be escaped.
    value = _unwrap_declarations(value)
    # Any comment or CDATA opening left now is unterminated, so it is text.
    # Python's parser before 3.12.12 rescans the rest of the input for each one.
    value = re.sub(r'<!(?=--|\[CDATA\[)', '&lt;!', value)
    parser = _MetadataText({tag.lower() for tag in re.findall(r'</([^\s<>]+)\s*>', value)})
    parser.feed(re.sub(r'<(?![^<>]*>)', '&lt;', value))
    parser.close()
    return ' '.join(''.join(parser.parts).split())


def abstract_text(value):
    """Abstract text: JATS/MathML handled as in titles, then any remaining
    element tags (<xref>, <ext-link>, <p>) removed. "p<0.05" is kept."""
    # "T&lt;Tc and P&gt;Pc" is text: keep escaped signs apart from real tags.
    value = re.sub(r'(?i)&(?:lt|#0*60|#x0*3c);', '\ue000', value)
    value = re.sub(r'(?i)&(?:gt|#0*62|#x0*3e);', '\ue001', value)
    text = re.sub(r'</?[A-Za-z][\w:.\-]*(?:\s[^<>]*)?/?>', ' ', plain_text(value))
    return ' '.join(text.replace('\ue000', '<').replace('\ue001', '>').split())


def items(payload, *path):
    from research_common import ResearchError
    value = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            raise ResearchError('Metadata response is missing records: ' + '.'.join(path))
        value = value[key]
    if not isinstance(value, list):
        raise ResearchError('Metadata records must be a list: ' + '.'.join(path))
    return value


def field(item, key, expected, default=None):
    from research_common import ResearchError
    value = item.get(key)
    if value is None:
        return default
    if not isinstance(value, expected) or isinstance(value, bool):
        raise ResearchError('Invalid metadata field type: ' + key)
    return value


def title(item, key='title', array=False):
    from research_common import ResearchError
    value = field(item, key, list if array else str, [] if array else '')
    if array:
        if any(not isinstance(part, str) for part in value):
            raise ResearchError('Invalid metadata title list')
        value = next((part for part in value if part.strip()), '')
    value = ' '.join(value.split())
    if not value or value.casefold() == 'n/a':
        raise ResearchError('Article metadata has no usable title')
    return value


def names(raw, key='name'):
    """Keep every named slot and mark any dropped slot incomplete."""
    from research_common import ResearchError
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise ResearchError('Invalid metadata author list')
    parsed = []
    for author in raw:
        if not isinstance(author, dict):
            continue
        name = author.get(key)
        if key == 'crossref':
            name = author.get('name')
            if not isinstance(name, str) or not name.strip():
                name = ' '.join(value.strip() for value in (author.get('given'), author.get('family'))
                                if isinstance(value, str) and value.strip())
        if isinstance(name, str) and name.strip() and name.strip() not in {'N/A', 'None'}:
            parsed.append(name.strip())
    return parsed, bool(parsed) and len(parsed) == len(raw)


def objects(item, key):
    from research_common import ResearchError
    value = field(item, key, list, [])
    if any(not isinstance(row, dict) for row in value):
        raise ResearchError('Invalid metadata object list: ' + key)
    return value


def parse_items(raw, parser, source, previous=()):
    """Retain usable items on a failed response and expose indexed error evidence.

    A title-only paper is useful. An untitled identifier is retained in error
    evidence, rather than turned into a fabricated bibliography title.
    """
    from research_common import ResearchError, safe_error
    from research_cli import STATE, capture_records
    parsed, errors = [], []
    for index, item in enumerate(raw):
        try:
            if not isinstance(item, dict):
                raise ResearchError('Metadata item must be an object')
            parsed.append(parser(item))
        except (ResearchError, AttributeError, TypeError, ValueError, IndexError, KeyError) as error:
            entry = {'index': len(previous) + index, 'kind': 'invalid_item',
                     'error_type': type(error).__name__,
                     'message': safe_error(error) if isinstance(error, ResearchError)
                                else 'Invalid nested metadata shape (' + type(error).__name__ + ')'}
            if isinstance(item, dict):
                identity = item['paper'] if isinstance(item.get('paper'), dict) else item
                entry['identifiers'] = {key: identity[key] for key in ('DOI', 'doi', 'id', 'article_number', 'full_name')
                                        if isinstance(identity.get(key), (str, int)) and not isinstance(identity[key], bool)}
            errors.append(entry)
    if errors:
        if STATE:
            evidence = STATE.setdefault('provider_evidence', {}).setdefault(source.removesuffix('_search'), {})
            evidence.setdefault('metadata_errors', []).extend(errors)
            capture_records([*previous, *parsed], source)
        raise ResearchError(f'{source}: {len(errors)} invalid metadata item(s); {len(previous) + len(parsed)} usable record(s) retained')
    return parsed


def open_licence(license, now=None):
    """A Creative Commons licence for the published (or unspecified) version that
    has already started. An accepted-manuscript or embargoed licence does not
    make the article open access."""
    import time
    if 'creativecommons' not in field(license, 'URL', str, '').lower():
        return False
    version = license.get('content-version')
    if isinstance(version, str) and version.strip().lower() not in {'vor', 'unspecified', ''}:
        return False
    start = license.get('start') if isinstance(license.get('start'), dict) else {}
    stamp = start.get('timestamp')
    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
        begins = stamp / 1000
    else:
        parts = start.get('date-parts')
        day = parts[0] if isinstance(parts, list) and parts and isinstance(parts[0], list) else []
        if not day or not all(isinstance(value, int) and not isinstance(value, bool) for value in day):
            return True
        from datetime import datetime, timezone
        try:
            begins = datetime(*(day + [1, 1])[:3], tzinfo=timezone.utc).timestamp()
        except ValueError:
            return True
    return begins <= (time.time() if now is None else now)


def crossref_record(item, source, article_url):
    """Publisher Crossref parser, with typed optional fields and original evidence."""
    from research_common import ResearchError, doi_path
    record_title = plain_text(title(item, array=True))
    if not record_title:
        raise ResearchError('Article metadata has no usable title')
    authors, complete = names(item.get('author'), key='crossref')
    pub = field(item, 'published', dict, {}) or field(item, 'published-print', dict, {})
    parts = field(pub, 'date-parts', list, [])
    if any(not isinstance(part, list) for part in parts):
        raise ResearchError('Invalid metadata date-parts')
    year = parts[0][0] if parts and parts[0] else None
    if year is not None and (isinstance(year, bool) or not isinstance(year, (str, int))):
        raise ResearchError('Invalid metadata publication year')
    journals = field(item, 'container-title', list, [])
    if any(not isinstance(value, str) for value in journals):
        raise ResearchError('Invalid metadata container-title')
    licenses = objects(item, 'license')
    links = objects(item, 'link')
    is_oa = any(open_licence(license) for license in licenses)
    pdf_link = next((field(link, 'URL', str, '') for link in links
                     if field(link, 'content-type', str, '') == 'application/pdf'), '')
    doi = field(item, 'DOI', str, '').strip()
    return {'title': record_title, 'authors': authors, 'authors_complete': complete,
            'journal': plain_text(journals[0]) if journals else 'N/A',
            'year': str(year) if year is not None else 'N/A', 'doi': doi,
            'cited_by': field(item, 'is-referenced-by-count', (int, float), 0),
            'is_oa': is_oa, 'type': field(item, 'type', str, 'N/A'),
            'abstract': abstract_text(field(item, 'abstract', str, '')),
            'pdf_link': pdf_link, source + '_url': article_url.format(doi=doi_path(doi)) if doi else '',
            'provider_record': item}
