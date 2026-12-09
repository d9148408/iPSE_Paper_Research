"""Offline checks for the 2.2.9 Scrapling 0.5 dependency upgrade.

These tests read the pin files and inspect installed signatures only.
They make no network request and launch no browser.
"""
from importlib import metadata
import ast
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


def stealthy_fetch_calls():
    """(script, {keyword: literal value}) for every StealthyFetcher.fetch call."""
    calls = []
    for path in sorted(SCRIPTS.glob('*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'fetch'
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'StealthyFetcher'):
                calls.append((path.name, {k.arg: ast.literal_eval(k.value) for k in node.keywords}))
    return calls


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

    def test_cloudflare_solving_is_never_requested(self):
        # A source scan: it must run even where Scrapling is not installed.
        for path in SCRIPTS.glob('*.py'):
            self.assertNotIn('solve_cloudflare', path.read_text(encoding='utf-8'), path.name)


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

    def test_stealthy_fetch_options_exist_in_the_installed_schema(self):
        # fetch(url, **kwargs) accepts any keyword, and its validator ignores
        # unknown ones, so check each provider option against the option schema.
        from scrapling.engines._browsers._validators import StealthConfig, validate
        calls = stealthy_fetch_calls()
        self.assertGreaterEqual(len({script for script, _ in calls}), 5)
        for script, options in calls:
            with self.subTest(script=script):
                self.assertTrue(options, script)
                self.assertLessEqual(set(options), set(StealthConfig.__struct_fields__))
                config = validate(dict(options), StealthConfig)
                for name, value in options.items():
                    self.assertEqual(getattr(config, name), value, name)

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
