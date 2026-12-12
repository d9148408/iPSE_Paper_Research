# Database CLI Reference

Examples below show script names for readability. For any agent integration, run the installed scripts by absolute path from the desired output directory:

```bash
python "<SCRIPT_DIR>/arxiv_download.py" -q "large language model" -n 10 --download
```

Most scripts create their `<database>_papers/` folder under the current working directory. All providers support `--output-dir`, `--manifest`, and bibliography exports.

## 1. ArXiv — `arxiv_download.py` → `arxiv_papers/`
Default and `--api` both use the bounded official Atom API. The legacy Python `search_arxiv_lib` entrypoint delegates to this same route; no independent SDK retry layer is used. Query count is limited to 100.
```bash
python arxiv_download.py -q "large language model" -n 10 --download
python arxiv_download.py --category cs.LG -n 10 --download
python arxiv_download.py -q "LoRA" --category cs.CL -n 5
python arxiv_download.py --arxiv-id 2106.09685 --download
python arxiv_download.py -q "diffusion model" --year 2024
python arxiv_download.py -q "transformer" --api --download    # XML API mode
python arxiv_download.py -q "BERT" --scrapling --download
```

## 2. Elsevier — `elsevier_search.py` → `elsevier_papers/`
API mode requires `ELSEVIER_API_KEY`; full text depends on article rights and service entitlement. PII stays separate from DOI and can use the native PII retrieval route. When the PDF reply is first-page-only, a DOI download requests the full-text XML (`view=FULL`) and saves `<name>.xml`, `<name>.xml.json` and an HTML reading copy `<name>.html` without figures (see SKILL.md, Elsevier full-text XML). Requesters without entitlement receive HTTP 400 for that view.
```bash
python elsevier_search.py -q "deep learning" -n 5 --download
python elsevier_search.py -q "TITLE(neural network) AND SRCTITLE(Neurocomputing)" -n 5 --download
python elsevier_search.py --doi 10.1016/j.neucom.2023.01.001 --download
python elsevier_search.py -q "transformer" --scrapling
```
Scopus syntax: `TITLE()`, `AUTHOR()`, `SRCTITLE()`, `DOCTYPE(ar)`, `PUBYEAR > 2022`

## 3. IEEE Xplore — `ieee_search.py` → `ieee_papers/`
PDF access depends on OA status and applicable entitlement; verified OA fallback is available.
```bash
python ieee_search.py -q "convolutional neural network" -n 5 --download
python ieee_search.py -q "federated learning AND year:2023" -n 10      # ⚠️ 無 --year 旗標，請用查詢語法
python ieee_search.py --doi 10.1109/TPAMI.2023.3247392 --download
python ieee_search.py -q "GAN" --scrapling
```

## 4. Hugging Face Papers — `hf_search.py` → `hf_papers/`
PDFs are all free (linked to ArXiv).
```bash
python hf_search.py -q "LoRA fine-tuning" -n 5 --download
python hf_search.py --daily -n 10                     # today's trending papers
python hf_search.py -q "diffusion" --scrapling --download
```

## 5. Semantic Scholar — `s2_search.py` → `s2_papers/`
Optional `S2_API_KEY`; `--anonymous` bypasses it without editing configuration. A key 403 may transition to anonymous within the total attempt limit. Relevance uses `/paper/search`; `--sort citations` uses bulk. Exhausted 429 retries record a deadline and fail explicitly, or use opt-in `--fallback-sources` with real source attribution. See [S2 details](s2-api.md).
```bash
python s2_search.py -q "BERT pre-training" -n 5 --download
python s2_search.py --doi 10.18653/v1/N19-1423 --download
python s2_search.py -q "GPT language model" --year 2020 -n 10
python s2_search.py -q "attention mechanism" --scrapling
```

