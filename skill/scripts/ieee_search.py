"""
IEEE Xplore 論文搜尋與下載工具

查詢與下載模式（依設定選用）：
  1. 公開端點     （預設；無需任何 Key；使用 IEEE Xplore REST API 公開搜尋）
  2. 官方 API     （在專用 .env 設定 IEEE_API_KEY 後自動啟用）
  3. Scrapling 模式（加 --scrapling；使用 StealthyFetcher 直接爬取 IEEE Xplore 網頁，
                     繞過 Bot 防護；需事先安裝 Scrapling）

使用方式：
    python ieee_search.py --query "deep learning" --count 10
    python ieee_search.py --query "transformer" --download
    python ieee_search.py --query "federated learning" --scrapling
    python ieee_search.py --query "LLM" --scrapling --download

注意：PDF 下載存取依 OA 狀態或機構授權。
IEEE 官方 API Key 申請：
    https://developer.ieee.org/
"""

from provider_metadata import items as metadata_items, parse_items, field, title as metadata_title, names
from research_cli import add_common_arguments, configure_common, capture_records
from research_records import display_authors
from research_common import (selector_text, metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli)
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
IEEE_API_KEY = os.environ.get("IEEE_API_KEY", "")
IEEE_API_URL  = "https://ieeexploreapi.ieee.org/api/v1/search/articles"
IEEE_OPEN_URL = "https://ieeexplore.ieee.org/rest/search"
OUTPUT_DIR    = Path("ieee_papers")

HEADERS_BROWSER = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/122.0.0.0 Safari/537.36"),
    "Accept": "application/json",
    "Referer": "https://ieeexplore.ieee.org/",
}


def clean_highlight(text: str) -> str:
    """移除 IEEE highlight 標記 [::keyword::]。"""
    return re.sub(r'\[\:\:.*?\:\:\]', lambda m: m.group(0)[3:-3], text or '')


def search_ieee_by_doi(doi: str) -> dict | None:
    """透過 IEEE 公開端點查詢 DOI。"""
    payload = {
        "queryText": f'"{doi}"',
        "newsearch": True,
        "pageNumber": 1,
        "rowsPerPage": 1,
        "highlight": True,
        "returnFacets": ["ALL"],
        "returnType": "SEARCH",
        "matchPubs": True,
    }
    try:
        r = safe_post(IEEE_OPEN_URL, json=payload,
                          headers=HEADERS_BROWSER, timeout=15)
        r.raise_for_status()
        entries = metadata_records(r.json(), "records")
        if not entries:
            return None
        e = entries[0]
        if clean_highlight(e.get("doi", "")).strip().casefold() != doi.strip().casefold():
            raise ResearchError("IEEE returned a different or missing DOI")
        authors_raw = e.get("authors", [])
        authors = [clean_highlight(a["preferredName"]) for a in (authors_raw if isinstance(authors_raw, list) else [])
                   if a.get("preferredName")]
        article_id = str(e.get("articleNumber", ""))
        return {
            "title":       clean_highlight(e.get("articleTitle", "N/A")),
            "authors":     authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_raw),
            "journal":     clean_highlight(e.get("publicationTitle", "N/A")),
            "date":        e.get("publicationDate", e.get("publicationYear", "N/A")),
            "doi":         clean_highlight(e.get("doi", "")),
            "article_id":  article_id,
            "cited_by":    e.get("citationCount", 0),
            "open_access": e.get("accessType", "") == "OPEN_ACCESS",
            "type":        e.get("contentType", "N/A"),
            "abstract":    clean_highlight(e.get("abstract", "")),
            "pdf_url":     (f"https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber={article_id}"
                            if article_id else ""),
        }
    except RECOVERABLE_ERRORS as ex:
        raise ResearchError("DOI lookup failed: " + safe_error(ex)) from None


# ── Mode 1: IEEE Xplore 公開端點 ─────────────────────────────────────────────

