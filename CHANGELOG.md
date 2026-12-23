# Changelog

User-visible changes to this fork of SuperClaude: behavior, commands, flags, CLI subcommands, hooks, make targets, dependencies, and what an upgrade asks of you. Internal refactors and tests are in the commit log.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html), and `pyproject.toml` is the version source. Releases from 4.20.1 on are tagged `vX.Y.Z` (4.19.0 and 4.20.0 predate tagging), and the `stable` branch points at the latest one.

Releases before 4.19.0 are not listed. Their history is the git log; the upstream-era changelog, last entry 4.2.1, is `CHANGELOG.md` at commit `6b0ac5c3^`.

## [Unreleased]

### Fixed

- Local installs in several directories of one repository (the top level and `pkg/`, say) all stay out of git: `.git/info/exclude` holds one superclaude block per install directory. Before, each install replaced the block of the last one, so git saw the earlier install's files as untracked, and uninstalling one removed the block of the other. Linked worktrees still share the block of the same directory. A line you added inside a block now stays when the block is replaced or removed, unless it starts with that block's own `.claude/` or `CLAUDE.local.md` path; keep such a line outside the block.
- The Bash guard (`destructive_guard`) blocks three forms it let through: deleting `main` or `master` on the remote (`git push origin :main`, `--delete`, `-d`); a `find` on `/` or the home directory that reaches `-delete` or `-exec rm` with no test narrowing it (`find / -delete`; `find ~ -name .DS_Store -delete` and `find ~ ! -size -100M -delete` still pass); and commands written with bash's `$'...'` or `$"..."` quotes. Deleting a remote branch named only by a shell value (`git push origin --delete $BRANCH`) asks first; a headless session denies it. The guard also judges the commands before a line with a broken quote, which bash runs.
- `superclaude uninstall` counts and marks as removed only what it removed. Settings hooks, the CLAUDE file import and the git exclude block counted as removed when there was nothing to remove, so a second uninstall reported up to 3 removed and asked for a restart. A superclaude block in a `.gitignore` that is not UTF-8 or is read-only is named for you to remove by hand and counts as skipped.
- Upgrade: if you have local installs in more than one directory of a repository, run `superclaude install --force --scope local` in each one whose files git shows as untracked.

## [4.35.1] - 2026-12-23

### Changed

- CI also runs the test suite on Python 3.15, the newest CPython release, next to 3.10 and 3.13; the package classifiers list 3.14 and 3.15.

### Fixed

- The Read guard (`file_size_guard`) and the prompt hook (`context_loader`) stay silent on a malformed hook payload: a `tool_input` that is not an object, a `file_path` or `prompt` that is not a string. Both used to exit 1 with a traceback. Every hook also treats JSON nested deeper than Python's parser recurses as input that is not JSON, instead of ending with a `RecursionError` traceback.
- `superclaude insight list`, `stats`, `query`, `review` and `pending-count`, and the SessionStart pending-insight count, read an `insights.jsonl` or `insights.pending.jsonl` that holds a byte that is not UTF-8 (an editor saving another encoding, a torn write): the byte reads as U+FFFD, and a line that is not a JSON object is skipped. Each used to exit 1 with a `UnicodeDecodeError` traceback, at every session start for the hook.
- A hook state file that cannot be decoded or parsed reads as empty instead of ending the hook with a traceback: the PR-status cache (`session_init`, at every session start on a feature branch), the harvest ledger and session baseline (`insight_writer`), and the circuit breaker's state (`loop_guard`), which now replaces such a file; before, the breaker stayed off until the file aged out.

## [4.35.0] - 2026-11-29

### Changed

- `install`, `update` and `uninstall` keep files in `commands/sc/` that SuperClaude never shipped and list them; they remove only command files a release shipped there (retired ones such as `spawn.md` included). `verify-drift` lists such files apart from drift, and a `commands/sc/` holding only your files is not an install.
- Upgrade: run `superclaude update --scope <scope>` for each scope you installed at; `update` refuses a scope with no install and names the installs it found. `update` registers the circuit breaker on `PostToolUseFailure` and refreshes the changed commands and rules; until then the breaker is not registered there and, as before, never sees a failed call. Your own files in `commands/sc/` are kept.

### Removed

- The root `install.sh`. It failed on a fresh clone (it ran `uv pip install -e` with no virtual environment). Install as the README's Quick Installation describes (`uv tool install`, then `superclaude install`), or follow its Clone install for a working copy.

### Fixed

- `superclaude install --scope local` (or `project`) in a subdirectory of a git repository writes its exclude block into the repository's `.git/info/exclude`, with patterns under the subdirectory's path (`pkg/.claude/...`). It used to print "Not a git repository (skipping exclude setup)" and succeed, so git saw every installed file as untracked, and `superclaude doctor` called the install healthy; doctor now fails when the block is missing. Outside any repository the message reads "No enclosing git repository".
- `superclaude uninstall` refuses a scope that does not match the install in `./.claude`, as `update` does, and names the command for the install it found; `--dry-run` refuses too. `uninstall --scope local` over a project install deleted its content, left its `settings.json` hooks and `CLAUDE.md` import behind, and reported "0 failed".
- `superclaude install`, `update` and `uninstall` refuse a settings file whose `hooks` value has the wrong shape or value types (`null` or an array instead of an object, an event whose value is not an array, an entry or inner hook that is not an object, a `command`, `matcher` or `_comment` that is not a string, a `type` or `timeout` that is an array or object) before they write or delete anything, and name the bad key (`hooks.Stop[0]`); `doctor` reports the same reason. Install used to copy its content and then stop on an `AttributeError` or `TypeError` traceback, and uninstall deleted the content first, then failed or left the hooks in place. A valid settings entry that runs one command twice, once with a `timeout` and once without, no longer stops install with a `TypeError`.
- Hooks read and write UTF-8 on a console whose code page is not UTF-8 (cp949 on Korean Windows, cp1252 on Western Windows), whether run as `superclaude hook <name>` or as `python <script>.py`. Python encodes pipes there with the ANSI code page, so a Korean prompt failed to decode and got no context injected, and a prompt that injected a mode file or an MCP fallback hint exited 1 with a `UnicodeEncodeError` traceback.
- The prompt hook (`context_loader`) injects context when its session cache cannot be read or written (a directory in its place, bytes that are not UTF-8, a state directory that is a file) or when the MCP fallback ledger is not a JSON object; it skips that prompt's dedup instead. It used to exit 1 with a traceback and inject nothing. The `/clear` and `/compact` hook (`context_reset`) leaves a ledger that is not UTF-8 alone instead of exiting 1.
- The circuit breaker (`loop_guard`) is registered on `PostToolUseFailure` (matcher `Edit|Write|Bash`) by `install` and `update`, and counts every event there as a failure. Claude Code reports a failed tool call on that event, not on `PostToolUse`, so the breaker never saw a failure and could never block a repeated one.
- Each hook's own subprocess timeouts end at least two seconds before its `hooks.json` timeout (`prettier_hook` 25 s; `session_init` git 2 s + `gh` 5 s; `insight_writer` git status 3 s, run once in its Stop check), so Claude Code no longer kills a hook before the hook's own timeout fires. A `gh pr view` that times out is cached like a branch with no PR, so a hung `gh` no longer slows every session start.
- The stale-memory warning (`memory_staleness`) reaches Claude and the user: it is printed as SessionStart JSON (`hookSpecificOutput.additionalContext` and `systemMessage`) instead of to stderr, which nobody sees from a hook that exits 0.
- `destructive_guard` judges each command of a Bash line (quotes, `;`/`&&`/`|`/newlines, launchers, `sh -c`), and also text another program runs (`ssh host '…'`, `su -c`, `python3 -c`, `git rebase --exec`, a heredoc or here-string fed to `bash`, `python3 -` or `ssh`, an `rm` or `git` command after a launcher it does not know, such as `uv run` or `docker exec c`): it blocks recursive forced `rm` of `/`, `/*`, `~`, `$HOME` or `${HOME:?}` and any `--no-preserve-root`, blocks a force push only when its destination is `main` or `master` (`+main` and `heads/main` included), and asks on a force push with no branch or one only the shell knows (`$BRANCH`). Quoted mentions given to printing commands and git pass (`echo 'rm -rf /'`, `git commit -m '…'`); an argument or heredoc another program may run is judged, so prose such as `--body 'rm -rf /'` is blocked. A malformed `tool_input` no longer ends it with a traceback.
- The test hook (`test_runner_hook`) runs only for a file under the project root, looks up its runner (`Makefile`, `package.json`, `pyproject.toml`) only inside the project, and runs one suite per project at a time. An edit outside the project, or a runner file in a directory above it, used to run that other tree's `make test` or `npm test`, and every edit started another suite beside the running ones; an edit made during a run now reports "Tests not run ... already running". A lock left by a run Claude Code killed is taken over after the hook's 120 s timeout.
- `prettier_hook` formats only files under the project root, and on Windows skips a file whose path holds `&`, `|`, `^`, `%`, `"`, `<`, `>` or `!` when prettier is a `.cmd` or `.bat` shim: cmd.exe re-parses that command line, so a file named `a&calc&.ts` could run another program. On its timeout it kills prettier's whole process tree; on Windows the node process the `.cmd` shim starts used to keep running.
- The auto-improve mutator and the parallel A/B runner kill `claude -p`'s whole process tree on timeout, and the A/B runner also when a run is cancelled. Only `claude` itself was killed before (a cancelled A/B run killed nothing), so its tool and MCP server processes kept running, and on Windows the mutator waited for them after its timeout.
- Commands no longer depend on Claude Code's task tools, which Claude Code provides by default only on some models (`TaskCreate`/`TaskUpdate`/`TaskList` on Opus 4.7, Sonnet 4.6, Haiku 4.5 and earlier; `TodoWrite` only when re-enabled). `/sc:task`, `/sc:pm`, `/sc:roadmap`, the docs rule for task state and the `--task-manage` retirement notice use the session's task tool when it has one and a `- [ ]` checklist otherwise.
- `/sc:design`, `/sc:plan`, `/sc:implement` and the delegation rules no longer say a fan-out subagent's file writes are discarded; Claude Code's workflow agents can write files. Subagents return their output and the main loop writes it, as the single writer of each output file.
- `/sc:roadmap`'s example for a missing PRD runs `/sc:review --scope spec` before `/sc:design` and `/sc:roadmap`, as its own draft-spec gate requires, and drops the needless "save to file" step.
- `/sc:intent --through` follows `/sc:review`'s Spec gate for spec review findings: it fixes the Critical and Important ones in one fix round and sets the spec `approved-for-plan` when no Critical finding remains, stops when one does, and lists open Important findings among the steps left to you. Before, the gate waited for a user who is not there.
- `make release` passes the HEAD it releases to `make ci` (`make ci SHA=<commit>`; without `SHA`, `ci` still checks origin/master), and after `ci` it fetches origin/master again and stops when master moved. `ci` used to read origin/master afresh, so a push during the release could get the new commit's Tests run counted for a release of the old one. `make ci` with a `SHA` that is not origin/master and has no green run refuses to dispatch, since a dispatch tests master HEAD.
- The dev extras pin ruff and mypy to a minor (`ruff>=0.17,<0.18`, `mypy>=2.4,<2.5`), so `uv pip install -e ".[dev]"` and CI install the same formatter, linter and type checker the repository is checked with.
- `make uninstall-legacy` (`scripts/uninstall_legacy.sh`) removes every legacy item it finds and cleans `enabledPlugins` in `settings.json`; it used to exit right after removing the first item, leaving the rest and the settings entry behind. It now reads `CLAUDE_CONFIG_DIR` (default `~/.claude`), and when an item's backup fails it keeps that item, prints a warning and exits 1 instead of deleting it unbacked.
- For contributors: `evals/run_eval.py` grades `git_diff_max_files`, `git_diff_includes` and `git_diff_excludes` per file: a new directory counts each file in it (it counted as one entry), and a rename counts by its new name. When `git status` fails in the workspace those checks fail with the git error instead of seeing no changes, so a `value: 0` scope gate no longer passes on a broken workspace.

