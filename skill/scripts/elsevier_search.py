"""
Elsevier Scopus & ScienceDirect 搜尋與下載工具

執行模式（兩種）：
  1. Scopus API    （預設；使用 Elsevier 官方 Scopus API，需 API Key）
  2. Scrapling 模式（加 --scrapling；使用 StealthyFetcher 直接爬取 ScienceDirect，
                     搜尋無需 API Key，下載全文仍需；需事先安裝 Scrapling）

使用方式：
    python elsevier_search.py --query "deep learning" --count 10
    python elsevier_search.py --query "neural network" --count 5 --download
    python elsevier_search.py --query "TITLE-ABS-KEY(transformer)" --count 10 --save
    python elsevier_search.py --query "deep learning" --scrapling
    python elsevier_search.py --query "transformer" --scrapling --download
"""

from research_cli import add_common_arguments, configure_common, capture_records
from research_common import selector_text
from provider_metadata import items as metadata_items, parse_items, title as metadata_title
from research_common import (metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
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
import elsevier_fulltext

# ── 設定 ──────────────────────────────────────────────────────────────────────
load_env(strict=False)  # reported by configure_common
API_KEY  = os.environ.get("ELSEVIER_API_KEY", "")  # 設為空，強制從 .env 讀取
HEADERS_JSON = {"X-ELS-APIKey": API_KEY, "Accept": "application/json"}
HEADERS_PDF  = {"X-ELS-APIKey": API_KEY, "Accept": "application/pdf"}

SCOPUS_URL   = "https://api.elsevier.com/content/search/scopus"
FULLTEXT_URL = "https://api.elsevier.com/content/article/doi/{doi}"
OUTPUT_DIR   = Path("elsevier_papers")

# Elsevier 旗下主要出版商 DOI prefix（可嘗試官方全文端點；仍需相應授權）
ELSEVIER_DOI_PREFIXES = (
    "10.1016/", "10.1006/",  "10.1016/s",
    "10.1016/j", "10.1016/b", "10.1053/",
)


def is_elsevier_doi(doi: str) -> bool:
    """判斷是否在支援的 Elsevier DOI 範圍；不代表具有全文存取權。"""
    return any(doi.startswith(p) for p in ELSEVIER_DOI_PREFIXES)


def _is_preview(reply):
    """Unentitled requests may answer 200 with only the first page."""
    return "first page" in str(reply.headers.get("X-ELS-Status", "")).lower()


@checked_download
def download_fulltext_xml(doi: str, title: str, output_dir: Path) -> bool:
    """Elsevier full-text XML, used when the API PDF is limited to the first page.

    The API serves the FULL view only to a requester entitled to the article
    (open access or a subscription it recognises); otherwise it answers 400.
    """
    if not doi:
        return False
    if not API_KEY:
        raise ResearchError("Elsevier full text needs ELSEVIER_API_KEY and matching access")
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())
    return elsevier_fulltext.retrieve(doi, filepath, API_KEY, safe_get, FULLTEXT_URL.format(doi=doi_path(doi)))


def search_scopus_by_doi(doi: str) -> dict | None:
    """透過 Scopus API 查詢單篇論文 DOI。"""
    url = f"https://api.elsevier.com/content/search/scopus?query=doi({doi_path(doi)})"
    hdrs = {"X-ELS-APIKey": HEADERS_JSON.get("X-ELS-APIKey", ""), "Accept": "application/json"}
    try:
        r = safe_get(url, headers=hdrs, timeout=15)
        r.raise_for_status()
        entries = metadata_records(r.json(), "search-results", "entry")
        if not entries:
            return None
        e = entries[0]
        if e.get("error") == "Result set was empty":
            return None
        d = e.get("prism:doi", "")
        if d.strip().casefold() != doi.strip().casefold():
            raise ResearchError("Scopus returned a different or missing DOI")
        return {
            "title":       e.get("dc:title", "N/A"),
            "author":      e.get("dc:creator", "N/A"),
            "authors":     [e["dc:creator"]] if e.get("dc:creator") else [],
            "authors_complete": False,  # dc:creator is the first creator, not the author list.
            "provider_record": e,
            "journal":     e.get("prism:publicationName", "N/A"),
            "date":        e.get("prism:coverDate", "N/A"),
            "doi":         d,
            "cited_by":    e.get("citedby-count", "0"),
            "open_access": e.get("openaccess", "0") == "1",
            "type":        e.get("prism:aggregationType", "N/A"),
            "abstract":    e.get("dc:description", ""),
            "elsevier":    is_elsevier_doi(d),
        }
    except RECOVERABLE_ERRORS as ex:
        raise ResearchError("DOI lookup failed: " + safe_error(ex)) from None


