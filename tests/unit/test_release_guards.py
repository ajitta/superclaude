"""`make release` stops before `gh release create` and the stable push when a guard fails.

The recipe runs under the real make (resolved before PATH changes) in a temp
directory, with stub `git`, `gh`, `make` and `uv` first in PATH. The stubs log
their argv and answer from a scripted table; any call the table does not script
exits 99, so no real release, push or workflow dispatch can run. Only the
temp directory is written: the Makefile is read with `-f <repo>/Makefile`.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = ROOT / "Makefile"
REAL_MAKE = shutil.which("make")

pytestmark = [
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stubs"),
    pytest.mark.skipif(REAL_MAKE is None, reason="needs make"),
]

HEAD = "a" * 40
OTHER = "b" * 40
TAG = "v1.2.2"

# One stub program; argv[0]'s name picks the tool. Scenario keys:
# branch, dirty, origin (origin/master per fetch count), tag, core, commands, ci_rc,
# remote_tag (ls-remote line for v<version>), ls_remote_rc, create_rc.
_STUB = r"""
import json, os, sys
name = os.path.basename(sys.argv[0]); args = sys.argv[1:]
d = os.environ["STUB_DIR"]
sc = json.load(open(os.path.join(d, "scenario.json")))
with open(os.path.join(d, "calls.log"), "a") as f:
    f.write(json.dumps([name] + args) + "\n")
def fetches():
    p = os.path.join(d, "fetches")
    return int(open(p).read()) if os.path.exists(p) else 0
def out(s=""):
    if s:
        print(s)
    sys.exit(0)
if name == "git":
    if args == ["rev-parse", "HEAD"]:
        out(sc["head"])
    if args == ["branch", "--show-current"]:
        out(sc["branch"])
    if args == ["diff", "--quiet", "HEAD"]:
        sys.exit(1 if sc["dirty"] else 0)
    if args == ["fetch", "-q", "origin", "master"]:
        n = fetches() + 1
        open(os.path.join(d, "fetches"), "w").write(str(n))
        out()
    if args == ["rev-parse", "origin/master"]:
        seq = sc["origin"]
        out(seq[min(max(fetches() - 1, 0), len(seq) - 1)])
    if args == ["describe", "--tags", "--abbrev=0", "--match", "v*"]:
        if sc["tag"]:
            out(sc["tag"])
        sys.exit(128)
    if args == ["ls-remote", "origin", "refs/tags/v" + sc["version"]]:
        if sc["ls_remote_rc"]:
            sys.exit(sc["ls_remote_rc"])
        out(sc["remote_tag"])
    if args[:2] == ["diff", "--name-only"] and sc["tag"] and args[2] == sc["tag"] + "..HEAD":
        area = args[4]
        out(sc["core"] if area == "src/superclaude/core" else sc["commands"] if area == "src/superclaude/commands" else "")
    if args == ["push", "origin", sc["head"] + ":refs/heads/stable"]:
        out()
if name == "gh" and args[:3] == ["release", "create", "v" + sc["version"]]:
    sys.exit(sc["create_rc"])
if name == "gh" and args[:3] == ["run", "list", "--commit"] and args[4:] == [
    "--workflow", "Tests", "--status", "success", "--json", "databaseId", "--jq", "length"
]:
    out("1" if args[3] in sc["green"] else "0")
if name == "make" and args == ["--no-print-directory", "ci", "SHA=" + sc["head"]]:
    sys.exit(sc["ci_rc"])
