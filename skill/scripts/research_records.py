"""Portable, source-preserving bibliography records and exports (no credentials)."""
import csv
import hashlib
import io
import json
import re
from urllib.parse import unquote


def normalize_text(value):
    return ' '.join(re.findall(r'\w+', str(value or '').casefold()))


def publication_version(value):
    return {'publishedversion': 'published', 'published': 'published',
            'acceptedversion': 'accepted', 'accepted': 'accepted',
            'submittedversion': 'preprint', 'preprint': 'preprint'}.get(str(value or '').casefold(), 'unknown')


def normalize_record(row, source):
    from research_common import normalize_doi, safe_error
    authors = row.get('authors') or row.get('author') or []
    truncated_authors = bool(re.search(r'\bet\s+al\.?', str(authors), re.I))
    if isinstance(authors, str):
        authors = [a.strip() for a in re.split(r';|,|\s+and\s+', authors) if a.strip()]
    authors = [str(a.get('name') or ' '.join(filter(None, [a.get('given'), a.get('family')])))
               if isinstance(a, dict) else str(a) for a in authors]
    authors = [re.sub(r'(?:\s+|^)et\s+al\.?\s*$', '', a, flags=re.I).strip() for a in authors]
    authors = [a for a in authors if a and a not in {'N/A', 'None'}]
    # Match the same four-digit range accepted by discovery --year, including
    # historical publications. Date strings retain their year component.
    year = re.search(r'\b[1-9][0-9]{3}\b', str(row.get('year') or row.get('published') or row.get('publication_date') or row.get('date') or ''))
    arxiv = str(row.get('arxiv_id') or '')
    arxiv = re.sub(r'^https?://[^/]+/(?:abs|pdf)/', '', arxiv).removesuffix('.pdf')
    provider = str(source).removesuffix('_search')
    identifiers = {k: str(v) for k, v in {'doi': normalize_doi(row.get('doi')), 'pmid': row.get('pmid'),
        'pmcid': row.get('pmcid') or row.get('pmc_id'), 'arxiv': arxiv, 'core': row.get('core_id'),
        's2': row.get('paper_id') if provider == 's2' else None,
        'openalex': row.get('openalex_id') if provider == 'openalex' else None,
        'acl': row.get('paper_id') if provider == 'acl' else None,
        'ieee': row.get('article_id') if provider == 'ieee' else None,
        'pii': row.get('pii') if provider == 'elsevier' else None}.items() if v}
    version = publication_version(row.get('publication_version') or row.get('version'))
    if arxiv and version == 'unknown':
        version = 'preprint'
    title = str(row.get('title') or '')
    record = {'schema_version': 1, 'kind': row.get('kind', 'paper'), 'title': title,
              'authors': authors, 'authors_complete': bool(authors) and not truncated_authors and row.get('authors_complete', True),
              'year': int(year[0]) if year else None, 'identifiers': identifiers,
              'venue': row.get('venue') or row.get('journal') or '', 'abstract': row.get('abstract') or '',
              'url': next((row.get(key) for key in ('url', 'pub_url', 'pubmed_url', 's2_url', 'arxiv_url',
                                                  'acl_url', 'sd_url', 'springer_url', 'tandf_url', 'wiley_url') if row.get(key)), ''),
              'publication_version': version, 'license': row.get('license') or '',
              'sources': [{'provider': source, 'record': row}], 'conflicts': []}
    # Apply masking to the entire serialized structure, including provider metadata.
    return json.loads(safe_error(json.dumps(record, ensure_ascii=False, default=str)))


def _compatible_records(candidate, record):
    if candidate['kind'] != record['kind']:
        return False
    old, ids = candidate['identifiers'], record['identifiers']
    if any(old[k] != ids[k] for k in old.keys() & ids.keys()):
        return False
    shared = any(old[k] == ids[k] for k in old.keys() & ids.keys())
    weak = (normalize_text(record['title']) == normalize_text(candidate['title'])
            and len(normalize_text(record['title'])) >= 20 and record.get('year')
            and record['year'] == candidate.get('year') and record['authors'] and candidate['authors']
            and normalize_text(record['authors'][0]) == normalize_text(candidate['authors'][0]))
    return bool(shared or weak)


def _author_comparison_name(name):
    """Compare an explicit Family, Given spelling without rewriting source names."""
    name = str(name)
    if name.count(',') == 1:
        family, given = name.split(',')
        if normalize_text(family) and normalize_text(given):
            name = given + ' ' + family
    return normalize_text(name)


