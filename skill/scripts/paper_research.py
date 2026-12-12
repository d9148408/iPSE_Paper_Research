"""Sequential multi-source research, DOI batches, verified resume, and exports."""
import argparse
import contextlib
import copy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

from research_identifiers import normalize_doi
from research_cli import explicit_options, tolerate_console_encoding
from research_records import merge_records, export_records
from s2_fallback import add_arguments, validate_fallback
from process_runner import run_tree
from research_capabilities import SOURCES, DOI_SOURCES, PROVIDERS
from batch_state import InvalidBatch, validate_saved_batch, validate_result

# A week; Windows rejects waits longer than about 49 days.
MAX_JOB_TIMEOUT = 7 * 24 * 3600


def reusable(job, download):
    from research_common import _cached_pdf_record
    result = job.get('result') or {}
    if job.get('status') != 'ok' or result.get('exit_code') != 0:
        return False
    if not download:
        return isinstance(result.get('records'), list)

    def current(artifact):
        # Only a check: nothing is written. A saved result that earlier
        # validation rules decided is not reused; the job runs again instead.
        if artifact.get('artifact_kind') == 'fulltext_xml':
            from elsevier_fulltext import fulltext_record
            record = fulltext_record(Path(artifact['artifact']))
            html = artifact.get('readable_html')
            return (record is not None and not record.get('_judged_again')
                    and isinstance(html, str) and Path(html).is_file()
                    and record['validation'].get('identity_status')
                    == (artifact.get('validation') or {}).get('identity_status'))
        record = _cached_pdf_record(Path(artifact['artifact']))
        return (record is not None and not record.get('_judged_again')
                and record['validation'].get('identity_status')
                == (artifact.get('validation') or {}).get('identity_status'))

    downloads = result.get('downloads') or []
    return bool(downloads) and all(d.get('success') and d.get('artifacts') and
        all(current(a) for a in d['artifacts']) for d in downloads)


def write_manifest(path, report):
    from research_common import _atomic_write, safe_data
    report['updated_at'] = datetime.now(timezone.utc).isoformat()
    report['records'] = merge_records([record for job in report['jobs'] for record in (job.get('result') or {}).get('records', [])])
    _atomic_write(path, json.dumps(safe_data(report), ensure_ascii=False, indent=2).encode())


def future_deferral(result):
    s2 = (result.get('provider_evidence') or {}).get('s2')
    candidates = list((s2 if s2 is not None else result).get('deferred_retries') or [])
    if (result.get('error') or {}).get('retry_at'):
        candidates.append(result['error'])
    future = []
    for item in candidates:
        # New manifests carry origin scope. A PDF CDN delay must not disable
        # unrelated metadata hosts used by the same provider.
        if item.get('origin'):
            continue
        try:
            when = datetime.fromisoformat(item['retry_at'])
            if when.tzinfo and when > datetime.now(timezone.utc):
                future.append((when, item))
        except (KeyError, ValueError, TypeError):
            continue
    if future:
        return {'message': 'Source deferred by provider rate limit', 'retry_at': max(future, key=lambda pair: pair[0])[1]['retry_at']}
    return None


def collect_fallback_cooldowns(result, cooldowns):
    for attempt in (result.get('provider_evidence') or {}).get('fallback_attempts', []):
        origins = {}
        collect_origin_cooldowns(attempt, origins)
        if origins:
            continue
        deadline = attempt.get('retry_at')
        if deadline and deadline > cooldowns.get(attempt['source'], ''):
            cooldowns[attempt['source']] = deadline


