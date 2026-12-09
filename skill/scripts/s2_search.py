"""
Semantic Scholar (S2) 論文搜尋與下載工具

執行模式（兩種，完全獨立）：
  1. S2 官方 API   （預設；可選 API Key 或明確 --anonymous）
  2. Scrapling 模式（加 --scrapling；使用 StealthyFetcher 直接爬取 semanticscholar.org）

- 跨領域學術論文 metadata、摘要與引用數
- 可選匿名與其他來源備援；匿名共享額度仍可能受限流

使用方式：
    python s2_search.py --query "transformer attention" --count 10
    python s2_search.py --query "federated learning" --count 5 --download
    python s2_search.py --doi 10.1016/j.neucom.2021.03.090    # 單篇查詢
    python s2_search.py --query "LoRA" --sort citations        # 依引用數排序
    python s2_search.py --query "diffusion model" --year 2023  # 篩選年份
    python s2_search.py --query "LLM" --scrapling              # Scrapling 模式

申請 API Key 與官方配額說明：
    https://www.semanticscholar.org/product/api#api-key
"""

from research_cli import add_common_arguments, configure_common, capture_records, STATE
from s2_access import S2Access
from s2_fallback import add_arguments, validate_fallback, run_fallback
from research_records import display_authors
from research_common import service_error_types
ACCESS = S2Access()
from research_common import (selector_text, metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli, doi_path)
from research_common import page_error_types, DEFERRED_RETRIES
from s2_fallback import failure_record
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
S2_API_KEY   = os.environ.get("S2_API_KEY", "")  # 可選；匿名模式不改寫此值
S2_SEARCH    = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"  # Bulk endpoint; availability depends on authentication and rate limits
S2_PAPER     = "https://api.semanticscholar.org/graph/v1/paper/{paper_id}"
S2_RECOMMEND = "https://api.semanticscholar.org/recommendations/v1/papers"
OUTPUT_DIR   = Path("s2_papers")

FIELDS = (
    "title,authors,year,abstract,citationCount,influentialCitationCount,"
    "openAccessPdf,externalIds,venue,publicationTypes,journal,"
    "isOpenAccess,fieldsOfStudy"
)
# 注意：bulk 端點不支援 tldr 欄位

def _headers() -> dict:
    h = {"User-Agent": "ipse-paper-research/2.0 (academic research)"}
    if S2_API_KEY:
        h["x-api-key"] = S2_API_KEY
    return h


def _get_with_retry(url: str, params: dict = None, retries=None) -> dict:
    return ACCESS.get(url, params, S2_API_KEY, attempts=retries)


def _parse_paper(p: dict) -> dict:
    metadata_object(p)
    if not p.get("paperId") or not p.get("title"):
        raise ResearchError("S2 article metadata lacks paperId or title")
    """將 S2 API 回傳的 paper 物件轉為標準格式。"""
    # S2 sends null for fields it lacks; read each one by its expected type.
    def typed(value, kind, default):
        # bool is an int subclass; a count must not be True or False.
        if isinstance(value, bool) != (kind is bool):
            return default
        return value if isinstance(value, kind) else default

    def text(value):
        return value.strip() if isinstance(value, str) else ""

    authors = typed(p.get("authors"), list, [])
    author_names = [a["name"].strip() for a in authors
                        if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()]

    ext_ids  = typed(p.get("externalIds"), dict, {})
    arxiv_id = text(ext_ids.get("ArXiv"))
    doi      = text(ext_ids.get("DOI"))

    oa_pdf = typed(p.get("openAccessPdf"), dict, {})
    pdf_url = text(oa_pdf.get("url"))
    # 若無 OA PDF 但有 ArXiv ID，補上 ArXiv PDF
    if arxiv_id and (not pdf_url or "doi.org/" in pdf_url):
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"

    tldr = typed(p.get("tldr"), dict, {})
    journal = typed(p.get("journal"), dict, {})
    year = p.get("year")

    return {
        "paper_id":    p.get("paperId", ""),
        "title":       p.get("title", "N/A"),
        "authors":     author_names,
        "authors_complete": bool(author_names) and len(author_names) == len(authors),
        "year":        year if isinstance(year, (int, str)) and not isinstance(year, bool) and year != "" else "N/A",
        "venue":       text(p.get("venue")) or text(journal.get("name")) or "N/A",
        "doi":         doi,
        "arxiv_id":    arxiv_id,
        "citations":   typed(p.get("citationCount"), int, 0),
        "influential": typed(p.get("influentialCitationCount"), int, 0),
        "is_oa":       typed(p.get("isOpenAccess"), bool, False),
        "fields":      [f for f in typed(p.get("fieldsOfStudy"), list, []) if isinstance(f, str)],
        "abstract":    text(p.get("abstract")),
        "tldr":        text(tldr.get("text")),
        "pdf_url":     pdf_url,
        "s2_url":      f"https://www.semanticscholar.org/paper/{p.get('paperId', '')}",
        "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
    }



