---
status: complete
revised: 2026-12-23
---

# 정리 후 병합: Important 2, Suggestion 5

`git diff v4.35.1..2b661061`의 최종 상태를 읽었다. 동작을 바꿀 지적은 없다. 교체안은 복사본에서 확인했고("증명"), 합친 패치는 `cache/scratch/followups/audit-scratch/audit.patch`에 있다.

## Important

### I-1. `remove_git_exclude`가 실패를 성공으로 돌려주고 호출한 쪽이 다시 확인한다

`install_git_exclude.py:509`, `install_inventory.py:650`. `.gitignore`를 고쳐 쓰지 못해도 반환값은 `True`다. 그래서 8단계가 다시 읽고 `gi_ok = False`로 뒤집는다. 다음에 이 함수를 부르는 코드는 실패에 ✅를 붙인다.

```python
def _migrate_legacy_gitignore(project_root: Path) -> Tuple[bool, str]:
    """Remove the SC block from a legacy ``.gitignore``, if it holds one.

    Returns (False when a block there could not be removed, message or ``""``).
    """
    # 본문은 그대로, 반환값만:
    #   None → (True, "")      problem, "Failed to migrate" → (False, 메시지)
    #   "Could not read", "Migrated" → (True, 메시지)

# add_git_exclude: `_, legacy_msg = …`, `if legacy_msg:`

# remove_git_exclude
    legacy_ok, legacy_msg = True, ""
    if not legacy_gitignore_problem(project_root):
        legacy_ok, legacy_msg = _migrate_legacy_gitignore(project_root)

    def report(ok: bool, text: str) -> Tuple[bool, str]:
        return ok and legacy_ok, "; ".join(filter(None, (text, legacy_msg)))
```

8단계:

```python
        by_hand = legacy_gitignore_problem(project_root)
        …  # locations는 지금대로
        if by_hand:
            messages.append(f"⚠️  {by_hand}")
            skipped += 1
        elif not locations:
            messages.append(f"⏭️  No SC block found in {project_root}")
            skipped += 1
        if locations and dry_run:
            …  # 지금 그대로
        elif locations:
            …  # 지금의 else 분기에서 `if by_hand is None and …` 두 줄만 뺀다
```

### I-2. 판정표의 제목이 그 아래 행과 다르다

`tests/unit/test_destructive_guard.py:285, 325, 348`. "a tag is not a branch" 아래 29행 중 20행은 셸 값이나 `:/fix` 행이다. `-some-new-option` 행은 예외 `value != "-delete"`를 지워도 통과한다. 348행 구역(29행 → 20행):

- 지우는 아홉 행: `tag v1:refs/heads/main`, `"+HEAD:${BRANCH:-main}"`, `--delete "${BRANCH:-main}"`, `":refs/tags/${TAG:-v1}"`, 그리고 `${B:?branch not set}`를 쓴 `+HEAD:`, `-f origin` 단독, `:`, `--delete`, 강제 없는 `HEAD:`
- 맨 끝의 `tag v1:main`과 `:tags/$T`는 태그 행 옆으로, `${SRC:-x}` 두 행과 `"HEAD:${BRANCH:-main}"`는 `":${B%:*}"` 뒤로 옮긴다.
- `:/fix:main` 앞과 `HEAD:${B:?branch not set}` 앞에 제목을 넣는다.

```python
    # --- a colon in the source (`:/text` finds a commit) or in `${...}` does not
    # split the refspec, and the text of a `${...}` names no branch
    # --- an unquoted `${...}` holding a space arrives cut short
```

나머지:

- 285행 제목: `# --- which tests narrow, negated or not, and how groups combine them`
- 325행 제목: `# --- find's other words: options, actions and how many values each takes`
- `-some-new-option` 행: `("find ~ ! -some-new-option -delete", "deny"),  # an unknown word: no value`
- 겹치는 세 행을 지운다: `\( -name b , -type f \)`(`-name a` 행과 같다), `-name '???'`, `find / -execdir rm -rf {} \;`

`${…}` 치환은 강제, `+`, 삭제의 구분보다 먼저라 되풀이할 필요가 없다. 뮤턴트 396개 중 지운 12행만 잡는 것은 없다.

## Suggestion

### S-1. `_strip_block`의 반복은 돌지 않고, 접두사 비교가 두 곳에 있다

`install_git_exclude.py:227`. 마커와 항목의 배열 513,726개에서 두 번째 바퀴는 0번이었다. 접두사는 `_find_blocks`가 거르게 한다.

