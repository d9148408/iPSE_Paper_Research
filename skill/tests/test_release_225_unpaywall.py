"""Unpaywall raw author metadata through actual CLI, exports and PDF workers."""
from contextlib import ExitStack
import copy
import csv
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
DOI = '10.5555/chemeng.2026.001'
TITLE = 'Heat integration of multicomponent distillation systems'
ORIGINAL_AUTHORS = [
    {'given': 'Ana María', 'family': 'García López'},
    {'given': 'Jean-Luc', 'family': 'de la Cruz'},
    {'given': 'Mei-Ling', 'family': 'Chen'},
    {'given': 'A. B.', 'family': 'van der Waals'},
    {'given': 'Zoë', 'family': "O'Neill"},
    {'given': 'Lars', 'family': 'Åström'},
    {'given': 'René', 'family': 'Dupré'},
]
ORIGINAL_NAMES = ['Ana María García López', 'Jean-Luc de la Cruz', 'Mei-Ling Chen',
                  'A. B. van der Waals', "Zoë O'Neill", 'Lars Åström', 'René Dupré']

STARTUP = r'''
import io, json, os, socket, sys
from pathlib import Path
from urllib.parse import urlsplit
root = Path(__file__).resolve().parent
os.environ['HOME'] = os.environ['USERPROFILE'] = str(root / 'fake-home')
sys.dont_write_bytecode = True
def deny(*args, **kwargs):
    raise AssertionError('Unexpected network in offline author regression')
for name in ('connect', 'connect_ex', 'sendto'):
    setattr(socket.socket, name, deny)
for name in ('create_connection', 'getaddrinfo', 'gethostbyname', 'gethostbyname_ex'):
    setattr(socket, name, deny)
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' and not path.resolve().is_relative_to(root):
            raise AssertionError('Nonfixture private configuration access forbidden')
sys.addaudithook(guard)
sys.path.insert(0, SCRIPTS)
import env_loader
for key in env_loader.CONFIG_KEYS:
    os.environ.pop(key, None)
env_loader.ENV_FILE = root / 'fixture.settings'
import requests
def send(self, request, **kwargs):
    spec = json.loads(Path(os.environ['IPSE_225_AUTHOR_HTTP']).read_text(encoding='utf-8'))
    url = urlsplit(request.url)._replace(query='', fragment='').geturl()
    item = spec.get(url)
    if item is None:
        raise AssertionError('Unmapped offline HTTP fixture: ' + url)
    data = Path(item['file']).read_bytes() if 'file' in item else json.dumps(item['json']).encode()
    response = requests.Response()
    response.status_code = item.get('status', 200)
    response.url, response.request = request.url, request
    response.headers.update({'Content-Type': 'application/pdf' if 'file' in item else 'application/json',
                             'Content-Length': str(len(data))})
    response.raw = io.BytesIO(data)
    with Path(os.environ['IPSE_225_AUTHOR_TRACE']).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'url': url, 'status': response.status_code}) + '\n')
    return response
requests.adapters.HTTPAdapter.send = send
'''


