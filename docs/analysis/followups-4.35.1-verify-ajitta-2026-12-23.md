---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 0, Important 5, Suggestion 10

4.35.1 후속 수정의 독립 검증이다. 대상은 `git diff 49c0dc2a..3600e8de`(3커밋), 비교 기준 guard는 v4.35.1이다. 테스트한 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `cache/scratch/followups/verify-scratch/`에 있고, HOME과 CLAUDE_CONFIG_DIR도 그 아래로 돌렸다. 삭제 명령은 실행하지 않았다. bash 대조는 표시만 남기는 함수로, find 대조는 `-delete` 자리에 `-printf`를 넣어 했다.

세 수정의 주된 동작은 모두 재현됐다. 병합 전에 고칠 것은 아래 I-1부터 I-5까지다.

## Important

### I-1. 평범한 정리 명령을 `find` 규칙이 막는다

`src/superclaude/scripts/destructive_guard.py:875`(부정된 테스트를 "좁히지 않음"으로 처리), `:228`(`-type`과 `-xtype`의 값을 보지 않음)

| 입력 | v4.35.1 | 새 guard | GNU find가 고른 수(항목 14개 중) |
|---|---|---|---|
| `find ~ -xtype l -delete` (깨진 심볼릭 링크 정리) | allow | **deny** | 1 |
| `find ~ -type l ! -exec test -e {} \; -delete` (같은 목적) | allow | **deny** | 1 |
| `find ~ -type f ! -newer stamp -delete` | allow | **deny** | 2 |
| `find ~ -not -newermt 2020-01-01 -delete` | allow | **deny** | 2 |
| `find ~ ! -mtime -30 -delete` | allow | **deny** | 2 |
| `find ~ -mtime +29 -delete` (바로 위와 같은 뜻) | allow | allow | 2 |

기대 결과는 allow다. CHANGELOG도 "with no test narrowing it"일 때만 막는다고 적었다.

수정안: `-type`/`-xtype`은 값에 `f`나 `d`가 있을 때만 넓은 테스트로 본다. 부정은 `-name`/`-path` 계열과 `-empty`처럼 부정하면 거의 전부가 남는 테스트에만 "좁히지 않음"을 적용한다. 시간 비교(`-newer*`, `-mtime`, `-mmin` 등)와 `-exec` 테스트는 부정돼도 좁히는 것으로 둔다.

### I-2. 전부 지우는 `find`가 흔한 옵션 하나로 통과한다

`destructive_guard.py:827`(앞 옵션은 `-H`, `-L`, `-P`만 앎), `:871`(목록에 없는 `-word`는 값 하나를 받는 좁히는 테스트로 봄), `:863`(rm이 아닌 `-exec`는 모두 좁히는 테스트로 봄)

아래는 모두 allow이고, GNU find 4.9.0에서는 14개 중 14개에 닿는다. 기대 결과는 deny다.

- 앞 옵션: `find -O3 / -delete`, `find -D tree / -delete`, `find -H -- / -delete`
- 목록에 없는 단어: `find / -noignore_readdir_race -delete`(값이 없는 단어라 `-delete`를 값으로 삼킨다), `find / -fprintf log %p -delete`(값이 둘), `find / -fprint0 log -delete`, `find / -regextype sed -delete`
- 모두 맞는 패턴: `find / -iwholename '*' -delete`, `find / -regex '.*' -delete`
- 늘 참인 실행: `find / -exec echo {} \; -delete`, `find / -exec chmod u+w {} + -delete`(`+` 형식은 항상 참)

find 문법 fuzz 21,000건에서 "대부분을 지우는데 allow"인 식은 모두 목록에 없는 네 단어(`-regextype`, `-noignore_readdir_race`, `-fprintf`, `-fprint0`)를 담고 있었다. `-o`, `,`, 그룹, 부정, `-prune` 처리에서는 놓친 식이 없었다. v4.35.1도 위 명령을 모두 통과시켰으므로 회귀는 아니다.

수정안: 앞 옵션에 `-O*`, `-D 값`, `--`를 더한다. 위 네 단어를 값 개수와 함께 넓은 목록에 넣고, `-iwholename`과 `-regex '.*'`을 패턴 검사에 넣는다. `-exec … +`와 `echo`/`ls`/`chmod`/`true` 실행은 좁히지 않는 것으로 본다.

### I-3. 겹친 마커에서 블록 뒤의 사용자 줄이 지워진다 (회귀)

