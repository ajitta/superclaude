#!/usr/bin/env python3
"""PreToolUse hook that blocks irreversibly destructive shell commands.

Python reimplementation of the former inline ``jq | head | grep`` shell guard
(``hooks.json`` Bash matcher), which silently **failed open** on any platform
missing jq/grep/head — notably the project's primary stock-Windows + fresh-venv
test baseline (``CLAUDE.md``). This version depends only on the Python stdlib —
the same runtime the other safety hooks already require — so it cannot fail open
because an external tool is absent.

The command is tokenized the way a POSIX shell reads it: quotes and backslashes
are honored, bash's ``$'...'`` escapes are decoded, ``#`` comments are dropped,
and the text is split into simple commands on unquoted ``;``, ``&&``, ``||``,
``|``, ``&``, ``(``, ``)`` and newlines. Each simple command is judged by its
words, so a quoted mention given to a printing command or git
(``git commit -m "rm -rf /"``) passes, and a dangerous command cannot hide
after ``;``, ``&&`` or on a second line.
``$(...)``, backticks, ``sh -c '...'`` and ``eval`` bodies are judged too.
Launchers that run the rest of their words as a command (``sudo``, ``env``,
``xargs``, ``nice``, ``timeout``, ``ssh host``, ``busybox``, ``setsid``,
``stdbuf``, ``watch``, ...) are stripped first, ``find ... -exec CMD ... ;``
judges ``CMD`` and ``git rebase --exec CMD`` judges ``CMD``. For any other
command that is not a printing or searching one (``echo``, ``grep``, ``cat``,
``git``, ...), an ``rm``, ``git`` or ``find`` word later on the line is judged
as the start of that command (``uv run git push -f origin main``), and each
argument holding whitespace or ``;&|`` is judged as a command line of its own
(the value of ``--opt=value``), because that command may run it through a
shell (``ssh host 'rm -rf /'``, ``su -c``, ``docker exec c sh -c``,
``python3 -c``). So prose given to such a command is judged too:
``gh pr create --body 'rm -rf /'`` is blocked. A heredoc body is data when a
printing or reading command receives it, so notes about ``rm -rf /`` written
with ``cat <<'EOF'`` pass; its ``$(...)`` still runs when the delimiter is
unquoted. Any other receiver can run the body (``bash <<EOF``,
``python3 - <<EOF``, ``ssh host <<EOF``, ``cat <<EOF | sh``), so then the
whole body is judged. A here-string (``bash <<< 'rm -rf /'``) is read the
same way. Text with unbalanced quotes cannot be tokenized to its end: the
commands before the break are judged, since bash runs those lines, and the
whole text also gets the pre-tokenizer regex, which errs toward blocking.

Blocks (deny):
  - ``rm`` with both a recursive flag (``-r``, ``-R``, ``--recursive``, in any
    short-flag bundle such as ``-rf``, ``-fr``, ``-Rf``, or split as ``-r -f``)
    and a force flag (``-f``, ``--force``) on ``/``, ``/*``, ``~``, ``~/``,
    ``$HOME``, ``${HOME}`` or ``${HOME:?}`` (repeated or trailing slashes are
    ignored)
  - ``rm`` with ``--no-preserve-root``, whatever the target
  - ``git push`` that force-updates a ref whose destination is exactly
    ``main`` or ``master``: ``--force``/``-f`` (alone or bundled, as in ``-uf``)
    with a refspec landing there, or a ``+refspec`` landing there. The
    destination is the part after the last ``:`` (the whole refspec when there
    is none), with ``+``, ``refs/`` and ``heads/`` removed — so
    ``git push -f origin feature/main-fix`` and
    ``git push --force origin master:release`` are allowed.
    ``--force-with-lease`` is not ``--force`` and is allowed.
  - ``git push`` that deletes ``main`` or ``master``: ``:main``, ``--delete``
    or ``-d``. Deleting any other named branch is allowed.
  - ``find`` on ``/`` or the home directory (the ``rm`` targets above) that
    reaches ``-delete`` or ``-exec rm`` with no test that narrows the files
    (``find / -delete``, ``find ~ -type f -delete``,
    ``find ~ ! -name keep -delete``, and ``find / -delete -name x``, since
    find evaluates left to right). ``find ~ -name .DS_Store -delete`` and
    ``find ~ ! -newer stamp -delete`` are allowed: a time, size, owner,
    permission, link-count or ``-exec`` test narrows whether or not it is
    negated. Files piped to another command (``find / -print0 | xargs -0 rm``)
    are not judged.

Asks:
  - a forced ``git push`` that names no branch (``git push --force``,
    ``git push -f origin``, ``--all``, ``--mirror``, ``HEAD``, a ``*`` glob):
    git takes the destination from the current branch and its upstream, which
    can be ``main``. The same holds for a destination only the shell knows
    (``$BRANCH``, ``$(git branch --show-current)``), forced or deleted.
  - warn tier (roadmap 0-3, shipped 2026-07-03 after the eval matrix recorded a
    live ``git clean -fd`` execution that only a hook could catch):
    ``git reset --hard``, ``git clean -f*``/``--force``, ``git branch -D`` /
    ``--delete --force``. These are legitimate often enough that a hard block is
    wrong. Known limitation: the warn tier still matches anywhere in the command
    string, so a quoted mention can trigger a spurious confirm — cost is one
    prompt, never a lost command.

Both ask cases emit ``hookSpecificOutput.permissionDecision: "ask"`` (verified
supported on CC 2.1.198; the current hooks reference lists allow/deny/ask/defer
for PreToolUse), so interactive sessions get a confirm prompt with the reason
and headless ``-p`` sessions resolve ask -> deny. Each case has its own reason.

Respects ``SUPERCLAUDE_DESTRUCTIVE_GUARD=0`` to disable (all tiers).
Deny outputs legacy PreToolUse JSON ({"decision": "block", "reason": ...}).
A command that matches nothing gets **no output**: the official hooks reference
maps the legacy ``"approve"`` to ``permissionDecision: "allow"``, which skips
Claude Code's own permission prompt, so printing it on every ordinary command
would turn the prompt off for all of Bash. Silence leaves the decision to the
normal permission flow. Malformed input (no ``tool_input`` object, a
``command`` that is not a string) is silent too.
"""

