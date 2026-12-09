"""
ACL Anthology 搜尋與下載工具

執行模式（兩種，完全獨立）：
  1. HTML 解析模式  （預設；兩階段快速搜尋，直接解析 ACL Anthology 頁面）
  2. Scrapling 模式 （加 --scrapling；使用 StealthyFetcher 爬取，
                      對網路環境有限制時可提高成功率）

- NLP / 計算語言學領域最完整論文庫
- 收錄 ACL、EMNLP、NAACL、COLING、EACL 等所有 ACL 組織旗下會議
- PDF 可用性與授權須逐篇核對
- 無需 API Key

搜尋策略（快速兩階段）：
  階段 1：從 ACL Anthology event 頁面一次取得所有標題，做關鍵字快速過濾
  階段 2：僅針對命中的論文請求詳情頁（取摘要、DOI、作者等）

使用方式：
    python acl_search.py -q "transformer attention" -n 10
    python acl_search.py -q "machine translation" --venue acl --year 2024
    python acl_search.py -q "named entity recognition" --venue emnlp --year 2023 --download
    python acl_search.py -q "NER" --scrapling --venue emnlp --year 2023
    python acl_search.py --list-venues
"""

from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_common import selector_text
from research_common import (validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli)
import re
import sys
import urllib.parse
import json
import time
import argparse
import requests
from pathlib import Path
from datetime import datetime

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None


def _require_beautifulsoup() -> None:
    if BeautifulSoup is None:
        raise SystemExit("beautifulsoup4 is required. Install with: pip install beautifulsoup4")

# ── 設定 ──────────────────────────────────────────────────────────────────────
OUTPUT_DIR = Path("acl_papers")
ACL_BASE   = "https://aclanthology.org"
HEADERS    = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

# 主要 ACL 會議 event 名稱對照
# event 頁面 URL：https://aclanthology.org/events/{event_name}-{year}/
ACL_VENUES = {
    "acl":      {"name": "ACL",    "events": ["acl"]},
    "emnlp":    {"name": "EMNLP",  "events": ["emnlp"]},
    "naacl":    {"name": "NAACL",  "events": ["naacl"]},
    "eacl":     {"name": "EACL",   "events": ["eacl"]},
    "coling":   {"name": "COLING", "events": ["coling"]},
    "findings": {"name": "Findings","events": ["findings-acl", "findings-emnlp", "findings-naacl"]},
    "conll":    {"name": "CoNLL",  "events": ["conll"]},
    "semeval":  {"name": "SemEval","events": ["semeval"]},
    "tacl":     {"name": "TACL",   "events": ["tacl"]},
    "cl":       {"name": "CL",     "events": ["cl"]},
}

# 近年預設掃描會議（無 venue 指定時）
DEFAULT_SCAN = ["acl", "emnlp", "naacl"]


def _get(url: str) -> requests.Response:
    r = safe_get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    content_type = r.headers.get('Content-Type', '').casefold()
    if content_type and 'html' not in content_type:
        raise ResearchError('ACL returned a non-HTML response')
    if not re.search(r'<[A-Za-z][^>]*>', r.text):
        raise ResearchError('ACL response has no HTML structure')
    return r


def _element_text(element) -> str:
    """Case-protection spans sit inside words; only blocks separate text."""
    for block in element.find_all(['p', 'br', 'div', 'li', 'h4', 'h5', 'h6']):
        block.insert_before(' ')
        block.insert_after(' ')
    return ' '.join(element.get_text().split())


def get_titles_from_event(event_name: str, year: int) -> list[tuple[str, str]]:
    """
    從 event 頁面一次取得所有 (paper_id, title) 對。
    速度快：只需一個 HTTP 請求就能取得整個會議的論文標題列表。
    """
    url = f"{ACL_BASE}/events/{event_name}-{year}/"
    try:
        r    = _get(url)
        soup = BeautifulSoup(r.text, 'html.parser')
        links = soup.select('span.d-block strong a')
        if not links:
            message = soup.get_text(' ', strip=True).casefold()
            if not re.search(r'no (?:papers|results|proceedings)(?: found| available| for)', message):
                raise ResearchError('Unrecognized ACL event page: missing paper list')
        entries = []
        for a in links:
            href  = a.get('href', '').strip('/')
            pid   = href.split('/')[-1]
            title = _element_text(a)
            # 排除 proceedings 封面（paper_id 含數字）
            if (re.fullmatch(r'(?:[A-Z]\d{2}-\d{4}|\d{4}\.[A-Za-z0-9_.-]+\.\d+)', pid)
                    and not re.search(r'(?:\.0|-[1-9]000)$', pid)):
                entries.append((pid, title))
        return entries
    except requests.HTTPError as e:
        if e.response.status_code == 404:
            return []
        raise


