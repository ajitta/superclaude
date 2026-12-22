"""Tests for loop_guard.py circuit breaker hook.

Contract:
- PostToolUse records a signature (tool_name + input_fingerprint) when the
  tool_response indicates an error. Entries outside a 15-min sliding window
  are purged.
- PreToolUse reads the state and blocks if the prospective call's signature
  has accumulated >=5 error entries in the window.
- Env var SUPERCLAUDE_LOOP_GUARD=0 disables the guard (never blocks).
- Failure modes (bad stdin, write failure, etc.) fail open: the hook prints
  nothing, so Claude Code's own permission flow decides. A legacy
  `{"decision": "approve"}` would skip that prompt (official hooks
  reference: approve maps to permissionDecision allow).
- State file is scoped to <claude_base>/.superclaude_hooks/loop_guard_<key>.json.
"""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

GUARD_SCRIPT = (
    Path(__file__).parent.parent.parent
    / "src"
    / "superclaude"
    / "scripts"
    / "loop_guard.py"
)

BLOCK_THRESHOLD = 5

# Captured at import, before any fixture can redirect HOME, so the assertion
# below is about the developer's actual home directory and not a sandbox.
REAL_HOME_STATE = Path(os.path.expanduser("~")) / ".claude" / ".superclaude_hooks"


def run_guard(
    payload: dict,
    project_dir: Path,
    env_override: dict | None = None,
) -> dict:
    """Invoke loop_guard.py with given hook payload; return parsed JSON output."""
    stdin_data = json.dumps(payload)
    env = os.environ.copy()
    env.pop("SUPERCLAUDE_LOOP_GUARD", None)
    env["CLAUDE_PROJECT_DIR"] = str(project_dir)
    if env_override:
        env.update(env_override)

    result = subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)],
        input=stdin_data,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, f"guard crashed: {result.stderr}"
    return json.loads(result.stdout.strip() or "{}")


def post_event(tool_name: str, command: str, error: str) -> dict:
    """Build a PostToolUse payload representing a failed Bash/Edit/Write call."""
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_input": {"command": command}
        if tool_name == "Bash"
        else {"file_path": command},
        "tool_response": {"error": error, "exit_code": 1},
    }


def pre_event(tool_name: str, command: str) -> dict:
    """Build a PreToolUse payload for a prospective call."""
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": {"command": command}
        if tool_name == "Bash"
        else {"file_path": command},
    }


def state_file(project_dir: Path) -> Path:
    """Resolve loop_guard's state file the same way superclaude.utils does.

    Mirrors hook_state_dir() / f"loop_guard_{project_key()}.json" without
    importing the resolvers, which read CLAUDE_PROJECT_DIR from the *test*
    process rather than the guard subprocess.
    """
    key = hashlib.md5(str(project_dir).encode()).hexdigest()[:8]
    parent = project_dir / ".claude" / ".superclaude_hooks"
    parent.mkdir(parents=True, exist_ok=True)
    return parent / f"loop_guard_{key}.json"


@pytest.fixture
def project_dir(tmp_path):
    # The superclaude/ marker makes claude_base() resolve to this tmp project
    # instead of falling back to the real ~/.claude, keeping tests hermetic.
    (tmp_path / ".claude" / "superclaude").mkdir(parents=True)
    return tmp_path


