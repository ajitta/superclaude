---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 1, Important 3, Suggestion 7

4.35.1 후속 수정의 2차 독립 검증이다. 대상은 `git diff b2252060..777f9164`이고, 비교 기준은 v4.35.1과 1차 검증 시점(b2252060)의 코드다. 테스트한 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `cache/scratch/followups/verify2-scratch/`에 있고, HOME과 CLAUDE_CONFIG_DIR도 그 아래로 돌렸다. 삭제나 강제 push 명령은 실행하지 않았다.

1차의 지적은 대부분 고쳐졌다. 병합 전에 고칠 것은 아래 넷이고, 모두 몇 줄짜리 수정이다.

## Critical

### C-1. `git push -f origin tag v1:main`이 deny에서 allow로 바뀌었다

`src/superclaude/scripts/destructive_guard.py:768`. `tag` 다음 단어를 보지 않고 건너뛴다.

| 입력 | v4.35.1 | b2252060 | 777f9164 |
|---|---|---|---|
| `git push -f origin tag v1:main` | deny | deny | **allow** |
| `git push --force origin tag v1:refs/heads/main` | deny | deny | **allow** |

- 기대: deny. git은 `tag X`를 글자 그대로 `refs/tags/X`로 바꾼다(git 2.43.0 `builtin/push.c:108-115`). 그래서 첫 명령은 refspec `refs/tags/v1:main`이 되고, `-f`와 함께 원격 `main`을 태그 v1로 덮는다.
- 실제: `superclaude hook destructive_guard`도 아무것도 출력하지 않는다.
- 등급: "v4.35.1이 막던 위험한 명령이 통과"라는 문구를 그대로 적용했다. 이렇게 쓰는 사람은 드물다. `git push` 실행이 금지라 git의 동작은 소스로만 확인했다.

수정안: 다음 단어를 건너뛰지 말고 `refs/tags/<단어>`로 바꿔 같은 판정에 넣는다. `tag main`은 `refs/tags/` 검사에서 그대로 통과하고, `tag v1:main`은 `:` 뒤의 `main`으로 막힌다.

## Important

### I-1. 부정된 크기, 소유자, 권한 테스트를 아직 "좁히지 않음"으로 본다 (G1)

`destructive_guard.py:954`. 시간 비교만 `_FIND_SPLIT`이고, 값을 받는 나머지 테스트는 모두 `_FIND_FEW`라 부정하면 "거의 전부"가 된다.

| 입력 | v4.35.1 | 777f9164 | GNU find가 고른 수(항목 22개 중) |
|---|---|---|---|
| `find ~ -type f ! -size -100M -delete` (100M 이상만) | allow | **deny** | 1 |
| `find ~ ! -user me -delete` (남의 소유만) | allow | **deny** | 0 (`-type f`를 붙여 확인) |
| `find ~ ! -type f ! -type d -delete` | allow | **deny** | 0 |

`! -perm -u+r`, `! -links 1`, `! -group root`도 deny다. 기대는 allow다. 첫 행은 1차 I-1의 `! -mtime -30`과 같은 모양이고, CHANGELOG는 "with no test narrowing it"일 때만 막는다고 적었다.

수정안: `-size`, `-user`, `-group`, `-uid`, `-gid`, `-perm`, `-links`, `-inum`을 `_FIND_SPLIT`으로 옮긴다. 부정이 "거의 전부"인 것은 이름과 경로 계열, `-empty`, `-type l` 같은 것만 남긴다.

### I-2. 같은 세대의 마커가 중첩되면 사용자 줄이 지워진다 (G3, 이번 수정이 만든 회귀)

`src/superclaude/cli/install_git_exclude.py:227`. 안쪽 블록을 자르면 남은 바깥 시작 마커와 끝 마커가 새 짝이 되고, 다음 반복이 그 사이를 자른다.

입력(`info/exclude` 또는 `.gitignore`):

```text
u1
# >>> superclaude >>>
# >>> superclaude >>>
.claude/.superclaude_hooks/
# <<< superclaude <<<
keep-me/
*.secret
# <<< superclaude <<<
u2
```

