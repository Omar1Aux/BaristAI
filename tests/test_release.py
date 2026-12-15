"""Check the shipped README, tracked tree and interpreter policy."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_documentation_links():
    for path in [ROOT / "README.md", *ROOT.glob("docs/*.md")]:
        for link in re.findall(r"\]\(([^)]+)\)", path.read_text("utf-8")):
            if "://" in link or link.startswith("#"):
                continue
            target = path.parent / link.split("#")[0]
            assert target.is_file(), f"{path.name} references missing {link}"


def test_container_uses_tested_interpreter():
    docker = (ROOT / "Dockerfile").read_text()
    bases = re.findall(r"(?im)^FROM python:([^\s]+)", docker)
    # A minor upgrade must be reviewed together with the Linux CI version.
    assert bases == ["3.12-slim"]
    assert re.findall(r"(?im)^FROM python-base\b", docker) == ["FROM python-base"] * 2


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="source archive without Git index")
def test_release_excludes_private_artifacts():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    for path in filter(None, tracked):
        file = Path(path.lower())
        assert file.parts[0] not in {
            "private",
            "data",
            "data_old",
            "influxdb_data",
            "instance",
            "runtime",
            "archive",
        }
        assert file.suffix not in {
            ".parquet",
            ".pkl",
            ".wal",
            ".joblib",
            ".catalog",
            ".db",
            ".sqlite",
            ".sqlite3",
            ".pyc",
            ".key",
            ".pem",
        }
        assert not file.name.startswith(".env")
        if file.suffix == ".csv":
            assert path == "demo_shots.csv"
