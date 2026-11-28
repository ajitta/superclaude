---
status: complete
revised: 2026-11-28
---

# v4.34.4 전체 리뷰: Important 24건

대상: master de70a103 (= v4.34.4 + 문서 커밋 2개). 읽기 전용 리뷰어 4명이 영역을 나눠 읽었다(CLI, hooks·scripts, 출하 명령 텍스트, 테스트·릴리스 도구). 게이트는 녹색이었다: `uv run pytest` 3837 passed / 3 skipped, `make lint`, `make typecheck`. Critical은 0건이다. 아래 Important 24건을 수정 범위로 삼고, Minor는 맨 끝 목록에만 남긴다.

각 항목은 결함, 근거(file:line), 재현 여부, 수정 결정(Ruling) 순서다. Ruling은 리뷰 직후 조정자가 정했고, 수정 계획 `docs/plans/review-fixes-ajitta-2026-11-28.md`가 이를 따른다.

## CLI (`src/superclaude/cli/`, `utils/`)

**C-1. 저장소 하위 디렉터리의 local 설치가 exclude 없이 성공한다.** `install_git_exclude.py:245-246` `_resolve_git_exclude_file`은 `<root>/.git`이 없으면 None을 돌려주고, `install_components.py:772-775`는 "Not a git repository (skipping exclude setup)"를 찍고 성공한다. `doctor.py:361-366`도 같은 경로로 healthy다. 반면 `main.py:234` 힌트와 `install_interactive.py:27` `_has_git`은 상위로 올라가 git을 찾고 `--scope local`을 권한다. 재현: `repo/pkg`에서 `install --scope local` → 루트 `git status`에 untracked 81개, doctor healthy.
Ruling: `git rev-parse --show-toplevel`/`--git-path info/exclude`로 둘러싼 저장소를 찾고, 하위 디렉터리면 패턴 앞에 저장소 기준 prefix(`pkg/.claude/...`)를 붙여 block을 쓴다. doctor는 같은 resolver로 block을 검사해 없으면 실패로 판정한다. git 실행 파일이 없거나 저장소 밖이면 지금처럼 건너뛰되 메시지를 사실대로("No enclosing git repository") 쓴다.

**C-2. `uninstall`에 scope 불일치 가드가 없다.** `update`는 `main.py:448-458`에서 `detect_scope`로 거부하지만 `uninstall`(`main.py:295-`, `install_inventory.py:261`)은 검사하지 않는다. 재현: 커밋된 project 설치에서 `uninstall --scope local --yes` → tracked 79개 삭제, `settings.json` hook 14개와 `CLAUDE.md` import는 잔존, 출력 "0 failed".
Ruling: `update`와 같은 `found != scope` 가드를 `uninstall_all` 앞에 둔다(dry-run 포함). 메시지와 종료 코드는 `update`의 것을 따른다.

**C-3. 형식이 틀린 `hooks` 값에서 traceback이 나고 중간 상태가 남는다.** `install_settings.py:459` `_strip_retired_hooks`(hooks가 dict라고 가정), `:335`, `:403`(entry가 dict라고 가정), `install_components.py:550-555`(JSONDecodeError/OSError만 잡음), `install_inventory.py:527`. `_unwritable_settings`는 최상위 object 여부만 본다. 재현: `{"hooks": []}` 또는 `"Stop": ["echo hi"]` → install은 복사 후 AttributeError, uninstall은 콘텐츠 삭제 후 rc=1.
Ruling: preflight(`_unwritable_settings`)가 `hooks`는 dict, 각 값은 list, 각 entry는 dict, entry의 `hooks`는 list of dict인지 확인하고, 아니면 기존 refusal 경로로 거부한다. 쓰기·삭제 전에 멈추므로 중간 상태가 없다.

