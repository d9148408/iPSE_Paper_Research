"""
CORE 論文搜尋與下載工具

CORE（COnnecting REpositories）聚合研究機構與存放庫的學術資料，
搜尋紀錄可能提供全文候選，但不代表每筆都含可下載或可再利用的全文。

執行模式（三種，完全獨立）：
  1. CORE API（預設）  （在指定 .env 設定 CORE_API_KEY；
                         配額與存取權限依目前帳戶方案及伺服器回應；
                         申請：https://core.ac.uk/services/api）
  2. CORE API（無 Key）（匿名存取是否開放及其配額依伺服器政策）
  3. Scrapling 模式    （加 --scrapling；使用 StealthyFetcher 直接爬取 CORE 搜尋頁面，
                         完全不消耗 API Token）

API 使用要點（依官方文件 v3）：
  - Search：GET /v3/search/works?q=...&limit=...&offset=...
  - 各端點配額及速率限制以官方目前方案與回應標頭為準
  - PDF 下載：優先 downloadUrl；備用 GET /v3/outputs/{id}/download（消耗 tokens）
  - 使用官方 API 提供的全文候選連結，遵循來源的存取政策

注意：
  - CORE metadata 不代表每篇都有可下載 PDF；授權狀態需逐篇核對。
  - downloadUrl 欄位提供直接 PDF 連結（常為 ArXiv abs URL，腳本自動轉換）。

使用方式：
    python core_search.py -q "large language model" -n 10
    python core_search.py -q "deep learning" --download
    python core_search.py --doi 10.1016/j.neunet.2019.06.005 --download
    python core_search.py -q "transformer" --year 2023 -n 20
    python core_search.py -q "federated learning" --scrapling
    python core_search.py -q "BERT" --scrapling --download

API Key 申請（免費）：https://core.ac.uk/services/api
申請後設定：
    在指定 .env 設定 CORE_API_KEY（不使用環境變數覆寫）
"""

from provider_metadata import items as metadata_items, parse_items, field, title as metadata_title, names, objects
from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_records import display_authors
from research_common import selector_text
from research_common import (metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli)
from research_common import page_error_types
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
CORE_API_KEY = os.environ.get("CORE_API_KEY", "")
# 正確 Endpoint（依官方文件）：
# - Search：GET https://api.core.ac.uk/v3/search/works（params: q, limit, offset, scroll）
# - Aggregation：POST https://api.core.ac.uk/v3/search/works/aggregate
# - 單篇取得：GET https://api.core.ac.uk/v3/works/{identifier}
# - PDF 下載：GET https://api.core.ac.uk/v3/outputs/{identifier}/download
CORE_SEARCH_URL = "https://api.core.ac.uk/v3/search/works"
CORE_OUTPUT_DL  = "https://api.core.ac.uk/v3/outputs/{id}/download"
OUTPUT_DIR      = Path("core_papers")

HEADERS = {
    "User-Agent": "ipse-paper-research/2.0 (academic research)",
    "Accept":     "application/json",
}

# CORE 拒絕 key（401）後，本次執行其餘請求都改用匿名，不再重送被拒的 key。
_KEY_REJECTED = False


def _keyed() -> bool:
    return bool(CORE_API_KEY) and not _KEY_REJECTED


# 需要 API Key 時加到 Authorization header
def _api_headers() -> dict:
    h = dict(HEADERS)
    if _keyed():
        h["Authorization"] = f"Bearer {CORE_API_KEY}"
    return h

# 本機禮貌性請求間隔；不代表官方保證配額，仍遵循伺服器 Retry-After。
def _req_interval() -> float:
    return 2.5 if _keyed() else 6.5  # 秒（保守）；匿名用較長間隔


# ── Mode 1: CORE API ──────────────────────────────────────────────────────────