@validate_count
def search_scopus(query: str, count: int = 10, start: int = 0, sort: str = "relevancy") -> dict:
    """使用 Scopus API 搜尋，回傳 {total, results}。"""
    params = {
        "query": query,
        "count": min(count, 25),
        "start": start,
        # Scopus names the publication date field coverDate (descending by default).
        "sort":  {"date": "coverDate"}.get(sort, sort),
        "field": ("dc:title,dc:creator,prism:doi,prism:publicationName,"
                  "prism:coverDate,citedby-count,prism:aggregationType,"
                  "dc:description,openaccess,prism:issn"),
    }
    r = safe_get(SCOPUS_URL, headers=HEADERS_JSON, params=params, timeout=30)
    r.raise_for_status()
    envelope = r.json()
    if not isinstance(envelope, dict) or not isinstance(envelope.get("search-results"), dict):
        raise ResearchError("Scopus response is missing search-results")
    data    = envelope["search-results"]
    total   = data.get("opensearch:totalResults", "?")
    entries = metadata_items(data, "entry")
    objects = [entry for entry in entries if isinstance(entry, dict)]
    if str(total) == "0" and all(not entry.get("error") or entry["error"] == "Result set was empty" for entry in objects):
        return {"total": total, "results": []}
    if any(entry.get("error") for entry in objects):
        raise ResearchError("Scopus returned an error entry")

    def parse(e):
        metadata_title(e, "dc:title")  # an untitled entry is recorded, not exported
        doi = e.get("prism:doi") if isinstance(e.get("prism:doi"), str) else ""
        return {
            "title":       e.get("dc:title", "N/A"),
            "author":      e.get("dc:creator", "N/A"),
            "authors":     [e["dc:creator"]] if e.get("dc:creator") else [],
            "authors_complete": False,
            "provider_record": e,
            "journal":     e.get("prism:publicationName", "N/A"),
            "date":        e.get("prism:coverDate", "N/A"),
            "doi":         doi,
            "cited_by":    e.get("citedby-count", "0"),
            "open_access": e.get("openaccess", "0") == "1",
            "type":        e.get("prism:aggregationType", "N/A"),
            "abstract":    e.get("dc:description", ""),
            "elsevier":    is_elsevier_doi(doi),
        }
    # One malformed entry keeps the others (recorded, run exits nonzero).
    results = parse_items(entries, parse, "elsevier_search")
    return {"total": total, "results": results}


def print_results(data: dict):
    """格式化輸出搜尋結果。"""
    capture_records(data, 'elsevier_search')
    results = data["results"]
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        oa_tag  = "🔓 Open Access" if r["open_access"] else "🔒"
        # An Elsevier DOI only says where the full text lives, not who may read it.
        els_tag = ("📄 Elsevier 全文（OA）" if r["open_access"] else
                   "📄 Elsevier 全文（下載需 API Key 與相應授權）") if r["elsevier"] else ""
        print(f"\n[{i}] {r['title']}")
        print(f"    作者    : {r['author']}")
        print(f"    期刊    : {r['journal']}  ({r['date']})")
        print(f"    DOI     : {r['doi']}")
        print(f"    被引用  : {r['cited_by']} 次  {oa_tag}  {els_tag}")
        if r["abstract"]:
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要    : {snippet}")
    print(f"\n{'='*70}")
    print(f"共找到 {data['total']} 筆（顯示 {len(results)} 筆）")


