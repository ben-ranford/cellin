"""Unit tests for release version derivation helpers."""

from __future__ import annotations

import importlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _load_module():
    module_path = Path(__file__).resolve().parents[2] / "scripts" / "release" / "_versioning.py"
    spec = importlib.util.spec_from_file_location("cellin_release_versioning", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load release versioning helpers")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


release_versioning = _load_module()
CommitMessage = release_versioning.CommitMessage


def test_replace_assigned_version_preserves_inline_comment() -> None:
    source = '__version__ = "0.2.0"  # x-release-please-version\n'

    updated = release_versioning.replace_assigned_version(source, "0.2.1.dev42")

    assert updated == '__version__ = "0.2.1.dev42"  # x-release-please-version\n'


@pytest.mark.parametrize(
    ("commits", "expected"),
    (
        ([CommitMessage(subject="fix(retrieval): enforce token budget")], "0.2.1"),
        ([CommitMessage(subject="feat(runtime): add preview lane")], "0.3.0"),
        (
            [
                CommitMessage(subject="fix(retrieval): enforce token budget"),
                CommitMessage(subject="feat(runtime): add preview lane"),
            ],
            "0.3.0",
        ),
        ([CommitMessage(subject="feat(runtime)!: break plugin API")], "1.0.0"),
        ([CommitMessage(subject="docs(readme): refresh install docs")], "0.2.1"),
    ),
)
def test_derive_preview_base_version_matches_repo_bump_policy(
    commits: list[object], expected: str
) -> None:
    assert release_versioning.derive_preview_base_version("0.2.0", commits) == expected


def test_infer_semver_bump_recognizes_breaking_change_in_body() -> None:
    commit = CommitMessage(
        subject="refactor(runtime): simplify plugin API",
        body="BREAKING CHANGE: plugin constructors now require settings",
    )

    assert release_versioning.infer_semver_bump([commit]) == "major"


def test_build_preview_version_uses_numeric_build_identifier() -> None:
    assert release_versioning.build_preview_version("0.2.1", "1234501") == "0.2.1.dev1234501"


def test_build_preview_version_rejects_non_numeric_build_identifier() -> None:
    with pytest.raises(ValueError, match="numeric"):
        release_versioning.build_preview_version("0.2.1", "run-42")


def test_select_latest_stable_tag_ignores_preview_and_candidate_tags() -> None:
    tags = ["v0.2.1.dev2399631184001", "v0.2.1rc1", "v0.2.0", "v0.1.1"]

    assert release_versioning.select_latest_stable_tag(tags) == "v0.2.0"


def test_normalize_release_path_uses_repository_root_by_default() -> None:
    normalized = release_versioning.normalize_release_path("src/cellin/__about__.py")

    assert normalized == (release_versioning.REPO_ROOT / "src" / "cellin" / "__about__.py")


def test_normalize_release_path_uses_custom_base_for_relative_inputs() -> None:
    base = Path("test-path-root")
    expected = (base / "pyproject.toml").resolve()

    assert release_versioning.normalize_release_path("pyproject.toml", relative_to=base) == expected


def test_normalize_release_path_ignores_base_for_absolute_paths(
    tmp_path: Path,
) -> None:
    absolute = (tmp_path / "cellin-test-about.py").resolve()

    assert release_versioning.normalize_release_path(str(absolute)) == absolute


def test_resolve_preview_version_rejects_invalid_ref() -> None:
    script = release_versioning.REPO_ROOT / "scripts" / "release" / "resolve_preview_version.py"
    result = subprocess.run(
        [sys.executable, str(script), "--run-id", "123", "--ref", "branch name"],
        cwd=release_versioning.REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "Invalid Git reference" in result.stderr


@pytest.mark.parametrize(
    "ref", ["HEAD", "feature/issue#42", "feature/café", "HEAD@{1 second ago}", ":/feat"]
)
def test_resolve_preview_version_accepts_git_revisions(release_repo: Path, ref: str) -> None:
    script = release_versioning.REPO_ROOT / "scripts/release/resolve_preview_version.py"
    result = subprocess.run(
        [sys.executable, str(script), "--run-id", "123", "--ref", ref],
        cwd=release_repo,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "0.5.0.dev12301"


@pytest.mark.parametrize(
    "stdout", [b"invalid-object\n", b"a" * 40, b"a" * 40 + b"\n" + b"b" * 40 + b"\n"]
)
def test_preview_resolves_ref_using_single_stdin_record(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes
) -> None:
    monkeypatch.syspath_prepend(str(release_versioning.REPO_ROOT / "scripts/release"))
    module = importlib.import_module("resolve_preview_version")

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert args == ["git", "cat-file", "--batch-check=%(objectname)"]
        assert kwargs["input"] == os.fsencode("feature/café") + b"\n"
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    monkeypatch.setattr(module.subprocess, "run", run)

    with pytest.raises(ValueError, match="Invalid Git object ID"):
        module._resolve_commit("feature/café")


def test_preview_rejects_multiple_input_records(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(release_versioning.REPO_ROOT / "scripts/release"))
    module = importlib.import_module("resolve_preview_version")

    def unexpected_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("Multiple input records must be rejected before invoking Git.")

    monkeypatch.setattr(module.subprocess, "run", unexpected_run)

    with pytest.raises(ValueError, match="Invalid Git reference"):
        module._resolve_commit("HEAD\nHEAD")


@pytest.mark.parametrize("ref", ["feature/café", ":/feat|café"])
def test_preview_cli_handles_unicode_revision_under_c_locale(release_repo: Path, ref: str) -> None:
    script = release_versioning.REPO_ROOT / "scripts/release/resolve_preview_version.py"
    result = subprocess.run(
        [sys.executable, str(script), "--run-id", "123", "--ref", ref],
        cwd=release_repo,
        env={**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "0.5.0.dev12301"


@pytest.mark.skipif(os.name != "posix", reason="POSIX argv supports filesystem surrogate escapes")
def test_preview_preserves_surrogate_escaped_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(release_versioning.REPO_ROOT / "scripts/release"))
    module = importlib.import_module("resolve_preview_version")
    ref_bytes = b"feature/\xff"

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert args == ["git", "cat-file", "--batch-check=%(objectname)"]
        assert kwargs["input"] == ref_bytes + b"\n"
        return subprocess.CompletedProcess(args, 0, stdout=ref_bytes + b" missing\n")

    monkeypatch.setattr(module.subprocess, "run", run)
    ref = os.fsdecode(ref_bytes)

    with pytest.raises(ValueError, match="Invalid Git reference"):
        module._resolve_commit(ref)
