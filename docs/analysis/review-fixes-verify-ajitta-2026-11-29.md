---
status: complete
revised: 2026-11-29
---

# v4.34.4 리뷰 수정 브랜치 독립 검증

대상: `fix/review-v4.34.4` = de70a103..463e7f4f (29커밋). 근거 문서: `docs/analysis/review-v4.34.4-ajitta-2026-11-28.md`(Ruling), `docs/plans/review-fixes-ajitta-2026-11-28.md`(Deviations), `CHANGELOG.md` [Unreleased]. 모든 CLI·hook 실행은 `HOME`/`CLAUDE_CONFIG_DIR`를 `cache/scratch/verify-sbx/<case>` 아래 새 디렉터리로 두고 했다. 업그레이드 경로는 de70a103 worktree(자체 `.venv`, `superclaude.__version__ == 4.34.4`)로 설치한 뒤 이 worktree의 CLI로 이어서 확인했고, 끝난 뒤 그 worktree를 제거했다.

## 판정

**지금 상태로는 머지할 수 없다.** Important 4건(destructive_guard 회귀 2건, C-3 traceback 1건, guard 테스트 공백 1건)을 고친 뒤 머지할 수 있다. 나머지 주장은 재현으로 확인했다. destructive_guard는 이전 guard보다 훨씬 많이 막지만, 이전에 막던 실행 형태 일부를 통과시킨다.

## 주장별 검증 결과