@checked_download
def download_pdf(doi: str, title: str, output_dir: Path) -> bool:
    """
    透過 Elsevier Full-Text API 下載 PDF。
    需要：
    1. Elsevier 自家期刊 DOI（10.1016/... 等）
    2. 文章為 OA，或執行環境具有該文章與 API 的機構存取授權
    """
    if not doi:
        print(f"  ⚠️  無 DOI，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True
    if elsevier_fulltext.cached_fulltext(filepath, "doi:" + doi.lower()):
        return True

    print(f"  ⬇️  下載：{title[:60]}...")
    r = None
    preview = False
    try:
        url = FULLTEXT_URL.format(doi=doi_path(doi))
        r   = safe_get(url, headers=HEADERS_PDF, timeout=60)

        if r.status_code == 200 and _is_preview(r):
            print("  🔒 PDF 僅提供首頁預覽（API 未提供 PDF 全文），不儲存")
            preview = True
        elif r.status_code == 200 and "pdf" in r.headers.get("Content-Type", ""):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
            size_kb = len(r.content) / 1024
            print(f"  ✅ 儲存成功（{size_kb:.1f} KB）：{filepath.name}")
            return True
        elif r.status_code == 401:
            print(f"  🔒 未授權（請確認 API Key 有效）")
        elif r.status_code == 403:
            print(f"  🔒 存取拒絕（請確認文章與 API 的存取授權）")
        elif r.status_code == 404:
            print(f"  ❌ 全文不在 Elsevier 平台：{doi}")
        else:
            print(f"  ❌ HTTP {r.status_code}：{doi}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    finally:
        if r is not None:  # an unread error response keeps its connection open
            r.close()
    # A first-page-only PDF does not mean the article is out of reach: a
    # subscription may still give the full text as XML.
    return preview and download_fulltext_xml(doi, title, output_dir)


# ── Mode 2: Scrapling（直接爬取 ScienceDirect 搜尋頁面）────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 ScienceDirect 搜尋結果。
    搜尋無需 API Key；下載全文仍經 Elsevier API，需要 API Key 與相應授權。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("elsevier_search.py/search_scrapling failed") from None

    params = urllib.parse.urlencode({"qs": query, "show": min(count, 25)})
    if year:
        params += f"&years={year}"
    url = f"https://www.sciencedirect.com/search?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("elsevier_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    items = (
        page.css('li[data-testid="result-list-item"]') or
        page.css('.result-list-item') or
        page.css('[class*="ResultItem"]')
    )

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果")
        print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題
        title_link = (item.css('h2 a[href]') or item.css('a.result-list-title-link[href]')
                      or item.css('a[href*="/pii/"]'))
        title_el = title_link or item.css('span[class*="result-list-title-link"]')
        title = selector_text(title_el, "N/A")

        # DOI / URL
        doi = ""
        href = title_link[0].attrib.get("href", "") if title_link else ""
        m = re.search(r'/pii/([A-Z0-9]+)', href)
        pii = m.group(1) if m else ""
        if pii:
            doi = ""  # PII is not a DOI; retain the publisher identifier below.

        # 作者
        author_nodes = item.css('.Authors li') or item.css('span.author') or item.css('[class*="author"]')
        names = [name for name in (selector_text([node]) for node in author_nodes) if name]
        # A matched container repeats the names of the elements inside it;
        # "Xin Liu" containing "Xin Li" is another author, not a container.
        names = [name for name in names if sum(other != name and other in name for other in names) < 2]
        authors = ", ".join(names) if names else "N/A"

        # 期刊 / 年份
        meta_el  = item.css('[class*="srctitle-date-fields"]') or item.css('.srctitle-date-fields')
        journal  = "N/A"
        pub_year = "N/A"
        if meta_el:
            meta_text = " ".join(t.strip() for t in meta_el.css('::text').getall())
            m = re.search(r'(20\d{2}|19\d{2})', meta_text)
            if m:
                pub_year = m.group(1)
            journal = re.sub(r'[,\s]*\d{4}.*', '', meta_text).strip()

        if year and pub_year != str(year):
            continue

        # Open Access
        is_oa = bool(item.css('[class*="open-access"]') or item.css('[class*="OpenAccess"]'))

        # 摘要
        abs_el   = item.css('[class*="result-snippet"]') or item.css('.result-snippet')
        abstract = selector_text(abs_el)

        results.append({
            "title":       title,
            "author":      authors,
            "authors":     names,
            "authors_complete": bool(names) and not re.search(r"et al|…", authors),
            "journal":     journal,
            "date":        pub_year,
            "doi":         doi,
            "cited_by":    "N/A",
            "open_access": is_oa,
            "type":        "journal-article",
            "abstract":    abstract,
            "elsevier":    True,
            "pii":         pii,
            "sd_url":      f"https://www.sciencedirect.com{href}" if href.startswith("/") else href,
        })

    # 總筆數
    total = len(results)
    total_el = page.css('[class*="search-body-results-text"]') or page.css('.search-body-results-text')
    if total_el:
        m = re.search(r'([\d,]+)', selector_text(total_el).replace(",", ""))
        if m:
            total = int(m.group(1).replace(",", ""))

    print(f"  ✅ [Scrapling] 找到 {total} 筆，解析 {len(results)} 筆")
    return {"total": total, "results": results}


@checked_download
def download_pdf_scrapling(doi: str, title: str, output_dir: Path, pii: str = "") -> bool:
    """
    使用 Scrapling（curl_cffi）以 Chrome TLS 指紋下載 Elsevier PDF。
    透過 Elsevier Full-Text API，存取依 OA 狀態或機構授權。
    """
    if not doi and not pii:
        print(f"  ⚠️  無 DOI 或 PII，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    identity = "doi:" + doi.lower() if doi else "pii:" + pii
    filepath = pdf_path(output_dir, title, identity)

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True
    if doi and elsevier_fulltext.cached_fulltext(filepath, identity):
        return True
    if not API_KEY:
        # Only the ScienceDirect search page needs no key; full text is served
        # by the Elsevier API, which rejects a request without one.
        raise ResearchError("Elsevier full text needs ELSEVIER_API_KEY and matching access; "
                            "--scrapling searches without a key but cannot download without one")
    try:
        from curl_cffi import requests as cf_requests
    except ImportError:
        print("  ❌ curl_cffi 未安裝（應隨 scrapling[fetchers] 一起安裝）")
        return False

    print(f"  ⬇️  [Scrapling] 下載（需相應授權）：{title[:60]}...")
    url = FULLTEXT_URL.format(doi=doi_path(doi)) if doi else f"https://api.elsevier.com/content/article/pii/{pii}"

    preview = False
    with cf_requests.Session(impersonate="chrome") as session:
        r = None
        try:
            r = safe_session_get(session, url, timeout=60, headers={
                "X-ELS-APIKey": API_KEY,
                "Accept":       "application/pdf",
                "Referer":      "https://www.sciencedirect.com/",
            })
            if r.status_code == 200 and not _is_preview(r) and (
                "pdf" in r.headers.get("content-type", "").lower() or
                r.content[:4] == b"%PDF"
            ):
                save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity=identity)
                print(f"  ✅ [Scrapling] 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
                return True
            elif r.status_code == 200 and _is_preview(r):
                print("  🔒 [Scrapling] PDF 僅提供首頁預覽（API 未提供 PDF 全文），不儲存")
                preview = True
            elif r.status_code == 401:
                print(f"  🔒 [Scrapling] 未授權（請確認 API Key 有效）")
            elif r.status_code == 403:
                print(f"  🔒 [Scrapling] 403（請確認文章與 API 的存取授權）")
            else:
                print(f"  ❌ [Scrapling] HTTP {r.status_code}：{doi}")
        except RECOVERABLE_ERRORS as e:
            print(f"  ❌ [Scrapling] 錯誤：{safe_error(e)}")
        finally:
            if r is not None:
                r.close()
    # The XML fallback is keyed by DOI, the identity the API states in the XML.
    return bool(preview and doi) and download_fulltext_xml(doi, title, output_dir)


def save_json(results: list, query: str):
    """儲存搜尋結果為 JSON。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_q   = "".join(c if c.isalnum() else "_" for c in query)[:40]
    filepath = OUTPUT_DIR / f"scopus_{safe_q}.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{filepath}")


def main():
    parser = argparse.ArgumentParser(
        description="Elsevier Scopus & ScienceDirect 文獻搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（Scopus API） : python elsevier_search.py -q "deep learning"
  Scrapling（獨立）  : python elsevier_search.py -q "deep learning" --scrapling

搜尋語法範例：
  基本關鍵字         : python elsevier_search.py -q "deep learning"
  標題搜尋           : python elsevier_search.py -q "TITLE(transformer)"
  進階語法           : python elsevier_search.py -q "TITLE-ABS-KEY(LLM) AND PUBYEAR > 2022"
  下載 PDF           : python elsevier_search.py -q "deep learning" -n 10 --download
  Scrapling 搜尋+下載: python elsevier_search.py -q "deep learning" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,              help="搜尋關鍵字（支援 Scopus 語法）")
    parser.add_argument("--doi",             default=None,              help="DOI 查詢（直接查詢單篇論文）")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,   help="回傳筆數（預設 10，最大 25）")
    parser.add_argument("--start",    "-s", type=int, default=0,    help="分頁起始（預設 0）")
    parser.add_argument("--sort",           default="relevancy",
                        choices=["relevancy", "citedby-count", "date"],
                        help="排序方式（預設 relevancy）")
    parser.add_argument("--year",     "-y", type=int, default=None, help="篩選出版年份")
    parser.add_argument("--download", "-d", action="store_true",    help="下載 Elsevier 期刊 PDF（依 OA 或機構授權）")
    parser.add_argument("--save",     "--save-json", action="store_true", help="儲存搜尋結果為 JSON")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 爬取 ScienceDirect；搜尋無需 API Key，--download 仍需 ELSEVIER_API_KEY）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 25. Scrapling rejects nondefault --sort/--start. Other publishers are reported unavailable in download summaries. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "elsevier_search")

    # 確認參數：--doi 和 -q 至少一個
    if not args.query and not args.doi:
        parser.error("請提供 -q 搜尋關鍵字 或 --doi DOI。")

    # --doi 模式
    if args.doi:
        print(f"\n🔍 [DOI 查詢模式] 查詢 DOI：{args.doi}")
        paper = search_scopus_by_doi(args.doi)
        if paper:
            results = [paper]
            print_results({"total": 1, "results": results})
            if args.download:
                download = download_pdf_scrapling if args.scrapling else download_pdf
                if download(paper["doi"], paper["title"], OUTPUT_DIR):
                    print("  PDF download completed")
            if args.save:
                save_json(results, args.doi)
        else:
            print("  ⚠️  查無此 DOI")
            if args.download:
                record_unavailable(args.doi, reason="DOI not found")
        return

    if args.scrapling:
        print(f"\n🔍 [Scrapling 模式] 搜尋 ScienceDirect：「{args.query}」（{args.count} 筆）")
        data = search_scrapling(args.query, count=args.count, year=args.year)
        print_results(data)
        if args.save:
            save_json(data["results"], args.query)
        if args.download and data["results"]:
            print(f"\n📥 開始下載 PDF（儲存至 {OUTPUT_DIR}/）\n")
            success = 0
            for r in data["results"]:
                if download_pdf_scrapling(r["doi"], r["title"], OUTPUT_DIR, pii=r.get("pii", "")):
                    success += 1
                time.sleep(0.5)
            print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")
        return

    # 預設：Scopus API 模式
    print(f"\n🔍 [Scopus API 模式] 搜尋：「{args.query}」（{args.count} 筆，排序：{args.sort}）")
    query = f"({args.query}) AND PUBYEAR = {args.year}" if args.year else args.query
    data = search_scopus(query, count=args.count, start=args.start, sort=args.sort)
    print_results(data)

    if args.save:
        save_json(data["results"], args.query)

    if args.download:
        els_papers = [r for r in data["results"] if r["elsevier"]]
        other      = [r for r in data["results"] if not r["elsevier"]]

        print(f"\n📥 開始下載 PDF（Elsevier 期刊：{len(els_papers)} 篇 | 其他出版商：{len(other)} 篇）")
        print(f"   儲存至：{OUTPUT_DIR}/\n")

        success = 0
        for r in els_papers:
            if download_pdf(r["doi"], r["title"], OUTPUT_DIR):
                success += 1

        # 沒有 DOI 的列無法向全文 API 請求，原因與「非 Elsevier 出版」不同。
        no_doi = [r for r in other if not r.get("doi")]
        other  = [r for r in other if r.get("doi")]
        if no_doi:
            print(f"\n⚠️  以下 {len(no_doi)} 篇的 Scopus 紀錄沒有 DOI，無法請求全文：")
            for r in no_doi:
                print(f"   - {r['title'][:60]} ({r['journal']})")
                record_unavailable("", r.get("title", ""), reason="Scopus record has no DOI")
        if other:
            print(f"\n⚠️  以下 {len(other)} 篇非 Elsevier 出版，無法透過此 API 下載：")
            for r in other:
                print(f"   - {r['title'][:60]} ({r['journal']})")
                record_unavailable(r.get("doi", ""), r.get("title", ""), reason="Outside Elsevier download scope")

        print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇（含其他出版商不可用項目）")


if __name__ == "__main__":
    run_cli(main)