## 6. Unpaywall — `unpaywall.py` → `oa_papers/`
Best used as a fallback when other scripts fail to find OA PDF.
```bash
python unpaywall.py --doi 10.1038/s41586-021-03819-2 --download
python unpaywall.py --doi 10.1016/j.cell.2021.01.048   # check OA status
python unpaywall.py --doi-list dois.txt --download           # batch mode (--doi-list, NOT --batch)
```
OA types: 🥇 Gold · 🟢 Green · 🔵 Hybrid · 🟤 Bronze · 🔒 Closed

Unpaywall author import accepts supplied `raw_author_name` and legacy `given`/`family`/`name` slots without splitting individual or collective names. Raw response metadata is retained in `provider_record`; empty or unusable slots and explicit truncation keep `authors_complete` false. Missing first-author slots are retained in PDF expectations so a later author does not become first-author evidence. Canonical exports omit empty slots.

The official [data format](https://unpaywall.org/data-format) marks `z_authors` deprecated and potentially stale (checked 2026-12-04). A complete import does not establish that the list is current. Use the existing OpenAlex DOI lookup to cross-check when author freshness matters; this toolkit does not silently call another provider while importing Unpaywall metadata.

## 7. ACL Anthology — `acl_search.py` → `acl_papers/`
Public PDFs are available for NLP papers; check each paper’s license. Both legacy and modern Anthology IDs are supported.
```bash
python acl_search.py -q "named entity recognition" -n 10 --download
python acl_search.py -q "machine translation" --venue emnlp --year 2023 -n 5 --download
python acl_search.py -q "sentiment analysis" --venue acl --year 2023 --download
```
Supported venues: ACL · EMNLP · NAACL · EACL · COLING · Findings · CoNLL · SemEval · TACL · CL

Two-stage search: event listing (1 req) → title filter → detail fetch (hits only)

## 8. Springer Nature — `springer_search.py` → `springer_papers/`
Configure `SPRINGER_OA_API_KEY` or `SPRINGER_META_API_KEY` for the corresponding API mode. No credentials are included. Without `--oa`, `--meta` or `--scrapling`, a search uses the OA API when an OA key is configured, otherwise the Meta API when only a Meta key is configured, otherwise Crossref.
```bash
python springer_search.py -q "deep learning" -n 5 --download          # OA API, else Meta API, else Crossref
python springer_search.py -q "deep learning medical" --oa --download   # OA API (free PDFs)
python springer_search.py -q "federated learning" --meta -n 10         # Meta API (all)
python springer_search.py --doi 10.1007/s10462-023-10466-8 --download
python springer_search.py -q "neural network" --scrapling --download
```
OA API URL: `https://api.springernature.com/openaccess/json`
API modes ask `keyword:"…"` first, then the phrase, then all words, because the basic plan cannot sort by relevance; a notice marks loose full-text matches. Quotes, field constraints and boolean operators are sent unchanged. `--year` uses `datefrom:`/`dateto:`.
Abstract field: `{"h1":"Abstract","p":"..."}` — script auto-unpacks `"p"` key

## 9. PubMed / NCBI — `pubmed_search.py` → `pubmed_papers/`
`NCBI_API_KEY` is optional; configure your own key to use the higher account rate limit. PMC OA PDF availability depends on the article and dataset. A PMC version kept only as JATS XML (for example a TDM-licensed NIH author manuscript) is saved as `<name>.xml`, `<name>.xml.json` and an HTML reading copy without figures (see SKILL.md, PMC JATS XML).
```bash
python pubmed_search.py -q "large language model clinical NLP" -n 5 --download
python pubmed_search.py --pmid 37378672 --download
python pubmed_search.py -q "BERT biomedical" --year 2021 -n 5 --pmc-only --download
python pubmed_search.py -q "COVID-19 treatment" --scrapling --download
```
PMC PDFs use the official NLM Cloud dataset, validate DOI/PMCID and source MD5, and record version/license. No PMC website challenge solver is used.
`--pmc-only` searches the PMC subset; it does not guarantee that every record has a downloadable OA PDF. Structured abstracts preserve all sections.

## 10. Wiley — `wiley_search.py` → `wiley_papers/`
Configure your own `WILEY_TDM_TOKEN` when using the TDM route. TDM covers journals only (not book chapters).
```bash
python wiley_search.py -q "machine learning materials science" -n 5 --download
python wiley_search.py --doi 10.1002/jcc.27492 --download
python wiley_search.py -q "engineering optimization" --scrapling --download
```
DOI prefixes: `10.1002/` (main) · `10.1111/` (Blackwell)
A TDM 403 is an access rejection; do not infer an unconditional token/IP entitlement. OA download success alone does not validate the token.

## 11. Taylor & Francis — `tandf_search.py` → `tandf_papers/`
PDF access depends on OA status and applicable entitlement; verified OA fallback is available. Configure your own `TANDF_API_KEY` if using the TDM route.
```bash
python tandf_search.py -q "structural health monitoring" -n 5 --download
python tandf_search.py --doi 10.1080/01495739.2024.2441200 --download
python tandf_search.py -q "data science statistics" --save
python tandf_search.py -q "civil engineering AI" --scrapling --download
```
Keyword search covers DOI prefixes `10.1080/` (T&F) and `10.1201/` (CRC Press). A `--doi` request is also accepted for `10.4324/` (Routledge) and `10.3109/` (former Informa Healthcare).

## 12. CORE — `core_search.py` → `core_papers/`
`CORE_API_KEY` is optional. Metadata acceptance does not establish expiry or a grace period. OA status is unknown unless supported by article-specific evidence.
Use documented CORE download locations and authenticated `/v3/outputs/{output_id}/download`; do not substitute a work ID.
```bash
python core_search.py -q "federated learning privacy" -n 10 --download
python core_search.py -q "natural language processing" --year 2023 -n 5 --download
python core_search.py --doi 10.18653/v1/w19-1905 --download
python core_search.py -q "medical imaging AI" --scrapling --download
```
API: `GET /v3/search/works?q=...`; follow actual account quota and rate-limit response headers.
PDF candidates: `downloadUrl`, actual output references, repository links; failed direct retrieval can use verified Unpaywall/PMC OA fallback.

## 13. Google Scholar — `gscholar_search.py` → `gscholar_papers/`
scholarly mode uses request delays but may still face CAPTCHA. Optional `SERPAPI_KEY` follows the account quota.
```bash
python gscholar_search.py -q "attention is all you need" -n 5 --download
python gscholar_search.py --title "BERT: Pre-training of Deep Bidirectional Transformers" --download
python gscholar_search.py -q "federated learning" --year 2022 -n 10
python gscholar_search.py -q "GAN image synthesis" --scrapling --download
# Configure SERPAPI_KEY in the designated existing .env file.
python gscholar_search.py -q "large language model" -n 20  # SerpAPI mode
```
PDF download uses HTTP(S) links only. DOI-less ArXiv fallback requires a unique exact normalized title/year/first-author match; ambiguous matches fail.

## 14. GitHub — `github_search.py`
```bash
python github_search.py -q "arxiv in:readme language:Python" -n 10 --save
```
Searches repositories through the REST API; count <= 100, optional GITHUB_TOKEN. No paper PDF route.

## Shared verification

Read SKILL.md for v3 PDF evidence, publication-version filters, limits, batch resume, and common exports. Provider-specific modes above retain their argument contracts. Shared APIs never treat an HTTP success alone as verified PDF content.

## 15–16. Crossref and OpenAlex — metadata discovery

`crossref_search.py` and `openalex_search.py` support general keyword and DOI metadata lookup, year/sort controls and standard exports. They do not implement `--download`; OA URLs are hints, not verified PDF artifacts. Use the existing DOI download providers after discovery. See [discovery.md](discovery.md) for limits, optional settings, anonymous mode and examples. `paper_research.py --capabilities` and `--plan` provide offline route/configuration checks for all 16 sources.
