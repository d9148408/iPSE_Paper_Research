"""
Unpaywall 免費 OA PDF 查詢工具

PDF 傳輸模式（兩種，metadata 均使用 Unpaywall API）：
  1. Unpaywall API  （預設；免費，只需提供 email）
  2. Scrapling 模式 （加 --scrapling；使用 Fetcher 以 TLS 指紋繞過，
                      對部分出版商的 OA 頁面有更高成功率）

- 給定 DOI，自動找出合法免費可用的 Open Access 版本
- 可整合至 Elsevier / IEEE / Springer 等下載腳本作為備援

使用方式：
    python unpaywall.py --doi 10.1016/j.neucom.2021.03.090
    python unpaywall.py --doi-list dois.txt --download
    python unpaywall.py --doi 10.1038/s41598-025-30493-5 --download
    python unpaywall.py --doi 10.1038/s41598-025-30493-5 --scrapling --download
    cat dois.txt | python unpaywall.py --stdin --download

dois.txt 格式（每行一個 DOI）：
    10.1016/j.neucom.2021.03.090
    10.1038/s41598-025-30493-5
    10.1109/TSC.2025.3623626
"""

from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_common import (metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli, doi_path)
import os
import sys
import json
import time
import argparse
import re
import requests
from pathlib import Path
from urllib.parse import urlsplit
from env_loader import load_env

# ── 設定 ──────────────────────────────────────────────────────────────────────
# Unpaywall 需要提供 email（用於識別，不會收費或寄信）
load_env(strict=False)  # reported by configure_common
UNPAYWALL_EMAIL = os.environ.get("UNPAYWALL_EMAIL", "")
UNPAYWALL_URL   = "https://api.unpaywall.org/v2/{doi}"
OUTPUT_DIR      = Path("oa_papers")

HEADERS = {"User-Agent": "ipse-paper-research/2.0 (academic research)"}


def _author_names(data):
    """Keep provider slots so an absent first author cannot become the second.

    z_authors can carry current raw_author_name or legacy name/given/family.
    It is deprecated metadata: completeness describes supplied slots, not
    freshness. Canonical exports remove empty slots; PDF evidence keeps them.
    """
    def usable(value):
        return value.strip() if isinstance(value, str) and value.strip().casefold() not in {'n/a', 'none', 'null', '...', '…'} else ''
    raw = data.get('z_authors')
    if not isinstance(raw, list):
        return [], False, False
    authors, complete = [], True
    truncated = data.get('authors_truncated') is True
    for item in raw:
        name = ''
        if isinstance(item, dict):
            for field in ('raw_author_name', 'name'):
                value = item.get(field)
                if value is not None and not isinstance(value, str):
                    complete = False
                if usable(value):
                    name = usable(value)
                    break
            if not name:
                parts = [usable(item.get(field)) for field in ('given', 'family')]
                complete = complete and all(parts)
                # A lone given name cannot become a surname for PDF matching.
                # Preserve it only in provider_record, leaving this slot empty.
                name = ' '.join(value for value in parts if value) if parts[1] else ''
        if re.search(r'\bet\s+al\.?', name, re.I):
            truncated = True
            name = re.sub(r'(?:\s+|^)et\s+al\.?\s*$', '', name, flags=re.I).strip()
        if name.casefold() in {'n/a', 'none', 'null', '...', '…'}:
            name = ''
        authors.append(name)
    return authors, bool(authors) and all(authors) and complete and not truncated, truncated


