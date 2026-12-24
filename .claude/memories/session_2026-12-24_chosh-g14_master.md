branch: master @daa4dd15 (v4.35.2 released; stable == daa4dd15)

# Session 2026-12-24 — chosh-g14 (Windows) — 4.35.2 release

## Start here (next session)
1. `git fetch origin && git switch master && git pull --ff-only`, then read this file, `session_2026-12-23_claude-box_master.md` and `docs/plans/remaining-work-ajitta-2026-10-20.md`.
2. v4.35.2 is released; nothing unreleased in `src/` on master.

## What was done
- Start: `make release` failed with HTTP 422 `Release.tag_name already exists`. v4.35.1 was already released on 2026-12-23 and the version had not been bumped; nothing was wrong on GitHub.
- ce049e67 (merge 7337f857): `make release` checks `v<version>` on origin before `make ci` and stops when the tag exists or origin cannot be read; an exit trap removes `.release-notes.md`. Seen live after the release: a repeated `make release` stopped in 4 s.
- 1213be02 (merge 735c1650): `test_runner_hook` on Windows read a file in place of its lock directory as a held lock and skipped the tests. Two `test_eval_harness` tests now move `.git` instead of deleting it (`WinError 5` on read-only git objects).
- Bump 16484e3e (merge daa4dd15), `make release`: Tests run 51514098569 green. No canary run: `v4.35.1..daa4dd15` changes nothing in `core/`, `hooks.json` or command bodies. The Windows CI job was not requested; no install/upgrade code changed.
- The three local branches of this session were deleted after their merge; they were never pushed.

## Tests on this machine
- Full suite green in a WSL clone before each merge (4,337 tests at the end, 3 skipped, about 40 s in 8 parts split by file; the clone needs a copy of `.venv/bin/superclaude` in a PATH directory outside the venv).
- On Windows, 15 tests fail while no `superclaude` outside `.venv` is on PATH: `test_is_healthy_on_a_correct_install` and 14 in `test_install_upgrade_scenarios.py`. They pass with a copy of `.venv/Scripts/superclaude.exe` in a PATH directory. They also failed on master before this session's changes.
- The full suite was not completed on Windows after the fixes. Many parallel pytest processes slow each other down here: `test_intent_through_probe_grades_each_end_state` takes about 31 s per case alone, and it and the doctor test failed once under load, then passed alone.

## Next actions
- [x] Owner decision 2026-12-24: no `make deploy` on this PC, so the 15 PATH failures stay; run the full suite in WSL or CI.
- [ ] Carried from 2026-12-23, not asked again: `superclaude install --force --scope user` on Windows, and the unrecorded 4.35.0 checks (a hook on a cp949 console, prettier on a `.cmd` path, a timed-out `claude -p` killing its tree).
- [ ] Carried from 2026-11-29, not re-checked; owner: do them together in the next fix round: one git-exclude block per clone; guard gaps `$'…'` quoting, `git push origin :main`/`--delete`, `find / -delete`; repeat uninstall counts no-op steps as removed.
