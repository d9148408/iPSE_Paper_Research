"""Dependency-free identifiers shared by planning and provider execution."""
import re
from urllib.parse import unquote


# Resolver links with or without scheme or "www.", and "doi:" / "DOI " labels.
DOI_PREFIX = r'(?i)^(?:(?:https?://)?(?:www\.)?(?:dx\.)?doi\.org/|doi:\s*|doi\s+(?=10\.))'


def normalize_doi(value):
    value = unquote(str(value or '').strip())
    return re.sub(DOI_PREFIX, '', value).casefold()
