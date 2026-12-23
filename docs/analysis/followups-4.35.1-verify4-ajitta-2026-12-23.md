---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 0, Important 1, Suggestion 4

4.35.1 후속 수정의 4차 독립 검증이다. 대상은 `git diff 1bc4da98..9d818430`, 비교 기준은 v4.35.1과 3차 시점의 코드(1bc4da98)다. 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `cache/scratch/followups/verify4-scratch/`에 있다.

3차의 S-1, S-2, S-3은 제안대로 고쳐졌다. I-1은 그 입력에서는 고쳐졌지만 같은 종류의 손실이 남아 있다.

## Important

### I-1. 짝 없는 시작 마커가 있으면 사용자 줄이 여전히 사라진다 (G1)

`src/superclaude/cli/install_git_exclude.py:244`. 다른 디렉터리의 블록은 `block.start`부터만 `taken`에 들어간다. 그 앞의 짝 없는 시작 마커(`strays`)가 빠지므로, 그 마커를 품은 블록을 통째로 자른다.

입력(`.git/info/exclude`, `pkg/`에서 `remove_git_exclude` 또는 `add_git_exclude`):

```text
a/
# >>> superclaude (local scope) >>>
pkg/.claude/.superclaude_hooks/
keep-me/
# >>> superclaude >>>
# <<< superclaude (local scope) <<<
# >>> superclaude >>>
.claude/.superclaude_hooks/
# <<< superclaude <<<
z/
```

- 기대: `keep-me/`가 남는다. v4.35.1은 남긴다.
- 실제: 설치와 제거 모두 `keep-me/`를 지운다. 1bc4da98도 같으므로 이번 수정이 만든 문제는 아니다.
- 범위: 길이 6 이하는 없다. 길이 7은 배열 463,912개 중 7개다(한 단계).
- 등급: 손으로 고쳐 마커가 다섯 개 이상 엉킨 파일에서만 생긴다. 그래도 사용자 줄을 잃고 G1이 "어떤 배열도"라고 적었으므로 Important다.

수정안은 두 가지이고, 나를 권한다.

- 가. `taken.append((marks[0], block.end))`. 길이 7 전부에서 손실이 0이 된다. 그러나 길이 10 표본 13,537개 중 1개는 최상위와 `lib/`를 차례로 제거하면 줄을 잃고, 3개는 두 번째 제거가 블록을 또 찾는다.
- 나. 겹침을 따지지 않고 이 모듈이 쓴 줄만 지운다. 원하는 접두사의 블록에서 마커, 짝 없는 시작 마커, `{prefix}.claude/`나 `{prefix}CLAUDE.local.md`로 시작하는 줄만 자르고, 그런 블록이 없을 때까지 반복한다. 그 밖의 줄은 자르는 대상이 아니므로 배열과 순서에 상관없이 남는다. 시험한 구현은 `mkalt.py`다. 길이 5 전부와 길이 9, 10 표본 28,513개에서 손실과 두 번째 제거의 오류가 0이고, `test_install_git_exclude.py`와 `test_cli_install.py` 165개가 통과한다. 블록 안에 손으로 넣은 줄도 남는 점이 지금과 다르다.

## Suggestion

1. **`:/글:main`이 삭제로 읽힌다** (`src/superclaude/scripts/destructive_guard.py:783`): `git push origin :/fix:main`은 allow여야 하는데 deny다. dry run은 일반 갱신을 보인다. v4.35.1과 1bc4da98은 allow였다. 거의 쓰지 않는 표기라 Suggestion이다. 수정안: 삭제 조건을 `spec.rfind(":") == 0`으로 바꾼다.
2. **`-execdir rm`의 `./{}`** (`destructive_guard.py:941`): `find ~ -execdir rm -rf ./{} \;`가 1bc4da98의 deny에서 allow로 바뀌었다(v4.35.1도 allow). 임시 트리에서는 전부 지워졌다. G2가 적은 표기가 아니라 Suggestion이다. 수정안: 비교 전에 `w.removeprefix("./")`를 적용한다.
3. **`{}/x`를 지운 뒤의 `-delete`** (`destructive_guard.py:945`): `find ~ -type d -exec rm -rf {}/x \; -delete`도 deny에서 allow로 바뀌었다(v4.35.1도 allow). `rm -f`는 없는 경로에도 성공하므로 `-delete`가 모든 디렉터리에 닿는다. `-exec`를 좁히는 테스트로 보는 것은 허용하기로 한 동작이다.
4. **테스트와 문구**: `taken`에 `marks[0]`을 넣는 뮤테이션이 녹색이다. I-1의 입력을 테스트에 더하면 드러난다. 모듈 docstring의 "The destination is the part after ``:``"는 이제 마지막 `:` 뒤다.

