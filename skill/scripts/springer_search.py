"""
Springer Nature 論文搜尋與下載工具

查詢與下載模式（依設定選用）：
  1. CrossRef API      （預設；無需任何 Key；使用 CrossRef 公開 DOI 資料庫）
  2. Springer 官方 API （在專用 .env 設定 SPRINGER_API_KEY / SPRINGER_OA_API_KEY 後自動啟用）
     - SPRINGER_OA_API_KEY：Open Access API，僅搜尋 OA 全文（含 PDF 直連）
     - SPRINGER_META_API_KEY：Meta API，搜尋全部收錄（OA + 非 OA）
     - SPRINGER_API_KEY：與 SPRINGER_OA_API_KEY 同義（舊版相容）
  3. Scrapling 模式 （加 --scrapling；使用 StealthyFetcher 直接爬取 SpringerLink 網站，
                      繞過 Cloudflare/Bot 防護；需事先安裝 Scrapling）

使用方式：
    python springer_search.py --query "deep learning" --count 10
    python springer_search.py --query "neural network" --download
    python springer_search.py --doi 10.1007/s12145-025-01845-6 --download
    python springer_search.py --query "transformer" --scrapling
    python springer_search.py --query "LLM" --scrapling --download
    python springer_search.py --query "BERT" --oa          # 強制使用 OA API
    python springer_search.py --query "BERT" --meta        # 強制使用 Meta API

API Keys（在專用 .env 設定）：
    SPRINGER_OA_API_KEY   = Open Access API（搜尋 OA 全文，含 HTML/PDF）
    SPRINGER_META_API_KEY = Meta API（搜尋全資料庫 metadata）
    SPRINGER_API_KEY      = 與 SPRINGER_OA_API_KEY 同義

速率限制（官方文件，以 per-minute 計）：
    - 按分鐘計；超過回傳 429，腳本自動退避重試
    - 實際限額依 API 方案與服務端回應為準
"""

from provider_metadata import items as metadata_items, parse_items, crossref_record, abstract_text as _markup_text
from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_records import display_authors, normalize_text
from research_common import (selector_text, metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli, doi_path)
import os
import re
import json
import time
import argparse
import urllib.parse
import requests
from pathlib import Path
from env_loader import load_env

# ── 設定 ──────────────────────────────────────────────────────────────────────
load_env(strict=False)  # reported by configure_common
# API Keys（由上方 load_env 從專用 .env 載入）
SPRINGER_OA_API_KEY   = os.environ.get("SPRINGER_OA_API_KEY", "")
SPRINGER_META_API_KEY = os.environ.get("SPRINGER_META_API_KEY", "")
# SPRINGER_API_KEY 與 SPRINGER_OA_API_KEY 同義（舊版相容）
SPRINGER_API_KEY = os.environ.get("SPRINGER_API_KEY", "") or SPRINGER_OA_API_KEY

CROSSREF_URL        = "https://api.crossref.org/works"
SPRINGER_OA_URL     = "https://api.springernature.com/openaccess/json"
SPRINGER_META_URL   = "https://api.springernature.com/meta/v2/json"
OUTPUT_DIR          = Path("springer_papers")

HEADERS = {
    "User-Agent": "ipse-paper-research/2.0 (academic research)",
    "Accept": "application/json",
}

SPRINGER_PREFIXES = ("10.1007/", "10.1038/", "10.1057/", "10.1065/",
                     "10.1208/", "10.1617/", "10.1007/s")


def is_springer(doi: str) -> bool:
    return any(doi.startswith(p) for p in SPRINGER_PREFIXES)


# ── Mode 1: CrossRef API ──────────────────────────────────────────────────────