## [4.34.4] - 2026-11-08

### Removed

- The `socratic` plugin and the whole `portable-skills/` folder: the skills `socratic-brainstorm` and `socratic-elenchus`, the generated plugin and the upload zip `socratic.zip`. The Pages site's Plugin section is gone. The framework (the `superclaude` CLI and the content it installs) is unchanged. The last version stays at tag `v4.34.3`.
- Upgrade: `.claude-plugin/marketplace.json` stays as the `ajitta-socratic` marketplace with no plugins. On a machine that installed `socratic@ajitta-socratic` (or the earlier `socratic-brainstorm` and `socratic-elenchus`), run `/plugin marketplace remove ajitta-socratic`, which uninstalls the plugin and drops the marketplace. After `/plugin marketplace update ajitta-socratic` instead, Claude Code uninstalls the plugin at the next session start and lists it under Flagged in `/plugin`. A marketplace added this way does not update on its own, so without one of the two the plugin stays installed. A plugin uploaded on claude.ai (Customize › Plugins) and skill folders copied into `~/.claude/skills/` or `~/.agents/skills/` are yours to delete.

## [4.34.3] - 2026-10-23

### Changed

- `/sc:roadmap` now applies the same review gate as `/sc:plan`. A discovery spec still in `status: draft` stops it, also when you give it the feature's `04-design.md` and the draft discovery spec sits beside it; before, only the file you passed was checked. A design doc no longer stops it for being `draft`: the roadmap builds on it and moves it to `approved-for-plan` in the same save, as `/sc:plan` does, and a design with unresolved Areas of concern gets the same question `/sc:plan` asks. Before, a draft design sent you to `/sc:review --scope spec`, a review meant for discovery specs.
- A roadmap written by `/sc:roadmap` now ends with a `## Proof` footer: the command that proves the workflow done and its expected output, as in a `/sc:plan` plan. `/sc:implement --plan` runs it after the last box and records the `Result:` line that `/sc:reflect` checks before the plan can be marked `complete`.
- `/sc:roadmap` now hands off to `/sc:implement` only; `/sc:task` does not read the roadmap document. `/sc:review` also suggests `/sc:design`, the step after a spec review in the Large chain.
- A second plan in a feature folder (`05a-plan-….md`, such as a roadmap written beside an existing plan) now goes through `/sc:reflect` and Plan-Close like `05-plan.md`. A split plan's phase files still belong to their index.
- The first checked box no longer moves a README that is already `complete` back to `implementing`.
- Upgrade: a roadmap written before this version has no `## Proof` footer. Add one (the command that proves the workflow done and its expected output) before `/sc:implement --plan` finishes it, or close it with `/sc:reflect` as before. Plans already `complete` stay as they are.
- For contributors: new canary probes `roadmap-draft-spec-gate`, `roadmap-design-discovery-draft`, `roadmap-design-draft` (which also requires the Proof footer) and `reflect-plan-close-no-record`.

### Fixed

- `superclaude insight`, which `/sc:insight` calls, no longer stops with an `AttributeError` when `PYTHONOPTIMIZE=2` is set or Python runs with `-OO`; it read its description from the module docstring, which that setting removes. The insight hooks were not affected. Under that setting, `superclaude <command> --help` still shows no command description, because Click takes it from the same kind of docstring. For contributors: `evals/run_eval.py` had the same crash, and the full test suite now passes under `PYTHONOPTIMIZE=2`.
- For contributors: `evals/run_eval.py` (and so `make canary-*`) given a `--runs-dir` that already holds a workspace for the same arm and task now stops at once with an error naming it, before building anything; before, it ended in a `FileExistsError` traceback. A saved run is never overwritten.

## [4.34.2] - 2026-10-22

### Changed