class Unpaywall225(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        os.environ.update(HOME=str(self.root / 'fake-home'), USERPROFILE=str(self.root / 'fake-home'),
                          IPSE_ORIGIN_COOLDOWNS='{}', PYTHONDONTWRITEBYTECODE='1')
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(lambda: sys.path.remove(str(SCRIPTS)))
        loader = importlib.import_module('env_loader')
        for key in loader.CONFIG_KEYS:
            os.environ.pop(key, None)
        self.config = self.root / 'fixture.settings'
        self.config.write_text('UNPAYWALL_EMAIL=offline@example.invalid\n', encoding='utf-8')
        self.stack.enter_context(patch.object(loader, 'ENV_FILE', self.config))
        # Parent-side merge checks cannot contact providers or open private .env.
        import builtins
        for module in (builtins, io):
            original = module.open
            def guarded(path, *args, _original=original, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)):
                    target = Path(os.fsdecode(path))
                    if target.name == '.env' and not target.resolve().is_relative_to(self.root):
                        raise AssertionError('Nonfixture .env is forbidden')
                return _original(path, *args, **kwargs)
            self.stack.enter_context(patch.object(module, 'open', side_effect=guarded))
        for target, name in ((socket, 'getaddrinfo'), (socket, 'create_connection'),
                             (socket.socket, 'connect'), (socket.socket, 'connect_ex')):
            self.stack.enter_context(patch.object(target, name, side_effect=AssertionError('Unexpected network')))
        self.records = importlib.import_module('research_records')
        loader.load_env()
        startup = 'SCRIPTS = ' + repr(str(SCRIPTS)) + '\n' + STARTUP
        (self.root / 'sitecustomize.py').write_text(startup, encoding='utf-8')
        self.counter = 0

    def metadata(self, authors=ORIGINAL_AUTHORS):
        location = {'is_best': False, 'host_type': 'publisher', 'license': 'cc-by',
                    'version': 'publishedVersion', 'url_for_pdf': 'https://fixture.invalid/published.pdf',
                    'url': 'https://fixture.invalid/published.pdf', 'url_for_landing_page': 'https://fixture.invalid/article',
                    'evidence': 'synthetic OA metadata'}
        return {'doi': DOI, 'title': TITLE, 'year': 2026, 'is_oa': True, 'oa_status': 'gold',
                'journal_name': 'Journal of Synthetic Chemical Engineering',
                'z_authors': copy.deepcopy(authors), 'best_oa_location': location, 'oa_locations': [location]}

    def assert_exports(self, folder, report):
        rows = report['records']
        stem = folder / ('catalog-' + report['run_id'])
        self.assertEqual(json.loads(stem.with_suffix('.json').read_text(encoding='utf-8')), rows)
        self.assertEqual([json.loads(line) for line in stem.with_suffix('.jsonl').read_text(encoding='utf-8').splitlines()], rows)
        with stem.with_suffix('.csv').open(encoding='utf-8', newline='') as stream:
            csv_rows = list(csv.DictReader(stream))
        self.assertEqual([r['authors'] for r in csv_rows], ['; '.join(r['authors']) for r in rows])
        self.assertEqual([r['title'] for r in csv_rows], [r['title'] for r in rows])
        ris = stem.with_suffix('.ris').read_text(encoding='utf-8')
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('AU  - ')],
                         [a for r in rows for a in r['authors']])
        bib = stem.with_suffix('.bib').read_text(encoding='utf-8')
        # Names in these fixtures need no TeX escapes; comma remains one person.
        for row in rows:
            if row['authors']:
                self.assertIn('author = {' + ' and '.join(row['authors']) + '}', bib)
            else:
                self.assertNotIn('author =', bib)
        self.assertEqual(len(csv_rows), len(rows))

    def cli(self, payload, pdf=None, extra=(), status=200):
        self.counter += 1
        out = self.root / str(self.counter)
        out.mkdir()
        routes = {'https://api.unpaywall.org/v2/' + DOI: {'json': payload, 'status': status},
                  'https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/': {'json': {'records': []}}}
        if pdf is not None:
            source = out / 'source.fixture'
            source.write_bytes(pdf)
            routes['https://fixture.invalid/published.pdf'] = {'file': str(source)}
        spec = out / 'http.json'
        spec.write_text(json.dumps(routes), encoding='utf-8')
        trace, manifest = out / 'trace.jsonl', out / 'run.json'
        command = [sys.executable, '-B', '-X', 'utf8', str(SCRIPTS / 'unpaywall.py'), '--doi', DOI,
                   '--output-dir', str(out), '--manifest', str(manifest),
                   '--export', 'json', 'jsonl', 'csv', 'bibtex', 'ris', *extra]
        if pdf is not None:
            command += ['--download']
        env = dict(os.environ, PYTHONPATH=str(self.root), IPSE_225_AUTHOR_HTTP=str(spec), IPSE_225_AUTHOR_TRACE=str(trace))
        result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=45)
        self.assertNotIn('Traceback', result.stderr)
        self.assertTrue(manifest.exists(), result.stdout + result.stderr)
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(result.returncode, report['exit_code'])
        self.assert_exports(out, report)
        evidence = os.environ.get('IPSE_225_AUTHOR_EVIDENCE')
        if evidence:
            dest = Path(evidence) / self._testMethodName / str(self.counter)
            dest.mkdir(parents=True, exist_ok=True)
            for p in out.iterdir():
                if p.is_file(): shutil.copyfile(p, dest / p.name)
            (dest / 'stdout.txt').write_text(result.stdout, encoding='utf-8')
            (dest / 'stderr.txt').write_text(result.stderr, encoding='utf-8')
            (dest / 'command.json').write_text(json.dumps(command), encoding='utf-8')
        return report, out

    def row(self, payload):
        report, out = self.cli(payload)
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(len(report['records']), 1)
        row = report['records'][0]
        self.assertEqual(row['sources'][0]['record']['provider_record'], payload)
        return row

    def test_original_seven_authors_roundtrip_all_exports_and_raw_evidence(self):
        row = self.row(self.metadata())
        self.assertEqual(row['authors'], ORIGINAL_NAMES)
        self.assertTrue(row['authors_complete'])
        self.assertEqual(row['identifiers']['doi'], DOI)

    def test_current_raw_names_preserve_order_and_precede_legacy_spelling(self):
        authors = [{'raw_author_name': name, 'name': 'Different Legacy Name',
                    'author_position': 'first' if i == 0 else 'middle',
                    'raw_affiliation_strings': ['Department of Process Engineering'],
                    'is_corresponding': i == 0} for i, name in enumerate(ORIGINAL_NAMES)]
        row = self.row(self.metadata(authors))
        self.assertEqual(row['authors'], ORIGINAL_NAMES)
        self.assertTrue(row['authors_complete'])

    def test_collective_initials_unicode_and_comma_names_remain_individual(self):
        names = ['Process Research Consortium', 'A. B. van der Waals', 'Smith, Alice', '王 小明']
        row = self.row(self.metadata([{'name': names[0]}, {'given': 'A. B.', 'family': 'van der Waals'},
                                      {'raw_author_name': names[2]}, {'name': names[3]}]))
        self.assertEqual(row['authors'], names)
        self.assertTrue(row['authors_complete'])

    def test_missing_null_empty_and_wrong_collection_keep_metadata_without_invented_authors(self):
        for raw in (None, [], {}, 'Alice Smith', 0, False):
            with self.subTest(raw=raw):
                row = self.row(self.metadata(raw))
                self.assertEqual(row['authors'], [])
                self.assertFalse(row['authors_complete'])
        payload = self.metadata(); payload.pop('z_authors')
        row = self.row(payload)
        self.assertEqual(row['authors'], [])
        self.assertFalse(row['authors_complete'])

    def test_malformed_slots_keep_known_names_but_never_complete(self):
        for bad in ({}, None, 4, [], 'Ignored Scalar', {'given': []}, {'name': None}, {'raw_author_name': {'name': 'bad'}}):
            with self.subTest(bad=bad):
                row = self.row(self.metadata([{'name': 'Alice Smith'}, bad, {'name': 'Bob Jones'}]))
                self.assertEqual(row['authors'], ['Alice Smith', 'Bob Jones'])
                self.assertFalse(row['authors_complete'])
                self.assertEqual(row['sources'][0]['record']['authors'], ['Alice Smith', '', 'Bob Jones'])

    def test_invalid_primary_name_type_can_retain_legacy_name_as_incomplete(self):
        row = self.row(self.metadata([{'raw_author_name': 42, 'given': 'Alice', 'family': 'Smith'}]))
        self.assertEqual(row['authors'], ['Alice Smith'])
        self.assertFalse(row['authors_complete'])

    def test_partial_person_names_do_not_invent_a_surname(self):
        row = self.row(self.metadata([{'given': 'Alice'}, {'family': 'Smith'}, {'given': 'A.', 'family': 'Jones'}]))
        self.assertEqual(row['authors'], ['Smith', 'A. Jones'])
        self.assertEqual(row['sources'][0]['record']['authors'], ['', 'Smith', 'A. Jones'])
        self.assertFalse(row['authors_complete'])

    def test_placeholder_primary_name_falls_back_to_usable_legacy_identity(self):
        row = self.row(self.metadata([{'raw_author_name': 'N/A', 'name': 'Alice Smith'},
                                     {'name': 'None', 'given': 'Bob', 'family': 'Jones'}]))
        self.assertEqual(row['authors'], ['Alice Smith', 'Bob Jones'])
        self.assertTrue(row['authors_complete'])

    def test_placeholders_and_truncation_markers_are_not_authors(self):
        row = self.row(self.metadata([{'name': 'N/A'}, {'name': 'None'}, {'name': '…'}, {'name': 'et al.'},
                                      {'name': 'Alice Smith et al.'}]))
        self.assertEqual(row['authors'], ['Alice Smith'])
        self.assertFalse(row['authors_complete'])
        self.assertTrue(row['sources'][0]['record']['authors_truncated'])
        payload = self.metadata(); payload['authors_truncated'] = True
        row = self.row(payload)
        self.assertEqual(row['authors'], ORIGINAL_NAMES)
        self.assertFalse(row['authors_complete'])

    def test_no_local_five_author_cap(self):
        names = ['Researcher ' + str(i) for i in range(24)]
        row = self.row(self.metadata([{'raw_author_name': name} for name in names]))
        self.assertEqual(row['authors'], names)
        self.assertTrue(row['authors_complete'])

    def test_legacy_save_preserves_all_authors_and_source(self):
        payload = self.metadata()
        report, out = self.cli(payload, extra=['--save'])
        self.assertEqual(report['exit_code'], 0)
        legacy = json.loads(next(out.glob('unpaywall_*.json')).read_text(encoding='utf-8'))[0]
        self.assertEqual(legacy['authors'], ORIGINAL_NAMES)
        self.assertEqual(legacy['provider_record'], payload)

    def test_cross_source_merge_completes_partial_list_without_false_conflicts(self):
        full = self.row(self.metadata())
        partial = self.row(self.metadata([ORIGINAL_AUTHORS[0], None]))
        crossref = self.records.normalize_record({'doi': DOI, 'title': TITLE, 'authors': ORIGINAL_AUTHORS,
                                                  'authors_complete': True, 'year': 2026}, 'crossref_search')
        merged = self.records.merge_records([partial, full, crossref])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['authors'], ORIGINAL_NAMES)
        self.assertTrue(merged[0]['authors_complete'])
        # Completion preserves the old shorter observation as a conflict; it
        # must not invent a disagreement between the two matching full lists.
        exact = self.records.merge_records([full, crossref])[0]
        self.assertFalse(any(c['field'] == 'authors' for c in exact['conflicts']))
        self.assertEqual({s['provider'] for s in exact['sources']}, {'unpaywall', 'crossref_search'})
        for fmt in ('json', 'jsonl', 'csv', 'bibtex', 'ris'):
            self.assertIn('Ana María García López', self.records.export_records(merged, fmt))

    def test_pdf_author_evidence_uses_true_first_slot_and_preserves_bytes(self):
        from test_release_223_core import text_pdf
        pdf = text_pdf(TITLE + '\nBob Jones\nAbstract\nA synthetic process study.')
        for authors, verified in (([{'name': 'Bob Jones'}], True),
                                  ([{}, {'name': 'Bob Jones'}], False),
                                  ([{'given': 'Bob'}, {'name': 'Bob Jones'}], False),
                                  ([{'name': 'Alice Smith'}, {'name': 'Bob Jones'}], False),
                                  ([{'name': 'Bob Jones'}, {}], True)):
            with self.subTest(authors=authors):
                report, out = self.cli(self.metadata(authors), pdf=pdf)
                self.assertEqual(report['exit_code'], 0)
                artifact = report['downloads'][0]['artifacts'][0]
                validation = artifact['validation']
                self.assertEqual(validation['first_author_match'], verified)
                self.assertEqual(validation['identity_status'], 'identity_verified' if verified else 'needs_review')
                saved = next(out.glob('*.pdf'))
                self.assertEqual(saved.read_bytes(), pdf)
                self.assertEqual(artifact['sha256'], hashlib.sha256(pdf).hexdigest())

    def test_doi_still_verifies_when_first_author_unknown_and_conflicts_still_reject(self):
        from test_release_223_core import text_pdf
        payload = self.metadata([{}, {'name': 'Bob Jones'}])
        for observed, expected in ((DOI, 0), ('10.5555/different.article', 3)):
            with self.subTest(observed=observed):
                report, out = self.cli(payload, pdf=text_pdf(TITLE + '\nBob Jones\nDOI: ' + observed))
                self.assertEqual(report['exit_code'], expected)
                if expected == 0:
                    validation = report['downloads'][0]['artifacts'][0]['validation']
                    self.assertTrue(validation['doi_match'])
                    self.assertFalse(validation['first_author_match'])
                else:
                    self.assertEqual(list(out.glob('*.pdf')), [])

    def test_missing_doi_remains_a_nonfabricated_empty_result(self):
        report, _ = self.cli({'message': 'not found'}, status=404)
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(report['records'], [])


if __name__ == '__main__':
    unittest.main()
