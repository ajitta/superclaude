"""
Unit tests for session_init script.

Tests session initialization and PR status checking.
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from superclaude.scripts.session_init import (
    get_install_status,
    get_pr_status,
    main,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class FakeCompletedProcess:
    """Minimal stand-in for subprocess.CompletedProcess."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


# ---------------------------------------------------------------------------
# TestGetPrStatus
# ---------------------------------------------------------------------------


class TestGetPrStatus:
    """Test get_pr_status for various PR states and error conditions."""

    @pytest.fixture(autouse=True)
    def _isolated_pr_cache(self, tmp_path: Path, monkeypatch):
        """Give every test its own PR-status cache.

        ``get_pr_status`` caches the rendered line per branch to skip the 552ms
        ``gh pr view`` round-trip. Without this fixture the cache resolves to the
        real ``hook_state_dir()``: tests sharing a branch name read each other's
        writes (a "no PR" test poisons the draft-PR test with an empty string),
        and the suite leaves state files in the developer's real project. Pinning
        ``CLAUDE_PROJECT_DIR`` is what anchors the resolver — ``chdir`` alone does
        not, because ``project_root()`` reads the env first.
        """
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)

    def _mock_subprocess(self, branch_result, pr_result=None):
        """Helper to mock two sequential subprocess.run calls (branch + gh pr)."""
        side_effects = [branch_result]
        if pr_result is not None:
            side_effects.append(pr_result)
        return patch(
            "superclaude.scripts.session_init.subprocess.run",
            side_effect=side_effects,
        )

    def test_no_git_repo_returns_empty(self):
        """Returns empty string when not in a git repository."""
        branch = FakeCompletedProcess(returncode=128, stdout="")
        with self._mock_subprocess(branch):
            assert get_pr_status() == ""

    def test_main_branch_returns_empty(self):
        """Returns empty string on main branch (no PR expected)."""
        branch = FakeCompletedProcess(returncode=0, stdout="main\n")
        with self._mock_subprocess(branch):
            assert get_pr_status() == ""

    def test_master_branch_returns_empty(self):
        """Returns empty string on master branch (no PR expected)."""
        branch = FakeCompletedProcess(returncode=0, stdout="master\n")
        with self._mock_subprocess(branch):
            assert get_pr_status() == ""

    def test_no_pr_for_branch_returns_empty(self):
        """Returns empty string when gh pr view fails (no PR exists)."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/foo\n")
        pr = FakeCompletedProcess(
            returncode=1, stdout="", stderr="no pull requests found"
        )
        with self._mock_subprocess(branch, pr):
            assert get_pr_status() == ""

    def test_draft_pr(self):
        """Draft PR shows white circle indicator."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/foo\n")
        pr_data = {
            "isDraft": True,
            "state": "OPEN",
            "reviewDecision": "",
            "url": "https://github.com/org/repo/pull/1",
        }
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            result = get_pr_status()

        assert "draft" in result
        assert "https://github.com/org/repo/pull/1" in result

    @pytest.mark.parametrize(
        "raw",
        [b"\xff\xfe not utf-8", b"[" * 100_000 + b"]" * 100_000],
        ids=["not-utf8", "nested-past-recursion-limit"],
    )
    def test_an_unreadable_pr_cache_is_replaced(self, raw):
        """A cache that cannot be decoded is a miss, then overwritten.

        The UnicodeDecodeError used to leave get_pr_status, so every session
        start on a feature branch ended this hook with a traceback.
        """
        from superclaude.scripts.session_init import _pr_cache_path

        cache = _pr_cache_path()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(raw)
        branch = FakeCompletedProcess(returncode=0, stdout="feature/foo\n")
        pr_data = {"isDraft": True, "url": "https://github.com/org/repo/pull/1"}
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            assert "draft" in get_pr_status()
        assert "feature/foo" in json.loads(cache.read_text(encoding="utf-8"))

    def test_approved_pr(self):
        """Approved PR shows green circle indicator."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/bar\n")
        pr_data = {
            "isDraft": False,
            "state": "OPEN",
            "reviewDecision": "APPROVED",
            "url": "https://github.com/org/repo/pull/2",
        }
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            result = get_pr_status()

        assert "approved" in result
        assert "https://github.com/org/repo/pull/2" in result

    def test_changes_requested_pr(self):
        """Changes-requested PR shows red circle indicator."""
        branch = FakeCompletedProcess(returncode=0, stdout="fix/bug\n")
        pr_data = {
            "isDraft": False,
            "state": "OPEN",
            "reviewDecision": "CHANGES_REQUESTED",
            "url": "https://github.com/org/repo/pull/3",
        }
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            result = get_pr_status()

        assert "changes requested" in result

    def test_pending_review_pr(self):
        """Pending-review PR shows yellow circle indicator."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/baz\n")
        pr_data = {
            "isDraft": False,
            "state": "OPEN",
            "reviewDecision": "",
            "url": "https://github.com/org/repo/pull/4",
        }
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            result = get_pr_status()

        assert "pending review" in result

    def test_pr_without_url(self):
        """PR status with no URL omits parenthetical."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/x\n")
        pr_data = {
            "isDraft": False,
            "state": "OPEN",
            "reviewDecision": "APPROVED",
            "url": "",
        }
        pr = FakeCompletedProcess(returncode=0, stdout=json.dumps(pr_data))
        with self._mock_subprocess(branch, pr):
            result = get_pr_status()

        assert "approved" in result
        assert "(" not in result

    def test_gh_cli_not_installed(self):
        """Returns empty string when gh CLI is not installed."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/x\n")
        effects = [branch, FileNotFoundError("gh not found")]
        with patch(
            "superclaude.scripts.session_init.subprocess.run",
            side_effect=effects,
        ):
            assert get_pr_status() == ""

    def test_invalid_json_from_gh(self):
        """Returns empty string when gh returns invalid JSON."""
        branch = FakeCompletedProcess(returncode=0, stdout="feature/x\n")
        pr = FakeCompletedProcess(returncode=0, stdout="not json at all")
        with self._mock_subprocess(branch, pr):
            assert get_pr_status() == ""

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stubs")
    def test_session_init_caches_gh_timeout(self, tmp_path: Path, monkeypatch):
        """A gh that never answers is asked once, not on every start.

        A timeout wrote no cache entry, so a hung ``gh`` cost the whole inner
        budget on every session start. The stubs log each call; ``exec`` makes
        the stub's own pid the sleeper, so the timeout kill closes the pipes.
        """
        import superclaude.scripts.session_init as si

        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        calls = tmp_path / "gh_calls.log"
        (bin_dir / "git").write_text("#!/bin/sh\necho feature/hung-gh\n")
        (bin_dir / "gh").write_text(f"#!/bin/sh\necho x >> '{calls}'\nexec sleep 30\n")
        for stub in ("git", "gh"):
            (bin_dir / stub).chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(si, "GH_PR_TIMEOUT_SECONDS", 1)

        assert get_pr_status() == ""
        assert get_pr_status() == ""
        assert calls.read_text().count("x") == 1

    def test_timeout_returns_empty(self):
        """Returns empty string on subprocess timeout."""
        with patch(
            "superclaude.scripts.session_init.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="git", timeout=5),
        ):
            assert get_pr_status() == ""


