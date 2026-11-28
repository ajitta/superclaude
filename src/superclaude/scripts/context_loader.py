#!/usr/bin/env python3
"""Dynamic Context Loader Hook (Python)

Detects triggers in user prompts and injects relevant context on-demand.
Runs as a UserPromptSubmit hook via stdin.

Modes:
  - Inject mode (default): Outputs context directly to stdout
  - Directive mode: Outputs <context-load/> for Claude to Read

v3.1 Features:
- Hybrid injection: Mode files → full .md, MCP files → short instructions
  (Tavily gets a Tier 1 INSTRUCTION_MAP string due to behavioral patterns)
- Composite flags: --frontend-verify (2 MCP), --all-mcp (3 MCP)
- --no-mcp: suppresses all mcp/ context loading
- Tightened TRIGGER_MAP regex (no generic single words)
- Session dedup via cache file, cross-platform compatible

v2.2.0: MCP fallback notification support
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

# v2.2.0: MCP fallback notification support
from superclaude.hooks.mcp_fallback import MCP_FALLBACKS, check_mcp_and_notify

# Scope-aware path resolution. Imported unconditionally: superclaude.utils is
# stdlib-only, and hooks.json runs this script as `superclaude hook
# context_loader`, i.e. under the console script's own interpreter, which has
# the package. Silently degrading here would put state and content lookups in
# the wrong scope.
from superclaude.utils import (
    DEFAULT_CONTEXT_MAX_TOKENS,
    claude_base,
    context_cache_file,
    force_utf8_stdio,
    int_env,
    project_root,
    read_hook_stdin,
)

# Configuration
INJECT_MODE = os.environ.get("CLAUDE_CONTEXT_INJECT", "1").lower() in (
    "1",
    "true",
    "yes",
)  # Default: inject
MAX_TOKENS_ESTIMATE = int_env("CLAUDE_CONTEXT_MAX_TOKENS", DEFAULT_CONTEXT_MAX_TOKENS)
CHARS_PER_TOKEN = 4  # Rough estimate

# Dedup cache file, keyed on (project, Claude Code session) and stored in the
# active install's own .claude — see superclaude.utils.hook_state_dir.
#
# The project half is keyed on project_root(), not the CWD: a hook firing from a
# subdirectory would otherwise read a different cache file and silently
# re-inject every context. The session half stops two windows open on one
# repository from starving each other — whichever triggered a context first used
# to mark it loaded for both, leaving the second window with nothing. A session
# id only arrives on stdin, so the file is resolved once per run in main(); the
# project-only name stays as the fallback for callers holding no session id.
_ACTIVE_CACHE_FILE: Path | None = None


def resolve_cache_file(session_id: str | None) -> Path:
    """Pin the dedup cache to one (project, session) for the rest of the run."""
    global _ACTIVE_CACHE_FILE
    _ACTIVE_CACHE_FILE = context_cache_file(session_id)
    return _ACTIVE_CACHE_FILE


def cache_file() -> Path:
    """Cache file resolved for this run, or the project-only fallback."""
    if _ACTIVE_CACHE_FILE is not None:
        return _ACTIVE_CACHE_FILE
    return context_cache_file()


# Base path for context files
def _get_base_path() -> Path:
    """
    Get base path for context files.

    Priority:
    1. SUPERCLAUDE_PATH environment variable (explicit override)
    2. Project-local: $CLAUDE_PROJECT_DIR/.claude/superclaude (if exists)
    3. User scope: ~/.claude/superclaude (default)

    Anchored on $CLAUDE_PROJECT_DIR rather than the CWD: hook CWD is not
    guaranteed to be the project root, and a CWD-based check silently loaded
    user-scope content when Claude Code started in a subdirectory.
    """
    if os.environ.get("SUPERCLAUDE_PATH"):
        return Path(os.environ["SUPERCLAUDE_PATH"])

    return claude_base() / "superclaude"


BASE_PATH = _get_base_path()

# Trigger → File mapping with priority (lower = higher priority)
# Format: (regex_pattern, relative_path, priority)
# NOTE: Avoid generic single words (edit, test, search, task, docs, debug, ui, etc.)
#       that cause false positives on normal coding prompts.
#       Use compound terms (e.g. "browser test" not "test") or explicit flags (--play).
_TRIGGERS = [
    # Priority scheme:
    #   1 = behavioral (complex decision rules, workflow patterns) — survives token budget cuts
    #   2 = operational (tool hints, standard modes) — standard injection
    #   3 = supplementary (reference data) — dropped first on budget pressure
    #
    # MCP servers — behavioral MCPs at P1, tool MCPs at P2
    (
        r"(tavily|fact.?check|/sc:research|--tavily)",
        "mcp/MCP_Tavily.md",
        1,
    ),
    (
        r"(--play|--playwright|browser.?test|e2e.?test|network.?mock|mock.?api|browser.?automat)",
        "mcp/MCP_Playwright.md",
        2,
    ),
    (
        r"(--perf|--devtools|lighthouse|memory.?leak|core.?web.?vital|cwv|a11y.?audit|accessibility.?audit)",
        "mcp/MCP_Chrome-DevTools.md",
        2,
    ),
    # Business symbols - supplementary reference. "business symbol" is the
    # wording of business-panel.md's --structured flag and FLAGS.md; the
    # "panel-example" path is what core/README.md documents. Nothing documents
    # "strategic symbol" or "business example", so those alternatives were cut.
    (
        r"(business.?symbol|panel.?example|/sc:business-panel\b.*--structured)",
        "core/BUSINESS_SYMBOLS.md",
        3,
    ),
    # Modes — behavioral at P1, operational at P2
    (r"(--brainstorm|--bs)", "modes/MODE_Brainstorming.md", 1),
    # `--vs` is declared a mode flag in core/FLAGS.md <modes>; the NL forms stay
    # multi-word on purpose — a bare "vs" is a comparison preposition, not a trigger.
    # The hyphenated labels (VS-CoT, VS-Multi) are the mode's own section names,
    # not a documented way to ask for it; `--vs cot` is covered by `--vs\b`.
    (
        r"(--vs\b|verbalized.?sampling|multiple perspectives|diverse responses)",
        "modes/MODE_Verbalized_Sampling.md",
        1,
    ),
    # `self-analysis` is the FLAGS.md description of --introspect; nothing in the
    # content tree tells a user to say "analyze reasoning".
    (
        r"(--introspect|self.?analysis)",
        "modes/MODE_Introspection.md",
        2,
    ),
    (
        r"(--uc|--ultracompressed|token.?efficient|--token-efficient|--safe-mode)",
        "modes/MODE_Token_Efficiency.md",
        1,
    ),
    (
        r"(--research|deep.?research|systematic.?investigation|/sc:research)",
        "modes/MODE_DeepResearch.md",
        1,
    ),
    # "multi-expert" is the vocabulary of both panels (spec-panel.md and
    # business-panel.md describe themselves with it), so it routed a spec
    # critique to the business roster; the flag, the phrase and the command stay.
    (
        r"(--business-panel|business.?panel|strategic.?analysis|/sc:business-panel)",
        "modes/MODE_Business_Panel.md",
        1,
    ),
    # Core rule modules (Phase 2-1 core-lite split): core/RULES.md is the
    # always-loaded kernel; detail modules inject on matching context.
    # Unmapped in INSTRUCTION_MAP/TIER_0_MAP by design → Tier 2 full .md
    # (behavioral rule content needs complete text, same as modes).
    (
        r"(/sc:(implement|improve|test|build|review|cleanup|troubleshoot|analyze|task|reflect|git)|--validate|--loop\b|--iterations)",
        "core/rules/RULES_QUALITY.md",
        1,
    ),
    (
        r"(--delegate|--concurrency|/sc:(pm|agent|task)|sub.?agent|worktree)",
        "core/rules/RULES_DELEGATION.md",
        1,
    ),
    (
        r"(/sc:(analyze|document|plan|design|brainstorm|intent|roadmap|index|index-repo|estimate|save|research|promote-feature)|/sc:cleanup\b.*--type\s+(docs|all)|implementation plan|design spec|write.{0,12}(plan|spec)|\b(add|append|write|record|put|save|update|edit|capture)\b(?:[^.\n]|\.(?=\S)){0,60}(\b(claude|agents)\.md\b|\.claude/rules/)|(\b(claude|agents)\.md|\.claude/rules/\S*)[^.\n]{0,20}(추가|기록|수정|업데이트|반영|저장|넣))",
        "core/rules/RULES_DOCS.md",
        1,
    ),
    (r"/sc:\w+", "core/rules/RULES_INTERACTION.md", 2),
]

# Pre-compile regex patterns for performance (P2)
TRIGGER_MAP: "list[tuple[re.Pattern[str], str, int]]" = [
    (re.compile(pattern, re.IGNORECASE), path, priority)
    for pattern, path, priority in _TRIGGERS
]

# Composite flags: one flag → multiple context files
COMPOSITE_FLAGS = {
    "--frontend-verify": [
        ("mcp/MCP_Playwright.md", 1),
        ("mcp/MCP_Chrome-DevTools.md", 1),
    ],
    "--all-mcp": [
        ("mcp/MCP_Tavily.md", 1),
        ("mcp/MCP_Playwright.md", 2),
        ("mcp/MCP_Chrome-DevTools.md", 2),
    ],  # Note: docs load whether or not the servers are installed
}

# v3.1: Hybrid Injection Map
# Only entries reachable by _get_injection_tier() belong here:
#   - Behavioral MCPs (Tavily) → Tier 1 via their INSTRUCTION_MAP entry
#   - Tool MCPs and core files use TIER_0_MAP (Tier 0) instead — do NOT duplicate here
# Mode files → always Tier 2 (full .md injection)
INSTRUCTION_MAP = {
    # Behavioral MCPs — complex decision rules and workflow patterns
    "mcp/MCP_Tavily.md": (
        "Tavily web access — primary path is the Tavily Agent Skills (install: Tavily CLI + "
        "`tvly init`, or `npx skills add https://github.com/tavily-ai/skills`): tavily-search (web search), "
        "tavily-extract (URL→markdown), tavily-crawl (multi-page site extraction), tavily-map (URL discovery), "
        "tavily-research (cited multi-source report), tavily-dynamic-search (filter/dedupe large results "
        "outside context), tavily-cli (setup + command choice), tavily-best-practices (integration reference). "
        "Auto-invoked by task "
        "or explicit slash commands (/tavily-search, /tavily-crawl, /tavily-research, …). "
        "Optional Tavily MCP exposes tavily_search, tavily_extract, tavily_crawl, tavily_map, tavily_research "
        "as in-conversation tools (search: search_depth basic/advanced/fast/ultra-fast, time_range, "
        "start_date/end_date, include_domains/exclude_domains, country). "
        "Use for current info post-knowledge-cutoff, multi-source research, fact-checking. "
        "Fallback: native WebSearch/WebFetch when neither skills nor MCP available."
    ),
}

# v3.2: Tier 0 — 1-line summaries for tool MCPs (Claude already has tool descriptions)
# Behavioral MCPs (Tavily) are NOT here — they use INSTRUCTION_MAP (Tier 1)
TIER_0_MAP = {
    "mcp/MCP_Playwright.md": "Playwright: playwright-cli skill if installed, else MCP browser_* (--caps). navigate → assert.",
    "mcp/MCP_Chrome-DevTools.md": "DevTools: CWV via perf trace, Lighthouse a11y/SEO, heap-snapshot diff. trace → analyze → optimize.",
    "core/BUSINESS_SYMBOLS.md": "Business symbols + expert selection. 🎯📈💰⚖️🏆🌊 domain mapping.",
}

# Environment variable to control instruction mode (default: enabled)
USE_INSTRUCTIONS = os.environ.get("CLAUDE_CONTEXT_USE_INSTRUCTIONS", "1") == "1"

# Where a flag is being *used* rather than *mentioned*.
#
# Every `--name` in the payload used to be a candidate, so a pasted shell
# command, a quoted option in a review, or a sub-agent report listing flag names
# produced advice about flags nobody typed. That half is noise. The other half
# is not: `--verbose-context` forces full .md injection at 5-10x the token cost
# and the execution flags inject behavioural directives, so quoted text could
# change how the session runs. Both were reproduced from a report that only
# quoted the names.
#
# Two rules, each matching how the strings actually appear. Code formatting —
# fences, inline spans, blockquotes — marks a name being talked about. And an
# option on a line that starts with an external runner belongs to that runner:
# `cargo test --parallel` is cargo's flag, not this framework's.
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_BLOCKQUOTE_RE = re.compile(r"^\s*>.*$", re.MULTILINE)
_WORD_RE = re.compile(r"[A-Za-z][\w.-]*")

# Runners whose own options collide with superclaude names. A runner anywhere
# ahead of the option on its line claims it — `run pytest --no-parallel for me`
# is as much pytest's flag as `pytest --no-parallel` is. That over-reaches on a
# line like "explain how python handles --loop", and the trade is deliberate:
# the cost of over-reaching is one missing notice, and the cost of under-
# reaching is a behavioural directive fired by text nobody typed. Not exhaustive
# by design, for the same reason.
_EXTERNAL_RUNNERS = frozenset(
    {
        "bun",
        "cargo",
        "curl",
        "docker",
        "eslint",
        "gh",
        "git",
        "go",
        "gradle",
        "jest",
        "kubectl",
        "make",
        "mvn",
        "node",
        "npm",
        "npx",
        "pip",
        "pnpm",
        "poetry",
        "prettier",
        "pytest",
        "python",
        "python3",
        "ruff",
        "rustc",
        "terraform",
        "tsc",
        "uv",
        "uvx",
        "vitest",
        "wget",
        "yarn",
    }
)


def scannable_prompt(prompt: str) -> str:
    """The prompt with mentioned-not-used regions blanked out.

    Blanks rather than deletes, so nothing downstream depends on offsets that
    would shift.
    """
    text = _FENCED_CODE_RE.sub(" ", prompt)
    if "```" in text:  # an unterminated fence opens a region that never closes
        text = text[: text.index("```")]
    text = _INLINE_CODE_RE.sub(" ", text)
    text = _BLOCKQUOTE_RE.sub(" ", text)

    kept = []
    for line in text.splitlines():
        head = line.split("--", 1)[0]
        runner = any(
            word.group(0).lower() in _EXTERNAL_RUNNERS
            for word in _WORD_RE.finditer(head)
        )
        kept.append("" if runner else line)
    return "\n".join(kept)


# How close a mistyped flag has to be to a retired name before we name it.
# difflib.SequenceMatcher similarity, not edit distance: --parellel/--parallel
# scores 0.88, while --link/--think scored 0.67 and produced advice to change a
# valid curl option.
RETIRED_FUZZY_CUTOFF = 0.8

# All valid flags for fuzzy matching fallback
VALID_FLAGS = {
    "brainstorm",
    "business-panel",
    "research",
    "introspect",
    "token-efficient",
    "c7",
    "context7",
    "play",
    "playwright",
    "perf",
    "devtools",
    "tavily",
    "frontend-verify",
    "all-mcp",
    "no-mcp",
    "delegate",
    "concurrency",
    "loop",
    "iterations",
    "validate",
    "safe-mode",
    "plan",
    "uc",
    "ultracompressed",
    "scope",
    "focus",
    "bs",
    "verbose-context",
    "vs",
}

# Claude Code native flags / triggers — pass through unchanged, no fuzzy suggestion
CC_NATIVE_PASSTHROUGH: set[str] = {
    "ultrathink",
    "fast",  # CC-native fast mode (/fast toggle) — SC ships no behavior for it
    "effort",  # removed from SC in 06d972b; Claude Code owns /effort now
}

# Flags this framework removed, and where their work went. Typed 479 times
# between them after the removals landed, every one answered in silence: with no
# valid flag inside edit distance 2, the fuzzy fallback had nothing to suggest.
# Per D5 the flags are not restored — the notice carries the redirect.
RETIRED_FLAGS: dict[str, str] = {
    "think": "Use the native /effort control (--ultrathink also still works).",
    "think-hard": "Use the native /effort control (--ultrathink also still works).",
    "think-harder": "Use the native /effort control (--ultrathink also still works).",
    "parallel": "Use --delegate for sub-agent fan-out, --concurrency [n] to batch calls.",
    # Sequential MCP dropped: it is an external scratchpad, not a reasoning
    # engine, and Claude 5-family models already think between tool calls natively.
    "seq": "Sequential MCP removed — native reasoning covers it; use /effort for depth.",
    "sequential": "Sequential MCP removed — native reasoning covers it; use /effort for depth.",
    # Both modes retired after an ablation (docs/features/purpose-boundary/
    # 01-measurement.md §Item 2): with the text in context, the mode's own
    # behaviors appeared in 0/6 runs. The work they named lives in commands
    # and core/FLAGS.md.
    "task-manage": (
        "Task Management mode removed — the session's task tools (or a "
        "`- [ ]` checklist where they are off) and /sc:save cover it; "
        "/sc:task for a tracked hierarchy."
    ),
    "orchestrate": (
        "Orchestration mode removed — /sc:select-tool and the core/FLAGS.md mcp "
        "section cover tool routing; --delegate / --concurrency for fan-out."
    ),
}


def resolve_flags(prompt: str) -> list[str]:
    """Notification messages for retired, misspelled or unknown flags in a prompt."""
    # difflib (3.8ms) is only reached on the unrecognized-flag path. This hook
    # runs on every prompt, and most prompts carry no misspelled flag.
    import difflib

    notifications: list[str] = []
    scannable = scannable_prompt(prompt)
    declared: set[str] | None = None

    # Find all --flag patterns (flags may have values after them)
    flag_pattern = re.compile(r"--([a-zA-Z][\w-]*)")
    for match in flag_pattern.finditer(scannable):
        flag = match.group(1).lower()

        # Skip already-valid flags
        if flag in VALID_FLAGS:
            continue

        # Skip CC-native triggers (e.g., ultrathink) — pass through silently
        if flag in CC_NATIVE_PASSTHROUGH:
            continue

        # A flag the named /sc: command declares is that command's own. Read
        # the command files only here, where a flag went unrecognized.
        if declared is None:
            declared = _declared_flags(scannable)
        if flag in declared:
            continue

        # Retired flags, exact then fuzzy. Fuzzy matters as much as exact here:
        # --parellel was typed 159 times and is a typo *of a flag that no longer
        # exists*, so neither pass alone would have caught it.
        if flag in RETIRED_FLAGS:
            notifications.append(f"--{flag} was retired. {RETIRED_FLAGS[flag]}")
            continue
        # Tighter than the valid-flag pass below: a retired name carries a
        # replacement instruction, so a wrong match tells the user to change
        # something that was right. 0.6 called --link a typo of --think.
        retired_close = difflib.get_close_matches(
            flag, RETIRED_FLAGS, n=1, cutoff=RETIRED_FUZZY_CUTOFF
        )
        if retired_close:
            target = retired_close[0]
            notifications.append(
                f"--{flag} looks like --{target}, which was retired. "
                f"{RETIRED_FLAGS[target]}"
            )
            continue

        # Fuzzy match fallback — difflib similarity, not edit distance
        close = difflib.get_close_matches(flag, VALID_FLAGS, n=3, cutoff=0.6)
        if close:
            suggestions = ", ".join(f"--{c}" for c in close)
            notifications.append(
                f"--{flag} is not a recognized flag. Did you mean: {suggestions}?"
            )

    return notifications


# Commands renamed out from under their users, mapped to what to type now.
# /sc:workflow was typed 25 times after commands/workflow.md was deleted in
# 16b89c0 and reborn as roadmap with no alias behind it. /sc:prompt became the
# sc-prompt skill, which a skill name cannot spell with a colon.
RETIRED_COMMANDS: dict[str, str] = {
    "workflow": "/sc:roadmap",
    "prompt": "/sc-prompt",
}

_COMMAND_TOKEN_RE = re.compile(r"/sc:([a-zA-Z][\w-]*)")
_FLAGS_BLOCK_RE = re.compile(r"<flags>(.*?)</flags>", re.DOTALL)
_FLAG_ENTRY_RE = re.compile(r"^\s*- --([a-z][\w-]*)", re.MULTILINE)


def _command_dirs() -> tuple[Path, ...]:
    """Where command files live, in lookup order: installed, then source tree."""
    return (claude_base() / "commands" / "sc", BASE_PATH / "commands")


def flag_entries(text: str) -> set[str]:
    """The flag names a command file declares in its <flags> section.

    The command-structure test parses with this too, so the hook and the test
    cannot disagree about what counts as a declaration.
    """
    block = _FLAGS_BLOCK_RE.search(text)
    return set(_FLAG_ENTRY_RE.findall(block.group(1))) if block else set()


def _command_flags(name: str) -> set[str]:
    """The flags /sc:<name> declares. An unreadable file declares nothing.

    utf-8 is explicit because command files carry → ≥ —, which a cp949 or
    cp1252 locale cannot decode — and a hook that raises here fails every /sc:
    prompt carrying an unrecognized flag.
    """
    for directory in _command_dirs():
        path = directory / f"{name}.md"
        if path.is_file():
            try:
                return flag_entries(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                return set()
    return set()


def _declared_flags(scannable: str) -> set[str]:
    """Flags owned by the /sc: commands a prompt names.

    A command-local flag is not a typo of a global one, and a global name a
    command redefines must not fire the global directive: /sc:implement --plan
    takes a plan file, while the global --plan asks for a 5-line plan.
    """
    names = {m.group(1).lower() for m in _COMMAND_TOKEN_RE.finditer(scannable)}
    return set().union(*(_command_flags(name) for name in names))


def _known_command_names() -> set[str]:
    """The command names this install actually ships.

    Read off disk rather than hardcoded, so adding a command cannot silently make
    itself a typo. The installed layout keeps them in <claude_base>/commands/sc;
    the source tree keeps them beside the rest of the content. An install with
    neither resolves nothing, and every check below falls open.
    """
    for directory in _command_dirs():
        try:
            names = {
                f.stem for f in directory.glob("*.md") if f.stem.upper() != "README"
            }
        except OSError:
            continue
        if names:
            return names
    return set()


def resolve_command_name(prompt: str) -> tuple[list[str], set[str]]:
    """Check the /sc: name in a prompt against what is installed.

    Never rewrites the prompt. A wrong name gets one comment naming what it
    probably meant, and when nothing plausible exists the caller suppresses
    command context — injecting it anyway made a command that does not exist look
    to the model exactly like one that does.

    difflib is imported inside the function for the same reason as in
    resolve_flags: it only serves the wrong-name suggestion path.

    Every token is checked, not just the first: a valid name up front used to let
    every later unknown one through unremarked.

    Returns:
        (notifications, names that resolve to nothing)
    """
    import difflib

    known = _known_command_names()
    if not known:
        return [], set()

    notifications: list[str] = []
    unresolved: set[str] = set()
    for name in dict.fromkeys(
        m.group(1).lower() for m in _COMMAND_TOKEN_RE.finditer(prompt)
    ):
        if name in known:
            continue

        if name in RETIRED_COMMANDS:
            replacement = RETIRED_COMMANDS[name]
            notifications.append(f"/sc:{name} was renamed. Use {replacement}.")
            # Only a /sc: replacement has command context to stand in for the
            # old name; a skill replacement leaves the old token resolving to
            # nothing.
            if replacement.removeprefix("/sc:") not in known:
                unresolved.add(name)
            continue

        close = difflib.get_close_matches(name, known, n=3, cutoff=0.6)
        if close:
            suggestions = ", ".join(f"/sc:{c}" for c in close)
            notifications.append(
                f"/sc:{name} is not a command. Did you mean: {suggestions}?"
            )
            continue

        notifications.append(f"/sc:{name} is not a command. Run /sc:help for the list.")
        unresolved.add(name)

    return notifications, unresolved


def strip_unresolved_commands(prompt: str, unresolved: set[str]) -> str:
    """Remove only the tokens that name nothing, leaving valid ones in place.

    Suppression used to run `_COMMAND_TOKEN_RE.sub("", prompt)`, which removed
    every `/sc:` token — so one unresolvable name in a prompt also cost a valid
    command its context.
    """
    if not unresolved:
        return prompt
    return _COMMAND_TOKEN_RE.sub(
        lambda m: "" if m.group(1).lower() in unresolved else m.group(0), prompt
    )


def get_loaded_contexts() -> set:
    """Read the contexts already injected into this session.

    Fails open: a cache that cannot be read (a directory in its place, a
    permission error, bytes that are not UTF-8) reads as empty, so the prompt
    is injected without dedup rather than not at all. Every other hook already
    fails open; this one exited 1 with nothing printed.
    """
    path = cache_file()
    try:
        if not path.exists():
            return set()
        return set(path.read_text(encoding="utf-8").strip().split("\n"))
    except (OSError, UnicodeDecodeError):
        return set()


def mark_as_loaded(contexts: str | list[str]) -> None:
    """Mark context(s) as loaded in session cache. Accepts single or batch.

    Best effort, like the read: a cache that cannot be written costs the next
    prompt's dedup, not this prompt's injection.
    """
    loaded = get_loaded_contexts()
    if isinstance(contexts, str):
        loaded.add(contexts)
    else:
        loaded.update(contexts)
    # Created here rather than at import: importing this module used to mkdir in
    # the developer's real home during pytest collection, before any fixture had
    # redirected HOME.
    path = cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(loaded), encoding="utf-8")
    except OSError:
        pass


def estimate_tokens(content: str) -> int:
    """Estimate token count from character count."""
    return len(content) // CHARS_PER_TOKEN


def check_triggers(prompt: str) -> list[tuple[str, int]]:
    """Check prompt against triggers and return contexts to load with priorities.

    Matches the *scannable* prompt — fenced and inline code, blockquotes and
    external runners' command lines are blanked first, the same filter the flag
    notices and execution directives use — so a quoted `--brainstorm` in a
    pasted transcript does not inject the mode. Returns what matched and is not
    yet in the session cache; it does NOT write the cache. The output function
    that actually delivers a context marks it loaded, so a file the token
    budget skips stays eligible for the next prompt.
    """
    contexts_to_load = []
    loaded = get_loaded_contexts()
    prompt_lower = scannable_prompt(prompt).lower()

    # --no-mcp: suppress all MCP context loading
    no_mcp = bool(re.search(r"--no-mcp", prompt_lower))

    def _add_context(context_file: str, priority: int) -> None:
        if context_file in loaded:
            return
        if no_mcp and context_file.startswith("mcp/"):
            return
        contexts_to_load.append((context_file, priority))
        loaded.add(context_file)  # local dedup across composite + pattern hits

    # Composite flags (one flag → multiple files)
    for flag, files in COMPOSITE_FLAGS.items():
        if flag in prompt_lower:
            for context_file, priority in files:
                _add_context(context_file, priority)

    # Standard trigger matching
    for pattern, context_file, priority in TRIGGER_MAP:
        if pattern.search(prompt_lower):
            _add_context(context_file, priority)

    # Sort by priority (lower number = higher priority)
    contexts_to_load.sort(key=lambda x: x[1])
    return contexts_to_load


def output_directive_mode(contexts: list[tuple[str, int]]) -> None:
    """Output <context-load/> directives for Claude to Read."""
    for context_file, _ in contexts:
        print(f'<context-load file="{BASE_PATH}/{context_file}"/>')

    if contexts:
        print()
        print("INSTRUCTION: Use Read tool to load the <context-load> files above.")
        print("These provide detailed guidance for the detected domain.")
        # Marks the directive as emitted; whether Claude followed it with a
        # Read is not observable here.
        mark_as_loaded([ctx for ctx, _ in contexts])


def check_mcp_fallbacks(
    contexts: list[tuple[str, int]], session_id: str | None = None
) -> list[str]:
    """Check for MCP fallback notifications (first time only per session).

    Args:
        contexts: List of (context_file, priority) tuples
        session_id: CC session id from hook stdin JSON — keys the
            once-per-session dedup so hints re-arm each CC session

    Returns:
        List of notification strings to display
    """
    notifications = []
    for context_file, _ in contexts:
        # Extract MCP name from path like "mcp/MCP_Tavily.md"
        if context_file.startswith("mcp/MCP_"):
            mcp_name = context_file.replace("mcp/MCP_", "").replace(".md", "").lower()
            # Map special names
            name_map = {"chrome-devtools": "devtools"}
            mcp_name = name_map.get(mcp_name, mcp_name)

            if mcp_name in MCP_FALLBACKS:
                notification = check_mcp_and_notify(mcp_name, session_id)
                if notification:
                    notifications.append(notification)

    return notifications


def _get_injection_tier(context_file: str, verbose: bool) -> int:
    """Determine injection tier for a context file.

    Returns:
        0 = 1-line hint (tool MCPs, core)
        1 = compact instruction (behavioral MCPs via INSTRUCTION_MAP)
        2 = full .md (modes, --verbose-context, unmapped)
    """
    if verbose or not USE_INSTRUCTIONS:
        return 2
    if context_file.startswith("modes/"):
        return 2  # Modes always need full behavioral content
    if context_file in TIER_0_MAP:
        return 0  # Tool MCPs get 1-line hints
    if context_file in INSTRUCTION_MAP:
        return 1  # Anything else in INSTRUCTION_MAP gets Tier 1
    return 2  # Unmapped files get full injection


def output_inject_mode(
    contexts: list[tuple[str, int]],
    prompt: str = "",
    session_id: str | None = None,
) -> None:
    """Output context for triggered files.

    v3.1: Hybrid injection — MCP files use short instruction strings (Claude already
    has tool descriptions from MCP servers), Mode files inject full .md content
    (behavioral rules, symbol tables, tool matrices need complete content).
    v3.2: --verbose-context forces full .md injection for all contexts.
    Set CLAUDE_CONTEXT_USE_INSTRUCTIONS=0 to inject full .md files for everything.
    """
    total_tokens = 0
    loaded_files = []
    skipped_files = []

    # v3.2: --verbose-context overrides INSTRUCTION_MAP (force full .md)
    verbose = bool(
        re.search(r"--verbose-context", scannable_prompt(prompt), re.IGNORECASE)
    )
    if verbose:
        print(
            "<!-- superclaude --verbose-context: forcing full .md injection for "
            f"{len(contexts)} file(s). Expect 5-10x token inflation vs default tiers. -->"
        )
        print()

    # v2.2.0: Check MCP fallbacks first
    fallback_notifications = check_mcp_fallbacks(contexts, session_id)
    for notification in fallback_notifications:
        print(f"<!-- {notification} -->")
    if fallback_notifications:
        print()

    for context_file, priority in contexts:
        tier = _get_injection_tier(context_file, verbose)

        # Tier 0: 1-line hint (tool MCPs, core)
        if tier == 0 and context_file in TIER_0_MAP:
            # Defensive: skip hint if backing file is missing (avoids advertising deleted MCPs)
            if not (BASE_PATH / context_file).exists():
                print(f"<!-- skip {context_file}: backing file not installed -->")
                print()
                continue
            hint = TIER_0_MAP[context_file]
            tokens = estimate_tokens(hint)
            total_tokens += tokens
            loaded_files.append((context_file, tokens))
            print(f'<sc-context-hint src="{context_file}">{hint}</sc-context-hint>')
            print()
            continue

        # Tier 1: compact instruction (behavioral MCPs, core with INSTRUCTION_MAP)
        if tier <= 1 and context_file in INSTRUCTION_MAP:
            instruction = INSTRUCTION_MAP[context_file]
            tokens = estimate_tokens(instruction)
            total_tokens += tokens
            loaded_files.append((context_file, tokens))
            print(f'<sc-context src="{context_file}">')
            print(instruction)
            print("</sc-context>")
            print()
            continue

        # Tier 2: full .md injection (modes, --verbose-context, unmapped files)
        file_path = BASE_PATH / context_file
        if not file_path.exists():
            continue

        try:
            content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        tokens = estimate_tokens(content)

        # Check token budget
        if total_tokens + tokens > MAX_TOKENS_ESTIMATE:
            skipped_files.append((context_file, tokens, priority))
            continue

        total_tokens += tokens
        loaded_files.append((context_file, tokens))
        print(f'<context-inject file="{context_file}" tokens="~{tokens}">')
        print(content)
        print("</context-inject>")
        print()

    # Summary
    if loaded_files or skipped_files:
        print(
            f"<!-- Context loaded: {len(loaded_files)} files (~{total_tokens} tokens) -->"
        )
        if skipped_files:
            skipped_names = ", ".join(f for f, _, _ in skipped_files)
            print(f"<!-- ⚠️ Budget exceeded: skipped {skipped_names} -->")

    # Cache only what was printed. A budget-skipped or missing file is not in
    # context, so it must stay eligible for the next prompt (one batch write).
    if loaded_files:
        mark_as_loaded([ctx for ctx, _ in loaded_files])


# Context7 ships as a claude.ai connector whose server instructions and tool
# descriptions already state when to use it, the resolve-then-query order, and the
# 3-call cap — so there is no mcp/MCP_Context7.md left to trigger on. The flag
# survives as a directive because the connector's trigger is question-shaped
# ("whenever the user asks about a library") and it excludes refactoring and
# debugging outright; --c7 is what overrides both.
_C7_PATTERN = re.compile(r"--c7\b|--context7\b|--all-mcp\b", re.IGNORECASE)

# Execution flag patterns and their behavioral directives
_EXECUTION_DIRECTIVES = {
    re.compile(r"--iterations\s+(\d+)", re.IGNORECASE): (
        lambda m: (
            f'<sc-directive flag="--iterations {m.group(1)}">'
            f"Execute exactly {m.group(1)} improvement iterations. "
            f"After each iteration: state what changed. Do not stop early."
            f"</sc-directive>"
        )
    ),
    re.compile(r"--loop\b", re.IGNORECASE): (
        lambda m: (
            '<sc-directive flag="--loop">'
            "Iterative improvement mode: state verifiable success criteria first, then "
            "execute → self-evaluate vs criteria → identify gaps → re-execute. "
            "Stop when criteria met, no meaningful improvement, or 5-iteration safety cap. "
            "Report total iteration count and criteria status when done."
            "</sc-directive>"
        )
    ),
    re.compile(r"--concurrency\s+(\d+)", re.IGNORECASE): (
        lambda m: (
            f'<sc-directive flag="--concurrency {m.group(1)}">'
            f"Batch up to {m.group(1)} independent tool calls per message. "
            f"Group reads, searches, and other non-dependent operations together."
            f"</sc-directive>"
        )
    ),
    _C7_PATTERN: (
        lambda m: (
            f'<sc-directive flag="{m.group(0).lower()}">'
            "Context7 lookup is mandatory for this task, not question-triggered: resolve "
            "and query before writing or changing library-facing code, and during "
            "refactoring and debugging, which the connector's own instructions otherwise "
            "exclude. Pin the version when one is known."
            "</sc-directive>"
        )
    ),
    re.compile(r"--plan\b", re.IGNORECASE): (
        lambda _: (
            '<sc-directive flag="--plan">'
            "Lightweight planning mode: before implementing, generate a concise 5-line plan "
            "(goal, approach, files to change, risks, verification). "
            "Present the plan and wait for user approval before proceeding with implementation."
            "</sc-directive>"
        )
    ),
}


def _emit_execution_directives(prompt: str, session_id: str | None = None) -> None:
    """Emit inline behavioral directives for execution flags.
    Session-deduped: each (pattern, matched-flag) combo emits once per session."""
    loaded = get_loaded_contexts()
    new_marks = []
    scannable = scannable_prompt(prompt)
    declared: set[str] | None = None
    for pattern, directive_fn in _EXECUTION_DIRECTIVES.items():
        match = pattern.search(scannable)
        if not match:
            continue
        # A command that declares this flag name gave it its own meaning.
        if declared is None:
            declared = _declared_flags(scannable)
        if match.group(0)[2:].split()[0].lower() in declared:
            continue
        marker = f"_directive:{pattern.pattern}:{match.group(0).lower()}"
        if marker in loaded:
            continue
        print(directive_fn(match))
        print()
        new_marks.append(marker)
    if new_marks:
        mark_as_loaded(new_marks)

    # check_mcp_fallbacks() derives the server name from an "mcp/MCP_*.md" path, so
    # dropping Context7's doc also dropped its "connector not enabled" notice. The
    # flag carries it instead.
    if _C7_PATTERN.search(scannable):
        notification = check_mcp_and_notify("context7", session_id)
        if notification:
            print(f"<!-- {notification} -->")
            print()


# /sc-prompt takes its per-model direction from the claude-api skill's
# model-migration reference, which lives outside the install tree at a path that
# differs by machine and by scope. The skill ships a mirror of that reference
# and the mirror is authoritative only while the reference is unreachable or
# has no section for the target — a
# rule prose alone cannot enforce, since the model cannot prefer a file nobody
# told it the location of. Resolving it here turns the rule into an injected
# fact and hands over the line ranges, so the read costs one Read instead of a
# glob and two greps.
_PROMPT_COMMAND_PATTERN = re.compile(r"/sc-prompt\b")

_MIGRATION_REF_GLOBS = (
    "plugins/marketplaces/*/skills/claude-api/shared/model-migration.md",
    "plugins/cache/*/*/*/skills/claude-api/shared/model-migration.md",
    "skills/claude-api/shared/model-migration.md",
)

# Anchors in file order. The behavioral-shifts heading repeats once per model
# section and identifies none of them on its own, so each range is found by
# anchoring on the model heading first. Fable carries two sections — the
# migration section and the 5 -> 5.1 delta — and the command's table draws on
# both. Matching is whole-line, so the Opus 5 anchor never matches the Opus 5.5
# heading. A reference copy older than the 5.5 sections simply yields no range
# for those keys, and the command falls back as its fact_sourcing says.
_MIGRATION_REF_ANCHORS = (
    ("claude-opus-5", "## Migrating to Claude Opus 5"),
    ("claude-fable-5-1", "## Migrating to Claude Fable 5.1"),
    ("claude-fable-5-1", "## Migrating to Claude Fable 5.1 from Claude Fable 5"),
    ("claude-opus-5-5", "## Migrating to Claude Opus 5.5"),
    ("claude-sonnet-5-5", "## Migrating to Claude Sonnet 5.5"),
)
_MIGRATION_REF_SECTION = "### Behavioral shifts (prompt-tunable)"

# Claude Code also ships claude-api as a bundled skill, extracted on use to
# <temp>/claude/bundled-skills/<cc-version>/<hash>/, where <temp> is
# CLAUDE_CODE_TMPDIR or the system temp directory. Without this lookup a machine
# with no plugin copy always fell back to the mirror while the reference sat on
# disk. The layout is Claude Code's own and undocumented: if it moves, nothing
# matches and the mirror carries the rewrite, as before.
_BUNDLED_REF_GLOB = "claude/bundled-skills/*/*/claude-api/shared/model-migration.md"


def migration_reference_roots() -> list[Path]:
    """Every .claude directory Claude Code can load the claude-api skill from.

    The install scope of superclaude says nothing about where the skill lives:
    a user-scope superclaude sits beside a project-scope skill, and
    CLAUDE_CONFIG_DIR moves the user directory. Search all of them.
    """
    candidates = [claude_base(), project_root() / ".claude"]
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        candidates.append(Path(config_dir))
    candidates.append(Path.home() / ".claude")
    return list(dict.fromkeys(candidates))


def find_migration_reference(roots: list[Path] | None = None) -> Path | None:
    """Locate the claude-api model-migration reference on this machine.

    An installed copy comes first, newest mtime winning: the marketplace clone
    auto-updates, and a plugin-cache copy pinned to an older release can sit
    beside it. With none installed, Claude Code's bundled copy is used. Explicit
    roots search only those roots.
    """
    search_bundled = roots is None
    if roots is None:
        roots = migration_reference_roots()
    found: list[Path] = []
    for root in roots:
        for pattern in _MIGRATION_REF_GLOBS:
            try:
                found.extend(p for p in root.glob(pattern) if p.is_file())
            except OSError:
                continue
    # A file that vanishes between glob and stat raises OSError, which the one
    # caller already treats as "no reference found".
    newest = max(found, key=lambda p: p.stat().st_mtime, default=None)
    if newest is None and search_bundled:
        return find_bundled_reference()
    return newest


def bundled_reference_roots() -> list[Path]:
    """Temp directories Claude Code may have extracted its bundled skills to."""
    values = (os.environ.get("CLAUDE_CODE_TMPDIR"), tempfile.gettempdir())
    return list(dict.fromkeys(Path(v) for v in values if v))


def find_bundled_reference(roots: list[Path] | None = None) -> Path | None:
    """The bundled claude-api reference of the highest Claude Code version.

    Every Claude Code version extracts its own copy and old ones stay, so the
    version directory decides, not mtime: an old version can be extracted
    again after a newer one.
    """
    if roots is None:
        roots = bundled_reference_roots()
    best: tuple[tuple[int, ...], Path] | None = None
    for root in roots:
        try:
            matches = [p for p in root.glob(_BUNDLED_REF_GLOB) if p.is_file()]
        except OSError:
            continue
        for path in matches:
            version = path.parents[3].name
            if not re.fullmatch(r"\d+(?:\.\d+)*", version):
                continue
            key = tuple(int(part) for part in version.split("."))
            if best is None or key > best[0]:
                best = (key, path)
    return best[1] if best else None


def migration_reference_ranges(path: Path) -> dict[str, list[str]]:
    """Line ranges of each target model's prompt-tunable material.

    One range per model section: from its behavioral-shifts heading to the end
    of that section. Empty when the reference has renamed or dropped those
    headings — drift the skill has to see rather than mirror silently.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    ranges: dict[str, list[str]] = {}
    for model, anchor in _MIGRATION_REF_ANCHORS:
        start = next(
            (i for i, line in enumerate(lines) if line.rstrip() == anchor), None
        )
        if start is None:
            continue
        # The model's section ends at the next "## " heading. The shifts
        # heading is searched only inside it, so a section without one yields
        # no range instead of borrowing the next model's.
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
            len(lines),
        )
        section = next(
            (
                i
                for i in range(start + 1, end)
                if lines[i].rstrip() == _MIGRATION_REF_SECTION
            ),
            None,
        )
        if section is None:
            continue
        # The range runs from the shifts heading to the end of the model's
        # section, not to the next "###": the sub-sections that follow it (the
        # migration checklist, the long-running-agent recommendations) carry
        # direction the skill's mirror files carry.
        ranges.setdefault(model, []).append(f"L{section + 1}-{end}")
    return ranges