class TestApprove:
    """PreToolUse stays silent by default."""

    def test_fresh_state_approves(self, project_dir):
        result = run_guard(pre_event("Bash", "ls -la"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_post_event_approves(self, project_dir):
        """PostToolUse never blocks — it only records."""
        result = run_guard(post_event("Bash", "false", "command failed"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_successful_post_does_not_record(self, project_dir):
        """PostToolUse without error signal must not increment counters."""
        good = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
            "tool_response": {"exit_code": 0, "stdout": "ok"},
        }
        # 10 successes, then a pre-event on the same command → silent
        for _ in range(10):
            run_guard(good, project_dir)
        result = run_guard(pre_event("Bash", "ls"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_unknown_event_approves(self, project_dir):
        result = run_guard(
            {"hook_event_name": "Something", "tool_name": "Bash"},
            project_dir,
        )
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_empty_stdin_approves(self, project_dir):
        result = run_guard({}, project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides


class TestBlockAfterRepeats:
    """PreToolUse blocks after 5 identical error signatures in window."""

    def test_blocks_at_fifth_repeat(self, project_dir):
        """5 identical errors → 6th PreToolUse for same signature blocked."""
        for _ in range(BLOCK_THRESHOLD):
            run_guard(
                post_event("Bash", "make broken", "undefined symbol xyz"), project_dir
            )
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result["decision"] == "block"
        assert "circuit breaker" in result["reason"].lower()

    def test_four_errors_do_not_block(self, project_dir):
        for _ in range(BLOCK_THRESHOLD - 1):
            run_guard(
                post_event("Bash", "make broken", "undefined symbol xyz"), project_dir
            )
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_block_message_is_actionable(self, project_dir):
        for _ in range(BLOCK_THRESHOLD):
            run_guard(
                post_event("Bash", "make broken", "undefined symbol xyz"), project_dir
            )
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result["decision"] == "block"
        # Should suggest changing approach
        reason = result["reason"].lower()
        assert "approach" in reason or "different" in reason or "change" in reason


class TestStateIsolation:
    """Different signatures accumulate independently; success resets."""

    def test_different_commands_do_not_accumulate(self, project_dir):
        """4 errors of cmd-A + 1 error of cmd-B → neither blocked."""
        for _ in range(4):
            run_guard(post_event("Bash", "cmd-A", "err-A"), project_dir)
        run_guard(post_event("Bash", "cmd-B", "err-B"), project_dir)
        assert run_guard(pre_event("Bash", "cmd-A"), project_dir) == {}
        assert run_guard(pre_event("Bash", "cmd-B"), project_dir) == {}

    def test_successful_call_resets_signature(self, project_dir):
        """4 errors, 1 success on same signature, 4 more errors → no block."""
        for _ in range(4):
            run_guard(post_event("Bash", "flaky", "transient error"), project_dir)
        # success clears counter
        good = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "flaky"},
            "tool_response": {"exit_code": 0, "stdout": "ok"},
        }
        run_guard(good, project_dir)
        for _ in range(4):
            run_guard(post_event("Bash", "flaky", "transient error"), project_dir)
        result = run_guard(pre_event("Bash", "flaky"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_different_tools_do_not_cross_pollute(self, project_dir):
        """5 Edit errors on foo.py must not block Bash on foo.py."""
        for _ in range(BLOCK_THRESHOLD):
            run_guard(post_event("Edit", "foo.py", "string not found"), project_dir)
        assert run_guard(pre_event("Bash", "foo.py"), project_dir) == {}


class TestEnvOptOut:
    def test_env_var_disables_guard(self, project_dir):
        """SUPERCLAUDE_LOOP_GUARD=0 → never blocks regardless of state."""
        for _ in range(BLOCK_THRESHOLD):
            run_guard(post_event("Bash", "make broken", "err"), project_dir)
        result = run_guard(
            pre_event("Bash", "make broken"),
            project_dir,
            env_override={"SUPERCLAUDE_LOOP_GUARD": "0"},
        )
        assert result == {}  # silent: Claude Code's own permission flow decides


class TestSlidingWindow:
    def test_stale_entries_expire(self, project_dir):
        """Entries older than window should not count toward block."""
        # Seed state file directly with 5 old entries
        state_path = state_file(project_dir)
        old_ts = time.time() - (16 * 60)  # 16 min ago, outside 15-min window
        state = {
            "entries": [
                {
                    "signature": "Bash::make broken",
                    "ts": old_ts,
                    "kind": "error",
                }
                for _ in range(BLOCK_THRESHOLD)
            ]
        }
        state_path.write_text(json.dumps(state))
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    def test_recent_entries_still_block(self, project_dir):
        state_path = state_file(project_dir)
        recent_ts = time.time() - 60  # 1 min ago
        state = {
            "entries": [
                {
                    "signature": "Bash::make broken",
                    "ts": recent_ts,
                    "kind": "error",
                }
                for _ in range(BLOCK_THRESHOLD)
            ]
        }
        state_path.write_text(json.dumps(state))
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result["decision"] == "block"


class TestFailureModes:
    def test_malformed_state_file_approves(self, project_dir):
        """Corrupted state file must not crash the hook (fail open)."""
        state_path = state_file(project_dir)
        state_path.write_text("not valid json {{{")
        result = run_guard(pre_event("Bash", "ls"), project_dir)
        assert result == {}  # silent: Claude Code's own permission flow decides

    @pytest.mark.parametrize(
        "raw",
        [b"\xff\xfe not utf-8", b"[" * 100_000 + b"]" * 100_000],
        ids=["not-utf8", "nested-past-recursion-limit"],
    )
    def test_an_unreadable_state_file_is_replaced(self, project_dir, raw):
        """A state file that cannot be decoded reads as empty and is rewritten.

        The error used to reach main()'s catch-all, so the file was never
        replaced and the breaker stayed off until the file aged out.
        """
        state_path = state_file(project_dir)
        state_path.write_bytes(raw)
        for _ in range(BLOCK_THRESHOLD):
            run_guard(post_event("Bash", "make broken", "error: boom"), project_dir)
        assert json.loads(state_path.read_text(encoding="utf-8"))["entries"]
        result = run_guard(pre_event("Bash", "make broken"), project_dir)
        assert result["decision"] == "block"

    def test_missing_claude_dir_auto_creates(self, tmp_path):
        """If .claude/ missing, guard should not crash — create on write."""
        result = run_guard(post_event("Bash", "foo", "err"), tmp_path)
        assert result == {}  # silent: Claude Code's own permission flow decides


class TestNoRealHomeFootprint:
    """The suite must not write into the developer's own ~/.claude.

    claude_base() falls back to the real home whenever the project dir has no
    .claude/superclaude marker, which every bare tmp_path lacks. Each run used to
    leave a fresh loop_guard_<md5(tmp_path)>.json behind; 29 had accumulated.
    """

    def test_guard_leaves_no_footprint_in_the_real_home(self, tmp_path: Path):
        before = set(REAL_HOME_STATE.glob("*")) if REAL_HOME_STATE.exists() else set()

        run_guard(post_event("Bash", "footprint-probe", "boom"), tmp_path)

        after = set(REAL_HOME_STATE.glob("*")) if REAL_HOME_STATE.exists() else set()
        assert after == before, (
            "the suite wrote into the real ~/.claude: "
            f"{sorted(p.name for p in after - before)}"
        )


class TestPostToolUseFailure:
    """Claude Code reports a failed call on PostToolUseFailure, not PostToolUse.

    The hooks reference: PostToolUse runs "After a tool call succeeds" and
    PostToolUseFailure "After a tool call fails"; the failure payload carries
    ``tool_name``, ``tool_input`` and a top-level ``error`` string, with no
    ``tool_response``. Registered on PostToolUse alone, the guard never saw a
    failure, so the breaker could never trip.
    """

    @staticmethod
    def failure_event(command: str) -> dict:
        # Shape copied from the hooks reference's PostToolUseFailure input.
        return {
            "hook_event_name": "PostToolUseFailure",
            "tool_name": "Bash",
            "tool_input": {"command": command, "description": "Run test suite"},
            "tool_use_id": "toolu_01ABC123",
            "error": "Exit code 1\nError: Cannot find module 'express'",
            "is_interrupt": False,
            "duration_ms": 4187,
        }

    def test_loop_guard_registered_on_post_tool_use_failure(self):
        hooks = json.loads(
            (GUARD_SCRIPT.parent.parent / "hooks" / "hooks.json").read_text(
                encoding="utf-8"
            )
        )["hooks"]
        groups = hooks.get("PostToolUseFailure", [])
        matchers = [
            g.get("matcher")
            for g in groups
            for h in g.get("hooks", [])
            if h.get("command") == "superclaude hook loop_guard"
        ]
        # The same tools PreToolUse guards, or a failure on one of them goes
        # uncounted while its retry is still checked.
        assert matchers == ["Edit|Write|Bash"], matchers

    def test_post_tool_use_failure_event_counts_as_error(self, project_dir):
        result = run_guard(self.failure_event("npm test"), project_dir)
        assert result == {}  # recording never prints
        entries = json.loads(state_file(project_dir).read_text(encoding="utf-8"))[
            "entries"
        ]
        assert [(e["signature"], e["kind"]) for e in entries] == [
            ("Bash::npm test", "error")
        ]

    def test_failure_events_trip_the_breaker(self, project_dir):
        for _ in range(BLOCK_THRESHOLD):
            run_guard(self.failure_event("npm test"), project_dir)
        result = run_guard(pre_event("Bash", "npm test"), project_dir)
        assert result["decision"] == "block"

    def test_failure_without_an_error_field_still_counts(self, project_dir):
        """The event itself is the failure signal; the error text is display."""
        event = self.failure_event("npm test")
        del event["error"]
        run_guard(event, project_dir)
        entries = json.loads(state_file(project_dir).read_text(encoding="utf-8"))[
            "entries"
        ]
        assert [e["kind"] for e in entries] == ["error"]
