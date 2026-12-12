"""Shared error reporting and verified PDF storage for the paper tools."""
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from hashlib import sha256, md5
from io import BytesIO
from pathlib import Path
import argparse
import inspect
import math
import random
import stat
import subprocess
import zlib
import json
import os
import re
import sys
import tempfile
import time
from urllib.parse import quote, quote_plus, urlsplit, parse_qs, urljoin, unquote
import xml.etree.ElementTree as ET

import requests
from pypdf.errors import DependencyError, PyPdfError
from pypdf.generic import IndirectObject, DictionaryObject, ArrayObject, StreamObject, NullObject
from pdf_evidence import predictor_image_length, read_pdf
from research_identifiers import normalize_doi, bare_doi, DOI_PREFIX
from research_cli import explicit_options


class ResearchError(RuntimeError):
    """A provider or parsing failure, distinct from a successful empty search."""


class InvalidPdfError(ResearchError):
    pass


class InvalidJsonError(ResearchError, ValueError):
    """A reply that is not JSON: recoverable per article, and still a ValueError
    for callers that already treat a decoding failure as malformed metadata."""


class InvalidUrlError(ResearchError, ValueError):
    """A URL whose origin cannot be read (for example a non-numeric port)."""


DEFERRED_RETRIES = []
# A server's delay is honoured up to a day; a larger value (or a malformed
# far-future date) would otherwise block a source for years.
MAX_RETRY_DEFERRAL = 24 * 3600


class RetryDeferred(ResearchError):
    def __init__(self, seconds, message='Server requested a later retry', origin=None):
        requested = seconds
        seconds = min(max(0.0, float(seconds)), MAX_RETRY_DEFERRAL) if math.isfinite(float(seconds)) \
            else MAX_RETRY_DEFERRAL
        self.retry_after = seconds
        self.retry_at = datetime.fromtimestamp(time.time() + seconds, timezone.utc).isoformat()
        self.origin = origin_name(origin) if origin else None
        DEFERRED_RETRIES.append({'retry_after': seconds, 'retry_at': self.retry_at,
                                **({'requested_retry_after': repr(requested)} if requested != seconds else {}),
                                **({'origin': self.origin} if self.origin else {})})
        super().__init__(f'{message}; retry_after={seconds:g}s; retry_at={self.retry_at}')


SETTINGS = {'max_bytes': 100 * 1024 * 1024, 'version_policy': 'any', 'validation_seconds': 30}
PDF_VALIDATION_VERSION = 'article-evidence-v7'
_RETRY_NOT_BEFORE = {}
_PDF_EXPECTED = {}
_ARTICLE_CONTEXT = ContextVar('article_context', default=None)


_SECRET_NAMES = r'(?:api[_-]?key|access_token|token|email|authorization|x-amz-signature|signature|policy|key-pair-id)'
# A URL nested in a query parameter percent-encodes its separators: "token%3Dvalue%26next".
_EQUALS = r'(?:=|%3[dD])'
_SECRET_VALUE = r'(?:(?!%26)[^&#\s"\'<>])+'


def _mask_known(text):
    """Mask configured values and credential-bearing download paths."""
    from env_loader import CONFIG_KEYS
    values = {os.environ.get(key, "") for key in CONFIG_KEYS}
    for value in sorted(values - {""}, key=len, reverse=True):
        for form in {value, quote(value, safe=""), quote_plus(value)}:
            text = text.replace(form, "[REDACTED]")
    return re.sub(r"https://alm\.wiley\.com/alm/api/v2/download/[^\s\"'<>?]+",
                  "https://alm.wiley.com/alm/api/v2/download/[REDACTED]", text)


def safe_error(error) -> str:
    """Free-text diagnostics: mask any credential-like assignment."""
    return re.sub(r'(?i)(' + _SECRET_NAMES + _EQUALS + r')' + _SECRET_VALUE, r'\1[REDACTED]', _mask_known(str(error)))


def safe_data(value):
    """Mask a JSON-compatible structure value by value.

    Bibliographic prose may legitimately say policy=0.9, so assignments are
    credentials only inside URLs, query strings and URL parameters.
    """
    assignment = r'(?i)(' + _SECRET_NAMES + _EQUALS + r')' + _SECRET_VALUE
    parameter = r'(?i)((?:[?&#]|&amp;|%3F|%26)[\w.\-]*' + _SECRET_NAMES + _EQUALS + r')' + _SECRET_VALUE
    query_string = r'[^\s=&?]+=[^\s&]*(?:&[^\s=&]+=[^\s&]*)*'

    def hide(text):
        return re.sub(assignment, r'\1[REDACTED]', text)

    def mask(item):
        if isinstance(item, dict):
            return {mask(key): mask(child) for key, child in item.items()}
        if isinstance(item, list):
            return [mask(child) for child in item]
        if isinstance(item, str):
            item = _mask_known(item)
            if re.fullmatch(query_string, item):
                return hide(item)
            item = re.sub(r'(?i)https?://[^\s"\'<>]+', lambda url: hide(url[0]), item)
            return re.sub(parameter, r'\1[REDACTED]', item)
        return item
    return mask(json.loads(json.dumps(value, ensure_ascii=False, default=str)))


class SafeResponse:
    def __init__(self, response):
        self._response = response

    def __getattr__(self, name):
        return getattr(self._response, name)

    def __bool__(self):
        return bool(self._response)

    @property
    def content(self):
        if '_bounded_content' in self.__dict__:
            return self._bounded_content
        limit = SETTINGS['max_bytes']
        declared = self._response.headers.get('Content-Length')
        if declared and str(declared).isdigit() and int(declared) > limit:
            self._response.close()
            raise ResearchError('Response exceeds configured byte limit')
        total, digest, started = 0, sha256(), time.monotonic()
        try:
            with tempfile.TemporaryFile() as stream:
                for chunk in self._response.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > limit or time.monotonic() - started > 120:
                        raise ResearchError('Response exceeded byte limit or 120s transfer budget')
                    digest.update(chunk)
                    stream.write(chunk)
                stream.seek(0)
                self._bounded_content = stream.read()
                self.transfer_sha256 = digest.hexdigest()
        finally:
            self._response.close()
        return self._bounded_content

    @property
    def text(self):
        return self.content.decode(getattr(self._response, 'encoding', None) or 'utf-8', errors='replace')

    def raise_for_status(self):
        try:
            self._response.raise_for_status()
        except requests.HTTPError as error:
            self._response.close()
            raise requests.HTTPError(safe_error(error), response=self._response) from None

    def json(self, *args, **kwargs):
        try:
            data = json.loads(self.content, *args, **kwargs)
        except (ValueError, RecursionError) as error:
            raise InvalidJsonError('Provider returned a non-JSON response: ' + safe_error(error)[:200]) from None
        if isinstance(data, dict):
            error = data.get("error") or data.get("errors") or data.get("service-error") or data.get("error-response")
            if error or data.get("status") == "error":
                raise ResearchError("Provider returned an error response: " + safe_error(error or data.get("message"))[:500])
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._response.close()


def oa_locations(data):
    """Unpaywall locations that are objects, with text-only URL fields.

    "oa_locations": null, a non-object entry or a non-text URL is skipped,
    so that one malformed location cannot end a batch.
    """
    raw = [data.get('best_oa_location'), *(data.get('oa_locations') or [])] if isinstance(data, dict) else []
    found = []
    for location in raw:
        if not isinstance(location, dict):
            continue
        location = {key: value for key, value in location.items()
                    if not key.startswith('url') or isinstance(value, str)}
        found.append(location)
    return found


def metadata_object(payload, *path):
    value = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            raise ResearchError('Metadata response is missing object: ' + '.'.join(path))
        value = value[key]
    if not isinstance(value, dict):
        raise ResearchError('Metadata response must be an object: ' + '.'.join(path))
    return value


def metadata_records(payload, *path):
    value = payload
    for key in path:
        if not isinstance(value, dict) or key not in value:
            raise ResearchError('Metadata response is missing records: ' + '.'.join(path))
        value = value[key]
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ResearchError('Metadata records must be a list of objects: ' + '.'.join(path))
    return value


def selector_text(nodes, default=''):
    """Read a single selected element without losing nested inline text."""
    if not nodes:
        return default
    node = nodes if hasattr(nodes, 'attrib') else nodes[0]
    value = ''.join(node.xpath('.//text()').getall())
    return re.sub(r'\s+', ' ', value).strip() or default


def clean_doi(value):
    """Drop a resolver or doi: prefix and any URL percent-encoding."""
    return bare_doi(value)


def doi_path(doi):
    """DOI as a URL path: a raw # or ? would cut the identifier short."""
    return quote(clean_doi(doi), safe='/():;')


