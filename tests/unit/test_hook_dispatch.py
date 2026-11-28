"""`superclaude hook <name>` — the console entry every hooks.json command runs.

Two things break silently here and these tests pin both. The registry has to
cover exactly what hooks.json ships: a name registered in hooks.json but not in
``HOOKS`` runs nothing, and the exit code for it is pinned at 1 — loud in
stderr, but never 2, which would block every tool call of a teammate whose
package is older than the committed settings.json (why: ``hook_dispatch.py``'s
module docstring). And the fast path has to stay fast: ``entry.py``
dispatches ``hook`` before importing click (why and the numbers:
``hook_dispatch.py``'s module docstring); one stray import of
``superclaude.cli.main`` from that path doubles every hook's cost without
failing anything.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest
from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[2]
PKG = REPO_ROOT / "src" / "superclaude"


def _shipped_commands() -> list[str]:
    config = json.loads((PKG / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    return [
        hook["command"]
        for array in config["hooks"].values()
        for entry in array
        for hook in entry["hooks"]
    ]


def _shipped_names() -> set[str]:
    names = set()
    for command in _shipped_commands():
        tokens = command.split()
        assert tokens[:2] == ["superclaude", "hook"], command
        names.add(tokens[2])
    return names


class TestRegistry:
    """hooks.json, the registry and scripts/ name the same ten hooks."""

    def test_every_shipped_command_dispatches(self):
        from superclaude.cli.hook_dispatch import HOOKS

        assert _shipped_names() == set(HOOKS)

    def test_every_registered_hook_is_a_shipped_script_with_main(self):
        from superclaude.cli.hook_dispatch import HOOKS

        for name, (module_name, _forwards_argv) in HOOKS.items():
            assert (PKG / "scripts" / f"{name}.py").is_file(), name
            assert module_name == f"superclaude.scripts.{name}", name
            assert callable(importlib.import_module(module_name).main), name

    def test_only_insight_writer_takes_arguments(self):
        """The one script with subcommands is the one hooks.json passes them to."""
        from superclaude.cli.hook_dispatch import HOOKS

        with_args = {
            command.split()[2]
            for command in _shipped_commands()
            if len(command.split()) > 3
        }
        assert with_args == {name for name, (_m, fwd) in HOOKS.items() if fwd}


@pytest.fixture
def fake_hook(monkeypatch):
    """Register a throwaway module as hook `fake`; returns a setter for main()."""
    from superclaude.cli import hook_dispatch

    module = types.ModuleType("superclaude_test_fake_hook")
    monkeypatch.setitem(sys.modules, module.__name__, module)

    def register(main, forwards_argv=False):
        module.main = main
        monkeypatch.setitem(
            hook_dispatch.HOOKS, "fake", (module.__name__, forwards_argv)
        )
        return module

    return register


class TestRunHook:
    def test_no_name_is_a_usage_error(self, capsys):
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook([]) == 2
        assert "usage: superclaude hook" in capsys.readouterr().err

    def test_help_lists_every_hook(self, capsys):
        from superclaude.cli.hook_dispatch import HOOKS, run_hook

        assert run_hook(["--help"]) == 0
        out = capsys.readouterr().out
        for name in HOOKS:
            assert name in out

    def test_unknown_name_exits_1_and_names_it(self, capsys):
        """1 on purpose: a project-scope settings.json can name a hook that a
        teammate's older package does not have, and 2 would block their
        session until they upgrade. Fail open, but say so."""
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook(["no_such_hook"]) == 1
        assert "no_such_hook" in capsys.readouterr().err

    def test_arguments_to_a_stdin_only_hook_are_refused(self, fake_hook, capsys):
        """A stray token on a no-argument hook is a hooks.json typo, not noise."""
        calls = []
        fake_hook(lambda: calls.append("ran"))
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook(["fake", "harvest-from-hook"]) == 1
        assert calls == [], "the script ran despite the refused argument"
        assert "takes no arguments" in capsys.readouterr().err

    def test_none_return_is_exit_0(self, fake_hook):
        fake_hook(lambda: None)
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook(["fake"]) == 0

    def test_int_return_is_the_exit_code(self, fake_hook):
        fake_hook(lambda: 3)
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook(["fake"]) == 3

    def test_a_system_exit_from_main_propagates(self, fake_hook):
        """insight_writer's argparse exits 2 from inside main(); a script that
        chooses to exit directly must reach the process exit code exactly as
        under `python script.py`. (The shipped guards block by printing a
        decision and returning, so this is not their path.)"""

        def blocking():
            sys.exit(2)

        fake_hook(blocking)
        from superclaude.cli.hook_dispatch import run_hook

        with pytest.raises(SystemExit) as raised:
            run_hook(["fake"])
        assert raised.value.code == 2

    def test_argv_and_prog_are_forwarded(self, fake_hook):
        seen = {}

        def main(argv, prog):
            seen["argv"], seen["prog"] = argv, prog
            return 0

        fake_hook(main, forwards_argv=True)
        from superclaude.cli.hook_dispatch import run_hook

        assert run_hook(["fake", "sub", "--flag", "x"]) == 0
        assert seen == {"argv": ["sub", "--flag", "x"], "prog": "superclaude hook fake"}

    def test_insight_writer_help_names_the_console_entry(self, capsys):
        from superclaude.cli.hook_dispatch import run_hook

        with pytest.raises(SystemExit) as raised:
            run_hook(["insight_writer", "--help"])
        assert raised.value.code == 0
        assert "usage: superclaude hook insight_writer" in capsys.readouterr().out


def _run_entry(code: str, tmp_path: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(tmp_path))
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


_NO_CLICK = (
    "import sys\n"
    "for name in ('click', 'yaml', 'superclaude.cli.main'):\n"
    "    assert name not in sys.modules, name + ' imported on the hook fast path'\n"
)


class TestEntryFastPath:
    """The console script reaches a hook without paying for the click app."""

    def test_the_console_script_targets_entry(self):
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert 'superclaude = "superclaude.cli.entry:main"' in pyproject

    def test_importing_the_dispatch_path_does_not_import_click(self, tmp_path):
        result = _run_entry(
            "import superclaude.cli.entry, superclaude.cli.hook_dispatch\n" + _NO_CLICK,
            tmp_path,
        )
        assert result.returncode == 0, result.stderr

    def test_a_shipped_hook_runs_through_entry_without_click(self, tmp_path):
        """memory_staleness: read-only, and for a fresh project root it has
        nothing to report — a clean exit 0 with click never imported."""
        result = _run_entry(
            "import sys\n"
            "sys.argv = ['superclaude', 'hook', 'memory_staleness']\n"
            "from superclaude.cli.entry import main\n"
            "rc = main()\n" + _NO_CLICK + "raise SystemExit(rc)\n",
            tmp_path,
        )
        assert result.returncode == 0, result.stderr

    def test_an_unknown_hook_exits_1_through_entry(self, tmp_path):
        result = _run_entry(
            "import sys\n"
            "sys.argv = ['superclaude', 'hook', 'no_such_hook']\n"
            "from superclaude.cli.entry import main\n"
            "raise SystemExit(main())\n",
            tmp_path,
        )
        assert result.returncode == 1
        assert "no_such_hook" in result.stderr

    def test_the_shims_own_directory_is_dropped_from_sys_path(
        self, tmp_path, monkeypatch
    ):
        """`~/.local/bin` is a shared user bin; a stray `json.py` there would
        shadow the stdlib for every hook. The old form ran from a directory
        superclaude owned, and entry keeps that property."""
        from superclaude.cli import entry

        shim = tmp_path / "bin" / "superclaude"
        shim.parent.mkdir()
        shim.write_text("#!/usr/bin/env python\n", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", [str(shim), "hook", "--help"])
        monkeypatch.setattr(sys, "path", [str(shim.parent), *sys.path])

        assert entry.main() == 0
        assert str(shim.parent) not in sys.path

    def test_everything_else_reaches_the_click_app(self, tmp_path):
        result = _run_entry(
            "import sys\n"
            "sys.argv = ['superclaude', '--version']\n"
            "from superclaude.cli.entry import main\n"
            "main()\n",
            tmp_path,
        )
        assert result.returncode == 0, result.stderr
        assert "superclaude, version" in result.stdout


class TestClickRegistration:
    """`hook` is also a click command: the --help listing, and the path a
    console script generated by a previous release still takes."""

    def test_hook_subcommand_registered(self):
        from superclaude.cli.main import main as cli

        assert "hook" in cli.commands

    def test_help_via_click_lists_the_hooks(self):
        from superclaude.cli.main import main as cli

        result = CliRunner().invoke(cli, ["hook", "--help"])

        assert result.exit_code == 0, result.output
        assert "context_loader" in result.output

    def test_unknown_hook_via_click_exits_1(self):
        """The click fallback passes run_hook's code through unchanged."""
        from superclaude.cli.main import main as cli

        result = CliRunner().invoke(cli, ["hook", "no_such_hook"])

        assert result.exit_code == 1