# ---------------------------------------------------------------------------
# TestMain
# ---------------------------------------------------------------------------


class TestMain:
    """Test main() orchestration and output."""

    def test_main_prints_pr_status_when_present(self, capsys):
        """main() includes PR status when non-empty."""
        with (
            patch(
                "superclaude.scripts.session_init.get_pr_status",
                return_value="\U0001f7e2 PR: approved (url)",
            ),
        ):
            main()

        out = capsys.readouterr().out
        assert "PR: approved" in out

    def test_main_omits_pr_status_when_empty(self, capsys):
        """main() does not print PR line when get_pr_status returns empty."""
        with (
            patch("superclaude.scripts.session_init.get_pr_status", return_value=""),
        ):
            main()

        out = capsys.readouterr().out
        assert "PR:" not in out

    def test_main_prints_install_status(self, capsys):
        """main() closes with a line derived from the install, not a fixed block.

        Superseding an assertion on five hardcoded checkmarks, which passed
        whether or not anything they named was installed.
        """
        with (
            patch("superclaude.scripts.session_init.get_pr_status", return_value=""),
        ):
            main()

        out = capsys.readouterr().out
        assert "superclaude:" in out
        assert "Core Services Available" not in out


class TestInstallStatusLine:
    """Session start may only claim what it actually checked.

    Five checkmarks were printed unconditionally on every startup — roughly
    40-60 tokens saying the same thing whether or not any of it was installed.
    The framework was in fact absent from user scope for months while this block
    reported it ready (A2, A10).
    """

    FIXED_CLAIMS = (
        "Core Services Available",
        "Confidence Check (pre-implementation validation)",
        "Deep Research (web/MCP integration)",
        "Repository Index (token-efficient exploration)",
        "PR Status Check (Claude Code 2.1.20+)",
        "Task Auto-Cleanup (stale task removal)",
    )

    def test_no_unverified_capability_claims_remain(self):
        source = (
            Path(__file__).parent.parent.parent
            / "src"
            / "superclaude"
            / "scripts"
            / "session_init.py"
        ).read_text(encoding="utf-8")
        for claim in self.FIXED_CLAIMS:
            assert claim not in source, (
                f"session start still hardcodes {claim!r}, which nothing checks"
            )

    def test_reports_what_is_installed(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        base = tmp_path / ".claude"
        (base / "superclaude").mkdir(parents=True)
        (base / "commands" / "sc").mkdir(parents=True)
        for name in ("analyze", "review", "help"):
            (base / "commands" / "sc" / f"{name}.md").write_text("x", encoding="utf-8")
        (base / "agents").mkdir()
        (base / "agents" / "self-review.md").write_text("x", encoding="utf-8")

        line = get_install_status()

        assert "3 commands" in line
        assert "1 agent" in line
        assert "project" in line

    def test_local_scope_is_not_labelled_project(self, tmp_path: Path, monkeypatch):
        """Local and project share <project>/.claude, so a two-way test lied.

        The banner read `(project scope)` on every local install, which is the
        scope name the user has to pass back to `superclaude install`.
        """
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        base = tmp_path / ".claude"
        (base / "superclaude").mkdir(parents=True)
        (base / "commands" / "sc").mkdir(parents=True)
        (base / "commands" / "sc" / "analyze.md").write_text("x", encoding="utf-8")
        (tmp_path / "CLAUDE.local.md").write_text(
            "@.claude/superclaude/CLAUDE_SC.md\n", encoding="utf-8"
        )

        line = get_install_status()

        assert "local scope" in line
        assert "project scope" not in line

    def test_absent_install_says_so(self, tmp_path: Path, monkeypatch):
        """The line that would have caught `0 installed` the first day."""
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))

        line = get_install_status()

        assert "no commands installed" in line.lower()
