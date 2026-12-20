"""Release version consistency (CI gate): app, pyproject, chart, UI, images and changelog agree.

Run from the repository root: ``python scripts/check_versions.py``.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def find(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.M)
    return match.group(1) if match else None


def main() -> int:
    chart = (ROOT / "deploy/helm/ai-agent-security-gateway/Chart.yaml").read_text()
    versions = {
        "backend/app/__init__.py": find(
            r'__version__ = "([^"]+)"', (ROOT / "backend/app/__init__.py").read_text()
        ),
        "pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
            "version"
        ],
        "Chart.yaml version": find(r"^version: (\S+)", chart),
        "Chart.yaml appVersion": find(r'^appVersion: "?([^"\s]+)', chart),
        "admin-ui/package.json": json.loads((ROOT / "admin-ui/package.json").read_text())[
            "version"
        ],
        "admin-ui/package-lock.json": json.loads((ROOT / "admin-ui/package-lock.json").read_text())[
            "packages"
        ][""]["version"],
        "compose.demo.yaml image": find(
            r"aryan-sujay-tech/zevyx:([0-9.]+)", (ROOT / "compose.demo.yaml").read_text()
        ),
        "setup.sh image": find(
            r"aryan-sujay-tech/zevyx:([0-9.]+)", (ROOT / "setup.sh").read_text()
        ),
        "CHANGELOG.md latest": find(
            r"^## \[(\d+\.\d+\.\d+)\]", (ROOT / "CHANGELOG.md").read_text()
        ),
    }
    for source, version in versions.items():
        print(f"{source}: {version}")
    if None in versions.values() or len(set(versions.values())) != 1:
        print("ERROR: versions differ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