sys.stderr.write("STUB %s: unscripted call %r\n" % (name, args))
sys.exit(99)
"""

_PASSING = {
    "version": "1.2.3",
    "head": HEAD,
    "branch": "master",
    "dirty": False,
    "origin": [HEAD],
    "tag": TAG,
    "core": "",
    "commands": "",
    "ci_rc": 0,
    "remote_tag": "",
    "ls_remote_rc": 0,
    "create_rc": 0,
    "green": [],
}

_CHANGELOG = "# Changelog\n\n## [Unreleased]\n\n## [1.2.3] - 2026-11-28\n\n### Fixed\n\n- a fix\n"


def _make(
    tmp_path: Path, *targets: str, canary_ok: str = "", env_sha: str = "", **changes
):
    assert REAL_MAKE is not None
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "scenario.json").write_text(json.dumps({**_PASSING, **changes}))
    for tool in ("git", "gh", "make", "uv"):
        path = stubs / tool
        path.write_text(f"#!{sys.executable}\n{_STUB}")
        path.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    (work / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    (work / "CHANGELOG.md").write_text(_CHANGELOG)
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "STUB_DIR": str(stubs),
        "GH_REPO": "o/r",  # skips the Makefile's parse-time `git remote get-url`
        "LC_ALL": "C",
    }
    if canary_ok:
        env["CANARY_OK"] = canary_ok
    if env_sha:
        env["SHA"] = env_sha
    proc = subprocess.run(
        [REAL_MAKE, "--no-print-directory", "-f", str(MAKEFILE), *targets],
        cwd=work,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    log = stubs / "calls.log"
    calls = (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )
    return proc, calls


def _shipped(calls) -> list:
    return [
        c
        for c in calls
        if c[:3] == ["gh", "release", "create"] or c[:2] == ["git", "push"]
    ]


def test_release_passes_its_sha_to_ci(tmp_path):
    proc, calls = _make(tmp_path, "release")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert ["make", "--no-print-directory", "ci", f"SHA={HEAD}"] in calls
    create = next(c for c in calls if c[:3] == ["gh", "release", "create"])
    assert create[create.index("--target") + 1] == HEAD
    assert ["git", "push", "origin", f"{HEAD}:refs/heads/stable"] in calls
    # origin/master is read again after ci, before anything ships
    ci_at = calls.index(["make", "--no-print-directory", "ci", f"SHA={HEAD}"])
    assert ["git", "rev-parse", "origin/master"] in calls[ci_at : calls.index(create)]


def test_release_stops_when_origin_master_moved_during_ci(tmp_path):
    proc, calls = _make(tmp_path, "release", origin=[HEAD, OTHER])
    assert proc.returncode != 0
    assert not _shipped(calls), calls
    assert "origin/master" in proc.stdout + proc.stderr


@pytest.mark.parametrize(
    "case",
    [
        {"branch": "feature/x"},
        {"dirty": True},
        {"origin": [OTHER]},
        {"remote_tag": f"{OTHER}\trefs/tags/v1.2.3"},
        {"ls_remote_rc": 128},
        {"tag": ""},
        {"core": "src/superclaude/core/RULES.md"},
        {"commands": "src/superclaude/commands/plan.md"},
        {"ci_rc": 2},
    ],
    ids=[
        "not-master",
        "dirty-tree",
        "head-not-origin",
        "already-released",
        "tag-check-failed",
        "no-tag",
        "core-changed",
        "command-changed",
        "ci-failed",
    ],
)
def test_release_guard_blocks(tmp_path, case):
    """Each guard stops the release; the ones before `make ci` stop before it, so a
    refused release spends no Tests run (and a later check cannot mask a lost one)."""
    proc, calls = _make(tmp_path, "release", **case)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert not _shipped(calls), calls
    assert "unscripted" not in proc.stderr, proc.stderr
    ran_ci = any(c[0] == "make" for c in calls)
    assert ran_ci is ("ci_rc" in case), calls


def test_an_already_released_version_is_named(tmp_path):
    proc, _ = _make(tmp_path, "release", remote_tag=f"{OTHER}\trefs/tags/v1.2.3")
    assert "v1.2.3 is already released" in proc.stdout + proc.stderr


@pytest.mark.parametrize("create_rc", [0, 1])
def test_release_leaves_no_notes_file(tmp_path, create_rc):
    """A failed `gh release create` stops before the stable push and still cleans up."""
    proc, calls = _make(tmp_path, "release", create_rc=create_rc)
    assert (proc.returncode == 0) is (create_rc == 0), proc.stdout + proc.stderr
    assert any(c[:3] == ["gh", "release", "create"] for c in calls), calls
    assert any(c[:2] == ["git", "push"] for c in calls) is (create_rc == 0), calls
    assert not (tmp_path / "work" / ".release-notes.md").exists()


@pytest.mark.parametrize(
    "case",
    [
        {"core": "src/superclaude/core/RULES.md"},
        {"commands": "src/superclaude/commands/plan.md"},
    ],
    ids=["core-changed", "command-changed"],
)
def test_canary_ok_lets_a_gated_change_release(tmp_path, case):
    proc, calls = _make(tmp_path, "release", canary_ok="1", **case)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(_shipped(calls)) == 2, calls


def test_ci_checks_the_sha_it_is_given(tmp_path):
    proc, calls = _make(tmp_path, "ci", f"SHA={HEAD}", origin=[OTHER], green=[HEAD])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [c[4] for c in calls if c[:3] == ["gh", "run", "list"]] == [HEAD]


def test_ci_defaults_to_origin_master(tmp_path):
    proc, calls = _make(tmp_path, "ci", origin=[OTHER], green=[OTHER])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [c[4] for c in calls if c[:3] == ["gh", "run", "list"]] == [OTHER]


def test_ci_refuses_to_dispatch_for_a_sha_that_is_not_origin_master(tmp_path):
    proc, calls = _make(tmp_path, "ci", f"SHA={HEAD}", origin=[OTHER])
    assert proc.returncode != 0
    assert not [c for c in calls if c[:3] == ["gh", "workflow", "run"]], calls
    assert "unscripted" not in proc.stderr, proc.stderr


def test_ci_ignores_an_exported_sha(tmp_path):
    """Only `make ci SHA=...` names the commit; a SHA left in the environment
    must not make a plain `make ci` report an old green commit."""
    proc, calls = _make(
        tmp_path, "ci", env_sha=HEAD, origin=[OTHER], green=[HEAD, OTHER]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [c[4] for c in calls if c[:3] == ["gh", "run", "list"]] == [OTHER]
