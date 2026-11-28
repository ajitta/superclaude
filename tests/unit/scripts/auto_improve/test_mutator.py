"""Tests for Mutator wrapper around `claude -p` headless CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from unittest.mock import MagicMock, patch

import pytest

from superclaude.scripts.auto_improve.mutator import (
    DEFAULT_MODEL,
    MutationResult,
    Mutator,
)

# The mutator runs claude through run_argv_tree, which kills the process tree
# on timeout (test_mutator_timeout_kills_tree runs it for real).
RUN = "superclaude.scripts.auto_improve.mutator.run_argv_tree"


def _fake_claude_response(rationale: str, tokens: int = 1234) -> str:
    """Mimic `claude -p --output-format json` output payload shape."""
    return json.dumps(
        {
            "type": "result",
            "result": rationale,
            "usage": {"input_tokens": tokens // 2, "output_tokens": tokens // 2},
        }
    )


def _completed(stdout: str, returncode: int = 0):
    proc = MagicMock()
    proc.stdout = stdout
    proc.stderr = ""
    proc.returncode = returncode
    return proc


def test_mutator_calls_claude_cli_with_sonnet_default(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("reduced lr"))
        m = Mutator()
        result = m.mutate(worktree_path=tmp_path)
    args, kwargs = run.call_args
    cmd = args[0]
    binary = cmd[0].lower()
    assert binary.endswith("claude") or binary.endswith("claude.exe")
    assert "-p" in cmd
    assert "--model" in cmd
    assert cmd[cmd.index("--model") + 1] == DEFAULT_MODEL
    assert isinstance(result, MutationResult)
    assert result.rationale == "reduced lr"


def test_mutator_strips_bash_from_tools(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator().mutate(worktree_path=tmp_path)
    cmd = run.call_args.args[0]
    assert "--allowed-tools" in cmd
    tools_arg = cmd[cmd.index("--allowed-tools") + 1]
    assert "Bash" not in tools_arg
    assert "Edit" in tools_arg
    assert "Write" in tools_arg


def test_mutator_passes_worktree_as_cwd(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator().mutate(worktree_path=tmp_path)
    assert run.call_args.kwargs.get("cwd") == str(tmp_path)


def test_mutator_returns_rationale_files_tokens(tmp_path):
    payload = json.dumps(
        {
            "type": "result",
            "result": "tweaked dropout",
            "usage": {"input_tokens": 100, "output_tokens": 200},
        }
    )
    with patch(RUN) as run:
        run.return_value = _completed(payload)
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.rationale == "tweaked dropout"
    assert result.tokens_used == 300
    assert result.error is None


def test_mutator_returns_error_on_empty_rationale(tmp_path):
    payload = json.dumps(
        {
            "type": "result",
            "result": "   ",
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }
    )
    with patch(RUN) as run:
        run.return_value = _completed(payload)
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.error is not None
    assert "rationale" in result.error.lower()


def test_mutator_model_override_via_arg(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator(model="opus").mutate(worktree_path=tmp_path)
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("--model") + 1] == "opus"


def test_mutator_returns_error_on_nonzero_exit(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed("", returncode=2)
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.error is not None
    assert "exit" in result.error.lower() or "claude" in result.error.lower()


def test_mutator_handles_malformed_json(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed("not json", returncode=0)
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.error is not None


def test_mutator_passes_timeout_to_subprocess(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator(timeout=120).mutate(worktree_path=tmp_path)
    assert run.call_args.kwargs.get("timeout") == 120


def test_mutator_returns_error_on_timeout(tmp_path):
    with patch(RUN, side_effect=subprocess.TimeoutExpired("claude", 5)):
        result = Mutator(timeout=5).mutate(worktree_path=tmp_path)
    assert result.error is not None
    assert "timeout" in result.error.lower()


def test_mutator_pipes_prompt_via_stdin(tmp_path):
    """claude CLI flags --allowed-tools and --add-dir are variadic and absorb
    a trailing positional prompt. Mutator must pass prompt via stdin instead.
    Regression guard for the "Input must be provided" failure observed in
    actual mutation runs.
    """
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator(prompt="optimize the metric").mutate(worktree_path=tmp_path)
    cmd = run.call_args.args[0]
    assert "optimize the metric" not in cmd  # prompt NOT in argv
    assert run.call_args.kwargs.get("input") == "optimize the metric"


def test_mutator_refusal_is_not_accepted_as_rationale(tmp_path):
    # claude -p returns rc=0 on a safety refusal with the refusal text in
    # `result`; without classification that text became the mutation rationale.
    payload = json.loads(_fake_claude_response("I can't help with that."))
    payload["stop_reason"] = "refusal"
    payload["stop_details"] = {"category": "cyber"}
    with patch(RUN) as run:
        run.return_value = _completed(json.dumps(payload))
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.refused is True
    assert result.refusal_category == "cyber"
    assert result.rationale == ""
    assert result.error is not None and "refused" in result.error
    assert result.tokens_used == 1234


def test_mutator_normal_result_is_not_refused(tmp_path):
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("reduced lr"))
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.refused is False
    assert result.refusal_category == ""


def test_mutator_subtype_refusal_without_stop_reason_is_unknown_category(tmp_path):
    payload = json.loads(_fake_claude_response("declined"))
    payload["subtype"] = "error_refusal"
    with patch(RUN) as run:
        run.return_value = _completed(json.dumps(payload))
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.refused is True
    assert result.refusal_category == "unknown"


def test_mutator_refusal_with_blank_result_reports_refusal_not_r3(tmp_path):
    payload = json.loads(_fake_claude_response("   "))
    payload["stop_reason"] = "refusal"
    with patch(RUN) as run:
        run.return_value = _completed(json.dumps(payload))
        result = Mutator().mutate(worktree_path=tmp_path)
    assert result.refused is True
    assert "refused" in (result.error or "")
    assert "R3" not in (result.error or "")


def test_mutator_runs_under_accept_edits_not_bypass(tmp_path):
    """Unattended for hours with Edit/Write: acceptEdits auto-accepts edits
    inside the worktree (cwd + --add-dir) and lets Claude Code deny the rest;
    bypassPermissions would let an absolute-path edit reach the main tree."""
    with patch(RUN) as run:
        run.return_value = _completed(_fake_claude_response("x"))
        Mutator().mutate(worktree_path=tmp_path)
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
    assert "bypassPermissions" not in cmd


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shebang fake claude")
def test_mutator_timeout_kills_tree(tmp_path, monkeypatch):
    """A fake `claude` on PATH starts a grandchild that would write a marker
    after 2 s; the timeout must kill it with the claude process."""
    marker = tmp_path / "survived"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c',\n"
        f"    \"import time; time.sleep(2); open({str(marker)!r}, 'w').close()\"])\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    worktree = tmp_path / "wt"
    worktree.mkdir()

    start = time.monotonic()
    result = Mutator(timeout=1).mutate(worktree_path=worktree)

    assert result.error is not None and "timeout" in result.error.lower()
    assert time.monotonic() - start < 2.5
    time.sleep(2.5)
    assert not marker.exists(), "the claude grandchild outlived the timeout"
