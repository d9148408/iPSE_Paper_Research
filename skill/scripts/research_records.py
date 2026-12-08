"""Portable, source-preserving bibliography records and exports (no credentials)."""
import csv
import hashlib
import io
import json
import re
import unicodedata
from urllib.parse import unquote


def normalize_text(value):
    # NFKC composes accents and folds ligatures and full-width forms.
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', str(value or '')).casefold()))


# Values that providers print when a field is missing.
# "Na" is a surname and "Unknown" can be a title word, so neither is listed.
_PLACEHOLDERS = {'n/a', 'none', 'null', 'not available'}


def is_placeholder(value):
    return str(value or '').strip().casefold() in _PLACEHOLDERS


# Words that mark a corporate author, whose name may contain "and".
_ORGANISATION = re.compile(
    r'\b(?:administration|agency|association|board|centre|center|college|commission|committee|consortium|'
    r'council|department|foundation|group|institute|institution|ministry|office|organi[sz]ation|programme|'
    r'program|society|university|network|collaboration|team|working\s+party)\b', re.I)


def split_author_text(text):
    """Split a one-string author list without splitting a corporate name.

    Semicolons separate names when present, since a name may then hold a comma
    ("Smith, John; Doe, Jane"). "Smith, John and Doe, Jane" is the BibTeX form.
    """
    if ';' in text:
        parts = text.split(';')
    else:
        pieces = re.split(r'\s+and\s+', text)
        parts = pieces if len(pieces) > 1 and all(piece.count(',') == 1 for piece in pieces) else text.split(',')
    names = []
    for part in parts:
        part = part.strip()
        pieces = [piece.strip() for piece in re.split(r'\s+and\s+|^and\s+', part)]
        names.extend([part] if _ORGANISATION.search(part) else pieces)
    return [name for name in names if name]


def display_authors(authors, more=False, limit=5):
    """Console text only; records and exports keep every name."""
    if isinstance(authors, list):
        more = more or len(authors) > limit
        authors = ', '.join(authors[:limit])
    return authors + ' et al.' if authors and more else authors


def publication_version(value):
    return {'publishedversion': 'published', 'published': 'published',
            'acceptedversion': 'accepted', 'accepted': 'accepted',
            'submittedversion': 'preprint', 'preprint': 'preprint'}.get(str(value or '').casefold(), 'unknown')


def normalize_record(row, source):
    from research_common import normalize_doi, safe_data
    authors = row.get('authors') or row.get('author') or []
    truncated_authors = bool(re.search(r'\bet\s+al\.?|\u2026|\.{3}', str(authors), re.I))
    if isinstance(authors, str):
        authors = split_author_text(authors)
    authors = [str(a.get('name') or ' '.join(filter(None, [a.get('given'), a.get('family')])))
               if isinstance(a, dict) else str(a) for a in authors]
    authors = [re.sub(r'(?:\s+|^)et\s+al\.?\s*$', '', a, flags=re.I).strip() for a in authors]
    authors = [re.sub(r'\s*(?:\u2026|\.{3})', '', a).strip() for a in authors]
    authors = [a for a in authors if a and not is_placeholder(a)]
    # Match the same four-digit range accepted by discovery --year, including
    # historical publications. Date strings retain their year component.
    year = re.search(r'\b[1-9][0-9]{3}\b', str(row.get('year') or row.get('published') or row.get('publication_date') or row.get('date') or ''))
    arxiv = str(row.get('arxiv_id') or '').strip()
    arxiv = re.sub(r'^https?://[^/]+/(?:abs|pdf)/', '', arxiv).removesuffix('.pdf')
    # One spelling per identifier, so the same paper merges across providers.
    arxiv = re.sub(r'(?i)^arxiv:\s*', '', arxiv)  # case is kept: math.AG is canonical
    pmcid = str(row.get('pmcid') or row.get('pmc_id') or '').strip()
    pmcid = re.sub(r'(?i)^(?:pmc)?(\d+)$', r'PMC\1', pmcid)
    pmid = re.sub(r'(?i)^pmid:\s*', '', str(row.get('pmid') or '').strip())
    provider = str(source).removesuffix('_search')
    identifiers = {k: str(v) for k, v in {'doi': normalize_doi(row.get('doi')), 'pmid': pmid,
        'pmcid': pmcid, 'arxiv': arxiv, 'core': row.get('core_id'),
        's2': row.get('paper_id') if provider == 's2' else None,
        'openalex': row.get('openalex_id') if provider == 'openalex' else None,
        'acl': row.get('paper_id') if provider == 'acl' else None,
        'ieee': row.get('article_id') if provider == 'ieee' else None,
        'pii': row.get('pii') if provider == 'elsevier' else None}.items() if v}
    version = publication_version(row.get('publication_version') or row.get('version'))
    doi = normalize_doi(row.get('doi'))
    if arxiv and version == 'unknown' and (not doi or doi.startswith('10.48550/')):
        version = 'preprint'
    title = '' if is_placeholder(row.get('title')) else str(row.get('title') or '')
    venue = next((value for value in (row.get('venue'), row.get('journal')) if value and not is_placeholder(value)), '')
    record = {'schema_version': 1, 'kind': row.get('kind', 'paper'), 'title': title,
              'authors': authors, 'authors_complete': bool(authors) and not truncated_authors and row.get('authors_complete', True),
              'year': int(year[0]) if year else None, 'identifiers': identifiers,
              'venue': venue, 'abstract': '' if is_placeholder(row.get('abstract')) else row.get('abstract') or '',
              'url': next((row.get(key) for key in ('url', 'pub_url', 'pubmed_url', 's2_url', 'arxiv_url',
                                                  'acl_url', 'sd_url', 'springer_url', 'tandf_url', 'wiley_url') if row.get(key)), ''),
              'publication_version': version, 'license': row.get('license') or '',
              'sources': [{'provider': source, 'record': row}], 'conflicts': []}
    # Mask every value in the structure, including provider metadata.
    return safe_data(record)