def parse_paper_detail(paper_id: str) -> dict | None:
    """取得單篇論文詳情（摘要、作者、DOI）。每篇需一次 HTTP 請求。"""
    url = f"{ACL_BASE}/{paper_id}/"
    try:
        r    = _get(url)
        soup = BeautifulSoup(r.text, 'html.parser')
        if not soup.select_one('meta[name="citation_title"], h2#title, #title'):
            raise ResearchError('Unrecognized ACL article detail page')

        # 作者
        authors = [name for meta in soup.find_all('meta', attrs={'name': 'citation_author'})
                   if (name := meta.get('content', '').strip())]
        if not authors:
            # The lead paragraph lists authors; editors appear elsewhere, and
            # a bare /people/ link is site navigation rather than a person.
            links = (soup.select_one('p.lead') or soup).find_all('a', href=lambda x: x and re.search(r'/people/[^/?#]+', str(x)))
            authors = [name for a in links if (name := _element_text(a))]

        # 摘要
        abstract_div = soup.find('div', class_='acl-abstract')
        abstract = _element_text(abstract_div) if abstract_div else ''
        abstract = re.sub(r'^Abstract\b\s*:?\s*', '', abstract).strip()

        # DOI
        doi_meta = soup.find('meta', attrs={'name': 'citation_doi'})
        doi = str(doi_meta.get('content', '')).strip() if doi_meta else ''

        # 會議名稱（meta tag）
        venue_meta = (soup.find('meta', attrs={'name': 'citation_journal_title'}) or
                      soup.find('meta', attrs={'name': 'citation_conference_title'}))
        venue = str(venue_meta.get('content', '')).strip() if venue_meta else ''

        title_meta = soup.find('meta', attrs={'name': 'citation_title'})
        title = ' '.join(str(title_meta.get('content', '')).split()) if title_meta else ''

        return {"authors": authors, "abstract": abstract, "doi": doi, "venue_full": venue,
                "title": title}
    except RECOVERABLE_ERRORS as e:
        raise ResearchError('ACL article detail failed: ' + safe_error(e)) from None


_STOPWORDS = frozenset("a an and are as at be by for from in into is it of on or the their this to via "
                       "with without using based towards toward".split())