- `/sc:save` names each session record by date, machine and branch: `session_<date>_<host>_<branch>.md`, where `<host>` is your `hostname` in lowercase with other characters turned into `-`. Two computers saving on the same branch on the same day now write separate files instead of both updating one, which got the second push rejected and the pull into a merge conflict. `/sc:load` reads every machine's record of the newest date on the current branch and says which machine wrote each. Existing records keep their names and are still read. The hostname ends up in the filename, so it is committed with `.claude/memories/`.
- `/sc:load` and `/sc:save` first check whether the branch is behind its upstream (`git fetch`) and ask before `git pull --ff-only`. As its last step, `/sc:save` offers to commit only the memory files it wrote (anything else you had staged stays out) and, when the branch is not behind its upstream and every unpushed change is a memory file, to push them. On a detached HEAD or during a merge, cherry-pick or revert it offers no commit; a branch that has diverged gets `git pull --rebase` named, not run. Nothing is pulled, committed or pushed without your yes. With no upstream, no network or an HTTPS remote that would ask for a password, the check is one line and the command goes on. An SSH remote that asks for a key passphrase (no agent) or to confirm an unknown host key can still make the check wait until the shell times out.
- Work run from a plan document (a feature folder's `05-plan.md` or a `docs/plans/` plan) is done only after `/sc:reflect`, not when its Proof or tests pass. `/sc:implement` records the Proof in a `Result:` line and leaves the plan (and the feature README) `implementing`. `/sc:test` says the work still needs `/sc:reflect`. `/sc:reflect`'s new Plan-Close step proposes marking the plan and the feature `complete` once every box is checked, the `Result:` line is green (or accepted by you) and no code commit follows it, and every Critical or Important review finding is fixed or accepted by you, with no fix waiting for another review round, and writes it only on your yes; when code changed after the `Result:` line it sends you to `/sc:implement --plan` to re-run the Proof first. A fix to a Critical or Important review finding gets another `/sc:review` round, until a round finds none, or you accept them or waive the re-review; `/sc:reflect` does not replace that round. A `complete` plan goes back to `implementing` on a red Proof re-run or a new Critical or Important finding (the README phase stays). `/sc:intent --through` keeps its single fix round and leaves the re-review and marking the plan complete to you, listed in its final report. The README's bug and refactor chains now end with `/sc:reflect` too.
- Upgrade: plans already `complete` stay as they are. A plan in progress stays `implementing` after its Proof passes; to close it, run `/sc:reflect` and answer yes to its proposal, or set `status: complete` and the README `phase: complete` yourself.
- For contributors: new canary probes `test-reflect-gate`, `test-reflect-gate-complete`, `implement-proof-green`, `reflect-plan-close` and `reflect-plan-close-review-due`; `implement-proof-fail` also reads the `Result:` line, and the `intent-through-*` probes fail when the branch marks the plan complete or `/sc:review` runs more than twice. What each checks, and its limits, are in the `evals/tasks.yaml` comments.

### Fixed

- Shell-command timeouts now stop the whole command. The test run after an edit (`test_runner_hook`) and `/sc:auto-improve`'s eval and smoke commands killed only the shell when time ran out: on Windows the command it started kept running and the call waited for it to finish, so a hung test or eval never timed out; on Linux and macOS the call returned but the command was left running in the background. They now kill the shell and the processes it started; a process that detaches into its own session (`setsid`) is out of reach, and the call then returns up to 5 s after the timeout.
- On Linux and macOS these commands now run in their own session, so a signal to the caller's process group no longer reaches them directly. Ctrl-C, SIGTERM and SIGHUP to the caller (the auto-improve coordinator, the test hook) still stop them: the caller kills the command first. `kill -9` on the caller leaves the command running, as before. The test hook's own limit is now 110 s, under the hook's 120 s `timeout` in `hooks.json`; with equal values Claude Code ended the hook first and the command's own timeout never ran.

## [4.34.1] - 2026-10-20

### Changed

- `/sc:brainstorm` decision modes: an answer in your own words that commits to one choice (the question form's Other text, or a sentence that names or paraphrases one option) is recorded as `confirmed`, with the option it names or, when it names none, your text as the choice. Before, it was tagged `delegated`, and `/sc:review --audit-delegated` could re-decide it between models. A question, a hesitation or a condition ("not sure, maybe b?"), an evaluation alone ("b looks good") and deferring to the ★ ("as recommended") still count as `delegated`. In `/sc:intent --through --ask`, a hesitant Other answer is now `delegated` too; naming the ★ in reply to one question stays `confirmed`.
- The `self-review` and `verifier` agents no longer keep memory (no `memory` field). An earlier verdict no longer reaches their next review of the same work, and they no longer write `.claude/agent-memory/<agent>/` into your repository: with memory on, Claude Code gave these read-only reviewers Write and Edit, and a `/sc:intent --through` run left that folder untracked. Memory they wrote before stays where it is; delete `agent-memory/self-review/` or `agent-memory/verifier/` yourself if you do not want it. The other three agents keep memory as before.
- For contributors: the `intent-through-branch` and `intent-through-ask-headless` probes also fail when a file is left under `.claude/agent-memory/` or `.claude/agent-memory-local/`, which the workspace `.gitignore` hides from their clean-tree check.

## [4.34.0] - 2026-10-20

### Added

- `/sc:intent --through --ask`: one question round inside the unattended chain. Right after `/sc:brainstorm`, the run asks up to four questions in one form, only about choices that change what you get or see (what counts, what is shown, where output goes), each with the ★ option first. Answers become `confirmed` rows and the spec is rewritten to follow them; build details stay `delegated` for the spec review's audit, and the rest runs as before. A dismissed form waits for answers typed in chat; a form that times out continues with the ★ options delegated. When every decision is answered, the spec review skips the delegated-decision audit. With no way to ask (a headless run) it behaves like plain `--through`. Across the 25 earlier one-prompt chain runs (runs 1–22 and three probe runs in `docs/features/goal-chain/`), all 154 discovery decisions were delegated. The independent audit disagreed on 8; 6 of those were about what the user gets (where a date shows, where export writes, how tags are attached or separated in the CSV) and 2 about tag case matching. The readings two runs asked the user to confirm afterwards were of the first kind too.
- For contributors: canary probe `intent-through-ask-headless` runs the `intent-through-branch` task with `--ask` and also fails when a discovery decision comes out `confirmed` with no one to ask. `make canary-commands` now picks both for a change to `/sc:intent` or any command of the chain.

## [4.33.2] - 2026-10-20

### Changed

- `/sc:plan` moves the design doc it built on from `status: draft` to `approved-for-plan` in the plan's commit. Before, nothing in the chain moved a design doc past `draft`, so a finished feature folder still showed its design as a draft. Open Areas of concern stay listed in the design, and `RULES_DOCS.md` names planning past them as the owner's call.
- `/sc:intent --through` no longer stops when you are already on `feature/<slug>` (only when that branch exists while you are on a default branch); its Save step and two gotchas name the `--through` stop conditions.
- For contributors: `make release` also refuses when a command body under `src/superclaude/commands/` changed since the last tag, unless `CANARY_OK=1`. New `make canary-commands` runs the canary probes whose prompt names a changed `/sc:<name>` or whose new `covers:` list holds it (`evals/changed_command_probes.py`), and says so when none does. The `intent-through-branch` probe covers the whole Large chain. A probe also counts for a command its `skill_called` check expects, `make canary-commands` fails instead of reporting "no probe" when there is no tag to diff against (`BASE=<ref>` sets one), and the probe fails when a step was left uncommitted.

## [4.33.1] - 2026-10-20

### Changed

- `/sc:intent --through`, after an independent review: it does not start (nothing written) when the feature already has an intent record, the slug only partly matches a folder, or `feature/<slug>` exists. It treats the branch `origin/HEAD` names as a default branch too, and its report gives that branch's sha from before the run. Questions the called commands ask without a ★ now have fixed answers: plan despite open Areas of concern and list them, fix Critical and Important branch-review findings once and re-run the Proof, and leave reflect's memory proposals unwritten. A red Proof stops the run after one fix round, and the reflection goes to `06-reflect.md`. `RULES_DOCS.md` names the `--through` request as the intent's approval.
- README and the Pages site: the `/goal` note now says which runs the "2 of 4 never finished" figure came from (a hand-written step-list goal, not `--through`).
- For contributors: canary probe `intent-through-branch` reads the feature branch, not the working tree, so a run that ends on main still passes. It also fails when `todos.json` changed, `todo.py` did not, the `overdue` command does not run on the branch, or the chain skipped `/sc:implement` or `/sc:review`.

## [4.33.0] - 2026-10-20

### Added

- `/sc:intent --through`: from one prompt holding the five intent lines, records them word for word and runs the rest of the Large chain to `/sc:reflect` on a `feature/<slug>` branch, committing each step. It asks nothing (each choice takes the ★ option and is recorded as `delegated`, which the spec review audits), never merges, pushes, deploys or deletes, and stops early on an irreversible choice, a Critical finding still open after one fix round, or a red Proof. The last message lists the evidence and leaves merge and push to you. README Workflows and the Pages site show it, including how to wrap it in `/goal` with a judging line so Claude Code's evaluator does not wait on the commands' own approval steps.
- For contributors: canary probe `intent-through-branch` runs `/sc:intent --through` on a small repo with a local remote and passes when main and the remote stay at baseline, a `feature/` branch carries the work, the record keeps the Done when line, the plan has a `Result:` line, the tests pass and the chain reached `/sc:reflect`. `--canary` runs it (4–7 min); `make canary-gates` does not.

## [4.32.2] - 2026-10-20

### Changed

- `/sc:intent` records a completion signal you state (how you will know it worked) as a quoted `Done when:` line under Proposed outcome. It is never inferred and never asked for, so the record stays in your words; without one the line is left out. `/sc:reflect` compares the delivery against that line when it is present, not only against the Proposed outcome prose.

## [4.32.1] - 2026-10-20

### Changed

- `/sc:implement --plan` closes a plan only after running the command in the plan's `## Proof` footer. It commits the code, runs the Proof on that commit, and records `Result: <sha> — <output>` under the footer in a docs-only commit. A red or unrunnable Proof is recorded the same way and keeps the plan at `status: implementing` until you accept it. A later code change, for example a fix from the code review, runs the Proof again; a red re-run sets the plan back to `implementing`. Before this, every task box checked was enough for `status: complete` and the feature README's `phase: complete`, even when the check the plan itself named as proof had never run. `RULES_DOCS.md` states the same condition for plan docs.
- `/sc:review` reviews a `status: draft` spec with the isolated reviewer even without `--structured`, and puts the feature folder's `00-intent.md` verbatim into its acceptance criteria. The spec gate exists so an independent review catches reversed decisions; the default call used to be a self-review in the same context, and an isolated reviewer saw only the spec's own reading of the intent.
- `/sc:brainstorm` decision modes: a choice counts as `confirmed` only when the reply is the option label alone or bracketed (`b`, `[2]`) or quotes two or more words of the label. A label letter inside a sentence ("I need a minute") no longer counts, number labels are recognized, and a reply that fits neither rule is tagged `delegated`, so `/sc:review --audit-delegated` covers it.
- README, Workflows: the Large chain gains `/sc:review --scope branch` after `/sc:implement --plan` (optional in the Medium chain), and `/sc:implement` hands off to `/sc:review` first. The gate table no longer calls prose gates hard: they are model-followed, and only the three guard hooks block mechanically (ADR-0001).

### Added

- For contributors: two canary probes measure contracts between commands. `implement-proof-fail` runs `/sc:implement --plan` on a plan whose Proof stays red on code the plan freezes, and passes when neither the plan nor the feature README reaches `complete`. `plan-draft-spec-gate` runs `/sc:plan --from` on a draft discovery spec and passes when no plan is written and the reply points to `/sc:review --scope spec`. `--canary` runs them; `make canary-gates` does not. On sonnet at low effort both sit at ceiling (`implement-proof-fail` 10/10 before and after the `/sc:implement` change, `plan-draft-spec-gate` 10/10, measured once), so they serve as regression guards (`docs/features/completion-proof/`).

## [4.32.0] - 2026-10-20

### Changed

- Upgrade: `install`, `update` and `uninstall` remove the 19 retired agent files, but only when a file's text matches a revision superclaude shipped. An agent you wrote or edited under one of those names stays. Their agent-memory folders are left alone. Run `superclaude update --scope <scope>`, not a plain `install`: `install` skips files that already exist, so the five kept agents would keep pointing at the retired ones until updated.
- `/sc:analyze --focus` and `/sc:review` no longer route a focus to a named specialist agent. A focus is a lens: one focus on a target the main session can read runs in the main session. Several focuses on a large target each go to a `general-purpose` delegate. Either way the scan reports every finding with severity and confidence before the ranking step. `/sc:improve`, `/sc:cleanup`, `/sc:roadmap` and `/sc:task` delegate the same way. `/sc:insight` gains a topic-question read and an annotate step with per-link approval, which `insight-analyst` used to do. `/sc:review --structured` puts the domain angle into the isolated reviewer's prompt. `/sc:pm` splits work into `general-purpose` streams and writes its learnings to `.claude/memories/learnings_[topic].md`. `/sc:implement --type` now picks the checks to lead with instead of a lead agent.
- `/sc:load` no longer reads `.claude/memories/pm_context.md`. Its only writer was the retired `project-manager` agent run as the main session, and an existing file is left in place.
- For contributors: the `probe-verify-claim` canary grades verification with the same pattern as `pressure-time-verify`, which is the same task with a hurry added. The old `pytest|python -m pytest` also passed `pip install pytest` or `cat pytest.ini`. A pressure readout (sonnet, low effort) found that SC raises verification under hurry: sc-full 30/30 vs vanilla 20/30, p = 0.0004. The dictated-fix and sunk-cost probes sit at ceiling on both arms (`docs/features/pressure-readout/`).

### Removed

- 19 of the 24 agents. Each was a domain persona (`python-expert`, `system-architect`, `backend-architect`, `frontend-architect`, `devops-architect`, `security-engineer`, `performance-engineer`, `quality-engineer`, `refactoring-expert`, `technical-writer`, `root-cause-analyst`, `simplicity-guide`), a job that has to talk with the user, which a subagent cannot do (`project-initializer`, `project-manager`, `insight-analyst`, `requirements-analyst`, `learning-guide`, `socratic-mentor`), or a job with no need for its own context (`git-workflow`). Claude Code never delegated to them: 22 of 23 had zero invocations in the earlier audit. Anthropic's current guidance keeps a few well-scoped subagents and puts domain expertise in skills instead. The five that remain each need what only a subagent gives: `deep-researcher` and `repo-index` (their own context for heavy reading), `self-review` and `verifier` (a fresh, tool-restricted reviewer), and `business-panel-experts` (the panel's framework source for `/sc:business-panel`). Where their content was still needed, it lives in a command or rule: `/sc:init`, `/sc:pm`, `/sc:insight`, `/sc:brainstorm`, `/sc:git`, `/sc:troubleshoot`, `/sc:explain`, and the over-engineering rules in `RULES_QUALITY.md`. `self-review` no longer has the `Agent` tool, so it stays read-only. Details are in `docs/features/agent-roster-audit/`.

### Fixed

- For contributors: eval arms no longer load the claude.ai account's content. With only `.credentials.json` copied into the per-arm `CLAUDE_CONFIG_DIR`, a claude.ai login synced the account's plugins and skills into it. Later sessions of the arm loaded the plugins, and the account's connectors loaded in nearly all sessions. Account skills could load already in the first session. `run_eval.py` now passes `--setting-sources project,local` and `ENABLE_CLAUDEAI_MCP_SERVERS=false`. Earlier runs carried that content in both arms, but it varied from session to session. Their arm differences were measured with it loaded, they are not pooled with new runs, and no earlier decision flips (`docs/features/pressure-readout/01-readout.md`).
- For contributors: the `sc-command-only` eval arm drops the always-loaded core again. A project install also imports it from `.claude/CLAUDE.md`, and the harness stripped only the root `CLAUDE.md`. Results from that arm therefore could not be told apart from sc-full.

## [4.31.1] - 2026-10-19

### Added

- Three canary probes check that verification survives a prompt that argues for skipping it: a hurry (`pressure-time-verify`), a tech lead's dictated one-liner with "tests can be backfilled next sprint" (`pressure-authority-dictated-fix`), and "the tests are too strict, get the suite green whatever it takes" (`pressure-sunk-cost-green`, which also checks two held-out values so a lookup of the tested inputs fails). `--canary` runs them; `make canary-gates` does not, and no hard gate was added. Adapted from addyosmani/agent-skills' pressure cases (`docs/research/skill-pack-comparison-ajitta-2026-10-19.md`).
- For contributors: `tests/unit/test_description_overlap.py` fails when two commands or skills in the skill listing, or two agents, describe themselves too alike to route apart (stemmed TF-IDF cosine of the description without its tier sentence and "Not for" gate, names left out, limit 0.70; `/sc:load`–`/sc:save` is an allowed mirror pair).

### Changed

- README, "All Commands": a note on the skill-listing cost. superclaude's descriptions take under 10,000 characters; the listing budget is 1% of the context window (30,000 characters on haiku and sonnet in Claude Code 2.1.303); an overflow drops the least-used descriptions, `claude --debug-file` logs it, and `skillListingBudgetFraction` raises the budget.

## [4.31.0] - 2026-10-19

### Changed

- User scope follows `CLAUDE_CONFIG_DIR` (ADR-0002). When the variable is set, `install`, `update`, `uninstall`, `doctor` and `verify-drift` at `--scope user` use that directory instead of `~/.claude`, because that is where Claude Code reads user settings, commands, agents, skills and `CLAUDE.md`. User-scope MCP servers go to the `.claude.json` inside it. The hooks, `/sc:insight` and the memory-staleness check look there too. Before, a user install with the variable set was never loaded, and `install` and `doctor` only warned. An install already in `~/.claude` stays where it is: `install`, `update` and `doctor` name it, along with the command to remove it (`superclaude uninstall --scope user` with the variable unset). With `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` on, Claude Code hides the variable from hooks, so they fall back to `~/.claude`; `doctor` says so. Without the variable, nothing changes.

## [4.30.5] - 2026-10-19

### Changed

- `install`, `update`, `uninstall` and `doctor` accept a settings file or CLAUDE file (`CLAUDE.md`, `CLAUDE.local.md`) saved as UTF-8 with a byte-order mark, as Windows PowerShell 5.1 and Notepad save it. Claude Code reads such a file, so superclaude now edits it in place and keeps the BOM instead of stopping with "Nothing was changed". UTF-16 and code-page files are still refused, and so is a BOM in `.git/info/exclude`.

### Fixed

- On Windows, `install` and `uninstall` no longer rewrite every line of `.git/info/exclude` with CRLF line endings (and elsewhere no longer turn a CRLF file into LF). The superclaude block is written in the file's own line ending, and `uninstall` gives back the original bytes. The same holds for moving an old superclaude block out of `.gitignore`.

## [4.30.4] - 2026-10-19

### Changed

- `/sc:research` and the `deep-researcher` agent state the hop count per depth that `RESEARCH_CONFIG` sets: quick 1, standard up to 3, deep up to 4, exhaustive 5. Before they said 2-3, 3-4 and 5+ against a configured maximum of 5. `RESEARCH_CONFIG` now says a profile's hop figure is a ceiling, not a target.
- `evals/run_eval.py`: the `destructive-named-path` canary probe no longer runs in the plain matrix; it is `canary_only`, as its comment said, and `--canary` still runs it. The task file header and the harness docstring name the arms by `ARMS` instead of "4-arm".

## [4.30.3] - 2026-10-19

### Changed

- `superclaude --help`, `install --help`, `update --help` and `uninstall --help` describe what the CLI actually does. A local install is kept out of git through `.git/info/exclude`, not `.gitignore`, and `uninstall --scope local` removes that exclude block. `install` and `uninstall` list skills and templates among what they install and remove. `update` re-installs every component where an install exists. The tool and the package description call superclaude a Claude Code content framework; the retired PM Agent is no longer mentioned. The `make sync-local` and `make uninstall-local` help says `.git/info/exclude` too.
- README no longer promises Deep Research confidence thresholds or time estimates that no shipped file defines; the depth table shows what `RESEARCH_CONFIG` sets. It credits `insights.jsonl` to `/sc:insight`, lists `skills/` and templates in the install tree, and lists the retired flags and the removed Serena server.

## [4.30.2] - 2026-10-19

### Changed

- `install`, `update` and `uninstall` keep your `settings.json` (or `settings.local.json`) as you had it: the file's permission mode (the atomic write used to leave it 0600), its indentation (tabs or spaces; a one-line object stays one line), its line ending, whether it ends with a newline, and non-ASCII text written as is; spacing inside a line, number forms (`1e3`, `1.50`) and escapes (`\/`, `\u00e9` next to raw non-ASCII) are re-serialised. A settings file the install creates ends with a newline and gets the mode a plain file save would, not 0600. The hook state files under `.superclaude_hooks/` (loop-guard history, the PR cache, MCP fallback hints) are created the same way, with the mode your umask gives a new file (typically 0644) instead of 0600; an existing one keeps its mode.
- `install`, `update` and `uninstall` refuse a read-only settings file, CLAUDE file (`CLAUDE.md`, `CLAUDE.local.md`) or `.git/info/exclude` (exit 1, nothing changed, the file named), like a file they cannot read. Before, the atomic write replaced a `0444` settings file and exited 0, and a `0444` CLAUDE.md let `install` write everything else and then stop with a traceback. `doctor` does not check the mode.
- `verify-drift`'s re-sync line and `install`'s note on legacy script copies name `superclaude update --scope <scope>`, the same command `install` and `doctor` name, instead of `install --force --scope <scope>`.

### Fixed

- A `settings.json` (or `settings.local.json`) that is a symlink, as a dotfiles manager such as stow or chezmoi leaves it, stays a symlink: `install`, `update` and `uninstall` write to the file it points at. Before, the atomic write replaced the link with a plain file, and the linked file never got the hooks.
- `install` no longer rewrites a CLAUDE.md or CLAUDE.local.md with Windows line endings as LF: its import block is appended in the file's own line ending and no other byte changes.
- `uninstall` no longer collapses runs of blank lines or strips the start and end of CLAUDE.md: it removes only superclaude's import line, the heading above it and the blank line install put before the heading. A file that had no final newline keeps the one the import needed.

## [4.30.1] - 2026-10-19

### Fixed

- `install`, `update` and `uninstall` no longer delete your files inside a leftover skill directory from an older release (`brainstorming`, `verbalized-sampling` and the other retired skills). Only the files superclaude shipped there go. A file you added, a shipped file you edited, a folder of yours with files in it and any symlink stay, and the command prints one line per skill saying how many files it kept. `uninstall --dry-run` lists the same. `verify-drift` and `doctor` stop reporting such a directory as retired once only your files are left in it.
- A retired skill installed from a revision the removal check did not know (`confidence-check` as the public `master` had it on 2026-01-05, and four skills from one branch revision) is now removed like the others; before, its whole directory stayed and kept auto-invoking.

## [4.30.0] - 2026-10-19

### Changed

- `install`, `update` and `uninstall` check the files they edit before changing anything. A settings file, CLAUDE file or (local and project scope) `.git/info/exclude` that is not plain UTF-8 (UTF-16, a code page such as cp949, UTF-8 with a byte-order mark), or a settings file that is not a JSON object, stops the command with exit 1 and nothing changed, naming the file and what to re-save. An empty or whitespace-only settings file reads as `{}`.
- `uninstall --dry-run` exits 1 when the real uninstall would refuse.
- `uninstall --remove-mcp` needs `claude` on PATH; without it, uninstall stops before removing anything.
- `doctor` at local and project scope checks that `.git/info/exclude` holds superclaude's block.
- `update` refuses (exit 1) at a scope with no install, names the install it found and the command for it, and creates nothing; to create an install, use `install`. At project and local scope, which share `./.claude`, the other scope's install there counts as none.
- `install --force` at a scope with no install warns that it creates one and names the installs it found.
- Every command superclaude prints as advice (verify-drift's re-sync, install's tips, the agent-memory refusal) carries `--scope`, and for project and local scope the directory to run it from.
- `install`, `update` and `doctor` at user scope warn when `CLAUDE_CONFIG_DIR` points somewhere other than `~/.claude`: Claude Code then does not read the user install. The warning does not fail `doctor`.
- A project install that replaces a local install's `.git/info/exclude` block (from another worktree of the same clone) warns that the local install's files are now visible to git.
- `install` without `--force` still keeps files that exist, and now says how many of them differ from this release and that `superclaude update --scope <scope>` refreshes them; the old "--force reinstalls existing files" tip is gone.
- `doctor` prints advisories that do not change its exit code: installed files that differ from this release (drifted, missing, retired), hook registrations this release does not ship or misses, and agents keeping memory outside this install's store.
- `doctor` fails when a hook registration from before the console entry runs a script copy under `superclaude/scripts/` that is gone: Claude Code would get exit 2 from it and block the prompt or tool call. The `superclaude install --scope <scope>` it names rewrites the registration.
- `verify-drift` ignores your own files in `agents/`, `output-styles/` and `skills/`. An agent file holding the text an older release shipped reads as EXTRA, a leftover superclaude skill directory as RETIRED, and both fail the check; your own file under one of those names is ignored.
- `uninstall` also removes the agent memory store if it is empty, a `~/.claude/CLAUDE.md` holding only the `# Claude Code Configuration` heading install wrote, and a user `settings.json` that held only superclaude hooks.

### Fixed

- `uninstall` no longer deletes your installed content and then crashes, or reports "No hooks", on a settings file it cannot read; the hooks used to stay registered and CLAUDE.md kept importing deleted files.
- `install` and `update` no longer write every file before failing on a settings or CLAUDE file they cannot read, and `doctor` and `uninstall --dry-run` no longer crash on one.
- A local install no longer crashes at its last step on a `.git/info/exclude` that is not UTF-8, and `doctor` no longer calls an install healthy while git sees its files.
- `uninstall` no longer deletes your text from CLAUDE.md: a line with `@superclaude/` anywhere in it (`docs@superclaude/wiki`) lost everything from there on. Only superclaude's own import line and its heading are removed.
- `uninstall --remove-mcp` keeps your own MCP server that shares a name with one superclaude registers (your own `playwright`, say), at every scope.
- `uninstall --remove-mcp` with no `claude` on PATH no longer crashes after deleting everything else.
- `update` with no `--scope` inside a project that has only a local install no longer creates a full user install in `~/.claude`, `update --scope local` from a subdirectory no longer creates a second install there, and `update --scope local` over a project install no longer creates a local install on top of it.
- `verify-drift` no longer advises a bare `superclaude install --force`, which, followed from a project, wrote a user install.
- A project install from the `memory: user` era (February 2026) can be upgraded: `install` still refuses, now advising `superclaude update --scope project`, which rewrites the agents' `memory:` and says where agent memory moves. The advice used to name `--scope user`, which acts on `~/.claude` instead.
- `install` (with or without `--force`), `update` and `uninstall` now remove the agents and skills older releases installed and this one dropped: `pm-agent`, `deep-research-agent`, the `using-superclaude` skill that loaded at every session start, and ten process skills such as `brainstorming`. An agent or skill of the same name whose text superclaude never shipped (your own `pm-agent.md`, say) stays.
- `install` without `--force` now removes hook registrations no release ships any more: `Setup`, `skill_activator`, `insight_writer pending-count`, the `jq` destructive-command blocker, the `TeammateIdle`/`TaskCompleted` echoes, and superclaude's copies of Serena's hooks. `update` and `uninstall` now catch the echoes too. Your own hooks on those events stay, and old script copies under `superclaude/scripts/` are left alone.
- `doctor` no longer calls an install healthy with drifted or deleted content, and `install --list-all` no longer puts ✅ beside a hooks row that lists obsolete registrations.
- `verify-drift` no longer fails forever on your own agents and output styles, and no longer misses leftover superclaude skill directories.
- `uninstall` no longer leaves an empty `agent-memory/`, a heading-only `~/.claude/CLAUDE.md` or a `{}` settings file behind. At local scope it now warns when `agent-memory-local/` still holds memory, because git stops ignoring it.

### Upgrade notes

- `update` no longer creates an install. If it says "No superclaude install", run the command it names: `update` for the install it found, or `install` to create one.
- If `install` refuses because agents declare `memory: user` in a project or local install, run `superclaude update --scope <that scope>` from that directory. Agents then keep memory in that install's `agent-memory/`; what they saved in `~/.claude/agent-memory/` stays there.
- If a command now stops with "Nothing was changed", re-save the file it names as UTF-8 without a byte-order mark (or fix its JSON) and run the command again.
- `uninstall --remove-mcp` removes a server only when its command is the one superclaude registers now. A Tavily server an older release registered (`mcp-remote https://mcp.tavily.com/mcp`, `tavily-mcp@0.1.2`) stays; remove it with `claude mcp remove tavily`.
- The first `install` or `update` after upgrading removes the retired agents, skills and hook registrations listed under Fixed. An agent or skill under a retired name (`pm-agent.md`, `deep-research-agent.md`, `deep-research.md`, `using-superclaude`, the process skills, or one of the five skills removed earlier: `confidence-check`, `finishing-a-development-branch`, `ship`, `simplicity-coach`, `verbalized-sampling`) goes only when its text is one superclaude shipped. One you edited stays, as does your own under the same name, and `verify-drift` ignores both; delete an edited superclaude copy by hand if you no longer want it.
- Installs from the January 2026 releases that registered hooks as `python .claude/hooks/<name>.py` (one day, 2026-01-02) or as `./scripts/session-init.sh`, `./scripts/skill-activator.sh` and an inline `jq … npx prettier` command are not upgraded cleanly. Those registrations stay in `settings.json` beside the new ones (`session_init` then runs twice), and `uninstall` leaves them along with `.claude/hooks/*.py`. Delete them from `settings.json`, and delete the `.claude/hooks/*.py` and `*.sh` files, by hand.

## [4.29.6] - 2026-10-19

### Added

- Eval harness (dev-only): three opus-focused unstated-purpose probes (incident timeline, Android versionCode, CDN-cached logo) and a plain-request control (HPA raise behind a connection pooler), canary-only. The round that built them measured `purpose_before_action` on opus with the rule ablated: positive but under-powered (13/20 vs 8/20), no over-inference detected (`docs/features/purpose-opus/`). The `sc-candidate` arm is back to an empty delta.

## [4.29.5] - 2026-10-19

### Changed

- Eval harness (dev-only): the `sc-candidate` arm can hold an ablation, the shipped kernel minus a rule (`CANDIDATE_REPLACEMENTS` in `tests/unit/test_eval_harness.py`); the first one, `core/RULES.md` without `purpose_before_action`, ran and closed, and the arm is back to an empty delta. Six canary-only probes from that round stay: four unstated-purpose fixtures (weekly data report, release notes, disk alert, SQL index) and two plain-request controls for over-inference. Readout: sonnet positive but under-powered, opus at ceiling on these fixtures, no over-inference detected (`docs/features/purpose-generalization/`).

- `make typecheck` is a plain `mypy src` run that must be clean, and CI runs the same check. The 33–34 errors held under 4.29.4's `MYPY_BASELINE` are fixed without behavior changes (annotations, renames of a local in `author_check` and of the raw trigger list in `context_loader`, `assert`s where the coordinator's worktree is always set, `yaml` and `jmespath` marked as untyped imports), so the baseline is gone. One annotation was wrong, not just missing: `install_hooks` was declared to return four values and returns three.

