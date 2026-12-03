---
name: ipse-paper-research
description: "Search academic papers and retrieve legally accessible PDFs across scholarly providers; manage this toolkit's configuration, bibliography exports, batches, and installation."
---

# iPSE Paper Research 2.2.5

Use the scripts bundled beside this SKILL.md. This package is agent-neutral: select one installation directory using the target agent's actual skill or tool configuration. If the agent supports SKILL.md, register this directory once. Otherwise register the bundled Python CLI as a tool and provide these instructions to the agent. Keep one active installation and one registration per execution environment; backups belong outside all discovery roots. Never rely on the original author's username, Python location, project directory, or credentials.

The agent needs access to an execution environment with Python 3.11+, a filesystem and outbound HTTPS. That environment may be local, remote or containerized. An agent without command execution must first connect to such an environment. Native automatic discovery and invocation syntax depend on the agent; do not assume a product-specific command. Optional UI metadata under `agents/` is not required to run the Python tools.

## Setup and execution

Read [references/install-config.md](references/install-config.md) for first installation, relocation, upgrades, tests, or packaging. Use Python 3.11+ with `scripts/requirements.txt`, preferably in a dedicated environment outside the skill. Locate that interpreter on the current computer; do not hardcode a machine-specific path in the package. Use UTF-8 (`python -X utf8`) for provider output.

`scripts/manage_skill.py init-config` creates an empty private configuration only if missing. It never overwrites an existing file. On Windows the sole config is `~/AppData/Local/ipse-paper-research/.env`; on macOS it is `~/Library/Application Support/ipse-paper-research/.env`; on Linux it is `~/.config/ipse-paper-research/.env`. Settings in that file are authoritative. No cwd, skill-local, other-agent configuration, or inherited-key fallback is used. Read [references/api-keys.md](references/api-keys.md) for variable meanings. Keep credentials outside the skill, exports, logs, and release archive.

Run scripts by absolute path, with the user's project as the working directory. Set `--output-dir` explicitly for repeatable work. Each provider invocation writes a unique run manifest; `--manifest FILE` chooses its location. Existing legacy `--save` outputs remain available.

## Research workflow

Use `scripts/paper_research.py` for multi-source queries, DOI batches, deduplication, and resume:

```bash
python -X utf8 <skill>/scripts/paper_research.py --capabilities
python -X utf8 <skill>/scripts/paper_research.py -q "process optimization" --source crossref openalex --plan
python -X utf8 <skill>/scripts/paper_research.py -q "process optimization" --source crossref openalex -n 5 --output-dir ./papers --export json bibtex ris
python -X utf8 <skill>/scripts/paper_research.py -q "process optimization" --source arxiv pubmed s2 -n 5 --output-dir ./papers --export json bibtex ris csv
python -X utf8 <skill>/scripts/paper_research.py --doi-list dois.txt --source unpaywall --download --output-dir ./papers
python -X utf8 <skill>/scripts/paper_research.py --resume ./papers/batch-ID.json
python -X utf8 <skill>/scripts/paper_research.py --resume ./papers/batch-ID.json --retry-failed
```

DOI input accepts one DOI per line (or `--doi-list -` for stdin), ignoring blank/comment lines and repeated DOIs. Supported DOI sources: CORE, Elsevier, IEEE, S2, Springer, T&F, Wiley, Unpaywall, Crossref and OpenAlex. Query sources also include ArXiv, PubMed, ACL, HF, Google Scholar and GitHub. Unpaywall has no keyword search. GitHub, Crossref and OpenAlex are metadata-only routes in this toolkit and reject `--download`; use an existing DOI full-text route after discovery. Batch jobs run sequentially and preserve each source's outcome. Resume uses the saved request and verifies successful PDF artifacts before skipping them. `--retry-failed` runs failed jobs only; ordinary resume also checks completed artifacts and unfinished jobs. Job default time budget is 300 seconds (`--job-timeout`). On timeout the child process tree is stopped, masked partial logs and any written manifest are retained, and the job remains failed. Windows uses a Job Object assigned before launching provider code; POSIX uses a process group. Resume validates saved nested fields before writing output. Interrupted child evidence is retained as an interrupted attempt, the next unused filename is chosen, and saved retry deadlines remain enforced; an orphan success is not silently adopted.

