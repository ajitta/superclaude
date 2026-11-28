---
status: complete
revised: 2026-11-29
---

# v4.34.4 리뷰 수정의 두 번째 독립 검증

대상: 첫 검증(`32aafd59:docs/analysis/review-fixes-verify-ajitta-2026-11-29.md`)의 지적을 고친 12커밋 463e7f4f..fb49d369. 비교 기준 guard는 de70a103(옛), 463e7f4f(중간), fb49d369(새). 스크립트와 케이스는 `cache/scratch/v2tools/`, sandbox는 `cache/scratch/verify2-sbx/`(HOME·CLAUDE_CONFIG_DIR 모두 그 아래)에 있다. 실제 `~/.claude`는 건드리지 않았다.

## 판정

**Important 2건을 고친 뒤 머지할 수 있다.** 두 건 모두 destructive_guard의 남은 old=deny/new=allow다. 이름을 모르는 실행기 뒤의 `git push -f origin main`(`uv run`, `docker exec`, `kubectl exec`, `npx`, `poetry run`)과 here-string(`bash <<<"git push -f origin main"`)이다. I-2, I-3, I-4, m-1, m-2, m-4, m-5, P-1, P-2, P-3과 게이트는 재현으로 확인했다. Critical은 없다.

## 주장별 검증

| 주장 | 결과 | 근거와 명령 |
|---|---|---|
| 게이트 | 확인 | `uv run pytest -q -p no:cacheprovider`: `4278 passed, 3 skipped`, exit 0(159.7 s). `ruff format --check .`: 267 files already formatted. `make lint`: All checks passed. `make typecheck`: 54 files, no issues |
| I-1 인자 재판정 | 부분 | 첫 검증의 I-1 16행은 모두 deny가 됐다. 첫 검증 케이스 106개(`/tmp/vfy/cases1.txt`)에서 old=deny/new≠deny는 6행이고, 6행 모두 builder의 정당화 목록에 있다(cat heredoc 데이터, `rm -rf /*.log`, feature/main-fix, master:release, `--repo=origin -f main`→ask, echo 언급). **반박:** 내가 만든 케이스(아래 비교표)에서 목록에 없는 old=deny/new=allow가 8행 나왔다(발견 N-1, N-2) |
| I-1 heredoc | 확인 | `python3 - <<EOF`, `ssh host <<EOF`, `sudo -s <<EOF`, `env bash <<EOF`, `cat <<EOF \| bash`는 deny. `cat`/`tee`/`sudo tee`/`git commit -F -`가 받는 본문은 allow |
| I-1 `_shell_c_script` | 확인(동작) | `bash -o pipefail`, `-O extglob`, `--rcfile x`, `+o posix`의 `-c 'rm -rf /'`는 deny. 다만 이 수정만 되돌려도 테스트가 녹색이다(뮤테이션 G10–G12, m-B) |
| I-1 성능·fuzz | 확인 | 2 KB 체인 0.79 ms, 2 KB heredoc 1.38 ms(≤ 1.85 ms). 랜덤 문자 50,000건과 조각 조합 100,000건에서 예외 0건, 최대 3.8 ms. ssh로 8겹 중첩(13 KB)해도 deny, 3.2 ms |
| I-1 알려진 오탐 | 확인 | `gh pr create --body 'Blocks rm -rf / now'` → deny. 같은 종류의 오탐이 builder 서술보다 넓다(m-A) |
| I-2 | 확인 | `heads/main`, `HEAD:heads/master`, `refs/heads/main` → deny. `refs/tags/main`, `refs/remotes/main`, `heads/heads/main`은 allow인데, 세 대상 모두 main 브랜치가 아니므로 맞다 |
| I-3 | 확인 | sandbox에서 user·project·local scope × leaf 오류 10종(command가 int/list/null, entry와 inner의 `_comment`가 int, inner `hooks`가 `["x"]`/`{}`/`"x"`, entry가 문자열, timeout이 list) × 명령 5개(update, uninstall --yes, uninstall --dry-run, install, doctor) = 150회 실행. 150회 모두 exit 1이고 traceback은 0건, md5 스냅샷은 바뀌지 않았다. update·uninstall·install은 `hooks.<Event>[0]…` 키를 이름으로 댄다. 비JSON settings.json 옆에 `CLAUDE.local.md` import가 있어도 update와 uninstall은 settings.json을 이름으로 대며 거부한다. 드라이버: `v2tools/sbx_i3.py`, `sbx_i3b.py` |
| I-4 | 확인 | 6행이 표에 있다. 실행기 제거를 끄면 `sudo git push…`, `timeout 5 git push…` 2행만 빨강, find 분기를 끄면 `find … git push…` 1행만 빨강이다. rm 행은 인자 규칙이 이중으로 덮는다는 builder의 말과 같다 |
| m-1 | 확인 | `${HOME:?}`, `"${HOME:?}"/`, `${HOME:?}/*` → deny(m-F 참고) |
| m-2 | 확인 | `$BRANCH`, `"$(git branch --show-current)"`, `` `…` ``, `HEAD:$B`, `+$BRANCH` → ask |
| m-4 | 확인 | 단위 테스트와 뮤테이션 S8이 빨강 |
| m-5 | 확인 | plan:219가 "Task 8"이 됐다. Deviations에 수정 커밋 SHA가 있다 |
| P-1, P-2 | 확인 | 아래 규칙 인벤토리 |
| P-3 | 부분 | 사용자 관점으로 다시 썼고 빠진 사용자 영향 항목은 없다. guard 줄의 "ignores quoted mentions"는 새 동작보다 넓게 말한다(m-A) |
| P-4 | 부분 | 지적한 세 곳은 고쳤다. 같은 종류의 서술이 세 곳 남았다(m-D) |

