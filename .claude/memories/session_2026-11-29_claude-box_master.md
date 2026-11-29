branch: master @64232541 (v4.35.0 released; stable == 64232541)

# Session 2026-11-29 — claude-box — v4.34.4 review, 24 fixes, 4.35.0

## Start here (next session)
1. `git fetch origin && git switch master && git pull --ff-only`, then read this file and `docs/plans/remaining-work-ajitta-2026-10-20.md`.
2. v4.35.0 is released; nothing unreleased on master.

## What was done
- Owner: review the repo with superpowers, then fix all Important findings at once. Four read-only area reviewers found 0 Critical / 24 Important; findings and Rulings in `docs/analysis/review-v4.34.4-ajitta-2026-11-28.md`, plan in `docs/plans/review-fixes-ajitta-2026-11-28.md` (10 tasks, Deviations name every fix commit).
- Branch `fix/review-v4.34.4` (deleted): one implementer + task reviewer per task, whole-branch review + fix wave, an owner-approved extra round (uninstall that keeps user files made a phantom install), two headless opus verifiers (`docs/analysis/review-fixes-verify-ajitta-2026-11-29.md`: 4 Important; `review-fixes-verify2-ajitta-2026-11-29.md`: 2 Important), a scoped re-review (1 more Important), all fixed. Merge 0640b807.
- Main user-visible changes: install/update/uninstall keep user files in `commands/sc/`; uninstall refuses a scope mismatch; malformed settings hooks refused before any write at every scope; local install from a subdirectory writes the exclude block into the enclosing repo; hooks UTF-8 on cp949 consoles; destructive_guard rewritten (quote-aware; re-judges shell-string arguments, stdin scripts and here-strings; unknown launchers before `rm`/`git`; `refs/`/`heads/` push spellings); test runner stays inside `project_root()`; release `SHA =`; root `install.sh` removed.
- Evidence: full suite 4303 passed / 3 skipped; canary-gates on fb49d369 7/7 hard gates; canary-commands on f590bfa2 9 probes all pass (later commits changed only `scripts/` and docs); Windows CI job green on 0640b807 (run 46256847199); `make ci` green on 64232541.
- Release 4.35.0: `CANARY_OK=1 make release` (canary evidence above) → tag v4.35.0, stable → 64232541; this VM installed (`--scope user`), no drift.

## Decisions
- destructive_guard keeps 12 old=deny/new=allow rows on purpose (heredoc data to passive commands, echo/grep mentions, non-main refs, `git rm -rf /`, unterminated heredocs) and one known false positive: `rm -rf /` written inside a non-passive command's prose argument (`gh pr create --body '…rm -rf /…'`).
- The test runner hook no longer walks above `project_root()` for a Makefile/`package.json` (monorepo parent lookup dropped).
- The plan was set to `status: complete` in the closing commit before the owner answered Plan-Close; the owner then accepted keeping it (2026-11-29).

## Next actions
- [ ] Owner, Windows: `superclaude install --force --scope user` for 4.35.0, and check a hook on a cp949 console, prettier on a `.cmd` path, and a timed-out `claude -p` killing its tree (taskkill).
- [ ] Follow-ups (no owner decision needed): one git-exclude block per clone (a second subdirectory install un-excludes the first); guard gaps `$'…'` quoting, `git push origin :main`/`--delete`, `find / -delete`; repeat uninstall counts no-op steps as removed.
