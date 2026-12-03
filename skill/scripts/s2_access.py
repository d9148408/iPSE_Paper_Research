"""S2-only bounded transport. No credential/config mutation or nested GET retry."""
from datetime import datetime, timezone
import os
import time
from urllib.parse import urlsplit

import requests
import research_common as C


class S2Access:
    def __init__(self):
        self.anonymous = False
        self.max_attempts = 3
        self.retry_budget = 45
        self.next_request = 0.0
        self.events = []
        self.key_rejected = False

    def configure(self, anonymous=False, max_attempts=3, retry_budget=45, not_before=None):
        if not 1 <= max_attempts <= 4 or not 0 <= retry_budget <= 105:
            raise ValueError('S2 attempts must be 1..4; retry budget must be 0..105 seconds')
        self.anonymous, self.max_attempts, self.retry_budget = anonymous, max_attempts, retry_budget
        self.events.clear()
        self.key_rejected = False
        if not_before:
            when = datetime.fromisoformat(not_before)
            if when.tzinfo is None:
                raise ValueError('S2 not-before must include a timezone')
            origin = C._origin('https://api.semanticscholar.org')
            C._RETRY_NOT_BEFORE[origin] = max(C._RETRY_NOT_BEFORE.get(origin, 0), when.timestamp())

    def defer(self, url, seconds, message):
        C._RETRY_NOT_BEFORE[C._origin(url)] = time.time() + seconds
        error = C.RetryDeferred(seconds, message, origin=url)
        C.DEFERRED_RETRIES[-1]['source'] = 's2'
        raise error

    def get(self, url, params, key, attempts=None):
        attempts = self.max_attempts if attempts is None else attempts
        if not 1 <= attempts <= 4:
            raise ValueError('S2 attempts must be 1..4')
        origin = C._origin(url)
        remaining = C._RETRY_NOT_BEFORE.get(origin, 0) - time.time()
        if remaining > 0:
            self.defer(url, remaining, 'S2 retry deadline has not elapsed')
        budget = self.retry_budget
        for attempt in range(attempts):
            C.enforce_origin_deadline(url)
            use_key = bool(key) and not self.anonymous and not self.key_rejected
            interval = 1 if use_key else 5
            time.sleep(max(0, self.next_request - time.monotonic()))
            headers = {'User-Agent': 'ipse-paper-research/2.1 (academic research)'}
            if use_key:
                headers['x-api-key'] = key
            event = {'source': 's2', 'endpoint': urlsplit(url).path,
                     'mode': 'key' if use_key else 'anonymous', 'attempt': attempt + 1}
            self.events.append(event)
            # An explicit no-op auth callable suppresses implicit .netrc auth.
            # The metadata API must not redirect or establish browser cookies.
            kwargs = dict(headers=headers, params=params, timeout=30, stream=True,
                          allow_redirects=False, auth=lambda request: request)
            if not os.environ.get('REQUESTS_CA_BUNDLE') and not os.environ.get('CURL_CA_BUNDLE') and os.environ.get('SSL_CERT_FILE'):
                kwargs['verify'] = os.environ['SSL_CERT_FILE']
            response = None
            try:
                response = C.SafeResponse(requests.get(url, **kwargs))
                event['http_status'] = response.status_code
                if response.status_code == 200:
                    return C.metadata_object(response.json())
                if response.status_code == 403 and use_key:
                    self.key_rejected = True
                    event['outcome'] = 'key_rejected_reason_unknown'
                    print('S2 key request returned 403; cause unknown. Anonymous retry remains within the attempt limit.')
                    if attempt + 1 < attempts:
                        interval = 5
                        continue
                    raise C.ResearchError('S2 key rejected (HTTP 403); attempt limit reached')
                if response.status_code not in {429, 502, 503, 504}:
                    response.raise_for_status()
                    raise C.ResearchError(f'Unexpected S2 HTTP {response.status_code}; redirects are not followed')
                reason = f'S2 HTTP {response.status_code}'
                delay = C.retry_delay(response.headers.get('Retry-After'), default=15 * 2 ** attempt, maximum=float('inf'))
            except (requests.Timeout, requests.ConnectionError) as error:
                # Certificate errors are configuration failures, not transient quota failures.
                if isinstance(error, requests.exceptions.SSLError):
                    event['error'] = C.safe_error(error)
                    raise
                reason = 'S2 ' + type(error).__name__
                event['error'] = C.safe_error(error)
                delay = 15 * 2 ** attempt
            finally:
                if response is not None:
                    response.close()
                self.next_request = time.monotonic() + interval
            delay = max(interval, delay)
            event['retry_after'] = delay
            if attempt + 1 >= attempts or delay > budget:
                self.defer(url, delay, reason + '; retry attempts or wait budget exhausted')
            print(f'{reason}; retrying after {delay:g}s ({attempt + 1}/{attempts} attempts used)')
            time.sleep(delay)
            budget -= delay
        raise C.ResearchError('S2 attempt limit reached')
