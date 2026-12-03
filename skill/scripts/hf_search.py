"""
Hugging Face Papers 搜尋與下載工具

執行模式（兩種，完全獨立）：
  1. HF API        （預設；使用 HF 官方 papers API，無需 Key）
  2. Scrapling 模式（加 --scrapling；使用 StealthyFetcher 直接爬取 huggingface.co/papers）

HF Papers 提供 ArXiv 論文資訊；PDF 以來源是否公開可取得為準，使用須遵循文章授權。

使用方式：
    python hf_search.py --query "large language model" --count 10
    python hf_search.py --query "diffusion model" --count 5 --download
    python hf_search.py --daily                          # 今日精選論文
    python hf_search.py --query "LoRA" --save            # 儲存 JSON
    python hf_search.py --query "LoRA" --scrapling       # Scrapling 模式
"""

from research_cli import add_common_arguments, configure_common, capture_records
from research_common import selector_text
from research_common import (metadata_object, metadata_records, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli)
import os
import re
import json
import argparse
import requests
from pathlib import Path
from datetime import datetime

# ── 設定 ──────────────────────────────────────────────────────────────────────
HF_SEARCH_URL = "https://huggingface.co/api/papers/search"
HF_DAILY_URL  = "https://huggingface.co/api/daily_papers"
ARXIV_PDF_URL = "https://arxiv.org/pdf/{arxiv_id}"
OUTPUT_DIR    = Path("hf_papers")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
    "Accept": "application/json",
}


@validate_count
def search_hf_papers(query: str, count: int = 10) -> dict:
    """搜尋 Hugging Face Papers（透過 API）。"""
    params = {"q": query, "limit": min(count, 50)}
    r = safe_get(HF_SEARCH_URL, headers=HEADERS, params=params, timeout=30)
    r.raise_for_status()
    entries = metadata_records(r.json())

    results = []
    for e in entries[:count]:
        paper = metadata_object(e["paper"] if "paper" in e else e)  # 有時直接是 paper 物件
        arxiv_id = paper.get("id", "")
        authors  = paper.get("authors", [])
        author_names = [a["name"].strip() for a in authors[:5]
                        if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()]

        results.append({
            "title":       paper.get("title", "N/A").replace("\n", " ").strip(),
            "authors":     author_names,
            "authors_complete": bool(author_names) and len(author_names) == len(authors),
            "authors_truncated": len(authors) > 5,
            "arxiv_id":    arxiv_id,
            "published":   paper.get("publishedAt", "")[:10],
            "upvotes":     paper.get("upvotes", 0),
            "summary":     paper.get("summary", "").replace("\n", " ").strip(),
            "abstract":    paper.get("summary", "").replace("\n", " ").strip(),
            "provider_record": e,
            "ai_summary":  paper.get("ai_summary", ""),
            "keywords":    paper.get("ai_keywords", []),
            "github":      paper.get("githubRepo", ""),
            "github_stars": paper.get("githubStars", 0),
            "thumbnail":   e.get("thumbnail", ""),
            "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            "hf_url":      f"https://huggingface.co/papers/{arxiv_id}" if arxiv_id else "",
            "pdf_url":     ARXIV_PDF_URL.format(arxiv_id=arxiv_id) if arxiv_id else "",
        })
    return {"total": len(results), "results": results}


@validate_count
def get_daily_papers(count: int = 10) -> dict:
    """取得 Hugging Face 今日精選論文。"""
    params = {"limit": min(count, 50)}
    r = safe_get(HF_DAILY_URL, headers=HEADERS, params=params, timeout=30)
    r.raise_for_status()
    entries = metadata_records(r.json())

    results = []
    for e in entries[:count]:
        paper = metadata_object(e, "paper")
        arxiv_id = paper.get("id", "")
        authors  = paper.get("authors", [])
        author_names = [a["name"].strip() for a in authors[:5]
                        if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()]

        results.append({
            "title":       paper.get("title", "N/A").replace("\n", " ").strip(),
            "authors":     author_names,
            "authors_complete": bool(author_names) and len(author_names) == len(authors),
            "authors_truncated": len(authors) > 5,
            "arxiv_id":    arxiv_id,
            "published":   paper.get("publishedAt", "")[:10],
            "upvotes":     paper.get("upvotes", 0),
            "summary":     paper.get("summary", "").replace("\n", " ").strip(),
            "abstract":    paper.get("summary", "").replace("\n", " ").strip(),
            "provider_record": e,
            "ai_summary":  paper.get("ai_summary", ""),
            "keywords":    paper.get("ai_keywords", []),
            "github":      paper.get("githubRepo", ""),
            "github_stars": paper.get("githubStars", 0),
            "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            "hf_url":      f"https://huggingface.co/papers/{arxiv_id}" if arxiv_id else "",
            "pdf_url":     ARXIV_PDF_URL.format(arxiv_id=arxiv_id) if arxiv_id else "",
        })
    return {"total": len(results), "results": results, "type": "daily"}


