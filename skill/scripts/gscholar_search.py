"""
Google Scholar 論文搜尋與下載工具

Google Scholar 搜尋跨領域學術文章、學位論文、書籍與預印本等資料。

執行模式（三種，完全獨立）：
  1. scholarly 模式（預設）：使用 scholarly Python 套件存取 Google Scholar
                             無需 API Key；本工具預設約 10s 間隔，非官方配額保證
                             自動化存取可能遇到 CAPTCHA，請遵守網站條款與存取限制
  2. SerpAPI 模式：在指定 .env 設定 SERPAPI_KEY 後自動啟用；
                   使用 SerpAPI Google Scholar 端點，配額依目前帳戶方案；
                   申請：https://serpapi.com/
  3. Scrapling 模式：加 --scrapling；使用 StealthyFetcher 直接爬取 scholar.google.com；
                     繞過基本 bot 防護，但無法解決人工 CAPTCHA

使用方式：
    python gscholar_search.py -q "attention mechanism transformer" -n 10
    python gscholar_search.py -q "federated learning" --download
    python gscholar_search.py -q "BERT NLP" --year 2020 -n 20
    python gscholar_search.py --title "Attention Is All You Need" --download
    python gscholar_search.py -q "deep learning" --scrapling
    python gscholar_search.py -q "neural network" --scrapling --download

SerpAPI Key 申請與方案：https://serpapi.com/
申請後設定：
    在指定 .env 設定 SERPAPI_KEY（不使用環境變數覆寫）

注意事項：
  - scholarly 模式有觸發 Google CAPTCHA 的風險，建議控制 -n 在 20 以內。
  - PDF 下載主要依賴論文頁面提供的 eprint_url（通常是 ArXiv / 機構 repo）。
  - Google Scholar 本身不提供直接 PDF 連結，下載成功率較其他腳本低。
"""

from research_records import display_authors
from research_common import download_exact_arxiv_match
from provider_metadata import items as metadata_items, parse_items, field, title as metadata_title, objects
from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_common import selector_text
from research_common import (page_error_types, metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli, RetryDeferred)
import os
import re
import json
import time
from itertools import islice
import argparse
import urllib.parse
import requests
from pathlib import Path
from env_loader import load_env

# ── 設定 ──────────────────────────────────────────────────────────────────────
load_env(strict=False)  # reported by configure_common
SERPAPI_KEY = os.environ.get("SERPAPI_KEY", "")
OUTPUT_DIR  = Path("gscholar_papers")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept":     "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# 速率控制（保守，避免觸發 CAPTCHA）
# 本機預設：scholarly 10s、SerpAPI 1s；均非官方配額保證。
_REQ_INTERVAL = 1.0 if SERPAPI_KEY else 10.0


def _mode_label() -> str:
    if SERPAPI_KEY:
        return "SerpAPI 模式"
    return "scholarly 模式"


# ── Mode 1: scholarly ─────────────────────────────────────────────────────────

def _require_result_page(search_iter, results, count, query):
    """scholarly reads a verification page as an empty one; require evidence.

    Return why rows already collected are incomplete, or '' if nothing is wrong.
    """
    rows = getattr(search_iter, '_rows', None)
    if len(results) >= count or (results and (rows is None or rows)):
        return ''
    soup = getattr(search_iter, '_soup', None)
    text = soup.get_text(' ').casefold() if soup is not None else ''
    if 'did not match any' in text:
        return ''
    if results:
        incomplete = (f"Google Scholar 後續頁面沒有結果（可能是驗證頁），"
                      f"僅保留已取得的 {len(results)} 筆，結果可能不完整")
        print(f"  ⚠️  {incomplete}")
        return incomplete
    else:
        raise ResearchError(
            'Google Scholar returned a page without results or a zero-result notice, '
            'possibly a verification page, which this tool does not try to pass. Open '
            'https://scholar.google.com/scholar?q=' + urllib.parse.quote_plus(query)
            + ' in a browser, configure SERPAPI_KEY, or use the crossref or openalex source')


