"""Check release selection before a workflow can publish artifacts."""

import tempfile
import unittest
from pathlib import Path

from scripts.release_metadata import resolve_release


class ReleaseMetadataTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "pyproject.toml").write_text(
            '[tool.uv.workspace]\nmembers = ["datus-*-plugin", "aws/*"]\n'
        )
        for relative, name, version in (
            ("datus-airflow-plugin", "datus-airflow-plugin", "0.4.1"),
            ("aws/datus-s3-plugin", "datus-s3-plugin", "0.2.1"),
            ("aws/datus-aws-common", "datus-aws-common", "0.1.1"),
        ):
            path = self.root / relative
            path.mkdir(parents=True)
            (path / "pyproject.toml").write_text(
                f'[project]\nname = "{name}"\nversion = "{version}"\n'
            )

    def test_top_level_plugin(self):
        self.assertEqual(
            resolve_release("datus-airflow-plugin/v0.4.1", self.root),
            {"distribution": "datus-airflow-plugin", "version": "0.4.1"},
        )

    def test_nested_plugin_and_shared_distribution(self):
        self.assertEqual(resolve_release("datus-s3-plugin/v0.2.1", self.root)["distribution"], "datus-s3-plugin")
        self.assertEqual(resolve_release("datus-aws-common/v0.1.1", self.root)["version"], "0.1.1")

    def test_wrong_version_and_unknown_distribution_are_rejected(self):
        for tag in ("datus-airflow-plugin/v9.9.9", "datus-missing-plugin/v0.1.0"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                resolve_release(tag, self.root)

    def test_invalid_tags_are_rejected(self):
        for tag in ("v0.4.1", "../v0.4.1", "datus-airflow-plugin/v0.4.1\nx=y", "datus-airflow-plugin/v0.4"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                resolve_release(tag)


if __name__ == "__main__":
    unittest.main()