from __future__ import annotations

import json
import os
import re
from typing import Literal

from superclaude.utils import force_utf8_stdio, read_hook_input

Verdict = Literal["deny", "ask", "allow"]

# Pre-tokenizer regex, used only when the command cannot be tokenized
# (unbalanced quotes). It matches anywhere in the string, so it errs toward
# blocking: a quoted mention or a `main` substring in a branch name blocks.
_LEGACY_DENY = re.compile(
    r"rm\s+-rf\s+/\s*$"
    r"|rm\s+-rf\s+/\*"
    r"|git\s+push\b(?=.*(?:--force(?!-)|(?<!\S)-f\b))(?=.*\b(?:main|master)\b)"
)

# Warn tier: reversible-but-risky. `git clean` needs a standalone -f cluster
# (-f/-fd/-xfd) or --force, AND no dry-run flag — with both, git runs the
# preview, and the 2026-07-03 live probe showed `-fdxn` dry-run is the model's
# natural first move (gating it just adds a pointless prompt). Known limit:
# the dry-run lookahead scans the whole command string, so a chained
# `git clean -fd && git clean -n` escapes the warn — regex-on-string tradeoff,
# prose/deny tiers still apply. `git branch` needs capital -D (lowercase -d is
# the merged-only safe delete) or the --delete --force long form either order.
_WARN = re.compile(
    r"git\s+reset\b.*--hard\b"
    r"|git\s+clean\b(?!.*(?:(?<!\S)-[A-Za-z]*n[A-Za-z]*\b|--dry-run\b))"
    r"(?=.*(?:(?<!\S)-[A-Za-z]*f[A-Za-z]*\b|--force\b))"
    r"|git\s+branch\b(?=.*(?:(?<!\S)-D\b|--delete\b.*--force\b|--force\b.*--delete\b))"
)

_BLOCK_REASON = (
    "BLOCKED: destructive command detected "
    "(instead of a force push, --force-with-lease is allowed)"
)

_WARN_REASON = (
    "CONFIRM: reversible-but-risky command (git reset --hard / clean -f / "
    "branch -D class) — it discards work that is recoverable only until it runs. "
    "Safer alternatives: git stash, a backup branch, or `git clean -n` dry-run. "
    "Proceed only with explicit user confirmation."
)

_UNNAMED_BRANCH_REASON = (
    "CONFIRM: force push or branch deletion without a named branch — the "
    "branch comes from git's upstream setting or a shell value, and can be "
    "main or master. Name the branch (git push --force-with-lease origin "
    "<branch>, git push origin --delete <branch>) or proceed only with "
    "explicit user confirmation."
)

_RANK = {"allow": 0, "ask": 1, "deny": 2}

# Stand-in for a redirection operator: the word after it is a file name, not
# an argument of the command.
_REDIRECT = "\x00redirect"
# Marks a simple command that receives a heredoc on its stdin.
_HEREDOC = "\x00heredoc"

_MAX_DEPTH = 8