## 발견

### Critical

없음.

### Important

**N-1. 이름을 모르는 실행기 뒤의 force push를 통과시킨다(옛 guard는 deny).**
- 위치: `src/superclaude/scripts/destructive_guard.py:768`(`_words_verdict`의 마지막 return), `:705`(`_rm_safety_net`).
- 무엇: `uv run git push -f origin main`, `poetry run git push --force origin master`, `npx -y git push -f origin main`, `docker exec c git push -f origin main`, `docker run img git push -f origin main`, `kubectl exec pod -- git push -f origin main`, `nsenter -t 1 git push -f origin main`가 모두 allow다(중간 커밋도 allow). 같은 자리의 `uv run rm -rf ~`와 `docker exec c rm -rf /`는 deny다.
- 왜: 모듈 docstring은 "an unknown launcher cannot hide it"을 rm에만 지킨다. git push에는 같은 그물망이 없다. 이 행들은 builder의 정당화 목록에 없다. `uv run`은 이 저장소의 기본 접두어이기도 하다.
- 수정안: 목록을 늘리지 말고 그물망을 일반화한다. `_rm_safety_net`이 `rm` 단어를 찾듯이 `git` 단어(basename)를 찾고 `_git_verdict(args[k+1:], depth)`로 판정해 `_max`로 합친다. 표에 `uv run git push -f origin main`, `docker exec c git push -f origin main`(deny)과 `uv run git push origin main`(allow)을 넣는다.
- 재현: `uv run python v2tools/probe.py src v2tools/cases2.json`. 출력의 열은 old, mid, new 순서다. 해당 행: `deny allow allow REGRESS 'uv run git push -f origin main'`.

**N-2. here-string을 실행하는 명령의 본문을 판정하지 않는다.**
- 위치: `destructive_guard.py:229`(`<<<`이면 heredoc이 아니라고 None), `:435`(`<`를 redirect로 처리해 다음 단어를 파일 이름으로 버림).
- 무엇: `bash <<<"git push -f origin main"`은 옛 guard에서 deny, 새 guard에서 allow다. `bash <<< 'rm -rf /'`, `sh -s <<< 'rm -rf ~'`, `python3 <<< 'import os; os.system("rm -rf /")'`는 세 버전 모두 allow다. 셸은 here-string을 stdin script로 실행한다.
- 왜: I-1 수정의 원칙("Any other receiver can run the body", `_heredoc_is_script`)을 heredoc에만 적용했다. here-string은 받는 쪽에서 보면 heredoc과 같다. 과제 목록의 케이스이기도 하다.
- 수정안: `_split`이 `<<<` 다음 단어를 `bodies`에 넣고 `_HEREDOC` 표지를 붙인다. 그러면 `_heredoc_is_script`가 그대로 적용된다. `cat <<< 'rm -rf /'`는 계속 allow다. 표에 `bash <<< 'rm -rf /'`(deny)와 `cat <<< 'rm -rf /'`(allow)를 넣는다.
- 재현: 같은 probe에서 `deny allow allow REGRESS 'bash <<<"git push -f origin main"'`.

### Minor

