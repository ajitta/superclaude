"""MCP Fallback Hint Tracker for superclaude

Tracks per-session fallback hints so each MCP's fallback guidance is shown once.

The hook cannot check actual MCP server availability, so the hint is phrased
conditionally ("if unavailable") rather than asserting the server is down.

Behavior:
- First time an MCP is referenced in a session: Show fallback hint
- Subsequent uses: Silent, no hint

Session identity: callers should pass the `session_id` from the CC hook
stdin JSON (context_loader.py does) so the hint re-arms each CC session;
callers without one share the session "default".
"""

from __future__ import annotations

import json
from datetime import datetime

from superclaude.utils import atomic_write_json, hook_state_dir

# Storage for MCP fallback notifications (scoped to the active install)
MCP_FALLBACK_FILE = hook_state_dir() / "mcp_fallbacks.json"

# Fallback mapping (see FLAGS.md <mcp> section for flag definitions)
MCP_FALLBACKS: dict[str, str] = {
    "context7": "Tavily/WebSearch",
    "tavily": "Tavily Agent Skills (tvly CLI), then native WebSearch",
    "playwright": "playwright-cli skill if installed, else DevTools MCP (--devtools) or native WebFetch (install the MCP: superclaude mcp --servers playwright)",
    "devtools": "Playwright MCP (--play); to add DevTools: superclaude mcp --servers chrome-devtools",
}


def _load_fallback_data() -> dict[str, dict[str, str]]:
    """Load fallback notification data.

    A ledger that cannot be read or is not a JSON object reads as empty, so the
    hint shows again instead of the prompt hook crashing (context_loader calls
    this on every MCP trigger). A session entry that is not an object is
    dropped for the same reason.

    Returns:
        Dict mapping session_id to dict of {mcp_name: notified_at}
    """
    try:
        if not MCP_FALLBACK_FILE.exists():
            return {}
        data = json.loads(MCP_FALLBACK_FILE.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        # ValueError: JSONDecodeError and UnicodeDecodeError
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: hints for key, hints in data.items() if isinstance(hints, dict)}


def _save_fallback_data(data: dict[str, dict[str, str]]) -> None:
    """Save fallback notification data."""
    try:
        atomic_write_json(MCP_FALLBACK_FILE, data)
    except OSError:
        pass  # Best-effort: fallback still works without persistence


def check_mcp_and_notify(mcp_name: str, session_id: str | None = None) -> str | None:
    """Return the fallback hint on first reference this session.

    Does NOT check actual server availability — only tracks whether the
    hint was already shown this session. The hint is phrased conditionally:
    the hook has no way to check whether the MCP server is actually
    connected, so it must not assert unavailability.

    Args:
        mcp_name: Name of the MCP server
        session_id: CC session id from the hook stdin JSON; callers without
            one share the session "default"

    Returns:
        Hint string if first time, None if already shown
    """
    mcp_lower = mcp_name.lower()
    data = _load_fallback_data()
    seen = data.setdefault(session_id or "default", {})
    if mcp_lower in seen:
        return None

    seen[mcp_lower] = datetime.now().isoformat()
    _save_fallback_data(data)
    fallback = MCP_FALLBACKS.get(mcp_lower, "Native")
    return f"ℹ️ If {mcp_name} MCP is unavailable, fall back to: {fallback}"
