"""Offline capabilities and plans. Never probe services or disclose config values."""
import json
import re
import sys
from importlib import metadata, util
from pathlib import Path

from env_loader import CONFIG_KEYS, _parse_env_line


def entry(script, modes, count, fulltext, required=(), optional=(), note=''):
    return dict(script=script, modes=list(modes), count_max=count,
                pdf_download=fulltext, required_settings=list(required),
                optional_settings=list(optional), notes=note)


PROVIDERS = {
    'arxiv': entry('arxiv_download', ('query',), 100, True, note='Official bounded Atom API; preprint PDFs.'),
    'acl': entry('acl_search', ('query',), 100, True, note='Default search covers selected recent venues; not an exhaustive archive search.'),
    'core': entry('core_search', ('query','doi'), 100, True, optional=('CORE_API_KEY',), note='Anonymous API quota is provider-controlled; PDF availability varies.'),
    'elsevier': entry('elsevier_search', ('query','doi'), 25, True, required=('ELSEVIER_API_KEY',), note='Default API requires key; full text additionally requires entitlement. A first-page-only PDF falls back to entitled full-text XML with an HTML reading copy. Standalone --scrapling can search without key.'),
    'ieee': entry('ieee_search', ('query','doi'), 25, True, optional=('IEEE_API_KEY',), note='Public website endpoint without key; configured key selects official search API. DOI lookup remains public. Metadata key does not grant PDF rights.'),
    'pubmed': entry('pubmed_search', ('query',), 100, True, optional=('NCBI_API_KEY','NCBI_EMAIL'), note='Full text only when an accessible PMC/OA route exists; a PMC version without a PDF (such as a TDM author manuscript) is saved as JATS XML with an HTML reading copy. Standalone --pmid supported.'),
    's2': entry('s2_search', ('query','doi'), 1000, True, optional=('S2_API_KEY',), note='Anonymous access is rate limited. Configured key is not proof of acceptance.'),
    'springer': entry('springer_search', ('query','doi'), 50, True, optional=('SPRINGER_API_KEY','SPRINGER_OA_API_KEY','SPRINGER_META_API_KEY'), note='Default query selects configured OA, then Meta, otherwise Crossref; DOI lookup uses Crossref.'),
    'tandf': entry('tandf_search', ('query','doi'), 100, True, optional=('TANDF_API_KEY',), note='Crossref metadata is public; TDM/full-text access depends on article rights.'),
    'wiley': entry('wiley_search', ('query','doi'), 100, True, optional=('WILEY_TDM_TOKEN',), note='Crossref metadata is public; OA access does not validate a TDM token.'),
    'hf': entry('hf_search', ('query',), 50, True, note='Hugging Face discovery with ArXiv PDF links; standalone --daily supported.'),
    'gscholar': entry('gscholar_search', ('query',), 100, True, optional=('SERPAPI_KEY',), note='SerpAPI when configured, otherwise scholarly website access; subject to quota/challenges.'),
    'unpaywall': entry('unpaywall', ('doi',), None, True, required=('UNPAYWALL_EMAIL',), note='No API key; email is required. Only accessible OA locations can yield PDFs.'),
    'github': entry('github_search', ('query',), 100, False, optional=('GITHUB_TOKEN',), note='Repository discovery, not paper full-text retrieval.'),
    'crossref': entry('crossref_search', ('query','doi'), 100, False, optional=('CROSSREF_EMAIL','NCBI_EMAIL','UNPAYWALL_EMAIL'), note='Metadata and PDF-link hints only. Use existing DOI download providers for full text.'),
    'openalex': entry('openalex_search', ('query','doi'), 100, False, optional=('OPENALEX_API_KEY',), note='One page of metadata/OA hints. Anonymous basic queries supported; no cursor harvesting.'),
}
SOURCES = {name: spec['script'] for name, spec in PROVIDERS.items()}
DOI_SOURCES = {name for name, spec in PROVIDERS.items() if 'doi' in spec['modes']}


def inspect_config():
    """Return a public diagnosis and a private values mapping for local planning."""
    from env_loader import ENV_FILE
    values, issues, seen = {}, [], set()
    state = 'ok'
    try:
        lines = ENV_FILE.read_text(encoding='utf-8-sig').splitlines()
    except FileNotFoundError:
        state, lines = 'missing', []
    except (OSError, UnicodeError):
        state, lines = 'unreadable', []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        parsed = _parse_env_line(line)
        if not parsed or not re.fullmatch(r'[A-Z][A-Z0-9_]*', parsed[0]):
            issues.append({'line':number, 'code':'invalid_assignment'})
        elif parsed[0] not in CONFIG_KEYS:
            issues.append({'line':number, 'code':'unknown_setting'})
        else:
            key, value = parsed
            if key in seen:
                issues.append({'line':number, 'code':'duplicate_setting'})
            elif value is None:
                # Placeholder text or an unmatched quote: not loaded, counts as blank.
                issues.append({'line':number, 'code':'unusable_value'})
            seen.add(key)
            # As env_loader.load_env: the first non-empty usable value is the one loaded.
            if value and not values.get(key):
                values[key] = value
            else:
                values.setdefault(key, '')
    # The loader treats an unusable value as blank, so it does not block a plan.
    if any(issue['code'] not in ('unknown_setting', 'unusable_value') for issue in issues) and state == 'ok':
        state = 'invalid'
    return {'path':str(ENV_FILE), 'state':state, 'issues':issues,
            'settings':{key:('configured' if values.get(key) else 'blank') for key in sorted(CONFIG_KEYS)},
            'key_validity':'not_tested'}, values


