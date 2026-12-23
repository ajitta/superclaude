# superclaude Content Framework Architecture

Single source of truth for the superclaude content framework taxonomy, delivery pipelines, and directory roles.

## Framework Taxonomy

```
Content Type    Role                Analogy         Delivery
─────────────   ──────────────────  ─────────────   ──────────────────────────
core/           Framework DNA       Constitution    Always loaded (CLAUDE_SC.md)
modes/          Mindset overlay     Mood/Posture    On-demand (context_loader)
agents/         Isolated worker     Contractor      CC-native delegation
output-styles/  Response voice      House style     CC-native, user-selected (/config)
commands/       Workflow entry      Menu item       CC-native /sc:*
skills/         Authoring aid       Style guide     CC-native, user- or model-invoked (/sc-author, /sc-prompt)
mcp/            Tool docs+config    Tool manual     context_loader + install_mcp
scripts/        Hook infra          Plumbing        hooks.json → settings.json
```

## Enforcement Boundary

Only three hooks are mechanically enforced — `file_size_guard.py` (blocks Read on files ≥30KB), `destructive_guard.py` (two tiers: hard-blocks irreversible commands like `rm -rf /`, `find / -delete` and a force-push to or deletion of main, judged per simple command after shell tokenizing, so a quoted mention given to a printing command or git passes, while an argument or heredoc another program may run (`ssh host '…'`, `sh -c`) is judged, so prose such as `--body 'rm -rf /'` is blocked; `permissionDecision: "ask"` on a force-push or remote branch deletion that names no branch and on reversible-but-risky `git reset --hard` / `clean -f` / `branch -D`, which prompts interactively and denies headless), and `loop_guard.py` (circuit breaker on repeated identical failures). These act at the Claude Code hook layer regardless of what the model decides. Everything else in this framework — core rules, modes, agents, commands — is model-followed prose: it shapes behavior through context, and compliance depends on the model honoring it. When a guarantee matters, it must live in a hook, not a rule.

## Directory Roles

### core/ — WHO WE ARE

Always-applied principles and rules that define superclaude's identity. Loaded via `CLAUDE_SC.md` `@import` at session start.

**Sub-roles:**
- **Always-loaded** — FLAGS.md, PRINCIPLES.md, RULES.md (imported by CLAUDE_SC.md, present in every session). RULES.md is the kernel (Phase 2-1 core-lite split, measurement-gated by the evals/ matrix of its day): the rule classes in its `<kernel_rules>`, those whose loss is most expensive, with the budget pinned by `tests/unit/test_context_loader.py` `TestCoreLiteSplit`, plus a map of the on-demand modules. The latest class, purpose_before_action, was added 2026-10-17 after the sc-full vs sc-candidate pilot (`docs/features/reframing-anchoring/06-pilot.md`).
- **On-demand rule modules** — core/rules/RULES_{QUALITY,DELEGATION,DOCS,INTERACTION}.md — full R01–R21 detail, verification ladder, delegation matrix, doc conventions, selection protocol. Injected as full .md by context_loader on matching context (implement/review, delegation, doc-producing, /sc: commands); readable explicitly when no trigger fired.
- **On-demand reference** — BUSINESS_SYMBOLS.md (loaded by context_loader on business-symbol/example keywords or `/sc:business-panel --structured` — not by `--business-panel`, which loads only MODE_Business_Panel.md)

**Contract:** Files in core/ define framework-wide behavior. Always-loaded files must be concise — they consume context in every session.

### modes/ — HOW TO THINK

Situational cognitive overlays that modify Claude's thinking, communication, priorities, and behaviors. Activated on-demand via context_loader.py flag/keyword detection.

**Structure:** Each mode follows the 4-axis pattern:
- `<thinking>` — cognitive posture and reasoning approach
- `<communication>` — expression style and framing
- `<priorities>` — what to optimize for (trade-off guidance)
- `<behaviors>` — concrete action patterns

**Supporting files:** RESEARCH_CONFIG.md (type="config") provides operational parameters for the research mode — planning strategies, depth profiles, source-count gates, credibility tiers, replan triggers, tool routing. It is not a mode itself and is **not** auto-injected by `context_loader.py`; it ships with modes/ as reference material accessed via cross-refs from `commands/research.md` and the research mode body.

**Contract:** Modes shape mindset, not process. They do not contain step-by-step procedures (→ commands), API references (→ mcp), or tool routing matrices (→ core/FLAGS).