def collect_origin_cooldowns(result, cooldowns):
    """Merge explicit origin evidence, including nested fallback results."""
    def merge(origin, deadline):
        try:
            parsed = urlsplit(origin)
            if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.path not in {'', '/'} or parsed.query or parsed.fragment:
                return
            host = parsed.hostname.lower()
            host = '[' + host + ']' if ':' in host else host
            origin = f"{parsed.scheme}://{host}:{parsed.port or (443 if parsed.scheme == 'https' else 80)}"
            when = datetime.fromisoformat(deadline)
            if when.tzinfo is None:
                return
            previous = cooldowns.get(origin)
            if not previous or datetime.fromisoformat(previous) < when:
                cooldowns[origin] = when.isoformat()
        except (ValueError, TypeError, AttributeError):
            return
    def visit(item):
        if isinstance(item, dict):
            if item.get('origin') and item.get('retry_at'):
                merge(item['origin'], item['retry_at'])
            if isinstance(item.get('origin_cooldowns'), dict):
                for origin, deadline in item['origin_cooldowns'].items():
                    merge(origin, deadline)
            for key, value in item.items():
                if key not in {'origin_cooldowns', 'records', 'provider_record'}:
                    visit(value)
        elif isinstance(item, list):
            for value in item:
                visit(value)
    visit(result)


def inherited_origin_cooldowns():
    cooldowns = {}
    try:
        values = json.loads(os.environ.get('IPSE_ORIGIN_COOLDOWNS', '{}'))
    except (ValueError, TypeError):
        values = {}
    collect_origin_cooldowns({'origin_cooldowns': values}, cooldowns)
    return cooldowns


def configure_exports(request, manifest, requested=None, legacy=False):
    """Resume refreshes saved destinations; explicit formats are additive."""
    def default_path(format):
        suffix = 'bib' if format == 'bibtex' else format
        path = manifest.with_suffix('.' + suffix)
        if suffix == 'json' or path == manifest:
            path = manifest.with_name(manifest.stem + '-catalog.' + suffix)
        return str(path)
    formats = list(request.get('export_formats') or [])
    paths = dict(request.get('export_paths') or {})
    if legacy and not formats:
        # Schema-v1 manifests predate export metadata. Recover only the known
        # sibling export names, and retain the historical default JSON output.
        formats = ['json'] + [f for f in ('jsonl', 'csv', 'bibtex', 'ris') if Path(default_path(f)).is_file()]
    formats = list(dict.fromkeys(formats + list(requested or []))) or ['json']
    for format in formats:
        paths.setdefault(format, default_path(format))
    request.update(export_formats=formats, export_paths={f: paths[f] for f in formats})


def relocate(report, manifest, requested, parser):
    """Resume a batch whose folder was moved or renamed since it was saved.

    Saved paths are absolute. Export files always stand beside the manifest,
    so their one common folder shows where the manifest was; when that folder
    no longer exists, the paths under it move with the manifest. A folder that
    still exists is never replaced: a manifest naming one is refused as before,
    so it cannot direct writes elsewhere. An output folder kept apart is named
    with --output-dir, which may differ from the saved one only once that one
    no longer exists.
    """
    request = report['request']
    saved_output = Path(report['output_dir'])
    moves = []
    parents = {Path(path).parent for path in (request.get('export_paths') or {}).values()}
    if len(parents) == 1:
        old = parents.pop()
        if not old.exists() and old.resolve() != manifest.parent:
            moves.append((old, manifest.parent))

    def moved(path):
        for old, new in moves:
            try:
                return new / Path(path).relative_to(old)
            except ValueError:
                continue
        return Path(path)

    output = moved(saved_output)
    saved_pdfs = any(row.get('success') and row.get('artifacts')
                     for job in report['jobs'] for row in (job.get('result') or {}).get('downloads') or [])
    if requested and requested != output.resolve():
        if output.exists():
            parser.error('Resume must use the original output directory')
        moves.append((saved_output, requested))
        output = requested
    elif saved_pdfs and not output.exists():
        # Running on would download every saved PDF again into the old place.
        parser.error(f'The saved output directory no longer exists: {output}. '
                     'If it was moved, pass its new location with --output-dir')
    if not moves:
        return
    # The most specific folder wins when one lies inside the other.
    moves.sort(key=lambda pair: len(pair[0].parts), reverse=True)

    def visit(item):
        if isinstance(item, dict):
            for key in ('artifact', 'manifest', 'readable_html'):
                if isinstance(item.get(key), str) and Path(item[key]).is_absolute():
                    item[key] = str(moved(item[key]))
            for value in item.values():
                visit(value)
        elif isinstance(item, list):
            for value in item:
                visit(value)

    report['output_dir'] = str(output)
    request['export_paths'] = {f: str(moved(path)) for f, path in (request.get('export_paths') or {}).items()}
    for job in report['jobs']:
        visit(job)
    at = datetime.now(timezone.utc).isoformat()
    report.setdefault('relocations', []).extend(
        {'from': str(old), 'to': str(new), 'at': at} for old, new in moves)