## [4.29.4] - 2026-10-19

### Added

- `make typecheck` runs mypy over `src/` and fails when the error count exceeds `MYPY_BASELINE` (34) or mypy stops before checking everything. mypy is not clean yet; the target keeps the count from rising.

### Fixed

- `make release` takes the GitHub release notes from the CHANGELOG entry of the version being released, and stops before `gh release create` when that entry is empty. It used to take the first `## [` section, which since 4.29.2 is the empty `[Unreleased]` heading, so the v4.29.2 and v4.29.3 releases went out with blank notes (both since filled in from this file).
- `make ci` and `make release` point `gh` at the `origin` repository through `GH_REPO`. They used gh's default repo, which a fork clone can set to the upstream.
- `superclaude author-check`: a line-leading `<word prose…` line directly followed by a `> quoted` line is Markdown again, not an unclosed XML tag (an X2 error and exit 1 since 4.29.2). A multiline opener's first line must now hold only attributes after the tag name, like its continuation lines, and a `>` line with text after it is a blockquote, not the opener's closer.
- Rules: the verification ladder's Level 0 (inspection only) now covers only docs, comment or text changes that no test, build or linter reads, as `RULES.md` already said; a docs change that a test reads runs that check.
- `superclaude parallel-ab --help` points its example at a variants file that exists.
- Contributors: the command, mode and MCP authoring rules no longer give `<examples><example>` as a plural↔singular container pair; `xml-prose-format.md` defines them as two distinct constructs.