### agents/ — WHO DOES ISOLATED WORK

Subagents for jobs that need their own context window (high-volume reading), tools restricted to the job, or a reviewer that has not seen the author's reasoning. Managed by Claude Code's native agent delegation system — selected by the `description` frontmatter field or invoked by name. Domain knowledge the model already has is not an agent; it lives in commands and rules (docs/features/agent-roster-audit/).

**Contract:** Each agent is a self-contained definition with frontmatter (name, trigger, tool limits) and XML body (job + output shape). Agents receive tasks from commands or the main session and return one structured summary.

### output-styles/ — HOW EVERY RESPONSE READS

Claude Code output styles: Markdown with YAML frontmatter that replaces the tone and format instructions in Claude Code's system prompt for every response. Installed to `<scope>/output-styles/`, the directory Claude Code scans natively; the user selects one via `/config` → **Output style**, which writes `outputStyle` to `.claude/settings.local.json`. Nothing in superclaude loads or injects them.

**Contract:** Plain Markdown prose, not the `<component>` pattern. `keep-coding-instructions: true` always, so Claude Code's own software-engineering instructions survive. Language-neutral: the style ships to every user, so it names patterns, never one language's phrases. A style shapes voice for every turn; a mode shapes mindset for a task.

### commands/ — WHAT TO INVOKE

User-facing workflow entry points accessible as `/sc:*` slash commands. Managed by Claude Code's native command system — installed to `~/.claude/commands/sc/`.

**Contract:** Commands define what to do, not how to think. They dispatch agents or `general-purpose` delegates, activate modes, and orchestrate tool usage. Each command has syntax, flow steps, and handoff chains.

### skills/ — WRITE INSTRUCTION DOCS

Claude Code skills, one directory each: `SKILL.md` plus the reference files it links. Installed to `<scope>/skills/<name>/`, the directory Claude Code scans natively and shares with the user's own skills, so install, uninstall and drift touch only the directory names superclaude ships. `sc-author` is user-invoked (`disable-model-invocation: true`) and runs the `superclaude author-check` validator.

**Contract:** References are written for the projects superclaude is installed into, from Anthropic's published guidance listed in each file's `sources` — not from `.claude/rules/`, which is this repository's own convention. Rules: `.claude/rules/skill-authoring.md`.

### mcp/ — TOOL REFERENCE

Documentation and configuration for MCP (Model Context Protocol) servers. Server docs are loaded on-demand by context_loader.py; server configs are installed by `install_mcp.py`.

**Contract:** MCP docs describe external tool capabilities and coordination patterns. They do not define behavior (→ modes) or workflows (→ commands).

### scripts/ — INFRASTRUCTURE

Python and shell scripts that power superclaude's hook system, context loading, and session management. Every `hooks.json` command is `superclaude hook <name>` (registry: `cli/hook_dispatch.py`, dispatched in `cli/entry.py` ahead of the click app), so Claude Code's hook runtime runs the copy inside the installed package — nothing is copied into the install tree and no command carries an interpreter or a path.

**Contract:** Scripts are infrastructure plumbing — they should be invisible to the user. They handle context injection, session initialization, and formatting hooks.

**Sub-package:** `scripts/auto_improve/` — overnight autonomous code improvement loop powering `/sc:auto-improve` (coordinator, eval_runner, mutator, worktree isolation, results reporter). Distinct from per-event hook scripts; runs as the `superclaude auto-improve` CLI subcommand (`uv run python -m superclaude.scripts.auto_improve` in a dev checkout).

**Runtime state:** every path a script writes at runtime resolves through `superclaude.utils` — never `os.getcwd()`, `Path.cwd()`, or a CWD-relative literal, since hook CWD is not guaranteed to be the project root. Two classes:

| Class | Resolver | Examples | On uninstall |
|---|---|---|---|
| Ephemeral machine state | `hook_state_dir()` → `<claude_base>/.superclaude_hooks/` | context dedup cache, MCP fallback log, loop_guard counters | removed wholesale |
| Durable project data | `project_root() / ".claude"` | `insights.jsonl`, `insights.pending.jsonl` | preserved |

State that is not session-keyed adds `project_key()` to its filename, because a user-scope install shares one `hook_state_dir()` across every project.

### Python Infrastructure (not content types)