def query_unpaywall(doi: str) -> dict | None:
    """查詢單篇論文的 OA 狀態與 PDF 連結。"""
    if not UNPAYWALL_EMAIL:
        raise ResearchError('Set UNPAYWALL_EMAIL in the dedicated private configuration file')
    doi = doi.strip()
    if not doi:
        return None
    url = UNPAYWALL_URL.format(doi=doi_path(doi))
    try:
        r = safe_get(url, params={"email": UNPAYWALL_EMAIL},
                         headers=HEADERS, timeout=15)
        if r.status_code == 404:
            return {"doi": doi, "found": False, "is_oa": False, "error": "DOI 不存在"}
        r.raise_for_status()
        d = metadata_object(r.json())
        require_doi(doi, d.get("doi"))

        # 收集所有有直接 PDF URL 的位置
        from research_common import oa_locations
        all_locs = oa_locations({"oa_locations": d.get("oa_locations")})
        from research_records import publication_version
        from research_common import version_allowed
        pdf_locs = [l for l in all_locs if l.get('url_for_pdf') and version_allowed(publication_version(l.get('version')))]

        # 優先順序：publisher > repository（通常版本更完整）
        best_pdf = None
        for priority in ["publisher", "repository"]:
            for loc in pdf_locs:
                if loc.get("host_type") == priority:
                    best_pdf = loc
                    break
            if best_pdf:
                break
        if not best_pdf and pdf_locs:
            best_pdf = pdf_locs[0]

        authors, authors_complete, authors_truncated = _author_names(d)
        return {
            "doi":         d["doi"],
            "requested_id": doi,
            "resolved_id": d["doi"],
            "found":       True,
            "title":       d.get("title", "N/A"),
            "authors":     authors,
            "authors_complete": authors_complete,
            "authors_truncated": authors_truncated,
            "provider_record": d,
            "journal":     d.get("journal_name", "N/A"),
            "year":        d.get("year", "N/A"),
            "is_oa":       d.get("is_oa", False),
            "oa_status":   d.get("oa_status", "closed"),
            "best_pdf_url": best_pdf.get("url_for_pdf") if best_pdf else None,
            "best_host":   best_pdf.get("host_type") if best_pdf else None,
            "license":     best_pdf.get("license") if best_pdf else None,
            "version":     best_pdf.get("version") if best_pdf else None,
            "all_pdf_count": len(pdf_locs),
            "all_pdfs": [
                {
                    "url":      l.get("url_for_pdf"),
                    "host":     l.get("host_type"),
                    "license":  l.get("license"),
                    "version":  l.get("version"),
                }
                for l in pdf_locs
            ],
        }
    except RECOVERABLE_ERRORS as e:
        raise ResearchError("Unpaywall query failed: " + safe_error(e)) from None


def query_batch(dois: list[str], delay: float = 0.5) -> list[dict]:
    """批次查詢多個 DOI。"""
    results = []
    for i, doi in enumerate(dois, 1):
        print(f"  [{i}/{len(dois)}] 查詢：{doi}")
        try:
            result = query_unpaywall(doi)
        except RECOVERABLE_ERRORS as error:
            result = {"doi": doi, "requested_id": doi, "resolved_id": "", "found": False, "status": "metadata_error", "error": safe_error(error)}
        results.append(result)
        if i < len(dois):
            time.sleep(delay)
    return results


def print_result(r: dict):
    """格式化輸出單筆結果。"""
    capture_records(r, 'unpaywall')
    if not r.get("found"):
        print(f"  ❌ {r['doi']}：{r.get('error', '未知錯誤')}")
        return

    oa_icons = {
        "gold":   "🥇 Gold OA",
        "green":  "🟢 Green OA",
        "hybrid": "🔵 Hybrid OA",
        "bronze": "🟤 Bronze OA",
        "closed": "🔒 Closed",
    }
    oa_tag = oa_icons.get(r["oa_status"], r["oa_status"])

    print(f"\n  標題    : {r['title']}")
    print(f"  期刊    : {r['journal']}  ({r['year']})")
    print(f"  DOI     : {r['doi']}")
    print(f"  OA 狀態 : {oa_tag}")
    if r["best_pdf_url"]:
        print(f"  最佳 PDF: {r['best_pdf_url']}")
        print(f"  來源    : {r['best_host']} | 版本：{r['version']} | 授權：{r['license']}")
        if r["all_pdf_count"] > 1:
            print(f"  備用 PDF: 共 {r['all_pdf_count']} 個可用位置")
    else:
        print(f"  PDF     : 無可直接下載的 OA 版本")


