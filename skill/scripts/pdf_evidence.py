"""PDF article evidence. Run as a bounded subprocess; never alter original bytes."""
import json
from pathlib import Path
import re
import sys
import unicodedata
from io import BytesIO

from pypdf import PdfReader
from research_records import normalize_text, _author_comparison_name
from research_identifiers import normalize_doi


def doi_evidence_token(value, expected=''):
    """Keep DOI punctuation; remove only presentation marks at the token edge."""
    value = normalize_doi(value)
    # A known exact DOI can itself end in punctuation. Never strip its suffix.
    while value and value != expected:
        end = value[-1]
        if end in '.,;\"\'':
            value = value[:-1]
        elif end in ')]}>' and value.count(end) > value.count({')':'(', ']':'[', '}':'{', '>':'<'}[end]):
            value = value[:-1]
        else:
            break
    return value


def article_text(text):
    """Exclude a recognized bibliography and its continuation on later pages."""
    heading = re.search(
        r'^\s*(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?'
        r'(?:references(?:\s+and\s+notes)?|bibliography|literature cited|參考文獻)\s*[:.]?\s*$',
        text, re.I | re.M)
    return text[:heading.start()] if heading else text


def primary_doi_evidence(first, expected='', publication_names=()):
    """Recognize DOI publication headers without treating prose citations as headers."""
    found = []
    known_names = {normalize_text(name) for name in publication_names if isinstance(name, str)} - {'', 'n a', 'unknown'}
    before_body = True
    for line in article_text(first)[:3000].splitlines():
        if re.match(r'^\s*(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?'
                    r'(?:abstract|introduction|background|keywords|methods|materials and methods|'
                    r'results|discussion|conclusions?)\s*(?::.*|\.?)\s*$', line, re.I):
            before_body = False
        match = re.search(r'(?:\bdoi\s*:\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,9}/[^\s|]+)', line, re.I)
        if not match:
            continue
        raw_prefix = line[:match.start()]
        prefix = raw_prefix.strip(' |;\t')
        # A bare DOI line is a header only before a recognized body section:
        # line wrapping can leave a prose citation alone on the following line.
        # Explicit publication labels remain recognizable independently.
        header = (before_body and not prefix) or bool(re.fullmatch(
            r'(?:(?:research|original|review|journal)\s+article|article|review|'
            r'published(?:\s+online)?[^.!?]*|accepted[^.!?]*|'
            r'(?:e?issn|volume|vol\.|issue|journal)\b[^!?]*)', prefix, re.I))
        # A supplied venue can identify a journal-name banner without guessing
        # that arbitrary prose before a DOI is a publication header.
        header = header or bool(before_body and raw_prefix.rstrip().endswith('|')
                                and normalize_text(raw_prefix.rstrip()[:-1]) in known_names)
        if header:
            found.append(doi_evidence_token(match.group(1), expected))
    return list(dict.fromkeys(found))


def article_evidence(data, expected):
    reader = PdfReader(BytesIO(data), strict=True)
    texts = []
    for page in list(reader.pages[:2]):
        try:
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > 2 * 1024 * 1024:
                texts.append('')
                continue
            texts.append((page.extract_text() or '')[:50000])
        except Exception:
            texts.append('')
    text = '\n'.join(texts)
    first = texts[0] if texts else ''
    # Keep raw observations for review, but never use a recognized bibliography
    # as positive DOI, title, author or ArXiv evidence for its containing paper.
    identity_text = article_text(text)
    identity_first = article_text(first)
    wanted_doi = normalize_doi(expected.get('doi'))
    dois = list(dict.fromkeys(doi_evidence_token(m, wanted_doi) for m in re.findall(r'10\.\d{4,9}/[^\s|]+', first, re.I)))
    title = normalize_text(expected.get('title'))
    title_match = len(title) >= 15 and title in normalize_text(identity_text)
    authors = expected.get('authors') or []
    if isinstance(authors, str):
        authors = [authors.split(',')[0]]
    first_author = (_author_comparison_name(unicodedata.normalize('NFC', authors[0])).split()[-1:]
                    if authors else [])
    author_text = normalize_text(unicodedata.normalize('NFC', identity_first))
    author_title = normalize_text(unicodedata.normalize('NFC', expected.get('title') or ''))
    if len(author_title) >= 15:
        # Title words cannot also serve as independent author evidence. Work
        # after normalization so line wrapping and punctuation behave alike.
        author_text = author_text.replace(author_title, ' ')
    author_match = bool(first_author and first_author[0] in author_text.split())
    supplement = bool(re.search(r'^\s*(?:supporting information|supplementary (?:information|material|data))(?:\s*$|\s*[:\-])', first[:5000], re.I | re.M))
    arxiv = str(expected.get('arxiv_id') or '')
    primary_arxiv = re.findall(r'^\s*arxiv\s*:\s*((?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.\-]+/\d{7})(?:v[1-9]\d*)?)(?![\w.])', identity_first[:3000], re.I | re.M)
    same_arxiv = lambda value: value.casefold() == arxiv.casefold() if re.search(r'v[1-9]\d*$',arxiv) else re.sub(r'v[1-9]\d*$','',value,flags=re.I).casefold() == arxiv.casefold()
    arxiv_match = bool(arxiv and any(same_arxiv(value) for value in primary_arxiv))
    identity_dois = [doi_evidence_token(m, wanted_doi) for m in re.findall(r'10\.\d{4,9}/[^\s|]+', identity_first, re.I)]
    doi_match = bool(wanted_doi and wanted_doi in identity_dois)
    primary_dois = primary_doi_evidence(first, wanted_doi,
        (expected.get(key) for key in ('journal', 'venue', 'publicationName')))
    # A title/author match cannot override a conflicting primary identifier.
    mismatch = bool(wanted_doi and any(value != wanted_doi for value in primary_dois))
    mismatch = mismatch or bool(arxiv and primary_arxiv and not arxiv_match)
    strong_doi = doi_match and (title_match or author_match or (not title and wanted_doi in primary_dois))
    status = 'identity_mismatch' if mismatch else 'identity_verified' if (strong_doi or arxiv_match or (title_match and author_match)) and not supplement else 'needs_review'
    return {'structure': 'valid', 'identity_status': status, 'document_kind': 'supplement' if supplement else 'article_candidate',
            'doi_match': doi_match, 'arxiv_match': arxiv_match, 'title_match': title_match,
            'first_author_match': author_match, 'observed_dois': dois[:20], 'observed_arxiv_ids':primary_arxiv[:20], 'text_available': bool(text.strip()),
            'checked_pages': min(2, len(reader.pages))}


def main():
    from research_common import pdf_info, SETTINGS
    request = json.loads(sys.stdin.read())
    SETTINGS['max_bytes'] = request['max_bytes']
    data = Path(request['path']).read_bytes()
    info = pdf_info(data)
    info['validation'] = article_evidence(data, request.get('expected') or {})
    print(json.dumps(info))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error': type(error).__name__ + ': ' + str(error)}))
        sys.exit(1)
