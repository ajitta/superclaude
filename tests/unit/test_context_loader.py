"""
Unit tests for context_loader

Tests: resolve_flags (alias/fuzzy matching),
       tiered injection (TIER_0_MAP, INSTRUCTION_MAP, _get_injection_tier)
"""

import json
import re
from collections.abc import Iterable
from pathlib import Path

import pytest

import superclaude
from superclaude.scripts.context_loader import (
    COMPOSITE_FLAGS,
    INSTRUCTION_MAP,
    TIER_0_MAP,
    TRIGGER_MAP,
    VALID_FLAGS,
    _get_injection_tier,
    _parse_hook_input,
    estimate_tokens,
    resolve_flags,
)


class TestParseHookInput:
    """_parse_hook_input pulls the prompt and the CC session id from hook stdin."""

    def test_extracts_session_id(self):
        stdin = json.dumps({"session_id": "abc123", "prompt": "hello"})
        assert _parse_hook_input(stdin) == ("hello", "abc123")

    def test_missing_session_id_returns_none(self):
        assert _parse_hook_input(json.dumps({"prompt": "hello"})) == ("hello", None)

    def test_invalid_json_returns_none(self):
        assert _parse_hook_input("not json") == ("not json", None)

    def test_non_dict_json_returns_none(self):
        stdin = json.dumps(["a", "b"])
        assert _parse_hook_input(stdin) == (stdin, None)

    def test_empty_session_id_returns_none(self):
        assert _parse_hook_input(json.dumps({"session_id": ""}))[1] is None

    @pytest.mark.parametrize("prompt", [None, ["--loop"], {"text": "--loop"}, 7])
    def test_a_prompt_that_is_not_a_string_yields_empty_prompt(self, prompt):
        # main() calls prompt.strip(); a list there was an AttributeError traceback.
        stdin = json.dumps({"session_id": "s", "prompt": prompt})
        assert _parse_hook_input(stdin) == ("", "s")

    def test_json_nested_past_the_recursion_limit_is_not_json(self):
        # json.loads raises RecursionError here, which is not a JSONDecodeError.
        stdin = "[" * 100_000 + "]" * 100_000
        assert _parse_hook_input(stdin) == (stdin, None)

    def test_system_source_yields_empty_prompt(self):
        stdin = json.dumps({"session_id": "s", "prompt": "--loop", "source": "system"})
        assert _parse_hook_input(stdin) == ("", "s")

    def test_user_source_keeps_prompt(self):
        stdin = json.dumps({"prompt": "--loop", "source": "user"})
        assert _parse_hook_input(stdin) == ("--loop", None)

    def test_harness_wrappers_yield_empty_prompt(self):
        for prompt in (HAND_BACK_PROMPT, TASK_NOTIFICATION_PROMPT, GOAL_NOTICE_PROMPT):
            assert _parse_hook_input(json.dumps({"prompt": prompt}))[0] == ""

    def test_wrapper_not_at_start_keeps_prompt(self):
        prompt = f"explain this report:\n{HAND_BACK_PROMPT}"
        assert _parse_hook_input(json.dumps({"prompt": prompt}))[0] == prompt


# Shapes copied from CC 2.1.296 transcripts (queued_command prompts): a
# sub-agent hand-back and a background task notification.
HAND_BACK_PROMPT = (
    '<agent-message from="a1b2c3">\n[Subagent hand-back] The text below is the '
    "final report of a subagent this session delegated to.\n  Found "
    "src/superclaude/agents/business-panel-experts.md; try --loop next.\n"
    "</agent-message>"
)
TASK_NOTIFICATION_PROMPT = (
    "<task-notification>\n<task-id>a1b2c3</task-id>\n<status>completed</status>\n"
    "<result>This agent's report was delivered to you as a message from "
    '"a1b2c3" (its SubagentHandback call).</result>\n</task-notification>'
)
# The /goal activation notice, which quotes the condition the user set.
GOAL_NOTICE_PROMPT = (
    'A session-scoped Stop hook is now active with condition: "sc:implement '
    '--plan docs/features/x/05-plan.md --delegate auto". Briefly acknowledge '
    "the goal, then immediately start (or continue) working toward it."
)


class TestResolveFlags:
    """Test flag alias resolution and fuzzy matching."""

    def test_ultrathink_not_remapped(self):
        """ultrathink is a CC native deep-reasoning trigger, not an SC alias."""
        assert resolve_flags("analyze code --ultrathink") == []

    def test_fast_not_remapped(self):
        """fast is a CC native fast-mode toggle, not an SC flag."""
        assert resolve_flags("analyze code --fast") == []

    def test_removed_alias_parallel_no_auto_remap(self):
        """--parallel removed as alias: the user gets a retired notice, not a remap."""
        notes = resolve_flags("analyze code --parallel")
        assert len(notes) == 1 and "--parallel was retired" in notes[0]

    # --- Valid flags pass through unchanged ---

    def test_valid_flag_unchanged(self):
        assert resolve_flags("analyze --tavily --c7") == []

    def test_no_flags_returns_unchanged(self):
        assert resolve_flags("just a normal prompt") == []

    # --- Fuzzy matching ---

    def test_fuzzy_suggests_close_match(self):
        notes = resolve_flags("run --tavilyy")
        # Should suggest --tavily as a close match
        assert len(notes) == 1
        assert "not a recognized flag" in notes[0]
        assert "--tavily" in notes[0]

    def test_totally_unknown_flag_no_suggestion(self):
        # Too different from any valid flag — may or may not suggest, never raises
        assert isinstance(resolve_flags("run --xyzzy123"), list)

    # --- Multiple flags ---

    def test_multiple_valid_flags_pass_through(self):
        assert resolve_flags("go --vs --delegate --tavily") == []

    def test_mixed_valid_and_unknown(self):
        notes = resolve_flags("run --delegate --xyzbogus --tavily")
        assert all(n.startswith("--xyzbogus") for n in notes)  # valid flags silent

    # --- Edge cases ---

    def test_flag_with_value_preserved(self):
        assert resolve_flags("run --concurrency 5 --tavily") == []

    def test_case_insensitive_flag_detection(self):
        """Valid flags in prompt are lowercased for matching."""
        assert resolve_flags("run --Delegate") == []