- 기대: `keep-me/`와 `*.secret`이 남는다. v4.35.1과 b2252060은 남긴다.
- 실제: `u1`, `u2`만 남는다.

두 세대의 마커, 사용자 줄, 블록 항목으로 만든 길이 7 이하의 모든 배열 219,702개를 v4.35.1과 비교했다. 955개에서 v4.35.1이 지킨 줄을 잃는다. 1차 I-3의 세 모양은 모두 고쳐졌다. 손으로 고친 파일에서만 생기므로 1차 I-3과 같은 등급으로 두었다.

수정안: 블록을 자를 때, 그 앞에 짝 없이 남은 같은 세대의 시작 마커 줄도 함께 지운다. 복사본에서 시험하니 955개가 58개로 줄었다. 남은 58개 중 살펴본 것은 두 세대가 세 겹으로 엇갈린 모양이다. 위 입력을 테스트에 더한다.

### I-3. 배포되는 글 두 곳이 코드와 다르다

- `CHANGELOG.md:15`: UTF-8이 아니거나 읽기 전용인 `.gitignore`의 블록이 "counts as skipped"라고 적었다. exclude 블록이 함께 있으면 세지 않는다. 정상 설치에는 늘 exclude 블록이 있으므로 이쪽이 보통이다. CLI로 설치한 뒤 그런 `.gitignore`를 두고 제거하면 `9 removed, 2 skipped`이고, 문제의 `.gitignore`가 없을 때와 같은 수다. 1차 보고서 "반영" 표의 I-4 행("건너뜀으로 센다")도 같은 이유로 틀리다. 원인은 `src/superclaude/cli/install_inventory.py:638`의 `not locations and by_hand`다.
- `destructive_guard.py:36`: 따옴표가 깨진 명령은 "gets the pre-tokenizer regex verdict **instead**"라고 적었다. 이제는 깨진 곳 앞의 명령도 판정한다. `:24`의 "an `rm` or `git` word later on the line"에도 `find`가 빠졌다.

수정안: `by_hand`이면 `locations`와 무관하게 `skipped`를 1 올리고, 경고를 ✅ 줄에 붙이지 말고 따로 찍는다. docstring 두 문장을 고친다.

## Suggestion

1. **넓은 값으로 전부 지우는 식**: `find ~ -name '?*' -delete`, `find ~ -path "$HOME/*" -delete`, `find / -regex '.+' -delete`, `find / -size +0 -delete`, `find ~ -user $USER -delete`는 allow다. GNU find로 재 본 넷(`-user` 제외)은 22개 중 21~22개를 고른다. v4.35.1도 통과시켰다. 패턴 검사의 strip 문자에 `?`와 `+`를 더하고, root나 home으로 시작해 `/*`로 끝나는 `-path`를 넓은 것으로 보면 앞의 셋이 닫힌다.
2. **태그 표기 하나**: `git push origin :tags/$T`와 `--delete tags/$T`는 ask다. git에서 `tags/x`는 태그이므로 `refs/tags/`와 같이 다룰 수 있다.
3. **시간**: 모르는 명령 뒤에 `find` 단어가 많으면 `_safety_net`(`:979`)이 제곱으로 느려진다. `find / `를 채운 100 KB가 35초이고 v4.35.1은 0.05초다. 훅 제한은 5초라서, 넘기면 판정 없이 지나갈 수 있다. `rm`을 채운 입력은 v4.35.1도 45초이므로 새 종류의 문제는 아니다. 보통의 100 KB 입력은 깨진 따옴표가 있어도 0.13초 안에 끝난다.
4. **아포스트로피가 든 PR 본문**: `gh pr create --body "After this, git push --force works.<줄바꿈>It doesn't ask."`가 allow에서 ask로 바뀌었다. 아포스트로피가 없는 같은 본문은 v4.35.1도 ask이고, docstring이 이런 글도 판정한다고 적었으므로 우연한 통과가 사라진 것이다. 아래 말뭉치 비교에서는 이런 변화가 1차 보고서 자신의 글에서만 나왔다.
5. **일부만 실패한 제거**: 디렉터리가 쓰기 금지이고 `.gitignore`에 블록만 있으면, exclude 블록은 지웠는데 `❌ .git/info/exclude SC block removed: …; ⚠️ Failed to migrate …`와 `0 removed, 1 failed`가 나온다. dry run은 1개를 지운다고 한다. 실패 집계는 맞고 문구만 어색하다.
6. **테스트가 지키지 않는 동작**: 뮤테이션 56개 중 34개가 빨강, 22개가 녹색이다.
   - guard(41개 중 17개 녹색): `-o`가 참 쪽과 거짓 쪽을 합치는 식, 그룹이 앞 조건을 물려받는 것, `-ok`, `+` 종결자, `-xtype`, `-type d`, `-D`의 값, `-fprintf`의 값 개수, 값이 없는 `-empty`, `-quit`. `-or`와 `,`는 테스트가 있지만 처리를 빼도 녹색이다. 최상위에서는 남은 단어를 새 식으로 다시 읽어 결과가 같기 때문이므로, 그룹 안의 행이 필요하다.
   - inventory(8개 중 3개): 다시 쓰지 못한 `.gitignore`를 실패로 보고하는 것, `skipped` 집계(I-3), 경고를 두 번 찍지 않는 것
   - exclude(7개 중 2개): `_migrate_legacy_gitignore`의 사전 검사, `.gitignore` 메시지가 있을 때 "no SC block"을 생략하는 것