def _arxiv_parts(value):
    """Split an ArXiv ID into its work identity and revision (0 if unstated)."""
    match = re.fullmatch(r'(.*?)(?:v([1-9]\d*))?', str(value), re.I)
    return match[1].casefold(), int(match[2] or 0)


def _compatible_records(candidate, record):
    if candidate['kind'] != record['kind']:
        return False
    old, ids = candidate['identifiers'], record['identifiers']
    same = [_arxiv_parts(old[k])[0] == _arxiv_parts(ids[k])[0] if k == 'arxiv' else old[k] == ids[k]
            for k in old.keys() & ids.keys()]
    if not all(same):
        return False
    shared = bool(same)
    weak = (normalize_text(record['title']) == normalize_text(candidate['title'])
            and len(normalize_text(record['title'])) >= 20 and record.get('year')
            and record['year'] == candidate.get('year') and record['authors'] and candidate['authors']
            and _author_comparison_name(record['authors'][0]) == _author_comparison_name(candidate['authors'][0]))
    return bool(shared or weak)


def _author_comparison_name(name):
    """Compare an explicit Family, Given spelling without rewriting source names."""
    name = str(name)
    if name.count(',') == 1:
        family, given = name.split(',')
        if normalize_text(family) and normalize_text(given):
            name = given + ' ' + family
    return normalize_text(name)


def _author_key(name):
    """Family name and first initial, for spellings such as "J Smith" or "Smith J."."""
    name = str(name).strip()
    if name.count(',') == 1:
        family, given = name.split(',')
    else:
        initials = re.fullmatch(r'(.+?)\s+((?:[A-Z]\.?\s*){1,3})', name)
        if initials:  # "Smith JA", "Smith J." (PubMed, Scopus)
            family, given = initials[1], initials[2]
        else:
            parts = name.rsplit(None, 1)
            given, family = parts if len(parts) == 2 else ('', name)
    family, given = normalize_text(family).split(), normalize_text(given)
    return (family[-1], given[0]) if family and given else None


def _same_author(old, new):
    old_name, new_name = _author_comparison_name(old), _author_comparison_name(new)
    if old_name == new_name:
        return True
    # Initials may give way to a full name, never a full name to initials:
    # "Smith, A." need not be Alice Smith.
    key = _author_key(old)
    return key is not None and key == _author_key(new) and len(new_name) > len(old_name)