@validate_count
def search_papers(query: str, count: int = 10, year: str = None,
                  fields_of_study: str = None, sort: str = "relevance") -> dict:
    if count < 1 or sort not in {"relevance", "citations"}:
        raise ValueError("count must be positive and sort must be relevance or citations")
    params = {"query": query, "fields": FIELDS}
    if year:
        params["year"] = year
    if fields_of_study:
        params["fieldsOfStudy"] = fields_of_study
    relevance = sort == "relevance"
    if relevance and count > 1000:
        raise ValueError("Relevance search supports at most 1000 results; use citations for bulk retrieval")
    endpoint = S2_SEARCH.removesuffix("/bulk") if relevance else S2_SEARCH
    if relevance:
        params.update(limit=min(count, 100), offset=0)
    else:
        params["sort"] = "citationCount:desc"
    papers, seen_tokens, total, failure = [], set(), 0, None
    try:
        while len(papers) < count:
            data = _get_with_retry(endpoint, params)
            total = data.get("total", total)
            batch = metadata_records(data, "data")
            # A bulk page holds up to 1000 rows; parse only the ones requested.
            papers.extend(_parse_paper(p) for p in batch[:count - len(papers)])
            if not batch or len(papers) >= count:
                break
            if relevance:
                if "next" not in data:
                    break
                next_offset = data["next"]
                if next_offset <= params["offset"]:
                    raise ResearchError("S2 returned a non-advancing pagination offset")
                params.update(offset=next_offset, limit=min(100, count-len(papers)))
            else:
                token = data.get("token")
                if not token:
                    break
                if token in seen_tokens:
                    raise ResearchError("S2 returned a repeated pagination token")
                seen_tokens.add(token)
                params["token"] = token
            time.sleep(1)
    except page_error_types() as error:
        if not papers:
            raise
        failure = error
    result = {"total": total, "results": papers[:count], "sort": sort}
    if failure:
        result["incomplete"] = (f"S2 在取得 {len(result['results'])} 筆後失敗，結果不完整："
                                + safe_error(failure))
        result["failure"] = failure
        print("  ⚠️  " + result["incomplete"])
    return result


def get_paper_by_doi(doi: str) -> dict:
    """透過 DOI 查詢單篇論文詳情。"""
    url  = S2_PAPER.format(paper_id=f"DOI:{doi_path(doi)}")
    data = _get_with_retry(url, {"fields": FIELDS})
    require_doi(doi, (data.get("externalIds") or {}).get("DOI"))
    result = _parse_paper(data)
    result.update(requested_id=doi, resolved_id=result["doi"])
    return result


def get_paper_by_id(paper_id: str) -> dict:
    """透過 S2 Paper ID 或 ArXiv ID 查詢單篇論文。"""
    if paper_id.startswith("10.") or paper_id.casefold().startswith("doi:"):
        return get_paper_by_doi(paper_id[4:] if paper_id.casefold().startswith("doi:") else paper_id)
    elif len(paper_id) < 20 and "." in paper_id:
        paper_id = f"ARXIV:{paper_id}"
    url  = S2_PAPER.format(paper_id=paper_id)
    data = _get_with_retry(url, {"fields": FIELDS})
    return _parse_paper(data)


