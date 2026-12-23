---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 0, Important 2, Suggestion 3

4.35.1 후속 수정의 5차 독립 검증이다. 대상은 `git diff 0ab315d5..45ceef5d`, 비교 기준은 v4.35.1과 4차 시점의 코드(0ab315d5)다. 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `cache/scratch/followups/verify5-scratch/`에 있다.

## Important

### I-1. `${BRANCH:-main}`의 콜론에서 refspec을 나눠 확인이 빠진다 (G3, G4)

`src/superclaude/scripts/destructive_guard.py:784`와 `:787`. 마지막 `:`이 셸 값 안의 콜론이면 대상이 `-main}`으로 읽힌다. `$`가 없으니 ask가 되지 않는다.

| 입력 | v4.35.1 | 4차 | 지금 | 기대 |
|---|---|---|---|---|
| `git push -f origin "HEAD:${BRANCH:-main}"` | ask | allow | allow | ask |
| `git push origin "+HEAD:${BRANCH:-main}"` | ask | allow | allow | ask |
| `git push origin ":${BRANCH:-main}"` | allow | allow | allow | ask |
| `git push origin --delete "${BRANCH:-main}"` | allow | allow | allow | ask |
| `git push origin ":${B%:*}"` | allow | ask | allow | ask |

- 실제 결과: `BRANCH` 없이 bash에서 `git push --dry-run`을 돌리면 앞의 두 줄은 `main`을 강제 갱신하고 다음 두 줄은 지운다.
- 원인: 앞의 두 줄은 c421fdd2가 `split(":", 1)`을 `rsplit`으로 바꾸면서 생긴 회귀다. 4차가 놓쳤다. 마지막 줄은 이번 diff의 `rfind`가 만들었다.
- 등급: v4.35.1의 판정이 deny가 아니라 ask여서 Important로 뒀다. headless 세션은 ask를 거절하므로, 그 세션에서는 막히던 강제 push가 통과한다. `${값:-기본값}`은 흔한 표기다. docstring의 "a destination only the shell knows … forced or deleted"와 CHANGELOG의 "asks first"도 이 표기에서는 거짓이다.
- 수정안: `plus`를 구하기 전에 `${…}`를 `$` 하나로 바꾼다. 겹친 값이 있어 반복한다.

```python
while (one := re.sub(r"\$\{[^{}]*\}", "$", ref)) != ref:
    ref = one
```

복사본에서 위 다섯 줄이 모두 ask가 된다. `:/fix:main`, `HEAD:${B:-main}`(강제 아님)은 allow, `:main`은 deny 그대로다. `test_destructive_guard.py` 331개도 통과한다.

### I-2. CHANGELOG의 "A line you added inside a block now stays"가 넓다 (G4)

`CHANGELOG.md:13`. 블록 안의 `.claude/`나 `CLAUDE.local.md`로 시작하는 줄은 지워진다. 동작은 받아들이기로 한 것이지만 문장에는 예외가 없고, 이 블록에 손으로 넣을 법한 줄이 바로 `.claude/…`다.

- 입력: 최상위 블록의 끝 마커 앞에 `.claude/my-notes/`를 넣고 재설치하거나 제거한다.
- 기대(문장대로): 줄이 남는다.
- 실제: 두 경우 모두 줄이 사라지고 `git status`가 빈 출력에서 `?? .claude/`로 바뀐다. v4.35.1도 지웠으므로 틀린 것은 문장이다.
- 수정안: 문장 끝에 "unless it starts with that block's own `.claude/` or `CLAUDE.local.md` path; keep such a line outside the block"을 더한다. `_strip_block`의 docstring은 정확하다.

## Suggestion

