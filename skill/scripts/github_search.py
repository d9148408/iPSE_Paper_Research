from provider_metadata import items as metadata_items, parse_items, field, title as metadata_title
from research_cli import add_common_arguments, configure_common, capture_records
from research_common import (positive_int, safe_get, metadata_records, run_cli, _atomic_write,
                             RetryDeferred, ResearchError)
from research_cli import STATE
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

from env_loader import load_env


OUTPUT_DIR = Path('github_repositories')


def _parse_repository(row):
    return {'kind': 'repository', 'title': metadata_title(row, 'full_name'),
            'url': field(row, 'html_url', str, ''), 'abstract': field(row, 'description', str, ''),
            'stars': field(row, 'stargazers_count', (int, float), 0), 'provider_record': row}


def _rate_limit(response):
    """GitHub answers an exhausted quota with 403 (or 429) and a reset time."""
    headers = response.headers
    if response.status_code not in (403, 429) or not (
            headers.get('X-RateLimit-Remaining') == '0' or headers.get('Retry-After')):
        return
    try:
        seconds = float(headers['Retry-After'])
    except (KeyError, TypeError, ValueError):
        try:
            seconds = float(headers['X-RateLimit-Reset']) - time.time()
        except (KeyError, TypeError, ValueError):
            seconds = 60.0
    raise RetryDeferred(max(1.0, seconds), 'GitHub rate limit reached', origin='https://api.github.com')


def save_path(query):
    """One file per query, so a second search does not replace the first."""
    slug = re.sub(r'[^\w.-]+', '_', query, flags=re.UNICODE).strip('._')[:40] or 'query'
    return OUTPUT_DIR / f'repositories-{slug}-{hashlib.sha256(query.encode()).hexdigest()[:8]}.json'


def main() -> None:
    parser = argparse.ArgumentParser(description='Find paper-related GitHub repositories.')
    parser.add_argument('-q', '--query', required=True)
    parser.add_argument('-n', '--count', type=positive_int, default=10)
    parser.add_argument('--save', '--save-json', action='store_true')
    add_common_arguments(parser)
    args = parser.parse_args()
    if args.count > 100:
        parser.error('GitHub count must be <= 100')
    configure_common(args, globals())
    load_env()
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'ipse-paper-research/2.0'}
    if os.environ.get('GITHUB_TOKEN'):
        headers['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
    response = safe_get('https://api.github.com/search/repositories', params={'q': args.query, 'per_page': args.count}, headers=headers)
    _rate_limit(response)
    response.raise_for_status()
    payload = response.json()
    records = parse_items(metadata_items(payload, 'items'), _parse_repository, 'github_search')
    capture_records(records, 'github_search')
    for row in records:
        print(row['title'], row['url'], 'stars=', row['stars'])
    if args.save:
        path = save_path(args.query)
        _atomic_write(path, json.dumps(records, ensure_ascii=False, indent=2).encode())
        print('Saved:', path)
    # GitHub stops a slow search early and says so; the list may miss matches.
    if isinstance(payload, dict) and payload.get('incomplete_results') is True:
        message = 'GitHub search timed out before covering every repository; results are incomplete'
        if STATE:
            STATE.setdefault('provider_evidence', {}).setdefault('github', {})['incomplete'] = message
        raise ResearchError(message)


if __name__ == "__main__":
    run_cli(main)
