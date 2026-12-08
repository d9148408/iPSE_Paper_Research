# API Keys and Environment Reference

No real API keys are bundled in this skill. `scripts/env_loader.py` loads the dedicated private file into each script's Python process.

## Sole Configuration Source

Use the OS-specific dedicated path in [install-config.md](install-config.md). On Windows it remains `~/AppData/Local/ipse-paper-research/.env`. Run `manage_skill.py init-config` once on a new computer; preserve an existing file.

Only the variables in the table below are loaded. Their file values replace inherited process values; inherited variables absent from the file are removed from the child Python process so other tools cannot silently supply credentials. Unrelated environment variables are left unchanged. Missing optional credentials use the script's existing no-key behavior. A missing file, or one that is not UTF-8 text, stops the run with exit code 2 and a run manifest that names the file; `manage_skill.py doctor --check-config` checks it without printing values.

A value may be quoted with matching quotes. Outside quotes, ` #` starts a comment. A value with an unmatched quote, or template text such as `your_s2_key`, `<key>` or `paste key here`, is treated as blank and reported by `doctor --check-config` as `unusable_value`.

Edit this existing private file when updating credentials. Do not print its values or copy it into installation archives.

Example `.env` format, with every loaded name. Fill in only the values you have; a blank value means not configured:

```text
CROSSREF_EMAIL=
OPENALEX_API_KEY=
ELSEVIER_API_KEY=
SPRINGER_OA_API_KEY=
SPRINGER_META_API_KEY=
SPRINGER_API_KEY=
NCBI_API_KEY=
NCBI_EMAIL=
WILEY_TDM_TOKEN=
CORE_API_KEY=
S2_API_KEY=
UNPAYWALL_EMAIL=
IEEE_API_KEY=
SERPAPI_KEY=
TANDF_API_KEY=
GITHUB_TOKEN=
```

Do not place real keys in `scripts/requirements.txt`, `SKILL.md`, or any committed skill file.

Use `references/env-template.env` as a copyable placeholder template. The package must never include a real `.env` file.

## Key Status and Notes

| Env Var | Database | Required? | Notes |
|---------|----------|-----------|-------|
| `ELSEVIER_API_KEY` | Elsevier Scopus / full text | Yes for API mode | No hardcoded fallback; missing key means Elsevier API mode will fail. |
| `SPRINGER_OA_API_KEY` | Springer Nature OA | Optional | Enables OA API mode. |
| `SPRINGER_META_API_KEY` | Springer Nature metadata | Optional | Enables Meta API mode. |
| `SPRINGER_API_KEY` | Springer alias | Optional | Backward-compatible alias for OA key. |
| `NCBI_API_KEY` | PubMed / NCBI | Optional | Raises NCBI rate limit from 3 req/s to 10 req/s. |
| `NCBI_EMAIL` | PubMed / NCBI identifier | Recommended | NCBI asks tools to identify an email. |
| `WILEY_TDM_TOKEN` | Wiley TDM | Optional | Needed for Wiley TDM full-text API. |
| `CORE_API_KEY` | CORE v3 | Optional | Uses the account quota; availability and expiry must be verified with the provider. |
| `S2_API_KEY` | Semantic Scholar | Optional | `--anonymous` skips this key without changing configuration. 403 rejection may transition to anonymous within the total attempt limit; the cause is undetermined. See [S2 modes and retry policy](s2-api.md). |
| `UNPAYWALL_EMAIL` | Unpaywall | Required for Unpaywall and DOI OA fallback | Supply your own valid email identifier; a blank value disables this route. |
| `IEEE_API_KEY` | IEEE Xplore | Optional | Public endpoint works at lower limits; official key raises quota. |
| `SERPAPI_KEY` | Google Scholar via SerpAPI | Optional | Avoids direct Google Scholar scraping limits. |
| `TANDF_API_KEY` | Taylor & Francis TDM | Optional | Required for T&F TDM API mode. |
| `GITHUB_TOKEN` | GitHub API | Optional | Raises GitHub rate limit. |
| `CROSSREF_EMAIL` | Crossref public metadata | Optional | Polite identification; existing NCBI_EMAIL/UNPAYWALL_EMAIL may also identify requests. No API key required. |
| `OPENALEX_API_KEY` | OpenAlex metadata | Optional | Uses a configured verified key; --anonymous ignores it per invocation. No automatic account registration or cursor harvesting. See discovery.md. |

## Rate Limits

Respect provider response headers, account quotas and `Retry-After`. CORE retry delays accept numeric, HTTP-date and ISO timestamps with bounded retries. Crossref requests identify the maintainer using the configured email and retry 429 a limited number of times. Keep ArXiv API calls at least three seconds apart; the old “3 requests/second” instruction was wrong. NCBI limits are 3 requests/second without a key and 10 with a key; local throttling remains below those limits.

References: [ArXiv API manual](https://info.arxiv.org/help/api/user-manual.html), [NCBI usage guidance](https://www.ncbi.nlm.nih.gov/books/NBK25497/).

## Optional Scrapling Setup

The tested lock file `scripts/requirements-lock.txt` pins Scrapling 0.5.3 with `curl_cffi` 0.17.0, Playwright 1.64.1 and Patchright 1.64.4; install from it rather than from unpinned package names. The default API routes need no browser.

Scrapling modes that drive a browser also need browser binaries. Download them only when a task explicitly needs such a mode, since this fetches browsers from the internet:

```bash
scrapling install
```

After upgrading an environment that already ran `scrapling install` with Scrapling 0.4, run `scrapling install --force`: the old completion marker otherwise skips the download, and Scrapling 0.5 needs the newer Patchright Chromium. Cloudflare challenge solving is never enabled by these routes.