```python
def _find_blocks(content: str, prefix: Optional[str] = None) -> List[_Block]:
    """The SC blocks of ``prefix`` (unescaped; None: every one), either generation.
    …"""
    wanted = None if prefix is None else _escape_prefix(prefix)
    …
                found = _block_prefix(content[start:end])
                if wanted in (None, found):
                    blocks.append(_Block(start, end, found, starts))

# _strip_block: `while blocks := …` 대신. for 두 개의 안은 그대로다
    blocks = _find_blocks(content, prefix)
    ours = set()
    …
    return content, bool(blocks)

# has_exclude_block
        return bool(_find_blocks(_read_lines_lf(exclude_file)[0], prefix))
```

`_holds_local_block`도 `_find_blocks(content, prefix)`를 돌며 접두사 비교를 뺀다.

달라지는 경우는 하나다. `.claude/x/`에 설치한 블록이 최상위 블록 안에 끼어 있으면 빈 마커 두 줄이 남는다.

### S-2. 값 개수에 따라 단어표가 둘이고, 결과를 예외로 돌려준다

`destructive_guard.py:238, 252, 889`. `_FIND_ALL_VALUES`는 "모든 값"이 아니라 `_FIND_ALL`인 단어의 값 개수다. `-exec`의 끝을 찾는 반복문도 두 벌이다.

```python
# word: (how many values follow it, its sides)
_FIND_WORDS: dict[str, tuple[int, _Sides]] = {
    **dict.fromkeys((…"-depth"부터 "-writable"까지…), (0, _FIND_ALL)),
    **dict.fromkeys((…"-empty"부터 "-false"까지…), (0, _FIND_FEW)),
    "-quit": (0, _FIND_SPLIT),
    **dict.fromkeys((…"-mindepth"부터 "-fls"까지…), (1, _FIND_ALL)),
    "-fprintf": (2, _FIND_ALL),
}  # fmt: skip

# operand와 _find_exec_commands의 반복문 대신
def _find_exec_end(args: list[str], start: int) -> int:
    """Index of the ``;`` or ``+`` ending the ``-exec`` command at ``start``."""
    ends = (k for k in range(start, len(args)) if args[k] in (";", "+"))
    return next(ends, len(args))

# operand
        if word in _FIND_WORDS:
            values, sides = _FIND_WORDS[word]
            k += values
            return sides
# operand의 raise 두 곳 대신(`nonlocal k, deletes_all`)
            deletes_all = deletes_all or bool(reach)
# 끝의 try 대신. `deletes_all = False`는 listed 앞에 둔다
    while k < n and not deletes_all:
        listed(_FIND_KINDS)
        k += 1  # a stray `)`
    return deletes_all
```

### S-3. 엉킨 마커 테스트 다섯이 같은 일을 한다

`tests/unit/test_install_git_exclude.py:326, 360, 386, 435, 477`에서 시작하는 다섯이다. 하나로 합치면(import는 지금과 같다) 뮤턴트 12개 중 7개를 잡는다(지금은 6개).

```python
    # `new(`/`)new`, `old(`/`)old`: markers; `.`, `pkg`: an entry of the top
    # level's block and of pkg/'s; any other word: a line of the user's.
    @pytest.mark.parametrize("root", ["", "pkg"])
    @pytest.mark.parametrize("layout", [
        "u1 new( . old( . )old )new u2", "u1 old( . new( . )new )old u2",
        "u1 new( . old( . )new )old u2", "u1 new( . old( . new( . )new mine )old u2",
        "u1 old( . mine new( . )old new( . )new u2", "u1 new( pkg old( )new mine )old u2",
        "u1 old( pkg mine new( )old new( . )new u2",
        "u1 new( mine new( . )new mine2 )new u2", "u1 new( mine",
    ])
    def test_tangled_markers_leave_the_other_lines(self, git_repo, layout, root):
        (git_repo / "pkg").mkdir()
        entry = ".claude/.superclaude_hooks/"
        text = {"new(": MARKER_START, ")new": MARKER_END, ".": entry, "pkg": f"pkg/{entry}"}
        text |= dict(zip(("old(", ")old"), _LEGACY_MARKER_PAIRS[0]))
        own = text["pkg"] if root else entry

        def others(s: str) -> list[str]:
            return [x for x in s.splitlines() if x[:2] != "# " and x != own]

        before = "".join(text.get(word, word) + "\n" for word in layout.split())
        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.write_text(before, encoding="utf-8")
        # Twice: what the first run leaves must not pair up on the next one.
        for run in (remove_git_exclude, add_git_exclude) * 2 + (remove_git_exclude,):
            assert run(git_repo / root)[0]
            assert has_exclude_block(git_repo / root) is (run is add_git_exclude)
        assert others(exclude.read_text(encoding="utf-8")) == others(before)
```

### S-4. CHANGELOG 항목 둘이 길다

`CHANGELOG.md:13-14`. 600자와 642자다(4.35.0 평균 410자).