@validate_count
def search_crossref(query: str, count: int = 10,
                    year: int = None, publisher: str = "springer") -> dict:
    """使用 CrossRef API 搜尋 Springer Nature 論文（免費，無需 Key）。"""
    filter_parts = ["prefix:10.1007", "prefix:10.1038"]
    if year:
        filter_parts += [f"from-pub-date:{year}", f"until-pub-date:{year}"]

    params = {
        "query":  query,
        "filter": ",".join(filter_parts),
        "rows":   min(count, 100),
        "select": ("DOI,title,author,container-title,published,abstract,"
                   "is-referenced-by-count,URL,link,license,type"),
        "sort":   "relevance",
    }

    r = safe_get(CROSSREF_URL, headers=HEADERS, params=params, timeout=30)
    r.raise_for_status()
    data  = metadata_object(r.json())
    items = metadata_items(data, "message", "items")
    total = data.get("message", {}).get("total-results", 0)

    results = parse_items(items, _parse_crossref_item, "springer_search")
    return {"total": total, "results": results}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _creators(rec):
    """(creator slots, names); null or non-object slots count as unnamed."""
    creators = rec.get("creators")
    creators = creators if isinstance(creators, list) else []
    names = [_text(c.get("creator")) for c in creators if isinstance(c, dict)]
    return creators, [name for name in names if name]


def _abstract_text(raw):
    """Springer abstracts may be text or {"h1": "Abstract", "p": ...}."""
    if isinstance(raw, dict):
        raw = raw.get("p", "")
    if isinstance(raw, list):
        raw = " ".join(str(x) for x in raw)
    # Element tags only: "k<1 and Re>2000" is text, and entities are decoded.
    return _markup_text(str(raw or ""))


def _parse_crossref_item(item):
    return crossref_record(item, "springer", "https://link.springer.com/article/{doi}")


# ── Mode 2a: Springer Open Access API ────────────────────────────────────────

def _springer_links(record: dict) -> tuple[str, str]:
    """Use supplied link formats without treating an HTML URL as a PDF."""
    pdf_link = html_url = ""
    for link in record.get("url") or []:
        value = link.get("value") or ""
        if not isinstance(value, str) or urllib.parse.urlsplit(value).scheme not in {"http", "https"}:
            continue
        link_format = str(link.get("format") or "").casefold()
        if link_format in {"pdf", "application/pdf"} and not pdf_link:
            pdf_link = value
        elif link_format in {"html", ""} and not html_url:
            html_url = value
    return pdf_link, html_url


# ── Springer API requests ─────────────────────────────────────────────────────

_SPRINGER_PAGE = 25  # The basic plan refuses larger pages.
# Quotes, field constraints and boolean operators mean the caller wrote the query.
_SPRINGER_SYNTAX = re.compile(r'"|(?<!\S)[a-z]+:\S|(?<!\S)(?:AND|OR|NOT)(?!\S)')


def _springer_stages(query: str) -> list:
    """The basic plan cannot sort by relevance, so ask the narrowest query first."""
    if _SPRINGER_SYNTAX.search(query):
        return [query]
    stages = [f'keyword:"{query}"']
    if len(query.split()) > 1:
        stages.append(f'"{query}"')
    return stages + [query]


def _springer_relevance(record: dict, query: str) -> tuple:
    phrase = normalize_text(query)
    terms = set(phrase.split())
    title = normalize_text(record.get("title"))
    abstract = record.get("abstract")
    abstract = normalize_text(abstract if isinstance(abstract, str) else _abstract_text(abstract))
    return (f" {phrase} " in f" {title} ", len(terms & set(title.split())),
            f" {phrase} " in f" {abstract} ", len(terms & set(abstract.split())))


def _springer_page(url: str, api_key: str, label: str, q: str, size: int, start: int) -> tuple:
    params = {"q": q, "p": size, "s": start, "api_key": api_key}
    r = safe_get(url, headers=HEADERS, params=params, timeout=30)
    if r.status_code == 429:
        print(f"  ⚠️  [{label}] 429 速率限制，等待 5s 後重試...")
        delay = retry_delay(r.headers.get('Retry-After'), default=5, maximum=30)
        r.close()
        time.sleep(delay)
        r = safe_get(url, headers=HEADERS, params=params, timeout=30)
    # A search without matches is answered with HTTP 404, not an empty list.
    if r.status_code == 404 and "No data was found" in r.text:
        r.close()
        return [], 0
    r.raise_for_status()
    try:
        data = metadata_object(r.json())
        records = metadata_records(data, "records")
        total = int((metadata_records(data, "result") or [{}])[0].get("total", len(records)))
    except (ValueError, TypeError, AttributeError) as error:
        raise ResearchError(f"{label}: unreadable response: {safe_error(error)}") from None
    return records, total


