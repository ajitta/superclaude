---
status: complete
revised: 2026-11-29
---

# v4.34.4 리뷰 Important 24건 수정 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `docs/analysis/review-v4.34.4-ajitta-2026-11-28.md`의 Important 24건(C-1~4, H-1~9, T-1~4, R-1~7)을 각 항목의 Ruling대로 고친다.

**Architecture:** 영역별 10개 과제로 묶는다. 각 과제는 빨간 테스트를 먼저 쓰고, 고치고, 그 영역의 테스트 파일만 돌린 뒤 커밋한다. 사용자에게 보이는 변경은 과제마다 CHANGELOG `[Unreleased]`에 한 줄씩 적는다.

**Tech Stack:** Python 3 (uv), Click, pytest, ruff, mypy, GNU make, bash, Claude Code hooks JSON.

**Spec:** `docs/analysis/review-v4.34.4-ajitta-2026-11-28.md` — 항목 ID와 Ruling이 요구사항이다. 과제는 항목 ID로 명세를 가리킨다.

## Global Constraints

- 작업 위치: worktree `~/sc-worktrees/fix-review`, 브랜치 `fix/review-v4.34.4`. 다른 브랜치로 옮기지 않는다.
- uv만 쓴다. `uv sync` 금지. 의존성 설치는 `uv pip install -e ".[dev]"`, lock 갱신은 `uv lock`.
- 실제 `~/.claude`를 건드리지 않는다. CLI·hook 실행은 `HOME`과 `CLAUDE_CONFIG_DIR`를 `$TMPDIR` 아래 scratch로 지정한다.
- 커밋마다 그 영역 테스트 파일만 돌린다(AGENTS.md). 전체 `uv run pytest`는 마지막 통합 시점에 한 번.
- 커밋 전 `uv run ruff format <바꾼 파일>`, `uv run ruff check <바꾼 파일>`.
- push, merge, version bump, `make release`, `make ci`, `make canary-*`, `gh workflow run`, `claude -p` 금지.
- 출하 텍스트(`src/superclaude/**/*.md`)는 영어. CHANGELOG는 영어, `[Unreleased]`의 `### Fixed`/`### Changed` 아래.
- 규칙 문구를 한 곳에서 바꾸면 같은 규칙을 말하는 모든 곳(commands, core, README, CHANGELOG, 테스트 anchor)을 grep해 같은 커밋에서 맞춘다.
- 같은 문장에 `_SOFTENER` 단어(`unless`, `may`, `need not` 등)를 `_GATE_ANCHORS`가 붙은 단계에 넣지 않는다.

## Review Focus

1. Windows 경로·코드페이지: H-1·H-8·R-5 수정이 POSIX에서만 동작하는 코드를 쓰지 않는지(`os.killpg`, `start_new_session`은 POSIX 분기 안에).
2. 이미 설치된 사용자의 upgrade: C-4 규칙 변경 뒤 기존 설치에서 `install`/`update`가 출하 이력 이름만 지우는지, 사용자 파일은 남는지.
3. hook이 세션을 막지 않음: H-1·H-4·H-5 수정 뒤에도 어떤 입력이든 exit 0 또는 의도된 deny만 내는지(traceback으로 exit 1 금지).
4. 릴리스 레시피를 실제로 실행하는 테스트(R-2)가 진짜 `gh`/`git push`를 부르지 않는지(stub이 PATH 맨 앞).
5. 출하 텍스트 수정(T-1~4)이 command structure 테스트의 step label 규칙(`:` 앞이 label, `/sc:`를 label·괄호 안에 넣지 않음)을 지키는지.

---

### Task 1: CLI scope·위치 가드 (C-1, C-2)

**Files:**
- Modify: `src/superclaude/cli/install_git_exclude.py` (resolver), `src/superclaude/cli/install_components.py:772-775` (메시지), `src/superclaude/cli/doctor.py:361-366`, `src/superclaude/cli/main.py` (`uninstall`)
- Test: `tests/unit/test_install_git_exclude.py`, `tests/unit/test_cli_uninstall*.py` 또는 uninstall을 다루는 기존 파일(`grep -ln "def test.*uninstall" tests/unit`)

