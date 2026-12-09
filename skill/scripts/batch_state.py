"""Validate saved batch fields before offline planning or state mutation."""
from datetime import datetime
import re


class InvalidBatch(ValueError):
    pass


def require(condition, field):
    if not condition:
        # Field names come from this module, never from saved values or secrets.
        raise InvalidBatch('Invalid batch manifest: ' + field)


def text(value):
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value


def string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def deadline(value):
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def cooldowns(value, field):
    require(isinstance(value, dict) and all(text(k) and deadline(v) for k, v in value.items()), field)


def validate_result(result, field='job.result'):
    require(isinstance(result, dict), field + ' must be an object')
    if 'exit_code' in result:
        require(type(result['exit_code']) is int, field + '.exit_code must be an integer')
    records = result.get('records', [])
    require(isinstance(records, list), field + '.records must be a list')
    for row in records:
        require(isinstance(row, dict), field + '.records item must be an object')
        for key in ('kind', 'title', 'venue', 'url', 'publication_version'):
            require(isinstance(row.get(key), str), field + '.records.' + key + ' must be text')
        require(row.get('year') is None or type(row['year']) is int, field + '.records.year')
        require(string_list(row.get('authors')), field + '.records.authors')
        require(type(row.get('authors_complete')) is bool, field + '.records.authors_complete')
        require(isinstance(row.get('identifiers'), dict) and all(isinstance(v, str) for v in row['identifiers'].values()), field + '.records.identifiers')
        require(isinstance(row.get('sources'), list) and all(isinstance(s, dict) and text(s.get('provider')) for s in row['sources']), field + '.records.sources')
        require(isinstance(row.get('conflicts'), list) and all(isinstance(c, dict) for c in row['conflicts']), field + '.records.conflicts')
    downloads = result.get('downloads', [])
    require(isinstance(downloads, list), field + '.downloads must be a list')
    for item in downloads:
        require(isinstance(item, dict), field + '.downloads item must be an object')
        if 'success' in item:
            require(type(item['success']) is bool, field + '.downloads.success')
        artifacts = item.get('artifacts', [])
        require(isinstance(artifacts, list) and all(isinstance(a, dict) and text(a.get('artifact')) for a in artifacts), field + '.downloads.artifacts')
    for key in ('error', 'provider_evidence'):
        require(result.get(key) is None or isinstance(result[key], dict), field + '.' + key)
    if (result.get('error') or {}).get('retry_at') is not None:
        require(deadline(result['error']['retry_at']), field + '.error.retry_at')
    evidence = result.get('provider_evidence') or {}
    s2 = evidence.get('s2')
    require(s2 is None or isinstance(s2, dict), field + '.provider_evidence.s2')
    for owner in (result, s2 or {}):
        retries = owner.get('deferred_retries', [])
        require(isinstance(retries, list) and all(isinstance(r, dict) for r in retries), field + '.deferred_retries')
        for retry in retries:
            if retry.get('retry_at') is not None:
                require(deadline(retry['retry_at']), field + '.deferred_retries.retry_at')
    attempts = evidence.get('fallback_attempts', [])
    require(isinstance(attempts, list) and all(isinstance(a, dict) for a in attempts), field + '.fallback_attempts')
    for attempt in attempts:
        if attempt.get('retry_at'):
            require(text(attempt.get('source')) and deadline(attempt['retry_at']), field + '.fallback_attempts.retry_at/source')
    if 'origin_cooldowns' in result:
        cooldowns(result['origin_cooldowns'], field + '.origin_cooldowns')
    return result


def validate_saved_batch(report, sources):
    require(isinstance(report, dict), 'top level must be an object')
    require(type(report.get('schema_version')) is int and report['schema_version'] == 1 and report.get('kind') == 'batch', 'unsupported schema/kind')
    request = report.get('request')
    require(isinstance(request, dict), 'request must be an object')
    component = lambda value: isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]+', value) is not None
    require(component(request.get('run_id')), 'request.run_id')
    require(type(request.get('download')) is bool, 'request.download')
    require(type(request.get('count')) is int and request['count'] > 0, 'request.count')
    require(type(request.get('max_pdf_mb')) is int and 1 <= request['max_pdf_mb'] <= 512, 'request.max_pdf_mb')
    require(request.get('version_policy') in ('any', 'published', 'accepted', 'preprint'), 'request.version_policy')
    require(text(report.get('output_dir')), 'output_dir')
    for key in ('s2_anonymous', 'openalex_anonymous'):
        if key in request:
            require(type(request[key]) is bool, 'request.' + key)
    for key, low, high in (('s2_max_attempts', 1, 4), ('s2_retry_budget', 0, 105)):
        if key in request:
            require(type(request[key]) is int and low <= request[key] <= high, 'request.' + key)
    if 's2_fallback_sources' in request:
        value = request['s2_fallback_sources']
        require(string_list(value) and all(s in ('arxiv', 'pubmed', 'unpaywall') for s in value), 'request.s2_fallback_sources')
    formats = ('json', 'jsonl', 'csv', 'bibtex', 'ris')
    if 'export_formats' in request:
        value = request['export_formats']
        require(string_list(value) and all(f in formats for f in value), 'request.export_formats')
    if 'export_paths' in request:
        value = request['export_paths']
        require(isinstance(value, dict) and all(k in formats and text(v) for k, v in value.items()), 'request.export_paths')
    jobs = report.get('jobs')
    require(isinstance(jobs, list), 'jobs must be a list')
    seen = set()
    for job in jobs:
        require(isinstance(job, dict), 'job must be an object')
        require(component(job.get('id')) and job['id'] not in seen, 'job.id must be a unique path component')
        seen.add(job['id'])
        require(isinstance(job.get('source'), str) and job['source'] in sources, 'job.source')
        require(job.get('mode') in ('query', 'doi') and text(job.get('value')), 'job.mode/value')
        require(job.get('status') in ('pending', 'ok', 'failed'), 'job.status')
        history = job.get('history', [])
        require(isinstance(history, list) and all(isinstance(h, dict) and text(h.get('manifest')) for h in history), 'job.history')
        for entry in history:
            if 'exit_code' in entry:
                require(type(entry['exit_code']) is int, 'job.history.exit_code')
        # Only in-memory fallback jobs carry arguments; saved batches never do.
        require(job.get('extra_arguments', []) == [], 'job.extra_arguments')
        if job.get('result') is not None:
            validate_result(job['result'])
        for key in ('origin_cooldowns', 'fallback_cooldowns'):
            if key in job:
                cooldowns(job[key], 'job.' + key)
        if job.get('s2_not_before') is not None:
            require(deadline(job['s2_not_before']), 'job.s2_not_before')
    if 'origin_cooldowns' in report:
        cooldowns(report['origin_cooldowns'], 'origin_cooldowns')
    return report