def _springer_records(url: str, api_key: str, label: str,
                      query: str, count: int, year: int = None) -> tuple:
    """Return (records, total, why the list is incomplete or '')."""
    count = min(count, 50)
    # year: is a premium constraint; the date range is not.
    dates = f" datefrom:{year}-01-01 dateto:{year}-12-31" if year else ""
    stages = _springer_stages(query)
    ranked = len(stages) > 1
    chosen, seen, total, failure = [], set(), 0, None
    for stage in stages:
        found, start = [], 1
        while len(found) < count:
            size = _SPRINGER_PAGE if ranked else min(count - len(found), _SPRINGER_PAGE)
            try:
                # Group an OR/NOT query so the date range limits all of it.
                grouped = f"({stage})" if dates and re.search(r'(?<!\S)(?:OR|NOT)(?!\S)', stage) else stage
                records, stage_total = _springer_page(url, api_key, label, grouped + dates, size, start)
            except RECOVERABLE_ERRORS as error:
                if not (chosen or found):
                    raise
                failure = error
                break
            total = max(total, stage_total)
            found += records
            start += len(records)
            if not records or start > stage_total:
                break
        if ranked:
            found.sort(key=lambda record: _springer_relevance(record, query), reverse=True)
        before = len(chosen)
        for record in found:
            identity = str(record.get("doi") or record.get("identifier")
                           or json.dumps(record, sort_keys=True, default=str))
            if identity not in seen:
                seen.add(identity)
                chosen.append(record)
        loose = min(len(chosen), count) - before if ranked and stage == query else 0
        if loose > 0:
            print(f"  ⚠️  [{label}] {loose} 筆僅為全文字詞比對（取最新者），與查詢的關聯可能很弱")
        if failure is not None or len(chosen) >= count:
            break
    incomplete = ""
    if failure is not None:
        incomplete = (f"{label}: 後續請求失敗，僅保留已取得的 {min(len(chosen), count)} 筆，"
                      f"結果不完整：{safe_error(failure)}")
        print(f"  ⚠️  {incomplete}")
    return chosen[:count], total, incomplete