`src/superclaude/cli/install_git_exclude.py:230`. 블록 위치를 한 번만 계산하고 뒤에서부터 자른다. 두 블록이 겹치면 안쪽을 자른 뒤 바깥 블록의 `end`가 밀려서, 그 뒤의 줄까지 잘린다.

입력(`info/exclude`):

```text
u1
# >>> superclaude (local scope) >>>
# >>> superclaude >>>
.claude/.superclaude_hooks/
# <<< superclaude <<<
.claude/.superclaude_hooks/
# <<< superclaude (local scope) <<<
u2
u3
u4 long
```

- 기대: `u1`, `u2`, `u3`, `u4 long`이 남는다. v4.35.1은 그렇게 한다.
- 실제: `u1`만 남는다. 새 마커가 바깥인 경우와 두 쌍이 엇갈린 경우도 같다.

설치와 제거가 모두 이 함수를 쓴다. 정상 설치로는 겹친 마커가 생기지 않고 손으로 고친 파일에서만 생기므로 Critical로 올리지 않았다.

수정안: 하나를 자를 때마다 `_find_blocks`를 다시 부른다. 겹친 마커 테스트를 하나 더한다.

### I-4. 지우지 못한 `.gitignore` 블록을 "✅ … 1 removed"로 보고한다

`src/superclaude/cli/install_inventory.py:643`. `remove_git_exclude`는 옛 `.gitignore` 블록을 못 지워도 `True`를 돌려준다. 그래서 C5와 CHANGELOG의 "counts and marks as removed only what it removed"가 이 경우 거짓이다.

| `.gitignore` 상태 | 실제 출력 |
|---|---|
| UTF-8이 아님 + 블록 | `✅ ⚠️  … is not UTF-8; remove its superclaude block by hand`, `1 removed`, 재시작 안내 |
| 읽기 전용 + 블록 | `✅ ⚠️  Failed to migrate legacy … Permission denied`, `1 removed, … 0 failed`, 재시작 안내 |
| 시작 마커만 있음 | `✅ .git/info/exclude had no SC block`, `1 removed`, 재시작 안내 |

블록이 남으므로 다시 제거해도 같은 출력이 나온다. 기대 결과는 실패 또는 건너뜀 집계이고 ✅가 없는 것이다. 새 테스트 `test_a_legacy_gitignore_block_in_another_encoding_is_reported`는 문구만 보고 집계는 보지 않는다. v4.35.1도 같은 줄을 찍었다.

수정안: 제거 함수가 "실제로 지웠는가"를 따로 돌려주게 한다. `has_legacy_gitignore_block`은 짝이 맞는 블록만 센다.

### I-5. 뒤 줄의 따옴표가 깨진 여러 줄 명령에서 deny가 allow로 바뀌었다 (C3 반례)

`destructive_guard.py:987`. 입력은 두 줄이다.

```text
rm -rf ~
echo $'it\'
```

- v4.35.1은 deny, 새 guard는 allow다. 새 토크나이저는 `\'`를 이스케이프로 맞게 읽어 "안 닫힌 따옴표"로 판단하고 옛 정규식으로 넘기는데, 그 정규식에는 `~`가 없다.
- 실제 bash(`-c`와 `eval` 모두)는 첫 줄을 **실행한 뒤** 둘째 줄에서 오류를 낸다. 표시 함수로 확인했다.
- 무작위 텍스트 10만 건에서 이런 "bash가 실행함, deny→allow"가 150건 나왔고, 모두 문법 오류가 있는 텍스트였다. 문법이 맞는 텍스트에서는 0건이다.

등급 문구만 보면 "v4.35.1이 막던 위험한 명령이 통과"하므로 Critical이다. 그래도 Important로 둔 이유는, 옛 판정이 `$'it\'`를 잘못 읽어 우연히 맞은 것이고, 평범한 따옴표로 쓴 같은 명령(`rm -rf ~` 다음 줄에 `echo 'it`)은 두 버전 모두 통과시키기 때문이다. 등급을 문구대로 적용하려면 이 항목을 Critical로 읽으면 된다.

수정안: 토큰화에 실패하면 끝 줄부터 하나씩 떼면서 읽히는 앞부분을 판정하고, 나머지만 정규식으로 본다. 기존 구멍도 함께 닫힌다.

## Suggestion

