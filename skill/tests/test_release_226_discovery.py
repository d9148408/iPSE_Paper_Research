"""Crossref partial metadata results through original CLIs and five exports."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import env_loader

DOI = '10.5555/independent.chemical.2026'
TITLE = 'Membrane separation for sustainable chemical processes'
NAMES = ['José Álvarez', '怡君 陳', 'Zoë O’Connor', 'Process Systems Research Consortium']
FORMATS = ['json', 'jsonl', 'csv', 'bibtex', 'ris']

BOOTSTRAP = r'''
import io, json, os, runpy, socket, sys
from pathlib import Path
from urllib.parse import urlsplit
root = Path(os.environ['IPSE_226_DISCOVERY_ROOT']).resolve()
spec = json.loads((root / 'response.json').read_text(encoding='utf-8'))
def deny(*args, **kwargs): raise AssertionError('Unexpected offline network')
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
import requests
def send(self, request, **kwargs):
    parsed = urlsplit(request.url)
    assert parsed.hostname == spec['host'], request.url
    assert parsed.path.startswith('/works'), request.url
    assert not any(key.lower() in {'authorization', 'x-api-key'} for key in request.headers)
    with (root / 'http.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'url': request.url, 'method': request.method}) + '\n')
    body = json.dumps(spec['body'], ensure_ascii=False).encode()
    response = requests.Response()
    response.status_code = spec.get('status', 200)
    response.url, response.request = request.url, request
    response.headers.update({'Content-Type': 'application/json', 'Content-Length': str(len(body))})
    response.raw = io.BytesIO(body)
    return response
requests.adapters.HTTPAdapter.send = send
sys.argv = sys.argv[1:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name='__main__')
'''


def article(**changes):
    result = {'DOI': DOI, 'title': [TITLE], 'author': [
        {'given': 'José', 'family': 'Álvarez'}, {'given': '怡君', 'family': '陳'},
        {'given': 'Zoë', 'family': 'O’Connor'}, {'name': 'Process Systems Research Consortium'}],
        'published': {'date-parts': [[2026, 1, 4]]},
        'container-title': ['Chemical Engineering Fixture Journal'], 'type': 'journal-article',
        'URL': 'https://doi.org/' + DOI, 'license': [{'URL': 'https://creativecommons.org/licenses/by/4.0/'}]}
    result.update(changes)
    return result


def envelope(rows):
    return {'status': 'ok', 'message-type': 'work-list',
            'message': {'items': rows, 'total-results': len(rows)}}


class Discovery226(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.counter = 0

    def assert_exports(self, folder, report):
        rows = report['records']
        if report.get('kind') == 'batch':
            paths = {key: Path(value) for key, value in report['request']['export_paths'].items()}
        else:
            stem = folder / ('catalog-' + report['run_id'])
            paths = {fmt: stem.with_suffix('.bib' if fmt == 'bibtex' else '.' + fmt) for fmt in FORMATS}
        self.assertEqual(set(paths), set(FORMATS))
        self.assertEqual(json.loads(paths['json'].read_text(encoding='utf-8')), rows)
        self.assertEqual([json.loads(line) for line in paths['jsonl'].read_text(encoding='utf-8').splitlines()], rows)
        with paths['csv'].open(encoding='utf-8', newline='') as stream:
            csv_rows = list(csv.DictReader(stream))
        self.assertEqual([row['title'] for row in csv_rows], [row['title'] for row in rows])
        self.assertEqual([row['doi'] for row in csv_rows], [row['identifiers'].get('doi', '') for row in rows])
        self.assertEqual([row['authors'] for row in csv_rows], ['; '.join(row['authors']) for row in rows])
        ris = paths['ris'].read_text(encoding='utf-8')
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('TI  - ')], [row['title'] for row in rows])
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('AU  - ')], [name for row in rows for name in row['authors']])
        self.assertEqual(ris.count('TY  - '), len(rows))
        bib = paths['bibtex'].read_text(encoding='utf-8')
        self.assertEqual(bib.count('@article{'), len(rows))
        for row in rows:
            self.assertIn('title = {' + row['title'] + '}', bib)
            if row['authors']:
                self.assertIn('author = {' + ' and '.join(row['authors']) + '}', bib)
        self.assertEqual(len(list(folder.glob('catalog-*'))), 0 if report.get('kind') == 'batch' else 5)

    def cli(self, body, *, provider='crossref', doi=None, count=100, status=200, batch=False):
        self.counter += 1
        run = self.root / str(self.counter)
        run.mkdir()
        output = run / 'out'
        home = run / 'home'
        config = env_loader.config_path(home=home)
        config.parent.mkdir(parents=True)
        config.write_bytes(b'')
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                   PYTHONDONTWRITEBYTECODE='1', IPSE_ORIGIN_COOLDOWNS='{}',
                   IPSE_226_DISCOVERY_ROOT=str(run))
        for key in env_loader.CONFIG_KEYS:
            env.pop(key, None)
        env.pop('PYTHONPATH', None)
        (run / 'response.json').write_text(json.dumps({'host': 'api.' + provider + '.org',
            'body': body, 'status': status}, ensure_ascii=False), encoding='utf-8')
        args = ['--doi', doi] if doi else ['-q', 'chemical membrane separation', '-n', str(count)]
        if batch:
            # sitecustomize injects the same raw transport in the provider child.
            startup = BOOTSTRAP[:BOOTSTRAP.index('sys.argv = sys.argv[1:]')]
            (run / 'sitecustomize.py').write_text(startup, encoding='utf-8')
            env['PYTHONPATH'] = str(run)
            command = [sys.executable, '-B', '-X', 'utf8', str(SCRIPTS / 'paper_research.py'),
                       *args, '--source', provider]
        else:
            command = [sys.executable, '-B', '-X', 'utf8', '-c', BOOTSTRAP,
                       str(SCRIPTS / (provider + '_search.py')), *args]
        command += ['--output-dir', str(output), '--manifest', str(run / 'run.json'), '--export', *FORMATS]
        result = subprocess.run(command, cwd=run, env=env, capture_output=True,
                                text=True, encoding='utf-8', timeout=30)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn('Nonfixture private', result.stderr)
        self.assertNotIn('Unexpected offline', result.stderr)
        report = json.loads((run / 'run.json').read_text(encoding='utf-8'))
        if not batch:
            self.assertEqual(report['exit_code'], result.returncode)
        self.assertEqual(config.read_bytes(), b'')
        self.assertEqual(len((run / 'http.jsonl').read_text(encoding='utf-8').splitlines()), 1)
        self.assert_exports(output, report)
        return result, report

    def errors(self, report):
        return report.get('provider_evidence', {}).get('crossref', {}).get('metadata_errors', [])

    def test_original_mixed_fixture_preserves_valid_authors_and_all_exports(self):
        raw = article()
        result, report = self.cli(envelope([raw, None, {'DOI': DOI + '.invalid', 'title': []}]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report['status'], 'error')
        self.assertEqual([row['title'] for row in report['records']], [TITLE])
        row = report['records'][0]
        self.assertEqual(row['authors'], NAMES)
        self.assertEqual(row['sources'][0]['record']['provider_record'], raw)
        self.assertEqual([error['index'] for error in self.errors(report)], [1, 2])
        self.assertEqual(self.errors(report)[1]['identifiers']['DOI'], DOI + '.invalid')

    def test_bad_items_at_first_middle_and_last_keep_original_indexes(self):
        rows = [False, article(), 'bad', article(DOI=DOI + '.second', title=['Second valid article']), []]
        result, report = self.cli(envelope(rows))
        self.assertEqual(result.returncode, 2)
        self.assertEqual([error['index'] for error in self.errors(report)], [0, 2, 4])
        self.assertEqual({row['identifiers']['doi'] for row in report['records']}, {DOI, DOI + '.second'})

    def test_all_bad_items_fail_without_fabricated_records(self):
        result, report = self.cli(envelope([None, [], 3, {'title': []}, {'title': ['N/A']}, {'title': ['<i></i>']}]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report['records'], [])
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(6)))

    def test_empty_response_is_success_without_metadata_errors(self):
        result, report = self.cli(envelope([]))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report['records'], [])
        self.assertEqual(self.errors(report), [])

    def test_malformed_envelopes_are_not_misreported_as_item_errors(self):
        for body in ([], {}, {'status': 'ok', 'message': []}, {'status': 'ok', 'message': {}},
                     {'status': 'ok', 'message': {'items': None}},
                     {'status': 'ok', 'message': {'items': {}}}):
            with self.subTest(body=body):
                result, report = self.cli(body)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(report['records'], [])
                self.assertEqual(self.errors(report), [])

    def test_invalid_titles_cannot_become_stringified_bibliography(self):
        invalid = [None, '', 'plain instead of array', {}, [None], ['valid', 123], ['  ']]
        result, report = self.cli(envelope([article(title=value) for value in invalid] + [article()]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(len(invalid))))

    def test_title_only_records_and_nullable_optional_fields_remain_usable(self):
        raw = {'title': ['Title only article'], 'DOI': None, 'author': None, 'published': None,
               'abstract': None, 'link': None, 'license': None, 'container-title': None}
        result, report = self.cli(envelope([raw]))
        self.assertEqual(result.returncode, 0)
        row = report['records'][0]
        self.assertEqual(row['title'], 'Title only article')
        self.assertEqual(row['authors'], [])
        self.assertFalse(row['authors_complete'])
        self.assertNotIn('doi', row['identifiers'])

    def test_partial_author_slots_are_retained_and_incomplete(self):
        raw = article(author=[None, {'given': 'José', 'family': 'Álvarez'}, {},
                              {'name': 'Process Systems Research Consortium'}, {'family': []}])
        result, report = self.cli(envelope([raw]))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report['records'][0]['authors'], [NAMES[0], NAMES[3]])
        self.assertFalse(report['records'][0]['authors_complete'])
        self.assertEqual(report['records'][0]['sources'][0]['record']['provider_record'], raw)

    def test_numeric_nameless_author_slot_keeps_article_without_inventing_names(self):
        raw = article(author=[42])
        result, report = self.cli(envelope([raw]))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.errors(report), [])
        self.assertEqual(len(report['records']), 1)
        row = report['records'][0]
        self.assertEqual(row['title'], TITLE)
        self.assertEqual(row['identifiers']['doi'], DOI)
        self.assertEqual(row['authors'], [])
        self.assertFalse(row['authors_complete'])
        self.assertEqual(row['sources'][0]['record']['provider_record'], raw)
        output = self.root / str(self.counter) / 'out'
        self.assertNotIn('author =', next(output.glob('*.bib')).read_text(encoding='utf-8'))

    def test_unknown_year_keeps_article_and_raw_date_without_fabricating_year(self):
        raw = article(published={'date-parts': [['unknown', 1, 1]]})
        result, report = self.cli(envelope([raw]))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.errors(report), [])
        self.assertEqual(len(report['records']), 1)
        row = report['records'][0]
        self.assertEqual(row['title'], TITLE)
        self.assertEqual(row['identifiers']['doi'], DOI)
        self.assertIsNone(row['year'])
        self.assertEqual(row['sources'][0]['record']['year'], 'unknown')
        self.assertEqual(row['sources'][0]['record']['provider_record'], raw)
        output = self.root / str(self.counter) / 'out'
        with next(output.glob('*.csv')).open(encoding='utf-8', newline='') as stream:
            self.assertEqual(next(csv.DictReader(stream))['year'], '')
        self.assertNotIn('PY  - ', next(output.glob('*.ris')).read_text(encoding='utf-8'))
        self.assertNotIn('year =', next(output.glob('*.bib')).read_text(encoding='utf-8'))

    def test_author_collection_wrong_types_fail_item_without_losing_good_article(self):
        rows = [article(author=value) for value in ({}, '', False, 0)] + [article()]
        result, report = self.cli(envelope(rows))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(4)))

    def test_nested_date_shapes_fail_only_affected_item(self):
        changes = [{'published': []}, {'published': {'date-parts': {}}},
                   {'published': {'date-parts': [2026]}}, {'published': {'date-parts': [[{}]]}},
                   {'published': {'date-parts': [[True]]}}]
        result, report = self.cli(envelope([article(**change) for change in changes] + [article()]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(len(changes))))

    def test_date_fallback_and_scientific_markup_remain_compatible(self):
        raw = article(title=[' ', 'CO<sub>2</sub> separation with x < y > z'], published={'date-parts': []},
                      issued={'date-parts': [['1899', 1, 2]]}, abstract='<jats:p>A &lt; B</jats:p>')
        result, report = self.cli(envelope([raw]))
        self.assertEqual(result.returncode, 0)
        row = report['records'][0]
        self.assertEqual(row['title'], 'CO2 separation with x < y > z')
        self.assertEqual(row['year'], 1899)
        self.assertEqual(row['abstract'], 'A < B')

    def test_optional_nested_shapes_are_indexed_instead_of_stringified(self):
        changes = [{'container-title': {}}, {'container-title': [3]}, {'abstract': []},
                   {'URL': {}}, {'volume': {}}, {'issue': []}, {'page': False}, {'type': 3},
                   {'is-referenced-by-count': True}, {'link': {}}, {'link': [None]},
                   {'link': [{'URL': [], 'content-type': 'application/pdf'}]},
                   {'link': [{'URL': 'https://example.invalid/x', 'content-type': []}]},
                   {'license': [None]}, {'license': [{'URL': []}]}]
        result, report = self.cli(envelope([article(**change) for change in changes] + [article()]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(len(changes))))

    def test_query_invalid_doi_fields_fail_only_affected_item(self):
        invalid = [{}, [], 42, True, 'garbage', '10.5555/has whitespace']
        result, report = self.cli(envelope([article(DOI=value) for value in invalid] + [article()]))
        self.assertEqual(result.returncode, 2)
        self.assertEqual([error['index'] for error in self.errors(report)], list(range(len(invalid))))
        self.assertEqual([row['identifiers']['doi'] for row in report['records']], [DOI])

    def test_doi_lookup_mismatch_is_never_captured_as_requested_article(self):
        for value in (DOI + '.wrong', '', None):
            with self.subTest(value=value):
                result, report = self.cli({'status': 'ok', 'message': article(DOI=value)}, doi=DOI)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(report['records'], [])
                self.assertEqual([error['index'] for error in self.errors(report)], [0])

    def test_doi_lookup_valid_normalized_identity_and_invalid_title(self):
        result, report = self.cli({'status': 'ok', 'message': article(DOI='https://doi.org/' + DOI.upper())}, doi=DOI)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report['records'][0]['identifiers']['doi'], DOI)
        result, report = self.cli({'status': 'ok', 'message': article(title=[])}, doi=DOI)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report['records'], [])
        self.assertEqual([error['index'] for error in self.errors(report)], [0])

    def test_doi_not_found_remains_successful_empty_lookup(self):
        result, report = self.cli({}, doi=DOI, status=404)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report['records'], [])
        self.assertEqual(self.errors(report), [])

    def test_count_limit_preserves_raw_response_prefix_and_error_indexes(self):
        raw = [None, article(), {'title': []}]
        result, report = self.cli(envelope(raw), count=2)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual([error['index'] for error in self.errors(report)], [0])
        result, report = self.cli(envelope([article(), None]), count=1)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(report['records']), 1)

    def test_openalex_shared_entrypoint_keeps_query_and_doi_contract(self):
        raw = {'id': 'https://openalex.org/W1234', 'doi': 'https://doi.org/' + DOI,
               'title': TITLE, 'publication_year': 2026,
               'authorships': [{'author': {'display_name': name}} for name in NAMES]}
        for doi, body in ((None, {'meta': {'count': 1}, 'results': [raw]}), (DOI, raw)):
            with self.subTest(doi=doi):
                result, report = self.cli(body, provider='openalex', doi=doi)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(report['records'][0]['authors'], NAMES)
                self.assertEqual(report['records'][0]['identifiers']['doi'], DOI)
        result, report = self.cli({'meta': {'count': 2}, 'results': [raw, None]}, provider='openalex')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report['records'], [])

    def test_batch_retains_failed_crossref_partial_catalog_and_child_evidence(self):
        result, report = self.cli(envelope([article(), None, {'title': []}]), batch=True, count=5)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(len(report['records']), 1)
        self.assertEqual(report['records'][0]['authors'], NAMES)
        job = report['jobs'][0]
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['result']['exit_code'], 2)
        self.assertEqual([error['index'] for error in self.errors(job['result'])], [1, 2])


if __name__ == '__main__':
    unittest.main()