def require_doi(requested, resolved):
    if not normalize_doi(resolved) or normalize_doi(requested) != normalize_doi(resolved):
        raise ResearchError('Provider DOI identity mismatch or missing DOI')
    return normalize_doi(resolved)


def arxiv_identity(value):
    value = str(value or '').strip()
    if '://' in value:
        parsed = urlsplit(value)
        if parsed.hostname not in {'arxiv.org', 'export.arxiv.org', 'www.arxiv.org'} or not parsed.path.startswith('/abs/'):
            raise ResearchError('Invalid ArXiv entry identity')
        value = parsed.path.removeprefix('/abs/')
    if not re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.\-]+/\d{7})(?:v[1-9]\d*)?', value):
        raise ResearchError('Invalid ArXiv article ID')
    return value


def atom_root(text):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise ResearchError('Invalid ArXiv XML: ' + safe_error(error)) from None
    if root.tag != '{http://www.w3.org/2005/Atom}feed':
        raise ResearchError('Unexpected ArXiv response root')
    ns = {'a': 'http://www.w3.org/2005/Atom'}
    for entry in root.findall('a:entry', ns):
        if entry.findtext('a:title', '', ns).strip().casefold() == 'error':
            raise ResearchError('ArXiv error feed: ' + entry.findtext('a:summary', '', ns))
        arxiv_identity(entry.findtext('a:id', '', ns))
        if not entry.findtext('a:title', '', ns).strip():
            raise ResearchError('ArXiv entry is missing a title')
    return root


def positive_int(value):
    try:
        number = int(value)
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError('count must be a positive integer') from None
    if number < 1:
        raise argparse.ArgumentTypeError('count must be a positive integer')
    return number


