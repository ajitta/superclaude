"""Mutator wrapper — invokes `claude -p` headless CLI inside a worktree.

Tool surface is constrained to Edit/Write/Read (Bash explicitly omitted) to
honour spec R2 v0.1 guard #3: the agent must not run external commands that
could escape the worktree.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from superclaude.utils import detect_refusal, run_argv_tree

DEFAULT_MODEL = "sonnet"
ALLOWED_TOOLS = "Edit Write Read"
DEFAULT_TIMEOUT_S = 600  # matches CoordinatorConfig.cycle_timeout_seconds default

DEFAULT_PROMPT = """\
You are the mutator agent in a Karpathy-style autoresearch loop. The current
working directory is an isolated git worktree.

Inspect (read files directly with the Read tool):
  - `results.tsv` — per-cycle history (commit hash, metric value) of prior mutations
  - project files relevant to the metric

Then propose ONE specific change to improve the project's metric. Apply it
via Edit/Write tools. Do not run shell commands (Bash is disabled).

Return a one-paragraph rationale describing the change and your hypothesis
about why it should improve the metric. Keep it under 200 words.
"""


@dataclass(frozen=True)
class MutationResult:
    rationale: str
    tokens_used: int
    error: Optional[str] = None
    # True when the model declined the turn (stop_reason "refusal"). The
    # refusal text never becomes a rationale; `error` carries the category.
    refused: bool = False
    refusal_category: str = ""


class Mutator:
    """Subprocess wrapper around the `claude` CLI in headless print mode."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        prompt: str = DEFAULT_PROMPT,
        timeout: int = DEFAULT_TIMEOUT_S,
    ):
        self.model = model
        self.prompt = prompt
        self.timeout = timeout

    def _claude_path(self) -> str:
        which = shutil.which("claude")
        return which if which else "claude"

    def mutate(self, worktree_path: Path) -> MutationResult:
        # Prompt goes via stdin: --allowed-tools and --add-dir are variadic
        # (commander.js style), and a trailing positional prompt gets greedily
        # absorbed into one of them. claude CLI accepts prompt via stdin under
        # --print and that path bypasses the parsing ambiguity.
        cmd = [
            self._claude_path(),
            "-p",
            "--output-format",
            "json",
            "--allowed-tools",
            ALLOWED_TOOLS,
            "--model",
            self.model,
            # acceptEdits: edits inside cwd/--add-dir are auto-accepted, an
            # edit outside them is denied (nobody answers prompts under -p).
            # bypassPermissions would let an absolute-path Write reach the main
            # working tree, which the rollback never touches.
            "--permission-mode",
            "acceptEdits",
            "--add-dir",
            str(worktree_path),
        ]
        # run_argv_tree, not subprocess.run: on timeout it kills claude's
        # whole process tree (tools, MCP servers), not claude alone.
        try:
            proc = run_argv_tree(
                cmd,
                cwd=str(worktree_path),
                timeout=self.timeout,
                input=self.prompt,
            )
        except FileNotFoundError as exc:
            return MutationResult(
                rationale="", tokens_used=0, error=f"claude CLI not found: {exc}"
            )
        except subprocess.TimeoutExpired:
            return MutationResult(
                rationale="",
                tokens_used=0,
                error=f"claude CLI exceeded timeout ({self.timeout}s) — killed",
            )

        if proc.returncode != 0:
            return MutationResult(
                rationale="",
                tokens_used=0,
                error=f"claude exited {proc.returncode}: {proc.stderr[:200]}",
            )

        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            return MutationResult(
                rationale="", tokens_used=0, error=f"claude stdout not JSON: {exc}"
            )

        rationale = (payload.get("result") or "").strip()
        usage = payload.get("usage") or {}
        tokens = int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))

        category = detect_refusal(payload)
        if category is not None:
            # Edits the agent made before the refusal stay in the worktree,
            # like any other mutation_error; only the rationale is discarded.
            return MutationResult(
                rationale="",
                tokens_used=tokens,
                error=f"mutator refused (category={category}); rationale discarded",
                refused=True,
                refusal_category=category,
            )

        if not rationale:
            return MutationResult(
                rationale="",
                tokens_used=tokens,
                error="empty rationale from mutator (R3 violation)",
            )

        return MutationResult(rationale=rationale, tokens_used=tokens)
