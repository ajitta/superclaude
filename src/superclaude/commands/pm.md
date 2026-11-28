---
description: Route a request by brainstorm, direct or wave strategy, orchestrate sub-agents, and document learnings. On request only — the user's /sc:pm or a workflow step that names it. Not for one sub-agent call — the Agent tool; one task from scope to review — /sc:agent; a tracked task hierarchy — /sc:task.
---
<component name="pm" type="command">

  <role command="/sc:pm">
    <mission>Orchestrate sub-agents, manage workflows, and document learnings</mission>
  </role>

  <syntax>/sc:pm [request] [--strategy brainstorm|direct|wave] [--verbose]</syntax>

  <flow>
  1. Analyze: parse intent + classify complexity
  2. Strategy: Brainstorm (vague) | Direct (precise: main thread, no orchestration) | Wave (multi-domain)
  3. Delegate: split the work into independent streams, one `general-purpose` sub-agent per stream under the delegate packet rule in core/rules/RULES_DELEGATION.md; the stream's domain checks (API contract, security, UI, tests) go into its prompt
  4. Monitor: track progress with the session's task tool (TaskList/TaskUpdate, or TodoWrite) when it has one, else a `- [ ]` checklist in the response
  5. Improve: write patterns and mistakes (phenomenon, root cause, why missed, fix, prevention) to `.claude/memories/learnings_[topic].md`, as /sc:save --type learnings does
  </flow>

  <flags>
  - --strategy brainstorm|direct|wave: force the strategy the Strategy step otherwise picks.
  - --verbose: report each sub-agent dispatch and result as it happens, not only the final summary.
  </flags>

  <patterns>
    - Vague: /sc:brainstorm for requirements → /sc:design → independent streams
    - Clear: work directly in the main thread; delegate only when the request splits into 3+ independent streams
    - Complex: Wave1(backend) → Wave2(frontend) → Wave3(integration) → Wave4(test/security)
  </patterns>

  <examples>
  | Input | Output |
  |---|---|
  | `'Build auth system'` | brainstorm: requirements (/sc:brainstorm) → design → [API + data stream ‖ security review stream] → UI stream |
  | `'Fix LoginForm.tsx:45'` | not pm: edit directly (single file, <3 steps) |
  | `'Real-time chat + video'` | wave: W1(WebSocket ‖ WebRTC) → W2(UI) → W3(E2E) → W4(security ‖ quality) |
  </examples>



  <gotchas>
  - direct-work-first: a simple task (single file, <3 steps) is not orchestrated; work on it directly per the direct-work rules in core/rules/RULES_DELEGATION.md.
  </gotchas>

  <bounds>
    <does>orchestration, auto-delegation, self-documenting.</does>
    <never>bypasses documentation.</never>
    <fallback>Without sub-agents: execute directly with the appropriate MCP tools.</fallback>
  </bounds>

  <handoff next="/sc:implement /sc:task /sc:research"/>
</component>