class TestTieredInjection:
    """Test 3-tier context injection system."""

    # Expected MCP docs (3 total: 2 tool + 1 behavioral; Sequential and
    # Context7 removed — Context7 is a claude.ai connector that ships its own
    # server instructions, so no doc and no Tier 0 hint)
    EXPECTED_TOOL_MCPS = {
        "mcp/MCP_Playwright.md",
        "mcp/MCP_Chrome-DevTools.md",
    }
    EXPECTED_BEHAVIORAL_MCPS = {
        "mcp/MCP_Tavily.md",
    }

    def test_tool_mcp_gets_tier_0(self):
        """Tool MCPs (Context7, Playwright, etc.) should get Tier 0."""
        for mcp in self.EXPECTED_TOOL_MCPS:
            assert _get_injection_tier(mcp, verbose=False) == 0, (
                f"{mcp} should be Tier 0"
            )

    def test_behavioral_mcp_gets_tier_1(self):
        """Behavioral MCPs (Tavily) should get Tier 1."""
        for mcp in self.EXPECTED_BEHAVIORAL_MCPS:
            assert _get_injection_tier(mcp, verbose=False) == 1, (
                f"{mcp} should be Tier 1"
            )

    def test_mode_always_gets_tier_2(self):
        """Modes should always get Tier 2 (full .md)."""
        assert _get_injection_tier("modes/MODE_Brainstorming.md", verbose=False) == 2
        assert _get_injection_tier("modes/MODE_DeepResearch.md", verbose=False) == 2
        assert _get_injection_tier("modes/MODE_Token_Efficiency.md", verbose=False) == 2

    def test_verbose_context_forces_tier_2(self):
        """--verbose-context should force Tier 2 for everything."""
        assert _get_injection_tier("mcp/MCP_Playwright.md", verbose=True) == 2
        assert _get_injection_tier("mcp/MCP_Tavily.md", verbose=True) == 2
        assert _get_injection_tier("modes/MODE_Brainstorming.md", verbose=True) == 2

    def test_tier_0_and_instruction_map_no_conflicting_keys(self):
        """TIER_0_MAP and INSTRUCTION_MAP may share keys but should not
        both be applied — tier logic selects one or the other."""
        # Behavioral MCPs should be in INSTRUCTION_MAP but NOT in TIER_0_MAP
        for mcp in INSTRUCTION_MAP:
            assert mcp not in TIER_0_MAP, f"{mcp} should NOT be in TIER_0_MAP"

    def test_all_tier_0_entries_are_concise(self):
        """Tier 0 entries should be 1-line summaries (< 100 chars)."""
        for key, value in TIER_0_MAP.items():
            assert len(value) < 100, (
                f"TIER_0_MAP[{key}] is {len(value)} chars — should be < 100"
            )

    def test_all_tool_mcps_in_tier_0_map(self):
        """Every tool MCP should have a Tier 0 summary."""
        for mcp in self.EXPECTED_TOOL_MCPS:
            assert mcp in TIER_0_MAP, f"{mcp} missing from TIER_0_MAP"

    def test_all_behavioral_mcps_in_instruction_map(self):
        """Every behavioral MCP should have an INSTRUCTION_MAP entry."""
        for mcp in self.EXPECTED_BEHAVIORAL_MCPS:
            assert mcp in INSTRUCTION_MAP, f"{mcp} missing from INSTRUCTION_MAP"

    def test_tier_0_devtools_mentions_lighthouse(self):
        """DevTools Tier 0 hint should reference Lighthouse capability."""
        hint = TIER_0_MAP["mcp/MCP_Chrome-DevTools.md"]
        assert "Lighthouse" in hint, "DevTools hint should mention Lighthouse audits"

    def test_tier_0_playwright_mentions_caps(self):
        """Playwright Tier 0 hint should reference capability system."""
        hint = TIER_0_MAP["mcp/MCP_Playwright.md"]
        assert "--caps" in hint or "caps" in hint, (
            "Playwright hint should mention capability system"
        )

    def test_verbose_context_in_valid_flags(self):
        """--verbose-context should be a valid flag."""
        assert "verbose-context" in VALID_FLAGS

    def test_no_morphllm_in_any_map(self):
        """Morphllm should not appear in any injection map (removed)."""
        morphllm_key = "mcp/MCP_Morphllm.md"
        assert morphllm_key not in TIER_0_MAP, (
            "Morphllm should be removed from TIER_0_MAP"
        )
        assert morphllm_key not in INSTRUCTION_MAP, (
            "Morphllm should be removed from INSTRUCTION_MAP"
        )
        assert "morph" not in VALID_FLAGS, "morph should be removed from VALID_FLAGS"
        assert "morphllm" not in VALID_FLAGS, (
            "morphllm should be removed from VALID_FLAGS"
        )


# The installer copies these files out of the source tree verbatim, so the
# source tree is the fixture. context_loader.BASE_PATH is the runtime install
# location and resolves to an empty ~/.claude/superclaude on a machine with no
# install: checking against it made two tests red on `superclaude uninstall`
# (2026-09-05) without any change to the routing tables.
SOURCE_TREE = Path(superclaude.__file__).parent


class TestTriggerMapPaths:
    """Verify all TRIGGER_MAP and COMPOSITE_FLAGS paths name files the installer ships."""

    def test_all_trigger_map_paths_exist(self):
        """Every file referenced in TRIGGER_MAP must exist in the source tree."""
        for _pattern, path, _priority in TRIGGER_MAP:
            assert (SOURCE_TREE / path).exists(), f"TRIGGER_MAP path missing: {path}"

    def test_all_composite_flag_paths_exist(self):
        """Every file referenced in COMPOSITE_FLAGS must exist in the source tree."""
        for flag, entries in COMPOSITE_FLAGS.items():
            for path, _priority in entries:
                assert (SOURCE_TREE / path).exists(), (
                    f"COMPOSITE_FLAGS[{flag}] path missing: {path}"
                )

    def test_no_morphllm_in_trigger_map(self):
        """Morphllm should not appear in any TRIGGER_MAP entry."""
        for _pattern, path, _priority in TRIGGER_MAP:
            assert "Morphllm" not in path, f"Morphllm found in TRIGGER_MAP: {path}"

    def test_no_morphllm_in_composite_flags(self):
        """Morphllm should not appear in any COMPOSITE_FLAGS entry."""
        for flag, entries in COMPOSITE_FLAGS.items():
            for path, _priority in entries:
                assert "Morphllm" not in path, (
                    f"Morphllm found in COMPOSITE_FLAGS[{flag}]: {path}"
                )

    def test_all_mcp_includes_3_servers(self):
        """--all-mcp should activate exactly 3 MCP docs (Tavily, Playwright, Chrome DevTools).
        Context7 is not among them: it ships no doc, and --all-mcp reaches it
        through _C7_PATTERN in _EXECUTION_DIRECTIVES instead."""
        all_mcp_paths = {p for p, _ in COMPOSITE_FLAGS["--all-mcp"]}
        assert len(all_mcp_paths) == 3, (
            f"Expected 3 MCP docs in --all-mcp, got {len(all_mcp_paths)}"
        )

    def test_frontend_verify_includes_2_servers(self):
        """--frontend-verify should activate Playwright + DevTools."""
        fv_paths = {p for p, _ in COMPOSITE_FLAGS["--frontend-verify"]}
        assert fv_paths == {
            "mcp/MCP_Playwright.md",
            "mcp/MCP_Chrome-DevTools.md",
        }

    def test_trigger_map_mcp_count(self):
        """TRIGGER_MAP should have entries for exactly 3 MCP docs (Context7 has none)."""
        mcp_paths = {path for _, path, _ in TRIGGER_MAP if path.startswith("mcp/")}
        assert len(mcp_paths) == 3, (
            f"Expected 3 MCP trigger paths, got {len(mcp_paths)}: {mcp_paths}"
        )

    def test_module_docstring_counts_match_composite_flags(self):
        """The module docstring's per-flag MCP counts follow COMPOSITE_FLAGS."""
        import ast

        from superclaude.scripts import context_loader as cl

        # From the source, not cl.__doc__: python -OO strips docstrings.
        tree = ast.parse(Path(cl.__file__).read_text(encoding="utf-8"))
        doc = ast.get_docstring(tree) or ""
        mismatches = []
        for flag in ("--frontend-verify", "--all-mcp"):
            match = re.search(re.escape(flag) + r" \((\d+) MCP\)", doc)
            assert match, f"module docstring names no '{flag} (N MCP)' count"
            if int(match.group(1)) != len(COMPOSITE_FLAGS[flag]):
                mismatches.append(
                    f"{flag}: docstring {match.group(1)} != "
                    f"COMPOSITE_FLAGS {len(COMPOSITE_FLAGS[flag])}"
                )
        assert not mismatches, "\n".join(mismatches)


