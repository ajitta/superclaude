#!/usr/bin/env python3
"""PreToolUse hook that blocks irreversibly destructive shell commands.

Python reimplementation of the former inline ``jq | head | grep`` shell guard
(``hooks.json`` Bash matcher), which silently **failed open** on any platform
missing jq/grep/head — notably the project's primary stock-Windows + fresh-venv
test baseline (``CLAUDE.md``). This version depends only on the Python stdlib —
the same runtime the other safety hooks already require — so it cannot fail open
because an external tool is absent.

The command is tokenized the way a POSIX shell reads it: quotes and backslashes
are honored, ``#`` comments are dropped, and the text is split into simple
commands on unquoted ``;``, ``&&``, ``||``, ``|``, ``&``, ``(``, ``)`` and
newlines. Each simple command is judged by its words, so a quoted mention
(``git commit -m "rm -rf /"``) never triggers, and a dangerous command cannot
hide after ``;``, ``&&`` or on a second line. ``$(...)``, backticks,
``sh -c '...'`` and ``eval`` bodies are judged too. A command with unbalanced
quotes cannot be tokenized; it gets the pre-tokenizer regex verdict instead,
which errs toward blocking.

Blocks (deny):
  - ``rm`` with both a recursive flag (``-r``, ``-R``, ``--recursive``, in any
    short-flag bundle such as ``-rf``, ``-fr``, ``-Rf``, or split as ``-r -f``)
    and a force flag (``-f``, ``--force``) on ``/``, ``/*``, ``~``, ``~/``,
    ``$HOME`` or ``${HOME}`` (repeated or trailing slashes are ignored)
  - ``rm`` with ``--no-preserve-root``, whatever the target
  - ``git push`` that force-updates a ref whose destination is exactly
    ``main`` or ``master``: ``--force``/``-f`` (alone or bundled, as in ``-uf``)
    with a refspec landing there, or a ``+refspec`` landing there. The
    destination is the part after ``:`` (the whole refspec when there is no
    ``:``), with ``+`` and ``refs/heads/`` removed — so
    ``git push -f origin feature/main-fix`` and
    ``git push --force origin master:release`` are allowed.
    ``--force-with-lease`` is not ``--force`` and is allowed.

Asks:
  - a forced ``git push`` that names no branch (``git push --force``,
    ``git push -f origin``, ``--all``, ``--mirror``, ``HEAD``, a ``*`` glob):
    git takes the destination from the current branch and its upstream, which
    can be ``main``.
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

_BLOCK_REASON = "BLOCKED: destructive command detected (--force-with-lease is allowed)"

_WARN_REASON = (
    "CONFIRM: reversible-but-risky command (git reset --hard / clean -f / "
    "branch -D class) — it discards work that is recoverable only until it runs. "
    "Safer alternatives: git stash, a backup branch, or `git clean -n` dry-run. "
    "Proceed only with explicit user confirmation."
)

_FORCE_PUSH_REASON = (
    "CONFIRM: force push without a named branch — git takes the destination "
    "from the current branch and its upstream, which can be main or master. "
    "Name the branch (git push --force-with-lease origin <branch>) or proceed "
    "only with explicit user confirmation."
)

_RANK = {"allow": 0, "ask": 1, "deny": 2}

# Stand-in for a redirection operator: the word after it is a file name, not
# an argument of the command.
_REDIRECT = "\x00redirect"

_MAX_DEPTH = 8

_ROOT_OR_HOME = frozenset(
    {"/", "/*", "~", "~/*", "$HOME", "$HOME/*", "${HOME}", "${HOME}/*"}
)
_PROTECTED_BRANCHES = frozenset({"main", "master"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
# Words that only introduce the real command.
_KEYWORDS = frozenset(
    {"!", "{", "}", "if", "then", "else", "elif", "do", "while", "until", "time"}
)
# Wrappers that run the rest of the line, with their options that take a value.
_WRAPPER_VALUE_OPTS = {
    "sudo": frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "-S"}),
    "nice": frozenset({"-n"}),
    "nohup": frozenset(),
    "exec": frozenset({"-a"}),
    "command": frozenset(),
    "builtin": frozenset(),
}
_GIT_VALUE_OPTS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)
_PUSH_VALUE_OPTS = frozenset({"--repo", "--receive-pack", "--exec", "--push-option"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------


def _find_paren_close(s: str, start: int) -> int:
    """Index of the ``)`` closing a ``$(`` whose body starts at ``start``, or -1."""
    depth = 1
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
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


def _split(s: str, depth: int = 0) -> list[list[str]] | None:
    """Split shell text into simple commands, each a list of unquoted words.

    Returns None when the text cannot be read as shell (unbalanced quotes or
    an unclosed substitution) or nests deeper than ``_MAX_DEPTH``. Bodies of
    ``$(...)`` and backticks are added as simple commands of their own.
    """
    if depth > _MAX_DEPTH:
        return None
    segments: list[list[str]] = []
    words: list[str] = []
    cur: list[str] = []
    in_word = False
    i, n = 0, len(s)

    def end_word() -> None:
        nonlocal in_word
        if in_word:
            words.append("".join(cur))
            cur.clear()
            in_word = False

    def end_segment() -> None:
        end_word()
        if words:
            segments.append(words.copy())
            words.clear()

    def substitution(body: str) -> bool:
        sub = _split(body, depth + 1)
        if sub is None:
            return False
        segments.extend(sub)
        return True

    while i < n:
        c = s[i]
        if c in " \t\r":
            end_word()
            i += 1
        elif c in "\n;&|()":
            end_segment()
            i += 1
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
        else:
            out.append(w)
    return out


def _command_words(words: list[str]) -> list[str]:
    """Drop keywords, variable assignments and wrappers (sudo, env, ...)."""
    i, n = 0, len(words)
    while i < n:
        w = words[i]
        base = w.rsplit("/", 1)[-1]
        if w in _KEYWORDS or _ASSIGNMENT.match(w):
            i += 1
        elif base in _WRAPPER_VALUE_OPTS:
            value_opts = _WRAPPER_VALUE_OPTS[base]
            i += 1
            while i < n and words[i].startswith("-") and words[i] != "-":
                i += 2 if words[i] in value_opts else 1
        elif base == "timeout":
            i += 1
            while i < n and words[i].startswith("-"):
                i += 2 if words[i] in ("-s", "-k", "--signal", "--kill-after") else 1
            i += 1  # the duration
        else:
            break
    return words[i:]


def _long_opt(arg: str, name: str) -> bool:
    """True if ``arg`` is ``name`` or an abbreviation of it (getopt accepts both)."""
    return len(arg) >= 3 and name.startswith(arg)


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
    if recursive and force:
        for t in targets:
            norm = re.sub(r"/+", "/", t)
            if len(norm) > 1:
                norm = norm.rstrip("/") or "/"
            if norm in _ROOT_OR_HOME:
                return "deny"
    return "allow"


def _push_verdict(args: list[str]) -> Verdict:
    force = mirror = False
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
            elif name in _PUSH_VALUE_OPTS and "=" not in a:
                j += 1
        elif a == "-o":
            j += 1
        elif "f" in a[1:]:
            force = True
        j += 1

    refspecs = positional[1:]
    if not refspecs:
        return "ask" if force or mirror else "allow"
    verdict: Verdict = "ask" if mirror else "allow"
    for ref in refspecs:
        plus = ref.startswith("+")
        if not (force or plus):
            continue
        spec = ref[1:] if plus else ref
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        dst = dst.removeprefix("refs/heads/")
        if dst in _PROTECTED_BRANCHES:
            return "deny"
        if dst in ("", "HEAD", "@") or "*" in dst:
            verdict = "ask"
    return verdict


def _git_verdict(args: list[str]) -> Verdict:
    i, n = 0, len(args)
    while i < n and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_VALUE_OPTS else 1
    if i < n and args[i] == "push":
        return _push_verdict(args[i + 1 :])
    return "allow"


def _shell_c_script(args: list[str]) -> str | None:
    """The script of ``sh -c SCRIPT`` (also ``-lc``, ``-ec``), else None."""
    for k, a in enumerate(args):
        if a == "--" or not a.startswith("-"):
            return None
        if not a.startswith("--") and "c" in a[1:]:
            return args[k + 1] if k + 1 < len(args) else None
    return None


def _segment_verdict(words: list[str], depth: int) -> Verdict:
    words = _command_words(_strip_redirects(words))
    if not words:
        return "allow"
    name = words[0].rsplit("/", 1)[-1]
    args = words[1:]
    if name == "rm":
        return _rm_verdict(args)
    if name == "git":
        return _git_verdict(args)
    if name in _SHELLS:
        script = _shell_c_script(args)
        return "allow" if script is None else _text_verdict(script, depth + 1)
    if name == "eval":
        return _text_verdict(" ".join(args), depth + 1)
    return "allow"


def _text_verdict(text: str, depth: int = 0) -> Verdict:
    segments = _split(text, depth)
    if segments is None:
        return "deny" if _LEGACY_DENY.search(text) else "allow"
    verdict: Verdict = "allow"
    for words in segments:
        v = _segment_verdict(words, depth)
        if _RANK[v] > _RANK[verdict]:
            verdict = v
            if v == "deny":
                break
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
        return "ask", _FORCE_PUSH_REASON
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
