"""Load this toolkit installation's settings from its dedicated private file.

Only paper-research settings are exported to the current Python process.
The file is authoritative; inherited credentials cannot select another source.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def config_path(home=None, platform=None):
    """One dedicated file per OS; no cwd, skill-local, or inherited-key fallback."""
    home = Path(home) if home is not None else Path.home()
    platform = platform or sys.platform
    if platform == 'win32':
        return home / 'AppData' / 'Local' / 'ipse-paper-research' / '.env'
    if platform == 'darwin':
        return home / 'Library' / 'Application Support' / 'ipse-paper-research' / '.env'
    return home / '.config' / 'ipse-paper-research' / '.env'


ENV_FILE = config_path()
CONFIG_KEYS = frozenset({
    "CROSSREF_EMAIL",
    "OPENALEX_API_KEY",
    "CORE_API_KEY",
    "ELSEVIER_API_KEY",
    "GITHUB_TOKEN",
    "IEEE_API_KEY",
    "NCBI_API_KEY",
    "NCBI_EMAIL",
    "S2_API_KEY",
    "SERPAPI_KEY",
    "SPRINGER_API_KEY",
    "SPRINGER_META_API_KEY",
    "SPRINGER_OA_API_KEY",
    "TANDF_API_KEY",
    "UNPAYWALL_EMAIL",
    "WILEY_TDM_TOKEN",
})


def _parse_env_line(line: str) -> tuple[str, str] | None:
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None

    key, value = line.split("=", 1)
    key = key.strip()
    value = value.strip().strip("\"'")
    if not key:
        return None
    return key, value


def load_env() -> None:
    """Read the sole configuration file, or raise if it cannot be read."""
    lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    values: dict[str, str] = {}
    for line in lines:
        parsed = _parse_env_line(line)
        if not parsed:
            continue
        key, value = parsed
        if key in CONFIG_KEYS:
            values.setdefault(key, value)

    for key in CONFIG_KEYS:
        if key in values:
            os.environ[key] = values[key]
        else:
            os.environ.pop(key, None)