@validate_count
def search_springer_oa(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Springer Nature Open Access API（需 SPRINGER_OA_API_KEY）。
    只搜尋 OA 全文，可取得 HTML + PDF 直連；含摘要、DOI、作者等完整 metadata。
    """
    records, total, incomplete = _springer_records(
        SPRINGER_OA_URL, SPRINGER_OA_API_KEY or SPRINGER_API_KEY,
        "OA API", query, count, year)

    def parse(rec):
        creators, authors = _creators(rec)
        doi = _text(rec.get("doi"))

        # OA API 提供 openAccessType 與直連 URL
        oa_type  = rec.get("openAccessType", "")
        pdf_link, html_url = _springer_links(rec)

        abstract_text = _abstract_text(rec.get("abstract", ""))

        return {
            "title":        rec.get("title", "N/A"),
            "authors":      authors,
            "authors_complete": bool(authors) and len(authors) == len(creators),
            "provider_record": rec,
            "journal":      rec.get("publicationName", "N/A"),
            "year":         str(rec.get("publicationDate") or "N/A")[:4],
            "doi":          doi,
            "cited_by":     0,
            "is_oa":        True,  # OA API 只回傳 OA 文章
            "oa_type":      oa_type,
            "type":         rec.get("contentType", "N/A"),
            "abstract":     abstract_text,
            "pdf_link":     pdf_link,
            "springer_url": html_url or (f"https://link.springer.com/article/{doi_path(doi)}" if doi else ""),
        }
    # One malformed record keeps the others (recorded, run exits nonzero).
    results = parse_items(records, parse, "springer_search")
    return {"total": total, "results": results, "incomplete": incomplete}


# ── Mode 2b: Springer Meta API ────────────────────────────────────────────────

@validate_count
def search_springer_api(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Springer Nature Meta API（需 SPRINGER_META_API_KEY）。
    搜尋全資料庫（OA + 非 OA），保留 metadata 與供應商提供的 PDF 直連。
    """
    records, total, incomplete = _springer_records(
        SPRINGER_META_URL, SPRINGER_META_API_KEY or SPRINGER_API_KEY,
        "Meta API", query, count, year)

    def parse(rec):
        creators, authors = _creators(rec)
        doi = _text(rec.get("doi"))
        pdf_link, html_url = _springer_links(rec)
        return {
            "title":        rec.get("title", "N/A"),
            "authors":      authors,
            "authors_complete": bool(authors) and len(authors) == len(creators),
            "provider_record": rec,
            "journal":      rec.get("publicationName", "N/A"),
            "year":         str(rec.get("publicationDate") or "N/A")[:4],
            "doi":          doi,
            "cited_by":     0,
            "is_oa":        str(rec.get("openaccess") or "false").lower() == "true",
            "type":         rec.get("contentType", "N/A"),
            "abstract":     (rec["abstract"] if isinstance(rec.get("abstract"), str)
                             else _abstract_text(rec.get("abstract"))),
            "pdf_link":     pdf_link,
            "springer_url": html_url or (f"https://link.springer.com/article/{doi_path(doi)}" if doi else ""),
        }
    results = parse_items(records, parse, "springer_search")
    return {"total": total, "results": results, "incomplete": incomplete}


# ── Mode 3: Scrapling（完全獨立，直接爬取 SpringerLink）─────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 SpringerLink 搜尋頁面。
    完全獨立運作，無需任何 API Key。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("springer_search.py/search_scrapling failed") from None

    params = urllib.parse.urlencode({"query": query, "search-within": "Journal"})
    if year:
        params += f"&facet-year={year}"
    url = f"https://link.springer.com/search?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("springer_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    # SpringerLink search result selectors（多層 fallback）
    items = (
        page.css('li[data-test="search-result-item"]') or
        page.css('[data-test="search-result-item"]') or
        page.css('.app-card') or
        page.css('.c-card')
    )

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果（SpringerLink 可能更新了 HTML 結構）")
        print(f"  ℹ️  頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題
        title_el = (
            item.css('a[data-test="title-link"]') or
            item.css('h2 a') or
            item.css('.c-card__title a')
        )
        title = selector_text(title_el) if title_el else "N/A"

        # DOI（從 href 擷取）
        doi = ""
        if title_el:
            href = title_el[0].attrib.get("href", "") if hasattr(title_el[0], "attrib") else ""
            m = re.search(r'/(10\.\d{4,9}/[^\s?#"]+)', href)
            if m:
                doi = m.group(1)

        # 作者
        authors_els = (
            item.css('ol.c-author-list .c-author-list__item span') or
            item.css('ul.c-author-list span') or
            item.css('.authors span')
        )
        authors_list = [selector_text(a, "").strip() for a in authors_els]
        authors = [a for a in authors_list if a]

        # 期刊
        journal_el = (
            item.css('span[data-test="journal-link"]') or
            item.css('.app-card__subtitle') or
            item.css('.c-meta__item:first-child')
        )
        journal = selector_text(journal_el, "").strip() if journal_el else "N/A"

        # 年份
        pub_year = "N/A"
        for el in list(item.css('.c-meta__item') or item.css('time') or []):
            text = selector_text(el, "").strip()
            m = re.search(r'(20\d{2}|19\d{2})', text)
            if m:
                pub_year = m.group(1)
                break

        # Open Access
        is_oa = bool(
            item.css('[data-test="open-access-label"]') or
            item.css('.c-card__open-access') or
            item.css('[class*="open-access"]')
        )

        # 摘要（部分結果有）
        abstract_el = item.css('p[itemprop="description"]') or item.css('.c-card__summary p')
        abstract = re.sub(r"<[^>]+>", "", selector_text(abstract_el, "")).strip() if abstract_el else ""

        results.append({
            "title":        title,
            "authors":      authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_els),
            "journal":      journal,
            "year":         pub_year,
            "doi":          doi,
            "cited_by":     0,
            "is_oa":        is_oa,
            "type":         "journal-article",
            "abstract":     abstract,
            "pdf_link":     f"https://link.springer.com/content/pdf/{doi_path(doi)}.pdf" if doi else "",
            "springer_url": f"https://link.springer.com/article/{doi_path(doi)}" if doi else "",
        })

    # 總筆數
    total = len(results)
    total_el = (
        page.css('[data-test="results-count"]') or
        page.css('.number-of-results') or
        page.css('[class*="result-count"]')
    )
    if total_el:
        raw = selector_text(total_el, "").replace(",", "")
        m = re.search(r'\d+', raw)
        if m:
            total = int(m.group())

    print(f"  ✅ [Scrapling] 找到 {total} 筆，解析 {len(results)} 筆")
    return {"total": total, "results": results}


@checked_download
def download_pdf_scrapling(doi: str, title: str, is_oa: bool,
                            output_dir: Path, pdf_link: str = "") -> bool:
    """
    使用 Scrapling（curl_cffi）以 Chrome TLS 指紋下載 Springer PDF。
    完全獨立，不依賴一般 requests，可繞過 Springer 的 TLS 指紋檢測。
    OA 文章：任何 IP 皆可；非 OA：需相應機構授權。
    """
    try:
        from curl_cffi import requests as cf_requests
    except ImportError:
        print("  ❌ curl_cffi 未安裝（應隨 scrapling[fetchers] 一起安裝）")
        return False

    if not doi:
        print(f"  ⚠️  無 DOI，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    oa_tag = "🔓 OA" if is_oa else "🔒 需相應授權"
    print(f"  ⬇️  [Scrapling] 下載 {oa_tag}：{title[:60]}...")

    candidates = [
        ("SpringerLink PDF",    f"https://link.springer.com/content/pdf/{doi_path(doi)}.pdf"),
        ("SpringerLink PDF v2", f"https://link.springer.com/article/{doi_path(doi)}/fulltext.pdf"),
    ]

    if pdf_link:
        candidates.insert(0, ("CrossRef 直連", pdf_link))

    with cf_requests.Session(impersonate="chrome") as session:
        # 先訪問文章頁面以建立合法 session（Referer + Cookie）
        article_url = f"https://link.springer.com/article/{doi_path(doi)}"
        try:
            warmup = safe_session_get(session, article_url, timeout=15, headers={
                "Accept": "text/html,application/xhtml+xml",
                "Referer": "https://link.springer.com/search",
            })
            warmup.close()
            time.sleep(0.5)
        except RECOVERABLE_ERRORS:
            pass  # 僅為建立 session，失敗不影響後續

        for source, url in candidates:
            r = None
            try:
                r = safe_session_get(session, url, timeout=60, headers={
                    "Referer": article_url,
                    "Accept":  "application/pdf,*/*;q=0.9",
                })
                if r.status_code == 200 and (
                    "pdf" in r.headers.get("content-type", "").lower() or
                    r.content[:4] == b"%PDF"
                ):
                    save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
                    print(f"  ✅ [Scrapling] 儲存成功"
                          f"（{len(r.content)/1024:.1f} KB，{source}）：{filepath.name}")
                    return True
                elif r.status_code == 403:
                    print(f"  🔒 [Scrapling] {source} 403（需相應機構授權）")
                    continue
                elif r.status_code == 401:
                    print(f"  🔒 [Scrapling] {source} 401 需登入授權")
                    continue
                else:
                    print(f"  ⚠️  [Scrapling] {source} HTTP {r.status_code}，嘗試備用...")
            except RECOVERABLE_ERRORS as e:
                print(f"  ⚠️  [Scrapling] {source} 錯誤：{safe_error(e)}")
            finally:
                if r is not None:
                    r.close()

    print(f"  ❌ [Scrapling] 無法下載（DOI：{doi}）")
    return False


# ── 共用：DOI 單篇查詢 ────────────────────────────────────────────────────────

def get_by_doi(doi: str) -> dict | None:
    """透過 CrossRef API 查詢單篇論文詳情。"""
    r = safe_get(f"{CROSSREF_URL}/{doi_path(doi)}", headers=HEADERS, timeout=15)
    if r.status_code == 404:
        print(f"❌ DOI 不存在：{doi}")
        return None
    r.raise_for_status()
    item = metadata_object(r.json(), "message")
    require_doi(doi, item.get("DOI"))

    result = parse_items([item], _parse_crossref_item, "springer_search")[0]
    result.update(requested_id=doi, resolved_id=item["DOI"])
    return result


# ── 共用：輸出 & 儲存 ─────────────────────────────────────────────────────────

def print_results(data: dict):
    capture_records(data, 'springer_search')
    results = data["results"]
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        oa_tag = "🔓 Open Access" if r["is_oa"] else "🔒"
        # A PDF link, even one deposited with Crossref, does not grant access.
        dl_tag = ("📄 有 PDF 連結" if r["is_oa"] else "📄 有 PDF 連結（需相應授權）") if r.get("pdf_link") else ""
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = display_authors(authors) or "N/A"
        print(f"    作者    : {author_text}")
        print(f"    期刊    : {r['journal']}  ({r['year']})")
        print(f"    DOI     : {r['doi']}")
        print(f"    被引用  : {r['cited_by']} 次  {oa_tag}  {dl_tag}")
        if r.get("abstract"):
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要    : {snippet}")
        print(f"    頁面    : {r['springer_url']}")
        if r.get("pdf_link"):
            print(f"    PDF     : {r['pdf_link']}")
    print(f"\n{'='*70}")
    print(f"共找到 {data['total']} 筆（顯示 {len(results)} 筆）")


@checked_download
def download_pdf(doi: str, title: str, is_oa: bool,
                 pdf_link: str, output_dir: Path) -> bool:
    """使用一般 requests 下載（CrossRef / Springer API 模式）。"""
    if not doi:
        print(f"  ⚠️  無 DOI，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    candidates = []
    if pdf_link:
        candidates.append(("CrossRef 直連", pdf_link))
    candidates.append(("SpringerLink PDF",    f"https://link.springer.com/content/pdf/{doi_path(doi)}.pdf"))
    candidates.append(("SpringerLink PDF v2", f"https://link.springer.com/article/{doi_path(doi)}/fulltext.pdf"))

    print(f"  ⬇️  下載：{title[:60]}...  {'🔓 OA' if is_oa else '🔒 需相應授權'}")
    for source, url in candidates:
        r = None
        try:
            r = safe_get(url, timeout=60, allow_redirects=True,
                             headers={"User-Agent": HEADERS["User-Agent"]})
            if r.status_code == 200 and (
                "pdf" in r.headers.get("Content-Type", "").lower() or
                r.content[:4] == b"%PDF"
            ):
                save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
                print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB，{source}）：{filepath.name}")
                return True
            elif r.status_code == 403:
                print(f"  🔒 {source} 存取拒絕（請確認存取授權；Scrapling 不保證取得權限）")
        except RECOVERABLE_ERRORS as e:
            print(f"  ⚠️  {source} 錯誤：{safe_error(e)}")
        finally:
            if r is not None:
                r.close()

    print(f"  ❌ 所有端點均無法下載（DOI：{doi}）")
    return False


def save_json(results, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"springer_{safe}.json"
    data = results if isinstance(results, list) else [results]
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Springer Nature 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（CrossRef）         : python springer_search.py -q "deep learning"
  OA API（Open Access）    : python springer_search.py -q "deep learning" --oa
  Meta API（全資料庫）     : python springer_search.py -q "deep learning" --meta
  Scrapling（獨立）        : python springer_search.py -q "deep learning" --scrapling

搜尋範例：
  基本搜尋（CrossRef）    : python springer_search.py -q "deep learning"
  OA API 搜尋+下載        : python springer_search.py -q "neural network" --oa --download
  Meta API 搜尋           : python springer_search.py -q "federated learning" --meta -n 20
  篩選年份                : python springer_search.py -q "neural network" --year 2023
  DOI 單篇查詢            : python springer_search.py --doi 10.1007/s12145-025-01845-6
  搜尋並下載 PDF          : python springer_search.py -q "transformer" -n 10 --download
  Scrapling 搜尋+下載     : python springer_search.py -q "LLM" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,           help="搜尋關鍵字")
    parser.add_argument("--doi",            default=None,           help="直接查詢單篇 DOI")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,   help="回傳筆數（預設 10）")
    parser.add_argument("--year",     "-y", type=int, default=None, help="篩選出版年份")
    parser.add_argument("--download", "-d", action="store_true",    help="下載 PDF")
    parser.add_argument("--save",           action="store_true",    help="儲存結果為 JSON")
    parser.add_argument("--oa",             action="store_true",
                        help="使用 Open Access API（SPRINGER_OA_API_KEY；只搜尋 OA 全文）")
    parser.add_argument("--meta",           action="store_true",
                        help="使用 Meta API（SPRINGER_META_API_KEY；搜尋全資料庫 metadata）")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取 SpringerLink，無需 API Key）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 50. --oa/--meta/--scrapling are exclusive; explicit API modes require configured keys. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "springer_search")

    if args.oa and not (SPRINGER_OA_API_KEY or SPRINGER_API_KEY):
        parser.error("--oa requires SPRINGER_OA_API_KEY")
    if args.meta and not SPRINGER_META_API_KEY:
        parser.error("--meta requires SPRINGER_META_API_KEY")
    # ── 決定模式標籤 ──
    if args.scrapling:
        mode_label = "Scrapling"
    elif args.oa and (SPRINGER_OA_API_KEY or SPRINGER_API_KEY):
        mode_label = "Open Access API"
    elif args.meta and SPRINGER_META_API_KEY:
        mode_label = "Meta API"
    elif SPRINGER_OA_API_KEY or SPRINGER_API_KEY:
        mode_label = "Open Access API"   # 有 OA Key 時預設用 OA API
    elif SPRINGER_META_API_KEY:
        mode_label = "Meta API"
    else:
        mode_label = "CrossRef"

    if args.doi:
        print(f"\n🔍 查詢 DOI（CrossRef metadata；PDF 模式：{mode_label}）：{args.doi}")
        result = get_by_doi(args.doi)
        if result:
            print_results({"total": 1, "results": [result]})
            if args.save:
                save_json(result, args.doi)
            if args.download:
                print()
                if args.scrapling:
                    download_pdf_scrapling(result["doi"], result["title"],
                                           result["is_oa"], OUTPUT_DIR, pdf_link=result.get("pdf_link", ""))
                else:
                    download_pdf(result["doi"], result["title"],
                                 result["is_oa"], result["pdf_link"], OUTPUT_DIR)
        elif args.download:
            record_unavailable(args.doi, reason="Article not found")

    elif args.query:
        print(f"\n🔍 [{mode_label} 模式] 搜尋 Springer Nature：「{args.query}」（{args.count} 筆）")

        if mode_label == "Scrapling":
            data = search_scrapling(args.query, count=args.count, year=args.year)
        elif mode_label == "Meta API":
            data = search_springer_api(args.query, count=args.count, year=args.year)
        elif mode_label == "Open Access API":
            data = search_springer_oa(args.query, count=args.count, year=args.year)
        else:
            data = search_crossref(args.query, count=args.count, year=args.year)

        print_results(data)

        if args.save:
            save_json(data["results"], args.query)

        if args.download and data["results"]:
            print(f"\n📥 開始下載 PDF（模式：{mode_label}，儲存至 {OUTPUT_DIR}/）\n")
            success = 0
            for r in data["results"]:
                if args.scrapling:
                    ok = download_pdf_scrapling(r["doi"], r["title"],
                                                r["is_oa"], OUTPUT_DIR, pdf_link=r.get("pdf_link", ""))
                else:
                    ok = download_pdf(r["doi"], r["title"],
                                      r["is_oa"], r.get("pdf_link", ""), OUTPUT_DIR)
                if ok:
                    success += 1
                time.sleep(0.5 if args.scrapling else 0.3)
            print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")

        if data.get("incomplete"):
            # Keep what was found, but never record the search as complete.
            STATE.setdefault("provider_evidence", {}).setdefault("springer", {})["incomplete"] = data["incomplete"]
            raise ResearchError(data["incomplete"])

    else:
        parser.error("請指定 --query 或 --doi")


if __name__ == "__main__":
    run_cli(main)
