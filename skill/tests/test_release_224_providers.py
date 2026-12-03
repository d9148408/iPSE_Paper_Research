"""2.2.4 raw-response CLI regressions; every invocation checks all five exports."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import csv
import importlib
import io
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
DOI = '10.5555/provider224'
TITLE = 'A useful provider metadata study'
PUBLISHERS = ('springer', 'tandf', 'wiley')
ROUTES = ('core', 'gscholar', 'hf', 'hf_daily', 'ieee', *PUBLISHERS, 'github')


class ProviderRepairs224(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ))
        fake_home = self.root / 'fake-home'
        fake_env = fake_home / 'AppData/Local/ipse-paper-research/.env'
        fake_env.parent.mkdir(parents=True)
        fake_env.write_text('IEEE_API_KEY=fixture-key\nSERPAPI_KEY=fixture-key\n', encoding='utf-8')
        os.environ.update(HOME=str(fake_home), USERPROFILE=str(fake_home),
                          APPDATA=str(fake_home / 'AppData/Roaming'),
                          LOCALAPPDATA=str(fake_home / 'AppData/Local'))
        # Reject every nonfixture .env before importing provider/config modules.
        import builtins
        for module in (builtins, io):
            original = module.open
            def guarded(path, *args, _original=original, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)):
                    target = Path(os.fsdecode(path))
                    if target.name == '.env' and target.resolve() != fake_env.resolve():
                        raise AssertionError('Nonfixture private configuration access')
                return _original(path, *args, **kwargs)
            self.stack.enter_context(patch.object(module, 'open', side_effect=guarded))
        for target, name in ((socket, 'create_connection'), (socket, 'getaddrinfo'),
                             (socket.socket, 'connect'), (socket.socket, 'connect_ex')):
            self.stack.enter_context(patch.object(target, name, side_effect=AssertionError('Unexpected network')))
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(lambda: sys.path.remove(str(SCRIPTS)))
        env_loader = importlib.import_module('env_loader')
        for key in env_loader.CONFIG_KEYS:
            os.environ.pop(key, None)
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', fake_env))
        env_loader.load_env()
        self.requests = importlib.import_module('requests')
        self.stack.enter_context(patch.object(self.requests.sessions.Session, 'request',
                                            side_effect=AssertionError('Unexpected HTTP')))
        self.stack.enter_context(patch('time.sleep'))
        self.count = 0

    def cli(self, source, payload, args=None, xml=None):
        self.count += 1
        folder = self.root / str(self.count)
        manifest = folder / 'run.json'
        script = SCRIPTS / (source + '_search.py')
        argv = [str(script), *(args or ['-q', 'study', '-n', '8']), '--output-dir', str(folder),
                '--manifest', str(manifest), '--export', 'json', 'jsonl', 'bibtex', 'ris', 'csv']
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            response = self.requests.Response()
            response.status_code = 200
            response.url = url
            response._content = (xml.encode() if xml is not None and 'efetch' in url
                                 else json.dumps(payload).encode())
            response._content_consumed = True
            response.headers['Content-Type'] = 'text/xml' if 'efetch' in url else 'application/json'
            response.request = self.requests.Request('GET', url).prepare()
            return response
        code = 0
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(self.requests, 'get', side_effect=get), patch.object(sys, 'argv', argv), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                runpy.run_path(str(script), run_name='__main__')
            except SystemExit as error:
                code = error.code
        self.assertTrue(calls)
        self.assertNotIn('Traceback', stderr.getvalue())
        report = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(report['exit_code'], code)
        stem = folder / ('catalog-' + report['run_id'])
        records = report['records']
        self.assertEqual(json.loads(stem.with_suffix('.json').read_text(encoding='utf-8')), records)
        self.assertEqual([json.loads(line) for line in stem.with_suffix('.jsonl').read_text(encoding='utf-8').splitlines()], records)
        with stem.with_suffix('.csv').open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row['title'] for row in rows], [r['title'] for r in records])
        self.assertEqual([row['authors'] for row in rows], ['; '.join(r['authors']) for r in records])
        ris = stem.with_suffix('.ris').read_text(encoding='utf-8')
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('TI  - ')], [r['title'] for r in records])
        self.assertEqual([line[6:] for line in ris.splitlines() if line.startswith('AU  - ')], [a for r in records for a in r['authors']])
        bib = stem.with_suffix('.bib').read_text(encoding='utf-8')
        self.assertEqual(bib.count('\n@') + int(bib.startswith('@')), len(records))
        for record in records:
            self.assertNotEqual(record['title'], 'N/A')
            self.assertIn('title = {' + record['title'] + '}', bib)
            if record['authors']:
                self.assertIn('author = {' + ' and '.join(record['authors']) + '}', bib)
        evidence = os.environ.get('IPSE_224_PROVIDER_EVIDENCE')
        if evidence:
            target = Path(evidence)
            target.mkdir(parents=True, exist_ok=True)
            with (target / 'cli-ledger.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'test': self.id(), 'invocation': self.count, 'source': source,
                                         'exit_code': code, 'record_count': len(records), 'exports': 5,
                                         'requests': calls}) + '\n')
        return report, bib

    def good(self, route):
        if route in PUBLISHERS:
            return {'DOI': DOI, 'title': [TITLE], 'author': [{'given': 'Alice', 'family': 'Smith'}]}
        if route == 'github':
            return {'full_name': 'research/provider', 'html_url': 'https://github.invalid/research/provider'}
        if route in {'hf', 'hf_daily'}:
            return {'paper': {'id': '2612.00001', 'title': TITLE, 'authors': [{'name': 'Alice Smith'}]}}
        if route == 'ieee':
            return {'title': TITLE, 'doi': DOI, 'article_number': 1234, 'authors': {'authors': [{'full_name': 'Alice Smith'}]}}
        if route == 'gscholar':
            return {'title': TITLE, 'publication_info': {'authors': [{'name': 'Alice Smith'}]}}
        return {'title': TITLE, 'doi': DOI, 'id': 1234, 'authors': [{'name': 'Alice Smith'}]}

    def route(self, route, rows):
        source = 'hf' if route == 'hf_daily' else route
        if route in PUBLISHERS:
            payload = {'message': {'items': rows, 'total-results': len(rows)}}
        elif route == 'core':
            payload = {'results': rows, 'totalHits': len(rows)}
        elif route == 'gscholar':
            payload = {'organic_results': rows}
        elif route in {'hf', 'hf_daily'}:
            payload = rows
        elif route == 'ieee':
            payload = {'articles': rows, 'total_records': len(rows)}
        else:
            payload = {'items': rows}
        return self.cli(source, payload, ['--daily', '-n', '8'] if route == 'hf_daily' else None)

    def test_normal_and_empty_controls_on_all_affected_routes(self):
        for route in ROUTES:
            for rows in ([self.good(route)], []):
                with self.subTest(route=route, empty=not rows):
                    report, _ = self.route(route, rows)
                    self.assertEqual(report['exit_code'], 0)
                    self.assertEqual(len(report['records']), len(rows))
                    self.assertNotIn('provider_evidence', report)

    def test_empty_objects_and_nonobjects_are_not_successful_papers(self):
        for route in ROUTES:
            for bad in ({}, None, [], 'bad', 3):
                with self.subTest(route=route, bad=bad):
                    report, _ = self.route(route, [bad])
                    self.assertEqual(report['exit_code'], 2)
                    self.assertEqual(report['records'], [])
                    source = 'hf' if route == 'hf_daily' else route
                    errors = report['provider_evidence'][source]['metadata_errors']
                    self.assertEqual([e['index'] for e in errors], [0])

    def test_mixed_items_keep_valid_records_with_indexed_errors(self):
        for route in ROUTES:
            with self.subTest(route=route):
                report, _ = self.route(route, [{}, self.good(route), None])
                self.assertEqual(report['exit_code'], 2)
                self.assertEqual(len(report['records']), 1)
                source = 'hf' if route == 'hf_daily' else route
                self.assertEqual([e['index'] for e in report['provider_evidence'][source]['metadata_errors']], [0, 2])

    def test_useful_title_only_records_and_optional_nulls_are_preserved(self):
        for route in ROUTES:
            row = {'full_name': 'research/partial'} if route == 'github' else {'title': [TITLE] if route in PUBLISHERS else TITLE}
            if route in {'hf', 'hf_daily'}:
                row = {'paper': row}
            with self.subTest(route=route):
                report, _ = self.route(route, [row])
                self.assertEqual(report['exit_code'], 0)
                self.assertEqual(len(report['records']), 1)
                self.assertFalse(report['records'][0]['authors_complete'])
        for route in ('core', 'hf', 'ieee', *PUBLISHERS):
            row = self.good(route)
            target = row.get('paper', row)
            for key in (('author', 'published', 'link', 'license') if route in PUBLISHERS else ('authors', 'abstract')):
                target[key] = None
            with self.subTest(nulls=route):
                report, _ = self.route(route, [row])
                self.assertEqual(report['exit_code'], 0)
                self.assertEqual(len(report['records']), 1)

    def test_untitled_identifiers_stay_in_evidence_without_fabricated_titles(self):
        for route in ('core', 'ieee', 'hf', 'hf_daily', *PUBLISHERS):
            row = {'paper': {'id': '2612.00001'}} if route in {'hf', 'hf_daily'} else {'DOI' if route in PUBLISHERS else 'doi': DOI}
            with self.subTest(route=route):
                report, _ = self.route(route, [row])
                self.assertEqual(report['exit_code'], 2)
                self.assertEqual(report['records'], [])
                evidence = report['provider_evidence']['hf' if route == 'hf_daily' else route]['metadata_errors'][0]
                self.assertIn('2612.00001' if route in {'hf', 'hf_daily'} else DOI, evidence['identifiers'].values())

    def test_nested_schema_errors_keep_other_valid_items_and_controlled_exit(self):
        bad_fields = {'core': [('authors', {}), ('journals', [None]), ('links', [[]]), ('doi', {})],
                      'gscholar': [('publication_info', []), ('resources', [None]), ('inline_links', {'cited_by': []})],
                      'hf': [('paper', []), ('paper', {'title': TITLE, 'authors': {}}), ('paper', {'title': TITLE, 'ai_keywords': [{}]})],
                      'hf_daily': [('paper', [])],
                      'ieee': [('authors', []), ('authors', {'authors': {}}), ('article_number', {})],
                      'github': [('html_url', []), ('full_name', {})]}
        for route in PUBLISHERS:
            bad_fields[route] = [('author', {}), ('published', []), ('published', {'date-parts': [{}]}),
                                 ('link', [None]), ('license', [{'URL': []}]), ('title', [{}]), ('DOI', [])]
        for route, changes in bad_fields.items():
            for key, value in changes:
                row = self.good(route)
                row[key] = value
                with self.subTest(route=route, field=key, value=value):
                    report, _ = self.route(route, [row, self.good(route)])
                    self.assertEqual(report['exit_code'], 2)
                    self.assertEqual(len(report['records']), 1)

    def test_crossref_single_article_uses_same_shape_guard(self):
        for source in PUBLISHERS:
            for item in ({'DOI': DOI}, {**self.good(source), 'published': []}, self.good(source)):
                with self.subTest(source=source, item=item):
                    report, _ = self.cli(source, {'message': item}, ['--doi', DOI])
                    good = item == self.good(source)
                    self.assertEqual(report['exit_code'], 0 if good else 2)
                    self.assertEqual(len(report['records']), int(good))

    def discovery(self, source, authors, **extra):
        if source == 'crossref':
            item = {'DOI': DOI, 'title': [TITLE], 'author': authors, **extra}
            payload = {'status': 'ok', 'message': {'items': [item], 'total-results': 1}}
        else:
            item = {'doi': DOI, 'title': TITLE, 'authorships': authors, **extra}
            payload = {'results': [item], 'meta': {'count': 1}}
        return self.cli(source, payload)

    def test_discovery_dropped_author_slots_are_incomplete_with_raw_evidence(self):
        for source in ('crossref', 'openalex'):
            named = {'given': 'Alice', 'family': 'Smith'} if source == 'crossref' else {'author': {'display_name': 'Alice Smith'}}
            for bad in ({}, None, [], 'bad', {'name': []}, {'author': None}, {'author': {'display_name': {}}},
                        {'name': 'N/A', 'author': {'display_name': 'N/A'}},
                        {'name': 'None', 'author': {'display_name': 'None'}}):
                with self.subTest(source=source, bad=bad):
                    report, _ = self.discovery(source, [named, bad])
                    self.assertEqual(report['exit_code'], 0)
                    record = report['records'][0]
                    self.assertEqual(record['authors'], ['Alice Smith'])
                    self.assertFalse(record['authors_complete'])
                    raw = record['sources'][0]['record']['provider_record']
                    self.assertEqual(raw['author' if source == 'crossref' else 'authorships'], [named, bad])

    def test_discovery_complete_empty_collective_and_truncated_controls(self):
        for source in ('crossref', 'openalex'):
            named = {'given': 'Alice', 'family': 'Smith'} if source == 'crossref' else {'author': {'display_name': 'Alice Smith'}}
            group = {'name': 'Research Study Group'} if source == 'crossref' else {'raw_author_name': 'Research Study Group'}
            for authors, complete in (([named, group], True), ([], False)):
                with self.subTest(source=source, complete=complete):
                    report, _ = self.discovery(source, authors)
                    self.assertEqual(report['exit_code'], 0)
                    self.assertEqual(report['records'][0]['authors_complete'], complete)
            report, _ = self.discovery(source, [named] * 7, **({'is_authors_truncated': True} if source == 'openalex' else {}))
            self.assertEqual(len(report['records'][0]['authors']), 7)
            self.assertEqual(report['records'][0]['authors_complete'], source == 'crossref')

    def pubmed(self, author_xml='', complete='Y', payload=None):
        xml = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID><Article>'
               '<ArticleTitle>' + TITLE + '</ArticleTitle><ELocationID EIdType="doi">' + DOI + '</ELocationID>'
               '<AuthorList CompleteYN="' + complete + '">' + author_xml + '</AuthorList>'
               '</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')
        return self.cli('pubmed', payload if payload is not None else {'esearchresult': {'count': '1', 'idlist': ['12345']}}, xml=xml)

    def test_pubmed_name_semantics_bibtex_and_same_author_merge(self):
        for given_tag, given in (('ForeName', 'Alice Jane'), ('Initials', 'AJ')):
            authors = '<Author><LastName>Smith</LastName><' + given_tag + '>' + given + '</' + given_tag + '></Author>'
            authors += '<Author><CollectiveName>Research Study Group</CollectiveName></Author>'
            with self.subTest(given=given):
                report, bib = self.pubmed(authors)
                self.assertEqual(report['exit_code'], 0)
                record = report['records'][0]
                self.assertEqual(record['authors'], [given + ' Smith', 'Research Study Group'])
                self.assertTrue(record['authors_complete'])
                self.assertIn('author = {' + given + ' Smith and Research Study Group}', bib)
                records = importlib.import_module('research_records')
                crossref = records.normalize_record({'title': TITLE, 'doi': DOI, 'authors': [
                    {'given': given, 'family': 'Smith'}, {'name': 'Research Study Group'}]}, 'crossref_search')
                merged = records.merge_records([record, crossref])
                self.assertEqual(len(merged), 1)
                self.assertFalse(any(c['field'] == 'authors' for c in merged[0]['conflicts']))

    def test_pubmed_dropped_authors_initials_fallback_and_incomplete_flags(self):
        author = '<Author><LastName>Smith</LastName><ForeName> </ForeName><Initials>AJ</Initials></Author>'
        for xml, flag in ((author, 'Y'), (author, 'N'), (author + '<Author/>', 'Y'), ('', 'Y')):
            with self.subTest(xml=xml, flag=flag):
                report, _ = self.pubmed(xml, complete=flag)
                record = report['records'][0]
                self.assertEqual(record['authors'], ['AJ Smith'] if xml else [])
                self.assertEqual(record['authors_complete'], xml == author and flag == 'Y')

    def test_pubmed_missing_invalid_and_inconsistent_idlists_fail(self):
        cases = ({'count': '1'}, {'count': '1', 'idlist': None}, {'count': '1', 'idlist': '12345'},
                 {'count': '1', 'idlist': [12345]}, {'count': '1', 'idlist': [{}]},
                 {'count': '1', 'idlist': ['bad']}, {'count': '1', 'idlist': []},
                 {'count': '0', 'idlist': ['12345']}, {'count': {}, 'idlist': []})
        for result in cases:
            with self.subTest(result=result):
                report, _ = self.pubmed(payload={'esearchresult': result})
                self.assertEqual(report['exit_code'], 2)
                self.assertEqual(report['error']['type'], 'ResearchError')
                self.assertEqual(report['records'], [])
        report, _ = self.pubmed(payload={'esearchresult': {'count': '0', 'idlist': []}})
        self.assertEqual(report['exit_code'], 0)
        self.assertEqual(report['records'], [])


if __name__ == '__main__':
    unittest.main()