@validate_count
def search_ieee_open(query: str, count: int = 10) -> dict:
    """不需 API Key 的 IEEE Xplore 搜尋（使用公開 REST 端點）。"""
    payload = {
        "queryText":    query,
        "newsearch":    True,
        "pageNumber":   1,
        "rowsPerPage":  min(count, 25),
        "highlight":    True,
        "returnFacets": ["ALL"],
        "returnType":   "SEARCH",
        "matchPubs":    True,
    }
    r = safe_post(IEEE_OPEN_URL, json=payload,
                      headers=HEADERS_BROWSER, timeout=30)
    r.raise_for_status()
    data    = metadata_object(r.json())
    total   = data.get("totalRecords", 0)
    entries = metadata_records(data, "records")

    results = []
    for e in entries:
        authors_raw = e.get("authors", [])
        if isinstance(authors_raw, list):
            authors = [clean_highlight(a["preferredName"]) for a in authors_raw if a.get("preferredName")]
        else:
            authors = str(authors_raw)

        article_id = str(e.get("articleNumber", ""))
        doi        = clean_highlight(e.get("doi", ""))
        results.append({
            "title":       clean_highlight(e.get("articleTitle") or e.get("title") or "N/A"),
            "authors":     authors,
            "authors_complete": bool(authors) and (not isinstance(authors_raw, list) or len(authors) == len(authors_raw)),
            "journal":     clean_highlight(e.get("publicationTitle", "N/A")),
            "date":        e.get("publicationDate", e.get("publicationYear", "N/A")),
            "doi":         doi,
            "article_id":  article_id,
            "cited_by":    e.get("citationCount", 0),
            "open_access": e.get("accessType", "") == "OPEN_ACCESS",
            "type":        e.get("contentType", "N/A"),
            "abstract":    clean_highlight(e.get("abstract", "")),
            "pdf_url":     (f"https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber={article_id}"
                            if article_id else ""),
        })
    return {"total": total, "results": results}


# ── Mode 2: IEEE 官方 API（設定 Key 後自動啟用）──────────────────

@validate_count
def search_ieee_api(query: str, count: int = 10, start: int = 1) -> dict:
    """使用 IEEE 官方 API 搜尋（需 IEEE_API_KEY）。"""
    params = {
        "querytext":    query,
        "max_records":  min(count, 25),
        "start_record": start,
        "apikey":       IEEE_API_KEY,
        "format":       "json",
    }
    r = safe_get(IEEE_API_URL, params=params, timeout=30)
    r.raise_for_status()
    data    = metadata_object(r.json())
    total   = data.get("total_records", 0)
    # A search without matches may leave out "articles" altogether.
    entries = [] if "articles" not in data and str(total) == "0" else metadata_items(data, "articles")
    results = parse_items(entries, _parse_ieee_api_item, "ieee_search")
    return {"total": total, "results": results}


def _parse_ieee_api_item(e):
    record_title = metadata_title(e)
    article_id = str(field(e, "article_number", (str, int), ""))
    author_container = field(e, "authors", dict, {})
    authors, complete = names(author_container.get("authors"), key="full_name")
    return {"title": record_title, "authors": authors, "authors_complete": complete,
            "journal": field(e, "publication_title", str, "N/A"),
            "date": field(e, "publication_date", str, "N/A"), "doi": field(e, "doi", str, ""),
            "article_id": article_id, "cited_by": field(e, "citing_paper_count", (int, float), 0),
            "open_access": field(e, "access_type", str, "") == "OPEN_ACCESS",
            "type": field(e, "content_type", str, "N/A"), "abstract": field(e, "abstract", str, ""),
            "pdf_url": field(e, "pdf_url", str, ""), "provider_record": e}