def _fuller_names(old, new):
    """The new list, keeping the fuller spelling of each name both lists hold
    ("John Smith" over "Smith J"), so initials never replace a full name."""
    names, index = [], 0
    for name in new:
        if index < len(old) and _same_author(old[index], name):
            earlier = old[index]
            index += 1
            if len(_author_comparison_name(earlier)) > len(_author_comparison_name(name)):
                name = earlier
        names.append(name)
    return names


def _author_extension(old, new):
    """Only promote compatible ordered author lists; never invent or reorder names.

    Names match when spelled alike, or by family name and first initial, since
    an abbreviated list ("J Smith") is what a fuller list usually replaces.
    """
    remaining = iter(new)
    return all(any(_same_author(name, value) for value in remaining) for name in old)


def _merge_into(target, record):
        first, second = target['identifiers'].get('arxiv'), record['identifiers'].get('arxiv')
        target['identifiers'].update(record['identifiers'])
        if first and second and first != second:
            revisions = _arxiv_parts(first)[1], _arxiv_parts(second)[1]
            # Prefer the latest stated revision over an unversioned spelling.
            target['identifiers']['arxiv'] = first if revisions[0] >= revisions[1] else second
            conflict = {'field': 'arxiv_version', 'values': [first, second]}
            if all(revisions) and revisions[0] != revisions[1] and conflict not in target['conflicts']:
                target['conflicts'].append(conflict)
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
                    target['authors'] = _fuller_names(old or [], new)
                    target['authors_complete'] = bool(record.get('authors_complete'))
                # Two complete lists of the same people: keep the fuller
                # spelling of each name, whichever came first.
                elif (target.get('authors_complete') and record.get('authors_complete')
                        and len(new) == len(old or [])):
                    target['authors'] = _fuller_names(old or [], new)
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
            # Spreadsheets also evaluate a formula after a leading TAB or CR.
            writer.writerow(["'" + str(v) if str(v).startswith(('=', '+', '-', '@', '\t', '\r')) else v for v in values])
        return out.getvalue()
    # Every line break a reader may honour, so a value cannot start a new tag.
    clean = lambda value: re.sub(r'[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+', ' ', str(value or ''))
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
            # \{ still counts toward BibTeX's brace balance; these do not unbalance it.
            mapping = {'\\': r'\textbackslash{}', '{': r'\textbraceleft{}', '}': r'\textbraceright{}', '%': r'\%', '&': r'\&',
                       '_': r'\_', '#': r'\#', '$': r'\$', '^': r'\textasciicircum{}', '~': r'\textasciitilde{}'}
            return ''.join(mapping.get(c, c) for c in clean(value))
        def verbatim(value):
            # DOI and URL fields are read verbatim by BibTeX styles: escaping
            # "_" or "%" would change the identifier. Only braces and
            # backslashes, which BibTeX cannot carry, are percent-encoded.
            return clean(value).replace('\\', '%5C').replace('{', '%7B').replace('}', '%7D')

        def person(name):
            # "Food and Drug Administration" is one author, not two.
            return '{' + tex(name) + '}' if re.search(r'\sand\s', name, re.I) else tex(name)

        items, used = [], {}
        for r in records:
            key = 'ipse' + hashlib.sha256(json.dumps([r['identifiers'], r['title']], sort_keys=True).encode()).hexdigest()[:12]
            used[key] = used.get(key, 0) + 1
            key += '' if used[key] == 1 else chr(ord('a') + (used[key] - 2) % 26) + str((used[key] - 2) // 26 or '')
            fields = {'title': tex(r['title']), 'author': ' and '.join(person(a) for a in r['authors']),
                      'year': tex(r['year']), 'doi': verbatim(r['identifiers'].get('doi')),
                      'journal': tex(r['venue']), 'url': verbatim(r['url']),
                      'note': tex('Version: ' + r['publication_version'])}
            items.append(('@misc{' if r['kind'] == 'repository' else '@article{') + key + ',\n' + ',\n'.join('  ' + k + ' = {' + v + '}' for k, v in fields.items() if v) + '\n}\n')
        return '\n'.join(items)
    raise ValueError('Unsupported export format: ' + format)