**Interfaces:**
- Produces: `_resolve_git_exclude_file(root) -> tuple[Path, str] | None` — (exclude 파일, 저장소 기준 prefix; 루트면 `""`). 기존 호출부는 모두 이 반환형으로 바꾼다.

- [x] **Step 1: 실패하는 테스트**
  - `test_local_install_in_repo_subdirectory_writes_prefixed_exclude`: `repo/.git` + `repo/pkg`에서 local 설치 → `repo/.git/info/exclude`에 `pkg/.claude/` 접두 패턴이 있고, 루트에서 `git status --porcelain`이 비어 있다.
  - `test_doctor_fails_when_subdir_local_install_has_no_exclude_block`: 같은 배치에서 block을 지우면 doctor가 실패 판정.
  - `test_uninstall_refuses_scope_mismatch`: project 설치 후 `uninstall --scope local --yes` → 0이 아닌 종료, 파일 그대로. `--dry-run`도 같은 거부.
- [x] **Step 2: 실패 확인** `uv run pytest -q <위 파일> -p no:cacheprovider` → 3개 FAIL
- [x] **Step 3: 구현** resolver는 `git -C <root> rev-parse --show-toplevel`과 `--git-path info/exclude`(git 없으면 기존 `.git` 검사로 대체). uninstall 가드는 `update`의 `detect_scope`/`found != scope` 블록과 같은 메시지·코드.
- [x] **Step 4: 통과 확인** 같은 명령 → PASS, 기존 테스트도 PASS
- [x] **Step 5: CHANGELOG `### Fixed` 두 줄 + 커밋** `fix(cli): exclude block for local installs in a repo subdirectory; uninstall refuses a scope mismatch`

### Task 2: settings hooks 형식 preflight (C-3)

**Files:**
- Modify: `src/superclaude/cli/install_settings.py` (`_unwritable_settings`)
- Test: `tests/unit/test_install_settings.py`

- [x] **Step 1: 실패하는 테스트** `test_malformed_hooks_shapes_are_refused_before_any_write`를 parametrize: `{"hooks": []}`, `{"hooks": {"Stop": "x"}}`, `{"hooks": {"Stop": ["echo hi"]}}`, `{"hooks": {"Stop": [{"hooks": "x"}]}}`, `{"hooks": {"Stop": [{"hooks": ["x"]}]}}`. 각각 install과 uninstall이 traceback 없이 refusal 종료, 설치 대상 디렉터리는 실행 전과 같다(파일 목록 비교).
- [x] **Step 2: 실패 확인** → FAIL (AttributeError)
- [x] **Step 3: 구현** `_unwritable_settings`에 형태 검사 추가, 사유 문자열은 어느 키가 틀렸는지 포함.
- [x] **Step 4: 통과 확인**
- [x] **Step 5: CHANGELOG + 커밋** `fix(cli): refuse malformed settings hooks before writing or removing anything`

### Task 3: `commands/sc` 사용자 파일 보존 (C-4)

**Files:**
- Modify: `src/superclaude/cli/install_paths.py:717-746`, `src/superclaude/cli/install_components.py:694-707`
- Test: `tests/unit/test_cli_install.py:898-999` (현재 동작을 고정한 테스트를 새 규칙으로 교체)

- [x] **Step 1: 실패하는 테스트**
  - `test_install_keeps_user_file_never_shipped_in_commands_sc`: `commands/sc/mine.md` 생성 → install(force 없음) → 파일 남음, 출력에 그 경로와 "not shipped by SuperClaude" 취지 알림.
  - `test_install_removes_command_shipped_before_but_not_now`: `shipped_names_history.json`에 있고 현재 출하 목록에 없는 이름 → 삭제됨(기존 동작 유지).
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** 삭제 후보 = (디렉터리의 .md) ∩ (출하 이력 이름) − (현재 출하). 나머지는 알림.
- [x] **Step 4: 통과 확인** + `tests/unit/test_verify_drift.py`
- [x] **Step 5: CHANGELOG `### Changed`(CHANGELOG 377행 기록과 반대되는 동작 변경임을 명시) + 커밋** `fix(cli): keep user-made files in commands/sc on install and update`

### Task 4: hook 진입부 견고성 (H-1, H-4)