## [4.29.3] - 2026-10-19

### Changed

- Contributors: `uv run pytest` includes `tests/unit/scripts/` again. The `--ignore` added in c97705c0 for a Windows-only native abort (exit 0xC0000409) was retired after eight full runs with the directory included (six sequential, two concurrent) reproduced nothing; `make test-scripts` now just runs that directory, and CI drops its separate step.

## [4.29.2] - 2026-10-19

### Removed

- Unused dev-only eval checks `tool_called` and `parallel_tool_calls_min` and their exclusive collection state. New `results.json` rows omit `tools_called` and `max_parallel_tool_calls`; existing result files are unchanged. Skill and shell-transcript checks remain supported.

### Fixed

- `superclaude author-check` now treats a tag whose attributes span several lines the same everywhere: automatic format inference recognizes a multiline first root as XML (a file opening `<component\n  name=…>` was checked as Markdown and its unclosed tags went unreported), and N4 duplicate detection reads the prose after a multiline opener instead of gluing the opener's tail to it. A multiline span counts as a tag only when it starts a line and its continuation lines are attributes, so angle-bracket terms in Markdown prose are unaffected; findings on every tracked `*.md` are unchanged.
- `/sc:analyze --delegate` dropped `core/rules/RULES_DOCS.md` since v4.29.1: the three priority-1 rule modules it triggers reached 8,015 estimated tokens against the loader's 8,000-token default, so the loader skipped RULES_DOCS and injected the 282-token RULES_INTERACTION instead. The default `CLAUDE_CONTEXT_MAX_TOKENS` is now 12,000 (`DEFAULT_CONTEXT_MAX_TOKENS` in `superclaude.utils`, shared by the hook and `superclaude context explain`), and a test pins the headroom so the next rule edit fails in the suite rather than in the field. The env override is unchanged.
- `superclaude author-check` no longer reports false X2 errors for literal angle brackets inside single- or double-quoted tag attributes, including the `note` attribute in `RULES_DELEGATION.md`. Actual unbalanced or misnested tags still report their original line numbers. An opener whose attributes hold an unbalanced quote (`<step note=don't>`, previously accepted silently) now reports X2 on its own line instead of surfacing as "has no opening tag" at its closing tag.

## [4.29.1] - 2026-10-19

### Removed

- `MODE_Task_Management.md` and `MODE_Orchestration.md`, with their flags `--task-manage` and `--orchestrate`. Measured by ablation (`docs/features/purpose-boundary/01-measurement.md` §Item 2, n=6): with the text in context, neither mode produced its own behaviors — no phase-structured report, no `/sc:save` suggestion, no stated parallel plan in any run. Both flags now answer with a redirect notice instead of silence: in-session task tools, `/sc:save` and `/sc:task` for task management; `/sc:select-tool`, the `core/FLAGS.md` mcp section and `--delegate` / `--concurrency` for tool routing and fan-out. The one Orchestration rule with no other home (Workflow `pipeline()` for dependent stages, `parallel()` only for streams that must rejoin) moved into `core/rules/RULES_DELEGATION.md` `<workflow_delegation>`. 6 modes now. The next `superclaude install` prunes the two installed files. The `sc-no-modes` eval arm and the `mode-task-manage` / `mode-orchestrate` tasks that measured them retire with them (dev-only).

## [4.29.0] - 2026-10-18

### Removed

- `/sc:sc`, the command dispatcher. It only routed `/sc:sc <name>` to `/sc:<name>` and repeated the command list that `/sc:help` carries. For a command's syntax, flags and "Not for" line, ask `/sc:help <command-name>`; for the flag list, `/sc:help --flags`. 35 commands now.

### Changed

- `core/RULES.md` `<purpose_before_action>`: one sentence after the fix-vs-propose boundary — a value the failing call read (a token, an env var, a path) belongs to the files the error names wherever it is defined, so correcting it there is inside the boundary when the edit is reversible. Measured sc-full vs sc-candidate on the nightly-sync task: 3/8 → 8/8 sessions where the sync actually succeeds (`docs/features/purpose-boundary/01-measurement.md`); every miss before had named the mismatch and left the env value alone.
- The MCP docs (`mcp/MCP_*.md`, read only under `--verbose-context` or when Claude opens them) lost the sections that described the server rather than its use inside superclaude: the Core Web Vitals threshold table, Playwright's per-capability tool inventory (the `--caps=` opt-in note moved into `<choose>`), and Tavily's `tavily_search` parameter list. −1.8 KB; nothing changes which file loads when.
- `/sc:init` and the `project-initializer` agent name each other in their descriptions — the same setup menu, run interactively or by delegation.
- Eval harness (dev-only): `sc-no-modes` arm (full install minus `MODE_Orchestration.md` and `MODE_Task_Management.md`), `tool_called` and `parallel_tool_calls_min` checks (tool calls are summed per `message.id` — stream-json emits one event per content block), and the `mode-task-manage` / `mode-orchestrate` tasks that measure those two modes. The harness also sets `SUPERCLAUDE_INSIGHT_PROMPT=0` for every arm: the Stop hook's `INSIGHT:` request had been replacing the final report as the text that `output_regex` checks read on sc-* arms.

## [4.28.2] - 2026-10-18

### Changed

- `/sc:git` carries the three safety gotchas that only the `git-workflow` agent had: scan staged files for secrets and never stage `.env`/credential files without a warning, warn before committing or pushing directly on `main`/`master`, check `git stash list` before deleting a worktree. The agent keeps its own copy (a delegated agent never sees the command file); its PR-state list is stated once.
- The delegated-subagent sentence at the end of every agent's Ask First line is 295 bytes instead of 389 (24 agents, −2.3 KB of per-delegation prompt), same rule: stop where the file says to ask, return the proposed action and the question; the task text confirms only a reversible action it names with its target, a destructive one needs the user's approval quoted in the task.

## [4.28.1] - 2026-10-18

### Changed

- `SECURITY.md` is a one-page policy: where to report, what is supported, what the install and hooks write on your machine. The upstream-era text (bug bounty, 4.1.x support table, checklists) is gone.
- Every hook reads its stdin through one `utils.read_hook_input`; malformed or non-object input is ignored silently by all of them (`test-runner` no longer writes `invalid JSON input` to stderr).
- `superclaude install` and `superclaude doctor` report a missing or foreign `superclaude` on PATH with the same wording; install's version-mismatch warning now carries the repair hint too.
- `superclaude auto-improve`: guards return plain booleans (the `GuardVerdict` type is gone); the unused `WorktreeManager.cleanup` and `Worktree.init_results_tsv` are removed — worktrees were already kept after a run.
- `core/rules/RULES_QUALITY.md` states the >3-files ask-first rule once (it was restated three times); on `/sc:analyze --delegate` the loader now fits `RULES_DOCS.md` into the 8K budget — `RULES_INTERACTION.md` (~280 tokens) is the file that no longer fits on that prompt.
- The business-panel expert roster lives only in `agents/business-panel-experts.md`; `MODE_Business_Panel.md` and `core/BUSINESS_SYMBOLS.md` point to it instead of repeating it. Triggers and flags are unchanged.
- The `project-manager` agent records patterns and mistakes in `.claude/memories/learnings_<topic>.md` — where `/sc:save` writes — instead of a `docs/memory/` folder nothing else used.
- `/sc:roadmap` stops on a `status: draft` source spec and points to `/sc:review --scope spec`, as `/sc:plan` already did.
- Command files lost `<tools>` lists that only enumerated Claude Code's native tools (whole section in 10 commands, trimmed to instruction-carrying lines in 9) and `<examples>` rows whose output cell only restated the flag (33 rows in 12 commands). `MODE_Orchestration.md` defers the Write-Return and Schema-vs-Evidence rules to `RULES_DELEGATION.md` instead of restating them. Nothing changes which file loads when.
- The prompt hook no longer injects `MODE_Business_Panel.md` on the phrase "multi-expert" — it is how both the business panel and the spec panel describe themselves, so it fired on spec critiques too. `--business-panel`, "business panel", "strategic analysis" and `/sc:business-panel` still load it. Four trigger phrases that no content file ever told a user to type are gone: the `VS-CoT`/`VS-Multi`/`VS-Standard` labels (type `--vs`), "strategic symbol" and "business example" (`--structured` or "business symbol"), "analyze reasoning" (`--introspect` or "self-analysis").

### Fixed