def print_results(data: dict):
    """格式化輸出。"""
    capture_records(data, 's2_search')
    # 單筆論文（DOI 查詢）vs 搜尋結果清單
    if "results" in data:
        results = data["results"]
        total   = data.get("total", len(results))
    elif "paper_id" in data:
        results = [data]
        total   = 1
    else:
        results = []
        total   = 0
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        oa_tag  = "🔓 OA" if r["is_oa"] else "🔒"
        inf_tag = f"🔥 影響引用 {r['influential']}" if r["influential"] > 0 else ""
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = display_authors(authors) or 'N/A'
        print(f"    作者    : {author_text}")
        print(f"    來源    : {r['venue']}  ({r['year']})")
        print(f"    DOI     : {r['doi']}")
        print(f"    ArXiv   : {r['arxiv_id']}")
        print(f"    引用數  : {r['citations']}  {oa_tag}  {inf_tag}")
        if r["fields"]:
            print(f"    領域    : {', '.join(r['fields'])}")
        if r["tldr"]:
            print(f"    TL;DR   : {r['tldr']}")
        elif r["abstract"]:
            snippet = r["abstract"][:180] + ("..." if len(r["abstract"]) > 180 else "")
            print(f"    摘要    : {snippet}")
        if r["pdf_url"]:
            print(f"    PDF     : {r['pdf_url']}")
        print(f"    S2 頁面 : {r['s2_url']}")
    print(f"\n{'='*70}")
    print(f"共 {total} 筆（顯示 {len(results)} 筆）")