| # | 결과 | 근거와 실행한 명령 |
|---|---|---|
| 1 | 확인 | `uv run pytest -q -p no:cacheprovider` → `4120 passed, 3 skipped`, exit 0. `ruff format --check .`(267 files already formatted), `make lint`, `uv run ruff check src/ tests/`, `make typecheck`(54 files) 모두 clean. ruff 0.17.6, mypy 2.4.1 |
| 2 | 확인 | `repo/pkg`에서 `install --scope local` → `repo/.git/info/exclude`에 `# >>> superclaude >>>` block, 패턴은 `pkg/.claude/...`, `pkg/CLAUDE.local.md`. 루트 `git status --porcelain` 0줄. block을 비우면 `doctor --scope local`이 `❌ .git/info/exclude block`, exit 1. 복원하면 exit 0 |
| 3 | 확인 | local 설치에서 `uninstall --scope project --yes` 실제 실행과 `--dry-run` 모두 exit 1, "is a local install, not project" 출력. `.claude` 파일 목록 md5가 전후 같다 |
| 4 | 부분 | install은 확인했다: 17개 형태 중 shape/leaf 오류 12개를 쓰기 전에 거부(exit 1, 파일 1개=settings.json만 존재, traceback 0). user scope의 update/uninstall도 거부한다. **반박:** project/local scope의 `update`·`uninstall`은 leaf 타입 오류(`command`가 int/list/null, inner `hooks`가 문자열 배열·객체)에서 `TypeError` traceback으로 끝난다(발견 I-3). 디스크는 바뀌지 않는다 |
| 5 | 확인 | v4.34.4 user 설치에 `mycmd.md`, `spawn.md` 추가 → 새 `verify-drift`는 `mycmd.md`를 "Yours, not shipped"로 따로 보고. `update`는 `spawn.md`를 지우고 `mycmd.md`를 남기며 이름을 출력. `PostToolUseFailure` 등록 0→1. `uninstall`은 `mycmd.md`, `notes.txt`, `sub/`를 남기고 "Kept 3"을 출력(dry-run도 같다). 그 뒤 `doctor --scope user` exit 1(빈 scope와 같은 3/5 실패), 두 번째 `uninstall` exit 0("No SC command files"), `update`는 "No superclaude install"로 거부 |
| 6 | 확인 | `PYTHONIOENCODING=cp949`에서 `context_loader.py` 직접 실행: 옛 코드는 `--brainstorm 설계`에서 0바이트, `--brainstorm plain ascii`에서 `UnicodeEncodeError` exit 1. 새 코드는 둘 다 2330바이트를 주입하고 exit 0. 10개 hook을 `superclaude hook`으로 한글·이모지 입력과 함께 실행해도 traceback 0. 캐시가 `[]`, 디렉터리, 비UTF-8 바이트이거나 상태 디렉터리가 파일일 때 모두 주입하고 exit 0 |
| 7 | 확인 | hooks.json에 `PostToolUseFailure`(`Edit\|Write\|Bash`, 5 s) 등록. 그 이벤트를 6회 넣은 뒤 PreToolUse에서 새 `loop_guard`는 block, 옛 것은 무반응. 내부 timeout: prettier 25<30, session_init 2+5<10, insight_writer 3<5. `memory_staleness`는 `systemMessage`+`additionalContext` JSON을 stdout에 쓴다 |
| 8 | 부분 | 주장한 deny/ask/allow 형태(플래그 묶음, `--no-preserve-root`, `~`, `$HOME`, 체인, 여러 줄, sudo/env/xargs/find -exec/busybox/`ssh host rm …`/`time -p`, `+main`, 브랜치 없는 `--force`는 ask, 인용 문자열, heredoc 데이터, `/tmp/x`, feature 브랜치)는 모두 재현했다. traceback은 랜덤 입력 200,000건에서 0건, 병적 입력 8종에서 최대 0.09 s. **반박:** 옛 guard가 deny하던 실행 형태 중 새 guard가 allow하는 것이 있다(I-1, I-2) |
| 9 | 확인 | `outer/Makefile` 아래 `outer/proj`와 프로젝트 밖 `other/`에서 편집 3건(절대·상대 경로) 모두 실행 안 함(마커 파일 없음). 6 s suite 실행 중 두 번째 편집은 "already running". `run_argv_tree` timeout 뒤 손자 프로세스의 마커가 생기지 않음(트리 kill). prettier `.cmd` 판정은 Windows가 없어 단위 테스트로만 확인 |
| 10 | 확인 | `src/superclaude`에서 TaskCreate/TaskUpdate/TodoWrite를 쓰는 6곳은 모두 checklist fallback을 함께 쓴다. "discard"는 insight 명령의 동사뿐이다. roadmap 예시는 `/sc:review --scope spec`을 `/sc:design` 앞에 둔다. `--through` spec 규칙은 intent.md, review.md, RULES_DOCS.md, README에 같은 내용으로 있다(중복은 패치워크 감사 P-1) |
| 11 | 확인 | 뮤테이션 M11–M16(아래 표)이 모두 빨강. README 배지만 `4.34.3`으로 바꾸면 `test_readme_versions_all_match_pyproject`가 실패. dev extras `ruff>=0.17,<0.18`, `mypy>=2.4,<2.5` |
| 12 | 확인 | `_git_changed`: 새 디렉터리의 파일 2개가 `newdir/a`, `newdir/b`로 셈. 바깥 저장소 안에서 `.git`이 없는 workspace는 `GitStatusError`(exit 128). `uninstall_legacy.sh`를 sandbox `CLAUDE_CONFIG_DIR`에서 실행하면 4개 항목을 모두 지우고 `enabledPlugins`에서 superclaude만 제거, exit 0. `install.sh`는 없고, 남은 언급은 과거 기록 문서(`docs/features/*audit*`)뿐 |

Canary: `git diff de70a103 HEAD --stat -- src/superclaude/core src/superclaude/hooks/hooks.json src/superclaude/commands`는 core 2개, hooks.json, command 8개(design, implement, intent, plan, pm, review, roadmap, task)를 바꾼다. 따라서 `make release`는 `CANARY_OK=1` 없이는 멈추고, 두 게이트가 모두 적용된다. 조정자가 실행 중이므로 여기서는 판단하지 않는다.

## 발견

### Critical

없음.

### Important