@validate_count
def search_scholarly(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 scholarly 套件搜尋 Google Scholar。

    scholarly 直接存取 scholar.google.com，無需 API Key，
    但速率需嚴格控制，每次請求間隔 ≥ 10s 以避免 CAPTCHA。
    """
    try:
        from scholarly import scholarly as sch
    except ImportError as error:
        print("  ❌ scholarly 無法載入，請依 scripts/requirements.txt 安裝相依套件："
              + safe_error(error))
        raise ResearchError("gscholar_search.py/search_scholarly failed") from None

    sch.set_retries(3)
    sch.set_timeout(30)

    results, search_iter = [], None
    try:
        if year:
            search_iter = sch.search_pubs(
                query,
                year_low=year,
                year_high=year,
                sort_by="relevance",
            )
        else:
            search_iter = sch.search_pubs(query, sort_by="relevance")

        for i, pub in enumerate(islice(search_iter, count)):
            if i >= count:
                break

            results.append(_parse_scholarly_pub(pub))

            # 速率控制：每筆之間等待
            if i < count - 1:
                time.sleep(_REQ_INTERVAL)

    except page_error_types() as e:
        # Includes scholarly's own exceptions, raised when Google blocks a page,
        # and the errors its parser raises on an unexpected row.
        err_msg = safe_error(e) or type(e).__name__
        if results:
            incomplete = (f"Google Scholar 在取得 {len(results)} 筆後失敗，"
                          f"結果不完整：{err_msg}")
            print(f"  ⚠️  {incomplete}")
            return {"total": len(results), "results": results, "incomplete": incomplete}
        if "captcha" in err_msg.lower() or "robot" in err_msg.lower():
            print("  ⚠️  Google CAPTCHA 觸發，建議稍後再試。")
        else:
            print(f"  ❌ scholarly 搜尋失敗：{err_msg}")
        raise ResearchError("Google Scholar search failed: " + err_msg) from None

    incomplete = _require_result_page(search_iter, results, count, query)
    return {"total": len(results), "results": results, "incomplete": incomplete}


def _parse_scholarly_pub(pub: dict) -> dict:
    """將 scholarly Publication 物件轉換為統一格式。"""
    bib    = pub.get("bib", {})
    title  = bib.get("title", "N/A")
    year   = str(bib.get("pub_year") or "N/A")
    venue  = bib.get("venue") or bib.get("journal") or "N/A"
    abstract = bib.get("abstract") or ""

    authors_raw = bib.get("author", [])
    if isinstance(authors_raw, list):
        authors = [a.strip() for a in authors_raw if isinstance(a, str) and a.strip()]
    else:
        authors = str(authors_raw)

    # PDF / eprint 連結
    eprint_url = pub.get("eprint_url") or ""
    if urllib.parse.urlsplit(eprint_url).scheme not in {"http", "https"}:
        eprint_url = ""
    pub_url    = pub.get("pub_url") or ""

    # 被引用次數
    cited_by = pub.get("num_citations") or 0

    # DOI（通常不在 scholarly 結果中，但有時在 bib 裡）
    doi = bib.get("doi") or pub.get("doi") or ""

    return {
        "title":       title,
        "authors":     authors,
        # A search row shortens long author lists, and scholarly drops the
        # ellipsis that would show it.
        "authors_complete": False,
        "journal":     venue,
        "year":        year,
        "doi":         doi,
        "cited_by":    cited_by,
        "abstract":    re.sub(r"\s+", " ", abstract).strip(),
        "eprint_url":  eprint_url,
        "pub_url":     pub_url,
        "is_oa":       bool(eprint_url),
        "source":      "Google Scholar (scholarly)",
    }


# ── Mode 2: SerpAPI ───────────────────────────────────────────────────────────

SERPAPI_URL = "https://serpapi.com/search.json"


@validate_count
def search_serpapi(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 SerpAPI 搜尋 Google Scholar（需 SERPAPI_KEY）。

    請求配額與速率依 SerpAPI 帳戶方案及回應標頭，不在工具內保證固定額度。
    """
    all_results = []
    total       = 0
    start       = 0
    incomplete  = ""
    page_size   = min(count, 10)  # SerpAPI 每頁最多 10 筆

    while len(all_results) < count:
        params = {
            "engine":   "google_scholar",
            "q":        query,
            "api_key":  SERPAPI_KEY,
            "num":      page_size,
            "start":    start,
            "hl":       "en",
        }
        if year:
            params["as_ylo"] = year
            params["as_yhi"] = year

        try:
            data, page_items = _serpapi_page(params)
        except page_error_types() as error:
            if not all_results:
                raise
            incomplete = (f"SerpAPI 在取得 {len(all_results)} 筆後失敗，結果不完整："
                          + safe_error(error))
            print("  ⚠️  " + incomplete)
            break
        total = (data.get("search_information") or {}).get("total_results", total)

        if not page_items:
            break

        all_results.extend(parse_items(page_items[:count - len(all_results)], _parse_serpapi_result,
                                       "gscholar_search", previous=all_results))

        if len(page_items) < page_size or len(all_results) >= count:
            break

        start += len(page_items)
        time.sleep(_REQ_INTERVAL)

    return {"total": total or len(all_results), "results": all_results, "incomplete": incomplete}


def _serpapi_page(params):
    """One SerpAPI page and its rows, with a bounded retry for 429."""
    for rate_retries in range(1, 4):
        try:
            r = safe_get(SERPAPI_URL, params=params, timeout=30)
            if r.status_code == 401:
                raise ResearchError("SerpAPI authentication rejected (401)")
            if r.status_code == 429:
                if rate_retries >= 3:
                    raise ResearchError("SerpAPI rate-limit retry budget exhausted")
                time.sleep(retry_delay(r.headers.get("Retry-After"), default=5, maximum=30))
                continue
            r.raise_for_status()
            break
        except RetryDeferred:
            raise
        except RECOVERABLE_ERRORS as e:
            raise ResearchError("SerpAPI request failed: " + safe_error(e)) from None

    # SerpAPI reports an empty page with an "error" sentence.
    data  = metadata_object(json.loads(r.content))
    empty = (data.get("search_information") or {}).get("organic_results_state") == "Fully empty"
    if data.get("error") and not empty:
        raise ResearchError("SerpAPI: " + safe_error(data["error"]))
    if empty and "organic_results" not in data:
        return data, []
    return data, metadata_items(data, "organic_results")


def _venue_year(venue):
    """Last standalone year; ArXiv numbers such as 2106.09685 are identifiers."""
    found = list(re.finditer(r"(?<![\d.:/])(?:1[5-9]|20)\d{2}(?!\d|\.\d)", venue))
    return found[-1] if found else None


def _parse_serpapi_result(item: dict) -> dict:
    """將 SerpAPI organic_result 轉換為統一格式。"""
    # 作者資訊
    record_title = metadata_title(item)
    pub_info = field(item, "publication_info", dict, {})
    summary = field(pub_info, "summary", str, "")
    # The summary line gives the authors in order. publication_info.authors only
    # lists those with a Scholar profile, so it may omit even the first author.
    listed = summary.split(" - ")[0] if " - " in summary else ""
    authors = [name.strip() for name in listed.replace("...", "…").replace("…", "").split(",") if name.strip()]
    complete = bool(authors) and "…" not in listed and "..." not in listed
    if not authors:
        authors = [a["name"].strip() for a in field(pub_info, "authors", list, [])
                   if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()] or "N/A"

    # 期刊 / 年份（從 summary 解析：「Authors - Journal, Year - ...」）
    journal = "N/A"
    year    = "N/A"
    parts   = summary.split(" - ")
    if len(parts) >= 2:
        venue_year = parts[1].strip()
        m = _venue_year(venue_year)
        if m:
            year    = m.group(0)
            journal = venue_year[:m.start()].rstrip(", ").strip() or "N/A"

    # PDF 連結
    resources = objects(item, "resources")
    eprint_url = ""
    for res in resources:
        file_format = field(res, "file_format", str, "").lower()
        if file_format == "pdf":
            eprint_url = field(res, "link", str, "")
            break
    if not eprint_url:
        # 有時在 inline_links
        il = field(item, "inline_links", dict, {})
        for val in il.values():
            if isinstance(val, dict) and field(val, "link", str, "").endswith(".pdf"):
                eprint_url = val["link"]
                break

    inline = field(item, "inline_links", dict, {})
    cited_by = field(field(inline, "cited_by", dict, {}), "total", (int, float), 0)

    return {
        "title":      record_title,
        "authors":    authors,
        "authors_complete": complete,
        "authors_truncated": "…" in listed or "..." in listed,
        "journal":    journal,
        "year":       year,
        "doi":        "",
        "cited_by":   cited_by,
        "abstract":   re.sub(r"\s+", " ", field(item, "snippet", str, "")).strip(),
        "eprint_url": eprint_url,
        "pub_url":    field(item, "link", str, ""),
        "provider_record": item,
        "is_oa":      bool(eprint_url),
        "source":     "Google Scholar (SerpAPI)",
    }


# ── Mode 3: Scrapling ─────────────────────────────────────────────────────────

SCHOLAR_SEARCH_URL = "https://scholar.google.com/scholar"


@validate_count
def search_scrapling(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 爬取 Google Scholar 搜尋結果。

    警告：Google Scholar 有強力的 bot 防護，Scrapling 可繞過基本 JS 防護，
    但長時間高頻率使用仍可能觸發 CAPTCHA 或 IP 封鎖。
    建議每次搜尋不超過 20 筆，且間隔 ≥ 15s。
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("  ❌ Scrapling 未安裝。請執行：pip install scrapling[fetchers]")
        raise ResearchError("gscholar_search.py/search_scrapling failed") from None

    params = {"q": query, "hl": "en", "num": min(count, 10)}
    if year:
        params["as_ylo"] = year
        params["as_yhi"] = year

    url = f"{SCHOLAR_SEARCH_URL}?{urllib.parse.urlencode(params)}"

    try:
        page = StealthyFetcher.fetch(url, headless=True, network_idle=True,
                                     timeout=30000)
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("gscholar_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    results, seen_papers, visited = [], set(), {url}
    current_start, incomplete = 0, ""
    try:
        while True:
            validate_search_page(page)
            batch = _parse_scholar_page(page)
            if not batch:
                validate_search_page(page, empty=True)
                break
            added = 0
            for paper in batch:
                identity = (paper.get('doi') or paper.get('pub_url') or paper.get('eprint_url')
                            or (paper.get('title', ''), str(paper.get('year', '')), paper.get('authors', '')))
                if identity not in seen_papers:
                    seen_papers.add(identity)
                    results.append(paper)
                    added += 1
            if not added or len(results) >= count:
                break
            candidates = []
            for link in page.css('a[href*="start="]'):
                next_url = urllib.parse.urljoin(url, link.attrib.get('href', ''))
                parsed = urllib.parse.urlsplit(next_url)
                if parsed.hostname != 'scholar.google.com':
                    continue
                offset = urllib.parse.parse_qs(parsed.query).get('start', [''])[0]
                if offset.isdigit() and int(offset) > current_start and next_url not in visited:
                    candidates.append((int(offset), next_url))
            if not candidates:
                break
            current_start, next_url = min(candidates)
            visited.add(next_url)
            time.sleep(15)
            try:
                page = StealthyFetcher.fetch(next_url, headless=True, network_idle=True, timeout=30000)
            except RECOVERABLE_ERRORS as error:
                raise ResearchError('Google Scholar pagination failed: ' + safe_error(error)) from None
    except page_error_types() as error:
        if not results:
            raise
        incomplete = (f"Google Scholar 在取得 {len(results[:count])} 筆後失敗，結果不完整："
                      + safe_error(error))
        print("  ⚠️  " + incomplete)
    return {'total': len(results), 'total_is_estimate': False, 'results': results[:count],
            'incomplete': incomplete}


def _parse_scholar_page(page) -> list:
    """從 Scrapling 頁面物件解析 Google Scholar 搜尋結果。"""
    results = []

    # Google Scholar 結果卡片選擇器
    cards = (
        page.css("div.gs_r.gs_or") or
        page.css(".gs_r") or
        page.css("[data-rp]")
    )

    for card in cards:
        # 標題
        title_el = card.css("h3.gs_rt a") or card.css(".gs_rt a") or card.css("h3 a")
        title    = selector_text(title_el, "N/A")
        if not title_el:
            # [CITATION] and some [BOOK] rows have a title but no link.
            heading = selector_text(card.css("h3.gs_rt") or card.css(".gs_rt") or card.css("h3"))
            title = re.sub(r"^(?:\s*\[[A-Z]+\])+\s*", "", heading).strip() or "N/A"

        # 連結
        pub_url  = title_el[0].attrib.get("href", "") if title_el else ""

        # 作者 / 期刊 / 年份（gs_a）
        meta_el  = card.css(".gs_a")
        meta_txt = selector_text(meta_el)
        authors, journal, year = _parse_gs_meta(meta_txt)

        # 摘要（gs_rs）
        snippet_el = card.css(".gs_rs")
        abstract   = selector_text(snippet_el)

        # 被引用次數
        cited_by = 0
        cite_els = card.css("a") or []
        for a in cite_els:
            m = re.search(r"Cited by (\d+)", selector_text([a]))
            if m:
                cited_by = int(m.group(1))
                break

        # PDF / eprint 連結（gs_ggs 區塊）
        eprint_url = ""
        pdf_els    = card.css(".gs_ggs a") or card.css('a[href$=".pdf"]')
        if pdf_els:
            eprint_url = pdf_els[0].attrib.get("href", "")
        # 也嘗試 [PDF] 標記附近的連結
        if not eprint_url:
            for a in (card.css("a") or []):
                href = a.attrib.get("href", "")
                if href.lower().endswith(".pdf"):
                    eprint_url = href
                    break

        if title and title != "N/A":
            results.append({
                "title":      title,
                "authors":    authors,
                "journal":    journal,
                "year":       year,
                "doi":        "",
                "cited_by":   cited_by,
                "abstract":   re.sub(r"\s+", " ", abstract).strip(),
                "eprint_url": eprint_url,
                "pub_url":    pub_url,
                "is_oa":      bool(eprint_url),
                "source":     "Google Scholar (Scrapling)",
            })

    return results


def _parse_gs_meta(meta: str) -> tuple:
    """
    解析 Google Scholar .gs_a 欄位（格式：「A, B, C - Journal, Year - Publisher」）。
    回傳 (authors, journal, year)。
    """
    if not meta:
        return "N/A", "N/A", "N/A"

    parts   = [p.strip() for p in meta.split(" - ")]
    authors = parts[0] if parts else "N/A"

    journal = "N/A"
    year    = "N/A"

    if len(parts) >= 2:
        venue = parts[1]
        m = _venue_year(venue)
        if m:
            year    = m.group(0)
            journal = venue[:m.start()].rstrip(", ").strip() or "N/A"
        else:
            journal = venue

    return authors, journal, year


# ── 搜尋主入口 ────────────────────────────────────────────────────────────────

@validate_count
def search(query: str, count: int = 10, year: int = None,
           use_scrapling: bool = False) -> dict:
    """統一搜尋入口，根據指定 .env 載入的設定與參數選擇模式。"""
    if use_scrapling:
        print(f"\n🔍 [Scrapling 模式] 搜尋 Google Scholar：「{query}」（{count} 筆）\n")
        return search_scrapling(query, count, year)
    elif SERPAPI_KEY:
        print(f"\n🔍 [SerpAPI 模式] 搜尋 Google Scholar：「{query}」（{count} 筆）\n")
        return search_serpapi(query, count, year)
    else:
        print(f"\n🔍 [scholarly 模式] 搜尋 Google Scholar：「{query}」（{count} 筆）\n")
        return search_scholarly(query, count, year)


# ── PDF 下載 ──────────────────────────────────────────────────────────────────

def _resolve_pdf_urls(result: dict) -> list:
    """
    解析可用的 PDF 下載連結，優先順序：
    1. eprint_url（通常是 ArXiv、機構 repo PDF）
    2. pub_url 若本身是 .pdf 結尾
    3. 嘗試從 ArXiv abs URL 轉換為 PDF URL
    """
    urls = []

    eprint = result.get("eprint_url", "")
    if urllib.parse.urlsplit(eprint).scheme in {"http", "https"}:
        # ArXiv abs URL → PDF
        m = re.search(r"arxiv\.org/abs/([^\s?#\"]+)", eprint)
        if m:
            urls.append(("ArXiv PDF", f"https://arxiv.org/pdf/{m.group(1)}"))
        elif eprint.lower().endswith(".pdf"):
            urls.append(("eprint PDF", eprint))
        else:
            urls.append(("eprint URL", eprint))

    pub_url = result.get("pub_url", "")
    if pub_url and pub_url.lower().endswith(".pdf"):
        urls.append(("pub_url PDF", pub_url))

    # 若 eprint_url 是 ArXiv abs（html 頁面），補充 PDF 連結
    for _, u in list(urls):
        m = re.search(r"arxiv\.org/abs/([^\s?#\"]+)", u)
        if m:
            pdf_url = f"https://arxiv.org/pdf/{m.group(1)}"
            if not any(pdf_url == pu for _, pu in urls):
                urls.append(("ArXiv PDF (auto)", pdf_url))

    return urls


@checked_download
def download_pdf(result: dict, output_dir: Path) -> bool:
    """
    下載 Google Scholar 論文 PDF。
    主要依賴 eprint_url（ArXiv / 機構 repo），成功率視個別論文而定。
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    title   = result.get("title", "untitled")
    safe_fn = re.sub(r'[\\/*?:"<>|]', "_", title)[:80] + ".pdf"
    identity = result.get("doi") or result.get("eprint_url") or result.get("pub_url") or ""
    if not identity:
        return download_exact_arxiv_match(result, output_dir)
    out_fp = pdf_path(output_dir, title, result.get("doi") or result.get("eprint_url") or result.get("pub_url") or "")

    if cached_pdf(out_fp):
        print(f"  ⏭️  已存在：{out_fp.name}")
        return True

    urls_to_try = _resolve_pdf_urls(result)

    if not urls_to_try:
        print(f"  ⚠️ 無直接 PDF 連結，嘗試核對 ArXiv 書目：{title[:50]}")
        return download_exact_arxiv_match(result, output_dir)

    print(f"  ⬇️  下載：{title[:55]}...")

    for label, url in urls_to_try:
        try:
            r = safe_get(url, headers=HEADERS, timeout=30, allow_redirects=True)
            ct = r.headers.get("Content-Type", "")
            if r.status_code == 200 and (
                "pdf" in ct or "octet-stream" in ct or r.content[:4] == b"%PDF"
            ):
                if r.content:
                    save_pdf(r.content, out_fp, source_url=getattr(r, "url", ""), identity=result.get("doi") or result.get("eprint_url") or result.get("pub_url") or "")
                    print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB，{label}）：{out_fp.name}")
                    return True
        except RECOVERABLE_ERRORS as e:
            print(f"    ⚠️  {label} 嘗試失敗：{safe_error(e)}")

    print(f"  ⚠️ PDF 直接連結失敗：{title[:50]}")
    return download_exact_arxiv_match(result, output_dir)


# ── 結果顯示 ──────────────────────────────────────────────────────────────────

def print_results(data: dict):
    """格式化顯示搜尋結果。"""
    capture_records(data, 'gscholar_search')
    results = data.get("results", [])
    total   = data.get("total", len(results))
    print(f"\n{'='*70}\n")

    for i, r in enumerate(results, 1):
        # Scholar's [PDF] link may be any copy (a repository, ResearchGate);
        # it says nothing about the article's licence.
        oa_tag = "📄 有 PDF 連結" if r.get("is_oa") else ""
        print(f"[{i}] {r['title']}")
        authors = r['authors']
        author_text = display_authors(authors, r.get('authors_truncated', False)) or 'N/A'
        print(f"    作者    : {author_text}")
        print(f"    年份    : {r['year']}")
        print(f"    期刊    : {r['journal']}")
        if r.get("doi"):
            print(f"    DOI     : {r['doi']}")
        print(f"    引用數  : {r['cited_by']} 次  {oa_tag}")
        print(f"    來源    : {r['source']}")
        if r.get("eprint_url"):
            print(f"    PDF     : {r['eprint_url']}")
        if r.get("abstract"):
            abst = r["abstract"][:200] + "..." if len(r["abstract"]) > 200 else r["abstract"]
            print(f"    摘要    : {abst}")
        print(f"\n{'='*70}\n")

    print(f"共找到約 {total} 筆（顯示 {len(results)} 筆）\n")


def save_json(data: dict, query: str, output_dir: Path):
    """將搜尋結果儲存為 JSON。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_q  = re.sub(r'[\\/*?:"<>|]', "_", query)[:50]
    out_fp  = output_dir / f"gscholar_{safe_q}.json"
    with open(out_fp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"  💾 JSON 結果已儲存：{out_fp}")


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Google Scholar 論文搜尋與下載（scholarly / SerpAPI / Scrapling）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
範例：
  python gscholar_search.py -q "transformer attention" -n 10
  python gscholar_search.py -q "federated learning" --download
  python gscholar_search.py -q "BERT" --year 2019 -n 5
  python gscholar_search.py --title "Attention Is All You Need" --download
  python gscholar_search.py -q "deep learning" --scrapling
  python gscholar_search.py -q "GAN" --scrapling --download --save-json

SerpAPI Key 設定（配額依帳戶方案）：
  在指定 .env 設定 SERPAPI_KEY（不使用環境變數覆寫）
        """,
    )
    parser.add_argument("-q", "--query",   help="搜尋關鍵字")
    parser.add_argument("--title",         help="依標題精確搜尋（自動加引號）")
    parser.add_argument("-n", "--count",   type=positive_int, default=10, help="搜尋筆數（預設 10）")
    parser.add_argument("--year",          type=int, help="限制發表年份")
    parser.add_argument("--download",      action="store_true", help="下載 PDF")
    parser.add_argument("--save-json",     action="store_true", help="儲存 JSON 結果")
    parser.add_argument("--scrapling",     action="store_true", help="使用 Scrapling 模式")
    parser.add_argument("--output-dir",    default=str(OUTPUT_DIR), help="輸出目錄")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "gscholar_search")

    if not args.query and not args.title:
        parser.error("請提供 -q 搜尋關鍵字 或 --title 論文標題。")

    out_dir = Path(args.output_dir)

    # 組合搜尋詞
    if args.title:
        query = f'"{args.title}"'
    else:
        query = args.query

    # 搜尋
    data = search(query, count=args.count, year=args.year,
                  use_scrapling=args.scrapling)

    print_results(data)

    if args.save_json:
        save_json(data, query, out_dir)

    # 下載 PDF
    if args.download:
        results  = data.get("results", [])
        total    = len(results)
        success  = 0
        skip     = 0
        failed   = 0

        print(f"\n📥 開始下載 PDF（{total} 篇）...\n")
        for r in results:
            no_link = not _resolve_pdf_urls(r)
            ok = download_pdf(r, out_dir)
            if ok:
                success += 1
            elif no_link:  # 無 PDF 連結，也未找到相符的 ArXiv 版本
                skip += 1
            else:
                failed += 1
            time.sleep(1)

        print(f"\n📊 下載完成：✅ {success} 篇成功 / ⏭️ {skip} 篇無連結 / ❌ {failed} 篇失敗")
        print(f"   輸出目錄：{out_dir.resolve()}\n")

    if data.get("incomplete"):
        # Keep what was found, but never record the search as complete.
        STATE.setdefault("provider_evidence", {}).setdefault("gscholar", {})["incomplete"] = data["incomplete"]
        raise ResearchError(data["incomplete"])


if __name__ == "__main__":
    run_cli(main)
