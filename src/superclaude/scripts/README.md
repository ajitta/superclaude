# superclaude Scripts

Hook infra — Python + shell scripts for context loading, session mgmt, automation.

## Content Delivery

Run by the Claude Code hook runtime as `superclaude hook <name>` (registry: `../cli/hook_dispatch.py`), i.e. from inside the installed package — nothing here is copied into the install tree. Directory-role SSOT: `../ARCHITECTURE.md` §scripts/.

## Available Scripts

### Python Scripts

| Script | Purpose |
|--------|---------|
| `context_loader.py` | Dynamic context file loading — TRIGGER_MAP matching, session dedup, 12K token budget (`DEFAULT_CONTEXT_MAX_TOKENS` in `superclaude.utils`, env `CLAUDE_CONTEXT_MAX_TOKENS`), hybrid injection. Dry run: `superclaude context explain "<prompt>"` |
| `session_init.py` | SessionStart: the install-status line and the PR-review status line |
| `memory_staleness.py` | SessionStart warning for auto-memory entries whose `verified:` date is stale (`SUPERCLAUDE_MEMORY_STALE_DAYS`, default 90) |
| `insight_writer.py` | Insight capture/harvest for `/sc:insight` — SessionStart pending-count, PreCompact/SessionEnd transcript harvest, Stop request for one INSIGHT: line (`SUPERCLAUDE_INSIGHT_PROMPT=0` to disable) |
| `prettier_hook.py` | Code formatting hook via Prettier |
| `test_runner_hook.py` | Test execution hook (`SUPERCLAUDE_AUTO_TEST=0` to disable) |
| `context_reset.py` | Reset context loader state for fresh sessions. Manual: `superclaude context reset` |
| `file_size_guard.py` | Blocks Read on files ≥30KB to save tokens (`SUPERCLAUDE_SIZE_GUARD=0` to disable) |
| `loop_guard.py` | Circuit breaker — blocks Edit/Write/Bash after 5 identical errors in 15 min (`SUPERCLAUDE_LOOP_GUARD=0` to disable) |
| `destructive_guard.py` | Blocks irreversibly destructive Bash commands (`rm -rf /` or `~`, `find / -delete`, force-push to or deletion of main/master) and asks on a force-push or remote branch deletion that names no branch or on `reset --hard` / `clean -f` / `branch -D`; tokenizes the command, so a quoted mention given to a printing command or git passes, while an argument or heredoc another program may run (`ssh host '…'`, `sh -c`) is judged, so prose such as `--body 'rm -rf /'` is blocked — stdlib-only, cannot fail open on missing jq/grep |

### Subpackages

Subpackages import `superclaude.*`, so they resolve only under an interpreter holding the package. Invoke them through the console entries (`superclaude auto-improve`, `superclaude parallel-ab`); inside a dev checkout `uv run python -m superclaude.scripts.<pkg>` is equivalent. A bare `python -m superclaude.scripts.<pkg>` outside a checkout raises ModuleNotFoundError.

| Package | Purpose |
|---|---|
| `auto_improve/` | Autonomous code-improvement loop — mutate/eval/report cycles in a worktree under a wall-clock budget. Entry: `superclaude auto-improve --eval-cmd ... --metric ...` (invoked by `/sc:auto-improve`). |
| `parallel_ab/` | Parallel A/B harness — runs N variants of a prompt/skill via `claude -p`, aggregates observation JSON into matrix.md + decision.md. Entry: `superclaude parallel-ab <variants.yaml>`. Env: `AB_MAX_PARALLEL` (default 8), `AB_TIMEOUT_S` (overrides per-variant timeout). |

## Related

- `hooks/hooks.json` — Hook defs referencing these scripts
- `modes/` — Content loaded by context_loader.py
- `mcp/` — Content loaded by context_loader.py