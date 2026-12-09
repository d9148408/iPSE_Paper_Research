"""Credential-free, cross-process scheduling for the ArXiv legacy API."""
from contextlib import contextmanager
import json
import math
import os
import time
from urllib.parse import urlsplit


def is_arxiv_api(url):
    parsed = urlsplit(url)
    return parsed.hostname in {'arxiv.org', 'export.arxiv.org', 'www.arxiv.org'} and parsed.path.startswith('/api/')


@contextmanager
def arxiv_api_slot(url):
    """Hold one API connection at a time; starts are at least three seconds apart.

    The OS releases the lock after a crash. State contains only a timestamp and
    lives beside the sole private configuration, never inside the skill package.
    """
    if not is_arxiv_api(url):
        yield
        return
    from env_loader import ENV_FILE
    directory = ENV_FILE.parent / 'http-state'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'arxiv.lock').open('a+b') as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b'0'); lock.flush()
        deadline = time.monotonic() + 30
        while True:
            lock.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    raise OSError('ArXiv API scheduling lock exceeded 30 seconds') from None
                time.sleep(0.05)
        try:
            state = directory / 'arxiv.json'
            try:
                previous = json.loads(state.read_text())['started_at'] if state.exists() else 0
            except (ValueError, KeyError, TypeError):
                previous = time.time()  # Interrupted write: wait one full interval.
            # The file only paces requests. An unusable value, or a start time in
            # the future (the clock was ahead and has been corrected), is stale:
            # wait one interval and replace it rather than refuse every request.
            if (isinstance(previous, bool) or not isinstance(previous, (int, float))
                    or not math.isfinite(previous) or previous < 0 or previous > time.time() + 30):
                previous = time.time()
            wait = max(0, previous + 3 - time.time())
            if wait:
                time.sleep(wait)
            state.write_text(json.dumps({'started_at': time.time()}), encoding='utf-8')
            yield
        finally:
            lock.seek(0)
            if os.name == 'nt':
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