class TestCoreLiteSplit:
    """Drift guards for the Phase 2-1 core-lite split: kernel token budget,
    module routing coverage, and full-injection tier of rule modules."""

    KERNEL_CHAR_BUDGET = 7600  # ~2k tokens at chars/3.8 — roadmap 2-1 ceiling

    SRC_CORE = Path(__file__).resolve().parents[2] / "src" / "superclaude" / "core"

    def _modules(self):
        return {
            f"core/rules/{p.name}"
            for p in (self.SRC_CORE / "rules").glob("*.md")
            if p.stem.upper() != "README"
        }

    def test_kernel_stays_within_token_budget(self):
        kernel = (self.SRC_CORE / "RULES.md").read_text(encoding="utf-8")
        assert len(kernel) <= self.KERNEL_CHAR_BUDGET, (
            f"RULES.md kernel {len(kernel)} chars exceeds {self.KERNEL_CHAR_BUDGET} "
            "(~2k tokens) — move detail into core/rules/ modules instead"
        )

    # Room for ordinary rule edits before the guard trips: mode-retire's +56
    # tokens in RULES_DELEGATION.md was the edit that shipped the v4.29.1
    # overflow, so 500 is roughly nine such edits.
    BUDGET_HEADROOM = 500

    def test_rule_modules_fit_the_default_budget_with_headroom(self):
        """Every priority-1 rule module plus the largest routed mode must fit
        the loader's *default* budget with headroom.

        v4.29.1 shipped `/sc:analyze --delegate` dropping RULES_DOCS.md: the
        three P1 rule modules reached 8,015 estimated tokens against an 8,000
        default after a +56-token move into RULES_DELEGATION.md, and nothing
        failed. This guard fails on the edit, not in the field. The mode term is
        the largest *routed* mode (TRIGGER_MAP ∪ COMPOSITE_FLAGS), not a
        directory glob — modes/README.md is never injected. Stacking several
        mode flags on one prompt can still exceed the budget; that costs the
        P2 RULES_INTERACTION.md, never a P1 module, and is a recorded residual.
        """
        from superclaude.utils import DEFAULT_CONTEXT_MAX_TOKENS

        content_root = self.SRC_CORE.parent

        def tokens(rel: str) -> int:
            return estimate_tokens((content_root / rel).read_text(encoding="utf-8"))

        rules_total = sum(tokens(m) for m in sorted(self._modules()))
        routed = {path for _p, path, _pr in TRIGGER_MAP} | {
            path for files in COMPOSITE_FLAGS.values() for path, _pr in files
        }
        largest_mode = max(tokens(p) for p in routed if p.startswith("modes/"))
        total = rules_total + largest_mode + self.BUDGET_HEADROOM

        assert total <= DEFAULT_CONTEXT_MAX_TOKENS, (
            f"core/rules/ ({rules_total}) + largest routed mode ({largest_mode}) "
            f"+ headroom ({self.BUDGET_HEADROOM}) = {total} exceeds the default "
            f"budget {DEFAULT_CONTEXT_MAX_TOKENS}: raise DEFAULT_CONTEXT_MAX_TOKENS "
            "in superclaude.utils or trim wording — do not delete a rule to fit"
        )

    def test_every_rule_module_is_routed_by_trigger_map(self):
        routed = {
            path for _p, path, _pr in TRIGGER_MAP if path.startswith("core/rules/")
        }
        assert self._modules() == routed, (
            "core/rules/ modules and TRIGGER_MAP routing out of sync"
        )

    def test_doc_writing_commands_load_rules_docs(self):
        """A command that hands doc naming to RULES_DOCS <doc_output_convention>
        must get that module injected, or its Save step runs without the rules
        (/sc:intent shipped that way)."""
        # cleanup writes files only in its docs pass, which --type all includes
        extra = {"cleanup": (" --type docs", " --type all")}
        commands = sorted((SOURCE_TREE / "commands").glob("*.md"))
        citing = [
            md.stem
            for md in commands
            if md.stem != "README"
            and "doc_output_convention" in md.read_text(encoding="utf-8")
        ]
        assert "intent" in citing, "command scan found no doc writers"
        for name in citing:
            for suffix in extra.get(name, ("",)):
                prompt = f"/sc:{name} target{suffix}"
                routed = {path for p, path, _pr in TRIGGER_MAP if p.search(prompt)}
                assert "core/rules/RULES_DOCS.md" in routed, (
                    f"{prompt!r} does not inject RULES_DOCS"
                )

    def test_always_loaded_doc_edits_load_rules_docs(self):
        """RULES_DOCS carries Durability routing for text written into files the
        session always loads; a prompt naming one of them must inject it."""
        for prompt in (
            "add this rule to CLAUDE.md",
            "update AGENTS.md with the new test command",
            "record it in .claude/rules/gotchas/testing.md",
            "이 규칙을 CLAUDE.md에 추가해",
            "add a note to ~/.claude/CLAUDE.md",
            "add this to ./CLAUDE.md",
        ):
            routed = {path for p, path, _pr in TRIGGER_MAP if p.search(prompt.lower())}
            assert "core/rules/RULES_DOCS.md" in routed, prompt
        # A mention alone costs ~2.5K tokens for nothing: CLAUDE.md is named in
        # ordinary prompts all the time.
        for prompt in (
            "fix the parser bug",
            "follow the conventions in CLAUDE.md and fix the login bug",
            "what does claude.md say about tests?",
            "see AGENTS.md for the build command",
        ):
            routed = {path for p, path, _pr in TRIGGER_MAP if p.search(prompt.lower())}
            assert "core/rules/RULES_DOCS.md" not in routed, prompt

    def test_rule_modules_inject_full_md(self):
        """Rule modules carry behavioral content — must stay Tier 2 (full .md),
        never silently downgraded to instruction-string tiers."""
        for path in self._modules():
            assert _get_injection_tier(path, verbose=False) == 2, (
                f"{path} not Tier 2 — remove it from INSTRUCTION_MAP/TIER_0_MAP"
            )

    def test_kernel_module_map_lists_every_module(self):
        """Kernel's on_demand_modules table is the discovery surface for
        explicit Reads — every shipped module must be listed."""
        kernel = (self.SRC_CORE / "RULES.md").read_text(encoding="utf-8")
        for module in self._modules():
            assert module in kernel, f"kernel module map missing {module}"

    @staticmethod
    def _top_level_sections(text):
        """Sections directly under the root tag, minus <role>. Tags sit at a
        2-space indent at both levels, so nesting is read from line spans."""
        spans, open_at = [], {}
        for i, line in enumerate(text.splitlines()):
            m = re.match(r"^  <(/?)([a-z][a-z_]*)[\s>/]", line)
            if not m:
                continue
            closing, name = m.groups()
            if closing:
                spans.append((open_at.pop(name), i, name))
            elif re.search(rf"</{name}>\s*$", line) or line.rstrip().endswith("/>"):
                spans.append((i, i, name))
            else:
                open_at[name] = i
        return {
            name
            for start, end, name in spans
            if name != "role" and not any(s < start and end < e for s, e, _ in spans)
        }

    def test_module_tables_name_each_modules_sections(self):
        """The kernel table and core/README.md each list every module's
        sections by hand; a renamed or added section left both stale with
        nothing failing. A cell is comma-separated section names, each
        optionally followed by a parenthetical."""
        row = re.compile(
            r"^\s*\|\s*(?:core/)?rules/(RULES_\w+\.md)\s*\|([^|]+)\|", re.MULTILINE
        )
        for table in ("RULES.md", "README.md"):
            text = (self.SRC_CORE / table).read_text(encoding="utf-8")
            rows = dict(row.findall(text))
            for module in self._modules():
                name = module.removeprefix("core/rules/")
                assert name in rows, f"{table}: no row for {name}"
                cell = re.sub(r"\([^)]*\)", "", rows[name])
                listed = {s.strip() for s in cell.split(",")}
                actual = self._top_level_sections(
                    (self.SRC_CORE / "rules" / name).read_text(encoding="utf-8")
                )
                assert listed == actual, (
                    f"{table} row for {name}: missing {sorted(actual - listed)}, "
                    f"not a section {sorted(listed - actual)}"
                )


LOADER_SCRIPT = (
    Path(__file__).parent.parent.parent
    / "src"
    / "superclaude"
    / "scripts"
    / "context_loader.py"
)
CONTENT_ROOT = Path(__file__).parent.parent.parent / "src" / "superclaude"


