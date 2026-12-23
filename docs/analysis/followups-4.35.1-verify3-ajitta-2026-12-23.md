---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 0, Important 1, Suggestion 5

4.35.1 후속 수정의 3차 독립 검증이다. 대상은 `git diff 22b7bc6e..6f7d872a`와 브랜치 전체이고, 비교 기준은 v4.35.1과 2차 검증 시점의 코드(777f9164)다. 테스트한 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `cache/scratch/followups/verify3-scratch/`에 있다. 삭제 명령은 실행하지 않았고, push는 임시 bare 저장소에 `--dry-run`으로만 했다.

2차의 C-1, I-1, I-3은 고쳐졌다. 2차의 I-2는 한 디렉터리의 블록만 있을 때 고쳐졌고, 남은 경우가 아래 I-1이다. 한 줄이면 고칠 수 있다.

## Important

### I-1. 다른 디렉터리의 블록과 엇갈린 블록을 지우면 사용자 줄이 사라진다 (G3)

`src/superclaude/cli/install_git_exclude.py:239`. 접두사가 다른 블록은 `continue`로 건너뛰므로 `taken`에 들어가지 않는다. 그래서 그 블록과 엇갈린 블록을 "겹치지 않음"으로 보고 통째로 자른다.

입력(`.git/info/exclude`, 최상위에서 `remove_git_exclude` 또는 `add_git_exclude`):

```text
a/
# >>> superclaude >>>
pkg/.claude/.superclaude_hooks/
# >>> superclaude (local scope) >>>
# <<< superclaude <<<
keep-me/
# <<< superclaude (local scope) <<<
z/
```

- 기대: `keep-me/`가 남는다. v4.35.1은 남긴다.
- 실제: 설치와 제거 모두 `keep-me/`를 지운다. 777f9164도 같으므로 이번 수정이 만든 문제는 아니다.
- 범위: 두 세대의 마커, 사용자 줄, `.claude/`와 `pkg/.claude/` 항목으로 만든 길이 6의 배열 48,600개에 설치·제거 순서 10가지를 적용했다. 6개에서 줄을 잃는다. 길이 4와 5의 5,472개에는 없고, 길이 7은 약 10%만 표본으로 보았는데 거기에도 있다.
- 등급: 두 세대의 마커가 엇갈린 파일은 손으로 고쳐야만 생긴다. 그래도 사용자 줄을 잃고 G3이 이 경우를 직접 적었으므로 Important로 두었다.

수정안: 건너뛰기 전에 그 블록의 범위를 `taken`에 더한다.

```python
if wanted is not None and block.prefix != wanted:
    taken.append((block.start, block.end))
    continue
```

복사본에서 길이 6의 48,600개와 길이 7의 28,166개를 다시 돌리니 잃는 경우가 0이다. 위 입력을 테스트에 더한다.

## Suggestion

1. **`?`만 있는 패턴** (`src/superclaude/scripts/destructive_guard.py:958`): `find ~ -name '??' -delete`와 `'???'`, `-path '*/?'`는 이름이 한 글자에서 세 글자인 것만 고르는데, 이번 수정으로 allow에서 deny로 바뀌었다. 반대로 `find ~ ! -name '??' -delete`는 거의 전부(시험한 66개 중 63개)를 고르는데 777f9164의 deny에서 allow로 바뀌었다(v4.35.1도 allow). `-regex '.*/..'`도 같은 이유로 deny지만 이것은 777f9164부터다. 실제로 쓸 일이 드문 명령이라 Suggestion이다. 수정안: 마지막 `/` 뒤에 `*`나 `+`가 없으면 좁은 패턴으로 본다.
2. **`{}` 아래의 경로** (`destructive_guard.py:939`): `find ~ -type d -exec rm -rf {}/node_modules \;`가 v4.35.1의 allow에서 deny로 바뀌었다. 각 디렉터리의 `node_modules`만 지우는 명령이다. 문서가 적은 형태(좁히는 테스트 없이 `-exec rm`에 닿음)에는 들어가므로 Suggestion이다. 수정안: `w.rstrip("/*") == "{}"`인 단어가 있을 때만 막는다.
3. **`:/글` 표기** (`destructive_guard.py:785`): `git push -f origin :/fix:main`은 allow다. git은 마지막 `:`에서 나누므로 dry run이 `main`의 forced update를 보인다. v4.35.1도 allow다. 수정안: `rsplit(":", 1)`.
4. **테스트가 지키지 않는 동작**: 뮤테이션 61개 중 46개가 빨강, 15개가 녹색이다.
   - guard(37개 중 11개 녹색): `-o`가 참 쪽을 합치는 것, 거짓 쪽을 교집합으로 하는 것(2개), 그룹 안의 `-or`와 `,`, `-type f,l`의 둘째 글자, `-regex '.+'`, `-group`, `-uid`, `-gid`, `-links`. 2차 "반영" 표가 더했다고 적은 `-or`와 `,`의 행은 deny를 기대하는데, 처리를 빼도 남은 단어를 새 식으로 다시 읽어 deny가 나온다. `\( -name a , -name b \) -delete`처럼 allow를 기대하는 행이 필요하다.
   - exclude(16개 중 3개): 겹친 블록 앞의 짝 없는 마커를 지우는 것, 겹침을 마지막 두 마커로만 보는 것, `remove_git_exclude`의 `legacy_gitignore_problem` 검사
   - inventory(8개 중 1개): 손으로 지울 블록이 있을 때 "No SC block found"를 더 찍지 않는 것
