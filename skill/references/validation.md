# Repeatable validation

Run the suite from any working directory using the interpreter selected at installation:

```bash
python -X utf8 -m unittest discover -s <skill>/tests -v
python <skill>/scripts/manage_skill.py doctor
python <skill>/scripts/manage_skill.py doctor --check-runtime --check-config --capabilities
python <skill>/scripts/paper_research.py -q "process optimization" --source crossref openalex --plan
python -m pip check
```

Tests create temporary, fake configuration and block external HTTP. They do not require real API keys or edit the user's private configuration. `test_provider_regressions.py` includes fixtures for every one of the 13 standard PDF modules; its HTML/scraper fixtures require `scripts/requirements-test.txt` and are reported as skipped when those optional dependencies are missing. The portable feature suite covers configuration paths and preservation, waiting/deferred retries, streaming limits, PDF identity/version/cache evidence, multi-source merge/exports, batch failures/resume, UTF-8 child execution, and archive integrity. Preserve the actual run log, pass/fail/skip counts, interpreter version, dependency versions, and source hashes with each release.

`test_release_220.py` covers primary DOI and pinned ArXiv revision conflicts, prepared-request authentication boundaries, redirect cooldowns, actual process-tree cleanup and partial evidence, dependency-free planning, configuration diagnostics, Crossref/OpenAlex metadata contracts and exports. Tests use local dummy descendants; no real publisher processes are launched. The Windows Job Object assignment test is Windows-only; a skip on another OS does not prove that OS's process isolation or installation works.

For optional live discovery checks, use Crossref/OpenAlex keyword and exact DOI queries with `--anonymous` on OpenAlex, small counts and explicit output directories. Retain both the primary provider manifests and batch result. A service response, metadata export, OA link and validated article PDF are separate outcomes; these new metadata-only adapters do not promise PDF access. See [discovery.md](discovery.md).

## 2.2.1 repair coverage

The 17 confirmed review findings are addressed by the three `test_release_221_*.py` suites, alongside all earlier regression tests:

- Publication-header DOI conflicts include inline labels and trailing metadata, with citation controls. Original failed download attempts retain their own results before fallback success.
- Bridging strong identifiers merge every compatible connected record; conflicting identifiers/kinds remain separate. Compatible complete author lists replace incomplete lists without discarding raw sources or conflicts.
- Springer creator arrays retain comma-formatted names; Scopus first creators remain explicitly incomplete; HF summaries map to canonical abstracts. ACL native HTML retains word boundaries; PubMed Scrapling merges matched efetch author/abstract details.
- Springer/T&F/Wiley continue their bounded PDF candidate lists after ordinary 403 responses, while genuine origin retry deadlines remain enforced. Springer Meta retains supplied PDF URLs.
- Batch resume restores saved export formats/paths, including standard sibling exports from old manifests. Planning validates explicit fallback settings and capabilities. Discovery title cleanup preserves mathematical comparisons.
- Batch origin deadlines span provider aliases, fallbacks, redirects and resume without blocking unrelated origins. ArXiv requests and retries have a shared process lock and at least three-second spacing. Compact/abbreviated CLI flags obey the same single-article restrictions as long flags.

The Windows suite includes mocked HTTP and synthetic PDFs; its passing results do not establish live service availability, key acceptance, article access rights or exhaustive content identity. Keep source/provenance evidence for consequential bibliography decisions. Native operating systems and receiving-agent integration require their own validation.

## 2.2.2 boundary coverage

The three `test_release_222_*.py` suites add observable controls for the subsequent review findings:

- PDF evidence keeps balanced DOI suffix punctuation and known exact identifiers, including parentheses and angle brackets; conflicting identifiers still fail storage.
- A redirected CDN deadline applies to the actual response origin. Unrelated metadata requests to the initial origin remain possible; another redirect to the limited CDN is stopped at that hop.
- Compatible `Family, Given` and `Given Family` representations can complete an author list without rewriting source names or relaxing initials, order or conflicting-name checks. CORE/IEEE/ACL/ArXiv keep individual author boundaries; PubMed preserves supplied Initials when ForeName is missing.
- Springer/T&F/Wiley apply ordinary-403 candidate continuation to both requests and Scrapling PDF transports, retaining actual origin deadlines and response cleanup.
- Batch explicit options use argparse-recognized aliases, compact forms and abbreviations consistently. Accepted export abbreviations add requested formats on resume; prohibited resume options remain errors. Capability/planning commands stay dependency-free.

Full Windows acceptance requires zero test skips. On macOS/Linux, allow only `test_release_220.Release220.test_failed_job_assignment_cannot_start_provider` with reason `Windows Job Object gate`; all applicable tests must pass. Other skips, including missing optional fixture dependencies, require resolution. The receiving-agent guide records structured test results and enforces these platform-specific conditions. This expected skip does not itself validate non-Windows process isolation or native installation.

## 2.2.3 repair coverage

The three `test_release_223_*.py` suites cover the ten confirmed follow-up defects, with positive and negative controls:

- PDF first-author evidence preserves `Family, Given` surname meaning. Positive DOI/ArXiv/title/author evidence excludes recognized References sections, so a cited work cannot identify another article as the target.
- The 2.2.3 release required `article-evidence-v4` plus valid nested metadata; the current revision is documented below. Evidence created under older rules and malformed sidecars cause a cache miss without deleting the existing PDF; fresh downloads use the revised validator.
- Shared HTTP status failures close their streaming response before propagating the error. Successful bodies and bounded retry/redirect handling retain their existing behavior.
- HF/S2/SerpAPI and affected HTML adapters preserve individual author boundaries. Crossref-backed publisher routes retain collective `name` authors; missing or truncated names do not become a complete list.
- Single-DOI Springer/T&F/Wiley optional PDF transports receive metadata-supplied PDF candidates and apply the existing validation and origin rules.
- Unpaywall manifests retain per-DOI lookup outcomes, including metadata errors, separately from bibliography records. Legacy `--save` remains supported.
- Historical four-digit years survive canonical records and all five exports. Valid argparse abbreviations select the same dependency-free offline mode and error handling as their complete flags.

The existing tests remain part of acceptance. Independently replay the original review inputs and normal controls after fixing them; do not alter expected results merely to match current behavior. Preserve PDF identity status separately from structural download success, and verify that old cache evidence cannot bypass revised identity checks.

Independent forward testing additionally covers a known journal name followed by `| DOI:` before the article body. Its conflicting DOI is rejected when the journal matches metadata; matching identifiers remain valid. The same string in prose, after the Introduction heading or in References does not become publication-header evidence.

## 2.2.4 repair coverage

The three `test_release_224_*.py` suites cover all eight findings from the 2.2.3 review:

- R223-01: cached PDFs are checked against current identity metadata, preserving historical bytes and returning current evidence. Changed DOI conflicts fail reuse; same-target enrichment and context-free resume remain supported.
- R223-02: words belonging to the expected title cannot also provide first-author evidence. Real author lines, identifiers and comma-formatted surnames retain positive controls.
- R223-03: a bare DOI line after a recognized body heading is not a publication header. Genuine header conflicts still fail; wrapped/inline body citations and References are controlled separately.
- R223-04: PubMed emits Given Family names, including supplied initials, and keeps collective authors. Cross-provider merges and all five exports retain author boundaries.
- R223-05: dropped nameless Crossref/OpenAlex author slots mark the list incomplete while preserving usable names and raw provider records.
- R223-06: malformed API items across CORE, SerpAPI, HF, IEEE and publisher Crossref routes fail cleanly with indexed metadata_errors. Valid records in mixed payloads survive; empty lists remain valid. PubMed missing idlist is an error, and GitHub malformed items use the same boundary.
- R223-07: actual child completion followed by parent interruption resumes with the next unused evidence filename. Orphan JSON/log bytes and source/origin deadlines survive repeated resumes; exports are rebuilt after completed work.
- R223-08: saved batches validate top-level and nested request/job/result shapes before execution or planning. Invalid state returns exit 2 without traceback, disclosure of saved values or output mutation; valid older optional fields remain supported.

PDF sidecar schema stays v3; validation revision is now `article-evidence-v5`. Older revisions cannot silently reuse old identity decisions. Existing PDFs are preserved. Regressions include original frozen review PDFs, true CLI subprocesses, five export formats, malformed-response controls and batch interruption replay. Exact source/extracted/installed counts are recorded in the release report.

## 2.2.5 author and cache coverage

The `test_release_225_unpaywall.py` and `test_release_225_cache.py` suites cover the two limitations recorded during the 2.2.4 independent review:

- Unpaywall imports current raw_author_name and legacy given/family/name records, preserves individual/collective author boundaries and Unicode, retains raw provider evidence, and marks missing or truncated slots incomplete. Five exports and compatible cross-source merges are checked. A missing first slot cannot turn the next available name into first-author PDF evidence.
- Changed titles can find valid existing PDFs by the exact stable identifier in the same output directory. Sidecar schema/revision, full identity hash, structural bytes/hash/pages, current identity metadata and publication policy remain required. NLM PMC identifier aliases additionally require matching saved path identity, stored requested-ID hash, PMC provenance and compatible historical/current DOI/PMCID; PubMed and shared OA fallback have positive and negative controls. Current paths and multiple candidates have deterministic controls; malformed evidence, other identifiers/revisions, incompatible policies and symlinks cannot provide a false hit. Failed reacquisition preserves existing artifacts, and manifests identify the actual reused file.

The PDF validation revision remains `article-evidence-v5`: this release extends metadata import and artifact discovery without relaxing identity rules. Compatible 2.2.4 sidecars can be reused after current validation; older evidence revisions remain cache misses. No file rename or persistent cache index is required. Preserve original 2.2.4 review inputs and independently replay user workflows alongside the full suite. Exact counts and native-platform limits are recorded in the release report.

## 2.2.6 metadata and Windows file-operation coverage

`test_release_226_discovery.py` covers generic Crossref query/DOI mixed records, original item indexes, usable partial exports, malformed envelopes/fields, valid empty results and no-match 404s. Existing scientific-title cleanup, complete and incomplete authors, historical years, five export formats, OpenAlex behavior and batch retry remain regression controls.

`test_release_226_atomic.py` covers bounded Windows atomic replacement and cleanup, transient native handle contention, persistent conflicts, read-only targets and unrelated errors. The runtime never changes permissions or read-only attributes. The target of a failed atomic replacement stays unchanged; exhausted cleanup preserves the primary exception and identifies retained temporary files. PDF/sidecar writes retain their existing two-operation boundary, so a failure between them must remain a cache miss. Native Windows results are distinct from portable injection tests; an old error code alone cannot identify the historical process holding a file.

Reproduce the original mixed Crossref payload and interrupted batch workflow, verify partial/final exports and source call counts, and retain the original Windows failure evidence. Record source/extracted/installed suite results separately from live public API responses. PDF schema and `article-evidence-v5` identity policy are unchanged.

## 2.2.7 attribution and release verification

This release adds the developer attribution to SKILL.md and the installation documentation and updates the release/version metadata. Search, download, PDF evidence, configuration and retry behavior remain unchanged from 2.2.6. The existing 451 tests are retained without modification; this documentation update adds no behavior-specific tests. Record fresh source and extracted-package suite results, installation checks, manifest hashes, guide acceptance and reproducible packaging for 2.2.7. Preserve earlier archives and the dedicated private configuration.

## Live checks (opt-in)

`test_s2_resilience.py` exercises credential-free requests, total attempt/wait bounds, numeric/date retry deadlines, pacing, explicit fallback provenance, incompatible-filter rejection, DOI download-policy forwarding, batch option persistence and source cooldowns. These deterministic tests do not establish a provider's current availability. S2-specific live examples and receiving-computer requirements are in [s2-api.md](s2-api.md).

Live requests use that computer's dedicated config and network. Keep counts small, respect provider rate limits, and separate live service outcomes from offline software correctness. Avoid treating an anonymous fallback as an accepted credential.

```bash
python -X utf8 <skill>/scripts/paper_research.py -q "process optimization" --source arxiv pubmed github -n 1 --output-dir ./live-check --export json jsonl csv bibtex ris
python -X utf8 <skill>/scripts/arxiv_download.py --arxiv-id 1706.03762v7 --download --version-policy preprint --output-dir ./live-check/arxiv
python -X utf8 <skill>/scripts/paper_research.py --doi 10.1371/journal.pone.0000308 --source unpaywall --download --output-dir ./live-check/oa
```

Inspect run manifests and PDF sidecars, including page count, SHA-256, identity status and publication version. Then resume the saved batch and confirm valid artifacts are reused. A fresh Windows virtual environment validates dependency isolation on Windows; unit tests of macOS/Linux config paths do not constitute native installation tests on those operating systems.

## Before sharing

1. Run offline tests, dependency checks, and selected live probes. Record external failures explicitly.
2. Build and verify the archive with `manage_skill.py`; retain the outer ZIP SHA-256.
3. Extract to a temporary directory outside skill discovery, run tests from that path, and repackage it to verify portability/reproducibility.
4. Confirm the original private config hash is unchanged, only one skill installation is discoverable, and no private config/PDF/log/runtime is included in the ZIP.