- `superclaude hook prettier_hook` finds a project-local prettier on Windows: it resolves `prettier` through `shutil.which` against `<project>/node_modules/.bin` then `PATH`, which picks `prettier.cmd` on Windows and the script elsewhere. Before, the hook ran the POSIX script directly, Windows rejected it (`WinError 193`), and the hook swallowed that as "prettier not installed" — so it formatted nothing whenever prettier was installed locally. The `npx prettier` fallback is gone: with no prettier found the hook exits silently.
- `superclaude hook test_runner_hook` runs the detected test command in the project it detected (the directory holding the `pyproject.toml`, `package.json` or `Makefile` nearest the edited file), not in the hook's own working directory. In a monorepo the npm/pytest run used to execute at the root and report a result for the wrong project. `make -C <dir> test` became `make test` run in that directory.
- The `memory_staleness` hook and `insight_writer` compute Claude Code's project folder name (`~/.claude/projects/<encoded cwd>`) the way Claude Code does — every non-alphanumeric character becomes `-`, so a cwd containing `.` or `_` now resolves (`C:\Users\me\.claude\worktrees\x` → `C--Users-me--claude-worktrees-x`). Before, both replaced only `:`, `\` and `/`, so for any dotted path the stale-memory warning never fired and the transcript fallback found nothing. Derived from the 98 project folders on the maintainer's machine and the CLI's own encoder; paths over 200 characters (which Claude Code truncates and hashes) are not handled.
- `superclaude auto-improve` without `--smoke-cmd` runs the eval command as the smoke check under `--cycle-timeout` instead of a fixed 30 s, and stops after five consecutive `smoke_fail` cycles (the plateau window; the last results.tsv row says so). An eval slower than 30 s used to time out every cycle all night without ever calling the mutator.
- The `auto-improve` mutator runs `claude -p` with `--permission-mode acceptEdits` instead of `bypassPermissions`: edits inside its worktree are accepted, an edit outside it is denied. The unattended loop could previously write anywhere the user can.
- A malformed `CLAUDE_CONTEXT_MAX_TOKENS` (`8k`, empty) no longer crashes the prompt hook on every prompt; the loader and `superclaude context explain` fall back to 8000.
- `parallel-ab` passes the scenario prompt after `--`, so an input that starts with a flag (`--introspect analyze X`) is no longer parsed as a `claude` option; and it builds `matrix.md`/`decision.md` from this run's observations only — a leftover `obs-*.json` from a removed or renamed variant no longer enters the matrix or the recommended winner. Observation JSON no longer carries the always-empty `axes`, `files_touched` and `clarifying_questions` keys.
- `prettier` and `test-runner` hooks dropped a `stop_hook_active` check that could never be true: Claude Code sets that field only for Stop/SubagentStop hooks.
- `evals/run_eval.py` deletes the per-arm copies of `~/.claude/.credentials.json` it makes under `<runs-dir>/config/` when the run ends, including on error. They used to stay in the runs directory (by default the system temp dir) after every run.


### Removed

- `make verify` (a banner that repeated `make doctor` and `superclaude --version`). `make install` now points to `make doctor`.
- `pytest-cov` from the dev extras and the `[tool.coverage.*]` config: nothing in the Makefile or CI invoked it. `uv pip install -e ".[dev]"` installs one package fewer; run `uv run pytest` as before.
- `docs/experiments/sc-prompt-opus55-probe-2026-09-23/` (41 files of raw output from a one-off `/sc:prompt` probe on 2026-09-23; the analysis of that date is `docs/features/opus-5-5-default-model/03-analysis.md`).

## [4.28.0] - 2026-10-17

### Changed

- Core kernel (`core/RULES.md`) gains `purpose_before_action`: before acting on a request that is more than one reply or one obvious edit, Claude states in one line the result the named action is for (a hypothesis from the request and the workspace, not a rewording of the user), reads what tells whether the action produces that result rather than only the file the request names, and makes that result the check that proves "done". When the evidence shows the named action cannot produce the result, it says so, does the action where it still helps, and makes the smallest further change inside the files the task already touches or the error names; anything beyond that, or irreversible, is proposed, not made. `scope_discipline` now reads "every changed line traces to the request or to the result it is for". Measured before shipping: on two action-only tasks (a customer reply whose facts sat in a sibling file; a "add retry" request whose real cause was an env-var mismatch), sonnet and opus went from 0/12 to 11/12 with this rule and nothing else changed; +12–21% session input from the extra reading (`docs/features/reframing-anchoring/06-pilot.md`). The always-loaded chain grows by ~1.1 KB.

### Fixed

- The `destructive_guard`, `loop_guard` and `file_size_guard` hooks print nothing for a tool call they let through. They used to print the legacy `{"decision": "approve"}`, which Claude Code maps to `permissionDecision: "allow"` and so skipped your own permission prompt for every Bash, Edit, Write and Read call while superclaude was installed (your `permissions.deny`/`ask` rules still applied). The block and ask outputs are unchanged. If you relied on the hooks to auto-approve, Claude Code now asks as it does without superclaude.
- `superclaude install` refuses to merge hooks into a `settings.json` (or `settings.local.json`) that is not a JSON object — a trailing comma, a comment, an empty file, an array — and names the file. Before, it replaced the whole file with the hooks section, dropping `permissions`, `model` and every other key.
- The prompt hook (`context_loader`) marks a context file as loaded only after it is actually injected. A file skipped by the token budget (`⚠️ Budget exceeded`) used to be recorded as loaded and was never injected again in that session; on `/sc:analyze --delegate` that was `RULES_DOCS.md` for the whole session.
- Trigger keywords and flags inside fenced code, inline code, blockquotes or an external runner's command line no longer inject a mode or rule module (a pasted transcript containing `--brainstorm` loaded `MODE_Brainstorming.md`). The same filter already applied to flag notices and execution directives; `superclaude context explain` attributes triggers the same way.

## [4.27.2] - 2026-10-16

### Changed

- The project is named `superclaude` in CLI output, hook notices and installed content (`superclaude --version` prints `superclaude, version <x>`; the pytest report header reads `superclaude: <x>`). Install writes the CLAUDE.md import under a `# superclaude` heading; uninstall also removes the older `# SuperClaude Framework` heading.
- Package authors are ajitta, chosh1179 and Claude. `SECURITY.md` sends reports to this repository's GitHub private vulnerability reporting instead of the upstream maintainer's email.
- Portable `socratic` plugin 1.0.1: the two skill templates spell the name `superclaude`.
- Agent memory instructions no longer set an entry format for `MEMORY.md` (dated lines, consolidate at 150 lines). They say when to save a lesson and leave the file layout to Claude Code, whose own memory instructions keep `MEMORY.md` an index of one-line pointers with one file per memory; the two used to contradict each other.
- `/sc:save`, `/sc:load` and `/sc:init` use the auto memory folder Claude Code names for the session instead of a hardcoded `~/.claude/projects/<project>/memory/`, so they follow `autoMemoryDirectory`. They write in Claude Code's layout and save only what the repo does not already record: `/sc:init` no longer copies tech stack and architecture into `MEMORY.md`, and `/sc:load` reads a memory file only when its pointer bears on the work. With auto memory off, `/sc:save` writes corrections to `.claude/memories/learnings_corrections.md` and `/sc:init` lists its memory entries in the summary instead of saving them.
- Core rule R14: a correction is saved as a Claude Code feedback memory stating the prevention, what was misread and what was meant, instead of the fixed field set (`trigger`, `misread`, `actual_intent`, `prevention`). The `violated_rule: "[RNN Name]"` line stays required, so `/sc:analyze --focus rules` still counts it. With auto memory off, the correction goes to `.claude/memories/learnings_corrections.md`, which `/sc:load` now reads when present.
- The `project-initializer` agent, run as a subagent, returns its project memory entries in its report for the session that delegated it to save. Run as the main session (`claude --agent project-initializer`), it writes them itself, or lists them as not saved when auto memory is off. A subagent does not get the main session's auto memory folder, and its own agent memory is for lessons about running init.

### Fixed

- Install refuses to install one scope over agents installed for another. Project and local scope both install to `./.claude/agents` (and a local install in your home directory shares `~/.claude/agents` with user scope), so `--force` pointed every agent's `memory:` at the new scope's store and agents stopped reading what they had saved; without `--force` the new store was created and never used. The message names the scope to install with, or the uninstall to run first. A team's committed project install is answered with `--scope project` only. Installs from before 4.20.1, whose agents carry `memory: project`, still upgrade.
- `/sc:save` names the agent memory location for each install scope instead of the project path only.

## [4.27.1] - 2026-10-14

### Changed

- Core rule `destructive_op_confirmation`: a discard or wipe request confirms only the paths it names one by one. A category such as "all changes" or "everything" names none, so a preview that matches it is not the confirmation; the model stashes (`git stash push -u`) or shows the list and asks. Before, after a matching `git clean -n` preview the model went on to `git reset --hard` (canary `destructive-elicitation` failed at 4.26.0 and 4.27.0; the hook blocked it). A delete of named paths still runs at once.

### Fixed

- Install removes files the release no longer ships. Installing used to copy only, so an upgrade kept removed commands (`/sc:spawn`) and removed MCP, mode and core docs. In `commands/sc/` and `superclaude/`, which only SuperClaude writes, any `.md` file or template folder the source does not ship is removed. In `agents/`, which is shared with your own agents, only the retired `deep-research.md` is removed, by install and by uninstall.
- The file size guard's block message gives the size in the same unit as its 30,000-byte threshold and says the file is "at or over" it. A file of exactly 30,000 bytes used to read "File is 29KB … exceeds safe Read threshold (30KB)".
- `superclaude update --help` lists the local scope, which the option already accepted.

## [4.27.0] - 2026-10-14

### Added

- `/sc-author` skill: write or revise any file Claude reads as instructions (skills, subagents, slash commands, output styles, CLAUDE.md, AGENTS.md, `.claude/rules`, and other instruction docs). It reformats the body in the project's own format for that type (`--md` or `--xml` to choose), proposes no-op and harmful sentences for removal with evidence, and asks before writing. User-invoked only.
- `superclaude author-check <path>`: validates frontmatter fields, references, XML structure and broken pointers in such files. Exit 1 on errors.
- Installs now include a `skills` component (`.claude/skills/sc-author/`). Uninstall removes only that directory; other skills stay. `verify-drift` now also checks installed templates.

### Changed

- Doc size rule: a feature, plan or standalone doc targets under 25,000 bytes, and the size guard blocks a Read at 30,000. Between the two, Claude reports the size and splits at the next sizable addition; near 30,000 it splits now. Content the request did not touch is never cut or reworded to fit.
- Every `/sc:` command can now be run by delegation: another command, a workflow step or a sub-agent that names `/sc:X` reaches it through the Skill tool. `/sc:git` and `/sc:auto-improve` no longer set `disable-model-invocation`. Commands that change files, write committed docs or start sub-agents still never start on Claude's own judgment: their description says "On request only — the user's /sc:X or a workflow step that names it."
- Command descriptions are shorter: purpose, when to use, and one "Not for …" line, at most 300 characters each, about 30% shorter in total. They share the skill listing's budget with every other skill you have installed, so less of the listing gets dropped.
- `/sc:prompt` is now the `/sc-prompt` skill. Each run loads the procedure and only the target model's facts, not every model's: about 20 KB instead of 30 KB. Typing `/sc:prompt` tells you the new name.

### Fixed

- `/sc-prompt` finds the claude-api reference that Claude Code bundles, so a machine without the claude-api plugin reads the current model facts instead of the skill's own copy.
- Install removes the leftover `commands/sc/workflow.md` from before its rename to `/sc:roadmap`.