def run_loader(
    prompt: str,
    project_dir: Path,
    session_id: str | None = None,
    env_override: dict[str, str] | None = None,
    env_unset: Iterable[str] = (),
) -> str:
    """Invoke context_loader.py as Claude Code does; return its stdout.

    ``SUPERCLAUDE_PATH`` pins the content root so injection does not depend on
    what happens to be installed on the machine running the suite, and the
    ``.claude/superclaude`` marker under ``project_dir`` keeps ``claude_base()``
    — and therefore all hook state — inside the sandbox. ``env_override`` sets
    loader knobs such as ``CLAUDE_CONTEXT_MAX_TOKENS`` for one run; ``env_unset``
    removes knobs the developer's shell may export, so a test of the loader's
    *default* is not steered by the machine it runs on.
    """
    import os
    import subprocess
    import sys

    env = os.environ.copy()
    for name in env_unset:
        env.pop(name, None)
    env["CLAUDE_PROJECT_DIR"] = str(project_dir)
    env["SUPERCLAUDE_PATH"] = str(CONTENT_ROOT)
    if env_override:
        env.update(env_override)
    payload: dict[str, str] = {"prompt": prompt}
    if session_id is not None:
        payload["session_id"] = session_id

    result = subprocess.run(
        [sys.executable, str(LOADER_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, f"loader crashed: {result.stderr}"
    return result.stdout


class TestSessionScopedCache:
    """The dedup cache is per (project, session), not per project.

    Two Claude Code windows open on one repository are two sessions. Keying the
    cache on the project alone means the first one to trigger a context marks it
    loaded for both, and the second is silently starved (A3).
    """

    PROMPT = "analyze this --tavily"

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def _state_dir(self, project: Path) -> Path:
        return project / ".claude" / ".superclaude_hooks"

    def test_second_session_still_gets_context(self, tmp_path: Path):
        """Two sessions, one prompt: both must be injected into."""
        project = self._project(tmp_path)

        first = run_loader(self.PROMPT, project, session_id="session-A")
        second = run_loader(self.PROMPT, project, session_id="session-B")

        assert first.strip(), "session A received no injection"
        assert second.strip(), (
            "session B received no injection — the dedup cache is shared across "
            "sessions instead of being keyed to one"
        )

    def test_same_session_still_dedupes(self, tmp_path: Path):
        """Session keying must not cost the within-session dedup."""
        project = self._project(tmp_path)

        first = run_loader(self.PROMPT, project, session_id="session-A")
        repeat = run_loader(self.PROMPT, project, session_id="session-A")

        assert first.strip(), "first prompt of the session received no injection"
        assert not repeat.strip(), "the same context was injected twice in one session"

    def test_cache_file_is_named_for_the_session(self, tmp_path: Path):
        """The filename carries both keys, so the two sessions cannot collide."""
        project = self._project(tmp_path)

        run_loader(self.PROMPT, project, session_id="session-A")
        run_loader(self.PROMPT, project, session_id="session-B")

        names = sorted(
            p.name for p in self._state_dir(project).glob("claude_context_*")
        )
        assert len(names) == 2, f"expected one cache file per session, got {names}"
        assert all(n.endswith(("_session-A.txt", "_session-B.txt")) for n in names), (
            names
        )

    def test_missing_session_id_falls_back_to_project_key(self, tmp_path: Path):
        """Stdin without a session id still dedupes, under the project-only name."""
        from superclaude.utils import project_key

        project = self._project(tmp_path)

        first = run_loader(self.PROMPT, project)
        repeat = run_loader(self.PROMPT, project)

        assert first.strip(), "first prompt received no injection"
        assert not repeat.strip(), "fallback path lost its dedup"

        import os

        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        try:
            expected = f"claude_context_{project_key()}.txt"
        finally:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        assert (self._state_dir(project) / expected).exists()


class TestCommandNameResolution:
    """A mistyped or retired /sc: name must say so, not look like a real command.

    24 misspelled invocations and 25 uses of /sc:workflow — renamed to roadmap
    with no alias left behind — resolved to nothing and were answered in silence,
    while the loader still injected command context for them. A nonexistent
    command looked to the model exactly like a real one (A7c).
    """

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_typo_names_the_command_it_meant(self, tmp_path: Path):
        out = run_loader("/sc:analayze this module", self._project(tmp_path), "s1")
        assert "analayze" in out and "/sc:analyze" in out

    def test_retired_name_names_its_replacement(self, tmp_path: Path):
        out = run_loader(
            "/sc:workflow for the auth rework", self._project(tmp_path), "s1"
        )
        assert "/sc:workflow" in out and "/sc:roadmap" in out

    def test_command_turned_skill_names_the_skill(self, tmp_path: Path):
        """/sc:prompt became the sc-prompt skill; no command is left to inject."""
        out = run_loader("/sc:prompt ./sys.md", self._project(tmp_path), "s1")
        assert "/sc:prompt was renamed" in out and "/sc-prompt" in out
        assert "context-inject" not in out

    def test_unresolvable_name_injects_no_command_context(self, tmp_path: Path):
        """Silence plus 1,469 bytes of context is the worst of both."""
        out = run_loader("/sc:zzzzzz now", self._project(tmp_path), "s1")
        assert "zzzzzz" in out, "an unknown command was answered in silence"
        assert "context-inject" not in out, (
            "command context was injected for a command that does not exist"
        )

    def test_real_command_stays_silent(self, tmp_path: Path):
        out = run_loader("/sc:analyze this module", self._project(tmp_path), "s1")
        assert "superclaude command:" not in out
        assert "context-inject" in out, "a real command lost its context"

    def test_one_notice_per_prompt(self, tmp_path: Path):
        out = run_loader(
            "/sc:analayze then /sc:analayze again", self._project(tmp_path), "s1"
        )
        assert out.count("superclaude command:") == 1


class TestRetiredFlagNotices:
    """Flags the framework removed must redirect, not vanish.

    --think (175 uses), --think-hard (145) and --parellel (159) were typed long
    after their targets were deleted, and produced nothing at all. --ultrathink
    and --effort are native Claude Code controls, so silence is correct for them
    (A7a, A7b, D5 — the flag is not restored, the notice carries the redirect).
    """

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_retired_think_flag_redirects(self, tmp_path: Path):
        out = run_loader("--think-hard about this", self._project(tmp_path), "s1")
        assert out.count("superclaude flag:") == 1
        assert "--think-hard" in out and "effort" in out

    def test_retired_seq_flag_redirects(self, tmp_path: Path):
        """--seq outlived Sequential MCP; the notice has to say where it went."""
        out = run_loader("--seq debug this", self._project(tmp_path), "s1")
        assert out.count("superclaude flag:") == 1
        assert "--seq" in out and "native reasoning" in out.lower()

    def test_retired_task_manage_flag_redirects(self, tmp_path: Path):
        """MODE_Task_Management.md is gone; the flag names the task tools and /sc:save."""
        out = run_loader("implement it --task-manage", self._project(tmp_path), "s1")
        assert out.count("superclaude flag:") == 1
        assert "--task-manage" in out and "/sc:save" in out
        assert "<context-inject" not in out

    def test_retired_orchestrate_flag_redirects(self, tmp_path: Path):
        """MODE_Orchestration.md is gone; the flag names /sc:select-tool."""
        out = run_loader("fix all three --orchestrate", self._project(tmp_path), "s1")
        assert out.count("superclaude flag:") == 1
        assert "--orchestrate" in out and "/sc:select-tool" in out
        assert "<context-inject" not in out

    def test_typo_of_a_retired_flag_redirects(self, tmp_path: Path):
        """--parellel has no valid flag within edit distance 2, so it stayed silent."""
        out = run_loader("--parellel please", self._project(tmp_path), "s1")
        assert out.count("superclaude flag:") == 1
        assert "--delegate" in out or "--concurrency" in out

    def test_native_controls_stay_silent(self, tmp_path: Path):
        for prompt in ("--effort high", "--ultrathink about it"):
            out = run_loader(prompt, self._project(tmp_path), "s1")
            assert "superclaude flag:" not in out, f"{prompt} produced a notice"

    def test_valid_flag_typo_still_suggests(self, tmp_path: Path):
        """The existing fuzzy fallback must survive the retired-flag pass."""
        out = run_loader("--instrospect this", self._project(tmp_path), "s1")
        assert "--introspect" in out


class TestFlagsAreReadWhereTheyAreUsed:
    """A flag string in text is not a flag the user is using.

    Every `--name` in the payload was a candidate, so a pasted shell command, a
    quoted option in a review, or a sub-agent report listing flag names produced
    advice about flags nobody typed — and, worse, fired real behaviour:
    `--verbose-context` forces full .md injection at 5-10x the token cost, and
    `--plan`, `--loop`, `--iterations` and `--concurrency` inject execution
    directives. Both were reproduced from a report that merely quoted the names.
    """

    def _notices(self, prompt):
        from superclaude.scripts.context_loader import resolve_flags

        return resolve_flags(prompt)

    def test_a_shell_command_option_is_left_alone(self):
        for line in (
            "cargo test --parallel",
            "run pytest --no-parallel for me",
            "curl --link https://example.com",
            "git status --porcelain",
            "npm run build --verbose",
        ):
            assert self._notices(line) == [], f"{line!r} produced flag advice"

    def test_a_quoted_flag_is_a_mention_not_a_use(self):
        assert self._notices("the docs say `--parallel` was removed") == []
        assert self._notices("```\n--think-hard --verbose-context\n```") == []
        assert self._notices("> quoting: --think-hard") == []

    def test_a_typed_retired_flag_is_still_answered(self):
        """The 479 --think* and 159 --parallel uses were typed as bare prompts."""
        assert len(self._notices("analyze this repo --think-hard")) == 1
        assert len(self._notices("--parellel run the tests")) == 1

    def test_native_controls_stay_silent(self):
        assert self._notices("--ultrathink about this") == []

    def test_verbose_context_does_not_fire_from_quoted_text(self, capsys):
        from superclaude.scripts.context_loader import output_inject_mode

        output_inject_mode([], prompt="the flag `--verbose-context` exists")
        assert "forcing full .md injection" not in capsys.readouterr().out

    def test_verbose_context_still_fires_when_typed(self, capsys):
        from superclaude.scripts.context_loader import output_inject_mode

        output_inject_mode([], prompt="explain this --verbose-context")
        assert "forcing full .md injection" in capsys.readouterr().out

    def test_execution_directives_do_not_fire_from_quoted_text(self, capsys):
        from superclaude.scripts.context_loader import _emit_execution_directives

        _emit_execution_directives("the report mentions `--plan` and ```--loop```")
        assert capsys.readouterr().out.strip() == ""


class TestContext7HasNoDocOnlyAFlag:
    """Context7 ships as a claude.ai connector, so its MCP doc was deleted: the
    connector's own server instructions and the two tool descriptions already
    carried when-to-use, resolve-then-query order, version-pin format and the
    3-call cap. What they do not carry is the reason the flag survives — the
    connector fires on the user *asking about* a library and excludes
    refactoring and debugging outright, so --c7 is the override.
    """

    def _emit(self, prompt, monkeypatch, capsys):
        from superclaude.scripts import context_loader as cl

        monkeypatch.setattr(cl, "get_loaded_contexts", lambda: set())
        monkeypatch.setattr(cl, "mark_as_loaded", lambda _marks: None)
        monkeypatch.setattr(cl, "check_mcp_and_notify", lambda *a, **k: None)
        cl._emit_execution_directives(prompt)
        return capsys.readouterr().out

    def test_no_context7_doc_ships(self):
        mcp_dir = Path(__file__).resolve().parents[2] / "src" / "superclaude" / "mcp"
        assert not (mcp_dir / "MCP_Context7.md").exists()

    def test_no_context7_wiring_remains(self):
        assert "mcp/MCP_Context7.md" not in TIER_0_MAP
        assert "mcp/MCP_Context7.md" not in INSTRUCTION_MAP
        assert all(path != "mcp/MCP_Context7.md" for _, path, _ in TRIGGER_MAP)

    def test_removed_symbol_server_doc_ships_nowhere(self):
        """The symbol-server doc was deleted along with its flag, injection
        and fallback hint; no map, flag set or server roster may keep it."""
        from superclaude.hooks.mcp_fallback import MCP_FALLBACKS
        from superclaude.utils import CURRENT_MCP_SERVERS

        doc = "mcp/MCP_Serena.md"
        mcp_dir = Path(__file__).resolve().parents[2] / "src" / "superclaude" / "mcp"
        assert not (mcp_dir / "MCP_Serena.md").exists()
        assert doc not in TIER_0_MAP
        assert doc not in INSTRUCTION_MAP
        assert all(path != doc for _, path, _ in TRIGGER_MAP)
        assert all(doc not in files for files in COMPOSITE_FLAGS.values())
        assert "serena" not in VALID_FLAGS
        assert "serena" not in MCP_FALLBACKS
        assert "serena" not in CURRENT_MCP_SERVERS
        assert resolve_flags("analyze --serena x") == []

    def test_typed_c7_still_forces_a_lookup(self, monkeypatch, capsys):
        out = self._emit("--c7 add stripe checkout to this route", monkeypatch, capsys)
        assert '<sc-directive flag="--c7">' in out
        assert "mandatory" in out

    def test_all_mcp_reaches_context7_too(self, monkeypatch, capsys):
        """--all-mcp lost its Context7 entry in COMPOSITE_FLAGS, so the
        directive is the only thing left carrying it."""
        out = self._emit("--all-mcp go", monkeypatch, capsys)
        assert "<sc-directive" in out

    def test_a_quoted_c7_is_a_mention_not_a_use(self, monkeypatch, capsys):
        out = self._emit("the docs mention `--c7` somewhere", monkeypatch, capsys)
        assert "sc-directive" not in out

    def test_the_directive_does_not_restate_the_connector(self, monkeypatch, capsys):
        """Every line the connector or a tool description already says is a
        line this directive must not spend context on."""
        out = self._emit("--c7 go", monkeypatch, capsys).lower()
        for duplicated in ("resolve-library-id", "3 times", "prefer this over"):
            assert duplicated not in out, f"directive restates {duplicated!r}"


class TestEveryCommandTokenIsChecked:
    """A prompt can name more than one command, and each one has to be right.

    Only the first `/sc:` token was inspected, so a valid name up front let every
    later unknown one through unremarked. The reverse was worse: when the first
    token was unresolvable, suppression stripped *all* `/sc:` tokens from the
    trigger prompt, taking a valid command's context with it.
    """

    def _resolve(self, prompt, monkeypatch):
        from superclaude.scripts import context_loader as cl

        monkeypatch.setattr(cl, "_known_command_names", lambda: {"analyze", "review"})
        return cl.resolve_command_name(prompt)

    def test_a_later_unknown_name_is_named(self, monkeypatch):
        notes, _suppressed = self._resolve("/sc:analyze then /sc:zzzzzz", monkeypatch)

        assert any("zzzzzz" in note for note in notes)

    def test_suppression_keeps_a_valid_command(self, monkeypatch):
        from superclaude.scripts import context_loader as cl

        _notes, suppressed = self._resolve("/sc:zzzzzz and /sc:analyze", monkeypatch)

        assert suppressed == {"zzzzzz"}
        assert cl.strip_unresolved_commands(
            "/sc:zzzzzz and /sc:analyze", suppressed
        ) == (" and /sc:analyze")

    def test_all_valid_names_suppress_nothing(self, monkeypatch):
        notes, suppressed = self._resolve("/sc:analyze and /sc:review", monkeypatch)

        assert notes == []
        assert suppressed == set()


class TestCommandDeclaredFlags:
    """A flag a command declares in its <flags> is that command's flag.

    `/sc:implement auth --safe` drew "--safe is not a recognized flag. Did you
    mean: --safe-mode?", and `/sc:implement --plan docs/plans/x.md` drew the
    global --plan directive (write a 5-line plan, wait for approval) although
    implement's --plan names a plan file to follow.
    """

    def _fake_command(self, tmp_path, monkeypatch):
        from superclaude.scripts import context_loader as cl

        (tmp_path / "fake.md").write_text(
            "<syntax>/sc:fake [--safe] [--plan path]</syntax>\n"
            "<flags>\n- --safe: x\n- --plan <path>: y\n</flags>\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(cl, "_command_dirs", lambda: (tmp_path,))
        return cl

    def _directives(self, prompt, tmp_path, monkeypatch, capsys):
        cl = self._fake_command(tmp_path, monkeypatch)
        monkeypatch.setattr(cl, "get_loaded_contexts", lambda: set())
        monkeypatch.setattr(cl, "mark_as_loaded", lambda _marks: None)
        monkeypatch.setattr(cl, "check_mcp_and_notify", lambda *a, **k: None)
        cl._emit_execution_directives(prompt)
        return capsys.readouterr().out

    def test_declared_flag_gets_no_typo_notice(self, tmp_path, monkeypatch):
        cl = self._fake_command(tmp_path, monkeypatch)
        assert cl.resolve_flags("/sc:fake build it --safe") == []

    def test_command_name_case_does_not_matter(self, tmp_path, monkeypatch):
        cl = self._fake_command(tmp_path, monkeypatch)
        assert cl.resolve_flags("/sc:FAKE build it --safe") == []

    def test_undeclaring_command_still_gets_the_notice(self, tmp_path, monkeypatch):
        cl = self._fake_command(tmp_path, monkeypatch)
        assert len(cl.resolve_flags("/sc:other --safe")) == 1

    def test_bare_flag_still_gets_the_notice(self, tmp_path, monkeypatch):
        cl = self._fake_command(tmp_path, monkeypatch)
        assert len(cl.resolve_flags("--safe go")) == 1

    def test_global_typo_is_still_caught_inside_a_command(self, tmp_path, monkeypatch):
        cl = self._fake_command(tmp_path, monkeypatch)
        assert len(cl.resolve_flags("/sc:fake --instrospect")) == 1

    def test_declared_flag_suppresses_the_global_directive(
        self, tmp_path, monkeypatch, capsys
    ):
        out = self._directives(
            "/sc:fake --plan docs/x.md", tmp_path, monkeypatch, capsys
        )
        assert 'sc-directive flag="--plan"' not in out

    def test_undeclaring_command_keeps_the_global_directive(
        self, tmp_path, monkeypatch, capsys
    ):
        out = self._directives(
            "/sc:other --plan docs/x.md", tmp_path, monkeypatch, capsys
        )
        assert 'sc-directive flag="--plan"' in out


class TestShippedCommandFlags:
    """The reported prompts, against the command files that ship.

    The source tree, not BASE_PATH: BASE_PATH is the installed content dir
    (<claude_base>/superclaude), which holds no commands/ in any install.
    """

    def _cl(self, monkeypatch):
        from superclaude.scripts import context_loader as cl

        monkeypatch.setattr(cl, "_command_dirs", lambda: (CONTENT_ROOT / "commands",))
        return cl

    def test_implement_safe_is_not_a_typo(self, monkeypatch):
        cl = self._cl(monkeypatch)
        prompt = "/sc:implement auth API --type api --safe --with-tests"
        assert cl.resolve_flags(prompt) == []

    def test_implement_plan_is_not_the_global_plan(self, monkeypatch, capsys):
        cl = self._cl(monkeypatch)
        monkeypatch.setattr(cl, "get_loaded_contexts", lambda: set())
        monkeypatch.setattr(cl, "mark_as_loaded", lambda _marks: None)
        monkeypatch.setattr(cl, "check_mcp_and_notify", lambda *a, **k: None)
        cl._emit_execution_directives("/sc:implement --plan docs/plans/x.md")
        assert 'sc-directive flag="--plan"' not in capsys.readouterr().out


class TestMigrationReferenceResolution:
    """/sc-prompt's model facts live outside the install tree.

    The skill ships a mirror of the claude-api model-migration reference and
    that mirror is authoritative only while the reference is unreachable. The
    rule is enforceable only if the reference is located at invocation time, so
    these cover the three states the hook can inject: located, absent, and
    present-but-renamed.
    """

    OPUS = "## Migrating to Claude Opus 5"
    FABLE = "## Migrating to Claude Fable 5.1"
    FABLE_DELTA = "## Migrating to Claude Fable 5.1 from Claude Fable 5"
    OPUS55 = "## Migrating to Claude Opus 5.5"
    SONNET55 = "## Migrating to Claude Sonnet 5.5"
    SHIFTS = "### Behavioral shifts (prompt-tunable)"

    def _reference(self, tmp_path, body=None):
        ref = tmp_path / "plugins" / "marketplaces" / "m" / "skills"
        ref = ref / "claude-api" / "shared" / "model-migration.md"
        ref.parent.mkdir(parents=True)
        ref.write_text(body if body is not None else self._body(), encoding="utf-8")
        return ref

    def _body(self):
        return "\n".join(
            [
                "# Model Migration Guide",  # 1
                self.OPUS,  # 2
                "prose",  # 3
                self.SHIFTS,  # 4
                "**Longer responses.**",  # 5
                "### Claude Opus 5 Migration Checklist",  # 6
                "- [ ] **[BLOCKS]** update the model string",  # 7
                self.FABLE,  # 8
                self.SHIFTS,  # 9
                "**Longer turns.**",  # 10
                self.FABLE_DELTA,  # 11
                "prose",  # 12
                self.SHIFTS,  # 13
                "**Batch independent tool calls.**",  # 14
                self.OPUS55,  # 15
                self.SHIFTS,  # 16
                "**Re-evaluate Claude Opus 5-specific instructions.**",  # 17
                self.SONNET55,  # 18
                "prose",  # 19
                self.SHIFTS,  # 20
                "**Verification on coding tasks.**",  # 21
            ]
        )

    def test_ranges_run_to_the_end_of_the_model_section(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        ranges = cl.migration_reference_ranges(self._reference(tmp_path))

        # The checklist after the shifts heading carries direction the mirror
        # table uses, so the range may not stop at the first sibling "###".
        assert ranges["claude-opus-5"] == ["L4-7"]

    def test_both_fable_sections_are_located(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        ranges = cl.migration_reference_ranges(self._reference(tmp_path))

        assert ranges["claude-fable-5-1"] == ["L9-10", "L13-14"]

    def test_five_five_sections_are_located(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        ranges = cl.migration_reference_ranges(self._reference(tmp_path))

        assert ranges["claude-opus-5-5"] == ["L16-17"]
        assert ranges["claude-sonnet-5-5"] == ["L20-21"]

    def test_opus_5_anchor_ignores_the_opus_5_5_heading(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        # "## Migrating to Claude Opus 5" is a prefix of the 5.5 heading. With
        # only the 5.5 section present, a prefix match would hand its range to
        # claude-opus-5.
        body = "\n".join(["# Model Migration Guide", self.OPUS55, self.SHIFTS, "x"])
        ranges = cl.migration_reference_ranges(self._reference(tmp_path, body))

        assert "claude-opus-5" not in ranges
        assert ranges["claude-opus-5-5"] == ["L3-4"]

    def test_section_without_shifts_heading_does_not_borrow_the_next(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        body = "\n".join(["# G", self.OPUS55, "prose", self.SONNET55, self.SHIFTS, "x"])
        ranges = cl.migration_reference_ranges(self._reference(tmp_path, body))

        assert "claude-opus-5-5" not in ranges
        assert ranges["claude-sonnet-5-5"] == ["L5-6"]

    def test_reference_without_five_five_sections_omits_their_keys(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        body = "\n".join(self._body().splitlines()[:14])
        ranges = cl.migration_reference_ranges(self._reference(tmp_path, body))

        assert "claude-opus-5-5" not in ranges
        assert "claude-sonnet-5-5" not in ranges

    def test_renamed_anchor_yields_no_range(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        body = self._body().replace(self.SHIFTS, "### Prompt-tunable behaviour")
        ranges = cl.migration_reference_ranges(self._reference(tmp_path, body))

        assert ranges == {}

    def test_newest_copy_wins(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        old = tmp_path / "skills" / "claude-api" / "shared" / "model-migration.md"
        old.parent.mkdir(parents=True)
        old.write_text("old", encoding="utf-8")
        import os

        os.utime(old, (1, 1))
        new = self._reference(tmp_path)

        assert cl.find_migration_reference([tmp_path]) == new

    def test_project_scope_skill_found_beside_user_scope_install(
        self, tmp_path, monkeypatch
    ):
        from superclaude.scripts import context_loader as cl

        home, proj = tmp_path / "home", tmp_path / "proj"
        (home / ".claude").mkdir(parents=True)
        ref = proj / ".claude" / "skills" / "claude-api" / "shared"
        ref.mkdir(parents=True)
        (ref / "model-migration.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(cl, "claude_base", lambda: home / ".claude")
        monkeypatch.setattr(cl, "project_root", lambda: proj)
        monkeypatch.setattr(cl.Path, "home", classmethod(lambda c: home))
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

        assert cl.find_migration_reference() == ref / "model-migration.md"

    def test_claude_config_dir_is_searched(self, tmp_path, monkeypatch):
        from superclaude.scripts import context_loader as cl

        cfg = tmp_path / "cfg"
        ref = cfg / "skills" / "claude-api" / "shared"
        ref.mkdir(parents=True)
        (ref / "model-migration.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(cl, "claude_base", lambda: tmp_path / "a")
        monkeypatch.setattr(cl, "project_root", lambda: tmp_path / "b")
        monkeypatch.setattr(cl.Path, "home", classmethod(lambda c: tmp_path / "c"))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))

        assert cl.find_migration_reference() == ref / "model-migration.md"

    def test_absent_reference_resolves_to_none(self, tmp_path):
        from superclaude.scripts import context_loader as cl

        assert cl.find_migration_reference([tmp_path]) is None


class TestBundledMigrationReference:
    """Claude Code's own extracted claude-api skill, used when none is installed.

    A machine with no plugin copy always fell back to the mirror while the
    reference sat under <temp>/claude/bundled-skills/<cc-version>/<hash>/.
    """

    @staticmethod
    def _bundled(temp: Path, version: str) -> Path:
        ref = temp / "claude" / "bundled-skills" / version / "abc123"
        ref = ref / "claude-api" / "shared" / "model-migration.md"
        ref.parent.mkdir(parents=True)
        ref.write_text(version, encoding="utf-8")
        return ref

    def test_highest_claude_code_version_wins_over_mtime(self, tmp_path):
        import os

        from superclaude.scripts import context_loader as cl

        newer = self._bundled(tmp_path, "2.1.296")
        os.utime(newer, (1, 1))
        self._bundled(tmp_path, "2.1.99")
        self._bundled(tmp_path, "not-a-version")

        assert cl.find_bundled_reference([tmp_path]) == newer

    def test_used_only_when_no_installed_copy(self, tmp_path, monkeypatch):
        from superclaude.scripts import context_loader as cl

        installed_root = tmp_path / "home"
        temp = tmp_path / "temp"
        bundled = self._bundled(temp, "2.1.296")
        monkeypatch.setattr(cl, "migration_reference_roots", lambda: [installed_root])
        monkeypatch.setattr(cl, "bundled_reference_roots", lambda: [temp])

        assert cl.find_migration_reference() == bundled

        installed = installed_root / "skills" / "claude-api" / "shared"
        installed.mkdir(parents=True)
        (installed / "model-migration.md").write_text("x", encoding="utf-8")

        assert cl.find_migration_reference() == installed / "model-migration.md"

    def test_explicit_roots_skip_the_bundled_copy(self, tmp_path, monkeypatch):
        from superclaude.scripts import context_loader as cl

        temp = tmp_path / "temp"
        self._bundled(temp, "2.1.296")
        monkeypatch.setattr(cl, "bundled_reference_roots", lambda: [temp])

        assert cl.find_migration_reference([tmp_path / "empty"]) is None

    def test_claude_code_tmpdir_is_searched_first(self, tmp_path, monkeypatch):
        from superclaude.scripts import context_loader as cl

        monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path))

        assert cl.bundled_reference_roots()[0] == tmp_path


class TestPromptCommandReferenceInjection:
    """What the hook prints for each of those states."""

    def _emit(self, prompt, monkeypatch, capsys, path=None, ranges=None):
        from superclaude.scripts import context_loader as cl

        monkeypatch.setattr(cl, "find_migration_reference", lambda *a, **k: path)
        monkeypatch.setattr(cl, "migration_reference_ranges", lambda p: ranges or {})
        cl._emit_prompt_command_reference(prompt)
        return capsys.readouterr().out

    def test_other_commands_emit_nothing(self, monkeypatch, capsys):
        out = self._emit("/sc:analyze the module", monkeypatch, capsys, Path("/ref.md"))

        assert out == ""

    def test_located_reference_names_path_and_ranges(self, monkeypatch, capsys):
        out = self._emit(
            "/sc-prompt ./x.md",
            monkeypatch,
            capsys,
            Path("/ref.md"),
            {"claude-opus-5": ["L10-20"]},
        )

        assert str(Path("/ref.md")) in out
        assert "'claude-opus-5' L10-20" in out
        assert "wins over the skill's mirror files" in out

    def test_absent_reference_hands_the_mirror_authority(self, monkeypatch, capsys):
        out = self._emit("/sc-prompt ./x.md", monkeypatch, capsys, None)

        assert "no claude-api model-migration reference" in out
        assert "authoritative" in out
        assert "not read" in out

    def test_renamed_anchors_are_reported_not_silently_mirrored(
        self, monkeypatch, capsys
    ):
        out = self._emit("/sc-prompt ./x.md", monkeypatch, capsys, Path("/ref.md"), {})

        assert "anchors have moved" in out


class TestHarnessTurnsInjectNothing:
    """A sub-agent report or task notification is not the user's prompt.

    CC fires UserPromptSubmit for both, so the filename business-panel-experts.md
    in a report injected MODE_Business_Panel and a quoted --loop emitted its
    directive, though the user typed neither.
    """

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_hand_back_and_notification_inject_nothing(self, tmp_path: Path):
        project = self._project(tmp_path)
        prompts = (HAND_BACK_PROMPT, TASK_NOTIFICATION_PROMPT, GOAL_NOTICE_PROMPT)
        for i, prompt in enumerate(prompts):
            assert run_loader(prompt, project, session_id=f"s{i}") == ""

    def test_same_text_typed_by_the_user_still_triggers(self, tmp_path: Path):
        """Control: the report body without its wrapper does trigger."""
        body = HAND_BACK_PROMPT.split("\n", 1)[1]
        out = run_loader(body, self._project(tmp_path), session_id="s")
        assert "MODE_Business_Panel.md" in out
        assert 'flag="--loop"' in out

    def test_goal_notice_unwrapped_emits_plan_directive(self, tmp_path: Path):
        """Control: without the notice prefix, the quoted --plan fires."""
        body = GOAL_NOTICE_PROMPT.split(": ", 1)[1]
        out = run_loader(body, self._project(tmp_path), session_id="s")
        assert 'flag="--plan"' in out


class TestCacheRecordsOnlyDeliveredContexts:
    """The dedup cache records a context when it is injected, not when it matches.

    2026-10-17 audit: ``check_triggers`` wrote every matched file to the cache
    before ``output_inject_mode`` applied the token budget. A module the budget
    skipped was therefore "loaded" for the rest of the session and never
    injected again — on exactly the busy prompts that triggered three rule
    modules at once.
    """

    # QUALITY (~3.4k tokens) fits a 4000-token budget; DELEGATION (~2.2k) and
    # DOCS (~2.5k) are then over budget and skipped.
    BUDGET = {"CLAUDE_CONTEXT_MAX_TOKENS": "4000"}
    BUSY = "/sc:analyze --delegate the auth module and write up the plan"
    FOLLOW_UP = "spawn a sub-agent for the second half"

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_budget_skipped_context_is_injected_on_the_next_prompt(self, tmp_path):
        project = self._project(tmp_path)

        first = run_loader(self.BUSY, project, session_id="s", env_override=self.BUDGET)
        assert "Budget exceeded" in first, first
        assert "RULES_DELEGATION.md" in first.split("Budget exceeded", 1)[1]
        assert '<context-inject file="core/rules/RULES_DELEGATION.md"' not in first

        second = run_loader(
            self.FOLLOW_UP, project, session_id="s", env_override=self.BUDGET
        )
        assert '<context-inject file="core/rules/RULES_DELEGATION.md"' in second, (
            "a context the budget dropped was recorded as loaded and never injected"
        )

    def test_delivered_context_is_still_deduped(self, tmp_path):
        project = self._project(tmp_path)

        first = run_loader(self.BUSY, project, session_id="s", env_override=self.BUDGET)
        assert '<context-inject file="core/rules/RULES_QUALITY.md"' in first

        repeat = run_loader(
            self.BUSY, project, session_id="s", env_override=self.BUDGET
        )
        assert '<context-inject file="core/rules/RULES_QUALITY.md"' not in repeat


class TestFailsOpenOnStateErrors:
    """Broken hook state costs the dedup, never the injection.

    A cache path that is a directory, or an MCP fallback ledger holding JSON of
    the wrong shape, must not end the hook with a traceback and no output.
    """

    PROMPT = "analyze this --tavily"

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    @staticmethod
    def _state(project: Path) -> Path:
        state = project / ".claude" / ".superclaude_hooks"
        state.mkdir(parents=True, exist_ok=True)
        return state

    def _cache_path(self, project: Path, session: str) -> Path:
        import os

        from superclaude.utils import project_key

        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        try:
            key = project_key()
        finally:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        return self._state(project) / f"claude_context_{key}_{session}.txt"

    @pytest.mark.parametrize("ledger", ["[]", '"text"', "3", '{"s": []}'])
    def test_context_loader_fails_open_on_state_errors_ledger(self, tmp_path, ledger):
        project = self._project(tmp_path)
        (self._state(project) / "mcp_fallbacks.json").write_text(
            ledger, encoding="utf-8"
        )

        out = run_loader(self.PROMPT, project, session_id="s")

        assert 'src="mcp/MCP_Tavily.md"' in out, out

    def test_context_loader_fails_open_on_state_errors_cache_dir(self, tmp_path):
        project = self._project(tmp_path)
        self._cache_path(project, "s").mkdir(parents=True)

        out = run_loader(self.PROMPT, project, session_id="s")

        assert 'src="mcp/MCP_Tavily.md"' in out, out

    def test_context_loader_fails_open_on_undecodable_cache(self, tmp_path):
        project = self._project(tmp_path)
        self._cache_path(project, "s").write_bytes(b"\xff\xfe\x80 not utf-8")

        out = run_loader(self.PROMPT, project, session_id="s")

        assert 'src="mcp/MCP_Tavily.md"' in out, out

    def test_state_dir_that_is_a_file_still_injects(self, tmp_path):
        """mkdir of the cache's parent fails; the write is skipped, not fatal."""
        project = self._project(tmp_path)
        (project / ".claude" / ".superclaude_hooks").write_text("x", encoding="utf-8")

        out = run_loader(self.PROMPT, project, session_id="s")

        assert 'src="mcp/MCP_Tavily.md"' in out, out


class TestQuotedTriggersInjectNothing:
    """A flag or keyword inside code, a quote or an external runner's command
    line is mentioned, not used. ``scannable_prompt`` already blanks those
    regions for flag notices and execution directives; the 2026-10-17 audit
    found ``check_triggers`` matching the raw prompt, so a fenced example of
    ``--brainstorm`` injected the whole mode.
    """

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    def test_fenced_flag_does_not_load_the_mode(self, tmp_path):
        prompt = (
            "Review this transcript:\n```\nsc --brainstorm --play\n```\nIs it right?"
        )
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "MODE_Brainstorming.md" not in out
        assert "MCP_Playwright" not in out

    def test_inline_code_keyword_does_not_load_the_module(self, tmp_path):
        prompt = "the log line says `sub-agent returned` — what does that mean?"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "RULES_DELEGATION.md" not in out

    def test_blockquoted_flag_in_korean_does_not_load_the_mode(self, tmp_path):
        prompt = "이 메시지를 번역해 줘:\n> 다음에는 --brainstorm 으로 시작하세요"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "MODE_Brainstorming.md" not in out

    def test_typed_flag_still_loads_the_mode(self, tmp_path):
        out = run_loader(
            "--brainstorm 새 CLI 설계를 시작하자",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Brainstorming.md" in out

    def test_typed_keyword_still_loads_the_module(self, tmp_path):
        out = run_loader(
            "spawn a sub-agent for the tests", self._project(tmp_path), session_id="s"
        )
        assert "RULES_DELEGATION.md" in out


class TestUndocumentedTriggerAlternativesDoNotFire:
    """Trigger alternatives nobody is told to type were cut (content-structure
    audit 04b §2 (1)). A phrase documented nowhere under ``src/superclaude``
    cannot be a deliberate request for a mode, and ``multi-expert`` is the
    vocabulary of both panels (spec-panel.md and business-panel.md), so it
    injected the business roster into a spec critique. Each removed phrase
    gets a plain-prose negative; the alternatives kept in the same entry get a
    positive so the cut cannot silently widen.
    """

    @staticmethod
    def _project(tmp_path: Path) -> Path:
        (tmp_path / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        return tmp_path

    # --- modes/MODE_Verbalized_Sampling.md: `vs-(cot|multi|standard)` removed

    def test_hyphenated_vs_label_does_not_load_verbalized_sampling(self, tmp_path):
        prompt = "Explain what VS-CoT and VS-Multi mean in the paper's table 3"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "MODE_Verbalized_Sampling.md" not in out

    def test_vs_flag_still_loads_verbalized_sampling(self, tmp_path):
        out = run_loader(
            "--vs cot pick a name for the new CLI",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Verbalized_Sampling.md" in out

    def test_multiple_perspectives_still_loads_verbalized_sampling(self, tmp_path):
        out = run_loader(
            "give me multiple perspectives on the caching design",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Verbalized_Sampling.md" in out

    def test_diverse_responses_still_loads_verbalized_sampling(self, tmp_path):
        out = run_loader(
            "I want diverse responses to the onboarding question",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Verbalized_Sampling.md" in out

    # --- core/BUSINESS_SYMBOLS.md: `strategic.?symbol`, `business.?example` removed

    def test_strategic_symbol_does_not_load_business_symbols(self, tmp_path):
        prompt = "Add a strategic symbol to the roadmap legend in docs/roadmap.md"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "BUSINESS_SYMBOLS.md" not in out

    def test_business_example_does_not_load_business_symbols(self, tmp_path):
        prompt = "Write a business example for the onboarding tutorial"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "BUSINESS_SYMBOLS.md" not in out

    def test_business_symbol_still_loads_business_symbols(self, tmp_path):
        out = run_loader(
            "use the business symbol system for the summary",
            self._project(tmp_path),
            session_id="s",
        )
        assert "BUSINESS_SYMBOLS.md" in out

    def test_structured_business_panel_still_loads_business_symbols(self, tmp_path):
        out = run_loader(
            "/sc:business-panel docs/strategy.md --structured",
            self._project(tmp_path),
            session_id="s",
        )
        assert "BUSINESS_SYMBOLS.md" in out

    # --- modes/MODE_Introspection.md: `analyze reasoning` removed

    def test_analyze_reasoning_does_not_load_introspection(self, tmp_path):
        prompt = "Analyze reasoning errors in this proof of the lemma"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "MODE_Introspection.md" not in out

    def test_introspect_flag_still_loads_introspection(self, tmp_path):
        out = run_loader(
            "--introspect why did the last fix miss the root cause?",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Introspection.md" in out

    def test_self_analysis_still_loads_introspection(self, tmp_path):
        out = run_loader(
            "do a self-analysis of the refactor decision you just made",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Introspection.md" in out

    # --- modes/MODE_Business_Panel.md: `multi.?expert` removed (cross-domain)

    def test_multi_expert_spec_critique_does_not_load_business_panel(self, tmp_path):
        prompt = "Run a multi-expert spec critique of docs/spec.md"
        out = run_loader(prompt, self._project(tmp_path), session_id="s")
        assert "MODE_Business_Panel.md" not in out

    def test_business_panel_flag_still_loads_business_panel(self, tmp_path):
        out = run_loader(
            "--business-panel evaluate the pricing change",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Business_Panel.md" in out

    def test_business_panel_phrase_still_loads_business_panel(self, tmp_path):
        out = run_loader(
            "convene the business panel on our market entry plan",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Business_Panel.md" in out

    def test_strategic_analysis_still_loads_business_panel(self, tmp_path):
        out = run_loader(
            "give me a strategic analysis of the subscription pivot",
            self._project(tmp_path),
            session_id="s",
        )
        assert "MODE_Business_Panel.md" in out


def test_structured_flag_loads_business_symbols_only_for_business_panel():
    """`--structured` means isolated review in /sc:review; only the business panel's
    `--structured` asks for the business symbol system."""
    patterns = [p for p, path, _ in TRIGGER_MAP if path == "core/BUSINESS_SYMBOLS.md"]
    assert patterns

    def loads(prompt):
        return any(re.search(p, prompt) for p in patterns)

    assert loads("/sc:business-panel plan.md --structured")
    assert not loads("/sc:review --scope branch --structured")


class TestDefaultBudgetHoldsTheRuleModules:
    """On the loader's *default* budget, a delegated analysis gets every rule
    module it triggers.

    v4.29.1 regression: `/sc:analyze --delegate` matches RULES_QUALITY,
    RULES_DELEGATION and RULES_DOCS (all P1) plus RULES_INTERACTION (P2); the
    three P1 files reached 8,015 estimated tokens against the 8,000 default, so
    the loader skipped RULES_DOCS.md and injected the 282-token INTERACTION
    module in its place. ``env_unset`` keeps a developer's exported
    CLAUDE_CONTEXT_MAX_TOKENS from masking the default under test.
    """

    PROMPT = "/sc:analyze --delegate the auth module and write up the plan"
    MODULES = (
        "core/rules/RULES_QUALITY.md",
        "core/rules/RULES_DELEGATION.md",
        "core/rules/RULES_DOCS.md",
        "core/rules/RULES_INTERACTION.md",
    )

    def test_delegated_analysis_injects_every_rule_module(self, tmp_path):
        project = tmp_path / "proj"
        (project / ".claude" / "superclaude").mkdir(parents=True)

        out = run_loader(
            self.PROMPT,
            project,
            session_id="s",
            env_unset=("CLAUDE_CONTEXT_MAX_TOKENS",),
        )

        for module in self.MODULES:
            assert f'<context-inject file="{module}"' in out, (
                f"{module} missing on the default budget"
            )
        assert "Budget exceeded" not in out, out


class TestBudgetEnvParsing:
    """A malformed CLAUDE_CONTEXT_MAX_TOKENS must not crash the prompt hook
    at import — that would surface as a hook error on every prompt and inject
    nothing until the shell profile is fixed. Bad values fall back to the
    default budget."""

    @pytest.mark.parametrize("bad", ["8k", "", " "])
    def test_loader_survives_a_malformed_budget(self, tmp_path: Path, bad: str):
        project = tmp_path / "proj"
        (project / ".claude" / "superclaude").mkdir(parents=True)
        out = run_loader(
            "--brainstorm a CLI",
            project,
            env_override={"CLAUDE_CONTEXT_MAX_TOKENS": bad},
        )
        assert "MODE_Brainstorming.md" in out

    def test_int_env_falls_back_on_garbage(self, monkeypatch: pytest.MonkeyPatch):
        from superclaude.utils import int_env

        monkeypatch.setenv("SC_TEST_INT", "12")
        assert int_env("SC_TEST_INT", 8000) == 12
        monkeypatch.setenv("SC_TEST_INT", "8k")
        assert int_env("SC_TEST_INT", 8000) == 8000
        monkeypatch.delenv("SC_TEST_INT")
        assert int_env("SC_TEST_INT", 8000) == 8000
