branch: master @074b4c05 (v4.35.1 released; stable == 074b4c05)

# Session 2026-12-23 — claude-box — 4.35.1 release

## Start here (next session)
1. `git fetch origin && git switch master && git pull --ff-only`, then read this file, `session_2026-11-29_claude-box_master.md` and `docs/plans/remaining-work-ajitta-2026-10-20.md`.
2. v4.35.1 is released; nothing unreleased in `src/` on master.

## What was done
- The code (PR #26 `chore/repo-health`, bump `chore/version-4.35.1`) was already on master when this session started; this session only released it.
- `make release` on 074b4c05: Tests run 51291267854 green (Python 3.10, 3.13, 3.15, lint). No canary run: `v4.35.0..074b4c05` changes nothing in `core/`, `hooks.json` or command bodies. The Windows CI job was skipped on this commit; no install/upgrade code changed.
- This VM: CLI and `~/.claude` updated to 4.35.1, `verify-drift` clean.
- Merged remote branches `chore/repo-health` and `chore/version-4.35.1` deleted on the owner's yes.

## Next actions
- [ ] Owner, Windows: pull, then `superclaude install --force --scope user` for 4.35.1. The 4.35.0 checks are not recorded as done: a hook on a cp949 console, prettier on a `.cmd` path, a timed-out `claude -p` killing its tree (taskkill).
- [x] Dependabot PR #25 (`astral-sh/setup-uv` 10.3.3 → 10.4.0) merged as 349b4046; Tests run 51293065682 green on it, Windows job included.
- [ ] Follow-ups carried from 2026-11-29, not re-checked; owner: do them together in the next fix round: one git-exclude block per clone; guard gaps `$'…'` quoting, `git push origin :main`/`--delete`, `find / -delete`; repeat uninstall counts no-op steps as removed.