**C-4. 일반 `install`이 `commands/sc/`의 사용자 파일을 묻지 않고 지운다.** `install_paths.py:717-746`, `install_components.py:694-707`. 메시지는 "this release no longer ships"로 원래 superclaude 파일이었던 것처럼 들린다. `verify-drift`는 EXTRA로 보고 `update`를 권하는데 `update`가 그 파일을 지운다. 현재 동작을 고정하는 테스트: `test_cli_install.py:898-999`. CHANGELOG 377행이 "only SuperClaude writes"라며 의도로 기록했다.
Ruling: 지우는 대상을 과거에 출하한 이름(`shipped_names_history.json`에 있는 이름)으로 제한한다. 이력에 없는 파일은 남기고 경로를 출력하는 알림만 띄운다. 기존 테스트는 새 규칙으로 바꾸고, CHANGELOG에 동작 변경을 적는다.

## Hooks·scripts (`src/superclaude/hooks/`, `scripts/`)

**H-1. 비 UTF-8 코드페이지(cp949·cp1252)에서 hook 입출력이 깨진다.** 저장소에 stdio `reconfigure`가 없다. `context_loader.py`(예: 835 `print(content)`), `session_init.py:214`, `insight_writer.py:562,855`, `utils.read_hook_stdin`. 리뷰어 재현: 스크립트를 `PYTHONIOENCODING=cp949`로 직접 실행 → UnicodeEncodeError rc=1, 한글 프롬프트는 디코드 실패로 주입 0. 조정자가 `superclaude hook context_loader` 경로로 재실행했을 때는 rc=0이었지만 UTF-8에서도 출력이 0바이트여서 결론이 나지 않았다(미확정).
Ruling: hook 진입부(`hook_dispatch`가 hook을 부르기 직전, 스크립트 직접 실행 경로 포함)에서 `sys.stdin/stdout/stderr`를 `reconfigure(encoding="utf-8", errors="replace")`한다. 회귀 테스트는 `PYTHONIOENCODING=cp949` 하위 프로세스로 한글·이모지 입출력을 확인하며, 수정 전 실패를 먼저 보인다.

**H-2. `loop_guard`가 실패를 기록하지 못한다.** `loop_guard.py:87-103,121-136`은 PostToolUse 응답에서 `exit_code`/`is_error`/`error`를 찾는데, `hooks.json`은 PostToolUse에만 등록했다. 현행 hooks 문서: PostToolUse는 성공 후, `PostToolUseFailure`는 실패 후 실행된다(조정자 확인). 테스트는 `{"exit_code":1}`을 직접 넣어 통과한다.
Ruling: `hooks.json`에 `PostToolUseFailure`(기존 matcher와 같은 도구)로 loop_guard를 등록하고, 그 이벤트는 무조건 실패로 기록한다. 기존 휴리스틱은 PostToolUse에 그대로 둔다(Bash 비정상 종료가 어느 이벤트로 오는지 실측이 없으므로).

**H-3. 내부 subprocess timeout이 `hooks.json` timeout과 같거나 길다.** `prettier_hook.py:53` 30초 vs 30초, `session_init.py:139,157` git 5초 + gh 10초 vs 10초, `insight_writer.py:622` git status 5초 vs SessionStart 5초, Stop은 git status 최대 2회 vs 10초. 재현: 30초 sleep 가짜 `gh` → 두 번 모두 10초 소진, cache 미생성.
Ruling: 각 hook의 내부 timeout 합이 `hooks.json` timeout보다 최소 2초 짧게 한다. session_init은 gh 시간 초과도 cache에 기록한다. `test_own_timeout_is_below_the_hooks_json_timeout`을 이 hook들로 일반화한다.

**H-4. `context_loader`만 fail-open이 아니다.** `context_loader.py:619-635` `get_loaded_contexts`/`mark_as_loaded`, `mcp_fallback.py:78`. 재현: ledger `[]` → AttributeError rc=1, cache 경로가 디렉터리 → IsADirectoryError, stdout 0바이트.
Ruling: 상태 I/O 오류와 형태가 틀린 ledger는 dedup 없이 계속 진행한다(주입은 출력). `_load_fallback_data`는 dict가 아니면 빈 dict로 본다.