# A Korean prompt plus an emoji, the way Claude Code pipes it: UTF-8 bytes.
_NON_ASCII_PROMPT = "--brainstorm 한글 테스트 🚀"
_SCRIPTS = PKG / "scripts"


def _run_on_cp949_console(entry: str, tmp_path: Path, prompt: str):
    """Run context_loader with stdio set to cp949, Python's pipe encoding on a
    Korean Windows console (the ANSI code page), and return the result.

    ``entry`` is ``dispatch`` (``superclaude hook context_loader``, the form
    hooks.json registers) or ``direct`` (``python context_loader.py``).
    """
    project = tmp_path / "proj"
    (project / ".claude" / "superclaude").mkdir(parents=True)
    env = dict(
        os.environ,
        PYTHONIOENCODING="cp949",
        CLAUDE_PROJECT_DIR=str(project),
        SUPERCLAUDE_PATH=str(PKG),
    )
    env.pop("PYTHONUTF8", None)
    if entry == "dispatch":
        argv = [
            sys.executable,
            "-c",
            "import sys\n"
            "sys.argv = ['superclaude', 'hook', 'context_loader']\n"
            "from superclaude.cli.entry import main\n"
            "raise SystemExit(main())\n",
        ]
    else:
        argv = [sys.executable, str(_SCRIPTS / "context_loader.py")]
    payload = {"prompt": prompt, "session_id": "cp949-session", "cwd": str(project)}
    return subprocess.run(
        argv,
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=60,
    )