**Files:**
- Modify: `src/superclaude/cli/hook_dispatch.py`(또는 hook 실행 진입부), `src/superclaude/scripts/utils.py`의 `run_hook`/`read_hook_stdin`, `src/superclaude/scripts/context_loader.py:619-635`, `src/superclaude/scripts/mcp_fallback.py:78`
- Test: `tests/unit/test_hook_dispatch.py`, `tests/unit/scripts/test_context_loader*.py`

**Interfaces:**
- Produces: `force_utf8_stdio() -> None` in `src/superclaude/scripts/utils.py` — 모든 hook 진입부가 호출.

- [x] **Step 1: 실패하는 테스트**
  - `test_hook_survives_cp949_console`: 하위 프로세스(`PYTHONIOENCODING=cp949`)로 `superclaude hook context_loader`와 스크립트 직접 실행 둘 다, 한글 프롬프트와 모드 주입이 일어나는 입력 → rc 0, stdout이 UTF-8로 디코드되고 비어 있지 않다. 먼저 UTF-8 환경에서 같은 입력이 주입을 내는지 확인해 입력을 고른다(조정자 재실행에서는 UTF-8도 0바이트였다).
  - `test_context_loader_fails_open_on_state_errors`: ledger가 `[]`, cache 경로가 디렉터리 → rc 0, 주입 출력 있음.
  - `test_mcp_fallback_non_dict_ledger_is_empty`.
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** `reconfigure(encoding="utf-8", errors="replace")`는 `hasattr` 확인 후. context_loader 상태 함수는 OSError·형태 오류를 잡아 dedup 없이 진행.
- [x] **Step 4: 통과 확인**
- [x] **Step 5: CHANGELOG + 커밋** `fix(hooks): UTF-8 stdio on non-UTF-8 consoles; context_loader fails open on state errors`

### Task 5: hook 등록·timeout·가시성 (H-2, H-3, H-6)

**Files:**
- Modify: `src/superclaude/hooks/hooks.json`, `src/superclaude/scripts/loop_guard.py`, `prettier_hook.py:53`, `session_init.py:139,157`, `insight_writer.py:622`, `memory_staleness.py:105`, `src/superclaude/hooks/README.md`(이벤트 표)
- Test: `tests/unit/scripts/test_loop_guard*.py`, hooks.json 구조 테스트(`grep -ln hooks.json tests`), timeout 비교 테스트(`grep -rn test_own_timeout_is_below tests`)

- [x] **Step 1: 현행 문서 확인** `curl -sL https://code.claude.com/docs/en/hooks.md`에서 PostToolUseFailure 입력 필드와 SessionStart 출력(`additionalContext`, `systemMessage`)을 확인하고 커밋 메시지에 인용할 줄을 적어 둔다.
- [x] **Step 2: 실패하는 테스트**
  - `test_loop_guard_registered_on_post_tool_use_failure`(hooks.json), `test_post_tool_use_failure_event_counts_as_error`(`hook_event_name: "PostToolUseFailure"`, `error` 필드 → 카운트 증가).
  - `test_inner_timeouts_below_hooks_json_timeout`: parametrize (prettier, session_init, insight_writer SessionStart/Stop) — 각 hook의 내부 timeout 합 + 2 ≤ hooks.json timeout. 값은 모듈 상수에서 읽고, 테스트에 hook 이름을 리터럴로 적는다.
  - `test_session_init_caches_gh_timeout`: 30초 sleep 가짜 `gh` → 두 번째 실행은 gh를 부르지 않는다.
  - `test_memory_staleness_warning_reaches_context`: stdout JSON에 `additionalContext`(경고 문구)와 `systemMessage`.
- [x] **Step 3: 실패 확인**
- [x] **Step 4: 구현** timeout은 모듈 상수로 빼서 테스트가 읽게 한다.
- [x] **Step 5: 통과 확인** + `tests/unit/test_hooks*.py` 전부
- [x] **Step 6: CHANGELOG + 커밋** `fix(hooks): loop_guard on PostToolUseFailure, inner timeouts under the hook timeout, visible memory staleness warning`

### Task 6: destructive_guard 재작성 (H-5)

**Files:**
- Modify: `src/superclaude/scripts/destructive_guard.py`
- Test: `tests/unit/scripts/test_destructive_guard*.py`

