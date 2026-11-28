#!/usr/bin/env python3
"""PostToolUse hook for running prettier on JS/TS files.

Runs prettier on edited files with supported extensions under the project
root. Cross-platform compatible (Windows/macOS/Linux).
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from superclaude.utils import (
    force_utf8_stdio,
    path_in_project,
    project_root,
    read_hook_input,
    run_argv_tree,
)

PRETTIER_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx"}

# Below the hook's `timeout` in hooks.json (30 s): Claude Code's timer starts
# first, so an equal value let Claude Code kill the hook before this timeout
# fired. tests/unit/test_hook_timeouts.py holds the margin.
PRETTIER_TIMEOUT_SECONDS = 25

_ON_WINDOWS = sys.platform == "win32"

# Characters cmd.exe acts on when it re-parses a batch file's command line.
# CreateProcess runs a .cmd/.bat target through cmd.exe, and Python's argv
# quoting does not escape these, so a file named `a&calc&.ts` would run calc
# (`!` expands variables under delayed expansion).
_CMD_METACHARS = frozenset('&|^%"<>!')


def _find_prettier() -> str | None:
    """Absolute path of prettier: the project-local install first, then PATH.

    ``shutil.which`` picks ``prettier.cmd`` on Windows (PATHEXT) and the POSIX
    script elsewhere. Spawning the extension-less ``node_modules/.bin/prettier``
    directly fails on Windows with WinError 193 (not a valid Win32 application),
    which used to be swallowed as "prettier not installed". The lookup is
    anchored on the project root because hook CWD is not the project root.
    """
    local_bin = project_root() / "node_modules" / ".bin"
    search = str(local_bin) + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("prettier", path=search)


def _unsafe_for_cmd(path: str) -> bool:
    """Whether ``path`` holds a character cmd.exe would act on (H-8)."""
    return any(ch in _CMD_METACHARS for ch in path)


def main() -> None:
    data = read_hook_input()
    if data is None:
        return

    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    file_path = tool_input.get("file_path", "")
    if not isinstance(file_path, str) or not file_path:
        return

    path = Path(file_path)
    if path.suffix.lower() not in PRETTIER_EXTENSIONS:
        return
    # The prettier found is the project's own; a file outside the project is
    # not this project's to format (H-7).
    if not path_in_project(file_path):
        return
    if not path.is_absolute():
        path = project_root() / path

    prettier = _find_prettier()
    if prettier is None:
        return  # prettier not installed — silent skip

    cmd = [prettier, "--write", str(path)]
    if (
        _ON_WINDOWS
        and Path(prettier).suffix.lower() in {".cmd", ".bat"}
        and any(_unsafe_for_cmd(arg) for arg in cmd)
    ):
        return  # cmd.exe would re-parse the path as commands — skip
    try:
        result = run_argv_tree(cmd, timeout=PRETTIER_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        print("prettier hook: timeout", file=sys.stderr)
        return
    except OSError:
        return  # prettier not runnable — silent skip

    if result.returncode == 0:
        # Structured output so Claude knows formatting occurred
        msg = json.dumps({"systemMessage": f"Formatted {path.name} with prettier"})
        print(msg)


if __name__ == "__main__":
    force_utf8_stdio()
    main()
    sys.exit(0)