def validate_count(function):
    """Enforce supported limits for direct Python callers as well as CLI users."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        bound = inspect.signature(function).bind(*args, **kwargs)
        bound.apply_defaults()
        count = bound.arguments.get('count')
        if count is not None:
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise ResearchError('count must be a positive integer')
            limits = {'hf_search': 50, 'core_search': 100, 'elsevier_search': 25,
                      'ieee_search': 25, 'wiley_search': 100, 'tandf_search': 100,
                      'springer_search': 50}
            limit = limits.get(function.__module__)
            if function.__module__ == 'arxiv_download' and function.__name__ in {'search_arxiv_api', 'search_arxiv_lib'}:
                limit = 100
            if limit and count > limit:
                raise ResearchError(f'count exceeds supported maximum {limit}')
        result = function(*args, **kwargs)
        if function.__name__ == 'search_scrapling' and function.__module__ != 'gscholar_search':
            _note_first_page(result, count)
        return result
    return wrapped


def _note_first_page(result, count):
    """Scrapling search routes read one results page; say so when it held fewer than asked.

    Following further pages would multiply requests to publisher sites, so a
    short list is reported instead. The site may simply have fewer matches.
    """
    rows = result.get('results') if isinstance(result, dict) else result
    if isinstance(result, dict) and result.get('transport_fallback'):
        return   # the standard search ran instead and reads more than one page
    if not count or not isinstance(rows, list) or len(rows) >= count:
        return
    note = {'requested': count, 'returned': len(rows),
            'reason': 'Scrapling mode reads the first results page only; more matches may exist. '
                      'Use the API mode for a longer list.'}
    print(f"  ℹ️  Scrapling：第一個結果頁只取得 {len(rows)} / {count} 筆"
          f"（Scrapling reads the first results page only）")
    from research_cli import STATE
    if STATE:
        STATE.setdefault('provider_evidence', {})['first_page_only'] = note


def validate_cli(parser, args, module):
    """Reject conflicting modes and flags whose semantics the route cannot honor."""
    if getattr(args, 'doi', None):
        args.doi = clean_doi(args.doi)
        if not args.doi:
            parser.error('--doi has no identifier after the doi.org or doi: prefix')
    values = vars(args)
    selected = [name for name in ('query', 'doi', 'pmid', 'arxiv_id', 'daily', 'title', 'list_venues') if values.get(name)]
    if len(selected) > 1:
        parser.error('Choose one lookup/search mode: ' + ', '.join(selected))
    modes = [name for name in ('scrapling', 'api', 'oa', 'meta') if values.get(name)]
    if len(modes) > 1:
        parser.error('Modes are mutually exclusive: ' + ', '.join(modes))
    scrapling = values.get('scrapling', False)
    limits = {'elsevier_search': 25, 'ieee_search': 25, 'hf_search': 50, 'core_search': 100, 'wiley_search': 100, 'tandf_search': 100, 'springer_search': 50}
    if module == 'arxiv_download':
        limits[module] = 50 if scrapling else 100
    if module == 's2_search' and not scrapling and values.get('sort') == 'relevance':
        limits[module] = 1000
    if values.get('count', 1) > limits.get(module, float('inf')):
        parser.error(f"This mode supports count <= {limits[module]}")
    if values.get('start', 0) < 0:
        parser.error('start must not be negative')
    explicit = explicit_options(parser, sys.argv[1:])
    single = any(values.get(name) for name in ('doi', 'pmid', 'arxiv_id'))
    if single:
        ignored = explicit & {'--query', '-q', '--year', '-y', '--count', '-n', '--sort', '--field', '--category', '-c', '--pmc-only', '--start', '-s', '--oa', '--meta'}
        if ignored:
            parser.error('Single-article lookup does not accept search flags: ' + ', '.join(sorted(ignored)))
    if scrapling:
        if module == 'core_search' and values.get('year'):
            parser.error('CORE Scrapling does not support --year; use API mode')
        if module == 's2_search' and (values.get('field') or values.get('sort') != 'relevance'):
            parser.error('S2 Scrapling supports relevance only and no --field; use API mode')
        if module == 'arxiv_download' and values.get('sort') != 'relevance':
            parser.error('ArXiv Scrapling supports relevance only; use --api for date sorting')
        if module == 'elsevier_search' and (values.get('start') or values.get('sort') != 'relevancy'):
            parser.error('Elsevier Scrapling does not support --start or non-default --sort')
        if module == 'hf_search' and values.get('daily'):
            parser.error('HF --daily is API-only; omit --scrapling')
        if single and (module == 's2_search' or not values.get('download')):
            parser.error('Single-article metadata uses API; --scrapling requires a supported --download route')
        if module == 'unpaywall' and not values.get('download'):
            parser.error('Unpaywall --scrapling only selects PDF transport; add --download')


def validate_search_page(page, *, empty=False):
    """Require a successful non-challenge page; empty results need an explicit signal."""
    status = getattr(page, 'status', None) or getattr(page, 'status_code', None)
    if status is not None and int(status) >= 400:
        raise ResearchError(f'Search page HTTP {status}')
    url = str(getattr(page, 'url', '') or '')
    if re.search(r'/(?:sorry|captcha)(?:/|[?])', url.casefold()):
        raise ResearchError('Search provider returned a challenge URL')
    body = ' '.join(page.css('::text').getall()).casefold()
    title = str(page.css('title::text').get('') or '').casefold()
    challenge_title = re.match(r'^(?:access denied|just a moment|verify you are human|checking your browser|captcha)(?:[.!:]?$|\s*[|—-])', title.strip())
    challenge_form = page.css('#challenge-form, #challenge-running, #cf-challenge-running, form[action*="/sorry/"], iframe[src*="recaptcha"]')
    results_present = page.css('li.arxiv-result, article, .gs_r, .cl-paper-row, [data-test-id="paper-row"], [class*="resultCard"], [class*="result-card"], .docsum-content, .search-result-title, .gsc-webResult, .issue-item, .search__item, .search-result, .List-results-items')
    body_challenge = not results_present and any(marker in body for marker in ('verify you are human', 'unusual traffic', 'access denied', 'just a moment', 'checking your browser', 'enable javascript and cookies', 'complete the captcha'))
    if challenge_title or challenge_form or body_challenge:
        raise ResearchError('Search provider returned a challenge or access-denied page')
    if empty and not re.search(r'(?:no (?:search )?(?:results|matches|papers|articles)(?: were| found| for|\b)|0 (?:results|papers|articles)|did not match any|your search returned no)', body):
        raise ResearchError('Unrecognized search page: no results selector and no explicit zero-results signal')


def _origin(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        # "host:80a" or "host:99999": one bad link fails only its own article.
        raise InvalidUrlError('Invalid URL port or host') from None
    return parsed.scheme.lower(), (parsed.hostname or '').lower(), port or (443 if parsed.scheme == 'https' else 80)


def origin_name(url):
    scheme, host, port = _origin(url)
    if scheme not in {'http', 'https'} or not host:
        raise ResearchError('Invalid HTTP origin deadline')
    host = '[' + host + ']' if ':' in host else host
    return f'{scheme}://{host}:{port}'


def enforce_origin_deadline(url):
    """Apply batch-inherited origin deadlines before every actual request/hop."""
    inherited = os.environ.get('IPSE_ORIGIN_COOLDOWNS', '{}')
    try:
        deadlines = json.loads(inherited)
        if not isinstance(deadlines, dict):
            raise ValueError()
        for origin, deadline in deadlines.items():
            when = datetime.fromisoformat(deadline)
            if when.tzinfo is None:
                raise ValueError()
            key = _origin(origin_name(origin))
            _RETRY_NOT_BEFORE[key] = max(_RETRY_NOT_BEFORE.get(key, 0), when.timestamp())
    except (ValueError, TypeError, AttributeError):
        raise ResearchError('Invalid inherited HTTP origin deadlines') from None
    remaining = _RETRY_NOT_BEFORE.get(_origin(url), 0) - time.time()
    if remaining > 0:
        raise RetryDeferred(remaining, origin=url)


def _secret_header(name):
    name = name.casefold()
    return name in {'authorization', 'proxy-authorization', 'cookie', 'x-els-insttoken'} or any(part in name for part in ('token', 'api-key', 'apikey', 'api_key', 'secret'))


def _no_implicit_auth(request):
    """Requests auth hook suppressing ambient netrc without disabling proxy/CA env."""
    return request


# SpringerLink serves even open-access PDFs through idp.springer.com, which needs
# the parent-domain cookies set on the way. This is the only cookie that may cross
# an origin: these two hosts, over HTTPS, for the length of one redirect chain.
_HANDSHAKE_HOSTS = frozenset({'link.springer.com', 'idp.springer.com'})
_HANDSHAKE_DOMAIN = 'springer.com'


def _in_handshake(url):
    scheme, host, port = _origin(url)
    return scheme == 'https' and port == 443 and host in _HANDSHAKE_HOSTS


def redirect_request(requester, url, **kwargs):
    """Follow redirects explicitly. Credentials never cross an origin boundary."""
    follow = kwargs.pop('allow_redirects', True)
    headers = dict(kwargs.pop('headers', {}) or {})
    handshake = {}
    for hop in range(11):
        enforce_origin_deadline(url)
        if handshake and _in_handshake(url):
            kwargs['cookies'] = {**dict(kwargs.get('cookies') or {}), **handshake}
        if requester in (requests.get, requests.post) and not kwargs.get('auth'):
            kwargs['auth'] = _no_implicit_auth
        from http_state import arxiv_api_slot, is_arxiv_api
        # Only the arXiv slot itself is "scheduling"; a transport error (requests,
        # or curl_cffi whose errors are OSError) keeps its own type and message.
        stage = 'schedule'
        try:
            with arxiv_api_slot(url):
                stage = 'transfer'
                response = requester(url, headers=headers, allow_redirects=False, **kwargs)
                if is_arxiv_api(url):
                    # Consume within the lock so concurrent tools never overlap
                    # API connections; keep the same bounded-body safeguards.
                    response._content = SafeResponse(response).content
                    response._content_consumed = True
                stage = 'release'
        except (OSError, ValueError) as error:
            if stage == 'transfer' or isinstance(error, (requests.RequestException, ResearchError)):
                raise
            raise ResearchError('ArXiv request scheduling failed: ' + safe_error(error)) from None
        if _in_handshake(url):
            # curl_cffi wraps the jar and keeps Domain= without a leading dot.
            cookies = getattr(response, 'cookies', None)
            handshake.update((cookie.name, cookie.value) for cookie in getattr(cookies, 'jar', cookies) or ()
                             if cookie.domain.lstrip('.') == _HANDSHAKE_DOMAIN)
        location = response.headers.get('Location')
        if not follow or response.status_code not in {301, 302, 303, 307, 308} or not location:
            return response
        if hop == 10:
            response.close()
            raise ResearchError('Too many redirects')
        # Header values arrive decoded as Latin-1; a server that sends a raw
        # UTF-8 path would otherwise be percent-encoded twice (as requests does).
        try:
            location = location.encode('latin-1').decode('utf-8')
        except UnicodeError:
            pass
        try:
            next_url = urljoin(url, location)
            _origin(next_url)
        except (ValueError, ResearchError):
            response.close()
            raise InvalidUrlError('Invalid redirect target') from None
        if urlsplit(next_url).scheme not in {'http', 'https'} or urlsplit(next_url).username:
            response.close()
            raise ResearchError('Unsafe redirect target')
        # params belong to the original request, never to a redirect destination.
        kwargs.pop('params', None)
        if _origin(url) == _origin(next_url):
            response_cookies = getattr(response, 'cookies', None)
            if response_cookies:
                cookies = kwargs.setdefault('cookies', {})
                cookies.update(response_cookies.get_dict())
        if _origin(url) != _origin(next_url):
            headers = {key: value for key, value in headers.items() if not _secret_header(key) and key.casefold() != 'referer'}
            kwargs.pop('auth', None)
            kwargs.pop('cookies', None)
            # Cross-origin 307/308 could replay a secret POST body.
            if kwargs.get('data') or kwargs.get('json'):
                response.close()
                raise ResearchError('Cross-origin redirect of request body refused')
        if response.status_code == 303 or (response.status_code in {301, 302} and getattr(requester, '__name__', '') == 'post'):
            if requester is requests.post:
                requester = requests.get
            kwargs.pop('data', None)
            kwargs.pop('json', None)
        response.close()
        url = next_url


def safe_session_get(session, url, **kwargs):
    # All tool sessions pass credentials per request; refuse secret defaults so
    # a transport cannot silently re-add one after our redirect filter.
    if any(_secret_header(key) for key in getattr(session, 'headers', {})):
        raise ResearchError('Credential headers must be per-request, not session defaults')
    if vars(session).get('auth'):
        raise ResearchError('Authentication must be per-request, not session defaults')
    # Session transports silently merge their cookie jar into each request.
    # Removing a Cookie header alone cannot prevent a parent-domain cookie
    # from reaching a different origin. Keep redirect destinations isolated,
    # while preserving warm-up cookies for subsequent calls to the first origin.
    original_origin = _origin(url)
    original_cookies = getattr(session, 'cookies', None)
    is_requests = isinstance(session, requests.sessions.Session)
    if is_requests and not kwargs.get('auth'):
        kwargs['auth'] = _no_implicit_auth
    if original_cookies is None:
        return _retry_request(session.get, url, **kwargs)
    jars = {original_origin: original_cookies}

    def scoped_get(target, **options):
        # redirect_request strips per-request auth on a new origin. Reapply the
        # no-op hook there, never a secret, so Session cannot restore netrc.
        if is_requests and not options.get('auth'):
            options['auth'] = _no_implicit_auth
        origin = _origin(target)
        if origin not in jars:
            jars[origin] = type(original_cookies)()
        session.cookies = jars[origin]
        try:
            return session.get(target, **options)
        finally:
            jars[origin] = session.cookies

    try:
        return _retry_request(scoped_get, url, **kwargs)
    finally:
        session.cookies = jars[original_origin]


def _retry_request(requester, url, **kwargs):
    """Bounded retries of a read request; never shorten a provider's Retry-After."""
    kwargs.setdefault('stream', True)
    kwargs.setdefault('timeout', 30)
    enforce_origin_deadline(url)
    budget = 30.0
    for attempt in range(3):
        response = redirect_request(requester, url, **kwargs)
        if response.status_code not in {429, 502, 503, 504}:
            return SafeResponse(response)
        header = response.headers.get('Retry-After') or response.headers.get('X-RateLimit-Retry-After')
        actual_origin = _origin(getattr(response,'url',None) or url)
        response.close()
        try:
            delay = retry_delay(header, default=2 ** (attempt + 1) + random.uniform(0, 0.25), maximum=budget)
        except RetryDeferred as error:
            _RETRY_NOT_BEFORE[actual_origin] = time.time() + error.retry_after
            error.origin = origin_name(getattr(response,'url',None) or url)
            DEFERRED_RETRIES[-1]['origin'] = error.origin
            raise
        if attempt == 2:
            _RETRY_NOT_BEFORE[actual_origin] = time.time() + delay
            raise RetryDeferred(delay, f'HTTP {response.status_code}; retry attempts exhausted', origin=getattr(response,'url',None) or url)
        time.sleep(delay)
        budget -= delay