**I-1. destructive_guard: 셸 문자열이나 stdin script를 실행하는 명령 뒤의 `rm -rf /*`를 통과시킨다(옛 guard는 deny).**
- 위치: `src/superclaude/scripts/destructive_guard.py:660-696`(`_rm_safety_net`이 `rm`을 독립 단어로만 찾음, `_words_verdict`), `:635-642`(`_shell_c_script`가 `-o pipefail`의 값에서 멈춤), `:699-704`(`_reads_script_from_stdin`이 sh 계열만 셈).
- 무엇: 옛 guard deny → 새 guard allow. `ssh host 'rm -rf /*'`, `ssh host "sudo rm -rf /*"`, `su -c 'rm -rf /*' root`, `watch 'rm -rf /*'`, `env -S 'rm -rf /*'`, `env --split-string='rm -rf /*'`, `bash -o pipefail -c 'rm -rf /*'`, `bash -O extglob -c '…'`, `docker exec c sh -c '…'`, `kubectl exec pod -- sh -c '…'`, `python3 -c 'import os; os.system("rm -rf /*")'`, `perl -e '…'`, `git rebase -i --exec 'rm -rf /*' HEAD~3`, 그리고 heredoc을 script로 읽는 `python3 - <<EOF`, `ssh host <<EOF`, `sudo -s <<EOF`.
- 왜: Claim 8과 docstring은 ssh·watch를 처리한다고 하는데, 그 명령의 일반적인 형태(인용된 한 문자열)를 놓친다. Deviations(H-5)는 이 축소를 정당화하지 않는다. heredoc을 데이터로 본다는 Ruling은 `cat` 같은 출력 명령에 대한 것이다.
- 수정안: 실행기 목록을 늘리지 말고 규칙 하나로 처리한다. `_PASSIVE`가 아닌 명령에서 공백이나 `;&|`를 담은 인자는 `_text_verdict(arg, depth + 1)`로 다시 판정한다(ssh, su -c, watch, env -S, `docker … sh -c`, 인터프리터 `-c`/`-e`, `git … --exec`를 모두 덮는다). heredoc 본문은 받는 명령이 `_PASSIVE`일 때만 데이터로 본다. `_shell_c_script`는 `-o`/`-O`/`+o`/`--rcfile`/`--init-file`의 값을 건너뛴다.
- 재현: `uv run python -c 'from superclaude.scripts import destructive_guard as m; print(m.classify("ssh host '"'"'rm -rf /*'"'"'"))'` → `allow`. 옛 guard `is_destructive`는 True. 비교 스크립트: `/tmp/vfy/probe_guard.py` + `/tmp/vfy/cases1.txt`(이 세션에서 만든 파일).

**I-2. destructive_guard: `git push -f origin heads/main`을 통과시킨다(옛 guard는 deny). 실제로 main을 강제로 덮는다.**
- 위치: `destructive_guard.py:617-620`.
- 무엇: `dst.removeprefix("refs/heads/")`만 한다. git은 dst `heads/main`을 `refs/%s` 규칙으로 `refs/heads/main`에 맞춘다. `HEAD:heads/master`도 같다.
- 재현(로컬 bare 저장소): amend 후 `git push -f origin heads/main` → `+ c628e0c...078b45e main -> main (forced update)`. `classify("git push -f origin heads/main")` → `allow`.
- 수정안: `dst = dst.removeprefix("refs/").removeprefix("heads/")` 뒤에 비교하고, 표에 `heads/main`, `HEAD:heads/master`, `refs/heads/main` 케이스를 넣는다.