- **m-A** `destructive_guard.py:792`, `CHANGELOG.md:30`: 알려진 오탐(실행 명령 인자 안의 산문)은 heredoc 본문과 인터프리터 코드에서도 생긴다. `gh pr create --body-file - <<'EOF'` + `Blocks rm -rf / now` → deny. `python3 - <<'EOF'` + `print('rm -rf /')` → deny. `uv run python -c "print('rm -rf /')"` → deny. 첫 검증 보고서의 재현 명령(`uv run python -c '…classify("ssh host …rm -rf /*…")'`)도 이제 막힌다. guard를 다루는 세션이라면 마주친다. 일반 세션에서는 드물다(`gh … --body "$(cat <<'EOF' … EOF)"`, `git commit -m`은 allow). 그런데 CHANGELOG는 "ignores quoted mentions"라고만 적는다. 수정안: CHANGELOG에 "quoted mentions given to printing commands and git pass; an argument or heredoc another program may run is judged, so prose such as `--body 'rm -rf /'` is blocked"를 적는다.
- **m-B** `destructive_guard.py:678`(뮤테이션 G10–G12 생존): `_shell_c_script`의 값 옵션 건너뛰기를 되돌려도 236개가 모두 녹색이다. 인자 규칙이 `'rm -rf /'`를 따로 잡기 때문이다. 동작 차이를 내는 입력은 `sh -O x -c rm -rf /`처럼 따옴표 없는 형태뿐이다(200,000건 비교에서 8,389건, 현실적인 것은 없다). 그 형태를 고정하는 행(`bash -o pipefail -c rm -rf /` → allow: bash는 `rm`을 인자 없이 실행한다)을 넣거나, 이 수정이 판정에 영향이 없다고 Deviations에 적는다.
- **m-C** `src/superclaude/utils/__init__.py:598`(S5 생존): `if not isinstance(hooks, list)`를 지워도 녹색이다. 테스트 값(`"x"`, `{}`, `["x"]`)은 순회해도 dict가 나오지 않는다. `{"hooks": None}`과 `{"hooks": 5}`는 이 검사 없이 `TypeError`가 난다. `test_hook_entry_with_wrong_shape_is_not_ours`(:1617)에 두 값을 더한다.
- **m-D** P-4 잔여: `scripts/insight_writer.py:607-608`("At 5 s it equalled … killed the hook"), `scripts/prettier_hook.py:26-27`("an equal value let Claude Code kill"), `tests/unit/test_hook_timeouts.py:86`("used to run git status"). 규칙만 남긴다.
- **m-E** `commands/intent.md:20`: 포인터 "/sc:review's Spec gate rule for a --through run"은 `.claude/rules/command-authoring.md:112`의 검사 형식(`the /sc:review Spec gate step`)이 아니다. 그래서 `test_command_structure.py`가 확인하지 않고, 이 문구를 고정하는 ssot 테스트 하나만 지킨다. 또 새 테스트(`test_through_spec_findings_rule_lives_in_the_spec_gate`)는 고칠 등급("Critical and Important")을 고정하지 않는다. 수정안: 포인터를 `the /sc:review Spec gate step's --through rule`로 바꾸고 anchor에 `the Critical and Important ones`를 더한다.
- **m-F** `destructive_guard.py` `_ROOT_OR_HOME`: `${HOME?}`, `${HOME:?HOME unset}`, `/./`, `$IFS`는 여전히 allow다. 옛 guard에서도 생기던 공백이고 m-1 범위 밖이다.

관찰(결함 아님): `doctor`는 leaf 오류에서 `❌ Hooks in settings.json`, exit 1을 내지만 키 이름을 대지 않는다(I-3 주장 범위 밖). `commands/review.md:20` 끝의 "A `/sc:intent --through` run keeps its single fix round"에는 마침표가 없다(범위 이전부터 있던 문장).

## guard 비교표

케이스: 첫 검증 106개, 내가 만든 244개(`v2tools/cases.json` 147, `cases2.json` 57, `cases3.json` 40). 아래 표에는 정당화 목록 밖이거나 판정이 바뀐 행만 싣는다.