def safe_get(*args, **kwargs):
    url = str(args[0] if args else kwargs.get("url", ""))
    parsed = urlsplit(url)
    if parsed.hostname in {"www.aclweb.org", "aclweb.org"} and parsed.path.startswith("/anthology/"):
        url = "https://aclanthology.org/" + parsed.path.removeprefix("/anthology/")
    elif parsed.hostname in {"arxiv.org", "export.arxiv.org", "papers.nips.cc", "proceedings.neurips.cc"} and parsed.scheme == "http":
        url = parsed._replace(scheme="https").geturl()
    if args:
        args = (url, *args[1:])
    else:
        kwargs["url"] = url
    crossref = urlsplit(url).hostname == "api.crossref.org"
    if crossref:
        params = {key: value for key, value in dict(kwargs.get("params") or {}).items() if value not in (None, '')}
        email = os.environ.get("CROSSREF_EMAIL") or os.environ.get("NCBI_EMAIL") or os.environ.get("UNPAYWALL_EMAIL")
        if email:
            params.setdefault("mailto", email)
        kwargs["params"] = params
        headers = dict(kwargs.get("headers") or {})
        headers.setdefault("User-Agent", "iPSE-paper-research/1.0")
        kwargs["headers"] = headers
    try:
        return _retry_request(requests.get, *args, **kwargs)
    except requests.RequestException as error:
        raise type(error)(safe_error(error)) from None


def safe_post(*args, **kwargs):
    # Only read-only search queries are posted, so they may be retried like GET.
    try:
        return _retry_request(requests.post, *args, **kwargs)
    except requests.RequestException as error:
        raise type(error)(safe_error(error)) from None


def retry_delay(value, default=5.0, maximum=90.0, now=None) -> float:
    """Parse delay; a budget limits this task, never the server's requested delay."""
    now = now or datetime.now(timezone.utc)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            try:
                when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                when = parsedate_to_datetime(str(value))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            seconds = (when - now).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = default
    if not math.isfinite(seconds):
        seconds = default
    seconds = max(0.0, seconds)
    if seconds > maximum:
        raise RetryDeferred(seconds)
    return seconds


def pdf_path(output_dir: Path, title: str, identity: str) -> Path:
    if not identity or not str(identity).strip():
        raise ResearchError("A stable article identifier or source URL is required")
    identity = str(identity).strip()
    digest = sha256(identity.encode()).hexdigest()[:16]
    display_identity = safe_error(identity)
    # The whole title is the identity evidence; the file name uses a shortened,
    # file-safe copy ("Bridges_ Reformulating…Recog") that would not match it.
    full_title = str(title or '').strip()
    title = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", safe_error(title or "paper")).strip(" .")[:65]
    # Most file systems allow 255 bytes per name and the sidecar adds ".json";
    # cap by UTF-8 bytes so that CJK titles leave room for the rest of the name.
    title = title.encode('utf-8')[:120].decode('utf-8', 'ignore').strip(" .") or "paper"
    tag = re.sub(r"[^\w.-]+", "_", display_identity, flags=re.UNICODE)[:35].strip(" ._") or "article"
    path = Path(output_dir) / f"{title}__{tag}-{digest}.pdf"
    expected = {'title': full_title, 'identity': identity}
    _PDF_EXPECTED[str(path)] = expected
    # Titles are display metadata, while the exact identifier defines the work.
    # Discover older names only in this directory; no persistent index or rename
    # is needed. A filename match alone never establishes a cache hit.
    try:
        # Compare names exactly: Windows paths compare equal regardless of case,
        # which would hide the stored file when only a title's case changed.
        alternatives = sorted((p for p in Path(output_dir).glob(f'*__{tag}-{digest}.pdf') if p.name != path.name),
                              key=lambda p: p.name)
        for candidate in [path, *alternatives] if alternatives else []:
            sidecar = candidate.with_suffix('.pdf.json')
            if (candidate.is_symlink() or sidecar.is_symlink() or not candidate.is_file()
                    or not sidecar.is_file() or candidate.resolve().parent != Path(output_dir).resolve()
                    or sidecar.resolve().parent != Path(output_dir).resolve()):
                continue
            try:
                record = json.loads(sidecar.read_text(encoding='utf-8'))
                if (not _cache_record_shape(record) or not _cache_path_identity(record, identity, expected)
                        or record['artifact'] != candidate.name
                        or not version_allowed(record['provenance']['publication_version'])):
                    continue
                # This check has no artifact-recording side effect. The provider
                # subsequently calls cached_pdf on the chosen actual filename.
                if _cached_pdf_record(candidate, expected, record) is not None:
                    _PDF_EXPECTED[str(candidate)] = expected
                    return candidate
            except (OSError, ValueError, ResearchError):
                continue
    except OSError:
        pass
    return path


def pdf_info(data: bytes) -> dict:
    if len(data) > SETTINGS['max_bytes']:
        raise InvalidPdfError('PDF exceeds configured byte limit')
    if not data.startswith(b'%PDF-'):
        raise InvalidPdfError('Response is not a PDF (signature mismatch)')
    def check(reader):
        if reader.is_encrypted:
            raise InvalidPdfError('Encrypted PDF cannot be verified')
        pages = len(reader.pages)
        if pages > 2000:
            raise InvalidPdfError('PDF exceeds 2000-page validation limit')
        if pages == 0:
            raise InvalidPdfError('PDF contains no pages')
        seen = set()
        decoded_bytes = 0
        visited = 0

        def visit(value):
            nonlocal decoded_bytes, visited
            visited += 1
            if visited > 200000:
                raise InvalidPdfError('PDF object traversal limit exceeded')
            if isinstance(value, IndirectObject):
                key = (value.idnum, value.generation)
                if key in seen:
                    return
                seen.add(key)
                value = value.get_object()
                if value is None or isinstance(value, NullObject):
                    raise InvalidPdfError('PDF references an undefined object')
            if isinstance(value, StreamObject):
                raw = value._data
                filters = value.get('/Filter', [])
                if isinstance(filters, str):
                    filters = [filters]
                # pypdf repairs some corrupt Flate streams silently. Require a
                # complete zlib stream when Flate is the first decoding step.
                if filters and str(filters[0]) in {'/FlateDecode', '/Fl'}:
                    decoder = zlib.decompressobj()
                    decoded = decoder.decompress(raw, 256 * 1024 * 1024 - decoded_bytes + 1)
                    if len(decoded) + decoded_bytes > 256 * 1024 * 1024 or decoder.unconsumed_tail:
                        raise InvalidPdfError('PDF decoded stream limit exceeded')
                    if not decoder.eof:
                        raise InvalidPdfError('Truncated Flate stream')
                try:
                    length = predictor_image_length(value)
                    decoded_bytes += len(value.get_data()) if length is None else length
                except DependencyError:
                    # JBIG2 scans need an external binary. Page images play no
                    # part in structure or identity evidence; bound raw bytes.
                    if value.get('/Subtype') != '/Image':
                        raise
                    decoded_bytes += len(raw)
                if decoded_bytes > 256 * 1024 * 1024:
                    raise InvalidPdfError('PDF decoded stream limit exceeded')
            if isinstance(value, DictionaryObject):
                for key, item in value.items():
                    if key not in {'/Parent', '/P'}:
                        visit(item)
            elif isinstance(value, (ArrayObject, list)):
                for item in value:
                    visit(item)

        for page in reader.pages:
            _ = page.mediabox
            visit(page)
            contents = page.get_contents()
            if contents is not None:
                _ = contents.operations
        return pages

    try:
        pages = read_pdf(data, check)
    except InvalidPdfError:
        raise
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OSError, zlib.error, RecursionError) as error:
        raise InvalidPdfError('PDF content/resource validation failed: ' + safe_error(error)) from None
    return {'bytes': len(data), 'sha256': sha256(data).hexdigest(), 'pages': pages}


_FILE_RETRY_DELAYS = (.05, .1, .2, .4, .75)


def _retryable_file_error(error, paths):
    # MoveFileEx can report ACCESS_DENIED for an open destination, even if
    # its reader allowed delete sharing. Do not reinterpret all permission
    # failures as locks, or change a user's read-only attributes/permissions.
    if sys.platform != 'win32' or getattr(error, 'winerror', None) not in {5, 32, 33}:
        return False
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY:
            return False
    return True


def _file_operation(operation, paths):
    """Retry only potentially transient Windows conflicts, at most 1.5s of sleep."""
    for attempt in range(len(_FILE_RETRY_DELAYS) + 1):
        try:
            return operation()
        except OSError as error:
            if not _retryable_file_error(error, paths):
                raise
            if attempt == len(_FILE_RETRY_DELAYS):
                error.strerror = (str(error.strerror or 'File operation failed') +
                    f' (still blocked after {attempt + 1} attempts; check open file handles and write permissions)')
                raise
            time.sleep(_FILE_RETRY_DELAYS[attempt])


def _replace_file(temporary, path):
    _file_operation(lambda: os.replace(temporary, path), (temporary, path))


