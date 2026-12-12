"""
PubMed / NCBI 搜尋與下載工具

搜尋模式（三種，PDF 均使用 NLM Cloud / DOI OA 備援）：
  1. E-utilities API  （預設；NCBI 官方免費 API，無需 API Key）
  2. NCBI API Key 模式（在專用 .env 設定 NCBI_API_KEY 後自動切換；速率 10 req/s）
  3. Scrapling 模式   （加 --scrapling；StealthyFetcher 爬取 PubMed 網頁
                        + NLM PMC Cloud PDF（依賴官方 metadata））

速率限制：
  無 API Key：最多 3 req/s
  有 API Key：最多 10 req/s（免費申請：https://www.ncbi.nlm.nih.gov/account/）

PDF 下載來源（優先順序）：
  1. PubMed Central（PMC）Open Access 全文 PDF（完全免費）
     - NLM PMC Cloud：核對 PMCID、DOI、版本與來源 MD5
  2. DOI → Unpaywall OA 備援

使用方式：
    # 預設模式（E-utilities）
    python pubmed_search.py -q "deep learning diagnosis" -n 10
    python pubmed_search.py -q "LLM clinical" --year 2024 --download
    python pubmed_search.py --pmid 39185428
    python pubmed_search.py -q "COVID-19" --pmc-only --download
    python pubmed_search.py -q "neural network" --download --save

    # Scrapling 模式（StealthyFetcher 爬蟲，以官方 metadata 補齊）
    python pubmed_search.py -q "BERT biomedical" --scrapling
    python pubmed_search.py -q "LLM" --scrapling --download
    python pubmed_search.py -q "transformer" --scrapling --year 2024 --save

專用 .env 設定：
    NCBI_API_KEY   - NCBI API Key（可選；設定後自動升速）
    NCBI_EMAIL     - 使用者在專用設定檔填寫的聯絡信箱
"""

from research_common import download_pmc_pdf, download_pmc_xml, download_oa_fallback
import fulltext_store
from research_cli import add_common_arguments, configure_common, capture_records, STATE
from research_common import (selector_text, validate_count, positive_int, validate_cli, validate_search_page, require_doi, normalize_doi, arxiv_identity, atom_root, safe_session_get, record_unavailable, RECOVERABLE_ERRORS, ResearchError, safe_get, safe_post, safe_error, retry_delay,
                             pdf_path, cached_pdf, save_pdf, checked_download, run_cli, RetryDeferred)
import os
import re
import sys
import json
import time
import unicodedata
import argparse
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
from env_loader import load_env

# ─── 常數設定 ─────────────────────────────────────────────────────────────────

load_env(strict=False)  # reported by configure_common
NCBI_API_KEY  = os.environ.get("NCBI_API_KEY", "")
NCBI_EMAIL    = os.environ.get("NCBI_EMAIL", "")

ESEARCH_URL   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL    = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
ELINK_URL     = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
PMC_PDF_URL   = "https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/"

OUTPUT_DIR    = Path("pubmed_papers")

# 無 Key：3 req/s；有 Key：10 req/s
RATE_DELAY    = 0.15 if NCBI_API_KEY else 0.35

# ─── 工具函數 ─────────────────────────────────────────────────────────────────

def _ncbi_params(extra: dict) -> dict:
    """加入 API Key / email 的共用 NCBI 參數。"""
    p = {"email": NCBI_EMAIL, "tool": "code_A_pubmed_search"}
    if NCBI_API_KEY:
        p["api_key"] = NCBI_API_KEY
    p.update(extra)
    return p


def _get(url: str, params: dict, retries: int = 3) -> requests.Response | None:
    """帶自動退避重試的 GET 請求。"""
    for attempt in range(retries):
        try:
            r = safe_get(url, params=params, timeout=20)
            if r.status_code == 429:
                wait = 5 * (attempt + 1)
                print(f"  ⚠️  Rate limit，等待 {wait}s...")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r
        except RetryDeferred:
            raise  # The shared HTTP layer already spent the retry budget.
        except RECOVERABLE_ERRORS as e:
            if attempt == retries - 1:
                raise ResearchError("NCBI request failed: " + safe_error(e)) from None
            time.sleep(2)
    raise ResearchError("NCBI request exhausted its retry limit")


def _el_text(el) -> str:
    """提取 XML element 的完整文字內容（含子標籤）。"""
    if el is None:
        return ""
    return "".join(el.itertext()).strip()