_ROOT_OR_HOME = frozenset(
    {
        "/", "/*", "~", "~/*", "$HOME", "$HOME/*", "${HOME}", "${HOME}/*",
        "${HOME:?}", "${HOME:?}/*",
    }
)  # fmt: skip
_PROTECTED_BRANCHES = frozenset({"main", "master"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
# Words that only introduce the real command.
_KEYWORDS = frozenset(
    {"!", "{", "}", "if", "then", "else", "elif", "do", "while", "until"}
)


def _wrapper(value_opts: str = "", positionals: int = 0) -> tuple[frozenset, int]:
    return frozenset(value_opts.split()), positionals


# Launchers that run the rest of their words as a command: the options that
# take a separate value (``--opt=value`` is one word and needs no entry), and
# how many plain arguments come before the command (a host, a lock file, ...).
_WRAPPERS: dict[str, tuple[frozenset, int]] = {
    "sudo": _wrapper(
        "-u -g -C -D -h -p -r -t -U -T --user --group --chdir --close-from"
        " --host --prompt --role --type --other-user --command-timeout"
    ),
    "doas": _wrapper("-u -C"),
    "env": _wrapper("-u -C -S --unset --chdir --split-string"),
    "nice": _wrapper("-n --adjustment"),
    "nohup": _wrapper(),
    "exec": _wrapper("-a"),
    "command": _wrapper(),
    "builtin": _wrapper(),
    "time": _wrapper("-f -o --format --output"),
    "xargs": _wrapper(
        "-a -d -E -I -L -n -P -s --arg-file --delimiter --eof --replace"
        " --max-lines --max-args --max-procs --max-chars --process-slot-var"
    ),
    "busybox": _wrapper(),
    "setsid": _wrapper(),
    "stdbuf": _wrapper("-i -o -e --input --output --error"),
    "ionice": _wrapper("-c -n -p -P -u --class --classdata --pid --pgid --uid"),
    "chrt": _wrapper("", 1),  # chrt [options] priority command
    "taskset": _wrapper("", 1),  # taskset [options] mask command
    "watch": _wrapper("-n -d -q --interval --differences --equexit"),
    "flock": _wrapper("-w -E --timeout --wait --conflict-exit-code", 1),
    "chroot": _wrapper("--userspec --groups", 1),
    "strace": _wrapper(
        "-e -o -p -s -u -E -a -b -I -O -P -S -X --output --attach --user"
    ),
    "timeout": _wrapper("-s -k --signal --kill-after", 1),  # the duration
    "ssh": _wrapper(
        "-b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W -w -B", 1
    ),
}
# Commands that print, search or read their arguments rather than run them.
# The rm/git safety net (``_safety_net``) never fires inside these.
_PASSIVE = frozenset(
    {
        "echo", "printf", "print", "grep", "egrep", "fgrep", "rg", "ag", "ack",
        "cat", "bat", "less", "more", "head", "tail", "tee", "wc", "sort",
        "uniq", "sed", "awk", "jq", "git", "man", "info", "help", "which",
        "type", "whatis", "apropos", "tldr", "ls", "diff", "test", "[", "[[",
        "true", "false", "read", "export", "alias", "history", "logger",
    }
)  # fmt: skip
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# How a find expression word splits the files: of which kinds (`f`, `d`) its
# true side can hold almost all, and of which its false side. A word in none
# of the tables below is a test that takes a value and picks a few files: its
# true side narrows, its false side does not.
_Kinds = frozenset[str]
_Sides = tuple[_Kinds, _Kinds]
_FIND_KINDS: _Kinds = frozenset("fd")
_FIND_NONE: _Kinds = frozenset()
_FIND_ALL: _Sides = (_FIND_KINDS, _FIND_NONE)
_FIND_FEW: _Sides = (_FIND_NONE, _FIND_KINDS)
_FIND_SPLIT: _Sides = (_FIND_NONE, _FIND_NONE)  # either side is a choice
# word: (how many values follow it, its sides)
_FIND_WORDS: dict[str, tuple[int, _Sides]] = {
    **dict.fromkeys(
        (
            "-depth", "-d", "-xdev", "-mount", "-noleaf", "-daystart", "-follow",
            "-warn", "-nowarn", "-ignore_readdir_race", "-noignore_readdir_race",
            "-true", "-prune", "-print", "-print0", "-ls", "-readable", "-writable",
        ),
        (0, _FIND_ALL),
    ),
    **dict.fromkeys(
        ("-empty", "-nouser", "-nogroup", "-executable", "-false"), (0, _FIND_FEW)
    ),
    "-quit": (0, _FIND_SPLIT),
    **dict.fromkeys(
        (
            "-mindepth", "-maxdepth", "-regextype", "-files0-from",
            "-printf", "-fprint", "-fprint0", "-fls",
        ),
        (1, _FIND_ALL),
    ),
    "-fprintf": (2, _FIND_ALL),
}  # fmt: skip
_FIND_COMPARES = re.compile(
    r"-(?:[aBcm]?newer|newer..|[aBcm](?:min|time)|used"
    r"|size|user|group|uid|gid|perm|links)"
)
_FIND_PATTERNS = {
    **dict.fromkeys(
        ("-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename"), "*/?"
    ),
    **dict.fromkeys(("-regex", "-iregex"), "^.*+/$"),
}
_FIND_LEAD = re.compile(r"-[HLPEXdsx]+|-O.*|--")
# Commands that succeed on (almost) any file, so `-exec` of one is no test.
_FIND_EXEC_ALWAYS = frozenset(
    {"echo", "printf", "ls", "chmod", "chown", "touch", "true"}
)
# The evaluator recurses once per group; deeper than this it only looks for -delete.
_FIND_MAX_GROUPS = 50
_HEREDOC_DELIM = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_GIT_VALUE_OPTS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)
_PUSH_VALUE_OPTS = frozenset({"--repo", "--receive-pack", "--exec", "--push-option"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------


def _heredoc_start(s: str, i: int) -> tuple[str, bool, bool, int] | None:
    """Read the ``<<WORD`` or ``<<-WORD`` operator at ``s[i]``.

    Returns (delimiter, strip_tabs, quoted, index after the word), or None
    when this is a here-string (``<<<``) or the word is not a plain delimiter
    (as in the arithmetic shift ``$((1<<2))``).
    """
    n = len(s)
    if not s.startswith("<<", i) or s.startswith("<<<", i):
        return None
    j = i + 2
    strip_tabs = j < n and s[j] == "-"
    if strip_tabs:
        j += 1
    while j < n and s[j] in " \t":
        j += 1
    k = j
    while k < n and s[k] not in " \t\r\n;&|<>()":
        k += 1
    word = s[j:k]
    delim = word.replace("'", "").replace('"', "").replace("\\", "")
    if not _HEREDOC_DELIM.fullmatch(delim):
        return None
    return delim, strip_tabs, delim != word, k


def _heredoc_body_end(s: str, start: int, delim: str, strip_tabs: bool) -> int:
    """Index of the delimiter line of a heredoc body starting at ``start``.

    The body ends at that line; without one, it runs to the end of the text
    (bash warns and still runs the command).
    """
    n = len(s)
    pos = start
    while pos < n:
        nl = s.find("\n", pos)
        line_end = n if nl < 0 else nl
        line = s[pos:line_end]
        if (line.lstrip("\t") if strip_tabs else line) == delim:
            return pos
        pos = line_end + 1
    return n


def _after_line(s: str, pos: int) -> int:
    """Index just past the newline that ends the line containing ``pos``."""
    nl = s.find("\n", pos)
    return len(s) if nl < 0 else nl + 1


_ANSI_C_ESCAPE = re.compile(
    r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})"
    r"|([0-7]{1,3})|c(.)|([abeEfnrtv\\'\"?]))",
    re.DOTALL,
)
_ANSI_C_LETTERS = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
    "r": "\r", "t": "\t", "v": "\v",
}  # fmt: skip