def print_results(data: dict):
    """格式化輸出結果。"""
    capture_records(data, 'hf_search')
    results = data["results"]
    if not results:
        print("⚠️  查無結果。")
        return

    title_tag = "📅 今日精選" if data.get("type") == "daily" else "🔍 搜尋結果"
    print(f"\n{'='*70}")
    for i, r in enumerate(results, 1):
        github_tag = f"⭐ GitHub {r['github_stars']}" if r["github"] else ""
        print(f"\n[{i}] {r['title']}")
        authors = r['authors']
        author_text = ', '.join(authors) if isinstance(authors, list) else authors
        author_text = (author_text or 'N/A') + (' et al.' if r.get('authors_truncated') else '')
        print(f"    作者     : {author_text}")
        print(f"    ArXiv ID : {r['arxiv_id']}  ({r['published']})")
        print(f"    👍 讚數  : {r['upvotes']}  {github_tag}")
        if r["ai_summary"]:
            print(f"    AI 摘要  : {r['ai_summary'][:200]}{'...' if len(r['ai_summary']) > 200 else ''}")
        elif r["summary"]:
            snippet = r["summary"][:200] + ("..." if len(r["summary"]) > 200 else "")
            print(f"    摘要     : {snippet}")
        if r["keywords"]:
            print(f"    關鍵字   : {', '.join(r['keywords'][:5])}")
        if r["github"]:
            print(f"    GitHub   : {r['github']}")
        print(f"    HF 頁面  : {r['hf_url']}")
        print(f"    PDF      : {r['pdf_url']}")
    print(f"\n{'='*70}")
    print(f"{title_tag}：共 {len(results)} 筆")


@checked_download
def download_pdf(arxiv_id: str, title: str, output_dir: Path) -> bool:
    """
    透過 ArXiv 取得公開 PDF，使用須遵循個別文章授權。
    """
    if not arxiv_id:
        print(f"  ⚠️  無 ArXiv ID，略過：{title[:50]}")
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:80]
    filepath = pdf_path(output_dir, title, "arxiv:" + arxiv_id)

    if cached_pdf(filepath):
        print(f"  ✅ 已存在：{filepath.name}")
        return True

    print(f"  ⬇️  下載：{title[:60]}...")
    pdf_url = ARXIV_PDF_URL.format(arxiv_id=arxiv_id)
    try:
        r = safe_get(pdf_url, timeout=60, allow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and (
            "pdf" in r.headers.get("Content-Type", "").lower()
            or r.content[:4] == b"%PDF"
        ):
            save_pdf(r.content, filepath, source_url=getattr(r, "url", ""), identity="arxiv:" + arxiv_id)
            size_kb = len(r.content) / 1024
            print(f"  ✅ 儲存成功（{size_kb:.1f} KB）：{filepath.name}")
            return True
        else:
            print(f"  ❌ HTTP {r.status_code}：{arxiv_id}")
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ 錯誤：{safe_error(e)}")
    return False


@validate_count
def search_scrapling(query: str, count: int = 10) -> dict:
    """
    使用 Scrapling StealthyFetcher 直接爬取 huggingface.co/papers 搜尋頁面。
    完全獨立，無需 API。
    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        print("❌ Scrapling 未安裝，請執行：")
        print("   pip install 'scrapling[fetchers]' && scrapling install")
        raise ResearchError("hf_search.py/search_scrapling failed") from None

    import urllib.parse
    params = urllib.parse.urlencode({"q": query})
    url = f"https://huggingface.co/papers?{params}"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        print(f"  ❌ Scrapling 爬取失敗：{safe_error(e)}")
        raise ResearchError("hf_search.py/search_scrapling failed" + ": " + safe_error(e)) from None
    validate_search_page(page)

    items = (
        page.css('article[class*="paper"]') or
        page.css('.paper-card') or
        page.css('article') or
        page.css('[class*="PaperCard"]')
    )

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果")
        print(f"       頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return {"total": 0, "results": []}

    results = []
    for item in list(items)[:count]:
        # 標題
        title_el  = item.css('h3 a') or item.css('a[href*="/papers/"]')
        title     = selector_text(title_el, "N/A")

        # ArXiv ID（從 href）
        arxiv_id = ""
        if title_el:
            href = title_el[0].attrib.get("href", "") if hasattr(title_el[0], "attrib") else ""
            m = re.search(r'/papers/(\d+\.\d+)', href)
            if m:
                arxiv_id = m.group(1)

        # 作者
        authors_el = item.css('[class*="author"]') or item.css('.author a')
        authors = [selector_text(a, "").strip() for a in list(authors_el)[:5]
                   if selector_text(a, "").strip()]

        # 日期
        date_el  = item.css('time') or item.css('[class*="date"]')
        pub_date = date_el[0].attrib.get("datetime", "") if date_el and hasattr(date_el[0], "attrib") else ""
        pub_date = pub_date[:10] if pub_date else "N/A"

        # 讚數
        upvote_el = item.css('[class*="upvote"]') or item.css('[class*="like"]')
        upvotes   = 0
        if upvote_el:
            m = re.search(r'\d+', selector_text(upvote_el))
            upvotes = int(m.group()) if m else 0

        # 摘要
        abs_el   = item.css('p[class*="abstract"]') or item.css('p.line-clamp-3')
        abstract = selector_text(abs_el)

        results.append({
            "title":       title,
            "authors":     authors,
            "authors_complete": bool(authors) and len(authors) == len(authors_el),
            "authors_truncated": len(authors_el) > 5,
            "arxiv_id":    arxiv_id,
            "published":   pub_date,
            "upvotes":     upvotes,
            "summary":     abstract,
            "abstract":    abstract,
            "ai_summary":  "",
            "keywords":    [],
            "github":      "",
            "github_stars": 0,
            "thumbnail":   "",
            "arxiv_url":   f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            "hf_url":      f"https://huggingface.co/papers/{arxiv_id}" if arxiv_id else "",
            "pdf_url":     ARXIV_PDF_URL.format(arxiv_id=arxiv_id) if arxiv_id else "",
        })

    print(f"  ✅ [Scrapling] 找到 {len(results)} 筆")
    return {"total": len(results), "results": results}


def save_json(results: list, label: str):
    """儲存搜尋結果為 JSON。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_label = "".join(c if c.isalnum() else "_" for c in label)[:40]
    filepath   = OUTPUT_DIR / f"hf_{safe_label}.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{filepath}")