> - Local installs in several directories of one repository (the top level and `pkg/`, say) all stay out of git: each has its own superclaude block in `.git/info/exclude`. Each install used to replace the block of the last one, so git saw the earlier install's files as untracked. A line you added inside a block now stays, unless it starts with that block's own `.claude/` or `CLAUDE.local.md` path.
> - The Bash guard (`destructive_guard`) also blocks deleting `main` or `master` on the remote (`git push origin :main`, `--delete`, `-d`) and a `find` that deletes everything under `/` or the home directory (`find / -delete`; one narrowed by name, time or size passes). It reads bash's `$'...'` and `$"..."` quotes and judges the commands before a line with a broken quote.
> - The guard asks before deleting a remote branch named only by a shell value (`git push origin --delete $BRANCH`); a headless session denies it.

### S-5. 넓어진 규칙을 따라가지 못한 글과 이름

`destructive_guard.py`다.

- `:56`: `$BRANCH` 삭제는 ask다. → `Deleting any other named branch is allowed.`
- `:63`: 링크 수와 `-exec`가 빠졌다. → `a time, size, owner, permission, link-count or ``-exec`` test narrows whether or not it is negated.`
- `:142`: `_FORCE_PUSH_REASON`은 삭제에도 쓴다. → `_UNNAMED_BRANCH_REASON`

## 그대로 둘 것

| 대상 | 이유 |
|---|---|
| `_find_deletes_all`의 중첩 함수 다섯 | find 문법의 우선순위마다 하나다 |
| `_FIND_COMPARES`, `_FIND_PATTERNS`, `_FIND_EXEC_ALWAYS` | 서로 다른 규칙이다 |
| `_split`의 `segments` 인자 | 결과가 두 길로 나가지만 docstring이 설명한다 |
| `_mask_shell_values` | `_split`이 `${…}`를 한 단어로 읽으면 더 일반적이지만 다른 명령의 판정이 바뀐다 |
| `$'…'`와 `$$` 처리가 두 곳 | 하나는 닫는 괄호를 찾고 하나는 단어를 만든다 |
| `_Block.strays` | 남은 시작 마커가 사용자 줄을 건너 짝지어지는 것을 막는다 |
| README, ARCHITECTURE, scripts README | 서로, 그리고 코드와 맞는다 |

## 측정

줄 수, 괄호는 교체안(없으면 그대로)이다. 내용만 바뀐 `add_git_exclude`(66), `has_exclude_block`(10), `has_legacy_gitignore_block`(9)은 줄 수가 같다.

- `destructive_guard.py` 918 → 1207 (1209): `_find_deletes_all` 0 → 113 (108), `_split` 180 → 198, `_push_verdict` 50 → 63, `_mask_shell_values` 0 → 22, `_find_paren_close` 47 → 56, `_decode_ansi_c` 0 → 13, `_find_ansi_c_close` 0 → 8, `_rm_verdict` 30 → 25, `_is_root_or_home` 0 → 5, `_text_verdict` 21 → 24, `_words_verdict` 25 → 27, `_safety_net` 17 → 19
- `install_git_exclude.py` 566 → 612 (601): `_strip_block` 19 → 34 (22), `_strip_one_block` 22 → 0, `_find_blocks` 0 → 20 (22), `_block_prefix` 0 → 11, `_cut_line` 0 → 6, `_holds_local_block` 16 → 13 (12), `_has_any_marker` 3 → 0, `legacy_gitignore_problem` 0 → 16, `_migrate_legacy_gitignore` 30 → 28, `remove_git_exclude` 46 → 42
- `install_inventory.py` 703 → 707 (705): `uninstall_all` 442 → 427 (425), `_count_sc_hooks` 0 → 17
- 테스트: guard 315 → 480 (471), exclude 698 → 973 (876)

**증명**: 복사본에서 지정된 테스트 파일 셋, upgrade와 safety 파일, 고치기 전의 guard와 exclude 테스트가 모두 통과했다(1439 passed). guard 판정은 테스트 표 328개, `grid6.py` 명령 16,740개, 무작위 find 120,000개, 깨진 글 60,000개에서 다른 것이 0개다. 8단계의 출력과 파일은 `.gitignore`, 블록, 쓰기 실패를 섞은 112가지에서 같다.

**확인하지 않은 것**: Windows, macOS, CI, 실제 세션의 훅. 범위 밖에서 본 것 하나: `rm -rf ${HOME:?not set}/`는 allow다. `_mask_shell_values`와 원인이 같다.

## 반영

I-1, I-2와 S-1부터 S-5까지 모두 적용했다. 범위 밖에서 본 `rm -rf ${HOME:?not set}/`는 v4.35.1과 같은 동작이라 이번에 고치지 않고 다음 라운드로 넘긴다.
