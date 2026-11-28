"""Every hook's own subprocess timeouts end before Claude Code's hook timeout.

Claude Code's timer starts before the hook's first subprocess does. When the
inner budget equals or exceeds the ``timeout`` in hooks.json, Claude Code kills
the hook first, and whatever the hook does on its own timeout — the message,
the cache entry — never happens. Each case names its hooks.json command
literally and adds the inner timeouts of the worst path through the hook; the
two seconds of headroom cover interpreter start-up and the rest of the hook.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import superclaude
from superclaude.scripts import insight_writer, prettier_hook, session_init

HEADROOM_SECONDS = 2


def _hooks_json_timeouts(event: str, command: str) -> list[int]:
    hooks = json.loads(
        (Path(superclaude.__file__).parent / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )["hooks"]
    return [
        h["timeout"]
        for group in hooks.get(event, [])
        for h in group.get("hooks", [])
        if h.get("command") == command
    ]


@pytest.mark.parametrize(
    ("event", "command", "inner_budget"),
    [
        pytest.param(
            "PostToolUse",
            "superclaude hook prettier_hook",
            lambda: prettier_hook.PRETTIER_TIMEOUT_SECONDS,
            id="prettier_hook",
        ),
        pytest.param(
            "SessionStart",
            "superclaude hook session_init",
            # git branch, then gh pr view on a cache miss
            lambda: (
                session_init.GIT_BRANCH_TIMEOUT_SECONDS
                + session_init.GH_PR_TIMEOUT_SECONDS
            ),
            id="session_init",
        ),
        pytest.param(
            "SessionStart",
            "superclaude hook insight_writer pending-count-from-hook",
            # the session baseline: one git status
            lambda: insight_writer.GIT_STATUS_TIMEOUT_SECONDS,
            id="insight_writer-SessionStart",
        ),
        pytest.param(
            "Stop",
            "superclaude hook insight_writer request-from-hook",
            # did this session change code: one git status
            lambda: insight_writer.GIT_STATUS_TIMEOUT_SECONDS,
            id="insight_writer-Stop",
        ),
    ],
)
def test_inner_timeouts_below_hooks_json_timeout(
    event: str, command: str, inner_budget: Callable[[], int]
) -> None:
    timeouts = _hooks_json_timeouts(event, command)
    assert timeouts, f"hooks.json registers no {command!r} on {event}"
    for t in timeouts:
        assert inner_budget() + HEADROOM_SECONDS <= t, (command, inner_budget(), t)


def test_stop_runs_git_status_once(monkeypatch) -> None:
    """The Stop budget above counts one git status; a second call doubles it.

    With no baseline recorded, the change check runs git status once and uses
    that output for both the fingerprint and the dirty-tree fallback.
    """
    calls: list[list[str]] = []

    class _Done:
        returncode = 0
        stdout = " M src/app.py\n"

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _Done()

    monkeypatch.setattr(insight_writer.subprocess, "run", fake_run)
    monkeypatch.setattr(
        insight_writer, "_session_baseline_file", lambda _sid: Path("/nonexistent")
    )
    assert insight_writer._session_changed_code("sid") is True
    assert len(calls) == 1, calls
