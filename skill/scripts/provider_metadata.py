"""Item-level metadata boundaries; imports neither configuration nor transports."""
import re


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


def names(raw, key='name', limit=None):
    """Keep named slots and mark every dropped slot or source cap incomplete."""
    from research_common import ResearchError
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise ResearchError('Invalid metadata author list')
    parsed = []
    for author in raw if limit is None else raw[:limit]:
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
    return parsed, bool(parsed) and len(parsed) == len(raw), limit is not None and len(raw) > limit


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


def crossref_record(item, source, article_url):
    """Publisher Crossref parser, with typed optional fields and original evidence."""
    from research_common import ResearchError
    record_title = title(item, array=True)
    authors, complete, truncated = names(item.get('author'), key='crossref', limit=5)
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
    is_oa = any('creativecommons' in field(license, 'URL', str, '').lower() for license in licenses)
    pdf_link = next((field(link, 'URL', str, '') for link in links
                     if field(link, 'content-type', str, '') == 'application/pdf'), '')
    doi = field(item, 'DOI', str, '').strip()
    return {'title': record_title, 'authors': authors, 'authors_complete': complete,
            'authors_truncated': truncated, 'journal': journals[0] if journals else 'N/A',
            'year': str(year) if year is not None else 'N/A', 'doi': doi,
            'cited_by': field(item, 'is-referenced-by-count', (int, float), 0),
            'is_oa': is_oa, 'type': field(item, 'type', str, 'N/A'),
            'abstract': re.sub(r'<[^>]+>', '', field(item, 'abstract', str, '')).strip(),
            'pdf_link': pdf_link, source + '_url': article_url.format(doi=doi) if doi else '',
            'provider_record': item}
