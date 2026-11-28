"""SessionStart hook: warn about stale Claude Code memory entries.

Scans the current project's CC memory directory and reports any entry whose
`verified: <YYYY-MM-DD>` frontmatter is older than the threshold (default 90
days; configurable via SUPERCLAUDE_MEMORY_STALE_DAYS).

The report is SessionStart JSON on stdout: ``hookSpecificOutput.additionalContext``
puts it in Claude's context and ``systemMessage`` shows it to the user. It used
to go to stderr, which nobody sees from a hook that exits 0.

Non-blocking: exits 0 even when stale entries are found. The warning's only
purpose is to convert silent memory degradation into a visible signal.

Source: docs/archive/specs/retrospective-followups-discovery-ajitta-2026-04-25.md (A2).
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from pathlib import Path

from superclaude.utils import (
    claude_projects_dir_name,
    force_utf8_stdio,
    project_root,
    user_claude_dir,
)

DEFAULT_THRESHOLD_DAYS = 90
ENV_THRESHOLD = "SUPERCLAUDE_MEMORY_STALE_DAYS"


def home_projects() -> Path:
    """Claude Code's ``projects/`` directory, where it writes auto memory.

    The user directory, not ``claude_base()``: this directory belongs to Claude
    Code, which writes auto memory under its own user directory (``~/.claude``,
    or ``$CLAUDE_CONFIG_DIR`` when set; ADR-0002) whatever scope superclaude was
    installed into. Only the project anchor below is ours. Resolved per call so
    a redirected home or config directory is honoured.
    """
    return user_claude_dir() / "projects"


VERIFIED_RE = re.compile(r"^verified:\s*(\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)


def resolve_threshold() -> int:
    """Read the threshold from env, falling back to the default on bad input.

    Zero / negative values fall back too — we never silently disable the scan.
    """
    raw = os.environ.get(ENV_THRESHOLD)
    if not raw:
        return DEFAULT_THRESHOLD_DAYS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_THRESHOLD_DAYS
    if value <= 0:
        return DEFAULT_THRESHOLD_DAYS
    return value


def _parse_verified(text: str) -> date | None:
    match = VERIFIED_RE.search(text)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def scan_stale_entries(memory_dir: Path, threshold_days: int) -> list[Path]:
    """Return memory files whose `verified:` is older than `threshold_days`."""
    if not memory_dir.is_dir():
        return []
    today = date.today()
    stale: list[Path] = []
    for path in sorted(memory_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        verified = _parse_verified(text)
        if verified is None:
            continue
        if (today - verified).days > threshold_days:
            stale.append(path)
    return stale


def project_memory_dir() -> Path:
    """Locate the active project's CC memory directory.

    Anchored on ``project_root()``, not the hook's CWD: CC encodes the project
    root into the directory name, so a hook firing from a subdirectory would
    encode a path that has no memory directory and the scan would silently
    return nothing. The name itself comes from ``claude_projects_dir_name``,
    the one encoder shared with insight_writer.
    """
    return home_projects() / claude_projects_dir_name(str(project_root())) / "memory"


def main() -> int:
    threshold = resolve_threshold()
    stale = scan_stale_entries(project_memory_dir(), threshold)
    if stale:
        names = ", ".join(p.name for p in stale)
        warning = (
            f"⚠️ {len(stale)} memory entries verified > {threshold} days ago: "
            f"[{names}] — re-check them before relying on them"
        )
        print(
            json.dumps(
                {
                    "systemMessage": warning,
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": warning,
                    },
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    force_utf8_stdio()
    raise SystemExit(main())
