# Semantic Scholar API

Official references: [API access and keys](https://www.semanticscholar.org/product/api#api-key), [Graph API](https://api.semanticscholar.org/api-docs/graph).

## Authentication and anonymous mode

Default: use the dedicated configuration's `S2_API_KEY`, or anonymous access when it is absent. `--anonymous` ignores that key for S2 requests without modifying the file or process environment. An authenticated 403 is recorded as a rejection of unknown cause; one anonymous transition is permitted within the same total attempt limit. Subsequent requests in that invocation remain anonymous. The attempt log distinguishes key and anonymous calls; anonymous success does not establish key validity. No implicit `.netrc` authentication or browser cookies are sent to the S2 metadata API. Metadata redirects are rejected; PDF downloads retain the shared secure redirect handling.

Anonymous quota is shared among callers. The official site describes a 1,000 RPS shared pool, which can be throttled further, and an introductory 1 RPS keyed limit. Neither promises availability to an individual computer. This implementation waits at least five seconds after the previous anonymous response, or one second for keyed requests, within one process. Multiple simultaneous invocations do not share a cross-process limiter; run S2 jobs sequentially.

TLS verification remains enabled. Requests' `REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE` take priority; S2 also honors an existing `SSL_CERT_FILE` when neither is set. A missing/invalid trust bundle is an error, never a reason to disable verification.

## Finite retry policy

- `--max-attempts 1..4` includes the initial request and any 403-to-anonymous transition; default **3** per API request/page.
- `--retry-budget 0..105` limits backoff sleep per request/page; default **45 seconds**. Normal pacing and socket time are separate. Zero means immediate deferral on a retryable failure.
- Retry 429/502/503/504 and connection/time-out failures. Backoff is 15, 30, then 60 seconds when needed; honor a longer numeric/HTTP-date `Retry-After`. A shorter server delay still observes the local pacing interval.
- If attempts or wait budget run out, record `RetryDeferred` and `retry_at`; never shorten a longer server delay or convert the error to a successful empty result. A future deadline prevents further S2 calls in that process. Certificate errors and other HTTP errors are not repeatedly retried.
- There is one retry layer for S2 metadata; shared GET retries are not nested underneath it.

## Search semantics

| Requested behavior | Endpoint | Pagination |
|---|---|---|
| Relevance (default) | `/graph/v1/paper/search` | `limit` up to 100, then provider `next` / offset; this CLI caps relevance at 1,000 |
| Citation ranking | `/graph/v1/paper/search/bulk` with `sort=citationCount:desc` | continuation `token`; no invented limit or local reordering of a truncated sample |

Both modes forward supported year and field filters and preserve server order. Bulk does not support the `tldr` field. A successful empty search remains empty; it does not trigger alternate-provider searches.

## Optional alternate sources

Fallback is off by default. After an S2 metadata failure, `--fallback-sources` tries sources in the given order until one returns nonempty records and completes the requested operation. Keyword queries support `arxiv pubmed`; DOI lookup supports `unpaywall`. Unpaywall needs the receiving computer's configured email. Provider-specific dependencies and credentials still apply. Each alternate process has a 90-second budget. Query results are independently retrieved using that provider's relevance order and coverage, so they are not equivalent S2 results or S2 citation rankings.

Fallback rejects S2 field filters, citation sorting, and year ranges rather than dropping those conditions. A single four-digit year is forwarded. An ArXiv fallback is explicitly skipped for a requested count over its 100-record API limit. Partial/failed/empty alternate outcomes remain in `provider_evidence.fallback_attempts` with their child manifest paths. If no alternate completes, return an error; available partial records/artifacts remain inspectable.

Successful fallback has `status: fallback_success`, `fallback_used: true`, the original S2 failure/retry deadline, and actual `effective_sources`. Normalized records retain their real providers, never synthetic S2 attribution. Exit 0 indicates the alternate operation completed, not that S2 or its key worked. When S2 returned some rows before a later page failed, those rows are kept, the alternate source is asked only for the remaining count, S2 stays `incomplete`, and the command exits 2. In a batch, a later attempt that again leaves S2 short (for example because it waited out the S2 retry deadline and used only the alternate source) keeps the earlier S2 rows and the job stays failed, so that `--resume` retries S2. Downloads use the alternate module's existing PDF validation/version/cache rules; `--export` and `--save` retain provenance. Metadata success without an available PDF does not initiate a new keyword search; the normal DOI OA download fallback still applies.

```bash
python -X utf8 <skill>/scripts/s2_search.py -q "process optimization" -n 3 --anonymous --fallback-sources arxiv pubmed --output-dir ./papers --export json ris
python -X utf8 <skill>/scripts/s2_search.py --doi 10.1371/journal.pone.0000308 --anonymous --fallback-sources unpaywall --download --output-dir ./papers
python -X utf8 <skill>/scripts/paper_research.py -q "process optimization" --source s2 -n 3 --s2-anonymous --s2-max-attempts 3 --s2-retry-budget 45 --s2-fallback-sources arxiv pubmed --output-dir ./papers
```

Batch equivalents have the `--s2-` prefix. They are saved in the batch manifest and cannot be changed during `--resume`. The batch default job timeout is 300 seconds and remains adjustable. A job timeout can end the operation before all planned attempts/sources; it is not successful completion. S2 deadlines are forwarded to subsequent children, allowing alternate sources without calling S2 early. Actual provider cooldowns are shared between direct and fallback paths and reconstructed on resume. Existing successful fallback jobs can be reused under the same artifact validation rules. Standalone commands do not load previous manifests automatically; honor their saved `retry_at` before starting another invocation.

## Full text and receiving-computer checks

Use provider OA URLs or ArXiv identifiers; DOI landing pages are not PDF bytes. Common structural/hash and identity/version checks apply to downloads. A saved metadata record does not imply full-text availability. This package includes neither credentials nor credential-validity guarantees for another computer. Validate authenticated acceptance, anonymous availability, alternate-provider behavior and PDF access separately.