@validate_count
def search_papers(query: str, count: int = 10,
                  venue: str = None, year: int = None) -> dict:
    """
    兩階段搜尋：
    1. 快速取得 event 頁面所有標題 → 關鍵字過濾（O(1) 請求 per venue）
    2. 僅對命中論文取詳情頁（抓摘要/作者等）
    """
    query_lower = query.lower()
    # Words, without quotes; "of", "the" and similar would match every title.
    words = re.findall(r"[\w][\w+\-.]*", query_lower)
    query_terms = [w for w in words if w not in _STOPWORDS] or words

    def title_match(title: str) -> bool:
        tl = title.lower()
        return any(t in tl for t in query_terms)

    def relevance(title: str, abstract: str = "") -> tuple:
        """Whole-word hits first: "ner" is also inside "generation"."""
        text = f"{title} {abstract}".lower()
        words = sum(bool(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", text)) for t in query_terms)
        return words, sum(t in text for t in query_terms)

    # 決定掃描範圍
    current_year = datetime.now().year
    venues_to_scan = []
    if venue and year:
        key = venue.lower()
        events = ACL_VENUES.get(key, {}).get("events", [key])
        venues_to_scan = [(e, year) for e in events]
    elif venue:
        key = venue.lower()
        events = ACL_VENUES.get(key, {}).get("events", [key])
        venues_to_scan = [(e, yr) for e in events for yr in [current_year, current_year - 1]]
    elif year:
        venues_to_scan = [(e, year) for k in DEFAULT_SCAN
                         for e in ACL_VENUES[k]["events"]]
    else:
        venues_to_scan = [(e, yr) for k in DEFAULT_SCAN
                         for e in ACL_VENUES[k]["events"]
                         for yr in [current_year, current_year - 1]]

    # 階段 1：批量取標題 + 快速過濾
    total_scanned = 0
    candidates    = []   # [(paper_id, title, event_name, year)]

    for event_name, yr in venues_to_scan:
        print(f"  📖 掃描 {event_name.upper()} {yr}...", end=' ', flush=True)
        entries = get_titles_from_event(event_name, yr)
        total_scanned += len(entries)
        matched = [(pid, title, event_name, yr)
                   for pid, title in entries if title_match(title)]
        print(f"{len(entries)} 篇，命中 {len(matched)} 筆")
        candidates.extend(matched)
        # 標題命中已足夠，避免過多詳情請求
        if sum(relevance(c[1])[0] > 0 for c in candidates) >= count * 5:
            break

    if not candidates:
        return {"total": 0, "scanned": total_scanned, "results": []}

    candidates.sort(key=lambda c: relevance(c[1]), reverse=True)

    # 階段 2：只對命中論文取詳情（最多取 count*2 篇）
    print(f"\n  🔎 取詳情（共 {min(len(candidates), count * 2)} 篇）...")
    detailed, failed = [], []
    for pid, title, event_name, yr in candidates[:count * 2]:
        try:
            detail = parse_paper_detail(pid) or {}
        except ResearchError as error:
            failed.append({'paper_id': pid, 'message': safe_error(error)})
            detail = {}
        year_str = str(yr)
        venue_full = detail.get("venue_full") or event_name.split('-')[0].upper()
        paper = {
            "paper_id": pid,
            "title":    title,
            "authors":  detail.get("authors", ""),
            "year":     year_str,
            "venue":    venue_full,
            "doi":      detail.get("doi", ""),
            "abstract": detail.get("abstract", ""),
            "pdf_url":  f"{ACL_BASE}/{pid}.pdf",
            "acl_url":  f"{ACL_BASE}/{pid}/",
        }
        score = relevance(title, paper["abstract"])
        detailed.append((score, paper))
        time.sleep(0.1)  # 禮貌性延遲

    if failed and len(failed) == len(detailed):
        raise ResearchError(failed[0]['message'])

    # 按相關度排序
    detailed.sort(key=lambda x: x[0], reverse=True)
    results = [p for _, p in detailed[:count]]

    data = {"total": len(candidates), "scanned": total_scanned, "results": results}
    if failed:
        data["detail_errors"] = failed
    return data


def print_results(data: dict):
    capture_records(data, 'acl_search')
    results = data.get("results", [])
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = ", ".join(authors) if isinstance(authors, list) else authors
        print(f"    作者    : {author_text[:80]}{'...' if len(author_text) > 80 else ''}")
        print(f"    會議    : {r['venue']}  ({r['year']})")
        print(f"    DOI     : {r['doi'] or '—'}")
        print(f"    ACL ID  : {r['paper_id']}")
        if r["abstract"]:
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要    : {snippet}")
        print(f"    🔓 PDF  : {r['pdf_url']}")
        print(f"    頁面    : {r['acl_url']}")
    print(f"\n{'='*70}")
    total   = data.get("total", len(results))
    scanned = data.get("scanned", 0)
    print(f"共找到 {total} 筆標題命中（掃描 {scanned} 篇），顯示前 {len(results)} 筆")


@checked_download
def download_pdf(pdf_url: str, title: str, output_dir: Path) -> bool:
    """下載 ACL Anthology PDF（授權以逐篇頁面為準）。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, pdf_url)

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    print(f"  ⬇️  下載：{title[:60]}...")
    try:
        r = safe_get(pdf_url, headers=HEADERS, timeout=60, allow_redirects=True)
        if r.status_code == 200 and (
            "pdf" in r.headers.get("Content-Type", "").lower()
            or r.content[:4] == b"%PDF"
        ):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity=pdf_url)
            print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
            return True
        else:
            print(f"  ❌ HTTP {r.status_code}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    return False


def save_json(results: list, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"acl_{safe}.json"
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


_ACL_ID = r'(?:[A-Z]\d{2}-\d{4}|\d{4}\.[A-Za-z0-9_.-]+\.\d+)'
_ACL_HOSTS = frozenset({'aclanthology.org', 'www.aclanthology.org'})
# Pre-2020 identifiers start with a letter per venue; Findings has none.
_LEGACY_LETTER = {'acl': 'P', 'naacl': 'N', 'emnlp': 'D', 'eacl': 'E', 'coling': 'C',
                  'conll': 'K', 'semeval': 'S', 'tacl': 'Q', 'cl': 'J', 'findings': ''}
_LEGACY_VENUE = {letter: venue for venue, letter in _LEGACY_LETTER.items() if letter}
_SEARCH_TITLE_SUFFIX = re.compile(r'\s*[-|–—]\s*ACL Anthology\s*$', re.IGNORECASE)


def _acl_paper_id(url: str, _redirects: int = 1) -> str:
    """ACL ID from an Anthology article or PDF URL; '' for anything else."""
    parts = urllib.parse.urlsplit(str(url or '').strip())
    host = (parts.hostname or '').lower()
    if _redirects and re.fullmatch(r'(?:www\.)?google\.[a-z.]+', host) and parts.path == '/url':
        query = urllib.parse.parse_qs(parts.query)
        target = (query.get('q') or query.get('url') or [''])[0]
        return _acl_paper_id(target, _redirects - 1)
    if parts.scheme not in ('http', 'https') or host not in _ACL_HOSTS:
        return ''
    path = parts.path.strip('/')
    if path.endswith('.pdf'):
        path = path[:-4]
    if not re.fullmatch(_ACL_ID, path) or re.search(r'(?:\.0|-[1-9]000)$', path):
        return ''   # volumes, people, events, front matter
    return path


def _acl_id_year(paper_id: str) -> str:
    modern = re.match(r'(\d{4})\.', paper_id)
    if modern:
        return modern.group(1)
    legacy = re.match(r'[A-Z](\d{2})-', paper_id)
    if legacy:
        yy = int(legacy.group(1))
        return str(1900 + yy if yy >= 50 else 2000 + yy)
    return ''


def _acl_id_event(paper_id: str) -> str:
    """Event part of a modern ID: 2024.findings-emnlp.12 -> findings-emnlp."""
    match = re.fullmatch(r'\d{4}\.([A-Za-z0-9_-]+)\.\d+', paper_id)
    return match.group(1).lower() if match else ''


def _acl_id_matches(paper_id: str, venue: str = None, year: int = None) -> bool:
    """Client-side venue/year filter; the hosted search ignores both."""
    found_year = _acl_id_year(paper_id)
    if year and found_year and found_year != str(year):
        return False
    if not venue:
        return True
    key = venue.lower()
    event = _acl_id_event(paper_id)
    if event:
        events = ACL_VENUES.get(key, {}).get('events', [key])
        return any(event == e or event.startswith(e + '-') for e in events)
    if key in _LEGACY_LETTER:
        return bool(_LEGACY_LETTER[key]) and paper_id.startswith(_LEGACY_LETTER[key])
    return True   # an unlisted venue cannot be read from a legacy ID


def _gsc_hits(page, venue: str = None, year: int = None) -> list[tuple[str, str]]:
    """(paper_id, title) from Google Programmable Search rows, in page order.

    Ads, promotions and hits that are not Anthology articles are skipped;
    an article indexed as both page and PDF appears once.
    """
    hits, seen = [], set()
    for row in page.css('.gsc-webResult'):
        # `.gsc-results.gsc-webResult` is the container of the result rows.
        # (Scrapling's element.css() also matches the element itself.)
        if row.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " gsc-webResult ")]') or row.xpath('ancestor-or-self::*[contains(@class, "gsc-adBlock") or contains(@class, "promotion")]'):
            continue
        for link in row.css('a.gs-title, .gs-title a'):
            attrib = getattr(link, 'attrib', {}) or {}
            paper_id = (_acl_paper_id(attrib.get('data-ctorig', ''))
                        or _acl_paper_id(attrib.get('href', '')))
            if paper_id:
                break
        else:
            continue
        if paper_id in seen or not _acl_id_matches(paper_id, venue, year):
            continue
        seen.add(paper_id)
        title = _SEARCH_TITLE_SUFFIX.sub('', selector_text(link, ''))
        hits.append((paper_id, title))
    return hits


def _gsc_results(hits: list[tuple[str, str]], venue: str = None, year: int = None) -> dict:
    """Article details for search hits, fetched as the standard search does."""
    results, failed = [], []
    for paper_id, title in hits:
        try:
            # Without beautifulsoup4 the hits keep their search-page titles.
            detail = (parse_paper_detail(paper_id) or {}) if BeautifulSoup else {}
        except ResearchError as error:
            failed.append({'paper_id': paper_id, 'message': safe_error(error)})
            detail = {}
        event = _acl_id_event(paper_id)
        results.append({
            "paper_id": paper_id,
            # Search titles may be cut short; the article page has the full one.
            "title":    detail.get("title") or title or "N/A",
            "authors":  detail.get("authors", ""),
            "year":     _acl_id_year(paper_id) or (str(year) if year else "N/A"),
            "venue":    (detail.get("venue_full") or (event.split('-')[0].upper() if event else '')
                         or (venue.upper() if venue else "N/A")),
            "doi":      detail.get("doi", ""),
            "abstract": detail.get("abstract", ""),
            "pdf_url":  f"{ACL_BASE}/{paper_id}.pdf",
            "acl_url":  f"{ACL_BASE}/{paper_id}/",
        })
        time.sleep(0.1)  # 禮貌性延遲

    if failed and len(failed) == len(results):
        raise ResearchError(failed[0]['message'])
    data = {"total": len(results), "results": results}
    if failed:
        data["detail_errors"] = failed
    return data


@validate_count
def search_scrapling(query: str, count: int = 10,
                      venue: str = None, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 ACL Anthology 搜尋頁面。
    適用於網路環境受限或 requests 被封鎖的情況。
    ACL Anthology 本身無 bot 防護，此模式主要提供 TLS 指紋偽造的備援。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("acl_search.py/search_scrapling failed") from None

    params = urllib.parse.urlencode({"q": query})
    if venue:
        params += f"&filter=venue:{venue.upper()}"
    if year:
        params += f"&filter=year:{year}"
    url = f"{ACL_BASE}/search/?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("acl_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    # The Anthology search page renders Google Programmable Search results.
    hits = _gsc_hits(page, venue=venue, year=year)
    if hits:
        data = _gsc_results(hits[:count], venue=venue, year=year)
        print(f"  ✅ [Scrapling] 找到 {len(data['results'])} 筆")
        return data

    # Earlier Anthology search layouts. The row's own links give the ACL ID; year
    # and venue come from that ID, never from the requested filters. A pdf/bib
    # badge supplies only the ID, so the title is the text of the title link.
    items = (
        page.css('.search-result-title') or
        page.css('p.d-sm-flex') or
        page.css('span.d-block strong')
    )
    results, seen = [], set()
    for item in items:
        paper_id, title = '', ''
        for link in item.css('a'):
            href = (getattr(link, 'attrib', {}) or {}).get('href', '')
            found = _acl_paper_id(urllib.parse.urljoin(ACL_BASE + '/', href))
            badge = urllib.parse.urlsplit(href).path.endswith(('.pdf', '.bib', '.xml'))
            if not badge and not title:
                title = selector_text(link, '')
                paper_id = found or paper_id
            elif found and not paper_id:
                paper_id = found
        if paper_id:
            if paper_id in seen or not _acl_id_matches(paper_id, venue, year):
                continue
            seen.add(paper_id)
        elif venue or year:
            continue   # without an ID the row cannot be matched to the filters
        event = _acl_id_event(paper_id)
        results.append({
            "paper_id": paper_id,
            "title":    _SEARCH_TITLE_SUFFIX.sub('', title) or "N/A",
            "authors":  "",
            "year":     _acl_id_year(paper_id) or "N/A",
            "venue":    ((event.split('-')[0] if event else _LEGACY_VENUE.get(paper_id[:1], '')).upper()
                         or "N/A"),
            "doi":      "",
            "abstract": "",
            "pdf_url":  f"{ACL_BASE}/{paper_id}.pdf" if paper_id else "",
            "acl_url":  f"{ACL_BASE}/{paper_id}/" if paper_id else "",
        })
        if len(results) >= count:
            break
    if results:
        print(f"  ✅ [Scrapling] 找到 {len(results)} 筆")
        return {"total": len(results), "results": results}

    print("  ⚠️  Scrapling：找不到搜尋結果")
    print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
    # fallback: 若 Scrapling 搜尋失敗，改用一般 requests 兩階段搜尋
    print("  ℹ️  改用標準兩階段搜尋...")
    note = {'from': 'scrapling', 'to': 'standard',
            'reason': 'The Scrapling search page had no usable results; the standard event-page search ran instead.'}
    if STATE:
        STATE.setdefault('provider_evidence', {})['transport_fallback'] = note
    data = search_papers(query, count=count, venue=venue, year=year)
    if isinstance(data, dict):
        # The standard search is not limited to one results page.
        data['transport_fallback'] = note
    return data


def list_venues():
    print("\n📋 ACL Anthology 支援會議列表：\n")
    full_names = {
        "acl":     "Annual Meeting of the Association for Computational Linguistics",
        "emnlp":   "Conference on Empirical Methods in Natural Language Processing",
        "naacl":   "Annual Conference of the North American Chapter of the ACL",
        "eacl":    "European Chapter of the ACL",
        "coling":  "International Conference on Computational Linguistics",
        "findings":"Findings of ACL/EMNLP/NAACL",
        "conll":   "Conference on Natural Language Learning",
        "semeval": "International Workshop on Semantic Evaluation",
        "tacl":    "Transactions of the Association for Computational Linguistics",
        "cl":      "Computational Linguistics (Journal)",
    }
    print(f"{'縮寫':<12} 全名")
    print("-" * 70)
    for k in ACL_VENUES:
        print(f"{k:<12} {full_names.get(k, '')}")
    print("\n使用範例：")
    print("  python acl_search.py -q 'machine translation' --venue acl --year 2024")
    print("  python acl_search.py -q 'BERT fine-tuning' --venue emnlp --year 2023")
    print("  python acl_search.py -q 'summarization' --year 2024   # 跨主要會議搜尋")


def main():
    parser = argparse.ArgumentParser(
        description="ACL Anthology 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（兩階段 HTML）  : python acl_search.py -q "transformer attention"
  Scrapling（備援）    : python acl_search.py -q "NER" --scrapling

使用範例：
  基本搜尋              : python acl_search.py -q "transformer attention"
  指定會議+年份         : python acl_search.py -q "machine translation" --venue acl --year 2024
  搜尋+下載 PDF（免費） : python acl_search.py -q "NER" --venue emnlp --year 2023 --download
  搜尋+儲存 JSON        : python acl_search.py -q "summarization" --save
  Scrapling 模式        : python acl_search.py -q "NER" --scrapling --venue emnlp --year 2023
  查看所有支援會議      : python acl_search.py --list-venues
        """
    )
    parser.add_argument("--query",       "-q", default=None,
                        help="搜尋關鍵字（支援多詞，以空格分隔）")
    parser.add_argument("--venue",             default=None,
                        help="會議縮寫（acl/emnlp/naacl/eacl/coling/...）")
    parser.add_argument("--year",        "-y", type=int, default=None,
                        help="出版年份（如 2024）")
    parser.add_argument("--count",       "-n", type=positive_int, default=10,
                        help="回傳筆數（預設 10）")
    parser.add_argument("--download",    "-d", action="store_true",
                        help="下載 PDF（ACL Anthology 逐篇驗證）")
    parser.add_argument("--save",              action="store_true",
                        help="儲存結果為 JSON 至 acl_papers/")
    parser.add_argument("--list-venues",       action="store_true",
                        help="列出所有支援的會議縮寫")
    parser.add_argument("--scrapling",         action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 爬取 ACL Anthology，作為備援）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "acl_search")

    if args.list_venues:
        list_venues()
        return

    if not args.query:
        parser.error("請指定 --query 搜尋關鍵字（或使用 --list-venues 查看支援會議）")

    if not args.scrapling:
        _require_beautifulsoup()

    print(f"\n🔍 搜尋 ACL Anthology：「{args.query}」", end='')
    if args.venue:
        print(f"（venue：{args.venue.upper()}）", end='')
    if args.year:
        print(f"（year：{args.year}）", end='')
    print(f"（{args.count} 筆）\n")

    if args.scrapling:
        data = search_scrapling(args.query, count=args.count,
                                venue=args.venue, year=args.year)
    else:
        data = search_papers(args.query, count=args.count,
                             venue=args.venue, year=args.year)

    print_results(data)
    failed = data.get('detail_errors', [])
    if failed:
        STATE.setdefault('provider_evidence', {}).setdefault('acl', {})['detail_errors'] = failed

    if args.save:
        label = f"{args.query}_{args.venue or 'all'}_{args.year or 'allyear'}"
        save_json(data["results"], label)

    if args.download:
        if not data["results"]:
            return
        print(f"\n📥 開始下載 PDF（ACL Anthology 逐篇驗證，儲存至 {OUTPUT_DIR}/）\n")
        success = 0
        for r in data["results"]:
            if download_pdf(r["pdf_url"], r["title"], OUTPUT_DIR):
                success += 1
            time.sleep(0.3)
        print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")

    if failed:
        raise ResearchError(f'ACL: {len(failed)} article detail page(s) failed; '
                            'affected results carry the title only')


if __name__ == "__main__":
    run_cli(main)