@checked_download
def download_pdf(pdf_url: str, doi: str, title: str, output_dir: Path) -> bool:
    """下載 OA PDF。"""
    if not pdf_url:
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_"
                        for c in (title or doi.replace("/", "_")))[:80]
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())

    if cached_pdf(filepath):
        print(f"    ✅ 已存在：{filepath.name}")
        return True

    print(f"    ⬇️  下載 OA PDF：{(title or doi)[:55]}...")
    try:
        # SpringerLink challenges a bare browser string from a non-browser.
        agent = HEADERS["User-Agent"] if urlsplit(pdf_url).hostname == "link.springer.com" else "Mozilla/5.0"
        r = safe_get(pdf_url, timeout=60, allow_redirects=True, headers={"User-Agent": agent})
        if r.status_code == 200 and (
            "pdf" in r.headers.get("Content-Type", "").lower()
            or r.content[:4] == b"%PDF"
        ):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
            print(f"    ✅ 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
            return True
        else:
            print(f"    ❌ HTTP {r.status_code}（可能需登入或 IP 限制）")
    except RECOVERABLE_ERRORS as e:
        print(f"    ❌ 錯誤：{safe_error(e)}")
    return False


@checked_download
def download_pdf_scrapling(pdf_url: str, doi: str, title: str,
                            output_dir: Path) -> bool:
    """
    使用 Scrapling（curl_cffi）以 Chrome TLS 指紋下載 OA PDF。
    對部分出版商的 OA 頁面有更高的成功率（繞過 TLS 指紋檢測）。
    """
    try:
        from curl_cffi import requests as cf_requests
    except ImportError:
        print("  ❌ curl_cffi 未安裝（應隨 scrapling[fetchers] 一起安裝）")
        return False

    if not pdf_url:
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_"
                        for c in (title or doi.replace("/", "_")))[:80]
    filepath = pdf_path(output_dir, title, "doi:" + doi.lower())

    if cached_pdf(filepath):
        print(f"    ✅ 已存在：{filepath.name}")
        return True

    print(f"    ⬇️  [Scrapling] 下載 OA PDF：{(title or doi)[:55]}...")

    with cf_requests.Session(impersonate="chrome") as session:
        try:
            r = safe_session_get(session, pdf_url, timeout=60, headers={
                "Accept":  "application/pdf,*/*;q=0.9",
                "Referer": f"https://doi.org/{doi}",
            })
            if r.status_code == 200 and (
                "pdf" in r.headers.get("content-type", "").lower() or
                r.content[:4] == b"%PDF"
            ):
                save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="doi:" + doi.lower())
                print(f"    ✅ [Scrapling] 儲存成功（{len(r.content)/1024:.1f} KB）：{filepath.name}")
                return True
            else:
                print(f"    ❌ [Scrapling] HTTP {r.status_code}（可能需登入或 IP 限制）")
        except RECOVERABLE_ERRORS as e:
            print(f"    ❌ [Scrapling] 錯誤：{safe_error(e)}")
    return False