The following directories support the content framework but are not content types themselves: `cli/` (Click-based CLI and installation logic; `hook_dispatch.py` is the hook registry), `hooks/` (`hooks.json` and the MCP fallback helper), and `utils/` (path resolvers and hook-state helpers). Their contracts live in the module docstrings and `.claude/rules/gotchas/hooks.md`; the developer loop (uv, tests, make targets) is in the project `AGENTS.md`.

## Content Delivery Pipeline

```
Session Start
  │
  ▼
1. CLAUDE_SC.md → core/ (FLAGS, PRINCIPLES, RULES)          ← always loaded
  │
  ▼
2. User prompt submitted
  │
  ▼
3. context_loader.py → modes/ + mcp/ + core/rules/           ← on-demand by flag/keyword
  │                    (TRIGGER_MAP matching, session dedup,
  │                     12K token budget, hybrid injection)
  ▼
4. User invokes → commands/                                   ← /sc:* slash commands
  │
  ▼
5. CC delegation → agents/                                    ← task-based agent selection
                   (description triggers, model routing,
                    permissionMode enforcement)
```

### Three Delivery Mechanisms

| Mechanism | Content Types | Trigger | Budget |
|-----------|--------------|---------|--------|
| **Always loaded** | core/ (FLAGS, PRINCIPLES, RULES kernel) | Session start | ~140 lines via @import |
| **On-demand** | modes/, mcp/, core/rules/, core/BUSINESS_SYMBOLS | Flag/keyword in prompt | 12K token budget (`DEFAULT_CONTEXT_MAX_TOKENS`, context_loader) |
| **CC-native** | agents/, commands/, output-styles/, skills/ | Auto-delegation, /sc:*, selected style, /sc-author, /sc-prompt | Managed by Claude Code runtime |

## Naming Trinity

The same domain often has content in three directories serving different roles:

```
Domain: "Research"
  ├── modes/MODE_DeepResearch.md      → HOW TO THINK about research (mindset)
  ├── agents/deep-researcher.md        → who runs the research, in its own context (agent)
  └── commands/research.md            → WHAT TO DO for a research task (workflow)

Domain: "Business"
  ├── modes/MODE_Business_Panel.md    → HOW TO THINK about business analysis (mindset)
  ├── agents/business-panel-experts.md → who runs the panel, in its own context (agent)
  └── commands/business-panel.md      → WHAT TO DO for business analysis (workflow)
```

These are not redundant — each serves a distinct purpose in the framework.

## Authoring Rules

Each content type has a dedicated authoring guide:

| Content Type | Authoring Rules | Structural Test |
|-------------|----------------|-----------------|
| agents/ | `.claude/rules/agent-authoring.md` | `tests/unit/test_agent_structure.py` |
| commands/ | `.claude/rules/command-authoring.md` | `tests/unit/test_command_structure.py` |
| output-styles/ | `.claude/rules/output-style-authoring.md` | `tests/unit/test_output_style_structure.py` |
| modes/ | `.claude/rules/mode-authoring.md` | `tests/unit/test_mode_structure.py` |
| core/ | `.claude/rules/xml-prose-format.md` (framework maintainers only) | `tests/unit/test_cross_references.py` (rule citations, kernel pointers), `tests/unit/test_context_loader.py` (`TestCoreLiteSplit`) |
| mcp/ | `.claude/rules/mcp-authoring.md` | `tests/unit/test_content_structure.py` |
| skills/ | `.claude/rules/skill-authoring.md` | `tests/unit/test_sc_author_skill.py` |
| scripts/ | Standard Python/shell conventions | `tests/unit/` (per-script) |

Cross-cutting body-format rule: `.claude/rules/xml-prose-format.md` governs XML body prose style for all component bodies under `src/superclaude/` (agents/commands/modes/mcp/core). Authoring meta-docs themselves are exempt — they may use plain Markdown.

## XML Component Pattern

All content types use the unified `<component>` XML pattern:

```xml
<component name="{name}" type="{agent|command|mode|mcp|core}">
  <role>
    <mission>Single-sentence purpose</mission>
  </role>
  <!-- Type-specific sections -->
  <bounds>
    <does>...</does>
    <never>...</never>
    <fallback>...</fallback>
  </bounds>
  <handoff next="/sc:..."/>
</component>
```

Type-specific required sections:

| Type | Required Sections |
|------|-------------------|
| agent | role, mission, mindset, focus, actions, outputs, tool_guidance, bounds |
| command | role, mission, syntax, flow, bounds, handoff |
| mode | role, mission, thinking, communication, priorities, behaviors, bounds, handoff |
| mcp | role, mission, bounds, handoff |
