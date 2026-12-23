"""Verdict table for the tokenizing destructive_guard.

The guard splits a Bash command into simple commands on unquoted control
operators (``;``, ``&&``, ``||``, ``|``, ``&``, newline) and judges each one by
its words, so a quoted mention given to a printing command or git passes and a
chained or multi-line
command cannot hide behind the first line. An argument another program runs
(``ssh host '...'``, ``python3 -c``) and a heredoc that a non-printing command
receives are judged as command lines. ``tests/unit/test_safety_hooks.py`` keeps the
older cases and the warn tier.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from superclaude.scripts import destructive_guard

_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "superclaude"
    / "scripts"
    / "destructive_guard.py"
)

VERDICTS = [
    # --- deny: rm on the filesystem root or the home directory
    ("rm -rf /", "deny"),
    ("rm -rf --no-preserve-root /", "deny"),
    ("rm -fr /", "deny"),
    ("rm -Rf /", "deny"),
    ("rm -r -f /", "deny"),
    ("rm --recursive --force /", "deny"),
    ("rm -rf /*", "deny"),
    ("rm -rf //", "deny"),
    ("rm -rf ~", "deny"),
    ("rm -rf ~/", "deny"),
    ("rm -rf $HOME", "deny"),
    ('rm -rf "$HOME"', "deny"),
    ("rm -rf ${HOME}/", "deny"),
    ("rm -rf ${HOME:?}", "deny"),
    ("rm -rf ${HOME:?}/", "deny"),
    ("rm -rf /;", "deny"),
    ("echo a; rm -rf /", "deny"),
    ("true && rm -rf /", "deny"),
    ("false || rm -rf /", "deny"),
    ("cat x | rm -rf /", "deny"),
    ("echo a\nrm -rf /", "deny"),
    ("sudo rm -rf /", "deny"),
    ("/bin/rm -rf /", "deny"),
    ("(rm -rf /)", "deny"),
    ("echo $(rm -rf /)", "deny"),
    ("bash -c 'rm -rf /'", "deny"),
    ("rm --no-preserve-root -rf /tmp/x", "deny"),
    # --- deny: force push whose destination is main/master
    ("git push --force origin main", "deny"),
    ("git push -f origin master", "deny"),
    ("git push origin +main", "deny"),
    ("git push -fo ci.skip origin main", "deny"),
    ("git push -ufoci.skip origin main", "deny"),
    ("git push origin +refs/heads/main", "deny"),
    ("git push origin main --force", "deny"),
    ("git push -uf origin main", "deny"),
    ("git push --force origin feature:main", "deny"),
    ("git -C repo push -f origin master", "deny"),
    ("git push origin feature +master", "deny"),
    ("git push -f origin heads/main", "deny"),  # git resolves heads/ and refs/heads/
    ("git push -f origin HEAD:heads/master", "deny"),
    ("git push -f origin refs/heads/main", "deny"),
    # --- deny: only launcher stripping or the find -exec branch reaches these
    ("sudo git push -f origin main", "deny"),
    ("timeout 5 git push --force origin master", "deny"),
    ("sudo sh -c 'rm -rf /'", "deny"),
    ("xargs -0 bash -c 'rm -rf $HOME'", "deny"),
    ("find . -exec git push -f origin main \\;", "deny"),
    ("find . -exec sh -c 'rm -rf /' \\;", "deny"),
    # --- deny: an argument that another program runs as a command line
    ("ssh host 'rm -rf /*'", "deny"),
    ('ssh host "sudo rm -rf /*"', "deny"),
    ("su -c 'rm -rf /*' root", "deny"),
    ("watch 'rm -rf /*'", "deny"),
    ("env -S 'rm -rf /*'", "deny"),
    ("env --split-string='rm -rf /*'", "deny"),
    ("bash -o pipefail -c 'rm -rf /*'", "deny"),
    ("bash -O extglob -c 'rm -rf /*'", "deny"),
    ("docker exec c sh -c 'rm -rf /*'", "deny"),
    ("kubectl exec pod -- sh -c 'rm -rf /*'", "deny"),
    ("python3 -c 'import os; os.system(\"rm -rf /*\")'", "deny"),
    ("perl -e 'system(\"rm -rf /*\")'", "deny"),
    ("git rebase -i --exec 'rm -rf /*' HEAD~3", "deny"),
    ("git rebase --exec='rm -rf ~' main", "deny"),
    # --- deny: rm behind a launcher or wrapper
    ("xargs rm -rf /", "deny"),
    ("echo | xargs rm -rf /*", "deny"),
    ("xargs -n 1 -I {} rm -rf /", "deny"),
    ("find . -exec rm -rf /* ;", "deny"),
    ("find . -exec rm -rf / \\;", "deny"),
    ("find . -name x -execdir rm -rf ~ +", "deny"),
    ("find . -ok rm -rf / \\;", "deny"),
    ("busybox rm -rf /", "deny"),
    ("ssh host rm -rf /", "deny"),
    ("ssh -p 22 host rm -rf /", "deny"),
    ("watch rm -rf /", "deny"),
    ("watch -n 1 rm -rf /", "deny"),
    ("setsid rm -rf /", "deny"),
    ("stdbuf -o0 rm -rf /", "deny"),
    ("ionice -c3 rm -rf /", "deny"),
    ("chrt -f 10 rm -rf /", "deny"),
    ("taskset -c 0 rm -rf /", "deny"),
    ("flock /tmp/lock rm -rf /", "deny"),
    ("chroot /mnt rm -rf /", "deny"),
    ("strace -f -o log rm -rf /", "deny"),
    ("nice -5 rm -rf /", "deny"),
    ("nice -n 5 rm -rf /", "deny"),
    ("sudo --user root rm -rf /", "deny"),
    ("sudo --user=root rm -rf /", "deny"),
    ("sudo -E rm -rf /", "deny"),
    ("doas -u root rm -rf /", "deny"),
    ("env --chdir /tmp rm -rf /", "deny"),
    ("env --unset=FOO rm -rf /", "deny"),
    ("time -p rm -rf /", "deny"),
    ("parallel rm -rf / ::: x", "deny"),  # unknown launcher: safety net
    # --- deny: git behind a launcher this module does not know (safety net)
    ("uv run git push -f origin main", "deny"),
    ("docker exec c git push -f origin main", "deny"),
    ("kubectl exec pod -- git push -f origin main", "deny"),
    ("poetry run git push --force origin master", "deny"),
    # --- heredocs: the body is data, but substitutions in it still run
    ("cat <<EOF\n$(rm -rf /)\nEOF", "deny"),
    ("cat <<EOF\nhi\nEOF\nrm -rf /", "deny"),
    ("echo $((1<<2))\nrm -rf /", "deny"),
    ("bash <<EOF\nrm -rf /\nEOF", "deny"),  # heredoc is the shell's script
    ("cat <<'EOF' | sh\nrm -rf /\nEOF", "deny"),
    ('python3 - <<EOF\nimport os; os.system("rm -rf /*")\nEOF', "deny"),
    ("ssh host <<EOF\nrm -rf /*\nEOF", "deny"),
    ("sudo -s <<EOF\nrm -rf /*\nEOF", "deny"),
    ("bash <<< 'rm -rf /'", "deny"),  # a here-string is the shell's script
    ("sh -s <<< 'rm -rf ~'", "deny"),
    ('bash <<<"git push -f origin main"', "deny"),
    ("python3 <<< 'import os; os.system(\"rm -rf /\")'", "deny"),
    # A here-string inside $(...) is read the same way.
    ("$(bash <<< 'rm -rf /')", "deny"),
    ("echo $(bash <<< 'rm -rf /')", "deny"),
    ("x=$(bash<<<'rm -rf /')", "deny"),
    ("r=$(python3 <<< 'print(1)'); bash <<< 'rm -rf ~'", "deny"),
    ("(( a <<b ))\nrm -rf /", "deny"),  # shift in an arithmetic command
    ("(( x = a<<b )) && ls\nrm -rf /", "deny"),
    ("echo $(( a <<b ))\nrm -rf /", "deny"),
    # --- ask: force push with no branch named
    ("git push --force", "ask"),
    ("git push -f origin", "ask"),
    ("git push --force origin HEAD", "ask"),
    ("git push -f origin $BRANCH", "ask"),  # destination only the shell knows
    ('git push -f origin "$(git branch --show-current)"', "ask"),
    # --- allow
    ("rm -rf ./build", "allow"),
    ("rm -rf /tmp/x", "allow"),
    ("rm -rf ~/project/build", "allow"),
    ("rm -r /", "allow"),  # no force flag; rm itself refuses the root
    ("rm -f /", "allow"),  # no recursion; rm cannot remove a directory
    ("git push -f origin feature/main-fix", "allow"),
    ("git push --force origin master:release", "allow"),
    ("git push --force origin main:release", "allow"),
    ("git push origin +feature", "allow"),
    ('git commit -m "rm -rf /"', "allow"),
    ("git commit -m 'git push -f origin main'", "allow"),
    ('echo "a; rm -rf /"', "allow"),
    ("echo rm -rf /", "allow"),
    ("echo hi # rm -rf /", "allow"),
    ("printf '%s\\n' rm -rf /", "allow"),
    ("grep 'rm -rf /' f", "allow"),
    ("echo 'rm -rf /'", "allow"),
    ("docker run img rm -rf /tmp/x", "allow"),
    ("ansible all -a 'rm -rf /tmp'", "allow"),
    ("ssh host 'ls -la; df -h'", "allow"),
    ("bash -o pipefail -c 'make test'", "allow"),
    # The script is the word after the option values: bash runs `rm` alone,
    # with `-rf` and `/` as $0 and $1.
    ("bash -o pipefail -c rm -rf /", "allow"),
    ("bash --rcfile x -c rm -rf /", "allow"),
    ("bash -eo pipefail -c rm -rf /", "allow"),
    ("git rebase --exec 'make test' HEAD~3", "allow"),
    ("uv run pytest -k 'a and b'", "allow"),
    ("python3 - <<'EOF'\nprint('rm -rf /tmp/x')\nEOF", "allow"),
    ("grep -n rm -rf /", "allow"),  # grep searches; the safety net skips it
    ("grep -n 'git push -f origin main' notes.md", "allow"),
    ("cat > notes.md <<'EOF'\nrm -rf /\nEOF", "allow"),
    ("cat <<EOF > f\nrm -rf /*\nEOF", "allow"),
    ("cat <<-EOF\n\trm -rf /\n\tEOF\nls", "allow"),
    ("cat <<'EOF'\n$(rm -rf /)\nEOF", "allow"),  # quoted delimiter: no expansion
    ("cat <<< 'rm -rf /'", "allow"),
    ("grep x <<< 'rm -rf /'", "allow"),
    ("x=$(cat <<< 'rm -rf /')", "allow"),
    ("r=$(python3 <<< 'print(1)')", "allow"),
    (
        "git commit -m \"$(cat <<'EOF'\nfix: don't let rm -rf / or"
        ' git push --force origin main through\nEOF\n)"',
        "allow",
    ),
    ("echo $((1<<2)); ls", "allow"),
    ("git push origin main", "allow"),
    ("git push --force-with-lease origin main", "allow"),
    ("git push -oci.fast origin main", "allow"),  # -o takes the rest as value
    ("git push -uoforce origin main", "allow"),
    ("git push -o force origin main", "allow"),
    ("git push --push-option force origin main", "allow"),
    ("(( a <<b ))\nls", "allow"),
    ("uv run git push origin main", "allow"),
    ("uv run git status", "allow"),
    ("docker run img git log", "allow"),
    # --- $'...' is one word with its escapes decoded; $"..." is "..."
    ("rm -rf $'/'", "deny"),
    (r"rm -rf $'\x2f'", "deny"),
    (r"rm -rf $'\57'", "deny"),
    (r"rm -rf $'\u002f'", "deny"),
    ("$'rm' -rf /", "deny"),
    ("bash -c $'rm -rf /'", "deny"),
    (r"bash -c $'echo a\nrm -rf /'", "deny"),
    ('rm -rf $"/"', "deny"),
    (r"echo $'it\'s'; rm -rf /; echo ok", "deny"),
    (r"echo $(echo $'it\'s)'; rm -rf /); echo ok", "deny"),
    ("rm -rf $'/\\0tail'", "deny"),  # bash ends the string at a NUL
    ("echo $$'a\\'; rm -rf /; echo ok", "deny"),  # $$ is the PID, then '...'
    ('echo $$"a"; rm -rf /; echo ok', "deny"),
    (r"echo $'don\'t rm -rf /'", "allow"),
    (r"git commit -m $'fix: it\'s\nrm -rf / no longer passes'", "allow"),
    ("rm -rf $'/tmp/x'", "allow"),
    ("echo \"cost $'5'\"", "allow"),  # no $'...' inside double quotes
    (r"echo $'\UFFFFFFFF \q \x'", "allow"),
    # --- deleting main/master on the remote
    ("git push origin :main", "deny"),
    ("git push origin :refs/heads/master", "deny"),
    ("git push origin feature :main", "deny"),
    ("git push origin --delete main", "deny"),
    ("git push --delete origin main", "deny"),
    ("git push origin --del main", "deny"),  # git accepts the abbreviation
    ("git push -d origin main", "deny"),
    ("git push -qd origin feature master", "deny"),
    ("git push origin --delete $BRANCH", "ask"),
    ("git push origin :$BRANCH", "ask"),
    ("git push origin --delete feature/main-fix", "allow"),
    ("git push origin :feature", "allow"),
    ("git push origin :refs/tags/main", "allow"),
    ("git push origin :", "allow"),  # the matching refspec, no deletion
    ("git push origin main:release", "allow"),
    ("git push -o d origin main", "allow"),
    ("git push --dry-run origin main", "allow"),
    # --- find that deletes everything under / or the home directory
    ("find / -delete", "deny"),
    ("find // -delete", "deny"),
    ("find ~ -delete", "deny"),
    ('find "$HOME/" -delete', "deny"),
    ("find -L / -delete", "deny"),
    ("find /tmp/x / -delete", "deny"),
    ("sudo find / -xdev -type f -delete", "deny"),
    ("find / -mindepth 1 -maxdepth 2 -delete", "deny"),
    ("find / -name '*' -delete", "deny"),
    ("find / -delete -name x", "deny"),  # evaluated left to right
    ("find / -name x -o -delete", "deny"),
    ("find / -path /proc -prune -o -delete", "deny"),
    ("find ~ ! -name keep -delete", "deny"),
    (r"find ~ -not \( -name a -o -name b \) -delete", "deny"),
    (r"find ~ \( -name a -o -type f \) -delete", "deny"),
    ("find / -exec rm -rf {} +", "deny"),
    (r"find ~ -type f -exec sudo rm -f {} \;", "deny"),
    ("find ~ -name .DS_Store -delete", "allow"),
    ("find ~ -type d -empty -delete", "allow"),
    ("find / -xdev -name core -type f -delete", "allow"),
    (r"find ~ \( -name '*.pyc' -o -name '*.pyo' \) -delete", "allow"),
    (r"find ~ -name '*.tmp' \( -type f -o -type l \) -delete", "allow"),
    (r"find ~ -mtime +30 -exec rm -f {} \;", "allow"),
    (r"find / -exec ls {} \; -name x -delete", "allow"),
    ("find . -delete", "allow"),
    ("find -delete", "allow"),
    ("find /tmp/build -delete", "allow"),
    ("find / -name '-delete'", "allow"),
    ("find / -print", "allow"),
    # --- a negated or link-only test can still narrow
    ("find ~ -xtype l -delete", "allow"),
    ("find ~ -type l -delete", "allow"),
    (r"find ~ -type l ! -exec test -e {} \; -delete", "allow"),
    ("find ~ -type f ! -newer stamp -delete", "allow"),
    ("find ~ -not -newermt 2020-01-01 -delete", "allow"),
    ("find ~ ! -mtime -30 -delete", "allow"),
    ("find ~ -mtime -30 -o -delete", "allow"),  # the same files
    (r"find ~ ! \( -mtime -30 -o -mmin -5 \) -delete", "allow"),
    ("find ~ ! ! -name x -delete", "allow"),
    ("find ~ -type f ! -size -100M -delete", "allow"),
    ("find ~ ! -user me -delete", "allow"),
    ("find ~ ! -perm -u+r -delete", "allow"),
    ("find ~ ! -type f ! -type d -delete", "allow"),
    ("find ~ -type f -type d -delete", "allow"),  # no file is both
    ("find ~ ! -type d -delete", "deny"),
    ("find ~ -type d -delete", "deny"),
    ("find ~ -xtype f -delete", "deny"),
    (r"find ~ -name a \( -type f -delete \)", "allow"),
    (r"find ~ \( -name a -or -type f \) -delete", "deny"),
    (r"find ~ \( -name a , -type f \) -delete", "deny"),
    (r"find ~ \( -type f -o -name a \) -name b -delete", "allow"),
    (r"find ~ -ok rm {} \;", "allow"),  # asks about each file
    ("find ~ -name '?*' -delete", "deny"),
    ("find ~ -name '?' -delete", "allow"),
    ("find ~ -name '???' -delete", "allow"),
    ("find ~ ! -name '??' -delete", "deny"),
    ("find ~ -regex '.+' -delete", "deny"),
    ("find ~ -regex '.*/..' -delete", "allow"),
    (r"find ~ -type d -exec rm -rf {}/node_modules \;", "allow"),
    (r"find ~ -type d -exec rm -rf {}/* \;", "deny"),
    (r"find ~ -execdir rm -rf ./{} \;", "deny"),
    (r"find ~ \( -name a -or -name b \) -delete", "allow"),
    (r"find ~ \( -type f , -name b \) -delete", "allow"),
    (r"find ~ \( -name b , -type f \) -delete", "deny"),
    ("find ~ ! -empty -delete", "deny"),
    ("find ~ ! -type l -delete", "deny"),
    (r"find ~ ! \( -name a -o -name b \) -delete", "deny"),
    (r"find ~ ! \( -type f -name a \) -delete", "deny"),
    ("find ~ -type f,l -delete", "deny"),
    # --- words that select (almost) everything, or take no or two values
    ("find -O3 / -delete", "deny"),
    ("find -D tree / -delete", "deny"),
    ("find -H -- / -delete", "deny"),
    ("find / -noignore_readdir_race -delete", "deny"),
    ("find / -some-new-option -delete", "allow"),
    ("find / -fprintf log %p -delete", "deny"),
    ("find / -fprint0 log -delete", "deny"),
    ("find / -regextype sed -delete", "deny"),
    ("find / -iwholename '*' -delete", "deny"),
    ("find / -regex '.*' -delete", "deny"),
    ("find / -regex '.*/core' -delete", "allow"),
    ("find / -writable -delete", "deny"),
    (r"find / -exec echo {} \; -delete", "deny"),
    ("find / -exec chmod u+w {} + -delete", "deny"),
    (r"find / -exec grep -q x {} \; -delete", "allow"),
    ("find / -name x , -delete", "deny"),
    ("find / -name x -or -delete", "deny"),
    (r"find / -execdir rm -rf {} \;", "deny"),
    (r"find / -exec rm -f /tmp/lock \;", "allow"),  # not the files found
    ("find / " + "\\( " * 400 + "-delete", "deny"),
    ("uv run find / -delete", "deny"),
    ("docker exec c find / -name x -delete", "allow"),
    # --- a tag is not a branch
    ("git push origin :refs/tags/$TAG", "allow"),
    ("git push origin --delete refs/tags/v$V", "allow"),
    ("git push origin --delete tag main", "allow"),
    ("git push origin --delete tag v1 main", "deny"),
    ("git push -f origin tag v1:main", "deny"),  # refs/tags/v1:main
    ("git push --force origin tag v1:refs/heads/main", "deny"),
    ("git push -f origin tag v1", "allow"),
    ("git push -f origin :/fix:main", "deny"),  # source `:/fix`
    ("git push origin :/fix:main", "allow"),
    ('git push -f origin "HEAD:${BRANCH:-main}"', "ask"),
    ('git push origin "+HEAD:${BRANCH:-main}"', "ask"),
    ('git push -f origin "HEAD:${A:-${B:-main}}"', "ask"),
    ('git push origin ":${BRANCH:-main}"', "ask"),
    ('git push origin --delete "${BRANCH:-main}"', "ask"),
    ('git push origin ":${B%:*}"', "ask"),
    ("git push -f origin HEAD:${B:?branch not set}", "ask"),
    ("git push origin +HEAD:${B:?branch not set}", "ask"),
    ("git push -f origin HEAD:${B:?missing; set B}", "ask"),
    ("git push -f origin ${B:?branch not set}", "ask"),
    ("git push origin :${B:?branch not set}", "ask"),
    ("git push origin --delete ${B:?branch not set}", "ask"),
    ("git push origin HEAD:${B:?branch not set}", "allow"),
    ("git push -f origin refs/tags/${T:?tag not set}", "allow"),
    ('git push -f origin "${SRC:-x}:main"', "deny"),
    ('git push -f origin "${SRC:-x}:feature"', "allow"),
    ('git push origin "HEAD:${BRANCH:-main}"', "allow"),
    ('git push origin ":refs/tags/${TAG:-v1}"', "allow"),
    ("git push origin tag v1:main", "allow"),  # a plain push, not forced
    ("git push origin :tags/$T", "allow"),
    # --- bash runs the lines before one it cannot read
    ("rm -rf ~\necho $'it\\'", "deny"),
    ("rm -rf ~\necho 'it", "deny"),
    ('git push -f origin main\necho "$(', "deny"),
    ("echo ok\necho 'rm -rf ~", "allow"),
    ("ls -la", "allow"),
    ("", "allow"),
]


@pytest.mark.parametrize(("cmd", "verdict"), VERDICTS)
def test_classify(cmd, verdict):
    assert destructive_guard.classify(cmd) == verdict
    assert destructive_guard.is_destructive(cmd) is (verdict == "deny")


@pytest.mark.parametrize(
    "cmd",
    [
        'rm -rf /* "unterminated',  # unbalanced quote: old regex verdict
        'echo "unterminated; rm -rf /',
        "git push -f origin main 'oops",
    ],
)
def test_unbalanced_quotes_fall_back_to_regex(cmd):
    assert destructive_guard.classify(cmd) == "deny"


def test_unbalanced_quote_without_regex_match_allows():
    assert destructive_guard.classify("echo 'unterminated") == "allow"


@pytest.mark.parametrize("value", [None, 42, ["rm", "-rf", "/"], {"a": 1}])
def test_non_string_command_is_allow(value):
    assert destructive_guard.classify(value) == "allow"
    assert destructive_guard.is_destructive(value) is False


def _run_main(monkeypatch, capsys, payload):
    monkeypatch.delenv("SUPERCLAUDE_DESTRUCTIVE_GUARD", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    destructive_guard.main()
    return capsys.readouterr().out


def test_main_asks_on_branchless_force_push(monkeypatch, capsys):
    out = _run_main(monkeypatch, capsys, {"tool_input": {"command": "git push -f"}})
    hso = json.loads(out)["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "ask"
    assert "main" in hso["permissionDecisionReason"]
    assert "reversible" not in hso["permissionDecisionReason"]


def test_main_denies_plus_refspec(monkeypatch, capsys):
    out = _run_main(
        monkeypatch, capsys, {"tool_input": {"command": "git push origin +main"}}
    )
    assert json.loads(out)["decision"] == "block"


def test_main_silent_on_quoted_mention(monkeypatch, capsys):
    out = _run_main(
        monkeypatch, capsys, {"tool_input": {"command": 'git commit -m "rm -rf /"'}}
    )
    assert out == ""


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_input": None},
        {"tool_input": "rm -rf /"},
        {"tool_input": ["rm -rf /"]},
        {"tool_input": {"command": None}},
        {"tool_input": {"command": ["rm", "-rf", "/"]}},
        {"tool_input": {"command": 7}},
        {},
    ],
)
def test_main_silent_on_malformed_tool_input(monkeypatch, capsys, payload):
    assert _run_main(monkeypatch, capsys, payload) == ""


@pytest.mark.parametrize(
    "raw",
    [
        '{"tool_input": null}',
        '{"tool_input": {"command": ["rm", "-rf", "/"]}}',
        '{"tool_input": "x"}',
    ],
)
def test_script_exits_zero_silently_on_malformed_input(raw):
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT)],
        input=raw,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""
    assert proc.stderr == ""
