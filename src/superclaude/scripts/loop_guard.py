#!/usr/bin/env python3
"""Circuit-breaker hook: stop runaway loops of identical errors.

Contract:
- PostToolUseFailure(Edit|Write|Bash): always record an error signature.
  Claude Code fires this event, not PostToolUse, after a tool call fails;
  its payload carries a top-level ``error`` string and no ``tool_response``.
- PostToolUse(Edit|Write|Bash): record an error signature when tool_response
  indicates failure (kept as a fallback heuristic — which event a non-zero
  Bash exit arrives on is not pinned down). Otherwise the call succeeded and
  clears the error entries for the same signature.
- PreToolUse(Edit|Write|Bash): if a matching signature has accumulated
  >=5 error entries within a 15-minute window, block and prompt for a
  change of approach.

State lives at <claude_base>/.superclaude_hooks/loop_guard_<project_key>.json —
ephemeral, regenerable, and removed by ``superclaude uninstall`` with the rest of
the scope. Fail-open on any error. Opt out with SUPERCLAUDE_LOOP_GUARD=0.

Output: only a block prints anything. An allowed call, a PostToolUse or
PostToolUseFailure record, the opt-out and every failure path print nothing — the legacy
`{"decision": "approve"}` maps to permissionDecision "allow" (official
hooks reference) and would skip Claude Code's permission prompt for every
Edit, Write and Bash call this hook sees.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from superclaude.utils import (
    atomic_write_json,
    force_utf8_stdio,
    hook_state_dir,
    project_key,
    read_hook_input,
)

BLOCK_THRESHOLD = 5
WINDOW_SECONDS = 15 * 60


def _state_path() -> Path:
    return hook_state_dir() / f"loop_guard_{project_key()}.json"


def _block(reason: str) -> None:
    print(json.dumps({"decision": "block", "reason": reason}))


def _load_state(path: Path) -> dict:
    try:
        if not path.is_file():
            return {"entries": []}
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "entries" not in data:
            return {"entries": []}
        if not isinstance(data["entries"], list):
            return {"entries": []}
        return data
    except (OSError, ValueError, RecursionError):
        # ValueError: bad JSON or bytes that are not UTF-8. Reading as empty
        # lets the next save replace the file; an uncaught error here reached
        # main()'s catch-all, which left the breaker off until the file aged out.
        return {"entries": []}


def _save_state(path: Path, state: dict) -> None:
    # Atomic (temp file + os.replace): under concurrent same-cwd subagent
    # fan-out a reader or competing writer never sees a half-written state
    # file, which would parse-fail and silently reset the error history.
    # utils imports tempfile only when it writes, so the PreToolUse path,
    # which never writes, does not pay for it.
    try:
        atomic_write_json(path, state, indent=None)
    except OSError:
        pass  # Fail open — don't crash the hook on write failure


def _input_fingerprint(tool_name: str, tool_input: dict) -> str:
    """Build a stable fingerprint from the tool's primary input field."""
    if not isinstance(tool_input, dict):
        return ""
    key = "command" if tool_name == "Bash" else "file_path"
    return str(tool_input.get(key, "")).strip()[:120]


def _signature(tool_name: str, tool_input: dict) -> str:
    return f"{tool_name}::{_input_fingerprint(tool_name, tool_input)}"


def _is_error(tool_response) -> bool:
    """Detect whether a tool_response indicates failure.

    Heuristics across tools: non-zero exit_code (Bash), or explicit 'error'
    field with content (Edit/Write/generic), or 'is_error' flag.
    """
    if not isinstance(tool_response, dict):
        return False
    if tool_response.get("is_error") is True:
        return True
    exit_code = tool_response.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return True
    error = tool_response.get("error")
    if isinstance(error, str) and error.strip():
        return True
    return False


def _prune(entries: list, now: float) -> list:
    cutoff = now - WINDOW_SECONDS
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        ts = e.get("ts")
        if not isinstance(ts, (int, float)):
            continue
        if ts < cutoff:
            continue
        out.append(e)
    return out


def _handle_post(data: dict, failed: bool = False) -> None:
    """Record one finished call; ``failed`` comes from PostToolUseFailure."""
    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input", {}) or {}
    tool_response = data.get("tool_response", {})
    sig = _signature(tool_name, tool_input)
    path = _state_path()
    state = _load_state(path)
    now = time.time()
    entries = _prune(state.get("entries", []), now)
    if failed or _is_error(tool_response):
        entries.append({"signature": sig, "ts": now, "kind": "error"})
    else:
        # Successful call on this signature clears its error entries
        entries = [e for e in entries if e.get("signature") != sig]
    state["entries"] = entries
    _save_state(path, state)


def _handle_pre(data: dict) -> None:
    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input", {}) or {}
    sig = _signature(tool_name, tool_input)
    path = _state_path()
    state = _load_state(path)
    now = time.time()
    entries = _prune(state.get("entries", []), now)
    count = sum(
        1 for e in entries if e.get("signature") == sig and e.get("kind") == "error"
    )
    if count >= BLOCK_THRESHOLD:
        _block(
            f"Circuit breaker: same tool call signature failed {count} times "
            f"in the last 15 min. Change your approach — try a different "
            f"tool, a different file/command, or ask the user for guidance "
            f"before retrying. (Set SUPERCLAUDE_LOOP_GUARD=0 to disable.)"
        )


def main() -> None:
    try:
        if os.environ.get("SUPERCLAUDE_LOOP_GUARD", "1") == "0":
            return

        data = read_hook_input()
        if data is None:
            return

        event = data.get("hook_event_name", "")
        if event == "PreToolUse":
            _handle_pre(data)
        elif event == "PostToolUse":
            _handle_post(data)
        elif event == "PostToolUseFailure":
            _handle_post(data, failed=True)
    except Exception:
        # Catch-all fail-open — never break the user's flow
        return


if __name__ == "__main__":
    force_utf8_stdio()
    main()