`--capabilities` inventories all 16 default batch routes without network calls. `--plan` validates a proposed request against local configuration, tested runtime requirements, counts and PDF support without executing jobs or writing output files. Plan exit 0 means local prerequisites pass, 2 means a local blocker; neither result validates a key, service or article entitlement. Read [references/discovery.md](references/discovery.md) for planning, Crossref/OpenAlex filters, anonymous mode and metadata limits. Existing S2 behavior and default source selection are preserved.

For provider-specific flags, use the original scripts and [references/databases.md](references/databases.md). Examples:

```bash
python -X utf8 <skill>/scripts/arxiv_download.py -q "federated learning" -n 5 --download --output-dir ./papers
python -X utf8 <skill>/scripts/pubmed_search.py --pmid 37378672 --download --output-dir ./papers
python -X utf8 <skill>/scripts/unpaywall.py --doi 10.1371/journal.pone.0000308 --download --export json ris
python -X utf8 <skill>/scripts/github_search.py -q "arxiv in:readme language:Python" -n 5 --save
```

All providers accept `--output-dir`, `--manifest`, and `--export json jsonl csv bibtex ris`. Exports preserve source records and conflicts; DOI/other strong IDs connect all compatible records, including bridging identifiers. Conservative title/year/first-author matching is a fallback and never merges conflicting identifiers. Compatible complete author lists replace incomplete lists while retaining source evidence; unresolved author conflicts remain recorded. PubMed names use Given Family order, retaining initials and collective authors. Unpaywall imports supplied raw_author_name and legacy given/family/name author slots, retaining the raw response. Its deprecated z_authors field may be stale; authors_complete describes the supplied slots, not author-list freshness. Missing author slots and provider-truncated author lists are flagged; exports do not invent missing authors. Repository records remain distinguishable from papers. Batch resume refreshes every saved export format and destination; explicit `--export` adds formats. For older batch manifests, known sibling export filenames are recovered.

## PDF evidence and limits

All 13 PDF providers share structural parsing, stream/resource validation, SHA-256, pages, and version-aware cache checks. Schema v3 sidecars record three separate concepts: `validation.structure`, `validation.identity_status`, and `provenance.publication_version`. Identity evidence examines up to two initial pages for DOI, ArXiv ID, title and first author. Recognized References sections are excluded from positive identity evidence as well as publication-header checks; a citation cannot establish the identity of its containing article. Author comparison preserves surname meaning for `Family, Given` names. Matching identifiers or matching title plus author can establish `identity_verified`; missing/extraction-limited evidence remains `needs_review`. Conflicting DOI evidence in recognized publication headers, including DOI labels sharing a line with other header text, or detected supplementary material is rejected. Expected title words do not also count as independent author evidence. Bare DOI lines after recognized body headings are treated as prose citations, not publication headers. This heuristic does not replace visual review or verify scientific claims, signatures, or completeness of every article section. Scanned/image PDFs may need manual review/OCR.

Version values are `published`, `accepted`, `preprint`, or `unknown`; source metadata, licenses, host type, and source URLs are retained. `--version-policy any|published|accepted|preprint` is an exact filter; unknown is accepted only with `any`. It applies to downloads and cache reuse. Do not infer publisher version merely from a publisher-looking URL. ArXiv is a preprint source. PMC metadata and Unpaywall location versions are retained.

HTTP bodies stream through temporary storage with byte counting and SHA-256. Default maximum response/PDF size is 100 MiB (`--max-pdf-mb 1..512`); transfer budget is 120 seconds plus the bounded socket timeout. PDF validation runs in a subprocess with a 30-second deadline, 2,000-page/object/decoded-stream limits. Original bytes are unchanged. Failed downloads do not replace a validated PDF. Cache reuse requires the current `article-evidence-v5` validation revision and a valid nested sidecar structure; old or malformed evidence is a cache miss and is checked again through a fresh download. When current article metadata changes, cached bytes are revalidated against that metadata before reuse; returned evidence reflects the current request without rewriting historical files. When a title changes, PDF path lookup can reuse a valid same-identifier artifact in the same output directory after checking its full identity hash, sidecar, bytes, current metadata and version policy. NLM PMC sidecars may store a DOI or PMCID for a PMID/DOI-based path; only the recognized PMC provenance with matching saved path identity, stored-identifier hash and nonconflicting current DOI/PMCID can use that alias. Reused artifacts keep their original filenames and the run manifest records that actual path; no persistent cache index is created. Existing PDFs are not deleted. A crash between PDF and sidecar replacement causes a cache miss, not silent reuse.