**H-5. `destructive_guard`의 차단 패턴이 위험한 형태를 놓치고 무관한 것을 막는다.** `destructive_guard.py:58-62`. 조정자 재현: `rm -rf --no-preserve-root /`, `rm -fr /`, `rm -rf ~`, `git push origin +main`은 False, `git push -f origin feature/main-fix`는 True. 리뷰어는 `rm -Rf /`, `rm -r -f /`, `rm -rf /;`, `&&` 뒤, 여러 줄, branch 없는 `git push --force`, `master:release` 오탐도 보고했다.
Ruling: rm은 셸 토큰화 후 플래그 묶음을 정규화해 재귀+강제 여부와 대상(`/`, `/*`, `~`, `~/`, `$HOME`)을 판정하고, `;`, `&&`, `||`, `|`, 줄바꿈으로 나눈 각 명령을 검사한다. `--no-preserve-root`는 항상 차단. git push는 대상 refspec의 목적지 branch가 정확히 `main`/`master`일 때 force(`-f`, `--force`, `+refspec`)를 차단하고, branch 생략 force push는 ask 등급으로 둔다(현재 hook에 ask가 있으면 그것, 없으면 deny와 같은 경로에 메시지만 구분). 22개 이상 케이스를 표로 테스트한다.

**H-6. `memory_staleness` 경고가 아무에게도 보이지 않는다.** `memory_staleness.py:105`는 exit 0에서 stderr에만 쓴다. 현행 문서: exit 0 hook의 stderr는 Claude가 보지 않는다.
Ruling: 현행 hooks 문서의 SessionStart 출력 계약을 확인한 뒤, 경고를 Claude 컨텍스트로 가는 경로(`hookSpecificOutput.additionalContext`)와 사용자에게 보이는 `systemMessage`로 낸다. 문서 확인 결과는 커밋 메시지에 남긴다.

**H-7. `test_runner_hook`이 편집마다 suite를 동시 실행하고 프로젝트 밖 스크립트도 돌린다.** `test_runner_hook.py:200-221`. lock·debounce가 없고, 수정 파일이 속한 git root(CLAUDE_PROJECT_DIR 밖일 수 있음)의 Makefile/npm 스크립트를 실행한다. prettier도 `node_modules/.bin`을 같은 식으로 고른다.
Ruling: 기본 동작은 유지한다(opt-in 전환은 사용자 영향이 커서 별도 결정). project_key별 lock 파일로 이미 실행 중이면 건너뛰고, 수정 파일이 `project_root()` 아래가 아니면 실행하지 않는다. prettier에도 같은 경계를 적용한다.

**H-8. Windows `prettier.cmd`에 인자 주입 위험이 있고 timeout 때 트리가 남는다.** `prettier_hook.py:46-53`. cmd.exe가 `&`, `%VAR%` 등을 다시 해석한다.
Ruling: Windows에서 실행 대상이 `.cmd`/`.bat`이고 경로에 `&|^%"<>`가 있으면 건너뛴다. 실행은 프로세스 트리를 정리하는 헬퍼(H-9의 것)로 바꾼다. Windows 재현은 이 VM에서 불가하므로 경로 판정 함수를 단위 테스트한다.

**H-9. `auto_improve`·`parallel_ab`의 `claude -p` timeout이 자식 트리를 죽이지 않는다.** `auto_improve/mutator.py:91`, `parallel_ab/runner.py:52-63`. parallel_ab는 CancelledError 경로에 kill이 없다.
Ruling: `run_shell`의 트리 정리 로직을 argv 버전 헬퍼로 추출해 두 곳에서 쓴다(POSIX `start_new_session` + `killpg`, Windows `taskkill /T`). asyncio 쪽은 `CancelledError`·timeout 때 같은 정리를 한다. 손자 프로세스가 남지 않는지 마커 파일로 테스트한다.

## 출하 명령 텍스트 (`commands/`, `core/`, `agents/` 등)

**T-1. Task 도구가 현재 모델에서 기본 제공되지 않는다.** 현행 `tools-reference`: TaskCreate/TaskGet/TaskUpdate/TaskList는 "Task tool availability"에 나열된 모델에서만 기본 제공, TodoWrite는 "Disabled by default". 출하 텍스트: `task.md:14,18,29`, `pm.md:16`, `roadmap.md:31`, `RULES_DOCS.md:45`(→ TodoWrite), `context_loader.py:402`.
Ruling: 현행 문서의 availability 절을 읽고, 각 문장을 "세션에 있는 task 도구(TaskCreate/TaskUpdate 또는 TodoWrite)가 있으면 그것, 없으면 plan 파일의 `- [ ]` 체크리스트"처럼 도구가 없을 때도 실행되는 형태로 고친다. 같은 규칙을 말하는 모든 곳을 같은 커밋에서 고친다.