@validate_count
def search_core(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 CORE API v3 搜尋論文（GET /v3/search/works）。

    依官方文件：
    - Search 用 GET，params: q, limit, offset
    - 配額與速率限制以帳戶方案及回應標頭為準。
    - 此工具最多擷取 100 筆，以 limit/offset 分頁。
    """
    q = query
    if year:  # grouped, so "a OR b" is limited to the year as a whole
        q = f"({query}) AND yearPublished:{year}"

    target = min(count, 100)   # 官方文件 max 100 per request
    page_size = lambda: min(target, 25) if _keyed() else min(target, 10)
    all_results = []
    offset = 0
    total  = 0
    incomplete = ""

    while len(all_results) < target:
        need   = min(page_size(), target - len(all_results))  # key 被拒後改用匿名頁大小
        params = {"q": q, "limit": need, "offset": offset}
        try:
            r = _core_page(params)
            data     = metadata_object(r.json())
            total    = data.get("totalHits", total)
            page_res = metadata_items(data, "results")
        except page_error_types() as error:
            if not all_results:
                raise
            incomplete = f"CORE 在取得 {len(all_results)} 筆後失敗，結果不完整：" + safe_error(error)
            print("  ⚠️  " + incomplete)
            break
        if not page_res:
            break
        all_results.extend(page_res)
        offset += len(page_res)

        if len(page_res) < need or len(all_results) >= target:
            break
        # 監控 token 用量
        remaining = str(r.headers.get("X-RateLimit-Remaining", ""))
        if remaining.isdigit() and int(remaining) < 5:
            print(f"  ⚠️  Token 剩餘：{remaining}，暫停 60s 等待重置...")
            time.sleep(60)
        time.sleep(_req_interval())

    results = parse_items(all_results, _parse_core_item, "core_search")
    return {"total": total, "results": results[:target], "incomplete": incomplete}


def _core_page(params):
    """One search page, with bounded retries and the rejected-key fallback."""
    global _KEY_REJECTED
    max_retries = 3
    for attempt in range(max_retries):
        try:
            r = safe_get(
                CORE_SEARCH_URL,
                params=params,
                headers=_api_headers(),
                timeout=30,
                allow_redirects=True,
            )
            if r.status_code == 429:
                retry_after = retry_delay(r.headers.get("X-RateLimit-Retry-After",
                                  r.headers.get("Retry-After")), default=65)
                print(f"  ⚠️  CORE API 429 Token 耗盡，等待 {retry_after}s...")
                time.sleep(retry_after)
                continue
            if r.status_code == 401 and _keyed():
                _KEY_REJECTED = True
                print("  ❌ CORE API Key 無效，本次執行改用匿名模式...")
                r = safe_get(CORE_SEARCH_URL, params=params,
                                 headers=HEADERS, timeout=30, allow_redirects=True)
                if STATE:
                    evidence = STATE.setdefault('provider_evidence', {}).setdefault('core', {})
                    evidence['authentication'] = 'key_rejected_anonymous_retry'
            r.raise_for_status()
            return r
        except requests.exceptions.Timeout:
            print(f"  ⚠️  請求超時（嘗試 {attempt+1}/{max_retries}）...")
            time.sleep(2 ** attempt)
    raise ResearchError("CORE request exhausted its retry limit")


def _parse_core_item(item):
    record_title = metadata_title(item)
    authors, complete = names(item.get("authors"))
    journals = objects(item, "journals")
    journal = (field(journals[0], "title", str, "") or field(journals[0], "name", str, "") or "N/A") if journals else "N/A"
    download_url = field(item, "downloadUrl", str, "")
    links = objects(item, "links")
    if not download_url:
        download_url = next((field(link, "url", str, "") for link in links
                             if field(link, "type", str, "") == "download"), "")
    arxiv_id = field(item, "arxivId", str, "")
    return {"core_id": field(item, "id", (str, int), ""),
            "output_ids": field(item, "outputs", list, []), "title": record_title,
            "authors": authors, "authors_complete": complete, "journal": journal,
            "year": str(field(item, "yearPublished", (str, int), "N/A")),
            "doi": field(item, "doi", str, "").strip(), "arxiv_id": arxiv_id,
            "cited_by": field(item, "citationCount", (int, float), 0), "is_oa": None,
            "abstract": re.sub(r"\s+", " ", field(item, "abstract", str, "")).strip(),
            "download_url": download_url, "arxiv_pdf": f"https://arxiv.org/pdf/{arxiv_id}" if arxiv_id else "",
            "source_urls": field(item, "sourceFulltextUrls", list, []), "provider_record": item}


def get_by_doi(doi: str) -> dict | None:
    """透過 DOI 查詢單篇論文（GET /v3/search/works，q=doi:"..."）。"""
    doi_quoted = f'doi:"{doi}"'
    try:
        r = safe_get(
            CORE_SEARCH_URL,
            params={"q": doi_quoted, "limit": 1},
            headers=_api_headers(),
            timeout=30,
            allow_redirects=True,
        )
        r.raise_for_status()
    except RECOVERABLE_ERRORS as e:
        raise ResearchError("CORE DOI lookup failed: " + safe_error(e)) from None

    data    = metadata_object(r.json())
    results = metadata_records(data, "results")
    loose   = not results
    if not results:
        # fallback：放寬搜尋（去除引號格式）
        try:
            r2 = safe_get(CORE_SEARCH_URL, params={"q": doi, "limit": 1},
                              headers=_api_headers(), timeout=30, allow_redirects=True)
            r2.raise_for_status()
            results = metadata_records(r2.json(), "results")
        except RECOVERABLE_ERRORS as error:
            raise ResearchError("CORE DOI fallback failed: " + safe_error(error)) from None

    if not results:
        return None

    exact = [item for item in results if (item.get("doi") or "").strip().casefold() == doi.strip().casefold()]
    if not exact:
        if loose:  # A free-text hit on another work means this DOI is absent.
            return None
        raise ResearchError("CORE returned results with a different or missing DOI")
    return parse_items([exact[0]], _parse_core_item, "core_search")[0]


# ── Mode 3: Scrapling ─────────────────────────────────────────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10, year: int = None) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 CORE 搜尋頁面。
    CORE 搜尋頁為 React SPA，需 headless browser 渲染。
    完全不消耗 API 配額。
    """
    try:
        from scrapling.fetchers import StealthyFetcher
        import curl_cffi.requests as cffi_requests
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("core_search.py/search_scrapling failed") from None

    if year is not None:
        raise ResearchError("CORE Scrapling does not support year filtering; use API mode")
    params = urllib.parse.urlencode({"q": query})
    url = f"https://core.ac.uk/search/?{params}"
    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")

    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=45000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("core_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    # CORE SPA 搜尋結果 selector（React class hashing，用屬性特徵）
    # 嘗試多種策略
    result_items = (
        page.css('article') or
        page.css('[class*="resultCard"]') or
        page.css('[class*="result-card"]') or
        page.css('[class*="ResultCard"]') or
        page.css('[class*="searchResult"]') or
        page.css('[class*="SearchResult"]') or
        page.css('[class*="paper-item"]') or
        page.css('[class*="paperItem"]') or
        page.css('div[class*="result"] a[href*="/works/"]') or
        page.css('a[href*="/works/"]')
    )

    # 若找不到具體 card，嘗試從頁面抽取全部 /works/ 連結
    if not result_items:
        links = page.css('a[href*="/works/"]')
        if links:
            print(f"  ℹ️  找到 {len(links)} 個 /works/ 連結，嘗試解析...")
            results = _parse_works_links(links, count, page)
            if results:
                return {"total": len(results), "results": results}

        # 嘗試 JSON embedded in script
        results_from_json = _extract_json_from_page(page, count)
        if results_from_json:
            return {"total": len(results_from_json), "results": results_from_json}

        print("  ⚠️  Scrapling：找不到搜尋結果（CORE SPA 結構可能更新）")
        print(f"  ℹ️  頁面標題：{page.css('title::text').get() or '(無)'}")
        print("  💡 改用 API 模式：python core_search.py -q <query>")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(result_items)[:count]:
        # 標題連結
        title_link = (
            item.css('a[href*="/works/"]') or
            item.css('h2 a') or
            item.css('h3 a') or
            item.css('[class*="title"] a') or
            item.css('a')
        )
        title = "N/A"
        core_url = ""
        if title_link:
            title = selector_text(title_link, "N/A")
            href  = title_link[0].attrib.get("href", "") if hasattr(title_link[0], "attrib") else ""
            core_url = f"https://core.ac.uk{href}" if href.startswith("/") else href

        # CORE ID from URL
        core_id = ""
        m = re.search(r'/works/(\d+)', core_url)
        if m:
            core_id = m.group(1)

        # 作者
        author_el = (
            item.css('[class*="author"]') or
            item.css('[class*="Author"]') or
            item.css('span') or []
        )
        authors = selector_text(author_el)

        # 年份
        year_el = item.css('[class*="year"]') or item.css('[class*="date"]') or []
        year_pub = selector_text(year_el)
        year_m   = re.search(r'\b(19|20)\d{2}\b', year_pub)
        year_pub = year_m.group(0) if year_m else "N/A"

        # 下載連結（先用 CORE download URL，後補 API 查詢）
        dl_url = ""
        explicit = item.css('a[download]::attr(href), a[href*="/download/"]::attr(href)').get("")
        if explicit:
            dl_url = urllib.parse.urljoin("https://core.ac.uk/", explicit)

        results.append({
            "core_id":      core_id,
            "title":        title,
            "authors":      authors,
            "authors_complete": False,  # A card preview cannot establish completeness.
            "authors_unverified": True,  # Nor does it show that more authors exist.
            "journal":      "N/A",
            "year":         year_pub,
            "doi":          "",
            "arxiv_id":     "",
            "cited_by":     0,
            "is_oa":        None,
            "abstract":     "",
            "download_url": dl_url,
            "arxiv_pdf":    "",
            "source_urls":  [core_url] if core_url else [],
        })

    return {"total": len(results), "results": results}


@validate_count
def _parse_works_links(links, count: int, page) -> list:
    """從 /works/ 連結解析搜尋結果。"""
    seen = set()
    results = []
    for link in links:
        href = link.attrib.get("href", "") if hasattr(link, "attrib") else ""
        m    = re.search(r'/works/(\d+)', href)
        if not m or m.group(1) in seen:
            continue
        core_id = m.group(1)
        seen.add(core_id)

        title = selector_text([link], "N/A")
        core_url  = f"https://core.ac.uk{href}" if href.startswith("/") else href
        dl_url    = ""  # A work ID is not an output/download ID.

        results.append({
            "core_id":      core_id,
            "title":        title,
            "authors":      "",
            "journal":      "N/A",
            "year":         "N/A",
            "doi":          "",
            "arxiv_id":     "",
            "cited_by":     0,
            "is_oa":        None,
            "abstract":     "",
            "download_url": dl_url,
            "arxiv_pdf":    "",
            "source_urls":  [core_url],
        })
        if len(results) >= count:
            break
    return results


@validate_count
def _extract_json_from_page(page, count: int) -> list:
    """嘗試從 SPA 頁面 script 標籤抽取嵌入 JSON（__NEXT_DATA__ 等）。"""
    scripts = page.css('script:not([src])') or []
    for script in scripts:
        raw = script.get() or ""
        # __NEXT_DATA__
        if "__NEXT_DATA__" in raw or '"results"' in raw:
            text = re.sub(r'<[^>]+>', '', raw)
            try:
                # 找最外層 JSON
                idx = text.find('{')
                if idx >= 0:
                    data = json.loads(text[idx:])
                    # 遞迴找 results 陣列
                    found = _find_results_in_json(data)
                    if found:
                        return found[:count]
            except (ValueError, ResearchError):
                pass
    return []


def _find_results_in_json(obj, depth: int = 0) -> list:
    """遞迴搜尋 JSON 中的 results / works 陣列。"""
    if depth > 6:
        return []
    if isinstance(obj, dict):
        for key in ("results", "works", "papers", "items", "hits"):
            val = obj.get(key)
            if isinstance(val, list) and val and isinstance(val[0], dict):
                # 驗證是否為論文格式
                if any(k in val[0] for k in ("title", "doi", "downloadUrl", "id")):
                    out = []
                    for item in val:
                        out.append({
                            "core_id":      str(item.get("id", "")),
                            "output_ids":   item.get("outputs") or [],
                            "title":        item.get("title") or "N/A",
                            "authors":      [
                                str(author.get("name", "") if isinstance(author, dict) else author)
                                for author in (item.get("authors") or [])
                                if author and (not isinstance(author, dict) or author.get("name"))
                            ] if isinstance(item.get("authors"), list) else str(item.get("authors") or ""),
                            "journal":      "N/A",
                            "year":         str(item.get("yearPublished") or "N/A"),
                            "doi":          item.get("doi") or "",
                            "arxiv_id":     item.get("arxivId") or "",
                            "cited_by":     item.get("citationCount") or 0,
                            "is_oa":        None,
                            "abstract":     item.get("abstract") or "",
                            "download_url": item.get("downloadUrl") or "",
                            "arxiv_pdf":    "",
                            "source_urls":  item.get("sourceFulltextUrls") or [],
                        })
                    return out
        for v in obj.values():
            found = _find_results_in_json(v, depth + 1)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_results_in_json(item, depth + 1)
            if found:
                return found
    return []


# ── PDF 下載 ──────────────────────────────────────────────────────────────────

def _resolve_pdf_urls(result: dict) -> list:
    """
    將 CORE API 回傳的各種 URL 格式解析為可直接下載 PDF 的列表。

    CORE API downloadUrl 常見格式：
    - http://arxiv.org/abs/XXXXX → 需轉換為 https://arxiv.org/pdf/XXXXX
    - https://core.ac.uk/download/XXXXXX.pdf → CORE CDN（舊 ID 可能 404）
    - https://core.ac.uk/download/pdf/XXXXXX.pdf → 另一種 CDN 格式
    - 機構存放庫直連（.pdf 結尾）
    """
    urls = []
    dl = result.get("download_url", "")

    if dl:
        # ArXiv abs URL → 轉換為 PDF URL
        m = re.search(r'arxiv\.org/abs/([^\s?#"]+)', dl)
        if m:
            arxiv_id_from_url = m.group(1)
            urls.append(("ArXiv PDF", f"https://arxiv.org/pdf/{arxiv_id_from_url}"))
        elif "core.ac.uk/download" in dl:
            urls.append(("CORE CDN", dl))
        elif dl.lower().endswith(".pdf"):
            urls.append(("Direct PDF", dl))
        else:
            # 嘗試直接 GET（可能是機構 repo HTML 頁面）
            urls.append(("Download URL", dl))

    # 備用：從 arxivId 建 PDF
    arxiv_id = result.get("arxiv_id", "")
    if arxiv_id:
        arxiv_pdf = f"https://arxiv.org/pdf/{arxiv_id}"
        if not any(arxiv_pdf in u for _, u in urls):
            urls.append(("ArXiv (arxivId)", arxiv_pdf))

    # CORE API 官方下載 endpoint（消耗 tokens，最後備用）
    if CORE_API_KEY:
        for output in result.get("output_ids", []):
            output_id = output.get("id") if isinstance(output, dict) else output
            match = re.fullmatch(r"(?:https://api\.core\.ac\.uk/v3/outputs/)?(\d+)/?", str(output_id))
            if match:
                urls.append(("CORE API Output DL", CORE_OUTPUT_DL.format(id=match.group(1))))

    # sourceFulltextUrls 中的 .pdf 連結
    for su in (result.get("source_urls") or []):
        if isinstance(su, str) and su.lower().endswith(".pdf"):
            urls.append(("Source PDF", su))

    return urls


def _core_identity(result):
    """Cache identity from the first available identifier; empty means none."""
    key = (result.get("core_id") or result.get("doi") or result.get("download_url") or result.get("arxiv_id")
           or " ".join(map(str, result.get("source_urls") or []))
           or " ".join(map(str, result.get("output_ids") or [])))
    return "core-work:" + str(key) if key else ""


@checked_download
def download_pdf(result: dict, output_dir: Path) -> bool:
    """
    下載 CORE 論文 PDF。優先順序：
    1. downloadUrl 解析（ArXiv abs → PDF；CORE CDN；直連 PDF）
    2. arxiv_id 建構的 ArXiv PDF
    3. source_urls 中的 .pdf 連結
    CORE metadata 與全文候選不代表必可下載；授權須逐篇核對。
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    title   = result.get("title", "untitled")
    safe_fn = re.sub(r'[\\/*?:"<>|]', "_", title)[:80] + ".pdf"
    out_fp = pdf_path(output_dir, title, _core_identity(result))

    if cached_pdf(out_fp):
        print(f"  ⏭️  已存在：{out_fp.name}")
        return True

    urls_to_try = _resolve_pdf_urls(result)

    if not urls_to_try:
        print(f"  ❌ 無可用下載連結：{title[:50]}")
        return False

    print(f"  ⬇️  下載：{title[:55]}...  OA 狀態待查證")
    for label, url in urls_to_try:
        try:
            # CORE API 官方 output 下載需帶 Authorization header
            dl_headers = _api_headers() if "CORE API Output DL" in label else HEADERS
            r = safe_get(url, headers=dl_headers, timeout=30,
                             allow_redirects=True)
            ct = r.headers.get("Content-Type", "")
            if r.status_code == 200 and (
                "pdf" in ct or "octet-stream" in ct or r.content[:4] == b"%PDF"
            ):
                if r.content:
                    save_pdf(r.content, out_fp, source_url=getattr(r, "url", ""), identity=_core_identity(result))
                    print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB，{label}）：{out_fp.name}")
                    return True
        except RECOVERABLE_ERRORS as e:
            print(f"    ⚠️  {label} 嘗試失敗：{safe_error(e)}")
        time.sleep(0.3)

    print(f"  ❌ 所有連結均失敗：{title[:50]}")
    return False


@checked_download
def download_pdf_scrapling(result: dict, output_dir: Path) -> bool:
    """
    Scrapling 模式下 PDF 下載：
    使用 curl_cffi 模擬 Chrome 下載（繞過 TLS 指紋偵測）。
    全文候選是否開放及允許下載，須依個別來源的授權確認。
    """
    try:
        import curl_cffi.requests as cffi_requests
    except ImportError:
        return download_pdf(result, output_dir)  # fallback

    output_dir.mkdir(parents=True, exist_ok=True)

    title   = result.get("title", "untitled")
    safe_fn = re.sub(r'[\\/*?:"<>|]', "_", title)[:80] + ".pdf"
    out_fp = pdf_path(output_dir, title, _core_identity(result))

    if cached_pdf(out_fp):
        print(f"  ⏭️  已存在：{out_fp.name}")
        return True

    urls_to_try = _resolve_pdf_urls(result)

    if not urls_to_try:
        print(f"  ❌ 無可用下載連結：{title[:50]}")
        return False

    print(f"  ⬇️  [Scrapling] 下載：{title[:55]}...  OA 狀態待查證")
    session = cffi_requests.Session(impersonate="chrome")

    for label, url in urls_to_try:
        try:
            dl_headers = _api_headers() if label == "CORE API Output DL" else HEADERS
            r = safe_session_get(session, url, headers=dl_headers, timeout=30, allow_redirects=True)
            ct = r.headers.get("content-type", "")
            if r.status_code == 200 and (
                "pdf" in ct or "octet-stream" in ct or r.content[:4] == b"%PDF"
            ):
                if r.content:
                    save_pdf(r.content, out_fp, source_url=getattr(r, "url", ""), identity=_core_identity(result))
                    print(f"  ✅ 儲存成功（{len(r.content)/1024:.1f} KB，{label}）：{out_fp.name}")
                    return True
        except RECOVERABLE_ERRORS as e:
            print(f"    ⚠️  {label} 嘗試失敗：{safe_error(e)}")
        time.sleep(0.3)

    print(f"  ❌ 所有連結均失敗：{title[:50]}")
    return False


# ── 輸出格式化 ────────────────────────────────────────────────────────────────

def print_results(data: dict) -> None:
    capture_records(data, 'core_search')
    results = metadata_records(data, "results")
    total   = data.get("total", 0)

    if not results:
        print("  ⚠️  未找到結果")
        return

    print("\n" + "=" * 70)
    for i, r in enumerate(results, 1):
        oa_tag = "OA 狀態待查證"
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        more = r.get('authors_complete') is False and not r.get('authors_unverified')
        author_text = display_authors(authors, more)
        print(f"    作者    : {author_text or '(無資料)'}")
        if r.get("journal") and r["journal"] != "N/A":
            print(f"    期刊    : {r['journal']}  ({r['year']})")
        else:
            print(f"    年份    : {r['year']}")
        if r.get("doi"):
            print(f"    DOI     : {r['doi']}")
        if r.get("arxiv_id"):
            print(f"    ArXiv   : https://arxiv.org/abs/{r['arxiv_id']}")
        if r.get("core_id"):
            print(f"    CORE ID : {r['core_id']}")
        print(f"    被引用  : {r['cited_by']} 次  {oa_tag}")
        if r.get("download_url"):
            print(f"    下載    : {r['download_url']}")
        if r.get("abstract"):
            snippet = r["abstract"][:200] + ("..." if len(r["abstract"]) > 200 else "")
            print(f"    摘要    : {snippet}")

    print("\n" + "=" * 70)
    print(f"共找到 {total:,} 筆（顯示 {len(results)} 筆）")


def save_json(data, query_or_doi: str) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe  = re.sub(r'[\\/*?:"<>|/]', "_", query_or_doi)[:40]
    fname = OUTPUT_DIR / f"core_{safe}.json"
    with open(fname, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"  💾 JSON 已儲存：{fname}")


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main():
    global _KEY_REJECTED
    _KEY_REJECTED = False
    key_status = f"✅ 已設定（配額依伺服器回應）" if CORE_API_KEY else "❌ 未設定（使用匿名配額，申請：https://core.ac.uk/services/api）"

    parser = argparse.ArgumentParser(
        description="CORE 論文搜尋與下載工具（研究機構與存放庫聚合查詢）",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog=f"""
API Key 狀態：{key_status}

執行模式：
  API 模式（預設）   : python core_search.py -q "deep learning"
  Scrapling 模式    : python core_search.py -q "deep learning" --scrapling

搜尋範例：
  基本搜尋          : python core_search.py -q "deep learning"
  篩選年份          : python core_search.py -q "BERT" --year 2023
  指定筆數          : python core_search.py -q "federated learning" -n 20
  DOI 查詢          : python core_search.py --doi 10.1016/j.neunet.2019.06.005
  搜尋並下載        : python core_search.py -q "transformer" -n 10 --download
  Scrapling 搜尋+下載: python core_search.py -q "LLM" --scrapling --download
  儲存結果 JSON     : python core_search.py -q "attention mechanism" --save
        """
    )
    parser.add_argument("--query",    "-q", default=None,           help="搜尋關鍵字")
    parser.add_argument("--doi",            default=None,           help="直接查詢單篇 DOI")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,   help="回傳筆數（預設 10）")
    parser.add_argument("--year",     "-y", type=int, default=None, help="篩選出版年份")
    parser.add_argument("--download", "-d", action="store_true",    help="下載 PDF")
    parser.add_argument("--save",           action="store_true",    help="儲存結果為 JSON")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取 CORE 搜尋頁面，不消耗 API 配額）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 100. Scrapling search rejects --year. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "core_search")

    mode_label = "Scrapling" if args.scrapling else ("API（有 Key）" if CORE_API_KEY else "API（無 Key）")

    if args.doi:
        print(f"\n查詢 DOI（API metadata；PDF transport: {mode_label}）：{args.doi}")
        result = get_by_doi(args.doi)
        if result:
            print_results({"total": 1, "results": [result]})
            if args.save:
                save_json(result, args.doi)
            if args.download:
                print()
                fn = download_pdf_scrapling if args.scrapling else download_pdf
                fn(result, OUTPUT_DIR)
        else:
            print(f"  ❌ 未找到 DOI：{args.doi}")
            if args.download:
                record_unavailable(args.doi, reason="DOI not found")

    elif args.query:
        print(f"\n🔍 [{mode_label} 模式] 搜尋 CORE：「{args.query}」（{args.count} 筆）")

        if args.scrapling:
            data = search_scrapling(args.query, count=args.count, year=args.year)
        else:
            data = search_core(args.query, count=args.count, year=args.year)

        print_results(data)

        if args.save:
            save_json(data["results"], args.query)

        if args.download and data["results"]:
            print(f"\n📥 開始下載 PDF（儲存至 {OUTPUT_DIR}/）\n")
            success = 0
            fn = download_pdf_scrapling if args.scrapling else download_pdf
            for r in data["results"]:
                if fn(r, OUTPUT_DIR):
                    success += 1
                time.sleep(_req_interval() if not args.scrapling else 0.5)
            print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")

        if data.get("incomplete"):
            # Keep what was found, but never record the search as complete.
            STATE.setdefault("provider_evidence", {}).setdefault("core", {})["incomplete"] = data["incomplete"]
            raise ResearchError(data["incomplete"])

    else:
        parser.error("請指定 --query 或 --doi")


if __name__ == "__main__":
    run_cli(main)
