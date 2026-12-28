"""Git repository fixtures for release tool tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def release_repo(tmp_path: Path) -> Path:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", *args],
            cwd=tmp_path,
            env={
                **os.environ,
                "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
                "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z",
            },
            check=True,
            capture_output=True,
        )

    git("init")
    git("config", "user.name", "Cellin test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "--allow-empty", "-m", "chore: stable release")
    git("tag", "-a", "v0.4.0", "-m", "Stable release")

    registry_path = tmp_path / "src/cellin/features/registry.py"
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text(
        'REGISTRY = (FeatureFlag(code="preview_search", name="preview-search", '
        'description="Preview search", lifecycle="preview"),)\n',
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "feat: preview search")
    git("branch", "feature/issue#42")
    git("branch", "feature/café")
    git("tag", "snapshot-tree", "HEAD^{tree}")
    return tmp_path
