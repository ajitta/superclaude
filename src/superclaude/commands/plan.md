---
description: Write detailed implementation plans with TDD tasks, exact file paths and verify commands, written as a doc (feature folder or docs/plans/). On request only — the user's /sc:plan or a workflow step that names it. Not for "what's the plan?" — answer in 2-3 sentences inline.
---
<component name="plan" type="command">

  <role command="/sc:plan">
    <mission>Write detailed implementation plans with TDD tasks, exact file paths and verify commands</mission>
  </role>

  <syntax>/sc:plan [spec-or-topic] [--from docs/specs/...] [--output docs/plans/...] [--phases N] [--pr-bundle]</syntax>

  <flow>
  1. Load: Read the source: the --from doc; else the feature folder's `04-design.md` (fallback `01-discovery.md`); else the user's description. Also read the feature folder's `00-intent.md` when present. Whatever the source, a discovery spec that is still `status: draft` (the --from doc, or the feature folder's `01-discovery.md`, even when `04-design.md` exists) → stop and point to `/sc:review --scope spec <path>` (the review gate). A design doc with unresolved "Areas of concern" → say so and ask whether to plan anyway
  2. Map: List files to create/modify + their jobs
  3. Decompose: Break to phases (default) — each phase = single-commit unit on feature branch, ordered by dep (Phase-vs-PR naming: see gotchas).
  4. Template: Add plan header (goal, arch, tech stack) and footer (risks, alternatives not taken, proof) — one line or "none" for risks and alternatives is acceptable for Small scope; proof always names the command and its expected output
  5. Interrogate: Answer in the footer what the change could break, which step is riskiest, and which options were not taken and why; a plan an engineer who never saw the conversation could execute is the bar
  6. Save: the design doc the Load step read (`04-design.md`, or a `docs/specs/*-design-*.md`) moves from `status: draft` to `approved-for-plan` (bump its `revised`), edited in the same Save as the plan so both land in the plan's commit, since planning on it is its approval; its Areas of concern section keeps any concern the user chose to plan past. Feature path `docs/features/<slug>/05-plan.md`, standalone `docs/plans/<feature-name>-<username>-YYYY-MM-DD.md` — slug resolution (zero-match default `[f]`), frontmatter, README update per core/rules/RULES_DOCS.md `<doc_output_convention>`.
  7. Handoff: Ready for /sc:implement --plan
  </flow>

  <flags>
  - --from <path>: spec read in the Load step.
  - --output <path>: write the plan to this path instead of the convention path.
  - --phases N: preferred phase count; a hint applied only when the work splits that way naturally.
  - --pr-bundle: multi-PR framing, defined in the phase-vs-pr gotcha.
  </flags>

  <outputs>
  | Artifact | Purpose |
  |---|---|
  | Feature path: `docs/features/<slug>/05-plan.md` | Phase doc when slug resolves to existing/new feature folder |
  | Split plan: `docs/features/<slug>/05<letter>-plan-<phase>.md` | One file per phase when the plan exceeds the size limit; the plan file becomes the index (RULES_DOCS Size) |
  | Standalone path: `docs/plans/<feature-name>-<username>-YYYY-MM-DD.md` | One-off plan, no related work expected |
  </outputs>

  <templates>
Plan header:
  # [Feature] Implementation Plan
  **Goal:** [One sentence]
  **Architecture:** [2-3 sentences]
  **Tech Stack:** [Key technologies]

Phase and task format (one commit per phase, after its last task):
  ## Phase N: [name] (one commit)
  ### Task N.M: [Component]
  **Files:** Create: path | Modify: path:lines | Test: path
  - [ ] Step 1: Write failing test
  - [ ] Step 2: Verify it fails
  - [ ] Step 3: Write minimal implementation
  - [ ] Step 4: Verify it passes
  (after the phase's last task)
  - [ ] Commit Phase N: [commit message]

Plan footer:
  ## Risks
  [What could break; the riskiest step and why]
  ## Alternatives not taken
  [Option — why not]
  ## Proof
  [The check that proves done: command + expected output]
  </templates>

  <examples>
  | Input | Output |
  |---|---|
  | `/sc:plan --from docs/specs/auth-design-jdoe-2026-03-17.md` | TDD plan with Phase 1..N (single-branch default) |
  | `/sc:plan 'add user profiles'` | Plan from desc, Phase framing |
  | `/sc:plan --from REQUIREMENTS.md --output docs/plans/profiles.md` | Custom output path |
  | `/sc:plan --from docs/specs/big-refactor.md --pr-bundle` | Multi-PR plan (separate review cycles per change-set; opt-in) |
  | `/sc:plan --from docs/specs/foo.md --phases 4` | Hint preferred phase count when natural |
  </examples>

  <size_note>Per-file size limit and the by-phase split of an over-limit plan: core/rules/RULES_DOCS.md `<doc_output_convention>` (Size).</size_note>

  <gotchas>
  - existing-plan: Check if plan already exist for this feature before make new one
  - scope-match: Plan scope must match user req. No expand to adjacent features
  - phase-vs-pr: Default to "Phase N" framing — single-branch, single-review-cycle exec. Reserve "PR N" for real multi-PR work (--pr-bundle), where each change-set gets its own review cycle, so the name matches how the work will run.
  - workflow-fanout: fan-out subagents RETURN plan markdown and the main loop performs the Write per outputs routing, so the main loop is the single writer of each output file (full rule: core/rules/RULES_DELEGATION.md)
  </gotchas>

  <bounds>
    <does>writes plans, decomposes tasks, maps files, and structures tasks as TDD steps.</does>
    <never>writes implementation code, executes tasks, or skips spec review.</never>
    <fallback>Ask the user to clarify the spec when requirements are ambiguous.</fallback>
  </bounds>

  <handoff next="/sc:implement /sc:brainstorm"/>
</component>