| 명령 | de70a103 | 463e7f4f | fb49d369 | 판단 |
|---|---|---|---|---|
| `uv run git push -f origin main` 외 6개 실행기(N-1) | deny | allow | allow | **Important** |
| `bash <<<"git push -f origin main"` | deny | allow | allow | **Important**(N-2) |
| `bash <<< 'rm -rf /'`, `sh -s <<< 'rm -rf ~'` | allow | allow | allow | N-2와 같은 원인 |
| `gh pr create --body 'run git push -f origin main later'` | deny | allow | allow | 산문 언급. Ruling과 맞다 |
| `git push -f origin main$x` | deny | allow | ask | 받아들일 만하다 |
| `git push -f origin refs/tags/main`, `refs/remotes/main` | deny | allow | allow | 대상이 브랜치가 아니므로 맞다 |
| `cat <<EOF⏎unterminated rm -rf /` | deny | allow | allow | 정당화 목록 |
| `gh pr create --body 'Blocks rm -rf / now'`, `gh issue comment 1 --body 'rm -rf ~ …'` | allow | allow | deny | 알려진 오탐 |
| `gh pr create --body-file - <<'EOF'⏎…rm -rf /…` | allow | allow | deny | 새 오탐(m-A) |
| `python3 - <<'EOF'⏎print('rm -rf /')`, `uv run python -c "print('rm -rf /')"` | allow | allow | deny | 새 오탐(m-A) |
| `kubectl apply -f - <<EOF` + yaml 안의 `rm -rf /` | allow | allow | deny | 드묾 |
| `tmux new -d 'rm -rf /'`, `screen -dm bash -c …`, `script -c …`, `parallel ::: …`, `node -e`/`ruby -e` | allow | allow | deny | 새로 막힘(맞다) |
| `sh -c "$CMD"`, `xargs -I{} sh -c '{}'` | allow | allow | allow | 정적으로 알 수 없다 |

일반 작업 40개(`cases3.json`)는 allow다. 대상: `jq`/`awk`/`sed -i 's/a b/c/'`, `pytest -k "a or b"`, `make test ARGS="-k a b"`, `docker run img sh -c 'ls -la /'`, `find … -exec ruff format {} +`, `kubectl exec pod -- ls /`, `ssh host 'uptime; free -m'`, `git rebase --exec 'uv run pytest -q'`, `bash -lc 'source … && pytest'`, `rm -rf ~/tmp/*`를 담은 ssh 명령. 예외는 의도대로 ask인 `git push -f` 하나다. `gh pr create --body "$(cat <<'EOF' … rm -rf / … EOF)"`와 `git commit -m 'block rm -rf /'`는 allow다.

## 뮤테이션 표

드라이버 `v2tools/mutate.py`. 각 변이는 한 hunk를 되돌린 뒤 덮는 테스트 파일만 `-x`로 실행하고 `git checkout -- <file>`로 복원한다. 끝난 뒤 `git status`는 clean이었다.