**T-2. "subprocess writes discarded"가 현행 문서와 다르다.** `RULES_DELEGATION.md:57`, `design.md:54`, `plan.md:80`, `implement.md:48`. 현행 `workflows` 문서는 "Agents read, write, and run commands." 명령 gotcha 세 곳은 Workflow 도구로 한정하지도 않는다.
Ruling: 현행 workflows 문서를 읽고, 사실과 다른 "discarded" 주장을 빼고 이 규칙이 실제로 지키려는 것(메인 루프가 결과를 한 곳에서 쓴다)을 도구 동작에 대한 거짓 없이 쓴다. 네 곳을 같은 문장으로 맞춘다.

**T-3. roadmap 예시가 같은 파일의 리뷰 게이트를 우회한다.** `roadmap.md:51` "/sc:brainstorm → /sc:design → save to file → /sc:roadmap PRD.md"에는 `/sc:review --scope spec`이 없고, `:13`은 draft discovery면 멈추라고 한다. "save to file"도 불필요하다(`/sc:design`이 파일을 쓴다).
Ruling: 예시를 게이트를 통과하는 순서로 고치고 "save to file"을 뺀다.

**T-4. `--through`에서 spec 리뷰 지적을 처리하는 규칙이 없다.** `review.md:22` Spec gate는 사용자가 지적을 해결해야 통과한다. `intent.md:20` Run 단계는 Areas of concern, branch review findings, reflect만 열거한다.
Ruling: `intent.md` Run 단계에 spec review findings를 branch review findings와 같은 규칙(수정 1라운드, 그 뒤에도 Critical이 남으면 멈춤, Important는 Report의 "left to the user")으로 추가하고, `review.md` Spec gate에 `--through` 절을 맞춘다. 같은 규칙을 말하는 RULES_DOCS `workflow_gates`도 맞춘다.

## 테스트·릴리스 도구

**R-1. 검증한 SHA와 릴리스하는 SHA가 다를 수 있다.** `Makefile:121-124` release는 `SHA=HEAD`를 확인한 뒤 `make ci`를 부르고, ci(`:105`)는 fetch 후 origin/master를 새로 읽는다.
Ruling: release가 `make ci SHA=$SHA`로 넘기고, ci는 `SHA ?=`로 받는다. ci가 끝난 뒤 release는 origin/master가 여전히 `$SHA`인지 다시 확인하고 아니면 멈춘다.
구현은 `?=`가 아니라 일반 대입(`SHA =`)을 쓴다. 그래서 환경 변수 `SHA`가 `make ci`가 확인할 커밋을 바꾸지 못하고, 명령줄 `make ci SHA=...`만 바꾼다.

**R-2. 릴리스 가드에 테스트가 없다.** `Makefile:122-131`의 `make ci`, HEAD==origin/master, core 게이트, command 게이트, master 브랜치 검사를 각각 지워도 274개가 녹색(리뷰어 mutation 5종).
Ruling: stub `git`/`gh`/`make`를 PATH 앞에 둔 채 release 레시피를 실행하는 테스트로, 각 가드 조건이 실패하면 `gh release create`와 stable push 전에 멈추는지 확인한다. 다섯 가드를 하나씩 지운 mutation이 빨갛게 되는지 보인다.

**R-3. README 버전 테스트가 한 곳만 맞아도 통과한다.** `test_version_consistency.py:165-172` `assert version in readme`. 부분 문자열이라 `4.34.40`도 통과. 재현: 배지만 `4.34.3`으로 바꿔도 녹색.
Ruling: 배지(`version-(\S+)-blue`)와 `Current Stable Version (v…)`를 각각 필수 매칭하고 모두 pyproject 버전과 같은지 확인한다.