1. **C4의 예외**(`destructive_guard.py:301`): bash 5.2는 `\x{2f}`를 `/`로 읽는다. `rm -rf $'\x{2f}'`는 allow다. `\c?`(bash 0x7f, guard 0x1f)와 `\c\\`도 다르다. 일부러 숨긴 표기라 Suggestion이다.
2. **태그 삭제**(`:751`): `git push origin :refs/tags/$TAG`와 `--delete refs/tags/v$V`가 ask가 됐고, headless에서는 거부된다. `refs/tags/`로 시작하면 main이 될 수 없다. `git push origin --delete tag main`도 deny인데 git은 태그를 지운다.
3. **실행기 뒤의 `find`**: `docker exec c rm -rf /`는 deny지만 `docker exec c find / -delete`와 `uv run find / -delete`는 allow다. `find / -print0 | xargs -0 rm -rf`도 allow다. `_safety_net`에 `find`를 더하거나 docstring에 한계로 적는다.
4. **테스트가 지키지 않는 동작**: 뮤테이션 60개 중 40개가 빨강, 20개가 녹색이었다. 녹색 가운데 고칠 만한 것:
   - guard: `$(...)` 안의 `$$`, `,` 분기, `-or`, `-execdir`, 이중 부정, 그룹의 앞 분기, `+` 종결자, 값이 없는 테스트(`-empty` 등), 8진수 마스크, `\c`, `\U`
   - inventory: import가 없는 사용자 `CLAUDE.md`, 사용자 훅만 있는 settings(둘 다 "반복 제거" 수정의 핵심인데 테스트에는 파일이 없는 경우만 있다), 은퇴한 에이전트의 집계(실패와 dry run)
   - exclude: 블록 여러 개를 한 번에 지우는 순서, UTF-8이 아닌 `.gitignore` 감지(이 파일의 테스트만으로는 녹색이고 `test_cli_install.py`에 테스트가 있다)
5. **특이한 디렉터리 이름**(`install_git_exclude.py:214`): `splitlines()`가 U+2028, U+0085, `\x0b`, `\x0c`, `\x1c`에서도 줄을 나눈다. 이런 이름에서는 세 번 설치하면 블록이 셋 쌓이고 제거되지 않는다. v4.35.1에는 없던 문제다. `split("\n")`으로 바꾸면 된다.
6. **남는 블록**: 설치 디렉터리의 이름을 바꾸거나 제거 명령 없이 지우면 그 블록을 없앨 명령이 없다. 전에는 다음 설치가 덮어썼다. doctor가 알려 주면 좋다.
7. **빈 훅 배열**: `{"hooks": {"PreToolUse": []}}`만 담은 `settings.local.json`을 v4.35.1은 지웠고, 이제는 `.claude/`와 함께 남는다.
8. **안내 문구**: 삭제에도 "`git push --force-with-lease origin <branch>`로 이름을 대라"가 나오고, `find`와 `:main` 차단에도 "(--force-with-lease is allowed)"가 붙는다. README의 ask 목록에는 셸 값으로 이름을 댄 삭제가 빠졌다.
9. **예전부터 있던 토크나이저 구멍**(두 버전 같음): `$(` 안의 주석에 `it's`가 있으면 뒤 줄을 놓친다. `"${x//$'"'/}"` 뒤의 명령도 놓친다.
10. **빈 메모리 폴더**: 그것만 남은 설치에서 `✅ Removed empty`와 `0 removed`가 함께 나온다.

## 주장별 재현

| 주장 | 재현 | 방법 |
|---|---|---|
| C1 | 예, I-3 제외 | 9개 버전(b85651c0, v4.20.1부터 v4.35.1)의 코드로 블록을 만들고 새 코드로 재설치·제거: 3개 위치 × 2 scope × 2 동작 = 108건 모두 정상. 단, v4.34.4까지는 하위 디렉터리에 블록을 쓰지 않으므로 그 조합은 빈 상태에서 시작했다. 옛 마커는 b85651c0으로 만들었다. 설치·제거 300회 무작위 순서를 LF와 CRLF로 돌린 뒤 파일이 바이트까지 복원됐다. 연결된 워크트리도 같은 디렉터리의 블록을 공유했다 |
| C2 | 부분 | push 삭제 113행은 표기, 약어, 묶음 옵션, `--repo`, `git -C`까지 기대와 같다(태그는 S-2). `$'...'`와 `$"..."`도 맞다. `find`는 I-1, I-2 |
| C3 | 아니요 | I-5가 반례다. 문법이 맞는 명령에서는 맞다. 문법 기반 fuzz 27.7만 건(중복 제외)에서 deny가 약해진 355행 중 119행을 직접 읽었고 모두 옛 오탐이었다(커밋 메시지, echo 데이터, 저장소 자리의 단어를 refspec으로 읽음) |
| C4 | 아니요 | 본문 6만 개를 bash와 대조했다. 어긋난 표본은 모두 S-1의 세 표기다 |
| C5 | 부분 | user scope의 두 번째 제거는 `0 removed`이고 ✅와 재시작 줄이 없다. dry run과 실제 수가 같다(8/8, local 9/9). 이상 상태 29종 중 I-4의 3종이 어긋난다. 깨진 JSON, UTF-8이 아닌 파일, 읽기 전용 exclude는 쓰기 전에 거부된다 |
| C6 | 예 | `git diff --stat v4.35.1..3600e8de`에 `core`, `hooks.json`, 명령 본문이 없다 |
| C7 | 예 | `4408 passed, 3 skipped`. `gh run view 51295713446`: head 3600e8de, Windows를 포함한 5개 job 성공 |

