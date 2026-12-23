---
status: complete
revised: 2026-12-23
---

# 수정 후 병합: Critical 0, Important 1, Suggestion 2

4.35.1 후속 수정의 6차 독립 검증이다. 대상은 `git diff ea192691..a292d8de`, 비교 기준은 v4.35.1이다. 패키지는 이 워크트리의 `src/superclaude/__init__.py`에서 import됐다(`superclaude.__file__`로 확인). 스크립트와 출력은 `verify6-scratch/`에 있다.

## Important

### I-1. 따옴표 없는 `${B:?branch not set}`에서 확인이 빠진다 (G1)

`src/superclaude/scripts/destructive_guard.py:781`. bash는 `${…}` 안의 공백에서 단어를 나누지 않지만 `_split`은 나눈다. refspec이 `HEAD:${B:?branch`로 들어오고 닫는 `}`가 없어 새 치환이 걸리지 않는다. 대상은 `?branch`로 읽힌다.

| 입력 | v4.35.1 | 지금 | 기대 |
|---|---|---|---|
| `git push -f origin HEAD:${B:?branch not set}` | ask | allow | ask |
| `git push origin +HEAD:${B:?branch not set}` | ask | allow | ask |
| `git push -f origin HEAD:${B:?missing; set B}` | ask | allow | ask |
| `git push -f origin ${B:?branch not set}` | allow | allow | ask |
| `git push origin :${B:?branch not set}` | allow | allow | ask |
| `git push origin --delete ${B:?branch not set}` | allow | allow | ask |

- 실제 결과: `B=main`으로 bash에서 `git push --dry-run`을 돌리면 앞의 네 줄은 `main`을 강제 갱신하고 뒤의 두 줄은 지운다. 큰따옴표로 감싸면 모두 ask다.
- 등급: 5차 I-1과 같은 회귀(ask가 allow로 약해짐)가 남은 것이다. `${값:?설명}`은 값이 비었을 때 멈추려고 쓰는 흔한 표기다. deny였던 것은 없어 Critical은 아니다.
- 수정안: 닫히지 않은 `${`도 단어 끝까지 `$` 하나로 바꾼다.

```python
while (known := re.sub(r"\$\{[^{}]*(?:\}|\Z)", "$", ref)) != ref:
```

복사본에서 여섯 줄이 모두 ask가 되고 `VERDICTS` 320행이 그대로 맞는다. `-f origin refs/tags/${T:?tag not set}`과 강제가 아닌 `HEAD:${B:?branch not set}`은 allow 그대로다.

## Suggestion

1. **값이 비거나 옵션을 담는 경우**: `git push origin "$S:main"`은 `S`가 비면 `main`을 지우고, `"${S:-+HEAD:main}"`과 `${F:+-f} origin main`은 강제 갱신이 된다. 모두 allow이고 v4.35.1도 같다. 평범한 push와 구별되지 않으니 그대로 두기를 권한다.
2. **깊은 중첩의 시간**: 겹 수의 제곱으로 는다. 2,000겹 0.16초, 8,000겹 2.4초다(v4.35.1은 0.01초).

## 기준별 재현

| 기준 | 충족 | 방법 |
|---|---|---|
| G1 | 아니요 | I-1. 옵션, `+`, 원본, 대상 31개, 여러 refspec, 표기(큰따옴표, 따옴표 없음, `bash -c`, `eval`)를 섞은 명령 16,740개를 환경 넷에서 `git push --dry-run`과 대조했다. `main`/`master`를 강제 갱신하거나 지우는데 allow인 50개가 모두 I-1의 표기다. v4.35.1보다 약한 600개 중 456개는 태그 push(이전의 오탐), 144개는 I-1의 표기다 |
| G2 | 예 | 셸 값이 든 평범한 push와 태그 push 19개가 모두 allow다. 반복은 바뀔 때마다 `${`가 하나 줄어 끝난다. 짝이 맞지 않는 괄호를 섞은 무작위 단어 100,000개의 최댓값은 0.002초, 10만 자 단어는 0.04초 이하다. 예외는 S-2다 |
| G3 | 예 | CLI로 최상위와 `pkg/`에 설치하고 블록 안에 사용자 줄 9개를 넣은 뒤 재설치와 제거를 했다. 사라진 것은 그 블록 자신의 `.claude/`나 `CLAUDE.local.md`로 시작하는 줄뿐이다. |

새 테스트 10행은 반복을 빼면 6행이 빨강이 되고, 나머지 4행은 과잉 차단을 막는 행이다.

**게이트:** 전체 테스트 4513 passed, 3 skipped(파일 77개를 둘로 나눠 `uv run pytest -q`를 동시에 돌렸다), `ruff format --check .`, `ruff check .`, `make typecheck` 통과.

## 확인하지 않은 것

- 1~5차가 다룬 나머지 브랜치
- 중괄호 확장(`{main,dev}`), 원격 이름이나 명령 전체가 셸 값인 push
- Windows, macOS, CI, 실제 원격으로의 push, 실제 세션의 훅

## 반영

| 지적 | 처리 |
|---|---|
| I-1 | 닫히지 않은 `${`도 단어 끝까지 셸 값으로 본다. 제안한 정규식 대신 한 번 훑는 함수로 썼다. 정규식은 닫히지 않은 `${` 20,000개에서 39초가 걸렸다. 표의 입력을 테스트에 더했고, 이 보고서의 대조 스크립트(`grid6.py`)를 고친 코드에 돌리면 놓친 것이 50개에서 0개가 되고 약해진 것은 태그 push 456개뿐이다 |
| S-1 | 권고대로 두었다 |
| S-2 | 위 함수로 겹 수와 상관없이 선형이다 |