def _emit_prompt_command_reference(prompt: str) -> None:
    """Tell /sc-prompt where its model facts live, or that they are not here."""
    if not _PROMPT_COMMAND_PATTERN.search(scannable_prompt(prompt)):
        return
    try:
        path = find_migration_reference()
    except OSError:
        path = None
    if path is None:
        print(
            "<!-- superclaude /sc-prompt: no claude-api model-migration reference "
            "in the project, user or CLAUDE_CONFIG_DIR .claude directories or in "
            "Claude Code's bundled skills — the "
            "skill's mirror file for the target is authoritative, and the report states "
            "that the reference was not read. -->"
        )
        print()
        return
    ranges = migration_reference_ranges(path)
    if not ranges:
        print(
            f"<!-- superclaude /sc-prompt: claude-api model-migration reference at "
            f"{path} — its model anchors have moved, so locate the target's "
            "behavioral-shifts section by hand before trusting the mirror files. -->"
        )
        print()
        return
    located = "; ".join(
        f"'{model}' {', '.join(spans)}" for model, spans in ranges.items()
    )
    print(
        f"<!-- superclaude /sc-prompt: claude-api model-migration reference at "
        f"{path} — {located}. Read the target model's section before applying "
        "the delta; on conflict it wins over the skill's mirror files. "
        "A target missing from the ranges above has no section here, so its "
        "mirror file carries the rewrite. -->"
    )
    print()


