"""Verify the existing pack command selects plugins and preserves version paths."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class PackAllPluginsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.script = self.root / 'pack-all-plugins.sh'
        shutil.copy2(Path(__file__).resolve().parents[1] / 'pack-all-plugins.sh', self.script)
        self.log = self.root / 'calls.jsonl'
        commands = self.root / 'bin'
        commands.mkdir()
        datus = commands / 'datus'
        datus.write_text('''#!/usr/bin/env python3
import json, os, sys
with open(os.environ['PACK_CALLS'], 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
sys.exit(1 if os.environ.get('FAIL_PLUGIN') in sys.argv else 0)
''')
        datus.chmod(0o755)
        self.environment = dict(os.environ, PATH=str(commands) + os.pathsep + os.environ['PATH'], PACK_CALLS=str(self.log))
        self.project('datus-one-plugin', '0.1.0')
        self.project('nested/datus-two-plugin', '0.2.0')
        self.project('nested/datus-common', '0.1.0', plugin=False)

    def project(self, relative, version, plugin=True):
        path = self.root / relative
        path.mkdir(parents=True)
        content = f'[project]\nname = "{path.name}"\nversion = "{version}"\n'
        if plugin:
            content += '[project.entry-points."datus.plugins"]\nexample = "example_plugin"\n'
        (path / 'pyproject.toml').write_text(content)
        return path

    def run_pack(self, *arguments, success=True):
        result = subprocess.run(['bash', str(self.script), *arguments], env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr + result.stdout)
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_all_plugins_use_separate_version_directories_and_skip_libraries(self):
        calls = self.run_pack()
        self.assertEqual(len(calls), 2)
        self.assertEqual({call[call.index('-o') + 1] for call in calls}, {
            str(self.root / 'dist/datus-one-plugin/0.1.0'),
            str(self.root / 'dist/datus-two-plugin/0.2.0'),
        })
        self.assertTrue(all(call[:2] == ['plugin', 'pack'] and '--with-deps' not in call for call in calls))

    def test_selected_plugin_output_override_and_optional_dependencies(self):
        calls = self.run_pack('--plugin', 'datus-two-plugin', '--with-deps', '--output-dir', str(self.root / 'artifacts'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ['plugin', 'pack', str(self.root / 'nested/datus-two-plugin'),
                                   '-o', str(self.root / 'artifacts/datus-two-plugin/0.2.0'), '--with-deps'])

    def test_source_checkout_can_differ_from_tooling_checkout(self):
        source = self.root / 'tagged-source'
        plugin = self.project('tagged-source/datus-three-plugin', '1.2.3')
        calls = self.run_pack('--source-root', str(source), '--plugin', 'datus-three-plugin')
        self.assertEqual(calls[0][2], str(plugin))
        self.assertEqual(calls[0][-1], str(source / 'dist/datus-three-plugin/1.2.3'))

    def test_missing_selection_and_missing_option_values_fail(self):
        self.assertEqual(self.run_pack('--plugin', 'datus-absent-plugin', success=False), [])
        self.assertEqual(self.run_pack('--output-dir', success=False), [])

    def test_pack_failure_is_propagated(self):
        self.environment['FAIL_PLUGIN'] = str(self.root / 'datus-one-plugin')
        self.assertEqual(len(self.run_pack(success=False)), 2)


if __name__ == '__main__':
    unittest.main()