Retries honor numeric/HTTP-date Retry-After and CORE ISO timestamps. Shared GET retries cover 429/502/503/504, at most three attempts and 30 seconds of backoff. ArXiv API requests additionally use a cross-process lock and at least three seconds between request starts; one connection is consumed within the lock. Credential-free runtime timestamps/locks live in `http-state/` beside the dedicated `.env`, not in another configuration file or the skill package. S2 metadata uses a separate single retry layer: three attempts and 45 seconds of backoff by default, configurable up to four attempts and 105 seconds; anonymous requests are paced at least five seconds apart within the process. Longer provider delays produce `RetryDeferred` with `origin` and `retry_at`, rather than retrying early. Batches preserve origin deadlines across different providers, direct/fallback jobs, redirects and resume; a deferred PDF CDN does not block unrelated metadata origins. Older source-only deadlines remain supported. POST requests are not automatically replayed.

For S2, `--anonymous` sends no S2 key and leaves configuration unchanged. Opt into ordered alternate sources with `--fallback-sources arxiv pubmed` for queries or `--fallback-sources unpaywall` for DOI lookup; batch equivalents use the `--s2-` prefix. Successful alternate retrieval is `fallback_success`, retains the S2 failure in `provider_evidence`, and labels records with their actual providers. It does not establish S2/key availability. Fallback rejects S2 citation sorting, field filters and year ranges; see [references/s2-api.md](references/s2-api.md) for the exact contract, time budgets and examples. Do not start simultaneous S2 processes to evade rate limits.

Each requested article has one final outcome with nested source attempts. Exit 0 means the operation completed; 2 is an argument/service/metadata error; 3 means requested downloads or batch jobs are incomplete. Metadata queries may legitimately return no matches. Malformed API items on validated routes produce exit 2 with indexed metadata_errors; usable items in a mixed response remain in exports, without fabricated N/A articles. A `needs_review` PDF can be structurally downloaded successfully: report its identity status separately, never describe it as a confirmed target article. Search-only exports and PDF identity evidence are different evidence layers.

Prefer official APIs and OA sources. Download subscription content only with confirmed authorization. TLS verification stays enabled; secret headers never cross redirect origins. Authenticated acceptance, anonymous success and PDF access are different claims. S2 403 does not reveal the cause of key rejection; Wiley OA downloads do not prove token validity.

## Provider mode contract


- All result counts must be positive. Current CLI limits: Elsevier/IEEE 25; HF/Springer 50; CORE/Wiley/T&F 100; ArXiv XML API 100 and Scrapling 50; S2 relevance 1000. These are supported retrieval limits, not guarantees that the provider returns that many records.
- Search/identifier modes and transport/API modes cannot conflict. Single-article lookups reject search-only filters, counts and sort flags.
- CORE Scrapling rejects `--year`; use API mode. S2 Scrapling rejects `--field` and citation sorting. ArXiv Scrapling rejects date sorting. Elsevier Scrapling rejects nondefault sort and pagination start. HF daily mode uses API and rejects `--scrapling`.
- DOI/PMID/ArXiv-ID metadata uses the provider API even when an optional PDF transport is selected. `--scrapling` on a single article requires `--download` and a supported transport; S2 has no separate single-article Scrapling transport. PubMed PDF transport remains NLM Cloud in both modes. Unpaywall `--scrapling` selects download transport only.
- Springer `--oa`, `--meta` and `--scrapling` are mutually exclusive; explicit API modes require their configured key. The selected mode is also used for dispatch and displayed labels.
- HTTP redirects are followed with a bounded hop count. Secret headers stay on the original origin (scheme, host, port); cross-origin PDF/CDN redirects continue without those headers. TLS verification stays enabled for requests and curl_cffi.


Read [references/s2-api.md](references/s2-api.md) for S2 endpoint semantics, and [references/validation.md](references/validation.md) for repeatable validation and release evidence.