# Claude Code fires UserPromptSubmit for turns the harness inserts too: a
# sub-agent's hand-back and a background task's notification arrive as the
# `prompt`, so a filename or flag name in a report triggered docs and directives
# nobody typed. The hook input's `source` field marks these as "system", but
# CC 2.1.296 does not send it yet; until it does, the wrapper each one starts
# with is the only marker. The /goal notice quotes the goal condition without
# its slash, so `sc:implement --plan <file>` read as the global --plan and told
# the auto-continuing session to wait for approval.
_HARNESS_TURN_PREFIXES = (
    "<agent-message ",
    "<task-notification>",
    "A session-scoped Stop hook is now active",
)


def _is_harness_turn(prompt: str, source: object) -> bool:
    """True when the harness, not the user, wrote this prompt."""
    return source == "system" or prompt.lstrip().startswith(_HARNESS_TURN_PREFIXES)


def _parse_hook_input(stdin_data: str) -> tuple[str, str | None]:
    """Split hook stdin into (prompt, CC session_id or None).

    The prompt is the JSON "prompt" field, else the raw text (stdin that is not
    a JSON object is itself the prompt). A harness-inserted turn yields an empty
    prompt, since the user typed none of it. The session id keys mcp_fallback's
    once-per-session dedup to the real Claude Code session, so hints re-arm each
    session instead of once per machine.
    """
    try:
        data = json.loads(stdin_data)
    except (json.JSONDecodeError, TypeError):
        data = None
    if not isinstance(data, dict):
        return ("" if _is_harness_turn(stdin_data, None) else stdin_data), None
    session_id = data.get("session_id")
    prompt = data.get("prompt", stdin_data)
    if isinstance(prompt, str) and _is_harness_turn(prompt, data.get("source")):
        prompt = ""
    return (
        prompt,
        session_id if isinstance(session_id, str) and session_id else None,
    )