**I-3. C-3: project/local scope의 `update`와 `uninstall`이 leaf 타입이 틀린 settings에서 거부하지 않고 traceback으로 끝난다.**
- 위치: `src/superclaude/utils/__init__.py:567-570`(`is_superclaude_inner_hook`이 `cmd`를 str로 가정), 호출 경로는 `cli/main.py:340-341`(uninstall)과 `:468`(update)의 `detect_scope`. preflight `_unwritable_settings`(`install_settings.py:241`)보다 먼저 실행된다.
- 무엇: project 설치의 `.claude/settings.json`에서 superclaude entry의 `command`를 `5`/`["x"]`/`null`로 바꾸거나 inner `hooks`를 `["x"]`/`{}`로 바꾸면 `update --scope project`와 `uninstall --scope project --yes`가 `TypeError: expected string or bytes-like object` traceback, exit 1. 같은 파일에 `install`과 `doctor`는 "malformed hooks section: hooks.SessionStart[0]…"로 거부하고, user scope는 세 명령 모두 거부한다.
- 왜: CHANGELOG `### Fixed`의 세 번째 항목과 Ruling C-3("기존 refusal 경로로 거부")이 update/uninstall에서는 지켜지지 않는다. 디스크는 바뀌지 않으므로 Critical은 아니다. update의 traceback은 v4.34.4에도 있었다(`TypeError: argument of type 'int' is not iterable`). uninstall은 이번에 `detect_scope`를 앞에 두면서 traceback이 그 자리로 옮겨 왔다.
- 수정안: `uninstall`과 `update`에서 `detect_scope` 전에 `_unwritable_settings`를 부르거나, `is_superclaude_inner_hook`/`is_superclaude_hook`이 str이 아닌 `command`/`_comment`와 list가 아닌 `hooks`를 False로 보게 한다. 둘 다 하는 것이 맞다. `test_malformed_hooks_shapes_are_refused_before_any_write`에 project scope의 update/uninstall과 leaf 타입을 추가한다.
- 재현: `/tmp/vfy/mkbad.py cmd_int .claude/settings.json` 뒤에 `superclaude update --scope project`.

**I-4. destructive_guard의 실행기 제거와 `find -exec` 분기에 그것만 덮는 테스트가 없다.**
- 위치: `tests/unit/test_destructive_guard.py:51-98`. 실행기 케이스가 모두 `rm`으로 끝나, 이름을 모르는 명령에 쓰는 rm 그물망(`_rm_safety_net`)이 대신 잡는다.
- 무엇: `_command_words`의 `elif base in _WRAPPERS:`를 `elif False:`로 바꿔도(M5) 131개 모두 녹색이다. 그 상태에서 `sudo git push -f origin main`, `timeout 5 git push --force origin master`, `sudo sh -c 'rm -rf /'`, `xargs -0 bash -c 'rm -rf $HOME'`가 allow가 된다. `find` 분기를 끄면(M6) `find . -exec git push -f origin main \;`, `find . -exec sh -c 'rm -rf /' \;`가 allow다.
- 수정안: 표에 위 6개를 deny로 추가한다. 보안 parser의 회귀를 막을 장치다.

### Minor

- m-1 `destructive_guard.py:132-134`: `rm -rf ${HOME:?}/`, `rm -rf /./*`, `rm -rf$IFS/`는 옛 guard와 새 guard 모두 통과시킨다(기존 공백). `${HOME:?}`는 흔한 안전 관용구라 집합에 넣을 만하다.
- m-2 `destructive_guard.py:621`: force push의 dst가 `$BRANCH`나 `"$(git branch --show-current)"`처럼 정해지지 않은 값이면 allow다. `HEAD`처럼 ask로 두는 편이 규칙과 맞다.
- m-3 `test_runner_hook.py:240-249`: 오래된 lock을 넘겨받을 때 두 hook이 함께 오래된 lock을 보면, B의 `unlink`가 A가 새로 만든 lock을 지울 수 있다(suite 두 개가 동시에 돎). 120 s 뒤 경계에서만 생긴다.
- m-4 `install_inventory.py:357-361`: "Kept 3 file(s)" 목록에 디렉터리 `sub`가 섞인다. "file(s) or folder(s)"로 쓰거나 디렉터리 뒤에 `/`를 붙인다.
- m-5 `docs/plans/review-fixes-ajitta-2026-11-28.md:219`: Deviations의 "T-8"은 Task 8을 뜻하는데, `T-`는 발견 ID(T-1..T-4)의 접두어다. "Task 8"로 고친다.
- m-6 Claim 5의 "doctor says not installed": doctor는 그런 문구를 출력하지 않고, 빈 scope와 같은 "3/5 checks failed", exit 1을 낸다. 동작은 맞고 주장 문구만 느슨하다.

## 뮤테이션 결과

각 변이는 한 줄을 바꾸고, 덮는 테스트 파일만 `-x`로 실행한 뒤 `git checkout -- <file>`로 되돌렸다(드라이버 `/tmp/vfy/mutate.py`). 마지막에 `git status`는 clean이었다.

