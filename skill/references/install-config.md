# Portable installation and packaging

本技能由 **逢甲大學化工系 智慧程序系統工程實驗室（莊曜禎老師）** 開發。

Choose one installation directory from the target agent's actual configuration; no product-specific directory is assumed. Keep the package intact and register it once. Backups and ZIPs belong outside every active skill/tool discovery directory. Provider availability depends on the execution environment's network and credentials.

## Agent integration

| Agent capability | Integration |
|---|---|
| Native SKILL.md support | Install under the configured skill root and load the package using that agent's supported mechanism. |
| Command/tool execution without a skill loader | Install once in a stable directory outside temporary storage. Register `<python> -X utf8 <install>/scripts/paper_research.py` as a command tool, passing arguments as separate values, and supply SKILL.md as usage instructions. |
| Remote/container execution | Install the package and Python dependencies inside the actual execution environment. Keep its dedicated config and output storage persistent. |
| No execution tools | First connect an execution backend with filesystem, Python and outbound HTTPS access; a file attachment alone cannot execute this toolkit. |

Unknown optional UI metadata under `agents/` can be ignored without changing package files. Do not assume a particular skill selector or invocation prefix. Verify both file integrity and the path actually used by the registered tool. For shared environments, use one package installation and avoid duplicate registrations within each agent.

## First installation

1. Verify archive hashes using the supplied release digest and `python <unpacked-skill>/scripts/manage_skill.py verify <archive.zip>`. The internal manifest detects corruption; it is not a digital signature or proof of publisher authenticity.
2. Put the package in the chosen skill/tool directory and register that single location. On upgrade, retain the existing private config and outputs; review the release file list before replacing the installed skill files.
3. Use Python 3.11+; create a virtual environment outside the skill (`python -m venv <venv>`). Set `<python>` below to that environment's interpreter (`<venv>/Scripts/python.exe` on Windows, `<venv>/bin/python` elsewhere).
4. Run `<python> -m pip install -r <skill>/scripts/requirements.txt`. This pins direct dependencies. `requirements-lock.txt` records the fully resolved Windows/Python 3.12 test environment; use it for equivalent environments, not blindly across platforms.
5. Run `<python> <skill>/scripts/manage_skill.py init-config`. It creates an empty template only when no config exists.
6. Fill only the needed values in that dedicated file. Never put real values in the bundled template. Then run `<python> <skill>/scripts/manage_skill.py doctor --check-runtime --check-config --capabilities` and the offline validation below. Upgrades preserve existing config; optional `CROSSREF_EMAIL` and `OPENALEX_API_KEY` may be left absent for public discovery.

The sole config is derived from the current user's home:

| OS | Private config |
|---|---|
| Windows | `~/AppData/Local/ipse-paper-research/.env` |
| macOS | `~/Library/Application Support/ipse-paper-research/.env` |
| Linux | `~/.config/ipse-paper-research/.env` |

Existing Windows installations keep the same path. No environment-variable path override or search of another agent's directory is performed. Missing or unreadable config is an explicit error. Empty optional fields allow the provider's documented public route. Inherited credentials cannot supplement or override this file.

ArXiv's cross-process API scheduler creates `http-state/arxiv.json` and `http-state/arxiv.lock` beside that file. They contain only a request timestamp/OS lock, are not configuration or credentials, and must stay outside the skill archive. Keep that directory writable by the execution user. OS locks release automatically when a process exits; an invalid clock/state produces an explicit error instead of bypassing the rate limit.

## Verification

```bash
<python> -m unittest discover -s <skill>/tests -v
<python> <skill>/scripts/manage_skill.py doctor
<python> <skill>/scripts/paper_research.py -q "process optimization" --source crossref openalex --plan
```

The optional legacy HTML/scraper fixture suite additionally requires `scripts/requirements-test.txt`; no browser download is required for those fixtures. See `validation.md` for live probes. Runtime package installation does not run live API tests or copy credentials.

For full release verification, install the test dependencies and require zero failures/errors. Windows requires zero skips. On macOS/Linux, the only expected platform skip is `test_release_220.Release220.test_failed_job_assignment_cannot_start_provider` with reason `Windows Job Object gate`; dependency-related or other skips remain incomplete validation. Record actual results and platform instead of treating an expected platform skip as missing dependencies.

## Release archive

```bash
<python> <skill>/scripts/manage_skill.py package --output <outside-skill>/ipse-paper-research-2.2.12.zip
<python> <skill>/scripts/manage_skill.py verify <outside-skill>/ipse-paper-research-2.2.12.zip
```

The packager includes only skill instructions, scripts, references, UI metadata and tests. It rejects private .env files, nonempty config templates, unexpected artifacts, machine-specific paths and configured private values. It omits bytecode caches. Every included file has SHA-256 and byte count in `package-manifest.json`; ZIP timestamps are fixed for reproducibility. Never distribute local audit directories, downloaded PDFs, logs, real configuration, or virtual environments. Repackaging an unpacked archive is supported; its old generated package-manifest is replaced.
