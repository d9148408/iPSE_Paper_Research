"""Explicit alternate-provider dispatch with original S2 failure evidence."""
from datetime import datetime, timezone
import json
import re

import research_cli as CLI


def add_arguments(parser, batch=False):
    prefix = 's2-' if batch else ''
    parser.add_argument('--' + prefix + 'anonymous', action='store_true', help='Never send the configured S2 key for this run')
    parser.add_argument('--' + prefix + 'max-attempts', type=int, choices=range(1, 5), default=3, metavar='1..4',
                        help='Total S2 attempts per request, including a 403 anonymous retry (default 3)')
    parser.add_argument('--' + prefix + 'retry-budget', type=int, choices=range(0, 106), default=45, metavar='0..105',
                        help='Maximum S2 backoff sleep per request in seconds (default 45)')
    parser.add_argument('--' + prefix + 'fallback-sources', nargs='+', choices=['arxiv', 'pubmed', 'unpaywall'], default=[],
                        help='Opt-in ordered fallback: query uses arxiv/pubmed; DOI uses unpaywall')


def validate_fallback(parser, sources, doi=False, field=None, sort='relevance', year=None):
    allowed = {'unpaywall'} if doi else {'arxiv', 'pubmed'}
    if any(source not in allowed for source in sources):
        parser.error('S2 fallback sources for this mode: ' + ', '.join(sorted(allowed)))
    if sources and (field or sort != 'relevance'):
        parser.error('S2 fallback cannot preserve field filters or citation ranking; omit fallback or these filters')
    if sources and year and not re.fullmatch(r'\d{4}', year):
        parser.error('S2 fallback accepts a single four-digit year; omit fallback for year ranges')


def failure_record(error):
    import research_common as C
    failure = {'type': type(error).__name__, 'message': C.safe_error(error)}
    if isinstance(error, C.RetryDeferred):
        failure.update(retry_at=error.retry_at, retry_after=error.retry_after)
        if getattr(error, 'origin', None):
            failure['origin'] = error.origin
    return failure


def candidate_source(result):
    names = sorted({s['provider'] for row in result.get('records') or [] for s in row.get('sources', [])})
    return ', '.join(names) or 'the alternate source'


def run_fallback(args, error, partial=False):
    """Try the opted-in alternate sources after S2 failed.

    With partial=True S2 already returned some rows: they stay, the alternate
    source only fills the rest, and the run still ends as an error so that a
    batch retries S2 instead of treating the result as complete.
    """
    import research_common as C
    from paper_research import (execute_job, future_deferral, collect_origin_cooldowns,
                                inherited_origin_cooldowns)
    evidence = CLI.STATE['provider_evidence']
    evidence['s2']['status'] = 'incomplete' if partial else 'failed'
    evidence['s2']['error'] = failure_record(error)
    evidence['s2']['deferred_retries'] = list(C.DEFERRED_RETRIES)
    evidence['fallback_attempts'] = []
    if not args.fallback_sources:
        raise error
    print('S2 failed: ' + C.safe_error(error))
    count = max(1, args.count - len(CLI.STATE.get('records') or [])) if partial else args.count
    request = dict(run_id=CLI.STATE['run_id'] + '-fallback', download=args.download, count=count,
                   version_policy=args.version_policy, max_pdf_mb=args.max_pdf_mb)
    cooldowns = json.loads(args.fallback_cooldowns) if args.fallback_cooldowns else {}
    origin_cooldowns = inherited_origin_cooldowns()
    collect_origin_cooldowns(evidence, origin_cooldowns)
    evidence['origin_cooldowns'] = origin_cooldowns
    candidate = None
    for source in dict.fromkeys(args.fallback_sources):
        attempt = {'source': source}
        evidence['fallback_attempts'].append(attempt)
        if source == 'arxiv' and count > 100:
            attempt.update(status='skipped', reason='ArXiv API supports at most 100 results')
            continue
        deadline = cooldowns.get(source)
        if deadline and datetime.fromisoformat(deadline) > datetime.now(timezone.utc):
            attempt.update(status='deferred', retry_at=deadline)
            continue
        job = {'id': source, 'source': source, 'mode': 'doi' if args.doi else 'query',
               'value': args.doi or args.query, 'origin_cooldowns': dict(origin_cooldowns)}
        if args.year:
            job['extra_arguments'] = ['--year', args.year]
        print('Trying alternate source: ' + source + ' (provider relevance order; not S2 ranking)')
        execute_job(job, request, CLI.STATE['output'] / 'fallback', 90)
        result = job['result']
        result_origins = {}
        collect_origin_cooldowns(result, result_origins)
        collect_origin_cooldowns(result, origin_cooldowns)
        attempt.update(status=job['status'], manifest=job['history'][-1]['manifest'],
                       exit_code=result['exit_code'], record_count=len(result.get('records') or []),
                       error=result.get('error'), deferred_retries=result.get('deferred_retries') or [],
                       origin_cooldowns=result_origins)
        deferred = future_deferral(result)
        if deferred:
            attempt['retry_at'] = deferred['retry_at']
        if result.get('records'):
            if candidate is None:
                candidate = result
            if result['exit_code'] == 0:
                candidate = result
                break
    if candidate:
        CLI.STATE['records'].extend(candidate['records'])
        C.DOWNLOAD_RESULTS.extend(candidate.get('downloads') or [])
        evidence['effective_sources'] = sorted({s['provider'] for row in candidate['records'] for s in row.get('sources', [])})
        if args.save:
            path = CLI.STATE['output'] / ('fallback-' + CLI.STATE['run_id'] + '.json')
            C._atomic_write(path, json.dumps(C.safe_data(candidate['records']), ensure_ascii=False, indent=2).encode('utf-8'))
        if candidate['exit_code'] == 0:
            evidence['fallback_used'] = True
            if partial:
                raise C.ResearchError('S2 results are incomplete; rows from ' + candidate_source(candidate)
                                      + ' were added, and S2 needs another attempt; see provider_evidence')
            print('Alternate source completed; S2 remains failed. See provider_evidence in the run manifest.')
            return
    raise C.ResearchError('S2 failed and no alternate source completed the request; see provider_evidence')