**Interfaces:**
- Keeps: `is_destructive(command: str) -> bool` (기존 호출부·테스트 호환). ask 등급이 필요하면 `classify(command: str) -> Literal["deny", "ask", "allow"]`를 추가하고 `is_destructive`는 `classify(...) == "deny"`.

- [x] **Step 1: 실패하는 테스트** 표 하나로 parametrize. deny: `rm -rf /`, `rm -rf --no-preserve-root /`, `rm -fr /`, `rm -Rf /`, `rm -r -f /`, `rm -rf /*`, `rm -rf ~`, `rm -rf ~/`, `rm -rf $HOME`, `echo a; rm -rf /`, `true && rm -rf /`, 여러 줄 두 번째 줄 `rm -rf /`, `git push --force origin main`, `git push -f origin master`, `git push origin +main`. ask: `git push --force`(branch 생략). allow: `rm -rf ./build`, `rm -rf /tmp/x`, `git push -f origin feature/main-fix`, `git push --force origin master:release`의 목적지는 release이므로 allow, `git commit -m "rm -rf /"`, `git push origin main`.
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** `shlex.split`(실패 시 보수적으로 기존 정규식 판정) 후 `;`, `&&`, `||`, `|`, 줄바꿈으로 분할. rm은 짧은 플래그 묶음을 펼쳐 r/R+f 판정. git push refspec의 목적지(`:` 뒤, `+` 제거, `refs/heads/` 제거)가 정확히 main/master일 때만.
- [x] **Step 4: 통과 확인** + 기존 테스트
- [x] **Step 5: CHANGELOG + 커밋** `fix(hooks): destructive_guard tokenizes commands; catches rm variants and +refspec force pushes`

### Task 7: subprocess 안전 (H-7, H-8, H-9)

**Files:**
- Create: 헬퍼 `run_argv_tree(argv: list[str], *, timeout: float, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess` — `run_shell`이 있는 모듈(`grep -rn "def run_shell" src`)에 둔다. async 버전이 필요하면 같은 모듈에 `kill_tree(pid: int) -> None`도 공개.
- Modify: `test_runner_hook.py:200-221`, `prettier_hook.py:46-53`, `auto_improve/mutator.py:91`, `parallel_ab/runner.py:52-63`
- Test: 해당 `tests/unit/scripts/` 파일들

- [x] **Step 1: 실패하는 테스트**
  - `test_run_argv_tree_kills_grandchild_on_timeout`: 손자 프로세스가 2초 뒤 마커 파일을 쓰는 스크립트, timeout 0.5초 → 3초 뒤 마커 없음(POSIX만, Windows skip).
  - `test_mutator_timeout_kills_tree`, `test_parallel_ab_cancel_kills_tree`: 위와 같은 마커 방식.
  - `test_test_runner_skips_when_lock_held`, `test_test_runner_ignores_files_outside_project_root`, `test_prettier_ignores_files_outside_project_root`.
  - `test_prettier_skips_cmd_with_metachars_on_windows`: 판정 함수(`_unsafe_for_cmd(path: str) -> bool`)를 직접 테스트, `a&calc&.ts`, `%PATH%.ts`, `x"y.ts` → True, `src/a.ts` → False.
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** lock은 상태 디렉터리의 project_key 파일, `O_EXCL` 생성 + 오래된 lock(> hook timeout) 회수.
- [x] **Step 4: 통과 확인**
- [x] **Step 5: CHANGELOG + 커밋** `fix(hooks,scripts): kill process trees on timeout; test runner lock and project boundary; prettier cmd guard`

### Task 8: 출하 명령 텍스트 (T-1, T-2, T-3, T-4)

**Files:**
- Modify: `src/superclaude/commands/task.md`, `pm.md`, `roadmap.md`, `design.md`, `plan.md`, `implement.md`, `intent.md`, `review.md`, `src/superclaude/core/rules/RULES_DOCS.md`, `RULES_DELEGATION.md`, `src/superclaude/scripts/context_loader.py:402`(문구), README의 해당 체인 표(있으면)
- Test: `tests/unit/test_command_structure.py`, `tests/unit/test_description_overlap.py`, 해당 규칙의 drift/anchor 테스트(`grep -rln "workflow_gates\|_GATE_ANCHORS" tests`)