def save_json(results: list, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"unpaywall_{safe}.json"
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")


def main():
    parser = argparse.ArgumentParser(
        description="Unpaywall OA PDF 查詢與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（Unpaywall API）  : python unpaywall.py --doi 10.1038/s41598-025-30493-5
  Scrapling（TLS 指紋）  : python unpaywall.py --doi 10.1038/... --scrapling --download

使用範例：
  單篇查詢              : python unpaywall.py --doi 10.1038/s41598-025-30493-5
  單篇查詢+下載         : python unpaywall.py --doi 10.1016/j.neucom.2021.03.090 --download
  批次查詢 DOI 清單     : python unpaywall.py --doi-list dois.txt
  批次查詢+下載         : python unpaywall.py --doi-list dois.txt --download --save
  stdin 輸入            : echo "10.1038/s41598-025-30493-5" | python unpaywall.py --stdin
  Scrapling 下載        : python unpaywall.py --doi-list dois.txt --scrapling --download

OA 類型說明：
  🥇 Gold   = 全 OA 期刊中的文章（文章版本另行標示）
  🟢 Green  = 典藏庫中的 OA 版本（可能是預印本、接受稿或出版版）
  🔵 Hybrid = 混合期刊中的 OA 文章
  🟤 Bronze = 出版商暫時免費提供（隨時可能下架）
  🔒 Closed = 無免費版本（需機構訂閱）
        """
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--doi",      default=None, help="單篇 DOI 查詢")
    group.add_argument("--doi-list", default=None, metavar="FILE",
                       help="DOI 清單檔（每行一個）")
    group.add_argument("--stdin",    action="store_true",
                       help="從 stdin 讀取 DOI（每行一個）")
    parser.add_argument("--download", "-d", action="store_true",
                        help="下載找到的 OA PDF")
    parser.add_argument("--save",           action="store_true",
                        help="儲存結果為 JSON")
    parser.add_argument("--email", default=None, help="已停用；請在指定 .env 設定 UNPAYWALL_EMAIL")
    parser.add_argument("--scrapling",      action="store_true",
                        help="使用 Scrapling 模式下載（curl_cffi Chrome TLS 指紋，繞過出版商 bot 防護）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Unpaywall metadata always uses API; --scrapling requires --download and selects PDF transport only. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "unpaywall")

    if args.email is not None:
        parser.error("--email 已停用；請修改指定 .env 的 UNPAYWALL_EMAIL")

    # 收集 DOI 清單
    if args.doi:
        dois = [args.doi]
    elif args.doi_list:
        with open(args.doi_list, encoding="utf-8-sig") as f:
            dois = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    else:
        dois = [l.strip() for l in sys.stdin if l.strip()]

    print(f"\n🔍 查詢 Unpaywall OA 狀態（共 {len(dois)} 篇）\n{'='*70}")

    results = query_batch(dois)
    # Lookup outcomes are evidence, not bibliography records. Preserve failures
    # and missing DOIs in the default manifest as well as the legacy --save file.
    outcomes = []
    for requested_doi, result in zip(dois, results):
        outcome = dict(result or {})
        outcome["requested_id"] = requested_doi
        outcome["status"] = (outcome.get("status") or
                             ("found" if outcome.get("found") else "not_found"))
        outcomes.append(outcome)
    STATE.setdefault("provider_evidence", {})["unpaywall"] = {"lookup_outcomes": outcomes}

    oa_count  = sum(1 for r in results if r and r.get("is_oa"))
    pdf_count = sum(1 for r in results if r and r.get("best_pdf_url"))

    for r in results:
        if r:
            print_result(r)

    print(f"\n{'='*70}")
    print(f"✅ 查詢完成：{len(results)} 篇")
    print(f"   OA 論文：{oa_count} 篇 | 有直接 PDF 連結：{pdf_count} 篇")

    if args.save:
        label = args.doi or (Path(args.doi_list).stem if args.doi_list else "stdin")
        save_json(results, label)

    if not args.download and any(r and r.get("status") == "metadata_error" for r in results):
        raise ResearchError("Some requested DOI metadata could not be retrieved; see per-article results")

    if args.download:
        downloadable = results
        mode_tag = "[Scrapling]" if args.scrapling else ""
        print(f"\n📥 開始下載 OA PDF {mode_tag}（{len(downloadable)} 篇）\n   儲存至：{OUTPUT_DIR}/\n")
        success = 0
        for requested_doi, r in zip(dois, downloadable):
            if not r or not r.get("found"):
                record_unavailable(requested_doi, reason=(r or {}).get("error", "DOI not found"))
                continue
            if args.scrapling:
                ok = download_pdf_scrapling(
                    r.get("best_pdf_url") or "", r["doi"], r.get("title", ""), OUTPUT_DIR
                )
            else:
                ok = download_pdf(r.get("best_pdf_url") or "", r["doi"], r.get("title", ""), OUTPUT_DIR)
            if ok:
                success += 1
            time.sleep(0.3)
        print(f"\n✅ 下載完成：{success}/{len(downloadable)} 篇")


if __name__ == "__main__":
    run_cli(main)
