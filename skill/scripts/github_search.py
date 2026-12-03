from research_cli import add_common_arguments, configure_common, capture_records
from research_common import positive_int, safe_get, metadata_records, run_cli, _atomic_write
import argparse
import json
import os
from pathlib import Path

from env_loader import load_env


OUTPUT_DIR = Path('github_repositories')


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
    response.raise_for_status()
    records = [{'kind': 'repository', 'title': row['full_name'], 'url': row['html_url'],
                'abstract': row.get('description') or '', 'stars': row.get('stargazers_count', 0)}
               for row in metadata_records(response.json(), 'items')]
    capture_records(records, 'github_search')
    for row in records:
        print(row['title'], row['url'], 'stars=', row['stars'])
    if args.save:
        _atomic_write(OUTPUT_DIR / 'repositories.json', json.dumps(records, ensure_ascii=False, indent=2).encode())


if __name__ == "__main__":
    run_cli(main)