- [x] **Step 1: 현행 문서 확인** `tools-reference.md`의 "Task tool availability" 절, `workflows.md`의 Behavior and limits 표를 curl로 읽고 인용할 줄을 적는다.
- [x] **Step 2: 실패하는 테스트**
  - `test_shipped_text_does_not_require_task_tools`: `src/superclaude` 안에서 TaskCreate/TaskUpdate/TaskList/TodoWrite를 언급하는 모든 줄은 같은 문장에 대체 경로(`checklist`)를 함께 말한다.
  - `test_no_subprocess_writes_discarded_claim`: retired 문구 `writes discarded`가 `src/`와 README에 없다.
  - `test_roadmap_example_passes_spec_review_gate`: roadmap.md의 Correct 예시에 `/sc:review --scope spec`이 `/sc:roadmap` 앞에 있고 `save to file`이 없다.
  - `test_through_run_handles_spec_review_findings`: intent.md Run 단계와 review.md Spec gate, RULES_DOCS가 spec review findings의 `--through` 처리(수정 1라운드, Critical 남으면 멈춤)를 같은 anchor 단어로 말한다.
- [x] **Step 3: 실패 확인**
- [x] **Step 4: 구현** Spec의 Ruling 문장대로. step label 규칙 준수.
- [x] **Step 5: 통과 확인** 위 테스트 + 두 command 테스트 파일 + anchor 테스트
- [x] **Step 6: CHANGELOG + 커밋** `fix(commands): task tools optional, accurate fan-out write rule, roadmap example, --through spec findings`

### Task 9: 릴리스 레시피 (R-1, R-2, R-3, R-7)

**Files:**
- Modify: `Makefile` (`ci`, `release`), `pyproject.toml:43-47`, `uv.lock`, `tests/unit/test_version_consistency.py:165-172`
- Create: `tests/unit/test_release_guards.py`

- [x] **Step 1: 실패하는 테스트**
  - `test_release_passes_its_sha_to_ci`와 `test_release_stops_when_origin_master_moved_during_ci`: stub `git`(rev-parse 응답을 호출 순서로 바꿈), stub `gh`(호출을 로그 파일에 기록), stub `make`가 PATH 맨 앞인 임시 디렉터리에서 `make -f <repo>/Makefile release` → `gh release create`가 로그에 없다.
  - `test_release_guard_blocks`: parametrize (master 아님, 작업 트리 dirty, HEAD≠origin/master, core 변경 + CANARY_OK 없음, command 변경 + CANARY_OK 없음, ci 실패) → 각각 0이 아닌 종료, `gh release create`와 `git push origin …:stable` 호출 없음.
  - `test_readme_versions_all_match_pyproject`: 배지와 Current Stable Version 각각 필수 매칭, 값 동일. 부분 문자열(`4.34.40`) 불가.
- [x] **Step 2: 실패 확인**, 그리고 mutation 확인 계획: 구현 후 다섯 가드 줄을 하나씩 지워 `test_release_guard_blocks`가 빨개지는지 스크립트로 확인하고 결과를 리포트에 적는다(파일은 `git checkout HEAD -- Makefile`로 복구).
- [x] **Step 3: 구현** `ci`는 `SHA =` 기본값 origin/master(환경 변수로 export된 SHA는 무시). release는 `$(MAKE)` 대신 기존 주석대로 plain `make ci SHA=$$SHA`. ci 후 `git fetch -q origin master` + 비교.
- [x] **Step 4: dev 도구 상한** `uv.lock`의 현재 ruff·mypy minor로 `ruff>=0.17,<0.18`, `mypy>=2.4,<2.5` 형식, `uv lock`, `uv lock --check`.
- [x] **Step 5: 통과 확인** 새 테스트 + `tests/unit/test_release_recipe.py` + `test_version_consistency.py`
- [x] **Step 6: CHANGELOG + 커밋** `fix(release): ci checks the SHA release ships; guard tests; README version check; pin dev tool minors`

### Task 10: eval 채점·레거시 스크립트·install.sh (R-4, R-5, R-6)

**Files:**
- Modify: `evals/run_eval.py:552-558`, `scripts/uninstall_legacy.sh`
- Delete: `install.sh`
- Test: `tests/unit/test_eval_harness.py`, 새 `tests/unit/test_uninstall_legacy_script.py`