def _author_extension(old, new):
    """Only promote compatible ordered author lists; never invent or reorder names."""
    remaining = iter(_author_comparison_name(name) for name in new)
    return all(any(value == _author_comparison_name(name) for value in remaining) for name in old)


def _merge_into(target, record):
        target['identifiers'].update(record['identifiers'])
        for field in ('title', 'authors', 'year', 'venue', 'abstract', 'url', 'publication_version', 'license'):
            old, new = target.get(field), record.get(field)
            if not old and new:
                target[field] = new
                if field == 'authors':
                    target['authors_complete'] = record['authors_complete']
                continue
            if old and new and old != new:
                conflict = {'field': field, 'values': [old, new]}
                if conflict not in target['conflicts']:
                    target['conflicts'].append(conflict)
            if field == 'authors' and new and _author_extension(old or [], new):
                if (not target.get('authors_complete') and
                        (record.get('authors_complete') or len(new) > len(old or []))):
                    target['authors'] = list(new)
                    target['authors_complete'] = bool(record.get('authors_complete'))
        for conflict in record.get('conflicts', []):
            if conflict not in target['conflicts']:
                target['conflicts'].append(conflict)
        for source in record['sources']:
            if source not in target['sources']:
                target['sources'].append(source)
        if target['publication_version'] != record['publication_version']:
            target['publication_version'] = 'unknown'


def merge_records(records):
    """Merge compatible connected records until newly bridged identifiers stabilize."""
    merged = []
    for rank, record in enumerate(records):
        target = (rank, json.loads(json.dumps(record)))
        index = 0
        while index < len(merged):
            candidate = merged[index]
            if not _compatible_records(candidate[1], target[1]):
                index += 1
                continue
            merged.pop(index)
            first, second = sorted((candidate, target), key=lambda pair: pair[0])
            _merge_into(first[1], second[1])
            target = first
            # The added IDs may connect a previously checked component.
            index = 0
        merged.append(target)
    return [record for _, record in sorted(merged, key=lambda pair: pair[0])]


def export_records(records, format):
    if format == 'json':
        return json.dumps(records, ensure_ascii=False, indent=2) + '\n'
    if format == 'jsonl':
        return ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records)
    if format == 'csv':
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        writer.writerow(['title', 'authors', 'year', 'doi', 'venue', 'version', 'sources'])
        for r in records:
            values = [r['title'], '; '.join(r['authors']), r['year'], r['identifiers'].get('doi', ''),
                      r['venue'], r['publication_version'], '; '.join(s['provider'] for s in r['sources'])]
            writer.writerow(["'" + str(v) if str(v).startswith(('=', '+', '-', '@')) else v for v in values])
        return out.getvalue()
    clean = lambda value: re.sub(r'[\r\n]+', ' ', str(value or ''))
    if format == 'ris':
        items = []
        for r in records:
            fields = [('TY', 'COMP' if r['kind'] == 'repository' else 'JOUR'), ('TI', r['title']), *[('AU', a) for a in r['authors']],
                      ('PY', r['year']), ('DO', r['identifiers'].get('doi')), ('JO', r['venue']), ('UR', r['url']),
                      ('N1', 'Version: ' + r['publication_version']), ('ER', '')]
            items.append('\n'.join(f'{key}  - {clean(value)}' for key, value in fields if value or key == 'ER') + '\n')
        return '\n'.join(items)
    if format == 'bibtex':
        def tex(value):
            mapping = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '%': r'\%', '&': r'\&',
                       '_': r'\_', '#': r'\#', '$': r'\$', '^': r'\textasciicircum{}', '~': r'\textasciitilde{}'}
            return ''.join(mapping.get(c, c) for c in clean(value))
        items = []
        for r in records:
            key = 'ipse' + hashlib.sha256(json.dumps([r['identifiers'], r['title']], sort_keys=True).encode()).hexdigest()[:12]
            fields = {'title': r['title'], 'author': ' and '.join(r['authors']), 'year': r['year'],
                      'doi': r['identifiers'].get('doi'), 'journal': r['venue'], 'url': r['url'],
                      'note': 'Version: ' + r['publication_version']}
            items.append(('@misc{' if r['kind'] == 'repository' else '@article{') + key + ',\n' + ',\n'.join('  ' + k + ' = {' + tex(v) + '}' for k, v in fields.items() if v) + '\n}\n')
        return '\n'.join(items)
    raise ValueError('Unsupported export format: ' + format)