# Words that carry no topic of their own; NCBI ignores most of them anyway.
_FILLER = {"and", "or", "not", "a", "an", "the", "of", "in", "on", "for", "to", "with", "by", "at",
           "from", "as", "is", "are", "was", "were", "be", "it", "its", "this", "that", "into", "via"}


def _words(text, topic=False) -> set:
    """Comparable words; with topic=True only the untagged words of a query.

    A tagged term such as 2020[dp], review[pt] or humans[mh] is a filter, not
    the subject being searched for.
    """
    text = str(text)
    if topic:
        text = re.sub(r'"[^"]*"\s*\[[^\]]*\]|[^\s()"]+\[[^\]]*\]', " ", text)
    text = unicodedata.normalize("NFKD", re.sub(r"\[[^\]]*\]", " ", text).casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return set(re.findall(r"[^\W_]+", text)) - (_FILLER if topic else set())


def _unused_terms_change_query(query: str, unused, quoted=()) -> bool:
    """Would NCBI's matches for the rest of the query answer a different question?

    An unusable field tag drops a restriction, possibly one this tool added such
    as the year; and when no topic word of the user's query is left, the matches
    are for the filters alone. A dropped word among others only narrows less.
    """
    if not isinstance(unused, dict):
        return True
    if unused.get("fieldsnotfound"):
        return True
    phrases = unused.get("phrasesnotfound") or []
    phrases = [*(phrases if isinstance(phrases, list) else [phrases]), *quoted]
    return not (_words(query, topic=True) - set().union(*(_words(phrase) for phrase in phrases)))


# ─── 搜尋（E-utilities API 模式）─────────────────────────────────────────────

@validate_count
def search_pubmed(query: str, count: int = 10,
                  year: str = None, pmc_only: bool = False) -> list[str]:
    """
    esearch：回傳 PMID 列表。
    year 可為單一年份 "2024" 或範圍 "2022-2024"。
    pmc_only=True 時只搜尋 PMC 有全文的論文。
    """
    q = query
    if year:
        if "-" in str(year):
            start, end = str(year).split("-")
            q += f" AND {start}[PDAT]:{end}[PDAT]"
        else:
            q += f" AND {year}[PDAT]"
    if pmc_only:
        q += ' AND "pubmed pmc"[sb]'

    params = _ncbi_params({
        "db":      "pubmed",
        "term":    q,
        "retmax":  count,
        "retmode": "json",
        "sort":    "relevance",
    })
    r = _get(ESEARCH_URL, params)
    if not r:
        return []
    data  = r.json()
    if not isinstance(data, dict) or not isinstance(data.get("esearchresult"), dict):
        raise ResearchError("PubMed esearch response has no result envelope")
    result = data["esearchresult"]
    if result.get("ERROR"):
        raise ResearchError("PubMed esearch returned provider errors")
    # "errorlist" names query words or field tags NCBI could not use; it still
    # answers with the matches for the rest of the query.
    unused = result.get("errorlist")
    unused = {key: value for key, value in unused.items() if value} if isinstance(unused, dict) else unused
    # A quoted phrase NCBI cannot find is only a warning, yet it is dropped too.
    warnings = result.get("warninglist")
    quoted = warnings.get("quotedphrasesnotfound") if isinstance(warnings, dict) else None
    quoted = [phrase for phrase in quoted if isinstance(phrase, str) and phrase] if isinstance(quoted, list) else []
    if (unused or quoted) and _unused_terms_change_query(query, unused or {}, quoted):
        dropped = {**(unused if isinstance(unused, dict) else {"errorlist": unused} if unused else {}),
                   **({"quotedphrasesnotfound": quoted} if quoted else {})}
        raise ResearchError("PubMed could not use the query terms or field filters "
                            + safe_error(dropped) + "; its matches would not answer the query")
    if unused:
        print("  ⚠️  PubMed 有部分查詢詞或欄位無法使用，結果依其餘條件：" + safe_error(unused))
        if STATE:
            STATE.setdefault("provider_evidence", {}).setdefault("pubmed", {})["query_not_found"] = unused
    ids = result.get("idlist")
    if not isinstance(ids, list) or any(not isinstance(value, str) or not value.isdigit() for value in ids):
        raise ResearchError("PubMed esearch response requires an idlist of numeric PMID strings")
    count_value = result.get("count")
    if (not isinstance(count_value, (str, int)) or isinstance(count_value, bool)
            or not str(count_value).isdigit()):
        raise ResearchError("PubMed esearch response requires a nonnegative count")
    total = int(count_value)
    if total < len(ids) or (total > 0 and not ids):
        raise ResearchError("PubMed esearch count and returned idlist are inconsistent")
    print(f"  🔍 共找到 {total} 筆，取回 {len(ids)} 筆 PMID")
    time.sleep(RATE_DELAY)
    return ids


def fetch_details(pmids: list[str], allow_missing: bool = False) -> list[dict]:
    """
    efetch：批次取得文章詳情（XML 解析）。
    每次最多 100 筆，超過自動分批。
    allow_missing: a requested PMID that efetch does not return is "not found"
    (single-article lookup) rather than an inconsistent response.
    """
    results = []
    for i in range(0, len(pmids), 100):
        batch  = pmids[i:i + 100]
        params = _ncbi_params({
            "db":      "pubmed",
            "id":      ",".join(batch),
            "retmode": "xml",
            "rettype": "abstract",
        })
        r = _get(EFETCH_URL, params)
        if not r:
            continue
        parsed = _parse_pubmed_xml(r.text, previous=results)
        returned = {paper["pmid"] for paper in parsed}
        if not returned <= set(batch) or (returned != set(batch) and not allow_missing):
            raise ResearchError("PubMed efetch response has missing or unexpected requested PMIDs")
        results.extend(parsed)
        time.sleep(RATE_DELAY)
    return results


def _authors(author_list):
    """Given Family names plus whether every supplied slot was usable."""
    authors = []
    for auth in author_list if author_list is not None else []:
        last = _el_text(auth.find("LastName"))
        fore = _el_text(auth.find("ForeName")) or _el_text(auth.find("Initials"))
        coll = _el_text(auth.find("CollectiveName"))
        if last:
            authors.append(f"{fore} {last}".strip())
        elif coll:
            authors.append(coll)
    complete = (bool(authors) and len(authors) == len(author_list)
                and author_list.get("CompleteYN") != "N")
    return authors, complete


def _abstract(parent):
    sections = []
    for section in parent.findall("Abstract/AbstractText"):
        text = _el_text(section)
        label = section.get("Label") or section.get("NlmCategory")
        if text:
            sections.append(f"{label}: {text}" if label else text)
    return "\n\n".join(sections)


def _parse_book(entry):
    """Book chapters (StatPearls, GeneReviews) use their own envelope."""
    document = entry.find("BookDocument")
    if document is None:
        raise ResearchError("PubMed book record lacks BookDocument")
    pmid = _el_text(document.find("PMID"))
    book = _el_text(document.find("Book/BookTitle"))
    title = _el_text(document.find("ArticleTitle")) or book
    if not pmid.isdigit() or not title:
        raise ResearchError("PubMed book record lacks a valid PMID or title")
    lists = document.findall("AuthorList") + document.findall("Book/AuthorList")
    authors, complete = _authors(next((a for a in lists if a.get("Type") != "editors"), None))
    ids = {e.get("IdType"): _el_text(e) for e in
           document.findall("ArticleIdList/ArticleId") + entry.findall("PubmedBookData/ArticleIdList/ArticleId")}
    pmc_id = ids.get("pmc", "")
    return {"pmid": pmid, "title": title, "authors": authors, "authors_complete": complete,
            "journal": book or "N/A", "year": _el_text(document.find("Book/PubDate/Year")),
            "doi": ids.get("doi", ""), "pmc_id": pmc_id, "abstract": _abstract(document),
            "keywords": [], "mesh": [], "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "pmc_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc_id}/" if pmc_id else "",
            "pdf_url": PMC_PDF_URL.format(pmcid=pmc_id) if pmc_id else "",
            "provider_record": {"xml": ET.tostring(entry, encoding="unicode")}}


