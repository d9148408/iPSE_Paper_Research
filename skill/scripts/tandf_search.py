"""
Taylor & Francis / CRC Press 論文搜尋與下載工具

查詢與下載模式（依設定選用）：
  1. CrossRef API   （預設；無需任何 Key；使用 CrossRef 公開 DOI 資料庫，
                      filter prefix:10.1080,prefix:10.1201 鎖定 T&F / CRC Press 出版品）
  2. T&F API        （在專用 .env 設定 TANDF_API_KEY 後自動啟用；
                      需申請 Taylor & Francis Data & Text Mining Key）
  3. Scrapling 模式 （加 --scrapling；使用 StealthyFetcher 直接爬取
                      Taylor & Francis Online 搜尋頁面，繞過 bot 防護）

使用方式：
    python tandf_search.py -q "structural analysis" -n 10
    python tandf_search.py -q "data science statistics" --download
    python tandf_search.py --doi 10.1080/01495739.2024.2441200 --download
    python tandf_search.py -q "civil engineering" --scrapling
    python tandf_search.py -q "machine learning" --scrapling --download

注意：PDF 下載存取依 OA 狀態或機構授權（OA 文章任何地點皆可）。
T&F Data & Text Mining API 申請：
    https://www.tandfonline.com/page/tandf-text-and-data-mining
"""

from research_cli import add_common_arguments, configure_common, capture_records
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
load_env()
TANDF_API_KEY  = os.environ.get("TANDF_API_KEY", "")
CROSSREF_URL   = "https://api.crossref.org/works"
TANDF_TDM_URL  = "https://api.tandfonline.com/v1/articles"
OUTPUT_DIR     = Path("tandf_papers")

HEADERS = {
    "User-Agent": "ipse-paper-research/2.0 (academic research)",
    "Accept":     "application/json",
}

# Taylor & Francis / CRC Press DOI prefixes
TANDF_PREFIXES = (
    "10.1080/",   # Taylor & Francis 主要期刊
    "10.1201/",   # CRC Press / Chapman & Hall
    "10.4324/",   # Routledge / Taylor & Francis 書籍
    "10.3109/",   # Informa Healthcare（前 T&F）
)

CROSSREF_FILTER = "prefix:10.1080,prefix:10.1201"


def is_tandf(doi: str) -> bool:
    return any(doi.startswith(p) for p in TANDF_PREFIXES)


# ── Mode 1: CrossRef API ──────────────────────────────────────────────────────

@validate_count
def search_crossref(query: str, count: int = 10, year: int = None) -> dict:
    """使用 CrossRef API 搜尋 Taylor & Francis 論文（免費，無需 Key）。"""
    params = {
        "query":  query,
        "filter": CROSSREF_FILTER,
        "rows":   min(count, 100),
        "select": ("DOI,title,author,container-title,published,abstract,"
                   "is-referenced-by-count,URL,link,license,type"),
        "sort":   "relevance",
        "mailto": os.environ.get("NCBI_EMAIL") or os.environ.get("UNPAYWALL_EMAIL") or "",
    }
    if year:
        params["filter"] += f",from-pub-date:{year},until-pub-date:{year}"

    try:
        r = safe_get(CROSSREF_URL, headers=HEADERS, params=params, timeout=30)
        r.raise_for_status()
        data = metadata_object(r.json())
    except requests.RequestException as exc:
        print(f"⚠️  CrossRef API 暫時無法回應：{exc}")
        raise ResearchError("tandf_search.py/search_crossref failed" + ": " + safe_error(exc)) from None
    except ValueError as exc:
        print(f"⚠️  CrossRef API 回傳無法解析的 JSON：{exc}")
        raise ResearchError("tandf_search.py/search_crossref failed" + ": " + safe_error(exc)) from None

    items = metadata_records(data, "message", "items")
    total = data.get("message", {}).get("total-results", 0)

    return {"total": total, "results": [_parse_crossref_item(item) for item in items]}