def _cleanup_temporary(temporary):
    if temporary is None:
        return
    primary = sys.exception()
    try:
        _file_operation(lambda: temporary.unlink(missing_ok=True), (temporary,))
    except OSError as error:
        if primary is None:
            raise
        detail = f'Temporary cleanup failed; retained {temporary}: {error}'
        primary.add_note(detail)
        # CLI callers print str(error), not traceback notes. Keep the original
        # exception type, errno and paths while making retained files visible.
        if isinstance(primary, OSError):
            primary.strerror = str(primary.strerror or 'File operation failed') + '; ' + detail
        else:
            primary.args = (str(primary) + '; ' + detail,)


def _atomic_write(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ipse-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        _replace_file(temporary, path)
    finally:
        _cleanup_temporary(temporary)


def validate_pdf_file(path, expected=None):
    if path.stat().st_size > SETTINGS['max_bytes']:
        raise InvalidPdfError('PDF exceeds configured byte limit')
    from env_loader import CONFIG_KEYS
    environment = {k: v for k, v in os.environ.items() if k not in CONFIG_KEYS}
    environment.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    request = {'path': str(path.resolve()), 'expected': expected or {}, 'max_bytes': SETTINGS['max_bytes']}
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).with_name('pdf_evidence.py'))],
                                input=json.dumps(request), capture_output=True, text=True, encoding='utf-8',
                                env=environment, timeout=SETTINGS['validation_seconds'])
        info = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise InvalidPdfError('PDF validation exceeded its time budget') from None
    except (ValueError, OSError):
        raise InvalidPdfError('PDF validation worker failed') from None
    if result.returncode or 'error' in info:
        raise InvalidPdfError(safe_error(info.get('error', 'PDF validation failed')))
    return info


def version_allowed(version):
    return SETTINGS['version_policy'] == 'any' or SETTINGS['version_policy'] == version


def _read_existing(path):
    """Outlast a scanner or viewer that briefly holds the file on Windows."""
    for delay in (*_FILE_RETRY_DELAYS, None):
        try:
            return path.read_bytes()
        except PermissionError:
            if delay is None or sys.platform != 'win32':
                raise
            time.sleep(delay)


def _preserve_replaced(path, data):
    """Keep a different file already at path: it may be annotated or another version."""
    if path.is_symlink() or not path.is_file():
        return
    existing = _read_existing(path)
    if existing == data:
        return
    mark = '.previous-' + sha256(existing).hexdigest()[:8]
    stem = path.stem[:max(40, len(path.stem) - len(mark))]
    for number in range(1, 100):
        backup = path.with_name(stem + mark + (f'-{number}' if number > 1 else '') + (path.suffix or '.pdf'))
        if not backup.exists():
            _atomic_write(backup, existing)
        elif not backup.is_file() or backup.read_bytes() != existing:
            continue
        print(f'  ℹ️  原有檔案內容不同，已另存為：{backup.name}')
        return
    raise ResearchError('Could not keep a copy of the existing PDF; it was not replaced')


def save_pdf(data: bytes, path: Path, source_url="", identity="", provenance=None) -> dict:
    from research_records import publication_version
    from research_cli import METADATA
    path = Path(path)
    expected = {**_PDF_EXPECTED.get(str(path), {}), **(_ARTICLE_CONTEXT.get() or {})}
    expected.update({k: v for k, v in METADATA.get(normalize_doi(identity), {}).items() if v})
    if re.match(r'^(?:doi:)?10\.\d+/', str(identity), re.I):
        expected['doi'] = normalize_doi(identity)
    if str(identity).startswith('arxiv:'):
        expected['arxiv_id'] = str(identity)[6:]
    evidence = {'source': urlsplit(source_url).hostname or 'unknown', 'license': '', 'host_type': 'unknown',
                'publication_version': 'unknown', **(provenance or {})}
    for location in expected.get('all_pdfs', []):
        if location.get('url') in {source_url, expected.get('requested_pdf_url')}:
            evidence['oa_location'] = location
            evidence.setdefault('version', location.get('version'))
            if not evidence.get('license'):
                evidence['license'] = location.get('license') or evidence.get('license_code') or ''
            if evidence['host_type'] == 'unknown':
                evidence['host_type'] = location.get('host') or 'unknown'
    if 'is_manuscript' in evidence:
        value = evidence['is_manuscript']
        evidence['publication_version'] = 'accepted' if value in (True, 'yes', 'true') else 'published' if value in (False, 'no', 'false') else 'unknown'
    elif evidence.get('version'):
        evidence['publication_version'] = publication_version(evidence['version'])
    if urlsplit(source_url).hostname in {'arxiv.org', 'export.arxiv.org'}:
        evidence['publication_version'] = 'preprint'
    if not version_allowed(evidence['publication_version']):
        raise ResearchError('PDF version does not satisfy --version-policy: ' + evidence['publication_version'])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        if len(data) > SETTINGS['max_bytes']:
            raise InvalidPdfError('PDF exceeds configured byte limit')
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ipse-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        info = validate_pdf_file(temporary, expected)
        validation = info['validation']
        if validation['identity_status'] == 'identity_mismatch' or validation['document_kind'] in ('supplement', 'notice'):
            raise InvalidPdfError('PDF is a different article, supplementary material or a correction notice')
        record = {'schema_version': 3, 'validation_version': PDF_VALIDATION_VERSION,
                  'identity_sha256': sha256(str(identity).strip().encode()).hexdigest(), **info,
                  'artifact': path.name, 'requested_id': safe_error(identity),
                  'resolved_id': safe_error(identity) if validation['identity_status'] == 'identity_verified' else '',
                  'source_url': safe_error(source_url), 'saved_at': datetime.now(timezone.utc).isoformat(),
                  'expected': expected, 'provenance': evidence}
        record = safe_data(record)
        _preserve_replaced(path, data)
        _replace_file(temporary, path)
        _atomic_write(path.with_suffix('.pdf.json'), json.dumps(record, ensure_ascii=False, indent=2).encode())
    finally:
        _cleanup_temporary(temporary)
    _record_artifact(path, record, False)
    return record


def _record_artifact(path, record, cache_hit):
    if _DOWNLOAD_ARTIFACTS.get() is not None:
        _DOWNLOAD_ARTIFACTS.get().append({'artifact': str(path.resolve()), 'resolved_id': record.get('resolved_id', ''),
            'sha256': record['sha256'], 'pages': record['pages'], 'cache_hit': cache_hit,
            'validation': record['validation'], 'provenance': record['provenance']})


