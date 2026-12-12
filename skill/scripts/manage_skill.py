"""Initialize private config, inspect dependencies, and build/verify a portable archive."""
import argparse
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = '2.2.13'
CORE = ['requests', 'beautifulsoup4', 'arxiv', 'scholarly', 'PyGithub', 'pypdf']


def _home_marker():
    """The home folder as a path prefix, or None when it is too generic to mean
    "this machine" (a container whose HOME is "/")."""
    home = Path.home()
    if home == Path(home.anchor) or len(home.parts) < 2:
        return None
    return re.compile(re.escape(str(home).casefold()) + r'(?![\w.-])')


def package_files(root):
    files = []
    home = _home_marker()
    for path in root.rglob('*'):
        relative = path.relative_to(root)
        if not path.is_file() or '__pycache__' in relative.parts or path.suffix == '.pyc':
            continue
        if relative.as_posix() == 'package-manifest.json':
            continue
        if path.is_symlink():
            raise ValueError('Package cannot contain symlinks')
        allowed = (str(relative) == 'SKILL.md' or relative.parts[0] in {'scripts', 'references', 'agents', 'tests'})
        if not allowed or path.suffix not in {'.py', '.md', '.txt', '.json', '.yaml', '.env'}:
            raise ValueError('Unexpected package file: ' + str(relative))
        # Run evidence holds queries and home-folder paths; it never ships.
        if path.suffix == '.json' and re.fullmatch(r'(?:run|batch|catalog)-.+\.json', path.name):
            raise ValueError('Run evidence cannot enter package; remove it: ' + str(relative))
        if path.suffix == '.env' and relative.as_posix() != 'references/env-template.env':
            raise ValueError('Private environment file cannot enter package')
        text = path.read_text(encoding='utf-8')
        if (home and home.search(text.casefold())) or re.search(r'[A-Za-z]:[\\/](?:Users|MyGit)[\\/]', text):
            raise ValueError('Machine-specific path in: ' + str(relative))
        if path.name == 'env-template.env':
            for line in text.splitlines():
                if line.strip() and not line.lstrip().startswith('#') and '=' in line and line.split('=', 1)[1].strip():
                    raise ValueError('Environment template must have empty values')
        files.append(path)
    # Sort by the archive path text, not Path objects: WindowsPath and PosixPath
    # order differently, and the archive must have the same bytes on every OS.
    return sorted(files, key=lambda p: (p.relative_to(root).as_posix().casefold(), p.relative_to(root).as_posix()))