**R-4. eval `_git_changed`가 채점을 후하게 한다.** `evals/run_eval.py:552-558`: `git status --porcelain`이 새 디렉터리를 `new/` 한 줄로 접고, `check=False`라 git 실패 시 빈 집합 → gate `value: 0` 검사 통과.
Ruling: `--porcelain -uall -z`로 파일 단위 목록을 읽고, returncode가 0이 아니면 예외로 실패 처리(fail-closed). 두 경우를 테스트한다.

**R-5. `scripts/uninstall_legacy.sh`가 첫 항목을 지운 직후 죽는다.** `:55`, `:97` `((FOUND_COUNT++))` + `set -euo pipefail`. `:40-43` 백업 실패(`|| true`) 뒤에도 `rm -rf`. `CLAUDE_CONFIG_DIR`를 무시한다.
Ruling: `FOUND_COUNT=$((FOUND_COUNT+1))`, 백업 실패 시 그 항목 삭제를 건너뛰고 경고, 대상 디렉터리는 `${CLAUDE_CONFIG_DIR:-$HOME/.claude}`. sandbox HOME에서 실행하는 테스트를 추가한다.

**R-6. 루트 `install.sh`가 새 clone에서 반드시 실패한다.** `:204` `.venv` 없이 `uv pip install -e`, `:170` 옛 `~/.cargo/bin`, `:476-478` 없는 문서 3개, `:466` 헤더와 모순, `:243` 따옴표 없는 `eval`. README와 테스트 어디도 참조하지 않는다.
Ruling: 삭제한다. 공개 설치 경로는 README의 `uv tool install`/`pipx`다. CHANGELOG에 삭제를 적고, 저장소에서 `install.sh`를 가리키는 글이 남았는지 grep으로 확인한다.

**R-7. dev 도구 버전이 고정되지 않는다.** `pyproject.toml:43-47` `ruff>=0.1.0`, `mypy>=1.0`; CI(`test.yml:46,81`)는 `uv pip install --system`이라 lock을 읽지 않는다. 리뷰 시점 lock은 ruff 0.16.10, 로컬은 0.16.9였고, 고정할 때 lock은 ruff 0.17.6 / mypy 2.4.1이었다. `uv.lock`은 gitignore 대상(`.gitignore:163`)이라 커밋되는 것은 pyproject의 상한뿐이다.
Ruling: AGENTS.md의 "never uv sync" 규칙을 바꾸지 않는 쪽으로, dev extras에 현재 lock의 minor 상한(`ruff>=0.17,<0.18`, `mypy>=2.4,<2.5`)을 둔다. `uv lock`으로 lock을 갱신하고 `uv lock --check`를 확인한다.

## Minor (이번 범위 밖, 기록만)

CLI: shipped skill 디렉터리 내 사용자 파일 rmtree, 끊어진 symlink를 따라 base 밖에 쓰기, Windows에서 agent 파일 CRLF, MCP API 키가 argv에 노출, wizard 문구 `.gitignore`, retired agent 제거 카운트, `--remove-mcp`의 플러그인 소유권 미확인. Hooks: 스키마 밖 입력 traceback(file_size_guard 등), `insight_writer.MARKER_RE` 제곱 시간, `"once": true`가 settings에서 무시됨, `_find_transcript` 대체 경로, `session_init` git 호출에 cwd 없음, hooks README의 Windows 경로 인코딩 설명, ledger 읽기-수정-쓰기 경합. 명령 텍스트: intent의 brainstorm 규칙 서술, implement 세션에 안 보이는 review 크기 조건, help의 pm 설명, RULES_INTERACTION의 `[a]` 라벨, README의 improve `--focus perf/security`, EnterWorktree 지목, insight 문장 충돌, analyze의 R01–R21 표기, self-review 축·등급. 릴리스·테스트: green 재사용에 PR run 포함, 같은 버전 재릴리스 사전 검사 없음, sed 다중 매치, `CANARY_OK` 하나로 두 게이트 면제, CI lint 범위, workflow `permissions:` 없음, `cmd_ok` TimeoutExpired, 죽은 `-m "not canary"` 필터.
