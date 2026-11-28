"""Build and offline-test a native CPython wheelhouse in Datus bundle format v1."""

from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import venv
import zipfile
from email.parser import Parser
from pathlib import Path

from packaging.tags import platform_tags, sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename


def native_target() -> str:
    system = {'Linux': 'linux', 'Darwin': 'macos', 'Windows': 'windows'}[platform.system()]
    architecture = {'amd64': 'x86_64', 'x86_64': 'x86_64', 'arm64': 'arm64', 'aarch64': 'arm64'}[platform.machine().lower()]
    return f'{system}-{architecture}'


def local_constraints(links: Path, main_wheel: Path, output: Path) -> Path:
    """Prefer the exact workspace commit over potentially newer PyPI packages."""
    main_name = parse_wheel_filename(main_wheel.name)[0]
    requirements = []
    for wheel in sorted(links.glob('*.whl')):
        name = parse_wheel_filename(wheel.name)[0]
        if name != main_name:
            requirements.append(f'{name} @ {wheel.resolve().as_uri()}\n')
    output.write_text(''.join(requirements))
    return output


def wheel_metadata(wheel: Path) -> dict:
    with zipfile.ZipFile(wheel) as archive:
        metadata_path = next(name for name in archive.namelist() if name.endswith('.dist-info/METADATA'))
        metadata = Parser().parsestr(archive.read(metadata_path).decode())
        entries = configparser.ConfigParser()
        entries.optionxform = str
        entries.read_string(archive.read(metadata_path.removesuffix('METADATA') + 'entry_points.txt').decode())
        plugins = dict(entries['datus.plugins'])
        if len(plugins) != 1:
            raise ValueError('Expected exactly one datus.plugins entry point')
        name, module = next(iter(plugins.items()))
        if ':' in module or module.replace('.', '/') + '/datus-plugin.yml' not in archive.namelist():
            raise ValueError('Expected a module entry point with a bundled datus-plugin.yml')
    return {
        'name': name, 'distribution': metadata['Name'], 'version': metadata['Version'],
        'wheel': wheel.name, 'entry_point': module,
    }


def write_bundle(main_wheel: Path, wheels: Path, output: Path, target: str) -> Path:
    plugin = wheel_metadata(main_wheel)
    supported = set(sys_tags())
    records = []
    for wheel in sorted(wheels.glob('*.whl')):
        _, _, _, tags = parse_wheel_filename(wheel.name)
        if not tags.intersection(supported):
            raise ValueError(f'Wheel is incompatible with this runner: {wheel.name}')
        records.append({
            'file': wheel.name, 'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest(),
            'role': 'plugin' if wheel.name == main_wheel.name else 'dependency',
        })
    if not any(record['role'] == 'plugin' for record in records):
        raise ValueError('Wheelhouse does not contain the plugin wheel')
    manifest = {
        'format': 'datus-plugin-bundle', 'format_version': 1,
        'builder': 'Datus-Plugins/releases', 'bundle_deps': True, 'plugin': plugin,
        # Dependencies can contain CPython ABI-specific wheels.
        'compat': {
            'requires_python': f'=={sys.version_info.major}.{sys.version_info.minor}.*',
            'platform': next(platform_tags()),
        },
        'wheels': records,
    }
    output.mkdir(parents=True, exist_ok=True)
    python_tag = f'cp{sys.version_info.major}{sys.version_info.minor}'
    bundle = output / f"{plugin['distribution']}-{plugin['version']}-{python_tag}-{target}.zip"
    with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('datus-bundle.json', json.dumps(manifest, indent=2) + '\n')
        for record in records:
            archive.write(wheels / record['file'], f"wheels/{record['file']}")
    return bundle


def verify_offline(bundle: Path, directory: Path) -> None:
    """Install the actual archive in an isolated venv without using an index."""
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read('datus-bundle.json'))
        wheels = directory / 'extracted' / 'wheels'
        wheels.mkdir(parents=True)
        for record in manifest['wheels']:
            data = archive.read(f"wheels/{record['file']}")
            if hashlib.sha256(data).hexdigest() != record['sha256']:
                raise ValueError(f"Checksum mismatch: {record['file']}")
            (wheels / record['file']).write_bytes(data)
    environment = directory / 'verify-venv'
    venv.EnvBuilder(with_pip=True, symlinks=os.name != 'nt').create(environment)
    python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    subprocess.run([
        str(python), '-m', 'pip', '--isolated', 'install', '--no-index',
        '--find-links', str(wheels), str(wheels / manifest['plugin']['wheel']),
    ], check=True)
    subprocess.run([str(python), '-m', 'pip', '--isolated', 'check'], check=True)
    probe = """
import importlib
import importlib.metadata
import importlib.resources
import sys
distribution, version, module = sys.argv[1:]
assert importlib.metadata.version(distribution) == version
package = importlib.import_module(module)
assert importlib.resources.files(package).joinpath('datus-plugin.yml').is_file()
"""
    plugin = manifest['plugin']
    subprocess.run([
        str(python), '-I', '-c', probe,
        plugin['distribution'], plugin['version'], plugin['entry_point'],
    ], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--main-dir', type=Path, required=True)
    parser.add_argument('--find-links', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--target', choices=[
        'linux-x86_64', 'linux-arm64', 'macos-x86_64', 'macos-arm64',
        'windows-x86_64', 'windows-arm64',
    ], required=True)
    args = parser.parse_args()
    if args.target != native_target():
        parser.error(f'Target {args.target} does not match native runner {native_target()}')
    matches = []
    for wheel in args.main_dir.glob('*.whl'):
        name, version, _, _ = parse_wheel_filename(wheel.name)
        if name == canonicalize_name(args.distribution) and str(version) == args.version:
            matches.append(wheel.resolve())
    if len(matches) != 1:
        parser.error('Expected exactly one matching plugin wheel')
    with tempfile.TemporaryDirectory(prefix='datus-release-bundle-') as temporary:
        directory = Path(temporary)
        wheels = directory / 'wheels'
        constraints = local_constraints(args.find_links, matches[0], directory / 'constraints.txt')
        subprocess.run([
            sys.executable, '-m', 'pip', '--isolated', 'download', '--only-binary=:all:',
            '--find-links', str(args.find_links.resolve()), '--constraint', str(constraints),
            '--dest', str(wheels), str(matches[0]),
        ], check=True)
        bundle = write_bundle(matches[0], wheels, args.output_dir.resolve(), args.target)
        verify_offline(bundle, directory)
        print(f'Offline installation verified: {bundle}')


if __name__ == '__main__':
    main()