def verify_archive(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Duplicate archive members')
        for name in names:
            if not name.startswith('ipse-paper-research/') or '..' in Path(name).parts or '\\' in name:
                raise ValueError('Unsafe archive member')
        try:
            record = json.loads(archive.read('ipse-paper-research/package-manifest.json'))
        except KeyError:
            raise ValueError('Archive has no package manifest') from None
        files = record.get('files') if isinstance(record, dict) else None
        if (not isinstance(files, dict) or not isinstance(record.get('version'), str)
                or any(not isinstance(item, dict) or not isinstance(item.get('bytes'), int)
                       or not isinstance(item.get('sha256'), str) for item in files.values())):
            raise ValueError('Invalid package manifest')
        expected = {'ipse-paper-research/' + name for name in record['files']}
        if set(names) != expected | {'ipse-paper-research/package-manifest.json'}:
            raise ValueError('Archive inventory mismatch')
        for name, item in record['files'].items():
            data = archive.read('ipse-paper-research/' + name)
            if len(data) != item['bytes'] or sha256(data).hexdigest() != item['sha256']:
                raise ValueError('Archive hash mismatch: ' + name)
    return {'version': record['version'], 'files': len(record['files']), 'sha256': sha256(path.read_bytes()).hexdigest()}


def _zip_entry(name):
    """Fixed time, Unix origin and 0644 permissions: the same bytes on every OS,
    and files that other users can read after extraction on POSIX systems."""
    info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (0o100644 & 0xFFFF) << 16
    return info


def build_package(output):
    from env_loader import ENV_FILE, _parse_env_line, is_placeholder
    output = output.resolve()
    if output == ROOT or ROOT in output.parents:
        raise ValueError('Write distribution archives outside the installed skill')
    files = package_files(ROOT)
    secrets = []
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding='utf-8-sig').splitlines():
            parsed = _parse_env_line(line)
            if not parsed:
                continue
            # A value the loader cannot use may still be a real secret: scan
            # its raw text, unless it is template text.
            value = parsed[1]
            if value is None:
                value = line.split('=', 1)[1].split(' #', 1)[0].strip().strip('\'"').strip()
                value = '' if is_placeholder(value) else value
            if len(value) >= 6:
                secrets.append(value.encode())
    for path in files:
        if any(value in path.read_bytes() for value in secrets):
            raise ValueError('Private configuration value found in package source: ' + path.name)
    record = {'version': VERSION, 'files': {p.relative_to(ROOT).as_posix(): {'bytes': p.stat().st_size,
              'sha256': sha256(p.read_bytes()).hexdigest()} for p in files}}
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = _zip_entry('ipse-paper-research/' + path.relative_to(ROOT).as_posix())
            archive.writestr(info, path.read_bytes())
        archive.writestr(_zip_entry('ipse-paper-research/package-manifest.json'), json.dumps(record, indent=2).encode())
    return verify_archive(output)


def main():
    from research_cli import tolerate_console_encoding
    tolerate_console_encoding()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init-config', help='Create blank private config only if missing; never overwrite')
    doctor = commands.add_parser('doctor', help='Offline paths/dependencies/config checks; never validate or print keys')
    doctor.add_argument('--check-runtime', action='store_true', help='Check tested dependency pins and module discovery')
    doctor.add_argument('--check-config', action='store_true', help='Check dedicated config encoding, syntax and required field names')
    doctor.add_argument('--capabilities', action='store_true', help='Include provider capabilities and configured/blank states')
    build = commands.add_parser('package')
    build.add_argument('--output', required=True, type=Path)
    verify = commands.add_parser('verify')
    verify.add_argument('archive', type=Path)
    args = parser.parse_args()
    from env_loader import ENV_FILE
    if args.command == 'init-config':
        if ENV_FILE.exists():
            print('Existing config preserved:', ENV_FILE)
        else:
            ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
            with ENV_FILE.open('x', encoding='utf-8') as stream:
                stream.write((ROOT / 'references/env-template.env').read_text(encoding='utf-8'))
            if sys.platform != 'win32':
                ENV_FILE.chmod(0o600)
            print('Blank config created:', ENV_FILE)
    elif args.command == 'doctor':
        versions = {}
        for name in CORE:
            try:
                versions[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                versions[name] = 'missing'
        report = {'skill': str(ROOT), 'version': VERSION, 'python': sys.version,
                  'config': str(ENV_FILE), 'config_exists': ENV_FILE.is_file(), 'dependencies': versions,
                  'network_tested': False, 'key_validity': 'not_tested'}
        failed = 'missing' in versions.values() or not ENV_FILE.is_file()
        if args.check_runtime:
            from research_capabilities import runtime_status
            report['runtime_check'] = runtime_status()
            failed = failed or not report['runtime_check']['ready']
        if args.check_config:
            from research_capabilities import inspect_config
            report['config_check'], _ = inspect_config()
            failed = failed or report['config_check']['state'] != 'ok'
        if args.capabilities:
            from research_capabilities import capabilities
            report['capabilities'] = capabilities()
        print(json.dumps(report,ensure_ascii=False,indent=2))
        return int(failed)
    elif args.command == 'package':
        print(json.dumps(build_package(args.output), indent=2))
    else:
        print(json.dumps(verify_archive(args.archive), indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2)
