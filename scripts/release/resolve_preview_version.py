#!/usr/bin/env python3
"""Resolve the next rolling preview version for the current Git ref."""

from __future__ import annotations

import argparse
import os
import re
import subprocess

from _versioning import (
    CommitMessage,
    build_preview_version,
    derive_preview_base_version,
    load_assigned_version,
    normalize_release_path,
    select_latest_stable_tag,
    stable_base_version,
)

_INVALID_REF_MESSAGE = "Invalid Git reference for preview version resolution."


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _resolve_commit(ref: str) -> str:
    if re.fullmatch(r"[^\x00-\x1f\x7f]+", ref) is None:
        raise ValueError(_INVALID_REF_MESSAGE)
    try:
        # Git's batch protocol reads exactly one revision record from stdin.
        encoded_ref = os.fsencode(ref)
        result = subprocess.run(
            ["git", "cat-file", "--batch-check=%(objectname)"],
            input=encoded_ref + b"\n",
            check=True,
            capture_output=True,
        )
        raw_object_id = result.stdout.removesuffix(b"\n")
        if result.stdout in {encoded_ref + b" missing\n", encoded_ref + b" ambiguous\n"}:
            raise ValueError(_INVALID_REF_MESSAGE)
        if not result.stdout.endswith(b"\n") or (
            re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})", raw_object_id) is None
        ):
            raise ValueError("Invalid Git object ID returned for preview version resolution.")
        object_id = raw_object_id.decode("ascii")
        commit = _git("rev-parse", "--verify", "--end-of-options", f"{object_id}^{{commit}}")
    except subprocess.CalledProcessError as exc:
        raise ValueError(_INVALID_REF_MESSAGE) from exc
    if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit) is None:
        raise ValueError("Invalid Git commit returned for preview version resolution.")
    return commit


def _latest_stable_tag(commit: str) -> str | None:
    tags = _git("tag", "--merged", commit, "--sort=-v:refname")
    return select_latest_stable_tag(tags.splitlines())


def _commit_messages(revision_range: str) -> list[CommitMessage]:
    raw_log = _git("log", "--format=%s%x1f%b%x1e", "--end-of-options", revision_range, "--")
    messages: list[CommitMessage] = []
    for record in raw_log.split("\x1e"):
        if not record.strip():
            continue
        subject, _, body = record.partition("\x1f")
        messages.append(CommitMessage(subject=subject.strip(), body=body.strip()))
    return messages


def main() -> int:
    parser = argparse.ArgumentParser(description="Resolve Cellin's rolling preview version.")
    parser.add_argument(
        "--run-id", required=True, help="GitHub run id or other numeric build identifier"
    )
    parser.add_argument(
        "--run-attempt", default="1", help="GitHub run attempt for rerun uniqueness"
    )
    parser.add_argument("--ref", default="HEAD", help="Git ref to resolve from")
    parser.add_argument(
        "--version-path",
        default="src/cellin/__about__.py",
        help="Path to the checked-in version source file",
    )
    args = parser.parse_args()

    build_id = f"{args.run_id}{int(args.run_attempt):02d}"
    commit = _resolve_commit(args.ref)
    stable_tag = _latest_stable_tag(commit)
    if stable_tag is None:
        current_version = load_assigned_version(
            normalize_release_path(args.version_path).read_text(encoding="utf-8")
        )
        stable_version = stable_base_version(current_version)
        commits = _commit_messages(commit)
    else:
        stable_version = stable_tag.removeprefix("v")
        commits = _commit_messages(f"refs/tags/{stable_tag}..{commit}")

    preview_base = derive_preview_base_version(stable_version, commits)
    print(build_preview_version(preview_base, build_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