def _parse_crossref_item(item: dict) -> dict:
    """將 CrossRef API 回傳的單筆資料轉換為統一格式。"""
    authors_raw = item.get("author", [])
    authors = []
    for author in authors_raw[:5]:
        if not isinstance(author, dict):
            continue
        author_name = author.get("name") or " ".join(
            value.strip() for value in (author.get("given"), author.get("family"))
            if isinstance(value, str) and value.strip())
        if isinstance(author_name, str) and author_name.strip():
            authors.append(author_name.strip())

    pub      = item.get("published") or item.get("published-print") or {}
    date_pts = pub.get("date-parts", [[]])[0]
    pub_year = str(date_pts[0]) if date_pts else "N/A"

    title   = item.get("title", ["N/A"])[0] if item.get("title") else "N/A"
    journal = (item.get("container-title", ["N/A"])[0]
               if item.get("container-title") else "N/A")

    licenses = item.get("license", [])
    is_oa    = any("creativecommons" in (lic.get("URL", "")).lower()
                   for lic in licenses)

    links    = item.get("link", [])
    pdf_link = next(
        (lk.get("URL", "") for lk in links
         if lk.get("content-type", "") == "application/pdf"),
        ""
    )

    doi = item.get("DOI", "")
    return {
        "title":    title,
        "authors":  authors,
        "authors_complete": bool(authors) and len(authors) == len(authors_raw),
        "authors_truncated": len(authors_raw) > 5,
        "journal":  journal,
        "year":     pub_year,
        "doi":      doi,
        "cited_by": item.get("is-referenced-by-count", 0),
        "is_oa":    is_oa,
        "type":     item.get("type", "N/A"),
        "abstract": re.sub(r"<[^>]+>", "", item.get("abstract", "")).strip(),
        "pdf_link": pdf_link,
        "tandf_url": f"https://www.tandfonline.com/doi/full/{doi}" if doi else "",
    }


# ── Mode 2: T&F TDM API（設定 TANDF_API_KEY 後自動啟用）────────────────────