1과 2의 수정안을 넣은 복사본에서 `test_destructive_guard.py` 329개가 통과했다.

## 기준별 재현

| 기준 | 충족 | 방법 |
|---|---|---|
| G1 | 아니요 | I-1. 마커 두 세대, 세 디렉터리의 항목, 사용자 줄로 만든 배열에 설치와 제거를 모든 순서로 적용했다. 길이 6 이하 54,440개(대칭 제외)는 3단계까지 손실 0이고 "changed?"와 두 번째 제거도 맞다. 같은 스크립트가 1bc4da98에서는 3차의 손실을 찾는다. 정상 파일 4,796개는 실제 함수로 원하는 블록만 빠진다. 길이 10 표본에서는 3개의 두 번째 제거가 블록을 또 찾는다 |
| G2 | 예 | 와일드카드만으로 된 패턴 440개와 부정형이 모두 규칙과 같다. `{}/node_modules`는 allow, `{}`, `{}/`, `{}/*`는 deny다 |
| G3 | 예 | 무작위 push 35,025개를 `git push --dry-run`과 대조했다. `main`이나 `master`를 강제로 바꾸거나 지우는데 allow인 것은 0개다. ask인 16개는 모두 bare `:`가 있고 v4.35.1도 ask다. 그런 명령에서 v4.35.1보다 약해진 것은 0개다 |
| G4 | 예 | 문서에 없이 새로 막히는 것은 S-1의 표기뿐이다. 손으로 쓴 182행은 허용하기로 한 형태를 빼면 기대와 같다. 이 저장소의 글 1,900조각 × 9형태는 v4.35.1과 판정이 같다. CHANGELOG는 코드와 맞고, docstring은 S-4의 문장만 정확하지 않다 |

**뮤테이션:** 27개 중 26개가 빨강, 녹색 1개는 S-4다. 복사본에서만 했고 워크트리의 `git diff --stat`은 비어 있다.

**게이트:** `ruff format --check .` 269 files, `ruff check .` 통과, `make typecheck` 54 files 문제 없음. 보고서를 쓴 뒤의 `uv run pytest -q`는 `4498 passed, 3 skipped`다(이 문장만 그 뒤에 고쳤다).

## 확인하지 않은 것

- 길이 8 이상의 배열 전부(표본만), 길이 7에서 두 단계 이상(표본만)
- Windows, macOS, BSD find, CI, 실제 원격으로의 push, 실제 세션의 훅
- 이번 diff가 건드리지 않은 bash 대조, 옛 버전에서의 업그레이드, uninstall의 개수 표시

## 반영

| 지적 | 처리 |
|---|---|
| I-1 | 권고한 "나"로 바꿨다. 블록에서 마커와 이 모듈이 쓴 항목(`{접두사}.claude/`, `{접두사}CLAUDE.local.md`)만 지우므로 겹침 계산이 없어졌다. 블록을 처음 쓴 릴리스(bd356afa)의 항목도 모두 이 두 모양이다. 세 디렉터리를 섞은 길이 7~14의 무작위 배열 150,000개에 설치·제거를 네 번씩 적용했을 때 잃은 줄과 두 번째 제거의 오류가 0이다. 블록 안에 사용자가 넣은 줄도 이제 남고, CHANGELOG에 적었다 |
| S-1, S-2 | 제안대로 고치고 테스트를 더했다 |
| S-3 | 고치지 않았다. 허용하기로 한 `-exec` 규칙이다 |
| S-4 | I-1의 입력을 테스트에 더하고 docstring 문장을 고쳤다. `marks[0]` 코드는 없어졌다 |