def _cache_record_shape(record):
    """Validate untrusted sidecar shapes before using nested cache metadata."""
    if not isinstance(record, dict) or type(record.get('schema_version')) is not int or record['schema_version'] != 3:
        return False
    # Evidence from an earlier validation revision is judged again before use;
    # evidence from a newer one is not used (a cache miss).
    revision = re.fullmatch(r'article-evidence-v([1-9]\d*)', str(record.get('validation_version')))
    if (not isinstance(record.get('validation_version'), str) or not revision
            or int(revision[1]) > int(PDF_VALIDATION_VERSION.rsplit('v', 1)[1])):
        return False
    if any(not isinstance(record.get(key), str) for key in
           ('artifact', 'requested_id', 'resolved_id', 'source_url', 'saved_at')):
        return False
    if any(not isinstance(record.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', record[key])
           for key in ('identity_sha256', 'sha256')):
        return False
    if any(type(record.get(key)) is not int or record[key] < 1 for key in ('bytes', 'pages')):
        return False
    provenance, expected, validation = (record.get(key) for key in ('provenance', 'expected', 'validation'))
    if not all(isinstance(value, dict) for value in (provenance, expected, validation)):
        return False
    if any(not isinstance(provenance.get(key), str) for key in
           ('source', 'license', 'host_type', 'publication_version')):
        return False
    if provenance['publication_version'] not in ('published', 'accepted', 'preprint', 'unknown'):
        return False
    if 'oa_location' in provenance and not isinstance(provenance['oa_location'], dict):
        return False
    if any(expected.get(key) is not None and not isinstance(expected[key], str)
           for key in ('doi', 'title', 'arxiv_id', 'journal', 'venue', 'publicationName')):
        return False
    authors = expected.get('authors')
    if authors is not None and not (isinstance(authors, str) or
            isinstance(authors, list) and all(isinstance(author, str) for author in authors)):
        return False
    if 'all_pdfs' in expected and not (isinstance(expected['all_pdfs'], list) and
            all(isinstance(location, dict) for location in expected['all_pdfs'])):
        return False
    if (validation.get('structure') != 'valid' or validation.get('document_kind') != 'article_candidate'
            or validation.get('identity_status') not in ('identity_verified', 'needs_review')):
        return False
    if any(type(validation.get(key)) is not bool for key in
           ('doi_match', 'arxiv_match', 'title_match', 'first_author_match', 'text_available')):
        return False
    if (type(validation.get('checked_pages')) is not int or
            not 1 <= validation['checked_pages'] <= min(2, record['pages'])):
        return False
    if any(not isinstance(validation.get(key), list) or
           not all(isinstance(value, str) for value in validation[key])
           for key in ('observed_dois', 'observed_arxiv_ids')):
        return False
    return True


def _cache_path_identity(record, identity, current):
    """Match exact path identity, including the toolkit's existing PMC aliases."""
    if (record['identity_sha256'] == sha256(identity.encode()).hexdigest()
            and record['requested_id'] == safe_error(identity)):
        return True
    historical, provenance = record['expected'], record['provenance']
    requested = record['requested_id']
    # NLM Cloud saves the verified DOI (or PMCID without a DOI), while PubMed
    # filenames use PMID and DOI OA fallback filenames use a doi: prefix.
    # Bind both identities, never infer an arbitrary alias from a title.
    if (not identity.startswith(('pmid:', 'doi:')) or historical.get('identity') != identity
            or provenance['source'] != 'NLM PMC Article Datasets'
            or record['identity_sha256'] != sha256(requested.encode()).hexdigest()):
        return False
    pmcid = provenance.get('pmcid')
    if not isinstance(pmcid, str) or not re.fullmatch(r'PMC\d+', pmcid):
        return False
    current = {**current, **(_ARTICLE_CONTEXT.get() or {})}
    for values in (historical, current):
        for field in ('doi', 'pmc_id', 'pmcid', 'pmid'):
            value = values.get(field)
            if value is not None and not isinstance(value, str):
                return False
        if any(values.get(field) and values[field] != pmcid for field in ('pmc_id', 'pmcid')):
            return False
    if historical.get('pmid') and current.get('pmid') and historical['pmid'] != current['pmid']:
        return False
    old_doi, new_doi = normalize_doi(historical.get('doi')), normalize_doi(current.get('doi'))
    if old_doi and new_doi and old_doi != new_doi:
        return False
    if requested == pmcid:
        return identity.startswith('pmid:')
    requested_doi = normalize_doi(requested)
    if (not re.fullmatch(r'10\.\d{4,9}/\S+', requested_doi)
            or requested_doi != old_doi or (new_doi and requested_doi != new_doi)):
        return False
    return not identity.startswith('doi:') or normalize_doi(identity) == requested_doi


def _cached_pdf_record(path: Path, current_expected=None, record=None):
    """Return validated current evidence without recording a download artifact."""
    try:
        if path.is_symlink() or path.with_suffix('.pdf.json').is_symlink():
            return None
        if record is None:
            record = json.loads(path.with_suffix(".pdf.json").read_text(encoding="utf-8"))
        if not _cache_record_shape(record):
            return None
        if not version_allowed(record['provenance']['publication_version']):
            return None
        info = validate_pdf_file(path, record.get('expected', {}))
        if record['validation_version'] != PDF_VALIDATION_VERSION:
            # Earlier rules decided about this file. Never reuse that decision:
            # the unchanged bytes are judged by the current rules, exactly as a
            # fresh download of them would be.
            validation = info['validation']
            if (any(record.get(key) != info.get(key) for key in ('sha256', 'bytes', 'pages'))
                    or validation.get('structure') != 'valid'
                    or validation.get('document_kind') != 'article_candidate'
                    or validation.get('identity_status') not in ('identity_verified', 'needs_review')):
                return None
            record = {**record, **info, 'validation_version': PDF_VALIDATION_VERSION,
                      'earlier_validation_version': record['validation_version'],
                      'resolved_id': record['requested_id'] if validation['identity_status'] == 'identity_verified' else ''}
            # What cached_pdf stores: the new judgement against the historical
            # expectation, before any current metadata is applied below.
            record['_judged_again'] = dict(record)
        valid = record.get("artifact") == path.name and all(record.get(key) == value for key, value in info.items())
        if valid:
            # Historical evidence proves the stored artifact has not changed;
            # a new provider response may describe a corrected/enriched target.
            # Resume without current metadata deliberately keeps the historical
            # expectation. Never rewrite either artifact just to check a cache.
            from research_cli import METADATA
            current = {**_PDF_EXPECTED.get(str(path), {}), **(current_expected or {}), **(_ARTICLE_CONTEXT.get() or {})}
            identity = current.get('doi') or current.get('identity') or record['requested_id']
            current = {**METADATA.get(normalize_doi(identity), {}), **current}
            if not current.get('doi') and re.match(r'^(?:doi:)?10\.\d+/', str(identity), re.I):
                current['doi'] = normalize_doi(identity)
            if not current.get('arxiv_id') and str(identity).startswith('arxiv:'):
                current['arxiv_id'] = str(identity)[6:]
            expected = {**record['expected'], **current}
            identity_fields = ('doi', 'arxiv_id', 'title', 'authors', 'journal', 'venue', 'publicationName')
            if any(expected.get(key) != record['expected'].get(key) for key in identity_fields):
                current_info = validate_pdf_file(path, expected)
                validation = current_info['validation']
                if (validation['identity_status'] == 'identity_mismatch'
                        or validation['document_kind'] in ('supplement', 'notice')
                        or any(current_info[key] != info[key] for key in ('sha256', 'bytes', 'pages'))):
                    return None
                record = {**record, 'expected': expected, 'validation': validation,
                          'resolved_id': record['requested_id'] if validation['identity_status'] == 'identity_verified' else ''}
            return record
        return None
    except (OSError, ValueError, ResearchError):
        return None


def cached_pdf(path: Path) -> bool:
    record = _cached_pdf_record(path)
    if record is None:
        return False
    stored = record.pop('_judged_again', None)
    if stored:
        # Using the file, not merely checking it: store the current judgement so
        # that the earlier decision no longer stands beside the PDF.
        try:
            _atomic_write(path.with_suffix('.pdf.json'),
                          json.dumps(safe_data(stored), ensure_ascii=False, indent=2).encode())
        except OSError:
            pass
    _record_artifact(path, record, True)
    return True


RECOVERABLE_ERRORS = (ResearchError, requests.RequestException, OSError, ET.ParseError)


_PMC_BUCKET = 'https://pmc-oa-opendata.s3.amazonaws.com/'


def _pmc_metadata(pmcid: str, expected_doi=''):
    """Identity-checked metadata of every stored version, or None when the listing fails."""
    bucket = _PMC_BUCKET
    failures = []
    try:
        listing = safe_get(bucket, params={'list-type': '2', 'prefix': pmcid + '.', 'delimiter': '/'}, timeout=25)
        listing.raise_for_status()
        tree = ET.fromstring(listing.content)
        ns = {'s': 'http://s3.amazonaws.com/doc/2006-03-01/'}
        if tree.findtext('s:IsTruncated', namespaces=ns) == 'true':
            raise ResearchError('PMC version listing is incomplete')
        prefixes = [node.text.rstrip('/') for node in tree.findall('s:CommonPrefixes/s:Prefix', ns)
                    if node.text and re.fullmatch(pmcid + r'\.\d+/', node.text)]
        if len(prefixes) > 20:
            raise ResearchError('PMC version count exceeds supported limit (20)')
    except RECOVERABLE_ERRORS as error:
        print('  PMC listing: ' + safe_error(error))
        return None
    metadata = []
    for prefix in prefixes:
        try:
            reply = safe_get(bucket + 'metadata/' + prefix + '.json', timeout=25)
            reply.raise_for_status()
            data = reply.json()
            if not isinstance(data, dict) or data.get('pmcid') != pmcid:
                raise ResearchError('PMC metadata identity mismatch')
            if expected_doi:
                require_doi(expected_doi, data.get('doi'))
            if str(data.get('version', '')) != prefix.rsplit('.', 1)[1]:
                raise ResearchError('PMC metadata version mismatch')
            metadata.append(data)
        except (ResearchError, requests.RequestException, OSError, ValueError) as error:
            failures.append({'candidate': prefix, 'error': safe_error(error)})
    return metadata, failures


def download_pmc_pdf(pmcid: str, path: Path, expected_doi='') -> bool:
    """Try DOI-matched, OA publisher versions before accepted manuscripts."""
    if not re.fullmatch(r'PMC\d+', pmcid):
        return False
    if cached_pdf(path):
        return True
    bucket = _PMC_BUCKET
    found = _pmc_metadata(pmcid, expected_doi)
    if found is None:
        return False
    metadata, failures = found
    metadata = [data for data in metadata
                if data.get('is_pmc_openaccess') in (True, 'yes', 'true') and data.get('pdf_url')]
    metadata.sort(key=lambda row: (row.get('is_manuscript') in (True, 'yes', 'true'), -int(row['version'])))
    for data in metadata:
        try:
            source = urlsplit(data['pdf_url'])
            if source.scheme != 's3' or source.netloc != 'pmc-oa-opendata' or not source.path.startswith(f"/{pmcid}.{data['version']}/"):
                raise ResearchError('PMC PDF path does not match the article version')
            url = bucket + source.path.lstrip('/')
            reply = safe_get(url, timeout=60)
            reply.raise_for_status()
            expected_md5 = parse_qs(source.query).get('md5', [''])[0]
            if expected_md5 and md5(reply.content, usedforsecurity=False).hexdigest() != expected_md5:
                raise InvalidPdfError('PMC PDF MD5 does not match metadata')
            save_pdf(reply.content, path, url, expected_doi or pmcid,
                     provenance={'source': 'NLM PMC Article Datasets', 'pmcid': pmcid,
                                 'version': data['version'], 'pmc_version': data['version'], 'license_code': data.get('license_code'),
                                 'is_manuscript': data.get('is_manuscript'), 'is_retracted': data.get('is_retracted'),
                                 'source_md5': expected_md5, 'failed_candidates': failures})
            print(f"  NLM PMC PDF verified: {pmcid} version {data['version']}, {path.name}")
            return True
        except RECOVERABLE_ERRORS as error:
            failures.append({'candidate': f"{pmcid}.{data['version']}", 'error': safe_error(error)})
    for failure in failures:
        print('  PMC candidate unavailable: ' + json.dumps(failure, ensure_ascii=False))
    return False


def download_pmc_xml(pmcid: str, path: Path, expected_doi='', identity='') -> bool:
    """PMC JATS XML of a version that has no usable PDF, such as a TDM-licensed author manuscript."""
    if not re.fullmatch(r'PMC\d+', pmcid):
        return False
    import fulltext_store
    import pmc_fulltext
    identity = identity or ('doi:' + expected_doi.lower() if expected_doi else pmcid)
    if fulltext_store.cached_fulltext(path, identity):
        return True
    found = _pmc_metadata(pmcid, expected_doi)
    if found is None:
        return False
    metadata, failures = found
    # The publisher version before the manuscript, the latest version first.
    metadata = sorted((data for data in metadata if data.get('xml_url')),
                      key=lambda row: (row.get('is_manuscript') in (True, 'yes', 'true'), -int(row['version'])))
    for data in metadata:
        try:
            source = urlsplit(data['xml_url'])
            if (source.scheme != 's3' or source.netloc != 'pmc-oa-opendata'
                    or not source.path.startswith(f"/{pmcid}.{data['version']}/") or not source.path.endswith('.xml')):
                raise ResearchError('PMC XML path does not match the article version')
            url = _PMC_BUCKET + source.path.lstrip('/')
            reply = safe_get(url, timeout=60)
            reply.raise_for_status()
            expected_md5 = parse_qs(source.query).get('md5', [''])[0]
            if expected_md5 and md5(reply.content, usedforsecurity=False).hexdigest() != expected_md5:
                raise ResearchError('PMC XML MD5 does not match metadata')
            record = pmc_fulltext.save_fulltext(
                reply.content, path, identity, source_url=url,
                expected={'pmcid': pmcid, **({'doi': expected_doi} if expected_doi else {})},
                context={'version': data['version'], 'license_code': data.get('license_code'),
                         'is_manuscript': data.get('is_manuscript'), 'is_pmc_openaccess': data.get('is_pmc_openaccess'),
                         'source_md5': expected_md5, 'fallback_from': 'no_pmc_pdf'})
            print(f"  ✅ PMC 全文 XML 已驗證：{pmcid} version {data['version']}"
                  f"（{'作者稿' if record['provenance']['is_manuscript'] else '出版版本'}，授權 {data.get('license_code') or '未標示'}），"
                  f"{record['artifact']}")
            print(f"     可閱讀 HTML（不含圖片）：{record['readable_html']}")
            return True
        except RECOVERABLE_ERRORS as error:
            failures.append({'candidate': f"{pmcid}.{data['version']} xml", 'error': safe_error(error)})
    for failure in failures:
        print('  PMC candidate unavailable: ' + json.dumps(failure, ensure_ascii=False))
    return False


def download_oa_fallback(doi: str, title: str, output_dir: Path) -> bool:
    """Try Unpaywall OA locations, then verified DOI-to-PMC Cloud metadata."""
    email = os.environ.get("UNPAYWALL_EMAIL", "")
    if not doi or not email:
        return False
    path = pdf_path(output_dir, title, "doi:" + doi.lower())
    if cached_pdf(path):
        return True
    import fulltext_store
    if fulltext_store.cached_fulltext(path, "doi:" + doi.lower()):
        return True
    try:
        response = safe_get("https://api.unpaywall.org/v2/" + quote(doi, safe="/"),
                            params={"email": email}, timeout=20)
        response.raise_for_status()
        data = metadata_object(response.json())
        require_doi(doi, data.get("doi"))
        if not data.get("is_oa"):
            return False
        locations = oa_locations(data)
        pmc_ids = set()
        for location in locations:
            for field in ("url_for_pdf", "url_for_landing_page", "url"):
                location_url = location.get(field) or ""
                host = urlsplit(location_url).hostname or ""
                match = re.search(r"\bPMC\d+\b", location_url)
                if match and host in {"pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov", "europepmc.org"}:
                    pmc_ids.add(match.group())
        for pmcid in sorted(pmc_ids):
            if download_pmc_pdf(pmcid, path, expected_doi=doi):
                return True
        from research_records import publication_version
        candidates = {}
        for loc in locations:
            if loc.get('url_for_pdf') and version_allowed(publication_version(loc.get('version'))):
                candidates.setdefault(loc['url_for_pdf'], loc)
        for url, location in list(candidates.items())[:5]:
            if urlsplit(url).scheme not in {"https", "http"}:
                continue
            if urlsplit(url).hostname in {"pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"}:
                continue
            try:
                result = safe_get(url, timeout=40, headers={"User-Agent": "iPSE-paper-research/1.0"})
                result.raise_for_status()
                save_pdf(result.content, path, result.url, "doi:" + doi.lower(), provenance={
                    'source': 'Unpaywall', 'location_url': url, 'version': location.get('version'),
                    'license': location.get('license') or '', 'host_type': location.get('host_type') or 'unknown'})
                print(f"  ✅ OA 備援 PDF 已驗證：{path.name}")
                return True
            except RECOVERABLE_ERRORS as error:
                print("  ⚠️ OA 備援：" + safe_error(error))
        # OA metadata can omit every PDF URL. Resolve through NLM rather than
        # guessing a PDF path or reviving the retired PMC FTP/OA service.
        try:
            converted = safe_get("https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/",
                                 params={"ids": doi, "idtype": "doi", "format": "json",
                                         "tool": "ipse-paper-research", "email": email}, timeout=25)
            converted.raise_for_status()
            for record in metadata_records(converted.json(), "records"):
                pmcid = record.get("pmcid") or ""
                if ((record.get("doi") or "").casefold() == doi.casefold()
                        and record.get("live") not in (False, "false", "no")
                        and re.fullmatch(r"PMC\d+", pmcid) and pmcid not in pmc_ids):
                    pmc_ids.add(pmcid)
                    if download_pmc_pdf(pmcid, path, expected_doi=doi):
                        return True
        except RECOVERABLE_ERRORS as error:
            print("  ⚠️ NLM ID 轉換失敗：" + safe_error(error))
        # Every PDF route failed: a PMC version kept only as XML (for example a
        # TDM-licensed author manuscript) is still the article's full text.
        for pmcid in sorted(pmc_ids):
            if download_pmc_xml(pmcid, path, expected_doi=doi, identity="doi:" + doi.lower()):
                return True
    except RECOVERABLE_ERRORS as error:
        print("  ⚠️ OA 來源查詢失敗：" + safe_error(error))
    return False


def download_exact_arxiv_match(paper: dict, output_dir: Path) -> bool:
    """Resolve a DOI-less result only when title, year and first author agree."""
    title = paper.get("title") or ""
    year = str(paper.get("year") or "")
    authors = paper.get('authors') or []
    first_name = authors.split(',')[0] if isinstance(authors, str) else str(authors[0]) if authors else ''
    # Array entries preserve person boundaries and may spell Family, Given.
    first_author = first_name.split(',', 1)[0].strip().split()
    if not title or not year.isdigit() or not first_author or first_author == ["N/A"]:
        return False
    normalize = lambda text: " ".join(re.findall(r"\w+", text.casefold()))
    surname = normalize(first_author[-1])
    query_title = title.replace('"', ' ')
    try:
        r = safe_get("https://export.arxiv.org/api/query", params={"search_query": f'ti:"{query_title}"', "max_results": 5}, timeout=30)
        r.raise_for_status()
        ns = {"a": "http://www.w3.org/2005/Atom"}
        matches = []
        for entry in atom_root(r.content).findall("a:entry", ns):
            authors = entry.findall("a:author/a:name", ns)
            if (normalize(entry.findtext("a:title", "", ns)) == normalize(title)
                    and entry.findtext("a:published", "", ns).startswith(year)
                    and authors and normalize((authors[0].text or "").split()[-1]) == surname):
                matches.append(entry.findtext("a:id", "", ns).split("/abs/")[-1])
        if len(matches) != 1:
            return False
        arxiv_id = arxiv_identity(matches[0])
        path = pdf_path(output_dir, title, "arxiv:" + arxiv_id)
        if cached_pdf(path):
            return True
        url = "https://arxiv.org/pdf/" + arxiv_id
        r = safe_get(url, timeout=60)
        r.raise_for_status()
        save_pdf(r.content, path, r.url, "arxiv:" + arxiv_id,
                 provenance={"match": "exact normalized title, publication year, first-author surname", "input_title": title})
        print(f"  ✅ ArXiv 書目核對與 PDF 驗證完成：{arxiv_id}")
        return True
    except RECOVERABLE_ERRORS as error:
        print("  ⚠️ ArXiv 書目備援：" + safe_error(error))
        return False


_DOWNLOAD_DEPTH = ContextVar('download_depth', default=0)
_DOWNLOAD_ATTEMPTS = ContextVar('download_attempts', default=None)
_DOWNLOAD_ARTIFACTS = ContextVar('download_artifacts', default=None)
DOWNLOAD_RESULTS = []


def checked_download(function):
    """One outer article result, with nested source attempts as evidence."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        outer = _DOWNLOAD_DEPTH.get() == 0
        bound = inspect.signature(function).bind(*args, **kwargs).arguments
        token = _DOWNLOAD_DEPTH.set(_DOWNLOAD_DEPTH.get() + 1)
        attempt_token = _DOWNLOAD_ATTEMPTS.set([]) if outer else None
        artifact_token = _DOWNLOAD_ARTIFACTS.set([]) if outer else None
        paper = bound.get('paper', bound.get('result', {}))
        paper = paper if isinstance(paper, dict) else {}
        doi = bound.get('doi') or paper.get('doi') or ''
        title = bound.get('title') or paper.get('title') or 'paper'
        identity = doi or bound.get('arxiv_id') or bound.get('article_id') or paper.get('pmid') or paper.get('core_id') or bound.get('pdf_url') or paper.get('eprint_url') or paper.get('pub_url') or ''
        from research_cli import METADATA
        article_token = _ARTICLE_CONTEXT.set({**(_ARTICLE_CONTEXT.get() or {}),
            **METADATA.get(normalize_doi(identity), {}), **paper, 'title': title,
            **({'requested_pdf_url': bound['pdf_url']} if bound.get('pdf_url') else {}),
            **({'doi': doi} if doi else {})})
        ok, reason = False, 'No usable PDF source completed'
        try:
            try:
                ok = bool(function(*args, **kwargs))
            except RECOVERABLE_ERRORS as error:
                reason = safe_error(error)
                print('  Article download unavailable: ' + reason)
            finally:
                # Record this attempt before a fallback can change overall success.
                _DOWNLOAD_ATTEMPTS.get().append({'source': function.__name__, 'success': ok,
                                                **({'reason': reason} if not ok else {})})
            if not ok and outer and doi and 'output_dir' in bound:
                fallback_reason = 'No usable OA PDF source completed'
                try:
                    ok = bool(download_oa_fallback(doi, title, bound['output_dir']))
                except RECOVERABLE_ERRORS as error:
                    fallback_reason = safe_error(error)
                    print('  OA fallback unavailable: ' + fallback_reason)
                finally:
                    _DOWNLOAD_ATTEMPTS.get().append({'source': 'OA fallback', 'success': ok,
                        **({'reason': fallback_reason} if not ok else {})})
            return ok
        finally:
            _ARTICLE_CONTEXT.reset(article_token)
            _DOWNLOAD_DEPTH.reset(token)
            if outer:
                DOWNLOAD_RESULTS.append({'module': function.__module__, 'function': function.__name__,
                    'title': safe_data(title), 'requested_id': safe_error(identity),
                    'resolved_id': (_DOWNLOAD_ARTIFACTS.get()[-1]['resolved_id'] if _DOWNLOAD_ARTIFACTS.get() else paper.get('resolved_id', '')),
                    'artifacts': list(_DOWNLOAD_ARTIFACTS.get()),
                    'status': 'success' if ok else 'unavailable', 'success': ok,
                    'attempts': list(_DOWNLOAD_ATTEMPTS.get())})
                _DOWNLOAD_ATTEMPTS.reset(attempt_token)
                _DOWNLOAD_ARTIFACTS.reset(artifact_token)
    return wrapped


def record_unavailable(identity, title='', reason='Article not found'):
    DOWNLOAD_RESULTS.append({'requested_id': safe_error(identity), 'title': safe_data(title),
                             'resolved_id': '', 'status': 'unavailable', 'success': False, 'reason': reason, 'attempts': [], 'artifacts': []})


def service_error_types():
    """Include only known operational exceptions from loaded optional SDKs."""
    types = list(RECOVERABLE_ERRORS) + [ValueError]
    for module_name, names in {
        'arxiv': ('ArxivError',),
        'github.GithubException': ('GithubException',),
        'scholarly._proxy_generator': ('MaxTriesExceededException', 'DOSException'),
        'playwright._impl._errors': ('Error',),
        'patchright._impl._errors': ('Error',),
    }.items():
        module = sys.modules.get(module_name)
        for name in names:
            error_type = getattr(module, name, None)
            if isinstance(error_type, type) and issubclass(error_type, Exception):
                types.append(error_type)
    return tuple(types)


def page_error_types():
    """What may end paging early; rows from earlier pages must survive it."""
    return service_error_types() + (TypeError, AttributeError, KeyError, IndexError)


def run_cli(main):
    from research_cli import finish_run, STATE, METADATA, tolerate_console_encoding
    tolerate_console_encoding()
    # Embedded agents may invoke multiple CLIs in one interpreter. An early
    # argparse exit must never finalize a previous invocation's evidence.
    STATE.clear()
    METADATA.clear()
    DOWNLOAD_RESULTS.clear()
    DEFERRED_RETRIES.clear()
    exit_code, failure = 0, None
    try:
        main()
    except service_error_types() as error:
        failure = {'type': type(error).__name__, 'message': safe_error(error)}
        if isinstance(error, RetryDeferred):
            failure['retry_at'] = error.retry_at
            if error.origin:
                failure['origin'] = error.origin
        print(json.dumps({'status': 'error', **failure}, ensure_ascii=False), file=sys.stderr)
        exit_code = 2
    except KeyboardInterrupt:
        exit_code = 130
        failure = {'type': 'KeyboardInterrupt', 'message': 'Interrupted before completion'}
        raise
    except SystemExit as error:
        # sys.exit() means success; sys.exit("reason") is a local blocker whose
        # reason must still reach the caller.
        exit_code = 0 if error.code is None else error.code if isinstance(error.code, int) else 2
        if exit_code:
            failure = {'type': 'SystemExit', 'message': safe_error(error)}
            if not isinstance(error.code, int):
                print(safe_error(error.code), file=sys.stderr)
    except Exception as error:
        exit_code = 2
        failure = {'type': type(error).__name__, 'message': safe_error(error)}
        raise
    finally:
        # The parsed options decide, so that abbreviations such as --downl count.
        options = STATE.get('options') if isinstance(STATE.get('options'), dict) else None
        requested = (bool(options.get('download')) if options is not None
                     else '--download' in sys.argv or '-d' in sys.argv)
        if DOWNLOAD_RESULTS or requested:
            failed = sum(not result['success'] for result in DOWNLOAD_RESULTS)
            succeeded = len(DOWNLOAD_RESULTS) - failed
            status = 'unavailable' if not succeeded else 'partial' if failed else 'ok'
            # A full-text XML is a success, but it is not a PDF: say so.
            as_xml = sum(1 for result in DOWNLOAD_RESULTS if result['success'] and result.get('artifacts')
                         and all(item.get('artifact_kind') == 'fulltext_xml' for item in result['artifacts']))
            note = f' ({as_xml} as full-text XML with an HTML reading copy, not PDF)' if as_xml else ''
            print(f'Download summary: {succeeded}/{len(DOWNLOAD_RESULTS)} articles succeeded{note}; {failed} unavailable.')
            print(json.dumps({'status': status, 'requested_count': len(DOWNLOAD_RESULTS),
                             'success_count': succeeded, 'failed_count': failed,
                             'downloads': DOWNLOAD_RESULTS}, ensure_ascii=False))
            if not exit_code and (failed or not DOWNLOAD_RESULTS):
                exit_code = 3
        finish_run(DOWNLOAD_RESULTS, exit_code, failure)
    if exit_code:
        raise SystemExit(exit_code)