def _parse_pubmed_xml(xml_text: str, previous=()) -> list[dict]:
    """解析 PubMed efetch XML，提取論文完整資訊。

    One malformed article does not discard the others: usable rows stay in the
    run's exports and the bad ones are listed as indexed metadata_errors.
    """
    papers, errors = [], []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ResearchError("PubMed XML parse failed: " + safe_error(e)) from None

    if root.tag != "PubmedArticleSet" or root.find(".//ERROR") is not None:
        raise ResearchError("PubMed returned an error envelope or unknown XML root")
    for index, article in enumerate(e for e in root.iter() if e.tag in ("PubmedArticle", "PubmedBookArticle")):
        try:
            papers.append(_parse_book(article) if article.tag == "PubmedBookArticle" else _parse_article(article))
        except (ResearchError, AttributeError, TypeError, ValueError) as error:
            pmid = _el_text(article.find("MedlineCitation/PMID")) or _el_text(article.find("BookDocument/PMID"))
            errors.append({"index": len(previous) + index, "kind": "invalid_item",
                           "error_type": type(error).__name__, "message": safe_error(error),
                           **({"identifiers": {"pmid": pmid}} if pmid else {})})
    if errors:
        if STATE:
            evidence = STATE.setdefault("provider_evidence", {}).setdefault("pubmed", {})
            evidence.setdefault("metadata_errors", []).extend(errors)
            capture_records([*previous, *papers], "pubmed_search")
        raise ResearchError(f"pubmed_search: {len(errors)} invalid metadata item(s); "
                            f"{len(previous) + len(papers)} usable record(s) retained")
    return papers


