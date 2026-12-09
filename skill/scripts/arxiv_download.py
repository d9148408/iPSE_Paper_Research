"""
ArXiv 論文搜尋與下載工具

執行模式：
  1. ArXiv API     （預設；使用官方 Atom XML API 與共用限流、逾時防護）
  2. --api        （與預設相同，保留既有命令相容性）
  3. Scrapling 模式（加 --scrapling；使用 StealthyFetcher 直接爬取 arxiv.org）

使用方式：
    python arxiv_download.py --query "large language model" --count 10
    python arxiv_download.py --query "LoRA fine-tuning" --download
    python arxiv_download.py --query "diffusion model" --year 2024 --count 5
    python arxiv_download.py --arxiv-id 2106.09685 --download
    python arxiv_download.py --query "transformer" --scrapling --download
    python arxiv_download.py --category cs.LG --count 10 --download    # 依分類搜尋
"""

from research_cli import add_common_arguments, configure_common, capture_records
from research_records import display_authors
from research_common import selector_text
from research_common import (validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli)
import os
import re
import json
import time
import argparse
import requests
from pathlib import Path
from datetime import datetime

# ── 設定 ──────────────────────────────────────────────────────────────────────
OUTPUT_DIR    = Path("arxiv_papers")
ARXIV_API_URL = "https://export.arxiv.org/api/query"
HEADERS = {"User-Agent": "ipse-paper-research/2.0 (academic research)"}


# ── Mode 1: arxiv Python 套件 ─────────────────────────────────────────────────

@validate_count
def search_arxiv_lib(query: str, count: int = 10, category: str = None,
                     year: int = None, sort_by: str = "relevance") -> dict:
    """Legacy Python entrypoint, now routed through the bounded official API."""
    return search_arxiv_api(query, count=count, category=category, year=year, sort_by=sort_by)


# ── Mode 2: ArXiv Atom API（無需套件）──────────────────────────────────────

def arxiv_terms(query: str) -> str:
    """Every word of a plain query is searched in all fields.

    "all:deep learning" applies all: to "deep" only, and the bare word then
    escapes a category filter. A query written in arXiv syntax (field:value,
    AND/OR/ANDNOT, parentheses) is kept as written, grouped.
    """
    query = (query or "").strip()
    if not query:
        return ""
    if re.search(r'(?<!\S)(?:AND|OR|ANDNOT)(?!\S)|(?<![\w-])(?:ti|au|abs|co|jr|cat|rn|id|all):\S', query):
        return f"({query})"
    words = [word.strip("()").lstrip("-") for word in re.findall(r'"[^"]+"|[^\s"]+', query)]
    return " AND ".join(f"all:{word}" for word in words if word.strip('"'))


@validate_count
def search_arxiv_api(query: str, count: int = 10, category: str = None,
                     year: int = None, sort_by: str = "relevance") -> dict:
    """使用 ArXiv Atom XML API 搜尋（不使用 arxiv 套件）。"""
    import xml.etree.ElementTree as ET

    terms = arxiv_terms(query)
    if category:
        q = f"cat:{category}" + (f" AND {terms}" if terms else "")
    else:
        q = terms

    if year:
        q = f"({q}) AND submittedDate:[{year}01010000 TO {year}12312359]"
    params = {
        "search_query": q,
        "start":        0,
        "max_results":  min(count, 100),
        "sortBy":       "submittedDate" if sort_by == "date" else "relevance",
        "sortOrder":    "descending",
    }
    r = safe_get(ARXIV_API_URL, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()

    ns = {"atom": "http://www.w3.org/2005/Atom",
          "arxiv": "http://arxiv.org/schemas/atom"}
    root = atom_root(r.text)
    entries = root.findall("atom:entry", ns)

    results = []
    for e in entries:
        title    = (e.findtext("atom:title", "", ns) or "").replace("\n", " ").strip()
        abstract = (e.findtext("atom:summary", "", ns) or "").replace("\n", " ").strip()
        entry_id = e.findtext("atom:id", "", ns) or ""
        arxiv_id = arxiv_identity(entry_id)

        pub_str  = e.findtext("atom:published", "", ns)
        pub_year = pub_str[:4] if pub_str else "N/A"
        if year and pub_year != str(year):
            continue

        authors_raw = [a.findtext("atom:name", "", ns)
                       for a in e.findall("atom:author", ns)]
        authors = [name.strip() for name in authors_raw if name and name.strip()]

        cats = [c.get("term", "") for c in e.findall("atom:category", ns)]

        doi_el = e.find("arxiv:doi", ns)
        doi    = doi_el.text.strip() if doi_el is not None else ""

        results.append({
            "title":       title,
            "authors":     authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_raw),
            "arxiv_id":    arxiv_id,
            "year":        pub_year,
            "categories":  cats,
            "abstract":    abstract,
            "doi":         doi,
            "pdf_url":     f"https://arxiv.org/pdf/{arxiv_id}",
            "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}",
        })
    return {"total": len(results), "results": results}