| ID | 되돌린 수정 | 결과 | 처음 빨갛게 된 테스트 |
|---|---|---|---|
| M1 | C-3 preflight `problem = None` | 빨강 | `test_malformed_hooks_shapes_are_refused_before_any_write[[]-install]` |
| M2 | C-4 install이 commands/sc의 미출하 .md 전부 삭제 | 빨강 | `test_install_keeps_user_file_never_shipped_in_commands_sc[True]` |
| M3 | C-4 uninstall이 commands/sc 전부 삭제 | 빨강 | `TestUninstallKeepsTheUsersCommands::test_user_file_survives_and_is_named` |
| M4 | `has_install`: commands/sc 디렉터리만 있으면 설치 | 빨강 | `test_uninstall_leaves_no_phantom_install_behind_the_users_commands[user]` |
| M5 | guard 실행기 제거 끔 | **녹색(생존)** | 없음 → I-4 |
| M6 | guard `find -exec` 분기 끔 | **녹색(생존)** | 없음 → I-4 |
| M7 | heredoc→sh 본문 판정 끔 | 빨강 | `test_classify[bash <<EOF\nrm -rf /\nEOF-deny]` |
| M8 | test_runner `path_in_project` 검사 제거 | 녹색(생존) | `_dirs_up_to_project_root`가 같은 경계를 이중으로 지켜 동작은 유지된다. 결함 아님 |
| M9 | lookup이 project root를 넘어감 | 빨강 | `test_parent_makefile_does_not_run[git-above]` |
| M10 | lock 없음 | 빨강 | `test_test_runner_skips_when_lock_held` |
| M11 | Makefile `SHA ?=` | 빨강 | `test_ci_ignores_an_exported_sha` |
| M12 | release가 plain `make ci` 호출 | 빨강 | `test_release_passes_its_sha_to_ci` |
| M13 | ci 뒤 origin/master 재확인 삭제 | 빨강 | `test_release_passes_its_sha_to_ci` |
| M14 | master 브랜치 가드 삭제 | 빨강 | `test_release_guard_blocks[not-master]` |
| M15 | HEAD==origin/master 가드 삭제 | 빨강 | `test_release_stops_when_origin_master_moved_during_ci` |
| M16 | ci의 비 origin SHA 거부 삭제 | 빨강 | `test_ci_refuses_to_dispatch_for_a_sha_that_is_not_origin_master` |
| M17 | hooks.json `PostToolUseFailure` 등록 이름 변경 | 빨강 | `test_loop_guard_registered_on_post_tool_use_failure` |
| P1 | README 배지만 4.34.3(심기) | 빨강 | `test_readme_versions_all_match_pyproject` |

## 패치워크 감사

처음 읽는 사람의 눈으로 최종 상태를 읽었다.

**P-1(가장 심함). `--through` spec 지적 규칙이 세 곳에 거의 같은 문장으로 있고, 테스트가 그 세 사본을 강제한다.** `commands/intent.md:20` Run 단계, `commands/review.md:22` Spec gate, `core/rules/RULES_DOCS.md:80`이 "fix the Critical and Important ones in one fix round … approved-for-plan when no Critical finding remains … remains after one fix round … left to the user"를 반복한다. review.md 안에서도 `--through`가 Process 단계(:20), Spec gate(:22), `<never>`(:72) 세 번 나온다. context_loader에서 `/sc:intent` 프롬프트는 intent.md와 함께 RULES_DOCS.md도 같은 trigger(`context_loader.py:193`)로 불러오고, review.md는 Run 단계에서 Skill로 들어온다. 그래서 한 `--through` 세션에 세 사본이 모두 실린다. 로딩에 필요한 것은 행동이 일어나는 review.md 한 곳과 intent.md의 참조 하나다. `test_docs_ssot_guards.py:835-881`의 `_THROUGH_SPEC_ANCHORS` + 위치별 `_THROUGH_SPEC_VERBS`는 세 곳이 같은 구절을 갖도록 고정하는 phrase-list 테스트다. 다시 쓰면:
- review.md Spec gate는 그대로 둔다(규칙의 단일 원본).
- intent.md Run: `spec review findings → /sc:review's Spec gate rule for a --through run;`
- RULES_DOCS.md:80: 덧붙인 둘째 문장을 지운다(이 줄은 게이트가 있다는 것만 말한다).
- 테스트: review.md Spec gate에 `--through` 절이 있는지, intent.md Run이 "Spec gate"를 가리키는지만 확인한다.