@validate_count
def search_tandf_api(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Taylor & Francis Data & Text Mining API（需在專用 .env 設定 TANDF_API_KEY）。
    TDM 請求附帶 API Key；全文存取仍取決於文章授權與服務端權限。
    目前 T&F TDM API 以 CrossRef 搜尋為底，下載時使用 API Key 鑑權。
    """
    data = search_crossref(query, count=count, year=year)
    # 標記為 TDM 模式，下載時帶 API Key header
    for r in data["results"]:
        r["tdm_mode"] = True
    return data


@checked_download
def download_pdf_tdm(doi: str, title: str, output_dir: Path) -> bool:
    """
    使用 T&F TDM API Key 下載 PDF 全文。
    """
    if not TANDF_API_KEY:
        return False
    if not doi:
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())
    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    # T&F TDM PDF endpoint
    candidates = [
        f"https://api.tandfonline.com/v1/articles/{doi}/full-text/pdf",
        f"https://www.tandfonline.com/doi/pdf/{doi}",
    ]
    headers = {
        "Authorization": f"Bearer {TANDF_API_KEY}",
        "Accept": "application/pdf",
    }

    print(f"  ⬇️  [TDM API] 下載：{title[:60]}...")
    for url in candidates:
        try:
            r = safe_get(url, headers=headers, timeout=60, allow_redirects=True)
            if r.status_code == 200 and r.content[:4] == b"%PDF":
                save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
                print(f"  ✅ [TDM] 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
                return True
            elif r.status_code == 403:
                print(f"  🔒 [TDM] 403：存取遭拒；無法僅由此判定 API Key 狀態或文章權限")
                break
            elif r.status_code == 404:
                print(f"  ⚠️  [TDM] 404：端點不支援此 DOI（嘗試下一個）")
        except RECOVERABLE_ERRORS as e:
            print(f"  ⚠️  [TDM] 錯誤：{safe_error(e)}")
    return False


# ── Mode 3: Scrapling（完全獨立，直接爬取 Taylor & Francis Online）──────────

@validate_count
def search_scrapling(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 Taylor & Francis Online 搜尋頁面。
    完全獨立運作，無需任何 API Key。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("tandf_search.py/search_scrapling failed") from None

    params = {"query": query, "searchBy": "all"}
    if year:
        params["dateFrom"] = f"{year}/01/01"
        params["dateTo"]   = f"{year}/12/31"
    url = "https://www.tandfonline.com/action/doSearch?" + urllib.parse.urlencode(params)

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=35000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ [Scrapling] 爬取失敗：{safe_error(e)}")
        raise ResearchError("tandf_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    # T&F 搜尋結果 selectors（多層 fallback）
    items = (
        page.css("article.search__result-item") or
        page.css("div.articleEntry") or
        page.css("li.search-result") or
        page.css(".resultEntry")
    )

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果（T&F 可能更新了 HTML 結構）")
        print(f"  ℹ️  頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題 & DOI（從 href 擷取）
        title_el = (
            item.css("h3.art_title a") or
            item.css("h2.art_title a") or
            item.css(".hlFld-Title a") or
            item.css("a[href*='/doi/full/']") or
            item.css("a[href*='/doi/abs/']")
        )
        title = selector_text(title_el, "").strip() if title_el else "N/A"
        doi   = ""
        if title_el and hasattr(title_el[0], "attrib"):
            href = title_el[0].attrib.get("href", "")
            m    = re.search(r"/doi/(?:full|abs|pdf)?/?(10\.\d{4,9}/[^\s?#\"]+)", href)
            doi  = m.group(1) if m else ""

        # 作者
        authors_el = (
            item.css("div.author-data span.NLM_string-name") or
            item.css("span.NLM_string-name") or
            item.css(".author-list span") or
            item.css(".contrib-author")
        )
        if authors_el:
            raw_authors = [selector_text(a, "").strip()
                           for a in list(authors_el)[:5]]
            authors = [a for a in raw_authors if a]
        else:
            authors_txt = item.css(".hlFld-ContribAuthor") or item.css(".author")
            authors = selector_text(authors_txt, "").strip() if authors_txt else "N/A"

        # 期刊
        journal_el = (
            item.css("span.search-source-title a") or
            item.css(".search-source-title") or
            item.css("a[href*='/loi/']")
        )
        journal = selector_text(journal_el, "").strip() if journal_el else "N/A"

        # 年份
        pub_year = "N/A"
        date_el  = (
            item.css("span.search-date") or
            item.css(".pub-date") or
            item.css("span.ArticleYear")
        )
        if date_el:
            m = re.search(r"(20\d{2}|19\d{2})", selector_text(date_el, "").strip())
            if m:
                pub_year = m.group(1)

        # Open Access
        is_oa = bool(
            item.css(".open-access") or
            item.css("[class*='open-access']") or
            item.css(".icn-OpenAccess")
        )

        # 摘要
        abs_el   = item.css(".abstract p") or item.css(".hlFld-Abstract")
        abstract = selector_text(abs_el, "").strip() if abs_el else ""

        results.append({
            "title":    title,
            "authors":  authors,
            "authors_complete": bool(authors) and (len(authors) == len(authors_el) if isinstance(authors, list) else True),
            "authors_truncated": len(authors_el) > 5,
            "journal":  journal,
            "year":     pub_year,
            "doi":      doi,
            "cited_by": 0,
            "is_oa":    is_oa,
            "type":     "journal-article",
            "abstract": abstract,
            "pdf_link": f"https://www.tandfonline.com/doi/pdf/{doi}" if doi else "",
            "tandf_url": f"https://www.tandfonline.com/doi/full/{doi}" if doi else "",
        })

    # 總筆數
    total = len(results)
    total_el = (
        page.css("span.result-count") or
        page.css(".search-results-count strong") or
        page.css("[class*='resultCount']")
    )
    if total_el:
        raw = re.sub(r"[,，]", "", selector_text(total_el, "").strip())
        m   = re.search(r"\d+", raw)
        if m:
            total = int(m.group())

    print(f"  ✅ [Scrapling] 找到 {total} 筆，解析 {len(results)} 筆")
    return {"total": total, "results": results}


@checked_download
def download_pdf_scrapling(doi: str, title: str, is_oa: bool,
                            output_dir: Path, pdf_link: str = "") -> bool:
    """
    使用 Scrapling（curl_cffi）以 Chrome TLS 指紋下載 T&F PDF。
    OA 文章：任何 IP 皆可；非 OA：需相應機構授權或 TDM API Key。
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
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())
    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    oa_tag      = "🔓 OA" if is_oa else "🔒 需相應授權"
    article_url = f"https://www.tandfonline.com/doi/full/{doi}"
    candidates  = [
        ("T&F PDF",        f"https://www.tandfonline.com/doi/pdf/{doi}"),
        ("T&F PDF+direct", f"https://www.tandfonline.com/doi/pdf/{doi}?download=true"),
        ("T&F epdf",       f"https://www.tandfonline.com/doi/epdf/{doi}"),
    ]

    print(f"  ⬇️  [Scrapling] 下載 {oa_tag}：{title[:60]}...")

    if pdf_link:
        candidates.insert(0, ("CrossRef 直連", pdf_link))

    with cf_requests.Session(impersonate="chrome") as session:
        # 暖機：訪問文章頁建立合法 session
        try:
            warmup = safe_session_get(session, article_url, timeout=15, headers={
                "Accept":  "text/html,application/xhtml+xml",
                "Referer": "https://www.tandfonline.com/",
            })
            warmup.close()
            time.sleep(0.5)
        except RECOVERABLE_ERRORS:
            pass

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
                    print(f"  🔒 [Scrapling] {source} 403（需相應機構授權 或 TDM API Key）")
                    continue
                elif r.status_code in (401, 402):
                    print(f"  🔒 [Scrapling] {source} {r.status_code}（需授權）")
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
    r = safe_get(f"{CROSSREF_URL}/{doi}", headers=HEADERS, timeout=15)
    if r.status_code == 404:
        print(f"❌ DOI 不存在：{doi}")
        return None
    r.raise_for_status()
    item = metadata_object(r.json(), "message")
    require_doi(doi, item.get("DOI"))
    result = _parse_crossref_item(item)
    result.update(requested_id=doi, resolved_id=result["doi"])
    return result