# ── Mode 3: Scrapling（直接爬取 arxiv.org 搜尋頁面）────────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10, category: str = None,
                     year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 arxiv.org 搜尋結果。
    完全獨立，無需 arxiv 套件或 API。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("arxiv_download.py/search_scrapling failed") from None

    import urllib.parse
    q = query
    if category:
        q = f"cat:{category} AND {query}" if query else f"cat:{category}"

    params = urllib.parse.urlencode({
        "searchtype": "all",
        "query":      q,
        "start":      0,
    })
    url = f"https://arxiv.org/search/?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("arxiv_download.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    items = page.css('li.arxiv-result') or page.css('[class*="arxiv-result"]')

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果")
        print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items):
        if len(results) >= count:
            break
        # 標題
        title_el = item.css('p.title') or item.css('.title')
        title    = selector_text(title_el, "N/A")

        # ArXiv ID（從連結）
        id_el    = item.css('p.list-title a') or item.css('a[href*="/abs/"]')
        arxiv_id = ""
        if id_el:
            href = id_el[0].attrib.get("href", "") if hasattr(id_el[0], "attrib") else ""
            m = re.search(r'/abs/(\S+)', href)
            if m:
                arxiv_id = m.group(1).rstrip("/")

        # 作者
        authors_el = item.css('p.authors') or item.css('.authors')
        author_links = authors_el.css('a') if authors_el else []
        if author_links:
            authors_raw = [selector_text([a]).strip() for a in author_links]
            authors = [name for name in authors_raw if name]
            authors_complete = bool(authors) and len(authors) == len(authors_raw)
        else:
            authors = re.sub(r'\s+', ' ', " ".join(
                t.strip() for t in authors_el.css('::text').getall()
            )).strip() if authors_el else "N/A"
            authors_complete = bool(authors) and authors != "N/A"

        # 年份（從 submitted 欄位）
        sub_el   = item.css('p.is-size-7') or item.css('[class*="submitted"]')
        pub_year = "N/A"
        for el in list(sub_el or []):
            m = re.search(r'(20\d{2}|19\d{2})', selector_text([el]))
            if m:
                pub_year = m.group(1)
                break
        if year and pub_year != str(year):
            continue

        # 摘要
        abs_el   = item.css('span.abstract-full') or item.css('.abstract')
        abstract = selector_text(abs_el)

        # 分類
        cats_el = item.css('span.tag') or item.css('[class*="tag"]')
        cats    = [selector_text([c]) for c in list(cats_el)] if cats_el else []

        results.append({
            "title":       title,
            "authors":     authors,
            "authors_complete": authors_complete,
            "arxiv_id":    arxiv_id,
            "year":        pub_year,
            "categories":  cats,
            "abstract":    abstract,
            "doi":         "",
            "pdf_url":     f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else "",
            "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
        })

    # 總筆數
    total = len(results)
    total_el = page.css('h1.title') or page.css('[class*="total"]')
    if total_el:
        m = re.search(r'(?:of\s+)?([\d,]+)\s+results?\b', selector_text(total_el), re.I)
        if m:
            total = int(m.group(1).replace(",", ""))

    print(f"  ✅ [Scrapling] 找到 {total} 筆，解析 {len(results)} 筆")
    return {"total": total, "results": results}