def _parse_article(article):
    """One PubmedArticle; raises for a record without a usable PMID or title."""
    medline = article.find("MedlineCitation")
    if medline is None:
        raise ResearchError("PubMed article lacks MedlineCitation")
    art     = medline.find("Article")
    if art is None:
        raise ResearchError("PubMed article lacks Article")

    pmid_el = medline.find("PMID")
    pmid    = _el_text(pmid_el)

    # Some records carry only the original-language title.
    title    = _el_text(art.find("ArticleTitle")) or _el_text(art.find("VernacularTitle"))
    if not pmid or not pmid.isdigit() or not title:
        raise ResearchError("PubMed article lacks a valid PMID or title")

    authors, authors_complete = _authors(art.find("AuthorList"))

    abstract = _abstract(art)

    journal_el = art.find("Journal/Title")
    journal    = _el_text(journal_el) or "N/A"

    # The issue date wins over the electronic date, in either of its forms.
    pub_date = ""
    for path in ["Journal/JournalIssue/PubDate/Year",
                  "Journal/JournalIssue/PubDate/MedlineDate",
                  "ArticleDate/Year"]:
        el = art.find(path)
        year = re.search(r"\b(\d{4})\b", el.text or "") if el is not None else None
        if year:
            pub_date = year[1]
            break

    doi = ""
    for id_el in art.findall("ELocationID"):
        if id_el.attrib.get("EIdType") == "doi":
            doi = id_el.text.strip() if id_el.text else ""
            break
    if not doi:
        for id_el in article.findall("PubmedData/ArticleIdList/ArticleId"):
            if id_el.attrib.get("IdType") == "doi":
                doi = id_el.text.strip() if id_el.text else ""
                break

    pmc_id = ""
    for id_el in article.findall("PubmedData/ArticleIdList/ArticleId"):
        if id_el.attrib.get("IdType") == "pmc":
            pmc_id = id_el.text.strip() if id_el.text else ""
            break

    keywords = [kw.text.strip()
                for kw in medline.findall(".//Keyword")
                if kw.text][:10]
    mesh = [m.find("DescriptorName").text.strip()
            for m in medline.findall(".//MeshHeading")
            if m.find("DescriptorName") is not None][:8]

    return {
        "pmid":       pmid,
        "title":      title,
        "authors":    authors,
        "authors_complete": authors_complete,
        "journal":    journal,
        "year":       pub_date,
        "doi":        doi,
        "pmc_id":     pmc_id,
        "abstract":   abstract,
        "keywords":   keywords,
        "mesh":       mesh,
        "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "pmc_url":    f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc_id}/" if pmc_id else "",
        "pdf_url":    PMC_PDF_URL.format(pmcid=pmc_id) if pmc_id else "",
        "provider_record": {"xml": ET.tostring(article, encoding="unicode")},
    }


def fetch_single(pmid: str) -> dict | None:
    """查詢單篇 PMID。"""
    results = fetch_details([pmid], allow_missing=True)
    return results[0] if results else None