# ── 共用：輔助函式 ────────────────────────────────────────────────────────────

def _safe_filename(title: str, max_len: int = 80) -> str:
    return "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:max_len]


def print_results(data: dict):
    capture_records(data, 'tandf_search')
    results = data["results"]
    if not results:
        print("⚠️  查無結果。")
        return
    print(f"\n{'='*70}\n")
    for i, r in enumerate(results, 1):
        oa_tag = "🔓 Open Access" if r["is_oa"] else "🔒"
        print(f" {i}. {r['title']}")
        authors = r['authors']
        author_text = ', '.join(authors) if isinstance(authors, list) else authors
        author_text = (author_text or 'N/A') + (' et al.' if r.get('authors_truncated') else '')
        print(f"    👤 {author_text}")
        print(f"    📰 {r['journal']}  {r['year']}  {oa_tag}")
        print(f"    🔗 DOI: {r['doi']}")
        if r.get("cited_by"):
            print(f"    📊 被引用：{r['cited_by']} 次")
        if r.get("abstract"):
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    📄 {snippet}")
        print(f"    🌐 {r['tandf_url']}")
        if r.get("pdf_link"):
            print(f"    📥 {r['pdf_link']}")
        print()
    print(f"{'='*70}")
    print(f"✅ 共 {data['total']} 筆（顯示 {len(results)} 筆）")


@checked_download
def download_pdf(doi: str, title: str, is_oa: bool,
                 pdf_link: str, output_dir: Path) -> bool:
    """使用一般 requests 下載 PDF（CrossRef 模式）。"""
    if not doi:
        print(f"  ⚠️  無 DOI，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())
    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    candidates = []
    if pdf_link:
        candidates.append(("CrossRef 直連", pdf_link))
    candidates += [
        ("T&F PDF",        f"https://www.tandfonline.com/doi/pdf/{doi}"),
        ("T&F PDF+direct", f"https://www.tandfonline.com/doi/pdf/{doi}?download=true"),
        ("T&F epdf",       f"https://www.tandfonline.com/doi/epdf/{doi}"),
    ]

    print(f"  ⬇️  下載：{title[:60]}...  {'🔓 OA' if is_oa else '🔒 需相應授權'}")
    for source, url in candidates:
        r = None
        try:
            r = safe_get(url, timeout=60, allow_redirects=True, headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                "Referer":    "https://www.tandfonline.com/",
                "Accept":     "application/pdf,*/*;q=0.9",
            })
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
    fp   = OUTPUT_DIR / f"tandf_{safe}.json"
    data = results if isinstance(results, list) else [results]
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


