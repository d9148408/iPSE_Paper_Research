"""Offline checks for the 2.2.9 Scrapling 0.5 dependency upgrade.

These tests read the pin files and inspect installed signatures only.
They make no network request and launch no browser.
"""
from importlib import metadata
import inspect
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'

# Minimums from scrapling 0.5.3's [fetchers] extra.
FETCHER_MINIMUMS = {
    'curl-cffi': (0, 17, 0),
    'playwright': (1, 64, 1),
    'patchright': (1, 64, 4),
    'playwright-blocker': (1, 1, 0),
    'apify-fingerprint-datapoints': (0, 17, 0),
    'msgspec': (0, 23, 0),
    'lxml': (6, 2, 0),
}


def pins(name):
    found = {}
    for line in (SCRIPTS / name).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '==' not in line:
            continue
        package, version = line.split('==', 1)
        package = package.split('[', 1)[0].strip().lower().replace('_', '-')
        found[package] = version.strip()
    return found


def numbers(version):
    return tuple(int(part) for part in version.split('.')[:3])


class ScraplingPins229(unittest.TestCase):
    def test_lock_and_test_requirements_pin_the_same_scrapling(self):
        lock, test = pins('requirements-lock.txt'), pins('requirements-test.txt')
        self.assertEqual(test['scrapling'], '0.5.3')
        for package in ('scrapling', 'curl-cffi'):
            self.assertEqual(test[package], lock[package], package)

    def test_lock_meets_the_scrapling_fetcher_minimums(self):
        lock = pins('requirements-lock.txt')
        for package, minimum in FETCHER_MINIMUMS.items():
            self.assertIn(package, lock)
            self.assertGreaterEqual(numbers(lock[package]), minimum, package)

    def test_lock_keeps_playwright_on_patchrights_release_line(self):
        lock = pins('requirements-lock.txt')
        self.assertEqual(numbers(lock['playwright'])[:2], numbers(lock['patchright'])[:2])


class ScraplingApi229(unittest.TestCase):
    def setUp(self):
        try:
            from scrapling.fetchers import StealthyFetcher
            from scrapling.parser import Selector
        except ImportError:
            raise unittest.SkipTest('Install scripts/requirements-test.txt for Scrapling API checks')
        self.fetcher, self.selector = StealthyFetcher, Selector

    def test_installed_scrapling_is_a_0_5_release(self):
        self.assertEqual(numbers(metadata.version('scrapling'))[:2], (0, 5))

    def test_stealthy_fetch_accepts_the_arguments_the_providers_pass(self):
        parameters = inspect.signature(self.fetcher.fetch).parameters
        accepts_any = any(p.kind is p.VAR_KEYWORD for p in parameters.values())
        for name in ('headless', 'network_idle', 'timeout'):
            self.assertTrue(name in parameters or accepts_any, name)

    def test_cloudflare_solving_is_never_requested(self):
        for path in SCRIPTS.glob('*.py'):
            self.assertNotIn('solve_cloudflare', path.read_text(encoding='utf-8'), path.name)

    def test_selector_css_reads_fixture_html(self):
        page = self.selector('<div class="r"><a href="/x">Title</a></div>')
        links = page.css('div.r a')
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].attrib['href'], '/x')

    def test_curl_cffi_session_accepts_chrome_impersonation(self):
        from curl_cffi import requests as cf_requests
        with cf_requests.Session(impersonate='chrome') as session:
            self.assertEqual(session.impersonate, 'chrome')


if __name__ == '__main__':
    unittest.main()