# ── Mode 3: Scrapling（完全獨立，直接爬取 IEEE Xplore）─────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 IEEE Xplore 搜尋結果。
    完全獨立運作，無需任何 API Key。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("ieee_search.py/search_scrapling failed") from None

    params = urllib.parse.urlencode({
        "newsearch": "true",
        "queryText": query,
    })
    url = f"https://ieeexplore.ieee.org/search/searchresult.jsp?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("ieee_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    # IEEE 搜尋結果 selector（多層 fallback）
    items = (
        page.css('.List-results-items') or
        page.css('xpl-search-results xpl-result-item') or
        page.css('[class*="result-item"]') or
        page.css('.row.result-item')
    )

    # IEEE Xplore 是 Angular SPA，有時 StealthyFetcher 抓到的是靜態殼
    # 嘗試從頁面的 JSON-in-script 取資料（更可靠）
    results = _parse_ieee_json_in_page(page, count)
    if results:
        print(f"  ✅ [Scrapling] 從頁面內嵌 JSON 解析 {len(results)} 筆")
        return {"total": len(results), "results": results[:count]}

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果")
        print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
        print("  ℹ️  IEEE Xplore 是 SPA，Scrapling 可能需要 network_idle 稍長等待")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題
        title_el = item.css('h2 a') or item.css('.title a') or item.css('a[href*="/document/"]')
        title    = selector_text(title_el, "").strip() if title_el else "N/A"

        # article_id（從 href 擷取）
        article_id = ""
        href = title_el[0].attrib.get("href", "") if title_el and hasattr(title_el[0], "attrib") else ""
        m = re.search(r'/document/(\d+)', href)
        if m:
            article_id = m.group(1)

        # 作者
        authors_els = item.css('p.author a') or item.css('.authors a') or item.css('[class*="author"] a')
        authors = [
            selector_text(a, "").strip() for a in authors_els if selector_text(a)
        ]

        # 期刊/會議
        journal_el = item.css('div.description a') or item.css('.publication-title')
        journal = selector_text(journal_el, "").strip() if journal_el else "N/A"

        # 年份
        date_text = ""
        for el in list(item.css('div.description') or []):
            t = selector_text(el, "").strip()
            if re.search(r'20\d{2}|19\d{2}', t):
                date_text = t
                break

        results.append({
            "title":       title,
            "authors":     authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_els),
            "journal":     journal,
            "date":        date_text or "N/A",
            "doi":         "",
            "article_id":  article_id,
            "cited_by":    0,
            "open_access": False,
            "type":        "N/A",
            "abstract":    "",
            "pdf_url":     (f"https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber={article_id}"
                            if article_id else ""),
        })

    print(f"  ✅ [Scrapling] 找到 {len(results)} 筆（HTML 解析）")
    return {"total": len(results), "results": results}


@validate_count
def _parse_ieee_json_in_page(page, count: int) -> list:
    """
    IEEE Xplore SPA 有時將搜尋結果 JSON 嵌入 <script> 中，
    嘗試解析取出（比 HTML 解析更可靠）。
    """
    try:
        scripts = page.css('script:not([src])') or []
        for script in scripts:
            text = script.css('::text').get("") or ""
            # 尋找包含 totalRecords 的 JSON 片段
            if "totalRecords" not in text and "articleNumber" not in text:
                continue
            m = re.search(r'"records"\s*:\s*(\[)', text)
            if not m:
                continue
            records, _ = json.JSONDecoder().raw_decode(text[m.start(1):])
            results = []
            # Page JSON can hold null entries; skip them, keep the rest.
            for e in [e for e in (records if isinstance(records, list) else []) if isinstance(e, dict)][:count]:
                article_id = str(e.get("articleNumber", ""))
                authors_raw = e.get("authors", [])
                authors_raw = authors_raw if isinstance(authors_raw, list) else []
                authors = [clean_highlight(a["preferredName"]) for a in authors_raw
                           if isinstance(a, dict) and isinstance(a.get("preferredName"), str) and a["preferredName"]]
                results.append({
                    "title":       clean_highlight(e.get("articleTitle") or e.get("title") or "N/A"),
                    "authors":     authors,
                    "authors_complete": bool(authors) and len(authors) == len(authors_raw),
                    "journal":     clean_highlight(e.get("publicationTitle", "N/A")),
                    "date":        e.get("publicationDate", e.get("publicationYear", "N/A")),
                    "doi":         clean_highlight(e.get("doi", "")),
                    "article_id":  article_id,
                    "cited_by":    e.get("citationCount", 0),
                    "open_access": e.get("accessType", "") == "OPEN_ACCESS",
                    "type":        e.get("contentType", "N/A"),
                    "abstract":    clean_highlight(e.get("abstract", "")),
                    "pdf_url":     (f"https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber={article_id}"
                                    if article_id else ""),
                })
            if results:
                return results
    except (ValueError, TypeError, AttributeError, ResearchError):
        pass
    return []