# ── 主程式 ────────────────────────────────────────────────────────────────────

@checked_download
def download_article(paper: dict, output_dir: Path, use_scrapling: bool = False) -> bool:
    """One article boundary across TDM, direct and shared OA fallback attempts."""
    if use_scrapling:
        return download_pdf_scrapling(paper.get('doi', ''), paper.get('title', 'paper'), paper.get('is_oa', False), output_dir, pdf_link=paper.get('pdf_link', ''))
    if TANDF_API_KEY and download_pdf_tdm(paper.get('doi', ''), paper.get('title', 'paper'), output_dir):
        return True
    return download_pdf(paper.get('doi', ''), paper.get('title', 'paper'), paper.get('is_oa', False), paper.get('pdf_link', ''), output_dir)


def main():
    parser = argparse.ArgumentParser(
        description="Taylor & Francis / CRC Press 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（CrossRef）   : python tandf_search.py -q "data science"
  TDM API            : 在指定 .env 設定 TANDF_API_KEY（不使用環境變數覆寫）
  Scrapling（獨立）  : python tandf_search.py -q "data science" --scrapling

搜尋範例：
  基本搜尋           : python tandf_search.py -q "structural analysis"
  篩選年份           : python tandf_search.py -q "machine learning" --year 2023
  指定筆數           : python tandf_search.py -q "data science" -n 20
  DOI 單篇查詢       : python tandf_search.py --doi 10.1080/01495739.2024.2441200
  搜尋並下載 PDF     : python tandf_search.py -q "neural network" -n 10 --download
  Scrapling 搜尋+下載: python tandf_search.py -q "civil engineering" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,          help="搜尋關鍵字")
    parser.add_argument("--doi",            default=None,          help="直接查詢單篇 DOI")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,  help="回傳筆數（預設 10）")
    parser.add_argument("--year",     "-y", type=int, default=None, help="篩選出版年份")
    parser.add_argument("--download", "-d", action="store_true",   help="下載 PDF（需相應授權 或 TDM Key）")
    parser.add_argument("--save",          action="store_true",    help="儲存結果為 JSON")
    parser.add_argument("--scrapling",     action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 爬取 T&F Online，無需 API Key）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 100. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "tandf_search")

    if TANDF_API_KEY and not args.scrapling:
        mode_label = "TDM API"
    elif args.scrapling:
        mode_label = "Scrapling"
    else:
        mode_label = "CrossRef"

    if args.doi:
        print(f"\n🔍 [{mode_label} 模式] 查詢 DOI：{args.doi}")
        result = get_by_doi(args.doi)
        if result:
            print_results({"total": 1, "results": [result]})
            if args.save:
                save_json(result, args.doi)
            if args.download:
                print()
                download_article(result, OUTPUT_DIR, use_scrapling=args.scrapling)
        elif args.download:
            record_unavailable(args.doi, reason="Article not found")

    elif args.query:
        print(f"\n🔍 [{mode_label} 模式] 搜尋 Taylor & Francis：「{args.query}」（{args.count} 筆）")

        if args.scrapling:
            data = search_scrapling(args.query, count=args.count, year=args.year)
        elif TANDF_API_KEY:
            data = search_tandf_api(args.query, count=args.count, year=args.year)
        else:
            data = search_crossref(args.query, count=args.count, year=args.year)

        print_results(data)

        if args.save:
            save_json(data["results"], args.query)

        if args.download and data["results"]:
            mode_str = "Scrapling（curl_cffi）" if args.scrapling else \
                       ("TDM API" if TANDF_API_KEY else "一般（requests）")
            print(f"\n📥 開始下載 PDF（模式：{mode_str}，儲存至 {OUTPUT_DIR}/）\n")
            success = 0
            for r in data["results"]:
                ok = download_article(r, OUTPUT_DIR, use_scrapling=args.scrapling)
                if ok:
                    success += 1
                time.sleep(0.5)
            print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")

    else:
        parser.error("請指定 --query 或 --doi")


if __name__ == "__main__":
    run_cli(main)