def get_by_arxiv_id(arxiv_id: str) -> dict | None:
    """透過 ArXiv ID 查詢單篇論文。"""
    import xml.etree.ElementTree as ET
    requested_id = arxiv_identity(arxiv_id)
    params = {"id_list": requested_id}
    r = safe_get(ARXIV_API_URL, params=params, headers=HEADERS, timeout=15)
    r.raise_for_status()
    ns   = {"atom": "http://www.w3.org/2005/Atom",
             "arxiv": "http://arxiv.org/schemas/atom"}
    root = atom_root(r.text)
    e    = root.find("atom:entry", ns)
    if e is None:
        print(f"❌ ArXiv ID 不存在：{arxiv_id}")
        return None

    arxiv_id = arxiv_identity(e.findtext("atom:id", "", ns))
    if (re.sub(r"v[0-9]+$", "", arxiv_id) != re.sub(r"v[0-9]+$", "", requested_id)
            or (re.search(r"v[0-9]+$", requested_id) and requested_id != arxiv_id)):
        raise ResearchError("ArXiv response identity/version mismatch")
    title    = (e.findtext("atom:title", "", ns) or "").replace("\n", " ").strip()
    abstract = (e.findtext("atom:summary", "", ns) or "").replace("\n", " ").strip()
    pub_str  = e.findtext("atom:published", "", ns) or ""
    authors_raw = [a.findtext("atom:name", "", ns)
                   for a in e.findall("atom:author", ns)]
    authors = [name.strip() for name in authors_raw if name and name.strip()]
    cats = [c.get("term", "") for c in e.findall("atom:category", ns)]
    doi_el = e.find("arxiv:doi", ns)

    return {
        "title":       title,
        "authors":     authors,
        "authors_complete": bool(authors) and len(authors) == len(authors_raw),
        "arxiv_id":    arxiv_id,
        "year":        pub_str[:4],
        "categories":  cats,
        "abstract":    abstract,
        "doi":         doi_el.text.strip() if doi_el is not None else "",
        "pdf_url":     f"https://arxiv.org/pdf/{arxiv_id}",
        "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}",
    }


def print_results(data: dict):
    capture_records(data, 'arxiv_download')
    results = data.get("results", [])
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        cats = ", ".join(r.get("categories", [])[:3]) if r.get("categories") else ""
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = display_authors(authors, r.get('authors_complete') is False)
        print(f"    作者     : {author_text}")
        print(f"    ArXiv ID : {r['arxiv_id']}  ({r['year']})")
        if cats:
            print(f"    分類     : {cats}")
        if r.get("doi"):
            print(f"    DOI      : {r['doi']}")
        if r.get("abstract"):
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要     : {snippet}")
        print(f"    🔓 PDF   : {r['pdf_url']}")
        print(f"    頁面     : {r['arxiv_url']}")
    print(f"\n{'='*70}")
    print(f"共找到 {data.get('total', len(results))} 筆（顯示 {len(results)} 筆）")