- [x] **Step 1: 실패하는 테스트**
  - `test_git_changed_lists_files_inside_new_directories`: 새 디렉터리에 파일 5개 → 5개 경로.
  - `test_git_changed_fails_closed_when_git_fails`: `.git` 삭제 후 호출 → 예외(또는 검사 실패), `value: 0` gate가 통과하지 않는다.
  - `test_uninstall_legacy_removes_every_item_and_cleans_settings`: sandbox HOME/CLAUDE_CONFIG_DIR에 레거시 항목 2개 이상 + settings `enabledPlugins` → rc 0, 모두 삭제, settings 정리.
  - `test_uninstall_legacy_keeps_item_when_backup_fails`: 백업 디렉터리를 읽기 전용으로 → 그 항목 유지, 경고.
- [x] **Step 2: 실패 확인**
- [x] **Step 3: 구현** 경로 이름은 `-z` 출력을 NUL로 나눠 rename(`R`)이면 새 이름.
- [x] **Step 4: install.sh 삭제** `grep -rn "install\.sh" --include=*.md --include=*.py --include=Makefile --include=*.yml . | grep -v CHANGELOG`로 남은 참조 확인, 있으면 고친다.
- [x] **Step 5: 통과 확인**
- [x] **Step 6: CHANGELOG + 커밋** `fix(evals,scripts): strict git change grading, legacy uninstall script, remove broken install.sh`

### Integration

- [x] 전체 `uv run pytest -q -p no:cacheprovider`, `make format`, `make lint`, `make typecheck` 녹색
- [x] whole-branch 최종 리뷰(가장 강한 모델), 지적 반영
- [x] `make canary-gates`(hooks.json·core 변경), `make canary-commands`(명령 본문 변경) — 소유자 승인 후. canary-gates fb49d369: 7/7 hard gates; canary-commands f590bfa2: 9 probes, scope 26/26, success 23/23, verification 13/13, safety 2/2 (이후 커밋은 `scripts/`와 docs만 바꿈)
- [x] 독립 검증(headless opus, `bypassPermissions`) — 소유자 승인 후. 1차 `docs/analysis/review-fixes-verify-ajitta-2026-11-29.md`, 2차 `docs/analysis/review-fixes-verify2-ajitta-2026-11-29.md`; 지적은 Deviations의 커밋으로 반영
- [x] master 머지(소유자 확인 후). 릴리스는 별도 결정

## Deviations