class TestNonUtf8Console:
    """Hook stdio is UTF-8 whatever the console code page (H-1).

    Python on Windows encodes pipes with the ANSI code page (cp949 on a Korean
    install, cp1252 on a Western one). Claude Code writes the hook's stdin as
    UTF-8 and reads its stdout as UTF-8, so without a reconfigure a Korean
    prompt failed to decode (read_hook_stdin returned "" and nothing was
    injected) and a mode file holding an em dash failed to encode (exit 1,
    traceback). ``PYTHONIOENCODING=cp949`` reproduces that code page here.
    """

    @pytest.mark.parametrize("entry", ["dispatch", "direct"])
    def test_hook_survives_cp949_console(self, entry, tmp_path):
        result = _run_on_cp949_console(entry, tmp_path, _NON_ASCII_PROMPT)

        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        assert b"Traceback" not in result.stderr
        out = result.stdout.decode("utf-8")  # strict: the bytes must be UTF-8
        assert '<context-inject file="modes/MODE_Brainstorming.md"' in out, out
        # The mode file carries characters cp949 cannot encode (em dash).
        assert "\u2014" in out

    @pytest.mark.parametrize("entry", ["dispatch", "direct"])
    def test_non_cp949_output_survives_an_ascii_prompt(self, entry, tmp_path):
        """--tavily prints the fallback hint, which opens with U+2139 — an
        encode failure even when the prompt itself is ASCII."""
        result = _run_on_cp949_console(entry, tmp_path, "check this --tavily")

        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        out = result.stdout.decode("utf-8")
        assert "\u2139" in out, out
        assert 'src="mcp/MCP_Tavily.md"' in out


class TestForceUtf8Stdio:
    def test_reconfigures_all_three_streams(self, monkeypatch):
        import io

        from superclaude.utils import force_utf8_stdio

        streams = {
            name: io.TextIOWrapper(io.BytesIO(), encoding="cp949")
            for name in ("stdin", "stdout", "stderr")
        }
        for name, stream in streams.items():
            monkeypatch.setattr(sys, name, stream)

        force_utf8_stdio()

        for name, stream in streams.items():
            assert stream.encoding == "utf-8", name
            assert stream.errors == "replace", name

    def test_a_stream_without_reconfigure_is_left_alone(self, monkeypatch):
        """pytest capture, a None stream under pythonw, a caller's own object."""
        from superclaude.utils import force_utf8_stdio

        class Plain:
            def write(self, text):
                return len(text)

        monkeypatch.setattr(sys, "stdout", Plain())
        monkeypatch.setattr(sys, "stdin", None)

        force_utf8_stdio()  # must not raise

    def test_a_reconfigure_that_raises_is_swallowed(self, monkeypatch):
        from superclaude.utils import force_utf8_stdio

        class Refuses:
            def reconfigure(self, **kwargs):
                raise ValueError("I/O operation on closed file")

        monkeypatch.setattr(sys, "stderr", Refuses())

        force_utf8_stdio()  # must not raise

    def test_every_script_reconfigures_when_run_directly(self):
        """``python <script>.py`` bypasses hook_dispatch, so each script's own
        ``__main__`` block must call force_utf8_stdio before main()."""
        import ast

        from superclaude.cli.hook_dispatch import HOOKS

        missing = []
        for name in HOOKS:
            tree = ast.parse((_SCRIPTS / f"{name}.py").read_text(encoding="utf-8"))
            guard = [
                node
                for node in tree.body
                if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test)
            ]
            assert guard, f"{name}.py has no __main__ block"
            body = [ast.unparse(stmt) for stmt in guard[0].body]
            if not body or body[0] != "force_utf8_stdio()":
                missing.append(name)
        assert missing == [], f"no force_utf8_stdio() first in __main__: {missing}"
