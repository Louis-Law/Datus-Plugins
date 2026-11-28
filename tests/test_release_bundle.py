"""Bundle format, integrity and architecture checks without network access."""

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.release_bundle import local_constraints, native_target, verify_offline, wheel_metadata, write_bundle


class ReleaseBundleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.wheels = self.root / 'wheels'
        self.wheels.mkdir()
        self.main = self.wheels / 'datus_example_plugin-0.1.0-py3-none-any.whl'
        with zipfile.ZipFile(self.main, 'w') as wheel:
            wheel.writestr('datus_example_plugin-0.1.0.dist-info/METADATA',
                           'Name: datus-example-plugin\nVersion: 0.1.0\nRequires-Python: >=3.12\n')
            wheel.writestr('datus_example_plugin-0.1.0.dist-info/entry_points.txt',
                           '[datus.plugins]\nexample = datus_example_plugin\n')
            wheel.writestr('datus_example_plugin/datus-plugin.yml', 'manifest_version: 1\n')

    def test_archive_carries_datus_manifest_and_all_wheel_hashes(self):
        dependency = self.wheels / 'dependency-1.0-py3-none-any.whl'
        dependency.write_bytes(b'dependency fixture')
        bundle = write_bundle(self.main, self.wheels, self.root / 'out', 'linux-arm64')
        with zipfile.ZipFile(bundle) as archive:
            manifest = json.loads(archive.read('datus-bundle.json'))
            self.assertEqual(manifest['format'], 'datus-plugin-bundle')
            self.assertEqual(manifest['format_version'], 1)
            self.assertTrue(manifest['bundle_deps'])
            self.assertEqual(manifest['compat']['requires_python'], f'=={sys.version_info.major}.{sys.version_info.minor}.*')
            self.assertEqual(manifest['plugin']['entry_point'], 'datus_example_plugin')
            self.assertEqual(len(manifest['wheels']), 2)
            for record in manifest['wheels']:
                self.assertEqual(hashlib.sha256(archive.read('wheels/' + record['file'])).hexdigest(), record['sha256'])
            self.assertEqual({record['role'] for record in manifest['wheels']}, {'plugin', 'dependency'})

    def test_foreign_architecture_wheel_is_rejected(self):
        (self.wheels / 'dependency-1.0-cp312-cp312-nonexistent_arch.whl').write_bytes(b'incompatible')
        with self.assertRaisesRegex(ValueError, 'incompatible'):
            write_bundle(self.main, self.wheels, self.root / 'out', 'linux-arm64')

    def test_native_target_normalizes_runner_architectures(self):
        with patch('scripts.release_bundle.platform.system', return_value='Windows'):
            with patch('scripts.release_bundle.platform.machine', return_value='AMD64'):
                self.assertEqual(native_target(), 'windows-x86_64')
            with patch('scripts.release_bundle.platform.machine', return_value='ARM64'):
                self.assertEqual(native_target(), 'windows-arm64')

    def test_workspace_constraints_pin_local_dependencies_but_not_main_wheel(self):
        dependency = self.wheels / 'datus_aws_common-0.1.1-py3-none-any.whl'
        dependency.write_bytes(b'fixture')
        constraints = local_constraints(self.wheels, self.main, self.root / 'constraints.txt')
        self.assertEqual(constraints.read_text(), f'datus-aws-common @ {dependency.resolve().as_uri()}\n')

    def test_missing_plugin_manifest_is_rejected(self):
        with zipfile.ZipFile(self.main) as original:
            files = {name: original.read(name) for name in original.namelist() if not name.endswith('.yml')}
        with zipfile.ZipFile(self.main, 'w') as wheel:
            for name, content in files.items():
                wheel.writestr(name, content)
        with self.assertRaisesRegex(ValueError, 'manifest|datus-plugin.yml'):
            wheel_metadata(self.main)

    def test_tampered_archive_is_rejected_before_install(self):
        bundle = write_bundle(self.main, self.wheels, self.root / 'out', 'linux-arm64')
        with zipfile.ZipFile(bundle) as archive:
            manifest = json.loads(archive.read('datus-bundle.json'))
        manifest['wheels'][0]['sha256'] = '0' * 64
        corrupt = self.root / 'corrupt.zip'
        with zipfile.ZipFile(corrupt, 'w') as archive:
            archive.writestr('datus-bundle.json', json.dumps(manifest))
            archive.write(self.main, 'wheels/' + self.main.name)
        with patch('scripts.release_bundle.subprocess.run') as run:
            with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
                verify_offline(corrupt, self.root / 'verify')
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
