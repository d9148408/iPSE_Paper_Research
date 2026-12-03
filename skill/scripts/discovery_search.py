"""Crossref/OpenAlex metadata adapters, sharing bounded HTTP and bibliography output."""
import argparse
from html import unescape
from html.parser import HTMLParser
import json
import os
import re
from urllib.parse import quote, urlsplit

from env_loader import load_env
from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_common import (ResearchError, safe_get, metadata_object, metadata_records,
                             positive_int, normalize_doi, require_doi)
import provider_metadata as metadata


class _MetadataText(HTMLParser):
    """Extract actual HTML/JATS text without treating '< y >' as a tag."""
    inline_tags = {'i', 'b', 'em', 'strong', 'u', 's', 'sub', 'sup', 'span', 'a',
                   'small', 'big', 'del', 'ins', 'tt', 'q', 'cite', 'code',
                   'italic', 'bold', 'sc', 'underline', 'monospace', 'roman',
                   'styled-content', 'inline-formula', 'tex-math', 'math', 'mi',
                   'mn', 'mo', 'mrow', 'msub', 'msup', 'msubsup', 'mfrac',
                   'mtext', 'semantics', 'annotation'}
    block_tags = {'p', 'div', 'br', 'sec', 'title'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        # Block boundaries need whitespace; inline tags (sub/sup/italic and
        # MathML tokens) must not split a scientific symbol or word.
        name = tag.split(':')[-1]
        if name in self.block_tags:
            self.parts.append(' ')
        elif name not in self.inline_tags and not tag.startswith(('jats:', 'mml:')):
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        name = tag.split(':')[-1]
        if name in self.block_tags:
            self.parts.append(' ')
        elif name not in self.inline_tags and not tag.startswith(('jats:', 'mml:')):
            self.parts.append('</' + tag + '>')


def text(value, markup=False):
    if isinstance(value,list):
        value = value[0] if value else ''
    value = str(value or '')
    if markup:
        parser = _MetadataText()
        parser.feed(value)
        parser.close()
        value = ''.join(parser.parts)
    else:
        value = unescape(value)
    return ' '.join(value.split())


def url(value):
    if not isinstance(value,str): return ''
    parsed = urlsplit(value)
    return value if parsed.scheme in {'http','https'} and parsed.hostname and not parsed.username else ''


def object_field(item,key):
    value=item.get(key)
    if value is None: return {}
    if not isinstance(value,dict): raise ResearchError('Invalid metadata object field: '+key)
    return value


def crossref_record(item):
    record_title = text(metadata.title(item, array=True), markup=True)
    if not record_title or record_title.casefold() == 'n/a':
        raise ResearchError('Article metadata has no usable title')
    author_names, complete, _ = metadata.names(item.get('author'), key='crossref')
    year = None
    for key in ('published','issued','published-online','published-print'):
        parts = metadata.field(object_field(item,key), 'date-parts', list, [])
        if any(not isinstance(part, list) for part in parts):
            raise ResearchError('Invalid Crossref date parts')
        if parts and parts[0]:
            year = parts[0][0]
            if year is not None and (isinstance(year, bool) or not isinstance(year, (str, int))):
                raise ResearchError('Invalid Crossref publication year')
            break
    doi = normalize_doi(metadata.field(item, 'DOI', str, ''))
    if doi and not re.fullmatch(r'10\.\d{4,9}/\S+', doi):
        raise ResearchError('Invalid Crossref DOI')
    journals = metadata.field(item, 'container-title', list, [])
    if any(not isinstance(value, str) for value in journals):
        raise ResearchError('Invalid Crossref container-title')
    links = metadata.objects(item, 'link')
    licenses = metadata.objects(item, 'license')
    for license in licenses:
        metadata.field(license, 'URL', str, '')
    pdf_links = []
    for link in links:
        location = metadata.field(link, 'URL', str, '')
        if metadata.field(link, 'content-type', str, '') == 'application/pdf' and url(location):
            pdf_links.append(location)
    return {'title':record_title, 'authors':author_names, 'authors_complete':complete,
        'year':year, 'doi':doi, 'journal':text(journals, markup=True),
        'abstract':text(metadata.field(item, 'abstract', str, ''), markup=True),
        'url':url(metadata.field(item, 'URL', str, '')) or ('https://doi.org/'+doi if doi else ''),
        'volume':metadata.field(item, 'volume', str, ''),
        'issue':metadata.field(item, 'issue', str, ''), 'pages':metadata.field(item, 'page', str, ''),
        'work_type':metadata.field(item, 'type', str, ''),
        'citation_count':metadata.field(item, 'is-referenced-by-count', (int, float)),
        'pdf_links':pdf_links, 'licenses':licenses, 'provider_record':item}


def abstract_from_index(index):
    if not index: return ''
    if not isinstance(index,dict): raise ResearchError('Invalid OpenAlex abstract index')
    words = {}
    for word, positions in index.items():
        if not isinstance(positions,list): raise ResearchError('Invalid abstract positions')
        for position in positions:
            if type(position) is not int or not 0 <= position < 50000:
                raise ResearchError('Abstract position exceeds supported bounds')
            if position in words and words[position] != word:
                raise ResearchError('Conflicting OpenAlex abstract positions')
            words[position] = str(word)
    return ' '.join(words[i] for i in sorted(words))


def openalex_record(item):
    authorships = item.get('authorships') or []
    if not isinstance(authorships,list):
        raise ResearchError('Invalid OpenAlex authorships')
    authors = []
    for authorship in authorships:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get('author')
        author = author if isinstance(author, dict) else {}
        name = authorship.get('raw_author_name')
        if not isinstance(name, str) or not name.strip():
            name = author.get('display_name')
        if isinstance(name, str) and name.strip() and name.strip() not in {'N/A', 'None'}:
            authors.append(name.strip())
    ids = object_field(item,'ids')
    primary = object_field(item,'primary_location')
    oa = object_field(item,'best_oa_location')
    biblio = object_field(item,'biblio')
    return {'title':text(item.get('title') or item.get('display_name')), 'authors':authors,
        'authors_complete':bool(authors) and len(authors) == len(authorships)
                           and not item.get('is_authors_truncated',False),
        'year':item.get('publication_year'), 'doi':normalize_doi(item.get('doi') or ids.get('doi')),
        'openalex_id':item.get('id',''),
        'pmid':str(ids.get('pmid') or '').rstrip('/').split('/')[-1],
        'pmcid':str(ids.get('pmcid') or '').rstrip('/').split('/')[-1],
        'journal':object_field(primary,'source').get('display_name',''),
        'abstract':abstract_from_index(item.get('abstract_inverted_index')),
        'url':url(primary.get('landing_page_url')) or url(item.get('id')),
        'volume':biblio.get('volume',''),
        'issue':biblio.get('issue',''),
        'pages':'-'.join(str(v) for v in [biblio.get('first_page'),biblio.get('last_page')] if v),
        'work_type':item.get('type',''), 'citation_count':item.get('cited_by_count'),
        'oa_pdf_url':url(oa.get('pdf_url')), 'oa_location_version':oa.get('version'),
        'oa_license':oa.get('license'), 'provider_record':item}


def fetch(source, query=None, doi=None, count=5, year=None, sort='relevance', anonymous=False):
    if source not in {'crossref','openalex'}: raise ResearchError('Unknown discovery source')
    if bool(query) == bool(doi): raise ResearchError('Choose one query or DOI')
    if type(count) is not int or not 1 <= count <= 100: raise ResearchError('count must be 1..100')
    if sort not in {'relevance','date','citations'}: raise ResearchError('Unsupported sort')
    headers = {'User-Agent':'ipse-paper-research/2.2 (academic research)', 'Accept':'application/json'}
    params = {}
    key_mode = 'public'
    if source == 'crossref':
        endpoint = 'https://api.crossref.org/works'
        if doi:
            endpoint += '/'+quote(normalize_doi(doi),safe='')
        else:
            params = {'query':query, 'rows':count, 'sort':{'relevance':'relevance','date':'published','citations':'is-referenced-by-count'}[sort], 'order':'desc'}
            if year: params['filter'] = f'from-pub-date:{year}-01-01,until-pub-date:{year}-12-31'
    else:
        endpoint = 'https://api.openalex.org/works'
        key = '' if anonymous else os.environ.get('OPENALEX_API_KEY','')
        if key: headers['Authorization'] = 'Bearer '+key
        key_mode = 'configured-key' if key else 'anonymous'
        if doi:
            endpoint += '/https://doi.org/'+quote(normalize_doi(doi),safe='')
        else:
            params = {'search':query, 'per_page':count, 'page':1}
            if year: params['filter'] = 'publication_year:'+str(year)
            if sort != 'relevance': params['sort'] = {'date':'publication_date:desc','citations':'cited_by_count:desc'}[sort]
    response = safe_get(endpoint, params=params, headers=headers, timeout=30)
    try:
        if response.status_code == 404 and doi:
            return {'total':0, 'results':[], 'truncated':False, 'mode':key_mode, 'pages_fetched':1}
        response.raise_for_status()
        data = metadata_object(response.json())
    finally:
        response.close()
    if source == 'crossref':
        if data.get('status') != 'ok' or not isinstance(data.get('message'),dict):
            raise ResearchError('Unexpected Crossref response envelope')
        message = data['message']
        raw = [message] if doi else metadata.items(message,'items')
        total = 1 if doi else message.get('total-results',len(raw))
        def parse_crossref(item):
            record = crossref_record(item)
            if doi:
                require_doi(doi, record['doi'])
            return record
        records = metadata.parse_items(raw[:count], parse_crossref, source + '_search')
    else:
        raw = [data] if doi else metadata_records(data,'results')
        total = 1 if doi else object_field(data,'meta').get('count',len(raw))
        records = [openalex_record(item) for item in raw[:count]]
    if doi:
        require_doi(doi,records[0].get('doi') if records else None)
    records = [r for r in records if r['title']]
    if doi and not records: raise ResearchError('Article metadata has no title')
    total = total if type(total) is int and total >= 0 else len(raw)
    return {'total':total,'results':records,'returned':len(records),'truncated':total>len(records),
            'omitted_without_title':len(raw[:count])-len(records), 'mode':key_mode, 'pages_fetched':1}


def main(source, argv=None):
    parser = argparse.ArgumentParser(description=f'{source}: general scholarly metadata, DOI lookup and OA-link hints; no PDF download.')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('-q','--query')
    modes.add_argument('--doi')
    parser.add_argument('-n','--count',type=positive_int,default=None)
    parser.add_argument('--year',type=int)
    parser.add_argument('--sort',choices=['relevance','date','citations'],default=None)
    parser.add_argument('--anonymous',action='store_true',help='OpenAlex only: ignore configured key for this request')
    add_common_arguments(parser)
    args = parser.parse_args(argv)
    if args.count is not None and args.count > 100: parser.error('count must be <= 100; this command retrieves one page')
    if args.query is not None and not args.query.strip(): parser.error('Query cannot be blank')
    if args.year is not None and not 1000 <= args.year <= 9999: parser.error('year must have four digits')
    if args.doi:
        if not re.fullmatch(r'10\.\d{4,9}/\S+',normalize_doi(args.doi)): parser.error('Invalid DOI')
        if args.year is not None or args.sort is not None or args.count is not None:
            parser.error('DOI lookup does not accept search count/year/sort')
    args.count = args.count if args.count is not None else 5
    args.sort = args.sort or 'relevance'
    if source == 'crossref' and args.anonymous: parser.error('Crossref is public; --anonymous is OpenAlex-only')
    if args.version_policy != 'any': parser.error('Metadata discovery does not filter PDF publication versions')
    configure_common(args, {'__file__':source+'_search.py','OUTPUT_DIR':source+'_papers'})
    load_env()
    result = fetch(source,args.query,args.doi,args.count,args.year,args.sort,args.anonymous)
    capture_records(result,source+'_search')
    STATE['provider_evidence'] = {source:{k:v for k,v in result.items() if k!='results'}}
    print(json.dumps({'source':source,'metadata_only':True,'total':result['total'],
                      'returned':len(result['results']),'truncated':result['truncated']},ensure_ascii=False))
    for record in result['results']:
        from research_common import safe_error
        print(safe_error(record['title']),safe_error(record['doi'] or record.get('openalex_id','')))