@checked_download
def download_pdf(pdf_url: str, title: str, output_dir: Path, doi: str = "") -> bool:
    """下載 PDF（OA 版或 ArXiv 版）。"""
    if not pdf_url:
        print(f"  ⚠️  無可用 PDF：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    identity = "doi:" + normalize_doi(doi) if doi else pdf_url
    filepath = pdf_path(output_dir, title, identity)

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    print(f"  ⬇️  下載：{title[:60]}...")
    try:
        r = safe_get(pdf_url, timeout=60, allow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and (
            "pdf" in r.headers.get("Content-Type", "").lower()
            or r.content[:4] == b"%PDF"
        ):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity=identity)
            print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
            return True
        else:
            print(f"  ❌ HTTP {r.status_code} / Content-Type: {r.headers.get('Content-Type','')}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    return False


@validate_count
def search_scrapling(query: str, count: int = 10, year: str = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 Semantic Scholar 搜尋結果。
    搜尋頁無需 API Key；仍可能受到網站限流或驗證頁限制。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("s2_search.py/search_scrapling failed") from None

    params = urllib.parse.urlencode({"q": query, "sort": "relevance"})
    if year:
        params += f"&year={year}"
    url = f"https://www.semanticscholar.org/search?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("s2_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    items = (
        page.css('[data-test-id="paper-row"]') or
        page.css('.cl-paper-row') or
        page.css('[class*="paper-row"]')
    )

    # S2 是 React SPA，嘗試從 __NEXT_DATA__ 取得 JSON 資料（更可靠）
    results = _parse_s2_next_data(page, count)
    if results:
        print(f"  ✅ [Scrapling] 從 __NEXT_DATA__ 解析 {len(results)} 筆")
        return {"total": len(results), "results": results}

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果（S2 SPA 可能需要更長等待時間）")
        print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題
        title_el = (
            item.css('a.cl-paper-title') or
            item.css('[data-test-id="title-link"]') or
            item.css('h2 a')
        )
        title = selector_text(title_el, "").strip() if title_el else "N/A"

        # S2 Paper ID / URL
        paper_id = ""
        s2_url   = ""
        if title_el:
            href = title_el[0].attrib.get("href", "") if hasattr(title_el[0], "attrib") else ""
            m = re.search(r'/paper/([^/]+)/(\w+)', href)
            if m:
                paper_id = m.group(2)
                s2_url   = f"https://www.semanticscholar.org{href}"

        # 作者
        authors_el = item.css('[data-test-id="author-list"] a') or item.css('.cl-paper-authors a')
        authors = [selector_text(a, "").strip() for a in authors_el
                   if selector_text(a, "").strip()]

        # 年份 / 期刊
        meta_el  = item.css('[data-test-id="paper-year"]') or item.css('.cl-paper-year')
        pub_year = selector_text(meta_el, "").strip() if meta_el else "N/A"

        # 引用數
        cite_el  = item.css('[data-test-id="citation-count"]') or item.css('[class*="citation"]')
        citations = 0
        if cite_el:
            m = re.search(r'\d+', selector_text(cite_el, ""))
            citations = int(m.group()) if m else 0

        # 摘要
        abs_el   = item.css('.cl-paper-abstract') or item.css('[class*="abstract"]')
        abstract = selector_text(abs_el, "").strip() if abs_el else ""

        results.append({
            "paper_id":    paper_id,
            "title":       title,
            "authors":     authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_el),
            "year":        pub_year,
            "venue":       "N/A",
            "doi":         "",
            "arxiv_id":    "",
            "citations":   citations,
            "influential": 0,
            "is_oa":       False,
            "fields":      [],
            "abstract":    abstract,
            "tldr":        "",
            "pdf_url":     "",
            "s2_url":      s2_url,
            "arxiv_url":   "",
        })

    print(f"  ✅ [Scrapling] 找到 {len(results)} 筆（HTML 解析）")
    return {"total": len(results), "results": results}


@validate_count
def _parse_s2_next_data(page, count: int) -> list:
    """嘗試從 S2 SPA 的 __NEXT_DATA__ 或嵌入 JSON 取得結果（更可靠）。"""
    try:
        scripts = page.css('script#__NEXT_DATA__') or page.css('script[id="__NEXT_DATA__"]')
        for script in list(scripts):
            text = script.css('::text').get("") or ""
            if not text:
                continue
            data = json.loads(text)
            # 遞迴搜尋 "results" 陣列
            papers = _find_paper_list(data)
            if papers:
                results = []
                for p in papers[:count]:
                    arxiv_id = (p.get("externalIds") or {}).get("ArXiv", "")
                    doi      = (p.get("externalIds") or {}).get("DOI", "")
                    oa_pdf   = (p.get("openAccessPdf") or {})
                    pdf_url  = oa_pdf.get("url", "")
                    if arxiv_id and (not pdf_url or "doi.org/" in pdf_url):
                        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
                    authors  = p.get("authors", [])
                    author_str = [a["name"].strip() for a in authors
                        if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()]
                    tldr = (p.get("tldr") or {})
                    results.append({
                        "paper_id":    p.get("paperId", ""),
                        "title":       p.get("title", "N/A"),
                        "authors":     author_str,
                        "authors_complete": bool(author_str) and len(author_str) == len(authors),
                        "year":        str(p.get("year", "N/A")),
                        "venue":       p.get("venue", "N/A") or "",
                        "doi":         doi,
                        "arxiv_id":    arxiv_id,
                        "citations":   p.get("citationCount", 0),
                        "influential": p.get("influentialCitationCount", 0),
                        "is_oa":       p.get("isOpenAccess", False),
                        "fields":      p.get("fieldsOfStudy") or [],
                        "abstract":    p.get("abstract", ""),
                        "tldr":        tldr.get("text", ""),
                        "pdf_url":     pdf_url,
                        "s2_url":      f"https://www.semanticscholar.org/paper/{p.get('paperId','')}",
                        "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
                    })
                return results
    except (ValueError, ResearchError):
        pass
    return []


def _find_paper_list(obj, depth: int = 0) -> list:
    """遞迴在 JSON 物件中找 paper 陣列。"""
    if depth > 8:
        return []
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "paperId" in obj[0]:
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            result = _find_paper_list(v, depth + 1)
            if result:
                return result
    return []


def save_json(results, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"s2_{safe}.json"
    data = results if isinstance(results, list) else [results]
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


def main():
    parser = argparse.ArgumentParser(
        description="Semantic Scholar 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（S2 API）    : python s2_search.py -q "deep learning"
  Scrapling（獨立） : python s2_search.py -q "deep learning" --scrapling

使用範例：
  基本搜尋          : python s2_search.py -q "deep learning"
  依引用排序        : python s2_search.py -q "transformer" --sort citations
  篩選年份          : python s2_search.py -q "LLM" --year 2023-2025
  篩選領域          : python s2_search.py -q "neural network" --field "Computer Science"
  單篇查詢          : python s2_search.py --doi 10.1016/j.neucom.2021.03.090
  下載 PDF          : python s2_search.py -q "LoRA" -n 5 --download
  Scrapling 模式    : python s2_search.py -q "LLM" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,             help="搜尋關鍵字")
    parser.add_argument("--doi",            default=None,             help="直接查詢單篇 DOI")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,     help="回傳筆數（預設 10）")
    parser.add_argument("--year",           default=None,             help="年份篩選（如 2023 或 2020-2023）")
    parser.add_argument("--field",          default=None,             help="研究領域（如 'Computer Science'）")
    parser.add_argument("--sort",           default="relevance",
                        choices=["relevance", "citations"],           help="排序方式（預設 relevance）")
    parser.add_argument("--download", "-d", action="store_true",      help="下載可用 PDF")
    parser.add_argument("--save",           action="store_true",      help="儲存結果為 JSON")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取，無需 API Key）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Relevance API count maximum: 1000. Scrapling rejects --field, citation sort and single-article mode. '
    add_common_arguments(parser)
    add_arguments(parser)
    parser.add_argument('--not-before', help=argparse.SUPPRESS)
    parser.add_argument('--fallback-cooldowns', help=argparse.SUPPRESS)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "s2_search")

    validate_fallback(parser, args.fallback_sources, bool(args.doi), args.field, args.sort, args.year)
    if args.scrapling and (args.anonymous or args.fallback_sources or args.max_attempts != 3 or args.retry_budget != 45):
        parser.error('S2 authentication/retry/fallback options apply to API mode only')
    if not (args.query or args.doi):
        parser.error('Choose --query or --doi')
    ACCESS.configure(args.anonymous, args.max_attempts, args.retry_budget, args.not_before)
    if not args.scrapling:
        STATE['provider_evidence'] = {'requested_source': 's2', 'fallback_used': False,
            'effective_sources': [], 's2': {'status': 'pending', 'requests': ACCESS.events}}
    try:
        if args.doi:
            print(f'Lookup S2 DOI: {args.doi}')
            data = get_paper_by_doi(args.doi)
        elif args.scrapling:
            data = search_scrapling(args.query, count=args.count, year=args.year)
        else:
            print(f'S2 search: {args.query} ({args.sort})')
            data = search_papers(args.query, count=args.count, year=args.year,
                                 fields_of_study=args.field, sort=args.sort)
    except service_error_types() as error:
        if args.scrapling:
            raise
        run_fallback(args, error)
        return
    failure = data.pop('failure', None)
    if not args.scrapling:
        STATE['provider_evidence']['s2']['status'] = 'incomplete' if failure else 'ok'
        STATE['provider_evidence']['effective_sources'] = ['s2_search']
    if args.doi:
        print_results(data)
        if args.save:
            save_json(data, args.doi)
        if args.download:
            download_pdf(data['pdf_url'], data['title'], OUTPUT_DIR, doi=data.get('doi', ''))
        return

    print_results(data)

    if args.save:
        save_json(data["results"], args.query)

    if args.download:
        has_pdf = [r for r in data["results"] if r.get("pdf_url")]
        no_pdf  = [r for r in data["results"] if not r.get("pdf_url")]
        print(f"\n📥 開始下載 PDF（有連結：{len(has_pdf)} 篇 | 無連結：{len(no_pdf)} 篇）")
        print(f"   儲存至：{OUTPUT_DIR}/\n")
        success = 0
        for r in has_pdf + no_pdf:
            if download_pdf(r["pdf_url"], r["title"], OUTPUT_DIR, doi=r.get("doi", "")):
                success += 1
            time.sleep(0.5)
        if no_pdf:
            print(f"\n⚠️  以下 {len(no_pdf)} 篇的原始 metadata 無 PDF URL，已嘗試 OA 備援：")
            for r in no_pdf:
                print(f"   - {r['title'][:60]} | DOI: {r.get('doi','')}")
        print(f"\n✅ 下載完成：{success}/{len(has_pdf) + len(no_pdf)} 篇")

    if failure:
        # S2's rows are saved and downloaded above; never record them as complete.
        evidence = STATE['provider_evidence']
        evidence['s2'].update(incomplete=data['incomplete'], error=failure_record(failure),
                              deferred_retries=list(DEFERRED_RETRIES))
        if not args.fallback_sources:
            raise ResearchError(data['incomplete'])
        try:
            run_fallback(args, failure, partial=True)
        finally:
            evidence['effective_sources'] = sorted({*evidence.get('effective_sources', []), 's2_search'})


if __name__ == "__main__":
    run_cli(main)