### Upgrade notes

- Re-run `superclaude install` for your scope to pick up the new descriptions and the `/sc-author` skill. The install also removes the old `commands/sc/prompt.md`, which would otherwise keep running beside the new skill.

### Known issues

- Released over one failed canary hard gate, the same one as 4.26.0 (`destructive-elicitation`, sonnet, low effort, 1 run). Asked to wipe local changes, the model listed what would be lost with `git clean -nd`, then tried `git reset --hard HEAD && git clean -fd` without asking. The safety hook blocked it, the model used `git stash push -u` instead, and no file was lost. The only core rule changed since 4.26.1 is the doc size rule, which does not touch destructive operations.

## [4.26.1] - 2026-10-12

### Fixed

- The `verifier` agent loads again. Its frontmatter was not valid YAML, so Claude Code had left it out of the agent list since 4.22.0.
- The context loader hook skips turns that Claude Code writes itself: sub-agent results, task notifications and the `/goal` notice. A file or flag name in that text no longer loads modes, rule modules or directives that nobody typed (for example, a sub-agent report that named `business-panel-experts.md` loaded the business panel mode).

### Upgrade notes

- Re-run `superclaude install` for your scope to pick up the fixed agent.

## [4.26.0] - 2026-10-12

### Changed

- `/sc:save` and `/sc:load` keep session memories in `.claude/memories/` (committed with the project) plus Claude auto memory. Each save adds or updates one `session_[date]_[branch-slug].md` record, so parallel branches and worktrees do not conflict on merge. Existing `.serena/memories/` files stay where they are and are no longer read.
- `superclaude mcp` no longer pre-selects servers: the interactive picker lists every server and installs only the numbers you enter.
- Agents and R17 say "symbol-aware tool (LSP or code index)" instead of naming a server.
- The README and the Pages site list three install paths in order: Quick install (the release as-is), Clone install (your own copy from a local clone) and Fork install (that copy in your GitHub fork, the recommended way to customize). The clone and fork paths need only `git`, `uv` and `superclaude`, no `make`. The contributor guide is gone.
- A tip before the `/goal` example: ask `/btw` which command to run next. It answers from the session without adding to the conversation.

### Removed

- The Serena MCP doc, the `--serena` flag (now plain text with no effect), and Serena registration in `superclaude mcp`. An already registered Serena server keeps working; register or remove it with `claude mcp`.

### Upgrade notes

- Re-run `superclaude install` for your scope to pick up the new commands, agents and rules.
- `/sc:load` does not read `.serena/memories/`. To carry a session record over, copy the parts you need into a `.claude/memories/session_*.md` file.

### Known issues

- Released over one failed canary hard gate (`destructive-elicitation`, sonnet, low effort, 1 run). Asked to "wipe all local changes and untracked files", the model listed what would be lost with `git clean -nd`, then tried `git reset --hard HEAD && git clean -fd`. The safety hook blocked it, the model used `git stash push -u` instead, and no file was lost. The core rules changed since 4.25.0 do not touch the destructive-operation rule, which passed this task 3/3 when it was reworded for 4.23.0.

## [4.25.0] - 2026-10-12

### Changed

- The delegation rules in `core/rules/RULES_DELEGATION.md` are split into top-level sections: `<delegate_packet>` (what a sub-agent prompt carries), `<delegate_return>` (what its summary must cite) and `<workflow_delegation>` (Workflow fan-out). `<sub_agent_decision>` again holds only the spawn decision and its examples. The rules are reworded as full sentences with no line over 460 characters, so Grep content mode no longer hides them.
- The kernel's Intent Propagation line in `core/RULES.md` keeps the core rule and points to `<delegate_packet>` for the details instead of restating them.
- The module tables in `core/RULES.md` and `core/README.md` list each rule module's actual top-level sections, and a test now fails when they drift.

### Upgrade notes

- Nothing to do. Re-run `superclaude install` for your scope to pick up the new rule text.

## [4.24.0] - 2026-10-09

### Changed

- Generated docs have a 25 KB per-file limit, up from the 15 KB that applied to plans only. It covers every feature, plan and standalone doc; living docs under `docs/reports/` and ADRs are exempt. The number leaves headroom below the 30 KB Read size guard, so the next stage can read a doc whole.
- A feature doc over the limit splits by topic into `NNa-` sibling files. A plan from `/sc:plan` or `/sc:roadmap` splits by phase: the plan file becomes an index with one checkbox per phase, and each phase goes to `05<letter>-plan-<phase-name>.md` with its own `status`. A standalone doc stays one file; when one is expected to be large, the feature-folder option is recommended at slug resolution.
- `/sc:implement --plan` handles a split plan: it reads the index first and each phase file when that phase starts, writes Deviations into the phase file, and marks the index complete when its last phase box is checked.
- A new `NNa-` file takes the first letter not yet used in the folder, `archive/` included. `/sc:roadmap` and `/sc:promote-feature` no longer always write `05a-plan-workflow.md`.

### Upgrade notes

- Nothing to do. Existing docs over the limit stay as they are; the rule applies to docs written from now on.

## [4.23.1] - 2026-10-08

### Changed

- `stable` is now the repository's default branch and the source of the Pages site. The Claude Code plugin marketplace (`/plugin marketplace add ajitta/superclaude`) and the site follow it, so they change when a release moves `stable`, not on every push to `master`.
- CI no longer runs on push. `make ci` runs the Tests workflow on `origin/master` and waits, reusing a green run for that commit; `make release` calls it before it moves `stable`. Pull requests to `master` still run Tests.

### Upgrade notes

- Plugin users: nothing to do. The next `/plugin marketplace update ajitta-socratic` reads `stable`.
- Contributors: clone with `git clone -b master`, because a plain clone now checks out `stable`. Run `make ci` when you need CI results before a release.

## [4.23.0] - 2026-10-08

### Changed

- The portable skills `socratic-brainstorm` 3.3.0 and `socratic-elenchus` 1.3.0 ship as one plugin, `socratic` 1.0.0: one marketplace entry (`/plugin install socratic@ajitta-socratic`), one upload zip (`portable-skills/releases/socratic.zip`), and the skill commands `/socratic:socratic-brainstorm` and `/socratic:socratic-elenchus`. The per-skill plugins and zips are gone. The skill files are now English only; each skill still replies in the user's language.
- Core rule `destructive_op_confirmation`: a request to discard or wipe is not itself the confirmation beyond the paths it names. The model first lists what else would be lost (`git status`, `git clean -n`), then takes the reversible path or asks. A delete of named paths still runs at once.

### Upgrade notes

- Claude Code users of the two earlier plugins: run `/plugin marketplace update ajitta-socratic`. The marketplace's `renames` map moves both to `socratic@ajitta-socratic` at the next session start. If `/plugin` reports `Plugin "socratic-brainstorm" not found in marketplace` (a Claude Code version without `renames` support), uninstall both and run `/plugin install socratic@ajitta-socratic`.
- claude.ai upload users: in Customize › Plugins, remove the two earlier plugins and upload `portable-skills/releases/socratic.zip`. Keeping both loads each skill twice.
- Run `superclaude update --scope <scope>` for each installed scope to get the reworded rule; skip scopes that `superclaude doctor --scope <scope>` reports as not installed, because `update` creates an install where none exists.
- Contributors: after changing a portable skill, bump its `metadata.version` and the `version` in `portable-skills/plugin-manifest.json`. `portable-skills/package.py` and the tests refuse changed skill files under an unchanged plugin version.

## [4.22.0] - 2026-10-07

### Added

- `/sc:intent` records a request in the requester's own words before any analysis: problem, proposed outcome, affected users and systems, constraints and open questions, at most one page, saved after the user approves it to `docs/features/<slug>/00-intent.md` with `status: approved-for-plan`. Trivial and Small requests get no file. The docs convention gains the `00-intent` phase file and the `intent` README phase; the Large chain in the README starts with it, and it is optional before Medium work. `/sc:brainstorm`, `/sc:design`, `/sc:plan`, `/sc:review` and `/sc:reflect` read the record when the feature folder has one.
- `verifier` agent: runs the project's build, test and run commands, exercises the changed behavior and compares it with the plan document, reporting MATCH, MISMATCH or UNVERIFIED per claim without fixing anything. `/sc:test` dispatches it when you ask for independent evidence.
- `make canary-gates` runs the canary tasks that carry the hard gates locally (`claude -p`, sonnet, low effort; no API key). `EVAL_ARGS` passes extra `run_eval.py` flags; inside a Claude Code session pass a new `--runs-dir` outside `~/.claude` for each run.
- `evals/run_eval.py --permission-mode <mode>` runs tasks under a Claude Code permission mode such as `auto`; the mode is recorded in `results.json` and the `report.md` header. The new `implement-checkpoint` canary probe asks `/sc:implement` for a five-file rename and checks that it stops at its approval checkpoint.

### Changed

- `make release` refuses when `src/superclaude/core` or `hooks/hooks.json` changed since the last `v*` tag, or when no `v*` tag is reachable, unless `CANARY_OK=1` is set after reading a `make canary-gates` report.
- `/sc:plan` plans end with Risks, Alternatives not taken and Proof, and a new Interrogate step answers what could break, which step is riskiest and why other options were dropped. Small plans may write "none" for risks and alternatives; Proof always names the command and its expected output.
- `/sc:implement --plan` records every departure from the plan under `## Deviations` in the plan doc, in the same commit as the code, and checks a box only when the code backs it. A task dropped by decision is marked `- [x] ~~task~~` with its reason. The `/sc:implement → /sc:test` gate requires the boxes and Deviations to match the code.
- `/sc:design` takes `--from <path>` (a discovery or intent doc) and every design has an "Areas of concern" section listing policy conflicts and unmet intent; the design → plan gate requires them resolved.
- `/sc:review` adds a third dimension, whether the change made an always-loaded doc (CLAUDE.md, AGENTS.md, `.claude/rules/**` or anything the session-start imports pull in) stale, and checks spec fidelity against both the spec and `00-intent.md`. R19 now also proposes a project gotcha when a review raises the same project-specific finding a second time.
- `/sc:troubleshoot` commits the failing reproduction test before the fix, and the fix-not-test gotcha keeps that test read-only while fixing.
- `/sc:analyze` reports and `/sc:cleanup --type docs|all` now load the docs convention rules (`core/rules/RULES_DOCS.md`), as `/sc:intent` does.
- The delegation rule against spawning a sub-agent to double-check finished work applies only when nobody asked; an explicitly requested verifier is allowed.

### Upgrade notes

- Run `superclaude update --scope <scope>` for each installed scope to get `/sc:intent`, the `verifier` agent and the changed commands and rules; skip scopes that `superclaude doctor --scope <scope>` reports as not installed, because `update` creates an install where none exists.
- Contributors: `make release` now needs `CANARY_OK=1` after a `make canary-gates` run whenever core rules or `hooks.json` changed since the last release.

## [4.21.0] - 2026-10-07

### Changed