**P-2. 문장 전체를 고정하는 테스트.** `test_review_bounds_allow_the_through_fix_round`(:884)는 `<never>`의 두 문장을 글자 그대로 고정한다. `test_task_cleanup_states_the_checklist_case`(:899)는 세 구절을 고정한다. `test_no_subprocess_writes_discarded_claim`(:794)은 네 파일이 모두 `", so it is the single writer of each output file"`를 담도록 강제하고, implement.md 한 문장을 고정한다. 문구를 다듬기만 해도 빨갛게 되고, 네 곳의 사본이 갈라지지 못하게 묶는다. 다시 쓰면: 부정 검사("writes discarded" 없음)만 남기고, 긍정 쪽은 `RULES_DELEGATION.md` Write-Return 한 곳에 "single writer"가 있는지만 본다. 명령 gotcha 세 곳은 이미 `(full rule: core/rules/RULES_DELEGATION.md)`로 참조하므로 그 문장을 반복할 필요가 없다.

**P-3. CHANGELOG [Unreleased]가 개발 기록처럼 읽힌다.** 13행(commands/sc, 약 170단어)은 "This reverses the 4.27.1 behaviour … on the premise that …"까지 쓰고, 28행(timeout)은 숫자마다 "was"를 붙이며, 30행(destructive_guard, 약 150단어)은 parser 동작을 나열한다. 13행을 다시 쓰면:
> - `install`, `update` and `uninstall` keep files in `commands/sc/` that SuperClaude never shipped and list them; they remove only command files a release shipped there (retired ones such as `spawn.md` included). `verify-drift` lists such files apart from drift, and a `commands/sc/` holding only your files is not an install.

30행을 다시 쓰면:
> - `destructive_guard` judges each command of a Bash line (quotes, `;`/`&&`/`|`/newlines, launchers, `sh -c`): it blocks recursive forced `rm` of `/`, `/*`, `~` or `$HOME` and any `--no-preserve-root`, blocks a force push only when its destination is `main` or `master` (`+main` included), asks on a force push with no branch, and ignores quoted mentions.

**P-4. 리뷰 이력 서술이 남은 곳(경미).** `scripts/memory_staleness.py:7-9`("It used to go to stderr, which nobody sees"), `scripts/session_init.py:65-68`("so every session start paid the full ten seconds again"), `test_version_consistency.py`의 docstring("when one read 4.34.40"). 규칙만 남기고 과거 서술은 커밋 메시지로 보낸다. 리뷰 ID 태그는 `src/`에 남아 있지 않다(`21e228b5`).

**P-5. destructive_guard의 목록 누적.** `_WRAPPERS`(22개)와 `_PASSIVE`(40여 개)는 사례마다 한 줄씩 늘고, I-1은 그 목록 바깥에서 생겼다. I-1 수정안을 쓰면 새 실행기마다 항목을 더할 필요가 없다.

모순 기록: C-4 Ruling의 "이력 이름으로 제한"과 구현의 `RETIRED_COMMAND_FILES`는 Deviations C-4와 이력 일치 테스트가 설명한다. 그 밖에는 m-5뿐이다.

## 판단 보류

- H-8 prettier `.cmd`와 Windows `taskkill /T`: Windows가 없어 단위 테스트만 봤다.
- H-2: Bash 비정상 종료가 어느 이벤트로 오는지는 `claude -p` 금지로 실측하지 않았다.
- H-6: 실제 세션에 보이는지는 출력 형태만 확인했다.
- I-1 범위: ssh/docker/kubectl은 원격·컨테이너 파일을 지운다. 보호 대상인지는 소유자가 정한다. 옛 guard가 막았고 Claim 8이 ssh를 처리한다고 하므로 Important로 두었다.
- Canary 결과는 보지 않았다(조정자 실행 중).