@checked_download
def download_pdf_scrapling(article_id: str, title: str,
                            output_dir: Path, doi: str = "") -> bool:
    """
    使用 Scrapling（curl_cffi）以 Chrome TLS 指紋下載 IEEE PDF。
    完全獨立，可繞過 IEEE 的 TLS 指紋檢測。
    存取依 OA 狀態或機構授權。
    """
    try:
        from curl_cffi import requests as cf_requests
    except ImportError:
        print("  ❌ curl_cffi 未安裝（應隨 scrapling[fetchers] 一起安裝）")
        return False

    if not article_id:
        print(f"  ⚠️  無 Article ID，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "ieee:" + str(article_id))

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    print(f"  ⬇️  [Scrapling] 下載 IEEE（需相應授權）：{title[:60]}...")

    pdf_url      = f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber={article_id}&ref="
    article_url  = f"https://ieeexplore.ieee.org/document/{article_id}"

    with cf_requests.Session(impersonate="chrome") as session:
        # 先訪問文章頁面以建立合法 session
        try:
            safe_session_get(session, article_url, timeout=15, headers={
                "Accept": "text/html,application/xhtml+xml",
                "Referer": "https://ieeexplore.ieee.org/search/searchresult.jsp",
            }).close()  # only the session cookies are needed
            time.sleep(0.5)
        except RECOVERABLE_ERRORS:
            pass

        r = None
        try:
            r = safe_session_get(session, pdf_url, timeout=60, headers={
                "Referer":  article_url,
                "Accept":   "application/pdf,*/*;q=0.9",
            })
            if r.status_code == 200 and (
                "pdf" in r.headers.get("content-type", "").lower() or
                r.content[:4] == b"%PDF"
            ):
                save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="ieee:" + str(article_id))
                print(f"  ✅ [Scrapling] 儲存成功"
                      f"（{len(r.content)/1024:.1f} KB）：{filepath.name}")
                return True
            elif r.status_code in (302, 303) or _sign_in_page(r):
                print(f"  🔒 [Scrapling] 被重導向到登入頁（需相應機構授權 或機構登入）")
            elif r.status_code == 403:
                print(f"  🔒 [Scrapling] 403 存取拒絕（請確認文章與 API 的存取授權）")
            elif r.status_code == 200:
                print(f"  🔒 [Scrapling] 回應不是 PDF（可能需要登入或授權）：{article_id}")
            else:
                print(f"  ❌ [Scrapling] HTTP {r.status_code}：{article_id}")
        except RECOVERABLE_ERRORS as e:
            print(f"  ❌ [Scrapling] 錯誤：{safe_error(e)}")
        finally:
            if r is not None:
                r.close()

    return False


# ── 共用：輸出 & 儲存 ─────────────────────────────────────────────────────────

def print_results(data: dict):
    capture_records(data, 'ieee_search')
    results = data["results"]
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        oa_tag = "🔓 Open Access" if r["open_access"] else "🔒"
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = display_authors(authors, r.get('authors_complete') is False)
        print(f"    作者    : {author_text or 'N/A'}")
        print(f"    來源    : {r['journal']}  ({r['date']})")
        print(f"    DOI     : {r['doi']}")
        print(f"    Article#: {r['article_id']}")
        print(f"    被引用  : {r['cited_by']} 次  {oa_tag}")
        if r.get("abstract"):
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要    : {snippet}")
        if r.get("pdf_url"):
            print(f"    PDF     : {r['pdf_url']}")
    print(f"\n{'='*70}")
    print(f"共找到 {data['total']} 筆（顯示 {len(results)} 筆）")


def _sign_in_page(response):
    """A followed redirect can end on IEEE's sign-in page with HTTP 200."""
    final = str(getattr(response, "url", "") or "")
    return bool(re.search(r"(?i)login|signin|sign-in|authenticat|/sso/", final))