def get_pmc_id(pmid: str) -> str:
    """透過 elink 取得 PMID 對應的 PMC ID。"""
    params = _ncbi_params({
        "dbfrom":  "pubmed",
        "db":      "pmc",
        "id":      pmid,
        "retmode": "json",
    })
    r = _get(ELINK_URL, params)
    try:
        data = r.json()
        # NCBI reports a broken link service inside an HTTP 200 reply.
        if data.get("ERROR"):
            raise ResearchError("NCBI link service reported an error")
        linkset = data["linksets"][0]
        if linkset.get("ERROR"):
            raise ResearchError("NCBI link service reported an error")
        for links in linkset.get("linksetdbs", []):
            # Other link names list citing or referenced articles, not this one.
            if links.get("linkname") == "pubmed_pmc" and links["links"]:
                return f"PMC{links['links'][0]}"
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        raise ResearchError("NCBI link lookup returned an unreadable reply") from None
    return ""

# ─── Scrapling 模式（以官方 metadata 補齊）───────────────────────────────────────────────

@validate_count
def search_scrapling(query: str, count: int = 10,
                     year: str = None, pmc_only: bool = False) -> list[dict]:
    """
    使用 Scrapling StealthyFetcher 直接爬取 PubMed 搜尋頁面。
    搜尋頁使用 Scrapling，詳細 metadata 仍使用 NCBI E-utilities。
    搜尋後依 PMID 用 efetch 更新完整作者、摘要及其他 metadata，保留兩路來源。

    需事先安裝：pip install 'scrapling[fetchers]' && scrapling install
    """
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        raise ResearchError("Scrapling 未安裝；請安裝 scrapling[fetchers] 並執行 scrapling install") from None

    q = query
    if year:
        if "-" in str(year):
            start, end = str(year).split("-")
            q += f" AND {start}:{end}[dp]"
        else:
            q += f" AND {year}[dp]"
    if pmc_only:
        q += ' AND "pubmed pmc"[sb]'

    params = urllib.parse.urlencode({"term": q})
    url    = f"https://pubmed.ncbi.nlm.nih.gov/?{params}&format=abstract"

    print(f"  🌐 [Scrapling] StealthyFetcher → {url}")
    try:
        page = StealthyFetcher.fetch(
            url, headless=True, network_idle=True, timeout=30000
        )
    except RECOVERABLE_ERRORS as e:
        raise ResearchError("PubMed Scrapling：" + safe_error(e)) from None
    validate_search_page(page)

    # PubMed 搜尋結果 selectors
    # 新版 PubMed（abstract 格式）: article.article-overview
    # 舊版格式 fallback: article.full-docsum
    items = (
        page.css("article.article-overview") or
        page.css("article.full-docsum") or
        page.css(".docsum-content") or
        page.css("[class*='docsum']")
    )

    if not items:
        print("  ⚠️  Scrapling：找不到搜尋結果（PubMed 可能更新了 HTML 結構）")
        print(f"  ℹ️  頁面標題：{page.css('title::text').get() or '(無)'}")
        validate_search_page(page, empty=True)
        return []

    results = []
    pmids_found = []

    for item in list(items)[:count]:
        # PMID：在 a[data-article-id] 屬性中
        pmid = ""
        link_el = item.css("[data-article-id]")
        if link_el and hasattr(link_el[0], "attrib"):
            pmid  = link_el[0].attrib.get("data-article-id", "")
            title = " ".join(
                t.strip() for t in link_el[0].css("::text").getall() if t.strip()
            )
        else:
            # fallback：從 href 擷取 PMID
            link = item.css("a[href*='/']")
            if link and hasattr(link[0], "attrib"):
                m = re.search(r"/(\d+)/?$", link[0].attrib.get("href", ""))
                pmid  = m.group(1) if m else ""
            title_el = item.css("a.docsum-title") or item.css(".docsum-title")
            title    = selector_text(title_el, "").strip() if title_el else "N/A"

        # 作者：span.authors-list-item
        author_els = item.css("span.authors-list-item")
        if author_els:
            authors_list = [selector_text(a, "").strip()
                            for a in author_els if selector_text(a, "").strip()]
            authors = ", ".join(authors_list)
        else:
            authors_el = item.css(".docsum-authors") or item.css(".authors")
            authors    = selector_text(authors_el, "").strip() if authors_el else "N/A"

        # 期刊：span.citation-journal
        journal_el = item.css("span.citation-journal")
        journal    = selector_text(journal_el, "").strip() if journal_el else "N/A"

        # 年份：span.cit（格式 "2020 Feb 15;36(4):1234"）
        cit_el  = item.css("span.cit")
        cit_txt = selector_text(cit_el, "").strip() if cit_el else ""
        year_m  = re.search(r"(20\d{2}|19\d{2})", cit_txt)
        pub_year = year_m.group(1) if year_m else ""

        # DOI：span.citation-doi
        doi = ""
        doi_el = item.css("span.citation-doi")
        if doi_el:
            doi_txt = selector_text(doi_el, "").strip()
            dm = re.search(r"(10\.\d{4,9}/\S+)", doi_txt)
            doi = dm.group(1).rstrip(".") if dm else ""

        # 摘要（abstract 格式有完整摘要）
        abstract_el = (item.css(".abstract-content") or
                       item.css(".docsum-snippet") or
                       item.css("p[class*='abstract']"))
        abstract = selector_text(abstract_el, "").strip() if abstract_el else ""

        entry = {
            "pmid":       pmid,
            "title":      title or "N/A",
            "authors":    authors or "N/A",
            "authors_complete": False,  # A search-page preview cannot establish completeness.
            "journal":    journal,
            "year":       pub_year,
            "doi":        doi,
            "pmc_id":     "",
            "abstract":   abstract,
            "keywords":   [],
            "mesh":       [],
            "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
            "pmc_url":    "",
            "pdf_url":    "",
        }
        results.append(entry)
        if pmid:
            pmids_found.append(pmid)

    print(f"  ✅ [Scrapling] 爬取 {len(results)} 筆")

    # Prefer authoritative details only for the matching PMID; retain the HTML preview.
    if pmids_found:
        print(f"  🔄 [Scrapling] 補查 efetch 詳情（{len(pmids_found)} 筆）...")
        detailed = fetch_details(pmids_found)
        detail_map = {p["pmid"]: p for p in detailed}
        for entry in results:
            d = detail_map.get(entry["pmid"])
            if d:
                source_metadata = {"pubmed_html": dict(entry), "pubmed_efetch": d}
                for field in ("title", "authors", "authors_complete", "abstract", "journal",
                              "year", "doi", "pmc_id", "pmc_url", "pdf_url", "keywords", "mesh"):
                    if field in d:
                        entry[field] = d[field]
                entry["source_metadata"] = source_metadata

    oa = sum(1 for p in results if p.get("pmc_id"))
    print(f"  ✅ [Scrapling] PMC 全文候選：{oa}/{len(results)} 篇")
    return results