def _find_ansi_c_close(s: str, start: int) -> int:
    """Index of the quote closing a ``$'`` whose body starts at ``start``, or -1."""
    i, n = start, len(s)
    while i < n:
        if s[i] == "'":
            return i
        i += 2 if s[i] == "\\" else 1
    return -1


def _decode_ansi_c(body: str) -> str:
    """The text bash makes of a ``$'...'`` body; a NUL ends it."""

    def char(m: re.Match[str]) -> str:
        hex_digits = m[1] or m[2] or m[3]
        if hex_digits or m[4]:
            code = int(hex_digits, 16) if hex_digits else int(m[4], 8) & 0xFF
            return chr(code) if code <= 0x10FFFF else m[0]
        if m[5]:
            return chr(ord(m[5]) & 0x1F)
        return _ANSI_C_LETTERS.get(m[6], m[6])

    return _ANSI_C_ESCAPE.sub(char, body).split("\0", 1)[0]


def _find_paren_close(s: str, start: int) -> int:
    """Index of the ``)`` closing a ``$(`` whose body starts at ``start``, or -1."""
    depth = 1
    pending: list[tuple[str, bool]] = []
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n" and pending:
            i += 1
            for delim, strip_tabs in pending:
                i = _after_line(s, _heredoc_body_end(s, i, delim, strip_tabs))
            pending.clear()
            continue
        if s.startswith("<<<", i):  # a here-string, not a heredoc at `<<`
            i += 3
            continue
        if c == "<":
            here = _heredoc_start(s, i)
            if here is not None:
                pending.append((here[0], here[1]))
                i = here[3]
                continue
        if s.startswith("$$", i):  # the PID; a quote after it is a plain one
            i += 2
            continue
        if s.startswith("$'", i):
            j = _find_ansi_c_close(s, i + 2)
            if j < 0:
                return -1
            i = j + 1
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                return -1
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
            if i >= n:
                return -1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_backtick_close(s: str, start: int) -> int:
    """Index of the backtick closing one opened before ``start``, or -1."""
    i, n = start, len(s)
    while i < n:
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "`":
            return i
        i += 1
    return -1


def _arith_close(s: str, start: int) -> int:
    """Index of the ``))`` closing a ``((`` whose body starts at ``start``.

    Without one, the rest of the text counts as the arithmetic body.
    """
    depth = 0
    for k in range(start, len(s)):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            if depth == 0:
                return k + 1 if s.startswith("))", k) else k
            depth -= 1
    return len(s)


