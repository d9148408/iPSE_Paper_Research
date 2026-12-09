"""Dependency-free identifiers shared by planning and provider execution."""
import re
from urllib.parse import unquote


# Resolver links with or without scheme or "www.", and "doi:" / "DOI " labels.
DOI_PREFIX = r'(?i)^(?:(?:https?://)?(?:www\.)?(?:dx\.)?doi\.org/|doi:\s*|doi\s+(?=10\.))'
_PERCENT = '\x00'


def bare_doi(value):
    """A DOI without resolver prefix, URL encoding or surrounding space.

    Decoding happens before the prefix is removed, so an encoded resolver link
    loses its prefix too. "%25" (a literal percent sign) stays encoded, so
    that cleaning an already clean DOI again never changes it.
    """
    value = str(value or '').replace(_PERCENT, '').strip()
    value = unquote(value.replace('%25', _PERCENT)).replace(_PERCENT, '%25').strip()
    return re.sub(DOI_PREFIX, '', value).strip()


def normalize_doi(value):
    return bare_doi(value).casefold()