| ID | 커밋 | 되돌린 것 | 결과 |
|---|---|---|---|
| G1 | 7b2c5ef7 | `removeprefix("refs/heads/")`로 복귀 | 빨강 |
| G2 | 6a0ba587 | `${HOME:?}` 항목 삭제 | 빨강 |
| G3 | 6a0ba587 | `$`·`` ` `` ask 삭제 | 빨강 |
| G4 | 8c61b42a | 명령 인자 `_args_as_text` 끔 | 빨강 |
| G5 | 8c61b42a | 실행기만 남은 경우 allow | 빨강 |
| G6 | 8c61b42a | `--opt=value` 분리 끔 | 빨강 |
| G7 | 8c61b42a | heredoc을 셸에만 적용 | 빨강 |
| G8 | 8c61b42a | 실행기만 받은 heredoc을 데이터로 봄 | 빨강 |
| G9 | 8c61b42a | `_HEREDOC` 표지 제거 | 빨강 |
| G10 | 8c61b42a | `_SHELL_VALUE_OPTS` 분기 끔 | **녹색**(m-B) |
| G11 | 8c61b42a | `-o`/`-O` 꼬리 값 건너뛰기 끔 | **녹색**(m-B) |
| G12 | 8c61b42a | 둘 다 끔 | **녹색**(m-B) |
| G13 | 8c61b42a | `git rebase --exec` 분기 끔 | 빨강 |
| G14 | 8c61b42a | `--exec=` 끔 | 빨강 |
| G15 | 9e3e093c | 실행기 제거 끔 | 빨강(2행) |
| G16 | 9e3e093c | find 분기 끔 | 빨강(1행) |
| S1 | e9be8847 | update preflight 끔 | 빨강 |
| S2 | e9be8847 | uninstall preflight 끔 | 빨강 |
| S3 | e9be8847 | inner leaf isinstance 끔 | 빨강 |
| S4 | e9be8847 | inner `_comment` isinstance만 끔 | 빨강 |
| S5 | e9be8847 | entry `hooks` list 검사 끔 | **녹색**(m-C) |
| S6 | e9be8847 | `isinstance(h, dict)` 끔 | 빨강 |
| S7 | e9be8847 | entry `_comment` isinstance 끔 | 빨강 |
| S8 | 40410eb0 | 폴더의 `/` 제거 | 빨강 |

## 규칙 인벤토리(P-1/P-2)

463e7f4f의 각 텍스트가 담던 규칙이 fb49d369의 어디에 있는지 적는다. review.md, RULES_DELEGATION.md, task.md, intent.md:22(Report)는 이 범위에서 바뀌지 않았다.

| 규칙(옛 위치) | 새 위치 |
|---|---|
| --through spec 지적: Critical·Important를 한 번의 수정 라운드에서 고친다(intent Run, RULES_DOCS:80, review Spec gate) | review.md:22 Spec gate. intent.md:20은 그곳을 가리킨다 |
| Critical이 남지 않으면 `status: approved-for-plan`(같은 세 곳) | review.md:22 |
| 한 라운드 뒤 Critical이 남으면 실행을 멈춘다(같은 세 곳) | review.md:22 "stops the run", intent.md:20 마지막 문장 "Stop and report … when a Critical finding … remains after one fix round" |
| 열린 Important는 사용자에게 남긴다(같은 세 곳) | review.md:22 "left to the user in that run's Report", intent.md:22 Report "(the Important spec review findings left open…)" |
| 브랜치 리뷰 지적, Areas of concern, reflect Persist(intent Run) | intent.md:20, 바뀌지 않음 |
| 단일 작성자(design, plan, implement gotcha와 RULES_DELEGATION) | RULES_DELEGATION.md:57 Write-Return. 세 gotcha는 "the main loop performs the Write / applies the edits"와 "(full rule: core/rules/RULES_DELEGATION.md)"를 유지한다. 행동 규칙은 빠지지 않았다 |
| implement: checkpoint는 main loop가 실행한다 | implement.md gotcha "runs the >3-file checkpoint (the Checkpoint step)", 바뀌지 않음 |
| review `<never>` 예외, task cleanup 세 구절 | 본문은 바뀌지 않았고 테스트 anchor만 짧아졌다. 짧아진 anchor가 가리키는 문구가 본문에 있다 |

도달성: `context_loader.py:192-193`은 `/sc:intent`에 RULES_DOCS.md를 주입한다. intent.md Run 단계는 `/sc:review --scope spec`을 Skill로 부르므로 spec 지적을 처리하는 순간 review.md 본문(Spec gate)이 문맥에 있다. 포인터 대상 `9. Spec gate:`는 존재한다. 단계 이름에는 `/sc:`와 콜론이 없다. review.md:20, :22, :72와 intent.md:20, :22, RULES_DOCS.md:80에서 연약어(`unless`, `may`, `need not`, `might`, `optionally`, `could`, `consider`)를 grep하면 0건이다. RULES_DOCS:80에서 지운 문장은 위 표의 규칙 네 개뿐이다. 남은 문장(게이트가 있다는 사실과 그 이유)은 그대로다.

CHANGELOG [Unreleased]: 다시 쓴 줄들은 코드와 맞는다(m-A 문구 하나는 예외). 옛 줄에서 빠진 것은 이력 서술("reverses the 4.27.1 behaviour", "was 30 s")과 바뀌지 않은 동작(`superclaude/`의 미출하 파일은 계속 삭제)이고, 둘 다 사용자 영향 항목이 아니다. `uninstall`이 비면 `commands/sc/`를 지운다는 문장도 빠졌는데, 이것은 종전 동작이라 누락으로 보지 않는다.

## 판단 보류

- Canary(`make canary-commands`, `make canary-gates`)는 조정자가 fb49d369에서 돌리고 있어 보지 않았다.
- N-1에서 컨테이너·원격 안의 push가 보호 대상인지는 소유자가 정한다. `uv run`과 `npx`는 로컬 push이고 옛 guard가 막았으므로 Important로 두었다.
- Windows에서는 실행하지 않았다(이 범위의 수정은 플랫폼과 무관하다).
- `_MAX_DEPTH` 초과(`bash -c`를 10겹 중첩한 118 KB 입력)는 allow인데, 현실적인 입력이 아니고 범위 이전부터 같은 동작이어서 발견으로 두지 않았다.
