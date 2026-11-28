"""Resolve an independent release tag against the uv workspace."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def resolve_release(tag: str, root: Path = ROOT) -> dict[str, str]:
    match = re.fullmatch(r"(datus-[a-z0-9-]+)/v([0-9]+\.[0-9]+\.[0-9]+)", tag)
    if not match:
        raise ValueError("Expected <distribution>/v<major>.<minor>.<patch>")
    name, version = match.groups()
    workspace = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"]["workspace"]
    matches = {}
    excluded = {path.resolve() for pattern in workspace.get("exclude", []) for path in root.glob(pattern)}
    for pattern in workspace["members"]:
        for path in root.glob(pattern):
            if path.resolve() in excluded or not (path / "pyproject.toml").is_file():
                continue
            project = tomllib.loads((path / "pyproject.toml").read_text())["project"]
            if project["name"] == name:
                matches[path] = project
    if len(matches) != 1:
        raise ValueError(f"Expected one workspace distribution named {name}; found {len(matches)}")
    project = next(iter(matches.values()))
    if project["version"] != version:
        raise ValueError(f"Tag version {version} differs from {name} version {project['version']}")
    return {"distribution": name, "version": version}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        metadata = resolve_release(args.tag, args.root)
    except ValueError as exc:
        parser.error(str(exc))
    for key, value in metadata.items():
        print(f"{key}={value}")


if __name__ == "__main__":
    main()