Implementation references: [Requests streaming workflow](https://requests.readthedocs.io/en/latest/user/advanced/#body-content-workflow), [pypdf text extraction and memory limits](https://pypdf.readthedocs.io/en/6.21.4/user/extract-text.html), [HTTP Retry-After semantics](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3).

## 2.2.8 article identity, author and masking repairs

`test_release_228_integrity.py` covers the following. All fixtures are synthetic; no live provider, key or entitlement is tested.

- PubMed DOI and PMCID come from `PubmedData/ArticleIdList` only, so a cited reference cannot become the article or its download target.
- All supplied authors reach records and all exports; console output stays limited to five names. The earlier five/six-name caps were intentional behavior with regression tests, and those expectations were updated.
- ArXiv IDs that differ only by revision merge. Different works and conflicting DOIs stay separate.
- CORE results without a core ID, DOI or download URL use their ArXiv ID, source URLs or output IDs as cache identity. With none, the article is unavailable instead of sharing one cache entry.
- Masking applies to values before serialisation. Assignment-like prose is preserved and cannot damage JSON.

`test_release_228_robustness.py` covers the following, also with synthetic fixtures only.

- PubMed book records (`PubmedBookArticle`) are parsed; a deferred retry keeps its type; only the `pubmed_pmc` link set names the article's own PMCID.
- DOIs are URL-encoded in request paths and lose `doi.org` or `doi:` prefixes, so `#` or `?` inside a DOI cannot truncate it.
- Google Scholar years ignore ArXiv numbers; an empty SerpAPI page is a zero-result search, not a failure.
- Interrupted runs are recorded with exit code 130. JBIG2 image scans no longer fail structure checks when no external decoder is installed.
- ACL ranks whole-word title matches first and skips volume front matter. Springer null or structured fields, IEEE highlight markup and CORE preview author lists are handled.
- CORE reports a loose-only mismatch as not found and records a rejected key that fell back to anonymous access.
- Publisher Crossref requests prefer `CROSSREF_EMAIL`. A corrupt ArXiv schedule file costs one waiting interval instead of blocking requests.
- Batch queries beginning with `-` are passed intact; resume rejects export paths outside the manifest folder and saved extra arguments.

A review and live testing of these changes then led to further repairs, covered in the same file.

- A `--doi` value that is only a prefix is rejected; percent-encoded DOIs are decoded once; Google Scholar years before 1900 are kept.
- Credential assignments are masked anywhere inside a URL or a bare query string, including HTML-entity and percent-encoded separators.
- CORE scraped previews no longer print `et al.` after the names they show.
- ACL authors come from `citation_author` metadata, so the author directory link and volume editors are no longer recorded as authors. Case-protection markup no longer splits titles or abstracts. A failed detail page keeps the other results, records `detail_errors` and exits nonzero.
- An NCBI link-service error is reported and recorded instead of being read as "no PMC full text".
- Publisher Crossref titles and journal names lose HTML/JATS markup; the raw record is retained.

Checked against live services on 2026-12-08 with a blank configuration: keyless search for ArXiv, PubMed, Crossref, OpenAlex, ACL, Hugging Face, GitHub, Springer, Wiley, Taylor & Francis and IEEE, plus ACL article pages and a DOI containing `<`, `;` and `#`. Semantic Scholar and CORE were rate limited, and NCBI's link service was returning errors.

A second pass on the same day used the configured credentials and downloaded PDFs. Results depend on those credentials and the testing network; they do not establish access rights elsewhere.

- Accepted: CORE, Elsevier, NCBI, Springer, Unpaywall and Wiley TDM settings. Semantic Scholar answered the configured key with HTTP 403 twice; anonymous retry worked once and was rate limited once. SerpAPI, IEEE, Taylor & Francis, OpenAlex, GitHub and Crossref settings were not configured.
- Downloaded and identity-verified: ArXiv, PubMed (PMC), Unpaywall, ACL, Hugging Face, CORE, Springer (through the OA fallback), Wiley TDM (open access), Elsevier (open access), IEEE (open access) and Semantic Scholar. A unified batch with `--download` and `--resume --retry-failed` behaved as documented.
- Refused as expected: a Wiley article without entitlement, and an Elsevier first-page preview marked `X-ELS-Status: WARNING`, which was not saved. NCBI returned `pubmed_pmc` beside `pubmed_pmc_refs`, confirming that only the former names the article itself.
- No configured value appeared in any manifest, log or export from these runs.

That pass found three defects, now repaired and covered by `test_release_228_robustness.py`.

- Strict PDF validation rejected a repeated page `/Group` key, which pdfTeX writes into many ACL Anthology articles (8 of 13 sampled). Only that duplicate is tolerated; other structural problems still reject the file.
- `scholarly` 1.7.11 could not be imported with `bibtexparser` 2.x, so the default Google Scholar mode never ran. `bibtexparser` is pinned to 1.4.4. This was checked with locally available copies of 1.4.4 and pyparsing 3.3.2, not with a fresh installation from the pins.
- A Google Scholar verification page was reported as a successful search with zero results. It now fails unless the page says that nothing matched.

Further repairs followed from the same pass and were rechecked live.

- Direct SpringerLink downloads work again. SpringerLink challenged the bare `Mozilla/5.0` client string, so these requests now name the tool. Its redirect through `idp.springer.com` needs cookies for `.springer.com`: this is the one exception to cross-origin cookie isolation, limited to cookies of that domain, between `link.springer.com` and `idp.springer.com` over HTTPS, for one redirect chain. Caller-supplied cookies and credentials still never cross.
- Springer API search sent `year:`, which the basic plan refuses (HTTP 403), asked for more than 25 rows per page (also 403), and treated the 404 "No data was found" reply as a failure. It now uses `datefrom:`/`dateto:`, pages by 25 and returns zero results.
- The basic plan cannot sort by relevance. An ordinary query now asks `keyword:"…"` first, then the phrase, then all words, ranking each batch by title and abstract. A notice says how many rows are only loose full-text matches. Queries with quotes, field constraints or boolean operators are sent unchanged.

Remaining limitations:

- Taylor & Francis answered 403 for an open-access article on every PDF route, and neither Unpaywall, CORE nor PMC listed another copy. The tool does not try to get past the refusal; it now names the DOI page to open in a browser.
- Google Scholar served a verification page to `scholarly`; no attempt was made to get past it. The error now gives the search URL and the alternatives (`SERPAPI_KEY`, Crossref, OpenAlex). Scrapling modes were not run live.
- A Springer query that matches no keyword or phrase can still return weakly related rows.

An independent review of the repairs after the first round of 2.2.8 changes found four defects introduced by them, all repaired with tests.

- The SpringerLink cookie exception crashed `curl_cffi` download paths, whose cookie jars iterate names and keep `Domain=springer.com` without a leading dot.
- Reading a PDF leniently after a repeated `/Group` also switched off unrelated strict checks, such as a wrong stream `/Length`. The extra key is now renamed in a private copy and the whole file stays in strict mode.
- Masking a long `&amp;`-separated string backtracked exponentially.
- Removing markup from publisher titles dropped everything after an unclosed `<`.

Follow-up checks then ran the three `curl_cffi` download paths (Springer, Unpaywall, CORE) against live SpringerLink with browser impersonation switched off and a generic client name; the handshake and downloads succeeded. Impersonated and StealthyFetcher modes were not run. The checks led to these repairs, with tests.

- Correct SpringerLink PDFs were rejected, as in 2.2.7, because a hidden running mark `(0123456789().,-volV)` was read as part of the printed DOI.
- Validating one sampled ACL PDF took about 28 s of the 30 s budget, almost all in pypdf rebuilding predictor-filtered image pixels. Such images are now inflated and row-checked without rebuilding; that file takes under 1 s and the slowest sample about 5 s.
- A Springer or Google Scholar search whose later request failed either discarded its rows or, in an intermediate change, reported them as a complete success. The rows are now kept, the manifest records `incomplete`, and the command exits non-zero so that `--resume` retries it.
- An unreadable later Springer response with status 200 discarded earlier rows.
- Title cleanup removed text such as `n<p and q>0` or `<q>`.
- A string consisting only of a credential assignment is masked again.

A second independent review covered these areas and the four repairs above. It found no way past the redirect or PDF checks; its three defects are included in the list. A third, narrow review of those repairs found no defect in the incomplete-search handling and two minor title cleanup regressions (comments or CDATA containing `<`, and a tag with a valueless attribute); both were repaired and checked by tests. Later work, reviewed independently until no further defect needed a change:

- Google Scholar rows already fetched are kept, and the run marked incomplete, when the library fails on a later page.
- A first author followed by an affiliation number (`Yuxiang Cai1`) is matched when the whole name, with its given name spelled out, precedes the number.
- A native spelling in parentheses after an author name (`Shilin Zhou (周仕林)`, as ACL Anthology supplies) is ignored when matching.
- A single letter or dotted initial is no longer taken for a surname (`Smith A.` matched any article containing "a", as in 2.2.7). Abbreviated names followed directly by a number stay `needs_review`.
- Title cleanup no longer corrupts text after `<script>`-like words, and handles unterminated comments in linear time.

A fresh Windows/Python 3.12 environment installed from `requirements-lock.txt` reproduced the 78 locked versions; the documented `requirements-dev.txt` install resolved newer transitive packages. Both installs passed `pip check`.

Remaining, unchanged from 2.2.7: the scholarly library can retry a Google block page indefinitely, and undotted initials (`Smith AB`) are read as a surname.

A seven-part review of the whole working tree then found further defects, most of them present since 2.2.7. Eight were repaired, with tests in `test_release_228_followup.py`:

- Supplementary files headed `Supporting Information for`, `Electronic Supplementary Material` or `Online Resource 1` were reported as the verified article; the affiliation-number author match above had made some of them pass. Conversely, an availability statement such as Oxford Bioinformatics' "Supplementary information: ..." rejected the article. Only a heading before the article body now counts. The validation revision is `article-evidence-v6`.
- PubMed discarded every result when NCBI could not use one query word.
- SerpAPI authors came from profile links only, and both Google Scholar API modes marked shortened lists complete.
- Semantic Scholar, CORE, SerpAPI and Scholar Scrapling discarded fetched rows when a later page failed. The earlier note about Google Scholar applied to the `scholarly` mode only.
- A failed `--resume` attempt erased records an earlier attempt had retrieved.
- A new download overwrote an annotated PDF or another publication version at the same path.
- Redirected output on a legacy code page (cp950) aborted a batch on characters such as `ü`.

Two further independent reviews of these eight repairs found, and had repaired: genuine articles rejected by "Supporting information for this article is on the WWW" style footnotes and by wrapped sentences; Semantic Scholar rows not saved or downloaded when `--fallback-sources` was set; and resume keeping a success whose file had been deleted. Supplement detection was then replayed offline on 30 real PDFs saved by the live checks; none was classed as a supplement. It remains a text heuristic: it can miss a heading that quotes the title on the same line, and with no expected title it can reject an article whose own title begins "Supporting information for".

A second seven-part review of the working tree, including the repairs above, found ten defects that needed repair first; tests are in `test_release_228_review.py`:

- Supplements labelled by kind or number (`Supplementary Methods`, `Figures`, `Tables`, `Note 1`, `Text`, `Supplementary Online Content`, `Additional file 1`, `S1 Appendix`, `S1 Text`, `S1 Fig`, `SI Appendix`, `Appendix S1`, `ESM 1`, `Online Appendix`, `Extended Data`) were still reported as the verified article.
- PubMed kept NCBI's matches when NCBI could not use a field filter or any topic word of the query (filters typed as `2020[dp]` and quoted phrases reported only as warnings included), so they answered the filters alone, and `--year` was not checked. Such searches now fail.
- When Semantic Scholar failed on a later page and an alternate source succeeded, the run reported success with S2 `failed`, so a batch never retried S2. A later batch attempt that again gets no S2 rows, such as one waiting out the S2 deadline, now keeps the earlier S2 rows and leaves the job failed.
- One batch job that could not start (such as a Windows command line over 32,767 characters) or whose child left an unusable run manifest ended the whole batch, and every resume stopped at that job. Child results are now validated when saved, as a resume validates them.
- An abbreviated author list from the first source (`J Smith`, Scopus `Smith J.`) was never replaced by a later complete list. Names now also match by family name and first initial.
- After the v6 revision every earlier PDF was a cache miss: it was downloaded again, or reported unavailable without network or access. Earlier decisions are still never reused, but the unchanged file is now judged again under the current rules. Four tests of earlier releases expected a new download in this case and were changed to expect the new judgement.
- On Windows a title differing only in letter case missed the cache and renamed the stored file.
- Semantic Scholar fields sent as null ended the run with a traceback and skipped the fallback. A bulk page is now parsed only up to the requested count.
- Elsevier and Springer consoles marked closed articles "downloadable", and Google Scholar labelled any [PDF] link as Open Access.
- Elsevier `--scrapling --download` was documented as needing no key and always failed; it now states that a key is required and sends no request without one.

Two independent reviews of these ten repairs found, and had repaired: a resumed batch skipping a job whose saved result an earlier revision had decided; new supplement labels rejecting genuine articles on pages without an Abstract heading (wrapped body lines, `its` / `S1 Dataset.` in PLOS data statements, links); `S1 Dataset` and `S1 Figure` missed through alternation order; a later S2 attempt that used only the alternate source erasing the earlier S2 rows; PubMed counting the user's own filters (`2020[dp]`) and quoted phrases reported only as warnings as words still searched; a nested child manifest or a failed log write still ending the batch; two edited tests that failed; and complete abbreviated author lists (`Smith J`) still depending on job order. Labels other than the long-standing `Supporting/Supplementary Information, Material, Data, Appendix` and `Online Resource` now count only within the first 12 lines of page 1. The 41 real PDFs saved by the live checks still all verify, none as a supplement.

Limits that remain: supplement pages headed `eAppendix`, `Extended Data Fig. 1 |` or a caption without punctuation (`Supplementary Figure S1 Temperature profiles`) are not recognised; author lists that cannot be paired by family name and first initial (family-first romanisation, CJK beside Latin script) still keep whichever came first; and if another process saves new bytes between a cache check and its sidecar update, the next check is a miss (it fails safe).

The same review's medium and low findings were then repaired; tests are in `test_release_228_lowmed.py`, and a strengthened CORE test in `test_release_228_integrity.py`. All fixtures are synthetic.

- Batches: a second run of one batch manifest is refused while the first holds `<manifest>.lock`, so two resumes no longer both run every job. A child that has exited counts as finished even when a process it started still holds its output pipe. `--job-timeout` is limited to one week.
- Retries: a server delay is kept as asked up to 24 hours; larger, non-finite or far-future values (`Retry-After: 1e300`, a year-9999 date) are capped and the requested value is recorded, instead of blocking a source for decades or raising. An arXiv scheduling time in the future (a clock that was ahead and has been corrected) or an unusable value costs one waiting interval instead of failing every request.
- Configuration: in `.env`, ` #` outside quotes starts a comment, quoted values need matching quotes, and template text (`your_s2_key`, `<key>`, `paste key here`) is blank. `doctor --check-config` reports such lines as `unusable_value` without failing the check or a `--plan`. An e-mail address is never template text. A missing or non-UTF-8 file (cp950, UTF-16) now ends any provider that reads it with exit 2 and a run manifest naming the file, instead of a traceback with no manifest. An abbreviated `--downl` is treated as `--download`.
- PDF identity (revision `article-evidence-v7`): Author/Publisher Corrections, errata, corrigenda, addenda, retraction notes and expressions of concern are `document_kind: notice`, never verified and never saved, unless the requested title itself starts with that word. When page 1 carries arXiv's own stamp (`arXiv:ID [category]`), a cited arXiv ID at the start of a line is no longer evidence. Titles are compared after NFKC normalisation. DOI tokens lose glued words (`…-0Received`), U+2010 hyphens and trailing `⟩ ” »`; a DOI split across lines is also read rejoined, and a header DOI that is the expected one cut at a separator (`.`, `/`, `-`, `_`) is not a conflict; a sibling such as `…_1` for `…_12` still is. Bibliography headings in Chinese, Japanese, Korean, French, German, Spanish, Portuguese and Italian end the article text. Long titles are cut to 120 UTF-8 bytes in file names, so CJK titles stay within 255-byte names.
- Records and exports: PMCID, arXiv and DOI spellings (`https://www.doi.org/`, `doi.org/`, `DOI `) are normalised, so the same paper merges; the identifier-free fallback compares the first author as `Family, Given` or `Given Family` and titles after NFKC. Corporate authors are not split at `and`; semicolons separate names when present. `N/A`-style venues, titles, authors and years are left empty. CSV cells starting with TAB or CR are neutralised; RIS and BibTeX values lose U+2028, U+2029, U+0085, VT and FF. Metadata text keeps one form of a formula (no `x2x^2`) and drops a JATS `Abstract` heading. One malformed OpenAlex work no longer discards the others.
- Providers: after CORE rejects a key (HTTP 401), the rest of the run is anonymous, with anonymous page size and pacing. GitHub's rate-limit 403 is a deferred retry with the reset time, `incomplete_results` marks the run incomplete, and `--save` writes one file per query. Google Scholar Scrapling keeps `[CITATION]` rows without a link and counts rows without a link separately. Unread error responses in the Elsevier, Taylor & Francis, Wiley and IEEE download paths are closed. IEEE names a sign-in page instead of "HTTP 200" and skips null page records. Scopus rows without a DOI say so instead of "outside Elsevier download scope".
- Masking: credential assignments inside a percent-encoded nested URL (`token%3D…%26`) are masked.
- Packaging: archive entries are written as Unix files with mode 0644, so the archive bytes no longer depend on the building OS; a package scan also checks `.env` values the loader cannot use, except template text.
- Documentation: `api-keys.md` lists all 16 names with blank values and installs Scrapling from the lock file, downloading browsers only for browser modes; `databases.md` states which T&F prefixes the keyword search covers and the Springer route with only a Meta key.

Two independent reviews of these repairs found, and had repaired, with tests:
- IEEE's default download was left outside the article-result wrapper, so a sign-in page counted as a success.
- A stale configuration error was carried into later CLIs in the same interpreter.
- A template line made `--plan` fail.
- E-mail addresses such as `your_name@…` were read as template text.
- A mistyped `--resume` path left folders and a lock file behind.
- Child output pipes were not closed.
- A sibling DOI that is a prefix of the expected one (`…_1` for `…_12`) was not treated as a conflict.
- Crossref abstracts kept plain element tags.
- The single-name author `Na` was dropped.
- An unclosed formula annotation swallowed the rest of an abstract.
- Rejoining broken DOI lines could take seconds on long runs.

Two older tests were updated for intended changes: a `Retry-After` far in the future is now capped at 24 hours, and the 2.2.0 timeout test now gates on the runner's `wait()`, since the runner no longer calls `communicate()`.

The 41 real PDFs from the live checks were replayed offline after these changes: all still verify, none as a supplement or notice. No live provider was contacted for this round.

Kept as a limitation: initials never replace a full name (`Smith J` need not be John Smith; the 2.2.2 rule). So when an incomplete list of full names arrives before a complete list of initials, the full names are kept, the conflict is recorded, and the result depends on job order.

The items these reviews had left open were then repaired; tests are in `test_release_228_open.py` (synthetic fixtures only).

- PDF identity: titles match whole words only (`Part I` no longer accepts `Part II`). Without a DOI or arXiv ID, a PDF is verified only when the title and the first author both stand in page 1's heading, before the abstract or first section, so a paper that quotes the title in its body and contains the surname as an ordinary word (`An`) stays `needs_review`. "Comment on" and "Reply to" pieces are notices.
- Exports: BibTeX keeps DOIs and URLs verbatim (no `\_` or `\%`), braces corporate authors containing "and", and makes keys unique. A record with an arXiv ID and a journal DOI is no longer marked `preprint`.
- Text: Springer abstracts keep `k<1 and Re>2000`, decode entities and separate paragraphs; Crossref abstracts in discovery search lose element tags; OpenAlex titles lose `<i>`/`<sub>` markup. ScienceDirect rows list each author instead of one merged name.
- Queries: arXiv searches every word of a plain query in all fields (`all:deep AND all:learning`), so a category filter applies to all of it; arXiv syntax is kept as written. CORE and Springer group an `OR` query before adding the year. Scopus `--sort date` sends `coverDate`, which Elsevier's Scopus Search API documentation lists as a sort field (descending by default). ACL ignores stopwords when matching titles. arXiv Scrapling filters by year before taking the requested number.
- Stability: null or malformed Unpaywall OA locations are skipped; a 200 reply that is not JSON was already reported per DOI and is now tested. One malformed Springer or Scopus record keeps the others (recorded, nonzero exit). A redirect whose `Location` is raw UTF-8 is encoded once. An IEEE search that returns no `articles` field is an empty result. `package` refuses `run-`, `batch-` and `catalog-` files left in the skill folder.

An independent review of these repairs found five regressions on synthetic input, all repaired with tests:
- A title wrapped onto a line beginning "Comments on" or "Reply to" was taken for a notice.
- A title line beginning "Abstract", "Keyword" or "Background" ended the page heading inside the title.
- A footnote mark glued to the title's last word (`Recognition¹`) broke the whole-word match.
- Escaped comparisons (`T&lt;Tc and P&gt;Pc`) were deleted from abstracts.
- ScienceDirect dropped an author whose name contains another's (`Xin Liu` beside `Xin Li`).

In the same pass:
- arXiv queries with parentheses or a leading `-` stay plain words.
- "Commentary:" and "Response to:" pieces are notices.
- A brace in a BibTeX title stays balanced.
- A short cover page with no abstract or section heading lets page 2's heading count.
- `pdf_path` passes the full title, not its shortened file-name copy, as identity evidence.

The 41 real PDFs from the live checks still all verify offline after these changes.

The Windows CI run on Python 3.12.10 then failed one timing test. Title cleanup took 3.3 s on 20,000 unterminated `<!--x>` openings, against 0.01 s on Python 3.12.14, because the HTML parser in older Python versions rescans the rest of the input for each opening. An unterminated comment or CDATA opening is now escaped as text before parsing, so the result and the running time no longer depend on the Python version.

The lower-priority items left open were then repaired, with tests in `test_release_228_pending.py`; each test failed on the earlier code:

- A timed-out job's log was empty. Children wrote through a block buffer that was lost when the tree was stopped; they now run unbuffered.
- `--resume` after moving a batch folder stopped with "Invalid batch manifest", because saved paths are absolute. A folder moved as a whole now resumes where it is, and an output folder kept apart is named with `--output-dir` once it has moved. Paths are rebased only when the old folder no longer exists, so a manifest that names exports in another existing folder is still refused; the first version of this repair broke that rule, and also took an 8.3 short spelling of the same folder for a move, and the existing tests caught both.
- Scrapling search modes read one results page and returned fewer rows than requested without saying so. They now report the shortfall in `provider_evidence.first_page_only`; further pages are not fetched, to keep requests to publisher sites low.
- IEEE's keyless search is a POST and ignored `Retry-After`. It now follows the GET retry and deadline rules.
- A title word broken with a hyphen at a line end ("dis-" + "tillation") did not match. Both the joined and the split readings are now tried; a soft hyphen is never part of a word.

Owner's decision: the browser-impersonation routes (Scrapling and `curl_cffi`) stay. Scrapling 0.5.3 keeps every API these routes use; an upgrade from the tested 0.4.12 also needs newer `curl_cffi`, Playwright and Patchright and is left to a later version with its own verification. Cloudflare challenge solving stays off.

Known limitations: free text containing spaces, such as `see token=… here`, is not masked unless it holds a configured value or a URL; PDF text extraction can separate accents from letters (`Milicˇic´`), so an accented first author may not be matched and identity then relies on the DOI and title.

ACL exports made by 2.2.7 or earlier list "Author directory" as the first author and may include volume editors; repeat the search to refresh them.

PubMed PDFs downloaded by 2.2.7 or earlier for records without their own DOI or PMCID may belong to a cited reference. This release does not invalidate those cached files; remove or review them before relying on a cache hit. Earlier exports may also carry those reference identifiers or shortened author lists, so repeat the search to refresh them.

## 2.2.9 Scrapling 0.5 dependency upgrade

This version changes dependencies only. Scrapling moves from 0.4.12 to 0.5.3, which needs `curl_cffi` 0.17.0, Playwright 1.64.1 or later, Patchright 1.64.4, lxml 6.2 and `msgspec` 0.23, plus the new `playwright-blocker` (with `netaddr`) and `apify-fingerprint-datapoints` 0.17.0. Playwright is locked at 1.64.1, on Patchright's release line. No provider code changed: the routes use only `StealthyFetcher.fetch(url, headless=True, network_idle=True, timeout=...)`, `scrapling.parser.Selector` with `.css()`, and `curl_cffi.requests.Session(impersonate="chrome")`, all kept in 0.5.3. None of the APIs removed in 0.5 (`DynamicFetcher`, `cdp_url`, `capture_xhr`, `keep_cdata`, `executable_path`) is used. Cloudflare challenge solving stays off.

`test_release_229_scrapling.py` checks that the lock and `requirements-test.txt` pin the same Scrapling and `curl_cffi`, that the lock meets Scrapling 0.5.3's fetcher minimums, that the installed `StealthyFetcher.fetch` accepts the arguments the providers pass, that no script requests `solve_cloudflare`, and that `Selector.css` and the impersonated `curl_cffi` session work offline.

Fixture results (offline, Windows, Python 3.12.14, blank configuration, no credentials):

- A fresh environment installed from `requirements-lock.txt` reproduced all 80 locked versions; `pip check` was clean. The full suite ran 629 tests: OK, no failures, errors or skips.
- A fresh environment installed from `requirements-dev.txt`, as CI does, resolved newer transitive packages (Playwright 1.65.3 among them); `pip check` was clean and the same 629 tests passed with no skips.

`scrapling install --force` (Scrapling 0.5 installs Patchright's Chromium) downloaded Chrome for Testing 156.0.8078.4 (`chromium-1248`), its headless shell, FFmpeg and winldd, about 720 MB on disk. The checks below used a separate browser folder, so the existing installation's browsers were not changed.

Live checks, 2026-12-09, Scrapling 0.5.3 with the lock environment. These record provider behavior on that day, not software correctness, and are separate from the fixture results above:

| Route | Result |
| --- | --- |
| `arxiv_download.py -q "process optimization" --scrapling -n 2` | Exit 0; search page parsed, 2 rows returned |
| `StealthyFetcher.fetch` of `arxiv.org/abs/1706.03762` | HTTP 200; title "Attention Is All You Need" read with `.css()` |
| `curl_cffi` `Session(impersonate="chrome")` GET of the same page | HTTP 200, HTML containing the title |
| `acl_search.py -q "named entity recognition" --scrapling -n 2` | Exit 0; page HTTP 200, but no Scrapling rows; fell back to the standard search, which returned 2 rows |

Known limitation, not caused by this upgrade: ACL Anthology's search page now renders Google Programmable Search results (`.gsc-webResult`), which the ACL Scrapling selectors do not match. Scrapling 0.4.12 and 0.5.3 rendered the same page with the same 11 result blocks and no selector matches, so `--scrapling` on ACL always uses the standard search fallback.

After upgrading an environment that already ran `scrapling install` under 0.4, run `scrapling install --force`; otherwise the old completion marker skips the new Chromium download.

## 2.2.10 ACL Anthology Scrapling search parser

ACL Anthology's search page now renders Google Programmable Search results, so `acl_search.py --scrapling` matched no rows and always fell back to the standard search (recorded under 2.2.9). `search_scrapling` now reads `.gsc-webResult` rows first:

- The result container (`.gsc-results.gsc-webResult`), ad blocks (`.gsc-adBlock`), promotions and the "No Results" row are skipped. Scrapling's `element.css()` also matches the element itself, so the container test uses a descendant XPath.
- A row counts only if its `.gs-title` link (or `data-ctorig`, or a `google.*/url?q=` redirect target) is an `aclanthology.org` article or PDF URL with an ACL ID. People, volume, event, BibTeX, front-matter (`.0`, `-x000`) and other hosts are skipped. The page and PDF of one article appear once.
- `--venue` and `--year` are applied to the ACL ID, because the hosted search ignores the `filter=` parameters. Modern IDs use their event part (`2023.findings-emnlp.3` belongs to Findings, not EMNLP); legacy IDs use the venue letter (P, N, D, E, C, K, S, Q, J). A legacy ID is kept for a venue without a known letter.
- For the first `count` hits, article details are read from the article page as the standard search does, including the full title from `citation_title` (search titles may be cut short or carry " - ACL Anthology"). One failed detail page is reported in `detail_errors` and keeps the other hits; all failing is an error. Year comes from the ACL ID.
- When no row yields an article, the older selectors and then the standard two-stage search are used, as before. `validate_search_page` treats `.gsc-webResult` as a results marker, so snippet wording such as "access denied" is not read as a challenge page.

`parse_paper_detail` also returns `title`. `test_release_2210_acl_search.py` covers these cases with synthetic `scrapling.parser.Selector` pages and blocks all network access.

Fixture results (offline, Windows, Python 3.12.14, Scrapling 0.5.3, blank configuration, no credentials): the full suite ran 641 tests, OK, with no failures, errors or skips, both in the 2.2.9 lock environment and in the `requirements-dev.txt` environment (`pip check` clean).

Live checks, 2026-12-09, Scrapling 0.5.3 with the lock environment, an isolated home with a blank configuration from `manage_skill.py init-config`, and the 2.2.9 browser folder. Cloudflare solving was off and no PDF was downloaded. These record provider behavior on that day, not software correctness, and are separate from the fixture results above:

| Route | Result |
| --- | --- |
| `acl_search.py -q "named entity recognition" --scrapling -n 3` | Exit 0; 3 rows parsed from the Google results, no fallback: W03-0419, N16-1030, 2024.naacl-short.49, with authors, venue and DOI from the article pages |
| `acl_search.py -q "machine translation" --scrapling -n 3 --venue emnlp --year 2023` | Exit 0; 1 row (2023.emnlp-main.1036) and the "first results page only" notice |
| `acl_search.py -q "BERT pre-training" --scrapling -n 2 --year 2019` | Exit 0; 1 row (N19-1423, full title from `citation_title`) and the same notice |

A direct fetch of the same two filtered queries found 11 `.gsc-webResult` blocks on each page (the container and 10 rows), with no ads. Nine and ten of the rows, respectively, were Anthology articles. The venue and year filter kept one of each.

Known limitation: Scrapling reads only the first page of Google results (10 rows), and `--venue`/`--year` are applied afterwards, so filtered searches can return fewer rows than requested. The standard search (without `--scrapling`) scans the event pages for the requested venue and year instead. The results footer for Scrapling rows reports "scanned 0", because no event pages were scanned.

## 2.2.10 release verification

2.2.8 and 2.2.9 were not packaged on their own. 2.2.10 is the first release after 2.2.7 and contains their changes. Record fresh source and extracted-package suite results, manifest hashes, guide acceptance and reproducible packaging for 2.2.10. Any agent can install the package; an installation on the release computer is not part of the release and is not changed by it. Preserve earlier archives and the dedicated private configuration.

## 2.2.11 deep-review repairs

Six independent reviewers read the 2.2.10 source offline (blocked network, temporary home, blank configuration). Each confirmed finding below was reproduced on synthetic input and is covered by `test_release_2211_review.py`; every one of its tests except the package-order check fails on the 2.2.10 code.

- HTTP layer: a 200 reply that is not JSON raises `InvalidJsonError`, a recoverable per-article error that is still a `ValueError`. Before, one HTML reply from Unpaywall ended every provider's `--download` loop and an Unpaywall batch (the 2.2.8 test used a raw `requests.Response`, not the `SafeResponse` production code gets). A URL or redirect target with a malformed port (`:80a`, `:99999`) raises the recoverable `InvalidUrlError` instead of ending the run. Only failures of the arXiv request slot are reported as "ArXiv request scheduling failed"; `curl_cffi` transport errors keep their own type.
- `run_cli`: `sys.exit()` is success; `sys.exit("reason")` prints the reason and exits 2.
- Configuration: the loader and `doctor --check-config` / `--plan` use one rule for a repeated setting: the first non-empty usable value is loaded and reported as configured. A duplicate still blocks the check. `doi_fulltext_routes` in a plan is derived from the providers that download full text by DOI.
- DOIs: `clean_doi` and `normalize_doi` share `bare_doi`, which decodes once before removing a resolver prefix and trims space afterwards. A literal `%25` stays encoded, so cleaning a clean DOI again never changes it.
- Crossref licences (Springer, Wiley and Taylor & Francis metadata): an article counts as open access only for a Creative Commons licence for the published version (`vor` or unspecified) whose `start` date has passed. An accepted-manuscript or embargoed licence no longer prints "Open Access".
- PubMed: one malformed article no longer discards its efetch batch; usable rows stay in the exports and the bad one is listed in `provider_evidence.pubmed.metadata_errors` (nonzero exit, as for other providers). A record with only a `VernacularTitle` keeps it as the title. The issue date wins over the electronic date in both its `Year` and `MedlineDate` forms. An unknown PMID reaches "not found" (and `record_unavailable` with `--download`); `--pmid` must be numeric.
- ACL `--scrapling`: when no row yields an article, the fallback to the standard search is recorded in `provider_evidence.transport_fallback` and is not reported as first-page-only. Rows in the earlier Anthology list layout take their title from the title link (a pdf/bib badge only supplies the ID), are filtered by venue and year like the current layout, and take year and venue from the ID; a row without an article ID is kept only when no venue or year was requested. A detail-page `<meta>` without `content` is blank rather than a `KeyError`.
- Semantic Scholar: rows read from a search page's `__NEXT_DATA__` use the same typed parser as the API, and a row without ID or title is skipped. `get_paper_by_id` adds `ARXIV:` to old-style IDs (`hep-th/9901001`). A relevance or bulk reply with `total: 0` and no `data` is an empty result.
- arXiv `--scrapling --download` falls back to the standard download when the `curl_cffi` transport fails, except when the server asked for a later retry.
- Packaging: `verify` reports a missing or malformed package manifest as an error (exit 2), not a traceback. A home folder of `/` no longer marks every file as machine-specific, and `/home/a` no longer matches `/home/abc`. Files are ordered by their archive path, so the same source packs to the same bytes on Windows and POSIX.
- Tests: the 2.2.9 check that `StealthyFetcher.fetch` accepts the provider arguments could not fail, because `fetch(url, **kwargs)` takes any keyword. It now checks every `StealthyFetcher.fetch` call in the scripts against Scrapling's `StealthConfig` fields and validates the values. The `solve_cloudflare` source scan runs even without Scrapling installed.
- Installation guide: the offline-acceptance commands no longer redirect native stderr while `$ErrorActionPreference` is `Stop`, which Windows PowerShell 5.1 turns into a terminating error even when every test passes. The commands now run through a helper that reads the exit code and writes the log as UTF-8; the same block was run under Windows PowerShell 5.1 and PowerShell 7.6. The macOS/Linux block now checks the ZIP hash and size, extracts, verifies the package, and only then creates the environment.

Suspected issues that depend on live provider behavior were not changed without documentation or live evidence: Wiley TDM DOI encoding, the Taylor & Francis TDM endpoint, IEEE DOI lookup through free-text search, markup in Springer Meta API fields, Hugging Face and Google Scholar markup variants.

## 2.2.12 Elsevier full-text XML fallback

Finding (confirmed live on 2026-12-12): for subscribed Elsevier articles that a browser on the same network opens in full, the Elsevier article API answered the PDF request with `X-ELS-Status: WARNING - Response limited to first page because requestor not entitled to resource`, while the same key from the same address received the complete article as XML (`view=FULL`, `X-ELS-Status: OK`). 2.2.11 requested only the PDF and therefore reported these articles as unavailable. For an article outside the subscription the FULL view answered HTTP 400 (`INVALID_INPUT`), and the default XML view held only metadata and the abstract.

2.2.12 requests the FULL XML view after a first-page-only PDF reply and keeps it only as described in SKILL.md (Elsevier full-text XML). `test_release_2212_elsevier_xml.py` covers the fallback on both download routes, the 400 and abstract-only refusals, DOI mismatch, missing key, version policy and item stage, cache reuse, changed bytes with `.previous-<hash>.xml`, batch reuse, the summary line, DTD/entity refusal and the script-free HTML. Its fixtures are synthetic; they do not show what Elsevier serves.

Live evidence (one network address recognised for a subscription, configured key; not a guarantee for other requesters):

- Four subscribed articles (Hydrometallurgy 2013 and 2010, Calphad 2013, International Journal of Mineral Processing 2011) were saved as identity-verified XML with HTML reading copies; each PDF reply was first-page-only.
- An open-access article (Chemical Engineering Science 2025) was still saved as a PDF without an XML request.
- An article outside the subscription (Journal of Molecular Biology 2010) received HTTP 400 for the FULL view and stayed unavailable.
- A seven-DOI batch with `--source elsevier unpaywall --download` and an ordinary `--resume` re-ran only the failed jobs; the four XML jobs were reused.

Known limitations: the HTML has no figures or images, and its layout and page numbers differ from the PDF. Supplementary files are listed, not fetched. A stored XML is reused before a PDF is requested again. A PII-only `--scrapling` download has no XML fallback.

## 2.2.13 PMC JATS full-text fallback

Finding (2026-12-12 survey after 2.2.12, see the 2.2.12 section for Elsevier): among the other providers, the PMC Article Datasets hold article versions as JATS XML and text without a PDF, notably NIH author manuscripts under the `TDM` licence (`is_pmc_openaccess` false, no `pdf_url`). 2.2.12 used only PMC versions marked open access with a PDF, so these articles were unavailable even though NLM publishes them. Taylor & Francis articles that a browser on a subscribed network opens in full were refused (HTTP 403) on every PDF route, but Taylor & Francis documents no XML API and Crossref lists no text-mining links for them, so 2.2.13 does not change that route. Springer and IEEE offer subscription XML only through separately contracted, chargeable keys; Wiley's Crossref `full-xml` links are undocumented and were not tested with an entitled article.

2.2.13 adds the PMC XML fallback described in SKILL.md (PMC JATS XML) and moves the XML storage, sidecar, HTML and reuse code into one shared store (`fulltext_store.py`). Elsevier sidecars from 2.2.12 remain valid, and Elsevier HTML output is byte-identical (13 stored Elsevier responses compared). `test_release_2213_pmc_xml.py` covers the PubMed and OA-fallback routes, PDF-before-XML order, MD5, bucket path, DOI and PMCID conflicts, version policy, reuse, batch resume, DTD refusal, the HTML and the shared store. Its fixtures are synthetic.

Live evidence (2026-12-12, one network address and one configuration):

- PubMed `--pmid 36350991` (Science Translational Medicine, PMC10000016): no PMC PDF; saved the TDM-licensed author manuscript as identity-verified XML with an HTML reading copy, `accepted` version. A second run reused it without a request.
- Unpaywall `--doi 10.1126/scitranslmed.abo4997`: the best OA PDF location (the PMC website) answered HTTP 403; the shared OA fallback saved the same manuscript as XML.
- Wiley `10.1111/mmi.14769` and Springer `10.1038/s41440-020-0481-6`, both NIH manuscripts in PMC, were saved from the publisher as PDFs; no XML request was made.

## 2.2.14 Scrapling Cloudflare note

Documentation only. SKILL.md now records that Scrapling 0.5.3 `StealthyFetcher` has a `solve_cloudflare` option (confirmed in the installed package source) and that this tool's `--scrapling` routes do not enable it; `test_release_229_scrapling.py` still checks that no script requests it. The option was not executed. On 2026-12-12 the Taylor & Francis `--scrapling` route (impersonated Chrome session) answered HTTP 403 on all three PDF endpoints for two articles that a browser on the same subscribed network opened in full after a Cloudflare check; no code changed.