def share_cooldowns(blocked_sources, fallback_cooldowns):
    """One provider deadline applies to both direct jobs and fallback jobs."""
    for source, blocked in blocked_sources.items():
        if blocked['retry_at'] > fallback_cooldowns.get(source, ''):
            fallback_cooldowns[source] = blocked['retry_at']
    for source, deadline in fallback_cooldowns.items():
        if deadline > blocked_sources.get(source, {}).get('retry_at', ''):
            blocked_sources[source] = {'message': 'Source deferred by provider rate limit', 'retry_at': deadline}


def keep_earlier(previous, result):
    """A retry that fails must not erase what an earlier attempt retrieved."""
    if not previous:
        return result

    def s2_status(value):
        return ((value.get('provider_evidence') or {}).get('s2') or {}).get('status')

    if result.get('exit_code') == 0:
        # Rows from an alternate source do not complete a job whose S2 search
        # stopped part-way, e.g. when this attempt waited out an S2 deadline.
        if s2_status(previous) != 'incomplete' or s2_status(result) == 'ok':
            return result
        result = {**result, 'exit_code': 2, 'error': {
            'type': 'IncompleteSource', 'message': 'S2 results remain incomplete; earlier S2 rows are kept'}}
    old, new = previous.get('records') or [], result.get('records') or []
    if old:
        merged = merge_records(copy.deepcopy(new + old))
        if len(merged) > len(new):
            result = {**result, 'records': merged, 'records_from_earlier_attempt': True}

    def article(row):
        return row.get('requested_id'), row.get('title')

    new = result.get('downloads') or []
    done = {article(row) for row in new if row.get('success')}
    kept = [row for row in previous.get('downloads') or []
            if row.get('success') and article(row) not in done
            # A file deleted since then is not an earlier success any more.
            and all(Path(item['artifact']).is_file() for item in row.get('artifacts') or [])]
    if kept:
        saved = {article(row) for row in kept}
        result = {**result, 'downloads': kept + [row for row in new if article(row) not in saved],
                  'downloads_from_earlier_attempt': True}
    return result


def next_evidence(job, request, output):
    """Preserve uncheckpointed child evidence and reserve the next unused name.

    An orphan is not a committed successful parent job. Retain usable metadata
    and retry deadlines as interrupted evidence, then let normal resume retry.
    """
    attempt = len(job.get('history', [])) + 1
    evidence = output / 'runs' / request['run_id'] / f"{job['id']}-{attempt}.json"
    while any(p.exists() or p.is_symlink() for p in (evidence, evidence.with_suffix('.log'))):
        try:
            partial = json.loads(evidence.read_text(encoding='utf-8'))
            validate_result(partial)
        except (OSError, ValueError, RecursionError):  # RecursionError: absurdly nested JSON
            partial = {}
        job.setdefault('history', []).append({'manifest': str(evidence), 'exit_code': 2,
            'status': 'interrupted', 'observed_exit_code': partial.get('exit_code')})
        # Keep source/origin deadlines even when a subsequent orphan contains
        # no useful data. Do not adopt orphan exit 0 as committed success.
        origins = {}
        previous = job.get('result') or {}
        collect_origin_cooldowns(previous, origins)
        collect_origin_cooldowns(partial, origins)
        deferred = [item for item in (future_deferral(previous), future_deferral(partial)) if item]
        failure = {'type': 'InterruptedJob', 'message': 'Uncheckpointed child evidence preserved; retry required'}
        if deferred:
            failure['retry_at'] = max(item['retry_at'] for item in deferred)
        fallback = {}
        collect_fallback_cooldowns(previous, fallback)
        collect_fallback_cooldowns(partial, fallback)
        result = {**partial, 'exit_code': 2, 'status': 'interrupted',
            'records': partial.get('records', []), 'downloads': partial.get('downloads', []),
            'origin_cooldowns': origins, 'error': failure}
        if fallback:
            pe = dict(result.get('provider_evidence') or {})
            pe['fallback_attempts'] = [{'source': s, 'retry_at': t} for s, t in fallback.items()]
            result['provider_evidence'] = pe
        job.update(status='failed', result=keep_earlier(previous, result))
        attempt += 1
        evidence = evidence.with_name(f"{job['id']}-{attempt}.json")
    return evidence