def runtime_status():
    pins = {}
    for line in Path(__file__).with_name('requirements.txt').read_text(encoding='utf-8').splitlines():
        if '==' in line and not line.lstrip().startswith('#'):
            name, version = line.split('==',1)
            pins[name.strip()] = version.strip()
    imports = {'beautifulsoup4':'bs4', 'PyGithub':'github'}
    dependencies = {}
    for name, expected in pins.items():
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = None
        try:
            present = util.find_spec(imports.get(name,name)) is not None
        except (ImportError, ValueError):
            present = False
        dependencies[name] = dict(installed=installed, tested=expected,
                                  import_found=present, matches_tested=installed==expected)
    return {'python':sys.version.split()[0], 'executable':sys.executable,
            'python_supported':sys.version_info >= (3,11), 'dependencies':dependencies,
            'ready':sys.version_info >= (3,11) and all(d['matches_tested'] and d['import_found'] for d in dependencies.values()),
            'scope':'Offline distribution versions and module discovery; no service or credential validation.'}


def effective_route(source, values, mode='query', anonymous=False):
    if source == 'springer':
        if mode == 'doi': return 'crossref'
        if values.get('SPRINGER_OA_API_KEY') or values.get('SPRINGER_API_KEY'): return 'springer-oa-api'
        if values.get('SPRINGER_META_API_KEY'): return 'springer-meta-api'
        return 'crossref'
    if source == 'gscholar': return 'serpapi' if values.get('SERPAPI_KEY') else 'scholarly'
    if source == 'ieee': return 'ieee-api' if mode=='query' and values.get('IEEE_API_KEY') else 'ieee-public'
    if source in {'wiley','tandf'}: return 'crossref'
    if source in {'s2','openalex'}:
        key = 'S2_API_KEY' if source == 's2' else 'OPENALEX_API_KEY'
        return 'anonymous' if anonymous or not values.get(key) else 'configured-key-unverified'
    return 'default-api'


def capabilities():
    config, values = inspect_config()
    rows = []
    for source, spec in PROVIDERS.items():
        rows.append({'source':source, **spec, 'default_query_route':effective_route(source, values),
                     'missing_required_settings':[k for k in spec['required_settings'] if not values.get(k)],
                     'remote_availability':'not_tested'})
    return {'kind':'capabilities','offline':True,'config':config,'runtime':runtime_status(), 'providers':rows}


def plan(jobs, request, timeout):
    config, values = inspect_config()
    runtime = runtime_status()
    def route_plan(source, mode, value):
        spec = PROVIDERS[source]
        reasons = []
        if config['state'] != 'ok': reasons.append('private_config_'+config['state'])
        if not runtime['ready']: reasons.append('runtime_not_ready')
        missing = [k for k in spec['required_settings'] if not values.get(k)]
        if missing: reasons.append('required_settings_missing')
        if mode not in spec['modes']: reasons.append('lookup_mode_unsupported')
        if mode == 'query' and not str(value).strip(): reasons.append('blank_query')
        if source in {'crossref','openalex'} and request.get('version_policy','any') != 'any':
            reasons.append('metadata_version_policy_unsupported')
        if mode == 'query' and spec['count_max'] and request['count'] > spec['count_max']:
            reasons.append('count_exceeds_supported_maximum')
        if request['download'] and not spec['pdf_download']: reasons.append('pdf_download_unsupported')
        return {'source':source, 'mode':mode, 'value':value,
            'locally_ready':not reasons, 'blocking_reasons':reasons, 'missing_settings':missing,
            'route':effective_route(source,values,mode,request.get(source+'_anonymous',False)),
            'pdf_capability':'conditional_on_accessible_article' if spec['pdf_download'] else 'metadata_only',
            'count_max':spec['count_max'], 'job_time_budget_seconds':timeout,
            'notes':spec['notes']}
    planned = []
    for job in jobs:
        source, mode = job['source'], job['mode']
        row = route_plan(source, mode, job['value'])
        fallback = request.get('s2_fallback_sources',[]) if source == 's2' else []
        row['fallback_sources'] = list(dict.fromkeys(fallback))
        row['fallbacks'] = [route_plan(name, mode, job['value']) for name in row['fallback_sources']]
        # locally_ready describes this primary route. The whole requested plan
        # includes every explicitly selected fallback, even if the primary works.
        row['requested_routes_ready'] = row['locally_ready'] and all(f['locally_ready'] for f in row['fallbacks'])
        planned.append(row)
    result = {'kind':'execution_plan','offline':True,'writes_files':False,
        'remote_availability':'not_tested', 'key_validity':'not_tested',
        'config':config,'runtime':runtime,'jobs':planned,
        'locally_ready':all(j['requested_routes_ready'] for j in planned),
        'requested_jobs':len(planned), 'download_requested':request['download'],
        'doi_fulltext_routes':sorted(name for name, spec in PROVIDERS.items()
                                     if 'doi' in spec['modes'] and spec['pdf_download']),
        'limits':'Local readiness does not establish network availability, key acceptance or full-text rights.'}
    # Queries may coincidentally include a configured value. Keep even those out
    # of plan output; do not export or mutate the values as environment variables.
    secrets = sorted(set(values.values())-{''}, key=len, reverse=True)
    def redact(item):
        if isinstance(item,dict): return {key:redact(value) for key,value in item.items()}
        if isinstance(item,list): return [redact(value) for value in item]
        if isinstance(item,str):
            for secret in secrets: item = item.replace(secret,'[REDACTED]')
        return item
    return redact(result)