def main() -> None:
    # Read and parse JSON input from Claude Code
    prompt, session_id = _parse_hook_input(read_hook_stdin())
    # Pin the dedup cache before anything reads it — a concurrent session in the
    # same project must not consume the injections meant for this one.
    resolve_cache_file(session_id)

    if not prompt or not prompt.strip():
        return

    # v3.2: Resolve flag typos before processing
    flag_notifications = resolve_flags(prompt)
    if flag_notifications:
        for note in flag_notifications:
            print(f"<!-- superclaude flag: {note} -->")
        print()

    # Execution flag directives (inline behavioral hints — no file injection)
    _emit_execution_directives(prompt, session_id)

    # An unknown /sc: name must not read as a real command
    command_notes, unresolved_commands = resolve_command_name(prompt)
    for note in command_notes:
        print(f"<!-- superclaude command: {note} -->")
    if command_notes:
        print()

    # /sc-prompt sources its per-model facts from outside the install tree;
    # resolving the reference here is what makes "upstream wins over the mirror"
    # actionable instead of a rule the skill has to remember.
    _emit_prompt_command_reference(prompt)

    # Check triggers and get contexts to load
    trigger_prompt = strip_unresolved_commands(prompt, unresolved_commands)
    contexts = check_triggers(trigger_prompt)

    # --no-mcp notification — once per session
    if (
        "--no-mcp" in scannable_prompt(prompt).lower()
        and "_notice:--no-mcp" not in get_loaded_contexts()
    ):
        print(
            "<!-- --no-mcp: MCP contexts suppressed. Using native tools + WebSearch. -->"
        )
        print()
        mark_as_loaded("_notice:--no-mcp")

    if not contexts:
        return

    # Output based on mode
    if INJECT_MODE:
        output_inject_mode(contexts, prompt=prompt, session_id=session_id)
    else:
        output_directive_mode(contexts)


if __name__ == "__main__":
    force_utf8_stdio()
    main()
    sys.exit(0)