def execute_job(job, request, output, timeout):
    from research_common import _atomic_write, safe_error
    evidence = next_evidence(job, request, output)
    command = [sys.executable, '-X', 'utf8', str(Path(__file__).with_name(SOURCES[job['source']] + '.py')),
               '--output-dir', str(output / job['source']), '--manifest', str(evidence),
               '--version-policy', request['version_policy'], '--max-pdf-mb', str(request['max_pdf_mb'])]
    command += ['--doi', job['value']] if job['mode'] == 'doi' else ['--query=' + job['value'], '-n', str(request['count'])]
    command += job.get('extra_arguments', [])
    if job['source'] == 's2':
        if request.get('s2_anonymous'):
            command.append('--anonymous')
        command += ['--max-attempts', str(request.get('s2_max_attempts', 3)),
                    '--retry-budget', str(request.get('s2_retry_budget', 45))]
        if request.get('s2_fallback_sources'):
            command += ['--fallback-sources', *request['s2_fallback_sources']]
        if job.get('s2_not_before'):
            command += ['--not-before', job['s2_not_before']]
        if job.get('fallback_cooldowns'):
            command += ['--fallback-cooldowns', json.dumps(job['fallback_cooldowns'])]
    if request['download']:
        command.append('--download')
    if job['source'] == 'openalex' and request.get('openalex_anonymous'):
        command.append('--anonymous')
    origins = inherited_origin_cooldowns()
    collect_origin_cooldowns({'origin_cooldowns': job.get('origin_cooldowns', {})}, origins)
    # Unbuffered, so that a job stopped at its time limit still leaves its output in the log.
    child_env = dict(os.environ, IPSE_ORIGIN_COOLDOWNS=json.dumps(origins), PYTHONUNBUFFERED='1')
    # One job that cannot start, or whose child leaves unusable evidence, fails
    # alone: the batch goes on, and a resume retries it like any other failure.
    try:
        completed = run_tree(command, timeout=timeout, env=child_env)
        log = safe_error(completed.stdout + '\n' + completed.stderr)
        # The log is for inspection; failing to keep it must not discard the result.
        with contextlib.suppress(OSError):
            _atomic_write(evidence.with_suffix('.log'), log.encode('utf-8'))
        if evidence.exists():
            # Validated now, as a resume would, so that a saved batch stays resumable.
            result = validate_result(json.loads(evidence.read_text(encoding='utf-8')))
            if type(result.get('exit_code')) is not int:
                raise InvalidBatch('Invalid batch manifest: job.result.exit_code is missing')
        else:
            result = {'exit_code': completed.returncode or 2, 'records': [], 'downloads': [],
                      'error': {'message': 'Child produced no run manifest; inspect log'}}
        if completed.returncode:
            result['exit_code'] = completed.returncode
    except subprocess.TimeoutExpired as error:
        def text(value):
            return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else value or ''
        with contextlib.suppress(OSError):
            _atomic_write(evidence.with_suffix('.log'), safe_error(text(error.stdout) + '\n' + text(error.stderr)).encode('utf-8'))
        # Preserve already-written evidence without treating an incomplete job as
        # successful. The child file remains intact for inspection and retries.
        try:
            partial = validate_result(json.loads(evidence.read_text(encoding='utf-8'))) if evidence.exists() else {}
        except (ValueError, OSError, RecursionError):
            partial = {}
        result = {**partial, 'exit_code': 2, 'status': 'timeout',
                  'records': partial.get('records', []), 'downloads': partial.get('downloads', []),
                  'error': {'type': 'TimeoutExpired', 'message': 'Job exceeded time budget; process tree stopped',
                            'timeout_seconds': timeout, 'partial_evidence_preserved': bool(partial)}}
    except (OSError, ValueError, RecursionError) as error:
        # ValueError covers unreadable JSON and InvalidBatch.
        result = {'exit_code': 2, 'records': [], 'downloads': [],
                  'error': {'type': type(error).__name__,
                            'message': 'Job could not run, or its run manifest is unreadable or invalid (see '
                                       + evidence.name + '): ' + safe_error(error)}}
    job.setdefault('history', []).append({'manifest': str(evidence), 'exit_code': result['exit_code']})
    job['result'] = keep_earlier(job.get('result'), result)
    # keep_earlier can turn a child's exit 0 into a failure (S2 still incomplete).
    job['status'] = 'ok' if job['result']['exit_code'] == 0 else 'failed'