7. **이름에 `\r`이 든 디렉터리**: 설치가 ✅를 내지만 exclude 파일은 그대로이고 설치한 파일이 untracked로 보인다. 사용자 줄은 남는다. v4.35.1도 같다.

## 기준별 재현

| 기준 | 충족 | 방법 |
|---|---|---|
| G1 | 아니요 | 손으로 쓴 `find` 94행. 정리 명령 가운데 I-1의 부정형 6행만 어긋났다. 1차 I-1의 표는 모두 allow다 |
| G2 | 예 | 자체 문법 fuzz 약 18,500식을 GNU find 4.9.0과 대조했다(`-delete`와 `-exec rm` 자리에 `-fprintf`). 거의 전부 지우는데 allow인 식은, 허용하기로 한 시간 비교와 `-exec` 테스트를 빼면 1개다. `! -mindepth 0`이 든 식이라 실제로 쓸 일이 없다. 넓은 값은 S-1 |
| G3 | 아니요 | I-2. 1차의 세 모양과 짝 없는 마커는 줄을 지킨다 |
| G4 | 부분 | exclude 8상태 × `.gitignore` 11상태 × scope 2 = 176조합을 dry run, 실제, 반복으로 돌렸다. 남은 블록을 지웠다고 센 경우와 사용자 줄을 잃은 경우는 0이고, 반복 제거는 늘 `0 removed`다. dry run과 실제의 수는 실패가 있는 조합에서만 다르다(S-5). 건너뜀 집계는 I-3 |
| G5 | 예 | 여러 줄 스크립트 30,294개 × 위험한 명령 3종을 bash와 대조했다. bash가 실행하는데 deny에서 약해진 것은 0건이다. 실행되는데 새 guard가 놓친 385개는 v4.35.1도 놓쳤고, 살펴본 표본은 깨진 백틱이나 `$(` 뒤의 명령이다. 이 저장소의 커밋 메시지, 문서, 코드 10,200조각을 9가지 형태로 넣었을 때 b2252060에서 바뀐 판정은 1차 보고서의 글 3조각뿐이다 |
| G6 | 부분 | push 39행. `main`/`master` 브랜치 삭제는 모든 표기에서 deny이고 태그 삭제는 S-2만 ask다. 모르는 실행기 뒤의 `find`도 판정한다. C-1이 같은 코드에서 나왔다 |
| G7 | 예 | 옛 버전 9개에서 재설치와 제거 108조합 모두 정상. CLI로 v4.35.1 → 새 버전 업그레이드: untracked 2개가 0개로, 블록 1개가 2개로 바뀌고, 모두 제거한 뒤 exclude 파일이 처음과 같다. user scope 반복 제거는 `0 removed`이고 재시작 안내가 없다 |