# ─── PDF 下載 ─────────────────────────────────────────────────────────────────

def _safe_filename(title: str, pmid: str = "") -> str:
    prefix = f"PMID{pmid}_" if pmid else ""
    safe   = "".join(c if c.isalnum() or c in " -_()" else "_" for c in title)[:70]
    return f"{prefix}{safe}"


@checked_download
def download_pdf(paper: dict, output_dir: Path) -> bool:
    """
    【一般模式】下載 PMC OA PDF。
    優先順序：PMC OA → Unpaywall 備援。
    使用官方 NLM Cloud metadata，逐篇核對 OA 與 DOI。
    """
    title  = paper.get("title", "unknown")
    pmc_id = paper.get("pmc_id", "")
    doi    = paper.get("doi", "")
    pmid   = paper.get("pmid", "")

    output_dir.mkdir(parents=True, exist_ok=True)
    identity = "pmid:" + (paper.get("pmid") or paper.get("doi") or paper.get("pmc_id") or "")
    filepath = pdf_path(output_dir, title, identity)

    if cached_pdf(filepath):
        print(f"    ✅ 已存在：{filepath.name}")
        return True
    if fulltext_store.cached_fulltext(filepath, identity):
        return True

    # ── 方案 1：PMC OA PDF ──
    if pmc_id:
        pdf_url = PMC_PDF_URL.format(pmcid=pmc_id)
        ref_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc_id}/"
        print(f"    ⬇️  PMC OA：{title[:55]}...")
        if download_pmc_pdf(pmc_id, filepath, expected_doi=doi):
            return True
        # NLM keeps some versions, such as TDM-licensed author manuscripts, as XML only.
        if download_pmc_xml(pmc_id, filepath, expected_doi=doi, identity=identity):
            return True

    # Shared checked_download performs the DOI-verified OA fallback once.
    print(f"    ❌ 無可用免費 PDF（PMID {pmid}，PMC：{pmc_id or '無'}）")
    return False