def _parse_arguments(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('-q', '--query')
    mode.add_argument('--doi')
    mode.add_argument('--doi-list', help='One DOI per line; use - for stdin; blank and # lines ignored')
    parser.add_argument('--source', nargs='+', choices=sorted(SOURCES))
    parser.add_argument('-n', '--count', type=int, default=5)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--output-dir')
    parser.add_argument('--manifest')
    parser.add_argument('--resume', help='Resume the exact request saved in this batch manifest')
    parser.add_argument('--retry-failed', action='store_true', help='With --resume, run only failed jobs')
    parser.add_argument('--export', nargs='+', choices=['json', 'jsonl', 'csv', 'bibtex', 'ris'], default=['json'])
    parser.add_argument('--version-policy', choices=['any', 'published', 'accepted', 'preprint'], default='any')
    parser.add_argument('--max-pdf-mb', type=int, default=100)
    parser.add_argument('--job-timeout', type=int, default=300)
    parser.add_argument('--plan', action='store_true', help='Offline JSON execution plan; no jobs, output files or network')
    parser.add_argument('--capabilities', action='store_true', help='Offline JSON capability/config/runtime inventory')
    parser.add_argument('--openalex-anonymous', action='store_true', help='Do not send a configured OpenAlex key')
    add_arguments(parser, batch=True)
    args = parser.parse_args(argv)
    explicit = explicit_options(parser, argv)
    return parser, args, explicit


def main(argv=None):
    return _run_request(*_parse_arguments(argv))


@contextlib.contextmanager
def batch_lock(manifest):
    """Hold <manifest>.lock for the whole run: one process per batch manifest.

    Two runs of one batch would both execute every job and overwrite each
    other's evidence. The OS releases the lock if the process dies.
    """
    path = manifest.with_name(manifest.name + '.lock')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError('Another process is running this batch: ' + manifest.name) from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _run_request(parser, args, explicit):
    with contextlib.ExitStack() as stack:
        return _run_locked(parser, args, explicit, stack)


def _run_locked(parser, args, explicit, stack):
    if args.capabilities:
        if args.query or args.doi or args.doi_list or args.resume or args.plan:
            parser.error('--capabilities is an inventory command; omit lookup/resume/plan')
        from research_capabilities import capabilities
        print(json.dumps(capabilities(),ensure_ascii=False,indent=2))
        return 0
    if args.count < 1 or not 1 <= args.job_timeout <= MAX_JOB_TIMEOUT or not 1 <= args.max_pdf_mb <= 512:
        parser.error(f'Counts must be positive; --job-timeout must be 1..{MAX_JOB_TIMEOUT} seconds; '
                     'max-pdf-mb must be 1..512')
    if args.retry_failed and not args.resume:
        parser.error('--retry-failed requires --resume')
    if args.resume:
        if explicit & {'--version-policy', '--max-pdf-mb', '-n', '--count', '--s2-anonymous', '--s2-max-attempts', '--s2-retry-budget', '--s2-fallback-sources', '--openalex-anonymous'}:
            parser.error('Resume uses saved policy/count/size; start a new batch to change them')
        if args.query or args.doi or args.doi_list or args.source or args.download or args.manifest:
            parser.error('--resume uses the saved request; omit new lookup/source/download/manifest arguments')
        manifest = Path(args.resume).resolve()
        # A mistyped path must not leave folders or a lock file behind.
        if not args.plan and manifest.is_file():
            stack.enter_context(batch_lock(manifest))
        report = validate_saved_batch(json.loads(manifest.read_text(encoding='utf-8')), SOURCES)
        request = report['request']
        relocate(report, manifest, Path(args.output_dir).resolve() if args.output_dir else None, parser)
        for format, saved in (request.get('export_paths') or {}).items():
            # A manifest is data: it may not direct writes to arbitrary files.
            target, suffix = Path(saved).resolve(), '.bib' if format == 'bibtex' else '.' + format
            if target.parent != manifest.parent or target.suffix.lower() != suffix or target == manifest:
                raise InvalidBatch(f'Invalid batch manifest: request.export_paths must name {suffix} files beside the manifest')
        output = Path(report['output_dir'])
    else:
        if not (args.query or args.doi or args.doi_list):
            parser.error('Choose --query, --doi, --doi-list, or --resume')
        mode_name = 'query' if args.query else 'doi'
        sources = list(dict.fromkeys(args.source or (['arxiv', 'pubmed', 's2'] if args.query else ['unpaywall'])))
        if not args.plan and args.query is not None and not args.query.strip():
            parser.error('Query cannot be blank')
        if not args.plan and args.version_policy != 'any' and any(s in {'crossref','openalex'} for s in sources):
            parser.error('Crossref/OpenAlex metadata routes require --version-policy any')
        if not args.plan and mode_name == 'doi' and any(s not in DOI_SOURCES for s in sources):
            parser.error('DOI batches support: ' + ', '.join(sorted(DOI_SOURCES)))
        if not args.plan and mode_name == 'query' and 'unpaywall' in sources:
            parser.error('Unpaywall requires DOI mode')
        if any(arg.startswith('--s2-') for arg in explicit) and 's2' not in sources:
            parser.error('S2 options require s2 in --source')
        if not args.plan:
            validate_fallback(parser, args.s2_fallback_sources, mode_name == 'doi')
        if args.openalex_anonymous and 'openalex' not in sources:
            parser.error('--openalex-anonymous requires openalex in --source')
        if not args.plan and args.download and any(not PROVIDERS[s]['pdf_download'] for s in sources):
            parser.error('Selected metadata-only source has no PDF route: ' + ', '.join(s for s in sources if not PROVIDERS[s]['pdf_download']))
        if not args.plan and mode_name == 'query' and any(PROVIDERS[s]['count_max'] and args.count > PROVIDERS[s]['count_max'] for s in sources):
            parser.error('Count exceeds a selected source limit; use --plan or --capabilities for limits')
        if args.doi_list:
            content = sys.stdin.read() if args.doi_list == '-' else Path(args.doi_list).read_text(encoding='utf-8-sig')
            values = [normalize_doi(v) for v in content.splitlines() if v.strip() and not v.strip().startswith('#')]
        else:
            values = [args.query] if args.query else [normalize_doi(args.doi)]
        values = list(dict.fromkeys(values))
        if not values:
            parser.error('Input list is empty')
        if mode_name == 'doi':
            import re
            if any(not re.fullmatch(r'10\.\d{4,9}/\S+', v) for v in values):
                parser.error('Each DOI must have the form 10.<registrant>/<suffix>')
        output = Path(args.output_dir or 'paper_results').resolve()
        run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
        manifest = Path(args.manifest).resolve() if args.manifest else output / ('batch-' + run_id + '.json')
        if manifest.exists() and not args.plan:
            parser.error('Manifest exists; use --resume or choose another path')
        if not args.plan:
            stack.enter_context(batch_lock(manifest))
            # Another run may have created it before this one took the lock.
            if manifest.exists():
                parser.error('Manifest exists; use --resume or choose another path')
        request = {'run_id': run_id, 'download': args.download, 'count': args.count, 'version_policy': args.version_policy, 'max_pdf_mb': args.max_pdf_mb}
        request.update(s2_anonymous=args.s2_anonymous, s2_max_attempts=args.s2_max_attempts,
                       s2_retry_budget=args.s2_retry_budget, s2_fallback_sources=list(dict.fromkeys(args.s2_fallback_sources)))
        request['openalex_anonymous'] = args.openalex_anonymous
        jobs = [{'id': sha256(json.dumps([s, mode_name, v]).encode()).hexdigest()[:16],
                 'source': s, 'mode': mode_name, 'value': v, 'status': 'pending'} for v in values for s in sources]
        report = {'schema_version': 1, 'kind': 'batch', 'request': request, 'output_dir': str(output), 'jobs': jobs}
    configure_exports(request, manifest, args.export if not args.resume or '--export' in explicit else None,
                      legacy=bool(args.resume))
    if args.plan:
        from research_capabilities import plan
        result = plan(report['jobs'],request,args.job_timeout)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result['locally_ready'] else 2
    if args.resume:
        # Reconcile before cooldown collection and retry-failed filtering. Plan
        # stays read-only and does not inspect or mutate child attempt state.
        for job in report['jobs']:
            next_evidence(job, request, output)
    from research_common import SETTINGS
    SETTINGS.update(version_policy=request['version_policy'], max_bytes=request['max_pdf_mb'] * 1024 * 1024)
    blocked_sources = {}
    fallback_cooldowns = {}
    origin_cooldowns = inherited_origin_cooldowns()
    collect_origin_cooldowns({'origin_cooldowns': report.get('origin_cooldowns', {})}, origin_cooldowns)
    for job in report['jobs']:
        collect_origin_cooldowns(job.get('result') or {}, origin_cooldowns)
        collect_fallback_cooldowns(job.get('result') or {}, fallback_cooldowns)
        deferred = future_deferral(job.get('result') or {})
        if deferred:
            old = blocked_sources.get(job['source'])
            if not old or old['retry_at'] < deferred['retry_at']:
                blocked_sources[job['source']] = deferred
    share_cooldowns(blocked_sources, fallback_cooldowns)
    report['origin_cooldowns'] = origin_cooldowns
    write_manifest(manifest, report)
    for job in report['jobs']:
        if args.retry_failed and job['status'] != 'failed':
            continue
        if reusable(job, request['download']):
            continue
        blocked = blocked_sources.get(job['source'])
        if blocked and datetime.fromisoformat(blocked['retry_at']) <= datetime.now(timezone.utc):
            blocked = None
        can_fallback = job['source'] == 's2' and request.get('s2_fallback_sources')
        if blocked and not can_fallback:
            job.update(status='failed', result=keep_earlier(job.get('result'), {
                       'exit_code': 2, 'records': [], 'downloads': [],
                       'error': blocked_sources[job['source']]}))
        else:
            job['origin_cooldowns'] = dict(origin_cooldowns)
            if job['source'] == 's2':
                job['s2_not_before'] = blocked['retry_at'] if blocked else None
                job['fallback_cooldowns'] = dict(fallback_cooldowns)
            execute_job(job, request, output, args.job_timeout)
            collect_origin_cooldowns(job['result'], origin_cooldowns)
            collect_fallback_cooldowns(job['result'], fallback_cooldowns)
            error = future_deferral(job['result'])
            if error:
                blocked_sources[job['source']] = error
        share_cooldowns(blocked_sources, fallback_cooldowns)
        write_manifest(manifest, report)
        print(job['source'], job['value'], job['status'])
    for format in request['export_formats']:
        export_path = Path(request['export_paths'][format])
        from research_common import _atomic_write
        _atomic_write(export_path, export_records(report['records'], format).encode('utf-8'))
    print('Batch manifest:', manifest)
    return 0 if all(job['status'] == 'ok' for job in report['jobs']) else 3


def cli(argv=None):
    tolerate_console_encoding()
    # Use argparse's resolved mode for both loading and error handling. Accepted
    # abbreviations must keep offline inspection independent of config/deps.
    parser, args, explicit = _parse_arguments(argv)
    offline = args.plan or args.capabilities
    from env_loader import load_env
    try:
        if not offline:
            load_env()
        return _run_request(parser, args, explicit)
    except InvalidBatch as error:
        print(str(error), file=sys.stderr)
        return 2
    except (RuntimeError, OSError, ValueError) as error:
        if offline:
            print('Offline inspection failed: '+type(error).__name__,file=sys.stderr)
        else:
            from research_common import safe_error
            print(safe_error(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(cli())
