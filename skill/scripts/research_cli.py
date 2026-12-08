"""Common CLI options, portable run evidence, and metadata capture."""
import codecs
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
import uuid

from research_records import normalize_record, merge_records, export_records

STATE = {}
METADATA = {}


def _json_escape(error):
    units = error.object[error.start:error.end].encode('utf-16-be', 'surrogatepass')
    return ''.join('\\u%04x' % int.from_bytes(units[i:i + 2], 'big')
                   for i in range(0, len(units), 2)), error.end


codecs.register_error('ipse-escape', _json_escape)


def tolerate_console_encoding():
    """Never abort a run over a character the console encoding lacks.

    Redirected output on Traditional Chinese Windows is cp950, which cannot
    print many author names. Such characters are written as JSON-style escapes,
    so printed JSON stays valid.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='ipse-escape')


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
    # A provider imported with an unreadable configuration reports it here,
    # inside the run, so that it ends with exit 2 and a run manifest. The file
    # is read again first: one interpreter may run several CLIs, and the file
    # may have been fixed since the import. Providers that never read the file
    # (no load_env in their namespace) are not affected.
    import env_loader
    if env_loader.LOAD_ERROR and 'load_env' in namespace:
        env_loader.load_env(strict=False)
        if env_loader.LOAD_ERROR:
            from research_common import ResearchError
            raise ResearchError(env_loader.LOAD_ERROR)


def capture_records(data, source):
    from research_common import normalize_doi
    from research_records import is_placeholder
    rows = data.get('results', [data] if data.get('title') else []) if isinstance(data, dict) else data
    for row in rows or []:
        # A scraped "N/A" title is a missing title, not a bibliography entry.
        if (not isinstance(row, dict) or not row.get('title') or is_placeholder(row.get('title'))
                or row.get('found') is False):
            continue
        for identity in (row.get('doi'), row.get('arxiv_id'), row.get('pmid'), row.get('core_id'), row.get('pdf_url'), row.get('best_pdf_url')):
            if identity:
                METADATA[normalize_doi(identity)] = row
        if STATE:
            STATE['records'].append(normalize_record(row, source))


def finish_run(downloads, exit_code, error=None):
    from research_common import _atomic_write, safe_data, DEFERRED_RETRIES
    if not STATE:
        return
    from manage_skill import VERSION
    records = merge_records(STATE['records'])
    report = {'schema_version': 1, 'run_id': STATE['run_id'], 'started_at': STATE['started_at'],
              'finished_at': datetime.now(timezone.utc).isoformat(), 'source': STATE['source'],
              'options': STATE['options'], 'exit_code': exit_code,
              'status': 'ok' if exit_code == 0 else 'partial' if any(d.get('success') for d in downloads) else 'error',
              'records': records, 'downloads': downloads, 'error': error,
              'deferred_retries': list(DEFERRED_RETRIES),
              'runtime': {'python': sys.version.split()[0], 'skill_version': VERSION}}
    if STATE.get('provider_evidence'):
        report['provider_evidence'] = STATE['provider_evidence']
        if exit_code == 0 and STATE['provider_evidence'].get('fallback_used'):
            report['status'] = 'fallback_success'
    for format in STATE['export']:
        suffix = 'bib' if format == 'bibtex' else format
        path = STATE['output'] / ('catalog-' + STATE['run_id'] + '.' + suffix)
        _atomic_write(path, export_records(records, format).encode('utf-8'))
    _atomic_write(STATE['manifest'], json.dumps(safe_data(report), ensure_ascii=False, indent=2).encode('utf-8'))
    print('Run manifest:', STATE['manifest'])