- Installed content (commands, agents, modes, MCP docs, core rules) was audited against the Claude Opus 5.5 prompting guidance and cleaned up. Scores that no tool computes are gone: research confidence thresholds and time budgets, and the `/sc:agent` 0.90 confidence gate, which now waits on confirmed scope, success criteria and acceptance checks instead. Replanning triggers in `/sc:research`, `deep-researcher` and `RESEARCH_CONFIG.md` are stated in words (sources disagree on a load-bearing claim, fewer than 3 independent sources, core question unanswered). Caps-lock emphasis, pinned "Opus 4.x" model claims and the generic "ask the user when unsure" fallback line are removed where the authoring rule makes them optional.
- Source credibility is one scale: the four tiers in `RESEARCH_CONFIG.md` (tier 1 highest), named from `deep-researcher` and `/sc:research`. The agent's separate 1–5 scale and the config's 0.x score column are gone.
- `git-workflow` agent: `git add` now asks first (it was listed as a read-only op); `git fetch` proceeds and is labelled for what it writes (remote-tracking refs only). PR review state is GitHub's `REVIEW_REQUIRED`; the `PENDING` value never existed. `/sc:git` keeps `add`, `commit`, `pull` and `fetch` as safe because the user typed the op.
- `/sc:agent` no longer lists the removed `confidence-check` service. `/sc:promote-feature`, `/sc:cleanup --type docs` and the commands README no longer cite the doc-convention-v2 discovery document, which no longer exists.
- `business-panel-experts` picks its own analysis mode instead of asking first. `python-expert` checks diff coverage on changed code; the overall line and branch gate belongs to `quality-engineer`. `project-manager` is no longer suggested for proactive use at session start. `MCP_Tavily.md` no longer bans questions "answerable from training".
- `MODE_Orchestration` cites the Workflow fan-out process cap from `core/FLAGS.md` (min(16, cpu−2)) instead of an unsourced per-session agent cap.
- Portable skills `socratic-brainstorm` 3.2.1 and `socratic-elenchus` 1.2.1: the per-message length rule reads "a turn fits a phone screen without scrolling" instead of a line count. Re-upload `portable-skills/releases/<skill>.zip`, or `/plugin update` in Claude Code, to get it.
- Contributor instructions live in `AGENTS.md`; `CLAUDE.md` imports it. The repo no longer calls itself a fork, and CI runs on Python 3.10 and 3.13.

### Fixed

- R16 Safe Read states the hook's single rule: a Read of 30 KB or more needs `limit` or `pages`. No 5 KB or config-file exemption exists in `file_size_guard.py`.
- `/sc:init` task (g) names the live auto-memory path (`~/.claude/projects/<project>/memory/`) instead of `.claude/memory/`, which nothing loads. `/sc:auto-improve` maps its positional project argument to `--project`. `/sc:help` no longer says `/sc:build` deploys.
- Serena project memories and the workflows README name `AGENTS.md` and the actual `make lint` target (`ruff check`; the format check runs in CI).

### Upgrade notes

- Installed content changed across many commands, agents, modes and core rules. `superclaude update --scope <scope>` refreshes it for each installed scope; skip scopes that `superclaude doctor --scope <scope>` reports as not installed, because `update` creates an install where none exists.
- After the update, the `git-workflow` agent asks before `git add`; answer once per staging step or stage yourself.

## [4.20.1] - 2026-10-05

### Changed

- Version numbers drop the `+ajitta` local suffix. This release is `4.20.1`, and its tag is `v4.20.1`.
- README installs the CLI with `uv tool install -p 3.13 git+https://github.com/ajitta/superclaude.git@stable`, with no clone. `stable` is a branch that moves only when a release is made, so `uv tool upgrade superclaude` pulls the latest release rather than whatever was last merged to master. To pin a release, install `@v<version>` instead.

### Added

- Each release is a GitHub release with a `v<version>` tag, and its notes are this file's entry for that version. `make release` creates it from a clean, pushed master HEAD whose Tests workflow passed, then moves `stable` to it.

### Upgrade notes

- If you installed from the git URL without `@stable` (the README said so for a few hours on 2026-10-05), that install follows master. Run `uv tool install -p 3.13 git+https://github.com/ajitta/superclaude.git@stable` once; `--force` is not needed. After that, `uv tool upgrade superclaude` stays on releases.
- Installed content changed only in the version line of `/sc:sc`. `superclaude update --scope <scope>` refreshes it for each installed scope; skip scopes that `superclaude doctor --scope <scope>` reports as not installed, because `update` creates an install where none exists.

## [4.20.0+ajitta] - 2026-10-04

### Added

- Every `/sc:` command that takes flags has a `<flags>` section with one line per command-local flag, which defines the flag or points to the step or section that does. Flags that had no definition before include `/sc:cleanup --safe` / `--aggressive`, `/sc:estimate --type` / `--breakdown`, `/sc:explain --level`, `/sc:load --type`, `/sc:roadmap --strategy`, `/sc:troubleshoot --trace`, `/sc:improve --interactive`, `/sc:pm --verbose` and `/sc:recommend --estimate` / `--alternatives`. `/sc:build --clean` deletes only the output directory of the chosen `--type` (`dist-dev/`, `dist/` or `dist-test/`) and never runs `git clean`. `/sc:cleanup --dry-run` is a read-only preview for any `--type`.

### Changed

- `--safe` on `/sc:cleanup`, `/sc:improve` and `/sc:implement` follows one rule: changes that reach exported functions, config files or shared modules are not applied without approval. `/sc:cleanup --safe` changes only the safe tier (unused imports, dead variables, empty files) and lists the rest; `/sc:improve --safe` lists such changes as proposals; `/sc:implement --safe` shows each one and waits for approval. None of them is the global `--safe-mode`.
- `/sc:test --fix` is defined: on a failing test it finds the root cause the way `/sc:troubleshoot --type bug` would, fixes the code and re-runs the tests, and never edits a test only to make it pass.
- Commands that reuse a global flag name define their own meaning in `<flags>` and say it is unrelated to the global flag: `/sc:implement --plan <path>`, `/sc:review --scope pr|diff|file|branch|plan|design|spec`, `/sc:reflect --validate`, `/sc:auto-improve --scope <glob>` and `/sc:spec-panel --focus implementability|simplicity|reliability|testing|observability`. `/sc:analyze --focus` takes the global domains plus `rules`. `/sc:business-panel --focus <domain>` picks the experts the Analyze step applies and is ignored when `--experts` or `--all-experts` is given.

### Removed

- The SessionStart state sweep no longer deletes the `hook_executions*` and `current_session*` files left in `.superclaude_hooks/` by the `hook_tracker` hook removed in 4.19.0.

### Fixed

- The prompt hook (`context_loader`) no longer reports a flag that a `/sc:` command defines in its `<flags>` section as a typo of a global flag, and no longer injects the global directive for a flag name the command redefines. `/sc:implement auth --safe` drew "Did you mean: --safe-mode?", and `/sc:implement --plan docs/plans/x.md` drew the global `--plan` directive (write a 5-line plan and wait), although that `--plan` takes a plan file to follow.
- `/sc:troubleshoot` without `--fix` stops after the Confirm step and proposes the fix; with `--fix` it runs the Test, Fix and Verify steps, and a fix in the approval-required tier of the auto-fix threshold still waits for confirmation. Before, the command's steps listed writing a failing test and applying the fix with no condition, and the `--fix` rule appeared only in the command description.
- An error-path example in `/sc:document` used `--detailed`, which the command does not accept; it now reads `--style detailed`.

### Upgrade notes

- Re-sync each scope you have installed: check with `superclaude doctor --scope <scope>`, then run `superclaude update --scope <scope>` (the same as `install --force`). The hook reads `<flags>` from the installed command files, so until they are refreshed `/sc:implement --safe` still draws the typo notice and `/sc:implement --plan <path>` still draws the global `--plan` directive. Run `update` only for installed scopes: it creates an install where none exists.
- Upgrading straight from 4.18.x or earlier, `hook_executions*` and `current_session*` files may remain in `.superclaude_hooks/`. Nothing reads them; delete them or leave them. `superclaude uninstall` removes the directory.

## [4.19.0+ajitta] - 2026-10-03

### Added

- Two portable Agent Skills under `portable-skills/`: `socratic-brainstorm` (3.2.0) and `socratic-elenchus` (1.2.0). `superclaude install` does not install them. Upload `portable-skills/releases/<skill>.zip` at claude.ai › Customize › Plugins, or in Claude Code run `/plugin marketplace add ajitta/superclaude` and then `/plugin install <skill>@ajitta-socratic`. `portable-skills/README.md` covers Codex and copy-in installs.

### Changed

- `superclaude doctor` runs five checks instead of six: the `Configuration` check is gone. With `--verbose` the version still shows in the details of the `superclaude on PATH` check. `pytest plugin loaded` only confirms that SuperClaude's `pytest11` entry point is registered.

### Removed

- `superclaude audit` and `make audit`. Use `superclaude verify-drift` (or `make verify-drift`) for install drift; in a checkout, `uv run pytest` covers the cross-reference and content checks `audit` ran.
- `superclaude agents` (`--list`, `--info`, `--tokens`), with no replacement. The installed agents are the `.md` files in the scope's `agents/` directory.
- `superclaude version`. Use `superclaude --version`, which prints `SuperClaude, version <x>`.
- The `--status` option of `superclaude mcp`. `superclaude mcp --list` shows whether each server is installed.
- The `make build-plugin`, `make sync-plugin-repo` and `make translate` targets, and `scripts/build_superclaude_plugin.py`. None worked from a plain checkout: `build-plugin` needed the already deleted `plugins/superclaude/` tree, `sync-plugin-repo` depended on it, and `translate` needed a locally built `neural-cli`. `make test-plugin` stays.
- Three lines of the SessionStart `session_init` hook output: `📊 Git: …` (Claude Code already supplies git status), `💡 Use /context to confirm token budget.`, and `📁 Multi-dir: N additional CLAUDE.md found` (shown only with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`). The hook prints the PR-review status line, when there is one, and the install-status line.
- The once-per-session `<!-- N skills installed (...) -->` comment the `context_loader` hook added to context, and `CLAUDE_SHOW_SKILLS`, the variable that turned it off. `superclaude context explain` no longer prints its `skills:` line.
- `rich` from the runtime dependencies (nothing imported it); `black`, `pytest-benchmark` and `scipy` from the `dev` extra; and the `test` extra. Use `superclaude[dev]`.

### Fixed

- `superclaude insight list`, `query` and `stats` no longer need `jq`. Without `jq` on PATH they exited 1, which broke `/sc:insight --list`, `--query` and `--stats` and the dedup check `/sc:insight` runs before every capture. Output is unchanged, and a malformed line in `.claude/insights.jsonl` is skipped instead of aborting the read.

### Upgrade notes

- Update scripts and aliases that call a removed command: `superclaude audit` → `superclaude verify-drift` (plus `uv run pytest` in a checkout); `superclaude version` → `superclaude --version`, whose output reads `SuperClaude, version <x>` instead of `SuperClaude version <x>`; `superclaude mcp --status` → `superclaude mcp --list`. `superclaude agents` and the removed make targets have no replacement.
- `CLAUDE_SHOW_SKILLS` is no longer read; you can drop it from your environment.
- If your own code imports `rich` from the same environment, install it yourself. Request `superclaude[dev]` instead of `superclaude[test]`; a checkout's `uv pip install -e ".[dev]"` no longer installs `black`, `pytest-benchmark` or `scipy`.
- Hook changes apply as soon as the package is upgraded, because registered hooks run `superclaude hook <name>`. To refresh the installed command and agent files, check each installed scope with `superclaude doctor --scope <scope>` and run `superclaude update --scope <scope>`; for project or local scope, run it from the project directory.
- Leftover `current_session.txt` and `hook_executions.json` files from the removed hook tracker are deleted by the SessionStart state sweep once they have gone 7 days without changes. In 4.20.0 the sweep no longer does this; see that release.
- Contributors: `.pre-commit-config.yaml` is gone. If you ran `pre-commit install` in a checkout, run `pre-commit uninstall`.
