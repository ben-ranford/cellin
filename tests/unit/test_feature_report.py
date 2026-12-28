"""Unit tests for the feature report generator."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cellin.features import FeatureFlag


def load_report_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "generate_feature_report.py"
    spec = importlib.util.spec_from_file_location("generate_feature_report", script_path)
    if spec is None or spec.loader is None:
        raise AssertionError("Could not load feature report module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


report_module = load_report_module()

TEST_REGISTRY = (
    FeatureFlag(
        code="preview_search",
        name="preview-search",
        description="Preview search",
        lifecycle="preview",
    ),
    FeatureFlag(
        code="preview_index",
        name="preview-index",
        description="Preview index",
        lifecycle="preview",
    ),
    FeatureFlag(
        code="stable_cache",
        name="stable-cache",
        description="Stable cache",
        lifecycle="stable",
    ),
    FeatureFlag(
        code="done_ingest",
        name="done-ingest",
        description="Done ingest",
        lifecycle="done",
    ),
)


def test_build_feature_report_handles_empty_registry() -> None:
    report = report_module.build_feature_report(
        (),
        {"release": None, "defaultOn": [], "notes": {}},
        "release",
        (),
    )

    assert report == "\n".join(
        [
            "## Feature flags",
            "",
            "### Stable by default",
            "- None.",
            "",
            "### Preview available by opt-in",
            "- None.",
            "",
            "### Preview locked default-on for this release",
            "- None.",
            "",
            "### Newly added preview flags since previous release",
            "- None.",
        ]
    )


def test_build_feature_report_splits_mixed_feature_states() -> None:
    report = report_module.build_feature_report(
        TEST_REGISTRY,
        {
            "release": "v0.5.0",
            "defaultOn": ["preview_search"],
            "notes": {"preview_search": "Keep enabled while cache rollout settles."},
        },
        "release",
        (
            FeatureFlag(
                code="preview_search",
                name="preview-search",
                description="Preview search",
                lifecycle="preview",
            ),
        ),
    )

    assert "### Stable by default\n- `stable_cache` (`stable-cache`): Stable cache" in report
    assert "- `done_ingest` (`done-ingest`): Done ingest" in report
    assert (
        "### Preview available by opt-in\n- `preview_index` (`preview-index`): Preview index"
    ) in report
    assert (
        "### Preview locked default-on for this release\n"
        "- `preview_search` (`preview-search`): Preview search "
        "Note: Keep enabled while cache rollout settles."
    ) in report
    assert (
        "### Newly added preview flags since previous release\n"
        "- `preview_index` (`preview-index`): Preview index"
    ) in report


def test_build_feature_report_ignores_lock_for_rolling_channel() -> None:
    report = report_module.build_feature_report(
        TEST_REGISTRY,
        {
            "release": "v0.5.0",
            "defaultOn": ["preview_search"],
            "notes": {"preview_search": "Only for stable release artifacts."},
        },
        "rolling",
        (),
    )

    assert "### Preview locked default-on for this release\n- None." in report
    assert "- `preview_search` (`preview-search`): Preview search" in report


def test_load_registry_from_source_parses_literal_feature_flags() -> None:
    registry = report_module.load_registry_from_source(
        """
from cellin.features.registry import FeatureFlag

REGISTRY: tuple[FeatureFlag, ...] = (
    FeatureFlag(
        code="preview_search",
        name="preview-search",
        description="Preview search",
        lifecycle="preview",
    ),
)
"""
    )

    assert registry == (
        FeatureFlag(
            code="preview_search",
            name="preview-search",
            description="Preview search",
            lifecycle="preview",
        ),
    )


def test_load_registry_from_source_rejects_nonliteral_entries() -> None:
    source = """
from cellin.features.registry import FeatureFlag

