"""Common CLI options, portable run evidence, and metadata capture."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
import uuid

from research_records import normalize_record, merge_records, export_records

STATE = {}
METADATA = {}


def explicit_options(parser, argv):
    """Resolve accepted long abbreviations and compact short options to aliases."""
    actions = parser._option_string_actions
    explicit = set()
    for token in argv:
        if token == '--':
            break
        flag = token.split('=', 1)[0]
        if flag in actions:
            explicit.update(actions[flag].option_strings)
        elif token.startswith('--'):
            matches = [name for name in actions if name.startswith(flag)]
            if len(matches) == 1:
                explicit.update(actions[matches[0]].option_strings)
        elif token.startswith('-'):
            for letter in token[1:]:
                action = actions.get('-' + letter)
                if action is None:
                    break
                explicit.update(action.option_strings)
                if action.nargs != 0:
                    break
    return explicit


def add_common_arguments(parser):
    if '--output-dir' not in parser._option_string_actions:
        parser.add_argument('--output-dir', help='Output directory (defaults to provider folder)')
    parser.add_argument('--manifest', help='Run manifest JSON path (default: unique file in output directory)')
    parser.add_argument('--export', nargs='+', choices=['json', 'jsonl', 'bibtex', 'ris', 'csv'], default=[])
    parser.add_argument('--version-policy', choices=['any', 'published', 'accepted', 'preprint'], default='any',
                        help='Require a known publication version; unknown is accepted only with any')
    parser.add_argument('--max-pdf-mb', type=int, default=100, choices=range(1, 513), metavar='1..512')


def configure_common(args, namespace):
    from research_common import SETTINGS
    output = Path(args.output_dir or namespace.get('OUTPUT_DIR', 'paper_results')).resolve()
    namespace['OUTPUT_DIR'] = output
    args.output_dir = str(output)
    SETTINGS.update(version_policy=args.version_policy, max_bytes=args.max_pdf_mb * 1024 * 1024)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
    STATE.clear()
    METADATA.clear()
    STATE.update(run_id=run_id, started_at=datetime.now(timezone.utc).isoformat(), output=output,
                 manifest=Path(args.manifest).resolve() if args.manifest else output / ('run-' + run_id + '.json'),
                 export=args.export, source=Path(namespace.get('__file__', 'unknown')).stem,
                 records=[], options={k: v for k, v in vars(args).items() if k != 'manifest'})


def capture_records(data, source):
    from research_common import normalize_doi
    rows = data.get('results', [data] if data.get('title') else []) if isinstance(data, dict) else data
    for row in rows or []:
        if not isinstance(row, dict) or not row.get('title') or row.get('found') is False:
            continue
        for identity in (row.get('doi'), row.get('arxiv_id'), row.get('pmid'), row.get('core_id'), row.get('pdf_url'), row.get('best_pdf_url')):
            if identity:
                METADATA[normalize_doi(identity)] = row
        if STATE:
            STATE['records'].append(normalize_record(row, source))


def finish_run(downloads, exit_code, error=None):
    from research_common import _atomic_write, safe_error, DEFERRED_RETRIES
    if not STATE:
        return
    records = merge_records(STATE['records'])
    report = {'schema_version': 1, 'run_id': STATE['run_id'], 'started_at': STATE['started_at'],
              'finished_at': datetime.now(timezone.utc).isoformat(), 'source': STATE['source'],
              'options': STATE['options'], 'exit_code': exit_code,
              'status': 'ok' if exit_code == 0 else 'partial' if any(d.get('success') for d in downloads) else 'error',
              'records': records, 'downloads': downloads, 'error': error,
              'deferred_retries': list(DEFERRED_RETRIES),
              'runtime': {'python': sys.version.split()[0], 'skill_version': '2.2.7'}}
    if STATE.get('provider_evidence'):
        report['provider_evidence'] = STATE['provider_evidence']
        if exit_code == 0 and STATE['provider_evidence'].get('fallback_used'):
            report['status'] = 'fallback_success'
    for format in STATE['export']:
        suffix = 'bib' if format == 'bibtex' else format
        path = STATE['output'] / ('catalog-' + STATE['run_id'] + '.' + suffix)
        _atomic_write(path, export_records(records, format).encode('utf-8'))
    _atomic_write(STATE['manifest'], safe_error(json.dumps(report, ensure_ascii=False, indent=2, default=str)).encode('utf-8'))
    print('Run manifest:', STATE['manifest'])