@checked_download
def download_pdf(arxiv_id: str, title: str, output_dir: Path,
                 use_scrapling: bool = False) -> bool:
    """下載 ArXiv PDF（完全免費，可選用 Scrapling curl_cffi 下載）。"""
    if not arxiv_id:
        print(f"  ⚠️  無 ArXiv ID，略過：{title[:50]}")
        return False

    arxiv_id = arxiv_identity(arxiv_id)
    if not re.search(r"v[0-9]+$", arxiv_id):
        resolved = get_by_arxiv_id(arxiv_id)
        if not resolved:
            return False
        arxiv_id = resolved["arxiv_id"]
        if not re.search(r"v[0-9]+$", arxiv_id):
            raise ResearchError("ArXiv latest lookup did not resolve a version")
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "arxiv:" + arxiv_id)

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
    print(f"  ⬇️  下載：{title[:60]}...")

    if use_scrapling:
        try:
            from curl_cffi import requests as cf_requests
            with cf_requests.Session(impersonate="chrome") as s:
                r = safe_session_get(s, pdf_url, timeout=60,
                          headers={"Referer": f"https://arxiv.org/abs/{arxiv_id}"})
                if r.status_code == 200 and (
                    "pdf" in r.headers.get("content-type", "").lower() or
                    r.content[:4] == b"%PDF"
                ):
                    save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="arxiv:" + arxiv_id)
                    print(f"  ✅ [Scrapling] 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
                    return True
        except ImportError:
            pass  # fallback to requests
        except RECOVERABLE_ERRORS as e:
            from research_common import RetryDeferred
            if isinstance(e, RetryDeferred):
                raise   # the server asked for a later retry; another transport would ignore it
            print(f"  ⚠️  [Scrapling] 傳輸失敗，改用標準下載：{safe_error(e)}")

    try:
        r = safe_get(pdf_url, timeout=60, allow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and (
            "pdf" in r.headers.get("Content-Type", "").lower() or
            r.content[:4] == b"%PDF"
        ):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="arxiv:" + arxiv_id)
            print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
            return True
        else:
            print(f"  ❌ HTTP {r.status_code}：{arxiv_id}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    return False


def save_json(results, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"arxiv_{safe}.json"
    data = results if isinstance(results, list) else [results]
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


def main():
    parser = argparse.ArgumentParser(
        description="ArXiv 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（XML API）    : python arxiv_download.py -q "deep learning"
  ArXiv XML API     : python arxiv_download.py -q "deep learning" --api
  Scrapling（獨立）  : python arxiv_download.py -q "deep learning" --scrapling

搜尋範例：
  關鍵字搜尋         : python arxiv_download.py -q "large language model" -n 10
  依分類搜尋         : python arxiv_download.py --category cs.LG -n 10
  分類+關鍵字        : python arxiv_download.py -q "LoRA" --category cs.CL
  篩選年份           : python arxiv_download.py -q "diffusion" --year 2024
  單篇下載           : python arxiv_download.py --arxiv-id 2106.09685 --download
  搜尋+下載          : python arxiv_download.py -q "transformer" -n 5 --download
  Scrapling 搜尋+下載: python arxiv_download.py -q "LoRA" --scrapling --download
        """
    )
    parser.add_argument("--query",     "-q", default=None,         help="搜尋關鍵字")
    parser.add_argument("--arxiv-id",        default=None,         help="直接查詢 ArXiv ID（如 2106.09685）")
    parser.add_argument("--category",  "-c", default=None,         help="ArXiv 分類（如 cs.LG / cs.CL）")
    parser.add_argument("--count",     "-n", type=positive_int, default=10, help="回傳筆數（預設 10）")
    parser.add_argument("--year",      "-y", type=int, default=None, help="篩選出版年份")
    parser.add_argument("--sort",            default="relevance",
                        choices=["relevance", "date"],             help="排序方式（預設 relevance）")
    parser.add_argument("--download",  "-d", action="store_true",  help="下載 PDF（完全免費）")
    parser.add_argument("--save",           action="store_true",   help="儲存結果為 JSON")
    parser.add_argument("--api",            action="store_true",   help="使用 ArXiv XML API 模式（無需 arxiv 套件）")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取 arxiv.org）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Count maximum: XML API 100; Scrapling 50. Scrapling search supports relevance sort only. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "arxiv_download")

    if args.arxiv_id:
        print(f"\n🔍 查詢 ArXiv ID：{args.arxiv_id}")
        result = get_by_arxiv_id(args.arxiv_id)
        if result:
            print_results({"total": 1, "results": [result]})
            if args.save:
                save_json(result, args.arxiv_id)
            if args.download:
                print()
                download_pdf(result["arxiv_id"], result["title"],
                             OUTPUT_DIR, use_scrapling=args.scrapling)
        elif args.download:
            record_unavailable(args.arxiv_id, reason="Article not found")
        return

    if not args.query and not args.category:
        parser.error("請指定 --query 或 --category（或兩者）")

    label = args.query or args.category

    if args.scrapling:
        print(f"\n🔍 [Scrapling 模式] 搜尋 ArXiv：「{label}」（{args.count} 筆）")
        data = search_scrapling(args.query or "", count=args.count,
                                category=args.category, year=args.year)
    elif args.api:
        print(f"\n🔍 [XML API 模式] 搜尋 ArXiv：「{label}」（{args.count} 筆）")
        data = search_arxiv_api(args.query or "", count=args.count, category=args.category, year=args.year, sort_by=args.sort)
    else:
        print(f"\n🔍 [XML API 模式] 搜尋 ArXiv：「{label}」（{args.count} 筆）")
        data = search_arxiv_lib(args.query or "", count=args.count,
                                category=args.category, year=args.year, sort_by=args.sort)

    print_results(data)

    if args.save:
        save_json(data["results"], label)

    if args.download and data["results"]:
        print(f"\n📥 開始下載 PDF（完全免費，儲存至 {OUTPUT_DIR}/）\n")
        success = 0
        for r in data["results"]:
            if download_pdf(r["arxiv_id"], r["title"],
                            OUTPUT_DIR, use_scrapling=args.scrapling):
                success += 1
            time.sleep(0.3)
        print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")


if __name__ == "__main__":
    run_cli(main)