@checked_download
def download_pdf_ieee(article_id: str, title: str, output_dir: Path, doi: str = "") -> bool:
    """使用一般 requests 下載 IEEE PDF（公開端點 / 官方 API 模式）。"""
    if not article_id:
        print(f"  ⚠️  無 Article ID，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "ieee:" + str(article_id))

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    print(f"  ⬇️  下載：{title[:60]}...")
    pdf_url = (f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?"
               f"tp=&arnumber={article_id}&ref=")
    r = None
    try:
        r = safe_get(pdf_url, headers=HEADERS_BROWSER, timeout=60, allow_redirects=True)
        if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="ieee:" + str(article_id))
            print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
            return True
        elif r.status_code in (302, 303) or _sign_in_page(r):
            print(f"  🔒 被重導向到登入頁（需機構授權 IP 或登入）；可嘗試加 --scrapling")
        elif r.status_code == 403:
            print(f"  🔒 存取拒絕（請確認存取授權；Scrapling 不保證取得權限）")
        elif r.status_code == 200:
            print(f"  🔒 回應不是 PDF（可能需要登入或授權）：{article_id}")
        else:
            print(f"  ❌ HTTP {r.status_code}：{article_id}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    finally:
        if r is not None:  # an unread error response keeps its connection open
            r.close()
    return False


def save_json(results: list, query: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_q   = "".join(c if c.isalnum() else "_" for c in query)[:40]
    filepath = OUTPUT_DIR / f"ieee_{safe_q}.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{filepath}")


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="IEEE Xplore 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（公開端點）   : python ieee_search.py -q "deep learning"
  官方 API           : 在指定 .env 設定 IEEE_API_KEY（不使用環境變數覆寫）
  Scrapling（獨立）  : python ieee_search.py -q "deep learning" --scrapling

搜尋範例：
  基本搜尋           : python ieee_search.py -q "deep learning"
  精確短語           : python ieee_search.py -q '"transformer model"'
  多關鍵字           : python ieee_search.py -q "federated learning privacy"
  下載 PDF           : python ieee_search.py -q "deep learning" -n 5 --download
  Scrapling 搜尋+下載: python ieee_search.py -q "deep learning" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,         help="搜尋關鍵字")
    parser.add_argument("--doi",             default=None,         help="DOI 查詢（直接查詢單篇論文）")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,  help="回傳筆數（最大 25）")
    parser.add_argument("--download", "-d", action="store_true",   help="下載 PDF（依 OA 狀態或機構授權）")
    parser.add_argument("--save",     "--save-json", action="store_true", help="儲存結果為 JSON")
    parser.add_argument("--scrapling",     action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取，無需 API Key）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 25. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "ieee_search")

    # 確認參數
    if not args.query and not args.doi:
        parser.error("請提供 -q 搜尋關鍵字 或 --doi DOI。")

    # --doi 模式
    if args.doi:
        print(f"\n🔍 [DOI 查詢模式] 查詢 DOI：{args.doi}")
        paper = search_ieee_by_doi(args.doi)
        if paper:
            results_data = {"total": 1, "results": [paper]}
            print_results(results_data)
            if args.download:
                print(f"\n📥 下載 PDF（儲存至 {OUTPUT_DIR}/）\n")
                if args.scrapling:
                    ok = download_pdf_scrapling(paper["article_id"], paper["title"], OUTPUT_DIR, doi=paper.get("doi", ""))
                else:
                    ok = download_pdf_ieee(paper["article_id"], paper["title"], OUTPUT_DIR, doi=paper.get("doi", ""))
                if ok:
                    print(f"  ✅ PDF 下載完成")
            if args.save:
                save_json([paper], args.doi)
        else:
            print("  ⚠️  查無此 DOI")
            if args.download:
                record_unavailable(args.doi, reason="DOI not found")
        return

    # ── 決定搜尋模式 ──
    if args.scrapling:
        print(f"\n🔍 [Scrapling 模式] 搜尋 IEEE Xplore：「{args.query}」（{args.count} 筆）")
        data = search_scrapling(args.query, count=args.count)
    elif IEEE_API_KEY:
        print(f"\n🔍 [官方 API 模式] 搜尋 IEEE：「{args.query}」（{args.count} 筆）")
        data = search_ieee_api(args.query, count=args.count)
    else:
        print(f"\n🔍 [公開端點模式] 搜尋 IEEE：「{args.query}」（{args.count} 筆）")
        data = search_ieee_open(args.query, count=args.count)

    print_results(data)

    if args.save:
        save_json(data["results"], args.query)

    if args.download and data["results"]:
        print(f"\n📥 開始下載 PDF（儲存至 {OUTPUT_DIR}/）\n")
        success = 0
        for r in data["results"]:
            if args.scrapling:
                ok = download_pdf_scrapling(r["article_id"], r["title"], OUTPUT_DIR, doi=r.get("doi", ""))
            else:
                ok = download_pdf_ieee(r["article_id"], r["title"], OUTPUT_DIR, doi=r.get("doi", ""))
            if ok:
                success += 1
            time.sleep(0.5 if args.scrapling else 0.3)
        print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")


if __name__ == "__main__":
    run_cli(main)