@checked_download
def download_pdf_scrapling(paper: dict, output_dir: Path) -> bool:
    """PMC downloads use the official Cloud service in either mode."""
    return download_pdf(paper, output_dir)


# ─── 輸出 ─────────────────────────────────────────────────────────────────────

def print_results(papers: list[dict]):
    capture_records(papers, 'pubmed_search')
    if not papers:
        print("  ⚠️  無結果")
        return
    print(f"\n{'='*70}")
    for i, p in enumerate(papers, 1):
        pmc_tag = f"[PMC:{p['pmc_id']}]" if p.get("pmc_id") else "[無 PMC]"
        oa_tag  = "PMC／PDF 候選來源" if p.get("pmc_id") or p.get("pdf_url") else "無全文連結"
        print(f"\n{i:2}. {p['title']}")
        authors = p['authors']
        print(f"    👤 {', '.join(authors) if isinstance(authors, list) else authors}")
        print(f"    📰 {p['journal']}  {p['year']}  {pmc_tag}  {oa_tag}")
        if p.get("doi"):
            print(f"    🔗 DOI: {p['doi']}")
        if p.get("pmid"):
            print(f"    🆔 PMID: {p['pmid']}  → {p['pubmed_url']}")
        if p.get("abstract"):
            ab = p["abstract"]
            print(f"    📄 {ab[:200]}…" if len(ab) > 200 else f"    📄 {ab}")
        if p.get("keywords"):
            print(f"    🏷️  {', '.join(p['keywords'][:6])}")
        if p.get("mesh"):
            print(f"    🧬 MeSH: {', '.join(p['mesh'][:5])}")
    print(f"\n{'='*70}")
    oa = sum(1 for p in papers if p.get("pmc_id") or p.get("pdf_url"))
    print(f"✅ 共 {len(papers)} 篇  |  PMC 全文候選：{oa} 篇")


def save_json(papers: list, label: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in label)[:40]
    fp   = OUTPUT_DIR / f"pubmed_{safe}.json"
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(papers, f, ensure_ascii=False, indent=2)
    print(f"\n📄 結果已儲存：{fp}")