**손으로 쓴 케이스 431행(find 153, push 113, 토크나이저 165)에서 deny가 약해진 행은 둘이다.** `rm -rf // ; echo $'a\'`와 `echo $'\c\'; rm -rf /; echo ok`다. 둘 다 한 줄짜리 안 닫힌 따옴표라 bash가 아무것도 실행하지 않는다. 여러 줄일 때가 I-5다.

**업그레이드:** v4.35.1로 최상위와 `pkg/`에 local 설치하면 최상위 파일이 untracked로 보인다(옛 버그). 새 버전으로 `pkg/`를 재설치해도 최상위는 그대로이고, 최상위까지 재설치하면 블록 2개에 `git status`가 비었다. `pkg/`를 제거하면 최상위 블록만 남고, 최상위까지 제거하면 exclude 파일이 처음과 같다. CHANGELOG의 Upgrade 안내가 맞다.

**게이트(보고서 작성 전):** pytest exit 0, `ruff format --check .` 269 files, `ruff check .` 통과, `make typecheck` 54 files 문제 없음. 뮤테이션은 워크트리가 아닌 복사본에서 했고 `git diff --stat`은 비어 있다.

## 확인하지 않은 것

- Windows와 macOS에서의 직접 실행(CI 결과만 봤다), BSD find, zsh의 `$'...'` 해석
- fuzz 두 시드에서 deny가 약해진 236행의 개별 검토(건수만 셌다)
- 실제 원격 저장소로의 push 삭제, 실제 Claude Code 세션에서의 훅 동작
- `--remove-mcp` 경로

## 반영

빌더가 같은 브랜치에서 고친 내용이다. 고친 뒤의 상태는 다음 검증 보고서가 다시 본다.

| 지적 | 처리 |
|---|---|
| I-1, I-2 | `find` 판정을 다시 썼다. 식의 각 부분이 참일 때와 거짓일 때 거의 모든 파일을 담을 수 있는지를 따로 계산하고, AND는 참 쪽을, `-o`는 거짓 쪽을 넘기고, `!`는 둘을 바꾼다. 표의 명령은 모두 테스트에 넣었다. 시간 비교와 `-exec` 검사는 어느 쪽이든 좁히는 것으로 본다 |
| I-3 | 블록을 하나 자를 때마다 위치를 다시 찾는다. 겹친 마커 세 모양을 테스트한다 |
| I-4 | 고칠 수 없는 `.gitignore` 블록은 손으로 지우라고 알리고 건너뜀으로 센다. dry run도 같다. 짝이 없는 마커는 블록으로 세지 않는다 |
| I-5 | 읽을 수 없는 텍스트에서는 깨진 곳 앞까지 읽은 명령도 판정한다. 나머지는 전처럼 정규식으로 본다 |
| S-2, S-3, S-5, S-8 | 태그 삭제는 통과시킨다. 모르는 실행기 뒤의 `find`도 판정한다(`xargs`로 넘긴 목록은 한계로 docstring에 적었다). 줄은 `\n`에서만 나눈다. 안내 문구와 README의 ask 목록을 고쳤다 |
| S-4 | 사용자 `CLAUDE.md`와 사용자 훅이 남은 상태의 반복 제거, `-execdir`, `-or`, `,`, 이중 부정을 테스트에 더했다. 나머지 뮤테이션은 더하지 않았다 |
| S-1, S-6, S-7, S-9, S-10 | 고치지 않았다. 일부러 숨긴 표기이거나, 예전부터 있던 동작이거나, 데이터를 잃지 않는 드문 상태다 |