1. **접두사를 사용자 줄에서 읽는다** (`src/superclaude/cli/install_git_exclude.py:222`): 시작 마커 바로 다음에 `!.claude/.superclaude_hooks/`나 `sub/.claude/.superclaude_hooks/`를 넣으면 블록을 찾지 못한다. 재설치하면 블록이 둘이 되고 제거 뒤에 하나가 남는다. 잃는 줄은 없고, 우리 항목 뒤에 넣으면 문제가 없다.
2. **테스트**: 뮤테이션 23개 중 17개가 빨강이다. 녹색 6개는 모두 맞는 코드에 대한 빈틈이다. 짝 없는 마커를 남기기, 한 번만 돌기(무작위 배열에서도 두 번째 자르기는 한 번도 필요 없었다), 접두사 비교를 부분 문자열로 바꾸기, 줄바꿈 없는 마지막 마커, 블록만 있던 파일의 빈 첫 줄, `removeprefix("./")`를 `lstrip("./")`로 바꾸기다.
3. **파일 끝의 빈 줄**: 설치하고 제거하면 `a`는 `a\n`, `a\n\n\n`은 `a\n`이 된다. v4.35.1도 같고 패턴의 뜻은 바뀌지 않는다.

## 기준별 재현

| 기준 | 충족 | 방법 |
|---|---|---|
| G1 | 예 | 마커 두 세대, 두 디렉터리의 항목, 사용자 줄로 만든 길이 6 배열 전부(144,495개)와 접두사 여덟 개를 섞은 길이 3~25 무작위 배열 약 416,000개. 잃은 사용자 줄, 순서 변화, 다른 디렉터리의 줄 손실, "changed?" 오류, 두 번째 제거의 발견이 모두 0이다. 한 번 돌 때마다 마커가 줄어 끝난다 |
| G2 | 예 | 블록을 쓴 코드 14개 판(`.gitignore` 시절 3개, 이후 11개)으로 실제 블록을 쓰고 지금 코드로 제거와 재설치를 했다. 접두사 10개(와일드카드, 공백, 유니코드, `#`, `!`, `\`), 두 범위, LF와 CRLF, 끝 줄바꿈 유무에서 남은 줄 0, 블록만 있던 `.gitignore`는 삭제됐다. CLI로 최상위와 `pkg/`에 설치하고 제거하면 바이트까지 같다. 예외는 S-1과 S-3이다 |
| G3 | 아니요 | I-1. `:/글:main`은 allow, 강제하면 deny, `./{}`는 deny다. 글자 그대로 쓴 `main`/`master`는 무작위 push 68,197개를 `git push --dry-run`과 대조해 강제 갱신이나 삭제가 allow인 것이 0개다. ask 22개는 모두 bare `:`가 있고, 그중 v4.35.1이 deny였던 1개는 `--no-force tag main -f :`다 |
| G4 | 아니요 | I-1과 I-2. 나머지 문장은 코드와 맞는다 |

**게이트:** `uv run pytest -q` 4503 passed, 3 skipped(이 보고서 포함), `ruff format --check .`, `ruff check .`, `make typecheck` 통과. 뮤테이션은 복사본에서만 했고 워크트리의 `git diff --stat`은 비어 있다.

## 확인하지 않은 것

- 길이 7 이상의 배열 전부(표본만), 태그 사이의 커밋이 쓴 블록
- Windows, macOS, BSD find, CI, 실제 원격으로의 push, 실제 세션의 훅
- 이번 diff가 건드리지 않은 find 식 평가, bash 대조, uninstall의 개수 표시
- I-1 수정안을 저장소의 글로 만든 명령에 돌린 오탐 비교

## 반영

| 지적 | 처리 |
|---|---|
| I-1 | 제안대로 `${…}`를 나누기 전에 `$` 하나로 바꾼다. 표의 다섯 줄과 겹친 값, 원본 쪽의 셸 값을 테스트에 더했다 |
| I-2 | CHANGELOG 문장에 예외를 적었다 |
| S-1, S-2, S-3 | 고치지 않았다. 잃는 줄이 없는 드문 상태, 맞는 코드에 대한 테스트 빈틈, v4.35.1과 같은 동작이다 |
