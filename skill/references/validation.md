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
