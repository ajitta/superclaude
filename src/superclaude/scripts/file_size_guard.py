#!/usr/bin/env python3
"""PreToolUse hook that blocks Read calls on large files to prevent token explosion.

Proactive token conservation: blocks full-file reads of 30KB or more, pushing the
model toward symbol-aware tools, Grep, or paginated Read instead.

Threshold: 30KB (token conservation, not CC hard limit).
Bypass: limit parameter, pages parameter (PDF), binary extensions, files
        under 30KB.

Respects SUPERCLAUDE_SIZE_GUARD=0 env var to disable.
Prints {"decision": "block", "reason": ...} for a blocked Read and nothing
otherwise: the legacy "approve" maps to permissionDecision "allow" (official
hooks reference), which would skip Claude Code's own permission prompt for
every Read this hook lets through.
"""

import json
import os
from pathlib import Path

from superclaude.utils import force_utf8_stdio, read_hook_input

# 30KB — proactive token conservation threshold
SIZE_THRESHOLD = 30_000

# Extensions to skip (binary/image files have different Read paths)
BINARY_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".ico",
    ".webp",
    ".svg",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".bz2",
    ".7z",
    ".rar",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".otf",
    ".mp3",
    ".mp4",
    ".wav",
    ".avi",
    ".mov",
    ".webm",
    ".pyc",
    ".pyo",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".ipynb",
}

# Code/JSON extensions for context-aware block messages
JSON_EXTENSIONS = {".json", ".jsonl", ".ndjson"}


def _block_message(size: int, ext: str) -> str:
    """Generate context-aware block message based on file extension."""
    size_kb = size // 1000  # decimal KB, the unit SIZE_THRESHOLD uses
    if ext in JSON_EXTENSIONS:
        return (
            f"File is {size_kb}KB ({size:,} bytes) — at or over the safe Read "
            f"threshold (30KB). Use jq to query specific fields (e.g., jq '.key' file{ext}) "
            f"or Read with limit parameter (e.g., limit=500)."
        )
    return (
        f"File is {size_kb}KB ({size:,} bytes) — at or over the safe Read "
        f"threshold (30KB). Use limit parameter (e.g., limit=500) or Grep to search "
        f"for specific content."
    )


def _block_reason(tool_input: object) -> str | None:
    """Why this Read should be blocked, or None to let it through.

    A malformed payload (``tool_input`` that is not an object, a ``file_path``
    that is not a string) is let through: the guard has nothing to measure.
    """
    if not isinstance(tool_input, dict):
        return None
    # If limit or pages is set, caller is paginating — allow
    if tool_input.get("limit") is not None or tool_input.get("pages") is not None:
        return None
    file_path = tool_input.get("file_path", "")
    if not isinstance(file_path, str) or not file_path:
        return None
    ext = Path(file_path).suffix.lower()
    # Binary files have different Read paths
    if ext in BINARY_EXTENSIONS or not os.path.isfile(file_path):
        return None
    size = os.path.getsize(file_path)
    return _block_message(size, ext) if size >= SIZE_THRESHOLD else None


def main() -> None:
    reason = None
    # Respect opt-out env var
    if os.environ.get("SUPERCLAUDE_SIZE_GUARD", "1") != "0":
        data = read_hook_input()
        try:
            if data is not None:
                reason = _block_reason(data.get("tool_input"))
        except OSError:
            pass  # Don't block on hook errors — fail open

    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    force_utf8_stdio()
    main()