description = "Preview search"
REGISTRY = (
    FeatureFlag(
        code="preview_search",
        name="preview-search",
        description=description,
        lifecycle="preview",
    ),
)
"""

    try:
        report_module.load_registry_from_source(source)
    except ValueError as exc:
        assert "description" in str(exc)
    else:
        raise AssertionError("Expected nonliteral registry source to fail.")


@pytest.mark.parametrize(
    "ref",
    [
        "HEAD",
        "feature/issue#42",
        "feature/café",
        "HEAD@{1 second ago}",
        "HEAD^{tree}",
        "snapshot-tree",
        ":/feat",
    ],
)
def test_load_registry_from_ref_accepts_git_revisions(release_repo: Path, ref: str) -> None:
    assert report_module.load_registry_from_ref(release_repo, ref) == (TEST_REGISTRY[0],)


def test_load_registry_from_ref_returns_empty_for_unknown_revision(release_repo: Path) -> None:
    assert report_module.load_registry_from_ref(release_repo, "missing-ref") == ()


@pytest.mark.parametrize(
    "stdout", [b"invalid-object\n", b"a" * 40, b"a" * 40 + b"\n" + b"b" * 40 + b"\n"]
)
def test_load_registry_from_ref_checks_resolved_object(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes
) -> None:
    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert args == ["git", "cat-file", "--batch-check=%(objectname)"]
        assert kwargs["input"] == b"feature/issue#42\n"
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    monkeypatch.setattr(report_module.subprocess, "run", run)
    repo_root = Path.cwd()

    with pytest.raises(ValueError, match="Invalid Git object ID"):
        report_module.load_registry_from_ref(repo_root, "feature/issue#42")


def test_load_registry_from_ref_rejects_multiple_input_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("Multiple input records must be rejected before invoking Git.")

    monkeypatch.setattr(report_module.subprocess, "run", unexpected_run)

    assert report_module.load_registry_from_ref(Path.cwd(), "HEAD\nHEAD") == ()


def test_feature_report_cli_reads_worktree_lock_from_subdirectory(
    release_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    scripts_dir = release_repo / "scripts"
    scripts_dir.mkdir()
    lock = release_repo / "features.release.lock.json"
    lock.write_text('{"release": null, "defaultOn": [], "notes": {}}', encoding="utf-8")
    monkeypatch.chdir(scripts_dir)
    monkeypatch.setattr(
        sys,
        "argv",
        ["generate_feature_report.py", "--channel", "release", "--lock", "../" + lock.name],
    )

    assert report_module.main() == 0
    assert "## Feature flags" in capsys.readouterr().out


def test_feature_report_cli_rejects_lock_outside_worktree(
    release_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = release_repo.parent / f"{release_repo.name}-outside.json"
    outside.write_text('{"release": null, "defaultOn": [], "notes": {}}', encoding="utf-8")
    monkeypatch.chdir(release_repo)
    monkeypatch.setattr(
        sys, "argv", ["generate_feature_report.py", "--channel", "release", "--lock", str(outside)]
    )

    with pytest.raises(ValueError, match="outside the allowed directory"):
        report_module.main()


def test_feature_report_cli_uses_cwd_outside_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    lock = workspace / "reviewed.json"
    lock.write_text('{"release": null, "defaultOn": [], "notes": {}}', encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        sys, "argv", ["generate_feature_report.py", "--channel", "release", "--lock", lock.name]
    )

    assert report_module.main() == 0
    assert "## Feature flags" in capsys.readouterr().out

    outside = tmp_path / "outside.json"
    outside.write_text(lock.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["generate_feature_report.py", "--channel", "release", "--lock", str(outside)]
    )

    with pytest.raises(ValueError, match="outside the allowed directory"):
        report_module.main()


def test_feature_report_cli_preserves_worktree_root_with_trailing_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = tmp_path / "worktree "
    subprocess.run(["git", "init", str(worktree)], check=True, capture_output=True)
    lock = worktree / "features.release.lock.json"
    lock.write_text('{"release": null, "defaultOn": [], "notes": {}}', encoding="utf-8")
    nested = worktree / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    monkeypatch.setattr(
        sys,
        "argv",
        ["generate_feature_report.py", "--channel", "release", "--lock", "../" + lock.name],
    )

    assert report_module.main() == 0
    assert "## Feature flags" in capsys.readouterr().out


@pytest.mark.parametrize("ref", ["feature/café", ":/feat|café"])
def test_feature_report_cli_handles_unicode_revision_under_c_locale(
    release_repo: Path, ref: str
) -> None:
    lock = release_repo / "features.release.lock.json"
    lock.write_text('{"release": null, "defaultOn": [], "notes": {}}', encoding="utf-8")
    script = Path(__file__).resolve().parents[2] / "scripts/generate_feature_report.py"
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--channel",
            "release",
            "--lock",
            str(lock),
            "--previous-ref",
            ref,
        ],
        cwd=release_repo,
        env={**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert "## Feature flags" in result.stdout


@pytest.mark.skipif(os.name != "posix", reason="POSIX argv supports filesystem surrogate escapes")
def test_feature_report_preserves_surrogate_escaped_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref_bytes = b"feature/\xff"

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert args == ["git", "cat-file", "--batch-check=%(objectname)"]
        assert kwargs["input"] == ref_bytes + b"\n"
        return subprocess.CompletedProcess(args, 0, stdout=ref_bytes + b" missing\n")

    monkeypatch.setattr(report_module.subprocess, "run", run)

    assert report_module.load_registry_from_ref(Path.cwd(), os.fsdecode(ref_bytes)) == ()
