"""Small, careful git helpers for git-branch mode.

Every command runs with `git -C <project>` and, where it touches files, is limited to
the project folder (pathspec "."), so a project inside a larger repository is safe.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    """A git command failed; the message is safe to show to the user."""


# Velora commits with your git config, so your pre-commit hooks run and commit signing applies.
# A commit that waits longer than this (e.g. a signing passphrase prompt nobody sees) is stopped.
COMMIT_TIMEOUT = 120

# Velora never asks git to open an editor: with core.editor set to an editor (e.g. "code --wait"),
# a command that wanted one would pop up a window and wait for it to close. ":" is git's no-op editor.
NO_EDITOR = {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": ":", "GIT_SEQUENCE_EDITOR": ":", "GIT_MERGE_AUTOEDIT": "no"}


def git(project_root: Path, *args: str, check: bool = True, timeout: float | None = None) -> str:
    try:
        result = subprocess.run(["git", "-C", str(project_root), *args], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=timeout,
                                env={**os.environ, **NO_EDITOR})
    except FileNotFoundError as e:
        raise GitError("git is not installed or not on PATH.") from e
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise GitError(f"git {args[0]} failed: {detail[-1] if detail else f'exit code {result.returncode}'}")
    return result.stdout.strip()


@dataclass
class GitState:
    is_repo: bool
    clean: bool = False
    branch: str | None = None
    reason: str | None = None     # why git-branch mode is not available

    def as_dict(self) -> dict:
        return {"isRepo": self.is_repo, "clean": self.clean, "branch": self.branch, "reason": self.reason}


def git_state(project_root: Path) -> GitState:
    try:
        inside = git(project_root, "rev-parse", "--is-inside-work-tree", check=False)
    except GitError as e:
        return GitState(False, reason=str(e))
    if inside != "true":
        return GitState(False, reason="The project is not in a git repository.")
    branch = git(project_root, "rev-parse", "--abbrev-ref", "HEAD", check=False) or None
    if branch in (None, "HEAD"):
        return GitState(True, branch=None, reason="The repository has no current branch (detached HEAD or no commits).")
    if git(project_root, "status", "--porcelain", "--", ".", check=False):
        return GitState(True, clean=False, branch=branch,
                        reason="The project has uncommitted or untracked changes. Commit, stash or ignore them first.")
    if subprocess.run(["git", "-C", str(project_root), "diff", "--cached", "--quiet"],
                      capture_output=True).returncode != 0:
        return GitState(True, clean=False, branch=branch,
                        reason="The repository has staged changes. Commit or unstage them first.")
    return GitState(True, clean=True, branch=branch)


def create_branch(project_root: Path, name: str) -> None:
    git(project_root, "switch", "-c", name)


def commit_all(project_root: Path, message: str) -> str:
    """Stages every change in the project folder and commits; returns the commit hash.

    The commit uses the user's git config: pre-commit hooks run and commit signing applies.
    A rejecting hook, or a commit stuck waiting (a passphrase prompt), raises GitError with
    a message saying so; the caller rolls the run back."""
    git(project_root, "add", "-A", "--", ".")
    try:
        git(project_root, "commit", "-q", "-m", message, timeout=COMMIT_TIMEOUT)
    except subprocess.TimeoutExpired as e:
        lock = Path(project_root) / git(project_root, "rev-parse", "--git-path", "index.lock", check=False)
        lock.unlink(missing_ok=True)          # left by the stopped commit; the rollback needs the index
        raise GitError(f"git commit did not finish within {COMMIT_TIMEOUT} s. If commit signing is waiting for a "
                       "passphrase, unlock your key first (or apply in copy mode); nothing was changed.") from e
    except GitError as e:
        hook = Path(project_root) / git(project_root, "rev-parse", "--git-path", "hooks/pre-commit", check=False)
        if hook.is_file():
            raise GitError(f"Your git pre-commit hook rejected Velora's commit, so nothing was changed. "
                           f"It said: {str(e).removeprefix('git commit failed: ')}. Fix what it reports and run "
                           "again, or apply in copy mode.") from e
        raise
    return git(project_root, "rev-parse", "HEAD")


def forget_case_renames(project_root: Path, file_mapping: dict) -> None:
    """Files whose new path differs only in case (Utils.py -> utils.py): with core.ignorecase
    (Windows, macOS) `git add -A` keeps the old name, so drop it from the index first."""
    for src, dst in file_mapping.items():
        if src != dst and src.lower() == dst.lower():
            git(project_root, "rm", "--cached", "-q", "--", src, check=False)


def discard_changes(project_root: Path) -> None:
    """Throws away uncommitted changes in the project folder (tracked and untracked,
    never ignored files). Only used on Velora's own branch."""
    git(project_root, "restore", "--source=HEAD", "--staged", "--worktree", "--", ".", check=False)
    git(project_root, "clean", "-fdq", "--", ".", check=False)


def switch(project_root: Path, branch: str) -> None:
    git(project_root, "switch", "-q", branch)


def delete_branch(project_root: Path, name: str) -> None:
    git(project_root, "branch", "-D", name)


def current_branch(project_root: Path) -> str | None:
    branch = git(project_root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    return branch or None


def is_ancestor(project_root: Path, commit: str, branch: str) -> bool:
    """True if `commit` is already part of `branch` (e.g. the Velora branch was merged)."""
    return subprocess.run(["git", "-C", str(project_root), "merge-base", "--is-ancestor", commit, branch],
                          capture_output=True).returncode == 0


def is_dirty(project_root: Path) -> bool:
    return bool(git(project_root, "status", "--porcelain", "--", ".", check=False))


def show_file(project_root: Path, rel_path: str, rev: str = "HEAD") -> bytes | None:
    """A file's content at a revision (path relative to the project folder), or None."""
    try:
        result = subprocess.run(["git", "-C", str(project_root), "show", f"{rev}:./{rel_path}"],
                                capture_output=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return None
    return result.stdout if result.returncode == 0 else None