def main():
    parser = argparse.ArgumentParser(
        description="Hugging Face Papers 搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（HF API）    : python hf_search.py -q "LoRA fine-tuning"
  Scrapling（獨立） : python hf_search.py -q "LoRA" --scrapling

使用範例：
  搜尋關鍵字         : python hf_search.py -q "LoRA fine-tuning"
  今日精選           : python hf_search.py --daily
  下載 PDF           : python hf_search.py -q "diffusion model" -n 5 --download
  儲存 JSON          : python hf_search.py -q "transformer" --save
  Scrapling 搜尋+下載: python hf_search.py -q "LoRA" --scrapling --download
        """
    )
    parser.add_argument("--query",    "-q", default=None,          help="搜尋關鍵字")
    parser.add_argument("--daily",    "-D", action="store_true",   help="取得今日精選論文")
    parser.add_argument("--count",    "-n", type=positive_int, default=10,  help="回傳筆數（預設 10，最大 50）")
    parser.add_argument("--download", "-d", action="store_true",   help="下載 PDF（ArXiv，完全免費）")
    parser.add_argument("--save",          action="store_true",    help="儲存結果為 JSON")
    parser.add_argument("--scrapling",     action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 直接爬取 HF Papers 頁面）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Supported count maximum: 50. --daily is API-only. Single-article metadata uses API; --scrapling requires --download. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "hf_search")

    if not args.query and not args.daily:
        parser.error("請指定 --query 或 --daily")

    if args.daily:
        print(f"\n📅 取得 Hugging Face 今日精選論文（{args.count} 筆）")
        data  = get_daily_papers(count=args.count)
        label = f"daily_{datetime.now().strftime('%Y%m%d')}"
    elif args.scrapling:
        print(f"\n🔍 [Scrapling 模式] 搜尋 HF Papers：「{args.query}」（{args.count} 筆）")
        data  = search_scrapling(args.query, count=args.count)
        label = args.query
    else:
        print(f"\n🔍 [HF API 模式] 搜尋 Hugging Face Papers：「{args.query}」（{args.count} 筆）")
        data  = search_hf_papers(args.query, count=args.count)
        label = args.query

    print_results(data)

    if args.save:
        save_json(data["results"], label)

    if args.download:
        print(f"\n📥 開始下載 PDF（ArXiv 公開版，儲存至 {OUTPUT_DIR}/）\n")
        success = 0
        for r in data["results"]:
            if download_pdf(r["arxiv_id"], r["title"], OUTPUT_DIR):
                success += 1
        print(f"\n✅ 下載完成：{success}/{len(data['results'])} 篇")


if __name__ == "__main__":
    run_cli(main)