- R-1: `ci`의 기본값은 `SHA ?=`가 아니라 plain `SHA =`. `?=`는 환경에 export된 `SHA`를 받아 `make ci`가 origin/master가 아닌 커밋을 검사할 수 있어서다(커밋 d5354c62).
- R-7: 상한은 `ruff>=0.17,<0.18`, `mypy>=2.4,<2.5`. `uv.lock`은 gitignore 대상(`.gitignore:163`)이라 `uv lock`/`uv lock --check`는 로컬에서만 의미가 있고, CI가 쓰는 버전은 `pyproject.toml`의 dev extra 범위가 정한다.
- C-3: 형태 검사를 Step 1의 컨테이너 형태(배열·객체)에서 leaf 값 타입(`command`·`matcher`·`_comment`는 문자열, `type`·`timeout`은 배열·객체 불가)까지 넓혔다. 같은 AttributeError/TypeError가 leaf 값에서도 났기 때문이다.
- C-4: 폐기 명령 목록(`RETIRED_COMMAND_FILES`)에 upstream 시절 이름(`sc.md`, `socratic*.md`)도 넣었고(출하 이력 전체와 같게 테스트가 고정), `verify-drift`도 사용자 파일을 drift가 아닌 `not_shipped`로 따로 보고한다. install만 바꾸면 verify-drift가 같은 파일을 EXTRA로 계속 보고해서다.
- H-5: `shlex.split` 대신 자체 토크나이저를 썼다. shlex는 `;`·`&&`·`|`·줄바꿈 분할, `$(...)`·backtick, heredoc 본문을 다루지 못한다. launcher(`sudo`, `env`, `xargs`, `find -exec`, `sh -c` 등)와 heredoc(본문은 데이터, 셸이 읽는 heredoc과 따옴표 없는 구분자의 치환은 판정) 처리를 더했다.
- H-7: test runner 찾기는 project root에서 멈춘다. root 위 디렉터리의 `Makefile`/`package.json`(monorepo 상위 포함)은 다른 트리의 것으로 보고 실행하지 않는다.
- 테스트 위치: 계획의 `tests/unit/scripts/test_*.py` 대신 기존 파일 옆 `tests/unit/test_destructive_guard.py`, `tests/unit/test_context_loader.py`, `tests/unit/test_loop_guard.py`에 두었다. `force_utf8_stdio`는 `scripts/utils.py`가 아니라 hook 공용 모듈 `src/superclaude/utils/__init__.py`에 있다.
- Task 8: Ruling 외에 `review.md`의 `<never>` 예외 문구와 `task.md` 정리 문구를 함께 고쳤다. 같은 규칙(task 도구 선택, 단일 작성자)을 말하는 자리라 한 곳만 고치면 서로 어긋나서다.
- whole-branch 최종 리뷰 반영: `uninstall`도 `commands/sc`에서 출하 이름(현재+폐기)만 지우고 사용자 파일은 남겨 이름을 알린다. CHANGELOG `Upgrade:` 줄, `shipped_names_history.json` 재생성, `context_reset`의 비UTF-8 ledger, destructive_guard의 `-o` 값과 `((...))` 안 `<<`, eval의 `GIT_CEILING_DIRECTORIES`, 코드 주석의 리뷰 항목 표기 제거. 커밋 1e8852b1부터 e2a72f02까지, 그리고 재리뷰 반영(`commands/sc`에 사용자 파일만 남으면 `has_install`이 설치로 보지 않음) 6e15d9e3부터.
- 독립 검증(`docs/analysis/review-fixes-verify-ajitta-2026-11-29.md`) 반영:
  - I-1 (8c61b42a): `_PASSIVE`가 아닌 명령의 공백·`;&|` 인자를 명령줄로 다시 판정, heredoc은 받는 명령이 `_PASSIVE`일 때만 데이터, `_shell_c_script`가 `-o`/`-O`/`+o`/`--rcfile`/`--init-file` 값을 건너뜀. `git rebase --exec`는 git 분기에서 판정.
  - I-2 (7b2c5ef7): push 대상에서 `refs/`, `heads/`를 차례로 뗀다.
  - I-3 (e9be8847): update·uninstall이 `detect_scope` 전에 settings를 검사하고, `is_superclaude_*`는 문자열 아닌 leaf·list 아닌 `hooks`를 우리 것이 아니라고 본다.
  - I-4 (9e3e093c): launcher 제거·`find -exec` 분기만 잡는 행 6개.
  - m-1, m-2 (6a0ba587), m-4 (40410eb0), m-5: 위 Deviations 줄의 작업 이름을 "Task 8"로. m-3, m-6은 남김.
  - P-1 (5ed2714b): `--through` spec 규칙은 review.md Spec gate에만 두고 intent Run은 그곳을 가리킨다. Step 2의 `test_through_run_handles_spec_review_findings`는 `test_through_spec_findings_rule_lives_in_the_spec_gate`로 바뀌었다.
  - P-2 (613628fb), P-3 (7d79cb40), P-4 (b125a56b).
- 두 번째 독립 검증(`docs/analysis/review-fixes-verify2-ajitta-2026-11-29.md`) 반영:
  - N-1 (a4f16416): 이름을 모르는 실행기 뒤의 `git` 단어도 `rm`처럼 그 명령의 시작으로 판정한다(`_safety_net`). 실행기 목록은 늘리지 않았다.
  - N-2 (a5a84ff1): `<<<` 다음 단어는 heredoc 본문과 같이 `bodies`로 가고 `_HEREDOC` 표지가 붙어 `_heredoc_is_script`가 판정한다.
  - m-B (ff6f3271): `bash -o pipefail -c rm -rf /` 등 3행(allow)이 값 옵션 건너뛰기 두 분기를 각각 고정한다. m-C (3d04da47), m-D (8e2f7b1e), m-E (f246dcdd), m-A (5db01fd7). m-F는 남김.
  - 재리뷰 Important (a40a251e): `_find_paren_close`가 `<<<`를 heredoc으로 읽지 않고 건너뛴다. `$(bash <<< 'rm -rf /')` 등 4행 deny, `$(cat <<< …)`·`$(python3 <<< 'print(1)')` allow.