5. **docstring 줄바꿈** (`destructive_guard.py:14`): 문단을 고치면서 한 줄이 120자가 됐다. 내용은 맞다.

I-1과 1~3의 수정안을 함께 넣은 복사본에서 `test_destructive_guard.py`와 `test_install_git_exclude.py`는 379개가 모두 통과했다.

## 기준별 재현

| 기준 | 충족 | 방법 |
|---|---|---|
| G1 | 예 | 무작위 push 명령 34,394개를 임시 bare 저장소에 `git push --dry-run --porcelain`으로 돌려 guard와 대조했다. `main`이나 `master`를 강제로 바꾸거나 지우는데 allow인 것은 S-3의 표기뿐이고 v4.35.1도 allow다. v4.35.1이 deny였는데 약해진 것은 1개로, bare `:`가 함께 있는 조합이고 ask다. 2차 C-1의 두 줄은 deny이고 손으로 쓴 43행도 기대와 같다 |
| G2 | 예 | 크기, 소유자, 권한, 링크 수의 부정형은 모두 allow다. 손으로 쓴 `find` 94행 가운데 거의 전부를 고르는데 allow인 것은 9행이고, 모두 허용하기로 한 형태다. 그 밖의 예외는 S-1의 `! -name '??'`다 |
| G3 | 아니요 | I-1. 디렉터리가 하나면 표본 54,376개(길이 7의 1/4과 길이 8의 일부)에서 반복 실행까지 잃은 줄이 0이다. CRLF, 줄바꿈 없이 끝나는 마커, 무작위 설치·제거 600회도 정상이고, 600회 뒤 파일이 처음과 같다 |
| G4 | 예 | exclude 8상태 × `.gitignore` 11상태 × scope 2 = 176조합. 고칠 수 없는 `.gitignore`의 블록은 따로 한 줄로 나오고 건너뜀이 1 늘어난다(10에서 11). 실패가 없는 조합에서 dry run과 실제의 수가 같고, 반복 제거는 `0 removed`다 |
| G5 | 예 | CHANGELOG, README, ARCHITECTURE, scripts README, docstring, 안내 문구를 코드와 대조했다. S-1의 패턴에서만 "좁히는 테스트가 없을 때"가 어긋난다 |
| G6 | 예 | 옛 버전 9개에서 재설치와 제거 108조합 정상. CLI로 v4.35.1에서 올리면 untracked 2개가 0개, 블록 1개가 2개가 되고, 모두 제거하면 exclude 파일이 처음과 같다. 여러 줄 스크립트 13,101개를 bash와 대조했을 때, 실행되는데 deny에서 약해진 것은 0건이다. 이 저장소의 글 1,900조각 × 9형태에서 v4.35.1과 다른 판정은 0건이다. 문서와 다르게 새로 막히는 명령은 S-1뿐이다 |

**종류 집합(`f`, `d`):** `-type`, `-xtype`, 목록, 그룹, 부정, `,`를 섞은 식 약 18,000개를 GNU find 4.9.0과 대조했다(`-delete` 자리에 `-fprintf`). 어긋난 것은 37개다. 출력해 살펴본 36개 중 35개에 `,`가 들어 있다. find 4.9.0은 `\( -type d , -false \) -print`에서 디렉터리를 출력하는데, 목록의 값은 마지막 식의 값이므로 아무것도 나오지 않아야 하고 bfs 4.1.1은 그렇게 한다. 나머지 1개는 guard가 더 막는 쪽이다. 집합 연산에서 잘못은 찾지 못했다.

**조용해진 호출자:** 없다. `remove_git_exclude`를 부르는 곳은 `install_inventory.py:649` 하나이고, 그 앞에서 손으로 지울 블록을 먼저 알린다. 고칠 수 없는 exclude 파일은 v4.35.1처럼 시작할 때 거절한다.

**게이트(보고서 작성 전):** pytest `4486 passed, 3 skipped`, `ruff format --check .` 269 files, `ruff check .` 통과, `make typecheck` 54 files 문제 없음. 뮤테이션은 복사본에서만 했고 워크트리의 `git diff --stat`은 비어 있다.

## 확인하지 않은 것

- Windows, macOS, BSD find, zsh와 이 브랜치의 CI 실행 결과
- 실제 원격으로의 push, 실제 Claude Code 세션에서의 훅 동작
- 두 디렉터리가 섞인 길이 7 이상의 배열 전부(길이 7의 표본만), 디렉터리 셋 이상이 엇갈린 배열
- 2차 S-3(`find` 단어로 채운 100 KB 입력이 36초 걸림)은 그대로다. 고치지 않기로 한 항목이라 다시 따지지 않았다
- `--remove-mcp` 경로, root 사용자로 실행한 읽기 전용 파일 처리

## 반영

| 지적 | 처리 |
|---|---|
| I-1 | 제안대로 다른 디렉터리의 블록 범위도 겹침 검사에 넣었다. 두 디렉터리의 항목과 두 세대의 마커로 만든 길이 6 이하의 배열 81,270개에서 잃은 줄이 0이다(길이 5까지는 설치·제거 순서 84가지, 길이 6은 20가지) |
| S-1, S-2, S-3 | 제안대로 고치고 테스트를 더했다. `{}/*`는 계속 막는다 |
| S-4 | 그룹 안의 `-or`와 `,`가 allow를 내는 행과 `-regex '.+'`를 더했다. 나머지 뮤테이션은 더하지 않았다 |
| S-5 | 문단을 다시 나눴다 |
