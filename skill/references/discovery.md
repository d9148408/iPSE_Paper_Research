# Offline planning and general scholarly discovery

## Local checks

```bash
python <skill>/scripts/manage_skill.py doctor --check-runtime --check-config --capabilities
python <skill>/scripts/paper_research.py --capabilities
python <skill>/scripts/paper_research.py -q "chemical process optimization" --source crossref openalex --plan
python <skill>/scripts/paper_research.py --doi 10.7717/peerj.4375 --source unpaywall s2 --download --s2-anonymous --plan
```

All four commands are offline. They read the sole dedicated config, report configured/blank states, and never expose values or probe credentials. They do not create config or result files. A missing config is reported with its canonical path; use `manage_skill.py init-config` to create a blank one if appropriate. Existing settings are never changed by planning.

`--capabilities` is an inventory, with exit 0 even when some sources need settings. Its `modes` describe the default batch interface; provider-specific standalone modes are noted separately. Optional website modes are not automatically selected by the batch planner. `--plan` checks requested modes, counts, download support, required settings and tested runtime dependencies for the primary and each explicitly selected S2 fallback. It exits 0 when all requested routes are locally ready or 2 when any is blocked. Read `blocking_reasons` and `missing_settings` in each job and its `fallbacks`; job `locally_ready` describes the primary, while `requested_routes_ready` includes its fallbacks. The installed key's validity and article rights remain `not_tested`.

`doctor` retains its basic path/dependency-presence checks. `--check-runtime` additionally checks Python 3.11+, installed direct dependency versions against the tested pins and module discovery; it does not run each dependency. `--check-config` checks encoding, assignments, duplicate and unknown settings. Unknown settings are warnings and are ignored just as by the loader; invalid assignments and duplicate recognized settings block the check. When a setting appears more than once, the loader uses its first non-empty usable value (an empty template line or a placeholder does not hide a value below it), and the check reports that same value as configured. Nonempty credentials are not validation evidence. The private file remains the only settings source; inherited keys never satisfy the planner. These inspection commands use only the standard library, so missing third-party dependencies can be reported before installation.

`--plan --resume FILE` reads the saved batch request without executing or updating it. The displayed jobs are the saved candidates; actual execution additionally verifies caches and skips reusable work. Plan time budgets are per-job limits, not a prediction of elapsed time or total API cost. A plan is not a separately executable saved manifest.

## Crossref and OpenAlex

```bash
python <skill>/scripts/crossref_search.py -q "process optimization" --year 2024 --sort citations -n 10 --output-dir ./crossref --export json bibtex ris csv
python <skill>/scripts/openalex_search.py -q "process optimization" --year 2024 --sort date -n 10 --anonymous --output-dir ./openalex --export json bibtex ris csv
python <skill>/scripts/crossref_search.py --doi 10.7717/peerj.4375 --output-dir ./crossref
python <skill>/scripts/openalex_search.py --doi 10.7717/peerj.4375 --anonymous --output-dir ./openalex
python <skill>/scripts/paper_research.py -q "process optimization" --source crossref openalex --openalex-anonymous -n 5 --output-dir ./discovery --export json bibtex ris
```

Both standalone scripts support one keyword query or exact DOI lookup, 1..100 search results, `--year`, `--sort relevance|date|citations`, and all standard exports. Four-digit publication years (1000..9999), including historical years such as 1899, are retained in canonical records and exports. Date inputs contribute their year component; this is not full calendar-date validation. Search-only options are rejected with DOI lookup. A query retrieves one page; the manifest includes total/returned counts and truncation. There is no hidden cursor crawl, account registration or automatic purchase. HTTP 404 for an exact DOI yields no match; a different returned DOI is rejected rather than silently substituting a related work.

Crossref needs no API key. Optional `CROSSREF_EMAIL` selects polite identification; existing `NCBI_EMAIL` or `UNPAYWALL_EMAIL` are fallback identifiers. OpenAlex basic queries work anonymously subject to current provider limits. Optional `OPENALEX_API_KEY` is sent as a bearer header; `--anonymous` (batch: `--openalex-anonymous`) ignores it for that request without modifying config. A 401/403 is reported as a service error; it does not trigger an unbounded fallback or infer why a key was rejected. Shared bounded HTTP handles 429 and server errors.

These two adapters retrieve **metadata and OA/PDF-link hints**, not PDFs. `--download` is rejected. After discovery, pass an exact DOI to an existing download provider, such as Unpaywall (requires your email) or S2, and inspect its PDF identity/version evidence. An OA location is a candidate, not proof of a successfully downloaded or correctly identified article. PDF version policies do not filter these metadata searches.

Author arrays preserve individual names. Missing or nameless Crossref/OpenAlex author slots make authors_complete false even when other names are usable; raw slots remain in provider evidence. OpenAlex inverted abstracts are reconstructed with bounded position validation; AI-generated summaries are not substituted for original abstracts. Original provider records, volume/issue/page fields, OA locations and licenses are retained in the source record inside JSON. Standard BibTeX/RIS/CSV exports retain their existing field subset; use JSON for fields absent from those formats. OpenAlex IDs participate in strong-ID deduplication. An OA location's version does not become the canonical work's publication version.

Generic Crossref query and DOI lookup validate records individually. A mixed response exports usable articles and records each rejected item at its original zero-based index in `provider_evidence.crossref.metadata_errors`, then returns exit 2. A batch retains those partial records while marking the source failed (batch exit 3); `--retry-failed` retries that source. Missing authors remain an incomplete empty list, and title-only works remain useful. Invalid title/DOI or nested field types cannot become fabricated bibliography text. Invalid response envelopes or non-list collections fail before item parsing. A genuinely empty list and an exact-DOI 404 remain valid no-match results; a different returned DOI is rejected before capture. OpenAlex's existing parsing contract is unchanged. Unusable optional author slots remain incomplete evidence, and an unparseable string/integer year becomes a null canonical year; useful title/DOI records and raw values are retained. These optional-value cases differ from invalid response/item structures, author collection types, titles, DOI identities and nested field types, which are errors.

## Official references

- [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) and [access/rate limits](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/).
- [OpenAlex authentication](https://help.openalex.org/api/authentication/), [paging](https://help.openalex.org/api/paging/), [work attributes](https://help.openalex.org/data/works/attributes/) and [DOI lookup](https://help.openalex.org/api/get-single-entities/).

Checked 2026-12-03: OpenAlex documents 100 as the supported page size; legacy 200 is deprecated. Basic anonymous requests are allowed, while cursor paging past the first page needs a verified free key. The toolkit uses one page and never assumes an unlimited free quota.