**잘못된 입력:** 짝이 안 맞는 괄호, 끝의 `!`, 양끝의 연산자, 단어 10만 개, 무작위 단어열 96만 개에서 `_find_deletes_all`은 예외를 내지 않았고 60 ms 안에 끝났다. `_strip_block`은 21만 배열 모두에서 끝났고, 다른 디렉터리의 블록 2,999개를 건드리지 않았다.

**설치 쪽:** `add_git_exclude`는 고칠 수 없는 `.gitignore`를 그대로 두고 손으로 지우라고 알리며, exclude 블록은 정상으로 쓴다(11상태).

**guard를 설명하는 글:** README, ARCHITECTURE, scripts README, 두 안내 문구는 서로 맞고 코드와도 맞다. SECURITY, PRD, hooks README는 세부를 적지 않는다. 어긋난 곳은 I-3의 CHANGELOG와 docstring이다. "좁히는 테스트가 없을 때"라는 문구는 I-1을 고치면 맞는다.

**게이트(보고서 작성 전):** pytest `4461 passed, 3 skipped`, `ruff format --check .` 269 files, `ruff check .` 통과, `make typecheck` 54 files 문제 없음. 뮤테이션은 복사본에서만 했고 워크트리의 `git diff --stat`은 비어 있다.

## 확인하지 않은 것

- `git push`의 실제 실행. C-1과 태그 표기는 git 소스와 guard 판정으로만 확인했다
- Windows, macOS, BSD find, zsh와 이 브랜치의 CI 실행 결과
- 실제 Claude Code 세션에서 훅이 5초를 넘겼을 때의 동작
- `--remove-mcp` 경로, root 사용자로 실행한 읽기 전용 파일 처리
- I-1과 C-1의 수정안을 적용한 코드. I-2의 수정안만 복사본에서 시험했다

## 반영

| 지적 | 처리 |
|---|---|
| C-1 | `tag X`를 `refs/tags/X`로 바꿔 같은 판정에 넣는다. 임시 저장소에서 `git push --dry-run`으로 `refs/tags/v1:refs/heads/main (forced update)`를 확인했다 |
| I-1 | 크기, 소유자, 권한, 링크 수 테스트는 부정돼도 좁히는 것으로 본다. `-inum`은 옮기지 않았다(부정하면 거의 전부다). `find` 판정은 이제 파일과 디렉터리를 따로 추적하므로 `! -type f ! -type d`도 통과한다 |
| I-2 | 블록 위치를 원본에서 한 번만 찾고, 앞선 블록과 겹친 블록과 짝 없는 시작 마커는 마커 줄만 지운다. 길이 7 이하이고 사용자 줄이 든 배열 238,267개에서 v4.35.1이 지킨 줄을 잃는 경우는 한 번 지울 때도, 두 번 지울 때도 0이다 |
| I-3 | 손으로 지울 블록은 exclude 블록이 있어도 따로 한 줄로 알리고 건너뜀으로 센다. docstring 두 곳을 고쳤다 |
| S-1, S-2 | `-name '?*'`와 `-regex '.+'`를 넓은 패턴으로 보고, `tags/`도 태그로 본다. `-path "$HOME/*"`, `-size +0`, `-user $USER`는 그대로 통과한다 |
| S-6 | 그룹 안의 `-or`와 `,`, 그룹이 물려받는 앞 조건, `-ok`, `-xtype`, `-type d`, 다시 쓰지 못한 `.gitignore`의 실패 보고, 건너뜀 집계를 테스트에 더했다 |
| S-3, S-4, S-5, S-7 | 고치지 않았다. 일부러 만든 입력이거나, 문서에 적힌 동작이거나, 예전부터 있던 드문 상태다 |
