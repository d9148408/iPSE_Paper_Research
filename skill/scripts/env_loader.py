"""Load this toolkit installation's settings from its dedicated private file.

Only paper-research settings are exported to the current Python process.
The file is authoritative; inherited credentials cannot select another source.
"""

from __future__ import annotations

import os
import re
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


# Template text left in place of a value, e.g. "your_s2_key" or "<key>".
_PLACEHOLDER = re.compile(r"(?i)your[_\-\s].*|<[^>]*>|x{3,}|changeme|paste\b.*|replace\b.*|todo")
LOAD_ERROR = None


def is_placeholder(value):
    """Template text such as "your_s2_key"; an e-mail address never is."""
    return '@' not in value and bool(_PLACEHOLDER.fullmatch(value))


class ConfigError(OSError):
    pass


def _parse_env_line(line: str) -> tuple[str, str | None] | None:
    """Return (key, value); value is None when it cannot be read reliably.

    A value may be quoted with matching quotes. Without quotes, " #" starts a
    comment. A placeholder or an unmatched quote is not a value.
    """
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None

    key, value = line.split("=", 1)
    key = key.strip()
    if not key:
        return None
    value = value.strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        after = value[end + 1:].strip() if end > 0 else ""
        if end < 0 or (after and not after.startswith("#")):
            return key, None
        value = value[1:end].strip()
    else:
        value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        if value[-1:] in ("'", '"'):
            return key, None
    if is_placeholder(value):
        return key, None
    return key, value


def load_env(strict: bool = True) -> None:
    """Read the sole configuration file.

    strict=False keeps an import from failing: the problem is kept in
    LOAD_ERROR and reported when the command starts its run (configure_common),
    so that it ends with exit 2 and a run manifest instead of a traceback.
    """
    global LOAD_ERROR
    try:
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as error:
        reason = "it does not exist" if isinstance(error, FileNotFoundError) else (
            "it is not UTF-8 text" if isinstance(error, UnicodeError) else type(error).__name__)
        LOAD_ERROR = (f"Cannot read the configuration file {ENV_FILE} ({reason}). Create it with "
                      "manage_skill.py init-config or save it as UTF-8, then check it with "
                      "manage_skill.py doctor --check-config")
        for key in CONFIG_KEYS:
            os.environ.pop(key, None)
        if strict:
            raise ConfigError(LOAD_ERROR) from None
        return
    LOAD_ERROR = None
    # The first non-empty, usable assignment of a key wins; an empty template
    # line or a placeholder does not hide a value set further down.
    # research_capabilities.inspect_config applies the same rule.
    values: dict[str, str] = {}
    for line in lines:
        parsed = _parse_env_line(line)
        if not parsed or not parsed[1]:
            continue
        key, value = parsed
        if key in CONFIG_KEYS:
            values.setdefault(key, value)

    for key in CONFIG_KEYS:
        if key in values:
            os.environ[key] = values[key]
        else:
            os.environ.pop(key, None)