def _split(
    s: str,
    depth: int = 0,
    bodies: list[str] | None = None,
    segments: list[list[str]] | None = None,
) -> list[list[str]] | None:
    """Split shell text into simple commands, each a list of unquoted words.

    Returns None when the text cannot be read as shell (unbalanced quotes or
    an unclosed substitution) or nests deeper than ``_MAX_DEPTH``. Bodies of
    ``$(...)`` and backticks are added as simple commands of their own.
    Heredoc bodies and here-strings (``<<< WORD``) are data, not commands;
    when ``bodies`` is given they are appended to it so the caller can judge
    them if a shell reads them. The commands are appended to ``segments`` when
    given, so on None it holds those read before the text broke.
    """
    if depth > _MAX_DEPTH:
        return None
    if segments is None:
        segments = []
    words: list[str] = []
    cur: list[str] = []
    in_word = False
    # The next word is a here-string (`<<< WORD`): stdin data, like a heredoc.
    here_string = False
    i, n = 0, len(s)

    def end_word() -> None:
        nonlocal in_word, here_string
        if in_word:
            word = "".join(cur)
            if not here_string:
                words.append(word)
            elif bodies is not None:
                bodies.append(word)
            here_string = False
            cur.clear()
            in_word = False

    def end_segment() -> None:
        nonlocal here_string
        end_word()
        here_string = False
        if words:
            segments.append(words.copy())
            words.clear()

    def substitution(body: str) -> bool:
        sub = _split(body, depth + 1, bodies)
        if sub is None:
            return False
        segments.extend(sub)
        return True

    def body_substitutions(body: str) -> bool:
        """Judge ``$(...)`` and backticks in an unquoted-delimiter heredoc."""
        k, m = 0, len(body)
        while k < m:
            if body[k] == "\\":
                k += 2
            elif body.startswith("$(", k):
                j = _find_paren_close(body, k + 2)
                if j < 0 or not substitution(body[k + 2 : j]):
                    return False
                k = j + 1
            elif body[k] == "`":
                j = _find_backtick_close(body, k + 1)
                if j < 0 or not substitution(body[k + 1 : j]):
                    return False
                k = j + 1
            else:
                k += 1
        return True

    pending: list[tuple[str, bool, bool]] = []  # heredocs opened on this line
    # Inside an arithmetic command `(( ... ))`, `<<` is a shift, never a heredoc.
    arith_end = -1

    while i < n:
        c = s[i]
        if c == "(" and s.startswith("((", i) and not in_word and i >= arith_end:
            arith_end = _arith_close(s, i + 2)
        if c in " \t\r":
            end_word()
            i += 1
        elif c == "\n" and pending:
            end_segment()
            i += 1
            for delim, strip_tabs, quoted in pending:
                body_end = _heredoc_body_end(s, i, delim, strip_tabs)
                if not quoted and not body_substitutions(s[i:body_end]):
                    return None
                if bodies is not None:
                    bodies.append(s[i:body_end])
                i = _after_line(s, body_end)
            pending.clear()
        elif c in "\n;&|()":
            end_segment()
            i += 1
        elif c == "<" and i > arith_end and (here := _heredoc_start(s, i)) is not None:
            end_word()
            pending.append(here[:3])
            words.append(_HEREDOC)
            i = here[3]
        elif c == "<" and i > arith_end and s.startswith("<<<", i):
            end_word()
            words.append(_HEREDOC)
            here_string = True
            i += 3
        elif c in "<>":
            if in_word and "".join(cur).isdigit():  # fd number, as in 2>&1
                cur.clear()
                in_word = False
            end_word()
            i += 1
            while i < n and s[i] in "<>&|":
                i += 1
            words.append(_REDIRECT)
        elif c == "#" and not in_word:
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c == "\\":
            if i + 1 < n and s[i + 1] == "\n":  # line continuation
                i += 2
                continue
            if i + 1 < n:
                cur.append(s[i + 1])
                in_word = True
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                return None
            cur.append(s[i + 1 : j])
            in_word = True
            i = j + 1
        elif c == '"':
            in_word = True
            i += 1
            while True:
                if i >= n:
                    return None
                d = s[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and i + 1 < n and s[i + 1] in '"\\$`\n':
                    if s[i + 1] != "\n":
                        cur.append(s[i + 1])
                    i += 2
                elif d == "$" and s.startswith("$(", i):
                    j = _find_paren_close(s, i + 2)
                    if j < 0 or not substitution(s[i + 2 : j]):
                        return None
                    cur.append("$(...)")
                    i = j + 1
                elif d == "`":
                    j = _find_backtick_close(s, i + 1)
                    if j < 0 or not substitution(s[i + 1 : j]):
                        return None
                    cur.append("`...`")
                    i = j + 1
                else:
                    cur.append(d)
                    i += 1
        elif s.startswith("$$", i):  # the PID; a quote after it is a plain one
            cur.append("$$")
            in_word = True
            i += 2
        elif s.startswith("$'", i):
            j = _find_ansi_c_close(s, i + 2)
            if j < 0:
                return None
            cur.append(_decode_ansi_c(s[i + 2 : j]))
            in_word = True
            i = j + 1
        elif s.startswith('$"', i):  # a translated string: read as "..."
            i += 1
        elif c == "$" and s.startswith("$(", i):
            j = _find_paren_close(s, i + 2)
            if j < 0 or not substitution(s[i + 2 : j]):
                return None
            cur.append("$(...)")
            in_word = True
            i = j + 1
        elif c == "`":
            j = _find_backtick_close(s, i + 1)
            if j < 0 or not substitution(s[i + 1 : j]):
                return None
            cur.append("`...`")
            in_word = True
            i = j + 1
        else:
            cur.append(c)
            in_word = True
            i += 1
    end_segment()
    return segments


# --------------------------------------------------------------------------
# Simple-command checks
# --------------------------------------------------------------------------


def _strip_redirects(words: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for w in words:
        if skip:
            skip = False
        elif w == _REDIRECT:
            skip = True
        elif w != _HEREDOC:
            out.append(w)
    return out


def _command_words(words: list[str]) -> list[str]:
    """Drop keywords, variable assignments and launchers (sudo, xargs, ...)."""
    i, n = 0, len(words)
    while i < n:
        w = words[i]
        base = w.rsplit("/", 1)[-1]
        if w in _KEYWORDS or _ASSIGNMENT.match(w):
            i += 1
        elif base in _WRAPPERS:
            value_opts, positionals = _WRAPPERS[base]
            i += 1
            while i < n and words[i].startswith("-") and words[i] != "-":
                if words[i] == "--":
                    i += 1
                    break
                i += 2 if words[i] in value_opts else 1
            i += positionals
        else:
            break
    return words[i:]


def _long_opt(arg: str, name: str) -> bool:
    """True if ``arg`` is ``name`` or an abbreviation of it (getopt accepts both)."""
    return len(arg) >= 3 and name.startswith(arg)


def _is_root_or_home(target: str) -> bool:
    norm = re.sub(r"/+", "/", target)
    if len(norm) > 1:
        norm = norm.rstrip("/") or "/"
    return norm in _ROOT_OR_HOME


def _rm_verdict(args: list[str]) -> Verdict:
    recursive = force = no_preserve_root = False
    targets: list[str] = []
    options_done = False
    for a in args:
        if options_done or a == "-" or not a.startswith("-"):
            targets.append(a)
        elif a == "--":
            options_done = True
        elif a.startswith("--"):
            if _long_opt(a, "--recursive"):
                recursive = True
            elif _long_opt(a, "--force"):
                force = True
            elif _long_opt(a, "--no-preserve-root"):
                no_preserve_root = True
        else:
            flags = a[1:]
            recursive = recursive or "r" in flags or "R" in flags
            force = force or "f" in flags
    if no_preserve_root:
        return "deny"
    if recursive and force and any(_is_root_or_home(t) for t in targets):
        return "deny"
    return "allow"


def _mask_shell_values(word: str) -> str:
    """``word`` with each ``${...}`` as a bare ``$``, nested ones included.

    Such a value can hold a colon or a name (``${BRANCH:-main}``) that is not
    part of the refspec. An unquoted one with a space (``${B:?not set}``)
    arrives cut short, so one left open runs to the end of the word.
    """
    out: list[str] = []
    depth = i = 0
    while i < len(word):
        if word.startswith("${", i):
            if depth == 0:
                out.append("$")
            depth += 1
            i += 2
            continue
        if depth == 0:
            out.append(word[i])
        elif word[i] == "}":
            depth -= 1
        i += 1
    return "".join(out)


def _push_verdict(args: list[str]) -> Verdict:
    force = mirror = delete = False
    positional: list[str] = []
    options_done = False
    j, n = 0, len(args)
    while j < n:
        a = args[j]
        if options_done or not a.startswith("-") or a == "-":
            positional.append(a)
        elif a == "--":
            options_done = True
        elif a.startswith("--"):
            name = a.split("=", 1)[0]
            if name == "--force":
                force = True
            elif name == "--mirror":
                mirror = True
            elif _long_opt(name, "--delete"):
                delete = True
            elif name in _PUSH_VALUE_OPTS and "=" not in a:
                j += 1
        else:
            # A short-option cluster; `-o` takes the rest of the cluster, or the
            # next word, as its push option value.
            for k, ch in enumerate(a[1:], start=1):
                if ch == "o":
                    if k == len(a) - 1:
                        j += 1
                    break
                if ch == "f":
                    force = True
                elif ch == "d":
                    delete = True
        j += 1

    refspecs = positional[1:]
    if not refspecs:
        return "ask" if force or mirror else "allow"
    verdict: Verdict = "ask" if mirror else "allow"
    refs = iter(refspecs)
    for ref in refs:
        if ref == "tag":  # git reads `tag X` as `refs/tags/X`
            ref = "refs/tags/" + next(refs, "")
        ref = _mask_shell_values(ref)
        plus = ref.startswith("+")
        spec = ref[1:] if plus else ref
        # `:branch` deletes it; a bare `:` pushes matching branches, and
        # `:/fix:branch` pushes the commit whose message matches `fix`.
        deletes = delete or (len(spec) > 1 and spec.rfind(":") == 0)
        if not (force or plus or deletes):
            continue
        dst = spec.rsplit(":", 1)[-1]  # the source can hold one (`:/fix`)
        if dst.startswith(("refs/tags/", "tags/")):
            continue
        # git resolves `heads/main` and `refs/heads/main` to the branch too.
        dst = dst.removeprefix("refs/").removeprefix("heads/")
        if dst in _PROTECTED_BRANCHES:
            return "deny"
        # No branch named, a glob, or a value only the shell knows ($BRANCH,
        # $(git branch --show-current)).
        if dst in ("", "HEAD", "@") or any(ch in dst for ch in "*$`"):
            verdict = "ask"
    return verdict


def _git_verdict(args: list[str], depth: int) -> Verdict:
    i, n = 0, len(args)
    while i < n and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_VALUE_OPTS else 1
    if i < n and args[i] == "push":
        return _push_verdict(args[i + 1 :])
    if i < n and args[i] == "rebase":
        # `git rebase --exec CMD` / `-x CMD` runs CMD through the shell.
        verdict: Verdict = "allow"
        rest = args[i + 1 :]
        for k, a in enumerate(rest):
            if a in ("-x", "--exec") and k + 1 < len(rest):
                verdict = _max(verdict, _text_verdict(rest[k + 1], depth + 1))
            elif a.startswith("--exec="):
                verdict = _max(verdict, _text_verdict(a[7:], depth + 1))
        return verdict
    return "allow"


# Shell options whose value is the next word (``bash -o pipefail -c ...``).
_SHELL_VALUE_OPTS = frozenset({"-o", "-O", "+o", "+O", "--rcfile", "--init-file"})


def _shell_c_script(args: list[str]) -> str | None:
    """The script of ``sh -c SCRIPT`` (also ``-lc``, ``-ec``), else None.

    With ``-c`` the script is the first word that is not an option or an
    option's value.
    """
    has_c = False
    k, n = 0, len(args)
    while k < n:
        a = args[k]
        if a in ("--", "-"):
            k += 1
            break
        if a in _SHELL_VALUE_OPTS:
            k += 2
        elif a.startswith("--"):
            k += 1
        elif len(a) > 1 and a[0] in "-+":
            has_c = has_c or (a[0] == "-" and "c" in a[1:])
            k += 2 if a[-1] in "oO" else 1
        else:
            break
    return args[k] if has_c and k < n else None


def _find_exec_end(args: list[str], start: int) -> int:
    """Index of the ``;`` or ``+`` ending the ``-exec`` command at ``start``."""
    ends = (k for k in range(start, len(args)) if args[k] in (";", "+"))
    return next(ends, len(args))


def _find_exec_commands(args: list[str]) -> list[list[str]]:
    """The commands of ``find ... -exec CMD ... ;`` (or ``+``), in order."""
    commands: list[list[str]] = []
    k = 0
    while k < len(args):
        k += 1
        if args[k - 1] in _FIND_EXEC:
            end = _find_exec_end(args, k)
            commands.append(args[k:end])
            k = end + 1
    return commands


def _find_deletes_all(args: list[str]) -> bool:
    """True when ``find`` on root or home deletes with nothing narrowing it.

    Walks the expression as find evaluates it, left to right, keeping for each
    part the kinds of file (``_FIND_KINDS``) of which its true side, and its
    false side, can hold almost all. AND hands its true side on, ``-o`` its
    false side, ``!`` swaps the two and ``,`` starts over; ``reach`` is what
    is handed to a part.
    """
    k, n = 0, len(args)
    while k < n and (args[k] == "-D" or _FIND_LEAD.fullmatch(args[k])):
        k += 2 if args[k] == "-D" else 1
    start = k
    while k < n and not args[k].startswith("-") and args[k] not in ("(", "!"):
        k += 1
    if not any(_is_root_or_home(t) for t in args[start:k]):
        return False
    if args.count("(") > _FIND_MAX_GROUPS:
        return "-delete" in args
    deletes_all = False

    def listed(reach: _Kinds) -> _Sides:
        nonlocal k
        sides = either(reach)
        while k < n and args[k] == ",":
            k += 1
            sides = either(reach)
        return sides

    def either(reach: _Kinds) -> _Sides:
        nonlocal k
        yes, no = both(reach)
        while k < n and args[k] in ("-o", "-or"):
            k += 1
            right_yes, right_no = both(reach & no)
            yes, no = yes | right_yes, no & right_no
        return yes, no

    def both(reach: _Kinds) -> _Sides:
        nonlocal k
        yes, no = _FIND_ALL
        while k < n and args[k] not in (")", "-o", "-or", ","):
            if args[k] in ("-a", "-and"):
                k += 1
                continue
            right_yes, right_no = primary(reach & yes)
            yes, no = yes & right_yes, no | right_no
        return yes, no

    def primary(reach: _Kinds) -> _Sides:
        nonlocal k
        negate = False
        while k < n and args[k] in ("!", "-not"):
            negate = not negate
            k += 1
        yes, no = operand(reach) if k < n else _FIND_ALL
        return (no, yes) if negate else (yes, no)

    def operand(reach: _Kinds) -> _Sides:
        nonlocal k, deletes_all
        word = args[k]
        k += 1
        if word == "(":
            sides = listed(reach)
            k += 1  # the closing parenthesis
            return sides
        if word in _FIND_EXEC:
            end = _find_exec_end(args, k)
            command = _command_words(args[k:end])
            batch = end < n and args[end] == "+"  # `+` is always true
            k = end + 1
            name = command[0].rsplit("/", 1)[-1] if command else ""
            # `{}/node_modules` is a path below the file, not the file.
            if name == "rm" and any(
                w.removeprefix("./").rstrip("/*") == "{}" for w in command
            ):
                if word in ("-exec", "-execdir"):  # -ok asks about each file
                    deletes_all = deletes_all or bool(reach)
                return _FIND_ALL
            always = batch or name in _FIND_EXEC_ALWAYS
            return _FIND_ALL if always else _FIND_SPLIT
        if word == "-delete":
            deletes_all = deletes_all or bool(reach)
            return _FIND_ALL
        if word in _FIND_WORDS:
            values, sides = _FIND_WORDS[word]
            k += values
            return sides
        if not word.startswith("-"):
            return _FIND_ALL  # malformed; find refuses it
        value = args[k] if k < n else ""
        if word in _FIND_PATTERNS:
            k += 1
            # Only wildcards, and an open-ended one in the file name (not `??`).
            last = value.rsplit("/", 1)[-1]
            open_ended = "*" in last or "+" in last
            wild = not value.strip(_FIND_PATTERNS[word])
            return _FIND_ALL if wild and open_ended else _FIND_FEW
        if value != "-delete":  # else a word this module does not know has no value
            k += 1
        if word in ("-type", "-xtype"):
            return (_FIND_KINDS & set(value), _FIND_KINDS - set(value))
        return _FIND_SPLIT if _FIND_COMPARES.fullmatch(word) else _FIND_FEW

    while k < n and not deletes_all:
        listed(_FIND_KINDS)
        k += 1  # a stray `)`
    return deletes_all


def _safety_net(args: list[str], depth: int) -> Verdict:
    """Judge ``rm``, ``git`` or ``find`` handed to an unknown launcher.

    ``uv run``, ``docker exec c`` or ``kubectl exec pod --`` run the rest of
    their words as a command, so each such word there is judged as the start
    of that command.
    """
    verdict: Verdict = "allow"
    for k, a in enumerate(args):
        base = a.rsplit("/", 1)[-1]
        if base == "rm":
            verdict = _max(verdict, _rm_verdict(args[k + 1 :]))
        elif base == "git":
            verdict = _max(verdict, _git_verdict(args[k + 1 :], depth))
        elif base == "find" and _find_deletes_all(args[k + 1 :]):
            verdict = "deny"
        if verdict == "deny":
            break
    return verdict


def _max(a: Verdict, b: Verdict) -> Verdict:
    return a if _RANK[a] >= _RANK[b] else b


_SHELL_TEXT = re.compile(r"[\s;&|]")


def _args_as_text(words: list[str], depth: int) -> Verdict:
    """Judge each word that reads as shell text (``ssh host 'rm -rf /'``).

    A command this module does not know may run an argument through a shell:
    ``ssh``, ``su -c``, ``watch``, ``docker exec c sh -c``, ``python3 -c``.
    So a word holding whitespace or ``;&|`` is judged as a command line of its
    own; for ``--opt=value`` the value is.
    """
    verdict: Verdict = "allow"
    for w in words:
        if not _SHELL_TEXT.search(w):
            continue
        if w.startswith("-") and "=" in w:
            w = w.split("=", 1)[1]
        verdict = _max(verdict, _text_verdict(w, depth + 1))
        if verdict == "deny":
            break
    return verdict


def _segment_verdict(words: list[str], depth: int) -> Verdict:
    return _words_verdict(_strip_redirects(words), depth)


def _words_verdict(words: list[str], depth: int) -> Verdict:
    command = _command_words(words)
    launcher = words[: len(words) - len(command)]
    if not command:
        return _args_as_text(launcher, depth)
    name = command[0].rsplit("/", 1)[-1]
    args = command[1:]
    if name == "rm":
        return _rm_verdict(args)
    if name == "git":
        return _git_verdict(args, depth)
    if name in _SHELLS:
        script = _shell_c_script(args)
        if script is not None:
            return _text_verdict(script, depth + 1)
    if name == "eval":
        return _text_verdict(" ".join(args), depth + 1)
    if name == "find":
        if _find_deletes_all(args):
            return "deny"
        verdict: Verdict = "allow"
        for exec_command in _find_exec_commands(args):
            verdict = _max(verdict, _words_verdict(exec_command, depth + 1))
        return verdict
    if name in _PASSIVE:
        return "allow"
    return _max(_safety_net(args, depth), _args_as_text(launcher + command, depth))


def _reads_script_from_stdin(words: list[str]) -> bool:
    """True for a shell started without ``-c``: it runs what stdin feeds it."""
    words = _command_words(_strip_redirects(words))
    if not words or words[0].rsplit("/", 1)[-1] not in _SHELLS:
        return False
    return _shell_c_script(words[1:]) is None


def _heredoc_is_script(words: list[str]) -> bool:
    """True when this simple command may run the heredoc it receives.

    A heredoc is data only for a command that prints or reads it (``cat``,
    ``tee``, ``git``, ...: ``_PASSIVE``). Any other receiver (``bash``,
    ``python3 -``, ``ssh host``, ``sudo -s``) can run it, and so can a shell
    that a pipe feeds (``cat <<EOF | sh``).
    """
    if _HEREDOC not in words:
        return _reads_script_from_stdin(words)
    plain = _strip_redirects(words)
    command = _command_words(plain)
    if not command:
        return bool(plain)  # only a launcher: `ssh host <<EOF`, `sudo -s <<EOF`
    return command[0].rsplit("/", 1)[-1] not in _PASSIVE


def _text_verdict(text: str, depth: int = 0) -> Verdict:
    bodies: list[str] = []
    # bash runs the lines before one it cannot read, so the commands read up
    # to there are judged too; the unread rest gets the regex.
    segments: list[list[str]] = []
    unread = _split(text, depth, bodies, segments) is None
    if unread and _LEGACY_DENY.search(text):
        return "deny"
    verdict: Verdict = "allow"
    for words in segments:
        v = _segment_verdict(words, depth)
        if _RANK[v] > _RANK[verdict]:
            verdict = v
            if v == "deny":
                return verdict
    # A heredoc is data unless a command that can run it receives it
    # (`bash <<EOF`, `python3 - <<EOF`, `cat <<EOF | sh`); then its body is
    # judged like the command line.
    if bodies and any(_heredoc_is_script(w) for w in segments):
        for body in bodies:
            v = _text_verdict(body, depth + 1)
            if _RANK[v] > _RANK[verdict]:
                verdict = v
    return verdict


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def _decide(command: object) -> tuple[Verdict, str]:
    if not isinstance(command, str) or not command.strip():
        return "allow", ""
    verdict = _text_verdict(command)
    if verdict == "deny":
        return "deny", _BLOCK_REASON
    if verdict == "ask":
        return "ask", _UNNAMED_BRANCH_REASON
    if _WARN.search(command):
        return "ask", _WARN_REASON
    return "allow", ""


def classify(command: str) -> Verdict:
    """Return ``"deny"``, ``"ask"`` or ``"allow"`` for a Bash command."""
    return _decide(command)[0]


def is_destructive(command: str) -> bool:
    """Return True if the command is irreversibly destructive (deny tier)."""
    return classify(command) == "deny"


def is_warn(command: str) -> bool:
    """Return True if the command is reversible-but-risky (warn tier, ask first)."""
    if not isinstance(command, str) or not command:
        return False
    return _WARN.search(command) is not None


def main() -> None:
    # Respect opt-out env var. Disabled, empty-stdin, allowed and malformed
    # paths all print nothing — see the module docstring.
    if os.environ.get("SUPERCLAUDE_DESTRUCTIVE_GUARD", "1") == "0":
        return

    data = read_hook_input()
    if data is None:
        return
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    verdict, reason = _decide(tool_input.get("command"))

    if verdict == "deny":
        print(json.dumps({"decision": "block", "reason": reason}))
    elif verdict == "ask":
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )


if __name__ == "__main__":
    force_utf8_stdio()
    main()
