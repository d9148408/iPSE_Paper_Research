"""Dependency-free identifiers shared by planning and provider execution."""
import re
from urllib.parse import unquote


def normalize_doi(value):
    value = unquote(str(value or '').strip())
    return re.sub(r'(?i)^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value).casefold()