# ─── 主程式 ───────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="PubMed / NCBI 論文搜尋與下載工具",
        formatter_class=argparse.RawTextHelpFormatter,
        epilog="""
執行模式：
  預設（E-utilities）  : python pubmed_search.py -q "deep learning diagnosis"
  NCBI API Key 模式    : 在指定 .env 設定 NCBI_API_KEY（不使用環境變數覆寫）
  Scrapling（搜尋頁 + efetch）    : python pubmed_search.py -q "LLM" --scrapling

使用範例：
  基本搜尋              : python pubmed_search.py -q "deep learning diagnosis"
  篩選年份              : python pubmed_search.py -q "LLM clinical" --year 2024
  年份範圍              : python pubmed_search.py -q "COVID" --year 2022-2024
  僅 PMC 全文候選      : python pubmed_search.py -q "neural network" --pmc-only
  下載 PDF              : python pubmed_search.py -q "BERT biomedical" --download
  單篇 PMID 查詢        : python pubmed_search.py --pmid 39185428
  Scrapling 搜尋        : python pubmed_search.py -q "LLM" --scrapling
  Scrapling 搜尋+下載   : python pubmed_search.py -q "LLM" --scrapling --download
  儲存 JSON             : python pubmed_search.py -q "transformer" --save

速率限制：
  無 NCBI API Key：最多 3 req/s
  有 NCBI API Key：最多 10 req/s（免費申請：https://www.ncbi.nlm.nih.gov/account/）
        """
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query", "-q", default=None, help="搜尋關鍵字")
    group.add_argument("--pmid",        default=None, help="單篇 PMID 查詢")

    parser.add_argument("--year",    "-y", default=None,
                        help="出版年份（如 2024 或 2022-2024）")
    parser.add_argument("--count",   "-n", type=positive_int, default=10,
                        help="回傳筆數（預設 10）")
    parser.add_argument("--pmc-only",      action="store_true",
                        help="僅搜尋 PMC 有全文的論文（授權與 PDF 可用性仍須確認）")
    parser.add_argument("--download", "-d", action="store_true",
                        help="下載 PDF（優先 PMC OA，其次 Unpaywall）")
    parser.add_argument("--save",          action="store_true",
                        help="儲存結果為 JSON")
    parser.add_argument("--scrapling",     action="store_true",
                        help="使用 Scrapling 模式（StealthyFetcher 爬取 PubMed + "
                             "NLM PMC Cloud 下載 PDF；搜尋後依賴 efetch metadata）")
    parser.epilog = (parser.epilog or "") + "\n\n" + 'Count must be positive. Search and single-article modes are exclusive. Single-article metadata uses API; --scrapling requires --download. Both PDF modes use NLM PMC Cloud; no challenge-solving route. '
    add_common_arguments(parser)
    args = parser.parse_args()
    configure_common(args, globals())
    validate_cli(parser, args, "pubmed_search")
    if args.year is not None:
        years = re.fullmatch(r"\s*([0-9]{4})(?:\s*-\s*([0-9]{4}))?\s*", args.year)
        if not years or (years[2] and years[2] < years[1]):
            parser.error("--year must be a year such as 2024 or a range such as 2022-2024")
        args.year = years[1] + ("-" + years[2] if years[2] else "")
    if args.pmid is not None:
        if not args.pmid.strip().isdigit():
            parser.error("--pmid must be a numeric PubMed ID such as 39185428")
        args.pmid = args.pmid.strip()

    mode_label = "[Scrapling 模式]" if args.scrapling else (
        f"[E-utilities {'+ API Key ' if NCBI_API_KEY else ''}模式]"
    )

    # ─── 單篇 PMID 查詢 ──────────────────────────────────────────────────────
    if args.pmid:
        print(f"\n🔍 {mode_label} 查詢 PMID：{args.pmid}\n{'='*70}")
        paper = fetch_single(args.pmid)
        if not paper:
            print("❌ 找不到該 PMID")
            if args.download:
                record_unavailable(args.pmid, reason="PMID not found")
            return
        # 若沒有 PMC ID，嘗試 elink 查詢
        if not paper.get("pmc_id"):
            try:
                paper["pmc_id"] = get_pmc_id(args.pmid)
            except ResearchError as error:
                STATE.setdefault('provider_evidence', {}).setdefault('pubmed', {})['pmc_link_lookup'] = 'failed'
                print("⚠️  PMC 連結查詢失敗，無法確認是否有全文：" + safe_error(error))
            if paper["pmc_id"]:
                paper["pmc_url"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{paper['pmc_id']}/"
                paper["pdf_url"] = PMC_PDF_URL.format(pmcid=paper["pmc_id"])
        print_results([paper])
        if args.save:
            save_json([paper], args.pmid)
        if args.download:
            print(f"\n📥 嘗試下載 PDF...\n")
            if args.scrapling:
                download_pdf_scrapling(paper, OUTPUT_DIR)
            else:
                download_pdf(paper, OUTPUT_DIR)
        return

    # ─── 關鍵字搜尋 ──────────────────────────────────────────────────────────
    pmc_tag = "（僅 PMC 全文候選）" if args.pmc_only else ""
    print(f"\n🔍 {mode_label} 搜尋 PubMed：「{args.query}」{pmc_tag}（{args.count} 筆）\n")

    if args.scrapling:
        papers = search_scrapling(args.query, count=args.count,
                                  year=args.year, pmc_only=args.pmc_only)
    else:
        pmids  = search_pubmed(args.query, count=args.count,
                               year=args.year, pmc_only=args.pmc_only)
        if not pmids:
            print("❌ 無搜尋結果")
            return
        print(f"  📋 取得詳情（{len(pmids)} 筆）...")
        papers = fetch_details(pmids)

    print_results(papers)

    if args.save:
        label = f"{args.query}_{args.year or 'allyear'}"
        save_json(papers, label)

    if args.download:
        has_target = [p for p in papers if p.get("pmc_id") or p.get("doi")]
        print(f"\n📥 開始下載 PDF（{len(has_target)}/{len(papers)} 篇有 PMC/DOI）\n"
              f"   模式：{'NLM PMC Cloud + DOI-verified OA fallback'}\n"
              f"   儲存至：{OUTPUT_DIR}/\n")
        success = 0
        for p in papers:
            if args.scrapling:
                ok = download_pdf_scrapling(p, OUTPUT_DIR)
            else:
                ok = download_pdf(p, OUTPUT_DIR)
            if ok:
                success += 1
            time.sleep(RATE_DELAY)
        print(f"\n✅ 下載完成：{success}/{len(papers)} 篇")


if __name__ == "__main__":
    run_cli(main)
