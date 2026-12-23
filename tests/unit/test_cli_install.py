"""
Unit tests for CLI install command

Tests the command installation functionality.
"""

import builtins
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from superclaude.cli.install_components import (
    ensure_agent_memory_dir,
    install_all,
    install_hooks,
)
from superclaude.cli.install_inventory import (
    list_all_components,
    list_available_commands,
    list_installed_commands,
    uninstall_all,
)
from tests.conftest import init_git_repo

_PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "superclaude"


class TestInstallCommands:
    """Test suite for install commands functionality"""

    def test_list_available_commands(self):
        """Test listing available commands"""
        commands = list_available_commands()

        assert isinstance(commands, list)
        assert len(commands) > 0
        assert "research" in commands
        assert "index-repo" in commands

    def test_install_commands_to_temp_dir(self, tmp_path):
        """Test installing commands to a temporary directory"""
        success, message = install_all(base_path=tmp_path, force=False)

        assert success is True
        assert "installed" in message.lower()

        # Commands are installed to commands/sc/ subdirectory
        commands_dir = tmp_path / "commands" / "sc"
        assert commands_dir.exists()

        # Check that command files were copied
        command_files = list(commands_dir.glob("*.md"))
        assert len(command_files) > 0

        # Verify specific commands
        assert (commands_dir / "research.md").exists()
        assert (commands_dir / "index-repo.md").exists()

    def test_install_commands_skip_existing(self, tmp_path):
        """Test that existing commands are skipped without --force"""
        # First install
        success1, message1 = install_all(base_path=tmp_path, force=False)
        assert success1 is True

        # Second install without force
        success2, message2 = install_all(base_path=tmp_path, force=False)
        assert success2 is True
        assert "skipped" in message2.lower()

    def test_install_commands_force_reinstall(self, tmp_path):
        """Test force reinstall of existing commands"""
        # First install
        success1, message1 = install_all(base_path=tmp_path, force=False)
        assert success1 is True

        # Commands are in commands/sc/ subdirectory
        commands_dir = tmp_path / "commands" / "sc"
        research_file = commands_dir / "research.md"

        # Modify a file
        research_file.write_text("modified")
        assert research_file.read_text() == "modified"

        # Force reinstall
        success2, message2 = install_all(base_path=tmp_path, force=True)
        assert success2 is True
        assert "installed" in message2.lower()

        # Verify file was overwritten
        content = research_file.read_text()
        assert content != "modified"
        assert "research" in content.lower()

    def test_list_installed_commands(self, tmp_path):
        """Test listing installed commands"""
        assert list_installed_commands(base_path=tmp_path) == []

        install_all(base_path=tmp_path, force=False)

        installed = list_installed_commands(base_path=tmp_path)
        assert "research" in installed
        assert installed == list_available_commands()

    def test_available_commands_format(self):
        """Test that available commands have expected format"""
        commands = list_available_commands()

        # Should be list of strings
        assert all(isinstance(cmd, str) for cmd in commands)

        # Should not include file extensions
        assert all(not cmd.endswith(".md") for cmd in commands)

        # Should be sorted
        assert commands == sorted(commands)

    def test_research_command_exists(self, tmp_path):
        """Test that research command specifically gets installed"""
        install_all(base_path=tmp_path, force=False)

        # Commands are in commands/sc/ subdirectory
        commands_dir = tmp_path / "commands" / "sc"
        research_file = commands_dir / "research.md"
        assert research_file.exists()

        content = research_file.read_text()
        assert "research" in content.lower()
        assert len(content) > 100  # Should have substantial content

    def test_all_expected_commands_available(self):
        """Test that all expected commands are available"""
        commands = list_available_commands()

        expected = ["agent", "index-repo", "recommend", "research"]

        for expected_cmd in expected:
            assert expected_cmd in commands, (
                f"Expected command '{expected_cmd}' not found"
            )


class TestInstallCommandsEdgeCases:
    """Test edge cases and error handling"""

    def test_install_to_nonexistent_parent(self, tmp_path):
        """Test installation to path with nonexistent parent directories"""
        base = tmp_path / "a" / "b" / "c"

        success, message = install_all(base_path=base, force=False)

        assert success is True
        # Commands are in commands/sc/ subdirectory
        commands_dir = tmp_path / "a" / "b" / "c" / "commands" / "sc"
        assert commands_dir.exists()


def _count_hooks(hooks_json) -> int:
    """Inner hook commands across every event array of a hooks.json."""
    config = json.loads(hooks_json.read_text(encoding="utf-8"))
    return sum(
        len(entry.get("hooks", []))
        for array in config.get("hooks", {}).values()
        if isinstance(array, list)
        for entry in array
    )


class TestRegisteredHookVisibility:
    """--list-all must show what Claude Code will actually run.

    The "Hook configuration" row only reports that hooks.json arrived. Claude
    Code runs settings.json, and an install whose settings froze reads as fully
    current on that row alone — which is how a shipped hook stayed unregistered
    in a real install for weeks without anything reporting it.
    """

    SC = "~/.claude/superclaude/scripts"

    def _install(self, tmp_path, registered: list[str]):
        base = tmp_path / ".claude"
        (base / "hooks").mkdir(parents=True)
        (base / "hooks" / "hooks.json").write_text("{}", encoding="utf-8")
        (base / "settings.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "PostToolUse": [
                            {
                                "matcher": "Edit|Write",
                                "hooks": [
                                    {"command": f"python {self.SC}/{name}"}
                                    for name in registered
                                ],
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        return base

    def test_shipped_count_comes_from_hooks_json(self):
        """Every inner hook across every event type counts once."""
        from superclaude.cli.install_paths import _get_package_root

        shipped = _count_hooks(_get_package_root() / "hooks" / "hooks.json")
        assert shipped >= 10, f"expected the full shipped hook set, got {shipped}"

    def test_registered_count_ignores_user_hooks(self, tmp_path):
        """A user's own hook in the same array is neither registered nor
        obsolete — it is not superclaude's."""
        base = self._install(tmp_path, ["prettier_hook.py", "loop_guard.py"])
        settings = json.loads((base / "settings.json").read_text(encoding="utf-8"))
        settings["hooks"]["PostToolUse"].append(
            {"matcher": "Edit", "hooks": [{"command": "npm run lint"}]}
        )
        (base / "settings.json").write_text(json.dumps(settings), encoding="utf-8")

        row = list_all_components(base_path=base, scope="user")["hooks_registered"]
        assert row["installed"] == 2
        assert row["obsolete"] == 0

    def test_frozen_install_shows_a_shortfall(self, tmp_path):
        """The row is the signal: fewer registered than shipped."""
        base = self._install(tmp_path, ["prettier_hook.py"])
        row = list_all_components(base_path=base, scope="user")["hooks_registered"]

        assert row["installed"] == 1
        assert row["available"] > row["installed"], (
            "a frozen install must not read as complete"
        )

    def test_local_scope_reads_settings_local(self, tmp_path):
        base = self._install(tmp_path, ["prettier_hook.py"])
        (base / "settings.local.json").write_text(
            (base / "settings.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        (base / "settings.json").unlink()

        row = list_all_components(base_path=base, scope="local")["hooks_registered"]
        assert row["installed"] == 1
        assert row["target_path"].endswith("settings.local.json")


class TestAgentMemoryDirectory:
    """Every agent declares a memory store; nothing created the directory.

    Per .claude/rules/agent-authoring.md a local install rewrites agents to
    `memory: local`, whose files belong at `.claude/agent-memory-local/<agent>/`.
    That path did not exist in the one real local install on record, and nothing
    in the CLI made it — 23 agents each pointing at a store that was not there
    (A11-b).
    """

    def test_each_scope_gets_its_own_root(self, tmp_path):
        base = tmp_path / ".claude"
        assert ensure_agent_memory_dir(base, "user").name == "agent-memory"
        assert ensure_agent_memory_dir(base, "project").name == "agent-memory"
        assert ensure_agent_memory_dir(base, "local").name == "agent-memory-local"

    def test_directory_is_created(self, tmp_path):
        base = tmp_path / ".claude"
        created = ensure_agent_memory_dir(base, "local")

        assert created is not None and created.is_dir()

    def test_unknown_scope_creates_nothing(self, tmp_path):
        """`target` scope has no documented memory location — do not guess one."""
        base = tmp_path / ".claude"
        assert ensure_agent_memory_dir(base, "target") is None
        assert not (base / "agent-memory").exists()
        assert not (base / "agent-memory-local").exists()

    def test_install_makes_it(self, tmp_path):
        """End to end: a local install leaves the store its agents point at."""
        base = tmp_path / ".claude"
        success, message = install_all(base_path=base, force=True, scope="local")

        assert success, message
        assert (base / "agent-memory-local").is_dir()


def test_install_leaves_independent_reviewers_without_memory(tmp_path):
    """self-review and verifier ship no `memory:` line and install adds none,
    so they write no memory folder into the user's repo (goal-chain 06e run 28);
    the other agents still get the scope's value."""
    base = tmp_path / ".claude"
    assert install_all(base_path=base, force=True, scope="user")[0]

    for name in ("self-review", "verifier"):
        text = (base / "agents" / f"{name}.md").read_text(encoding="utf-8")
        assert "\nmemory:" not in text, name
    assert "\nmemory: user\n" in (base / "agents" / "deep-researcher.md").read_text(
        encoding="utf-8"
    )


class TestAgentMemoryScopeConflict:
    """Project and local scope share `./.claude/agents`; installing one over the
    other moved every agent's memory store with no word about it."""

    @staticmethod
    def _memory_agent(base):
        """An installed agent with a `memory:` line, in a fixed order. The
        independent reviewers carry none, and glob order differs by platform."""
        return next(
            f
            for f in sorted((base / "agents").glob("*.md"))
            if "\nmemory:" in f.read_text(encoding="utf-8")
        )

    @staticmethod
    def _memory_values(base):
        return {
            line
            for f in (base / "agents").glob("*.md")
            for line in f.read_text(encoding="utf-8").splitlines()
            if line.startswith("memory:")
        }

    def test_another_scope_is_refused_and_nothing_changes(self, tmp_path):
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="local")[0]

        success, message = install_all(base_path=base, force=True, scope="project")

        assert not success
        assert "memory: local" in message and "--scope local" in message
        assert self._memory_values(base) == {"memory: local"}

    def test_the_same_scope_reinstalls(self, tmp_path):
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="local")[0]

        success, message = install_all(base_path=base, force=True, scope="local")

        assert success, message

    def test_a_legacy_untracked_project_value_upgrades(self, tmp_path):
        """Installs before the scope rewrite (v4.20.1) carry `memory: project`."""
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="project")[0]

        success, message = install_all(base_path=base, force=True, scope="local")

        assert success, message
        assert self._memory_values(base) == {"memory: local"}

    def test_a_tracked_project_install_is_refused(self, tmp_path):
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="project")[0]
        subprocess.run(
            ["git", "-C", str(tmp_path), "add", ".claude/agents"], check=True
        )

        success, message = install_all(base_path=base, force=True, scope="local")

        assert not success
        assert "memory: project" in message and "--scope project" in message
        # Uninstalling a team's committed install deletes its tracked files.
        assert "uninstall" not in message, message
        assert self._memory_values(base) == {"memory: project"}

    def test_a_tracked_legacy_user_install_upgrades(self, tmp_path):
        """A dotfiles repo tracking ~/.claude is no team install."""
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="project")[0]
        subprocess.run(
            ["git", "-C", str(tmp_path), "add", ".claude/agents"], check=True
        )

        success, message = install_all(base_path=base, force=True, scope="user")

        assert success, message
        assert self._memory_values(base) == {"memory: user"}

    def test_mixed_scopes_name_only_this_base(self, tmp_path):
        """`memory: user` outside ~/.claude is no user install: advice naming
        `--scope user` would act on ~/.claude (C-06, owner ruling b)."""
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="local")[0]
        agent = self._memory_agent(base)
        agent.write_text(
            agent.read_text(encoding="utf-8").replace("memory: local", "memory: user"),
            encoding="utf-8",
        )

        success, message = install_all(base_path=base, force=True, scope="project")

        assert not success
        assert "memory: local, memory: user" in message, message
        assert "'superclaude uninstall --scope local'" in message, message
        assert "--scope user" not in message, message

    def test_a_value_naming_no_scope_is_ignored(self, tmp_path):
        """A hand-edited value names no store; advising `--scope none` is invalid."""
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="local")[0]
        agent = self._memory_agent(base)
        agent.write_text(
            agent.read_text(encoding="utf-8").replace("memory: local", "memory: none"),
            encoding="utf-8",
        )

        success, message = install_all(base_path=base, force=True, scope="local")

        assert success, message
        assert "--scope none" not in message, message

    @pytest.mark.parametrize("value", ['"user"', "'user'", "user  # personal"])
    def test_a_quoted_or_commented_scope_still_counts(self, tmp_path, value):
        """YAML reads these as `user`, so Claude Code keeps memory in user scope.

        A non-force install would keep the value, so it refuses; `update` for
        this scope is the advice (C-06)."""
        base = tmp_path / ".claude"
        assert install_all(base_path=base, force=True, scope="local")[0]
        agent = self._memory_agent(base)
        agent.write_text(
            agent.read_text(encoding="utf-8").replace(
                "memory: local", f"memory: {value}"
            ),
            encoding="utf-8",
        )

        success, message = install_all(base_path=base, force=False, scope="local")

        assert not success
        assert "memory: user" in message, message
        assert "'superclaude update --scope local'" in message, message


class TestFrameworkArtifactsAlwaysUpdate:
    """hooks.json is a build output, so an upgrade must refresh it.

    The scripts a hook runs ship inside the package now — every command is
    `superclaude hook <name>` — so the version skew that motivated this class
    (a release registering `insight_writer request-from-hook` against an
    installed script copy that did not implement it: argparse exit 2, the
    blocking code on `Stop`, on every turn) cannot recur: the script and the
    registration come from the same install. What is still on disk per
    install, hooks.json, is superclaude-owned output, not user-editable content,
    so `--force` keeps its meaning for settings, commands, agents and core only.
    """

    def test_no_script_copies_are_installed(self, tmp_path):
        base = tmp_path / ".claude"
        _installed, failed, messages = install_hooks(
            base_path=base, force=True, scope="user"
        )

        assert failed == 0, messages
        assert not (base / "superclaude" / "scripts").exists()

    def test_legacy_script_copies_are_left_in_place_and_named(self, tmp_path):
        """A previous release's copies are NOT deleted on upgrade.

        A session on an older Claude Code, or a registration a non-force
        install left in legacy form, still runs these files; python's "can't
        open file" is exit 2, the blocking code, and deleting them under such a
        session blocks every tool call until restart. The install says what
        they are and when to remove them.
        """
        base = tmp_path / ".claude"
        legacy = base / "superclaude" / "scripts"
        legacy.mkdir(parents=True)
        (legacy / "loop_guard.py").write_text("# previous release\n", encoding="utf-8")

        _installed, failed, messages = install_hooks(
            base_path=base, force=True, scope="user"
        )

        assert failed == 0, messages
        assert (legacy / "loop_guard.py").exists()
        notice = [m for m in messages if str(legacy) in m]
        assert notice and "restart" in notice[0].lower(), messages

    def test_stale_hooks_json_is_replaced_without_force(self, tmp_path):
        base = tmp_path / ".claude"
        hooks_target = base / "hooks"
        hooks_target.mkdir(parents=True)
        stale = hooks_target / "hooks.json"
        stale.write_text('{"hooks": {}}\n', encoding="utf-8")

        _installed, failed, messages = install_hooks(
            base_path=base, force=False, scope="user"
        )

        assert failed == 0, messages
        assert "Stop" in stale.read_text(encoding="utf-8"), (
            "the on-disk hooks.json still describes a previous release"
        )

    def test_every_registered_command_is_supported_by_its_script(self):
        """The invariant that would have caught the version skew at authoring time.

        Each `command` in hooks.json is `superclaude hook <name> [subcommand]`.
        The name has to be in the dispatcher's registry, arguments may only go
        to a hook that forwards them, and a subcommand has to be one the shipped
        script's own parser accepts.
        """
        from superclaude.cli.hook_dispatch import HOOKS

        config = json.loads(
            (_PACKAGE_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )

        unsupported = []
        for event, entries in config.get("hooks", {}).items():
            for entry in entries:
                for hook in entry.get("hooks", []):
                    command = hook.get("command", "")
                    match = re.fullmatch(
                        r"superclaude hook ([A-Za-z0-9_]+)(.*)", command
                    )
                    assert match, f"{event}: cannot parse command {command!r}"

                    name = match.group(1)
                    if name not in HOOKS:
                        unsupported.append(f"{event}: {name} is not a registered hook")
                        continue
                    _module, forwards_argv = HOOKS[name]
                    tokens = match.group(2).split()
                    if tokens and not forwards_argv:
                        unsupported.append(
                            f"{event}: {name} takes no arguments but is given {tokens}"
                        )
                        continue

                    source = (_PACKAGE_ROOT / "scripts" / f"{name}.py").read_text(
                        encoding="utf-8"
                    )
                    for token in tokens:
                        if token.startswith("-"):
                            continue
                        if f'"{token}"' not in source and f"'{token}'" not in source:
                            unsupported.append(
                                f"{event}: {name} does not accept {token!r}"
                            )

        assert not unsupported, "\n".join(unsupported)


class TestHookRegistrationIsCheckedByIdentity:
    """`N/N ✅` has to mean the shipped hooks are the registered hooks.

    The row compared two integers. Fourteen obsolete superclaude hooks and
    fourteen shipped ones read as `14/14 ✅`, certifying an install whose
    settings pointed at scripts this release no longer has — the exact state a
    `--force` install could not clear.
    """

    SC = "~/.claude/superclaude/scripts"

    def _base(self, tmp_path, hooks: dict):
        base = tmp_path / ".claude"
        (base / "hooks").mkdir(parents=True)
        (base / "hooks" / "hooks.json").write_text("{}", encoding="utf-8")
        (base / "settings.json").write_text(
            json.dumps({"hooks": hooks}), encoding="utf-8"
        )
        return base

    def test_obsolete_hooks_do_not_read_as_installed(self, tmp_path):
        from superclaude.cli.install_paths import _get_package_root

        shipped = _count_hooks(_get_package_root() / "hooks" / "hooks.json")
        base = self._base(
            tmp_path,
            {
                "PostToolUse": [
                    {
                        "matcher": "Edit",
                        "hooks": [
                            {"command": f"python {self.SC}/retired_{i}.py"}
                            for i in range(shipped)
                        ],
                    }
                ]
            },
        )

        row = list_all_components(base_path=base, scope="user")["hooks_registered"]

        assert row["available"] == shipped
        assert row["installed"] == 0, "obsolete registrations counted as installed"
        assert row["obsolete"] == shipped
        assert row["missing"] == shipped

    def test_a_matching_registration_counts(self, tmp_path):
        base = self._base(
            tmp_path,
            {
                "PostToolUse": [
                    {
                        "matcher": "Edit|Write",
                        "hooks": [{"command": f"python {self.SC}/prettier_hook.py"}],
                    }
                ]
            },
        )

        row = list_all_components(base_path=base, scope="user")["hooks_registered"]

        assert row["installed"] == 1
        assert row["obsolete"] == 0

    def test_a_duplicate_registration_is_named(self, tmp_path):
        base = self._base(
            tmp_path,
            {
                "PostToolUse": [
                    {
                        "matcher": "Edit|Write",
                        "hooks": [
                            {"command": f"python {self.SC}/prettier_hook.py"},
                            {"command": f"python {self.SC}/prettier_hook.py"},
                        ],
                    }
                ]
            },
        )

        row = list_all_components(base_path=base, scope="user")["hooks_registered"]

        assert row["installed"] == 1
        assert row["duplicate"] == 1

    def test_dry_run_uninstall_counts_inner_hooks(self, tmp_path):
        """`--dry-run` said "N hooks" while counting entries, so it under-reported."""
        base = self._base(
            tmp_path,
            {
                "PostToolUse": [
                    {
                        "matcher": "Edit",
                        "hooks": [
                            {"command": f"python {self.SC}/prettier_hook.py"},
                            {"command": f"python {self.SC}/loop_guard.py"},
                        ],
                    }
                ]
            },
        )

        _success, message = uninstall_all(base_path=base, scope="user", dry_run=True)

        assert "2 superclaude hooks" in message, message


class TestFailuresReachTheSummary:
    """`0 failed` has to mean nothing failed.

    `ensure_agent_memory_dir` swallowed OSError and returned None, and the caller
    discarded the return value — so agents were rewritten to point at a store
    that could not be created while the install reported success. Three more
    steps printed ❌ or ⚠️ without touching the failure count, which is how
    `overall_success` could be True with a ❌ on screen.
    """

    def test_a_blocked_memory_directory_fails_the_install(self, tmp_path):
        base = tmp_path / ".claude"
        base.mkdir(parents=True)
        # A regular file where the store belongs: mkdir raises FileExistsError.
        (base / "agent-memory-local").write_text("not a directory", encoding="utf-8")

        success, message = install_all(base_path=base, force=True, scope="local")

        assert not success, message
        assert "0 failed" not in message, message

    def test_an_unsupported_scope_is_not_a_failure(self, tmp_path):
        """`target` has no documented store; absence by design is not an error."""
        assert ensure_agent_memory_dir(tmp_path / ".claude", "target") is None

    def test_a_healthy_install_still_reports_success(self, tmp_path):
        success, message = install_all(
            base_path=tmp_path / ".claude", force=True, scope="local"
        )

        assert success, message


class TestListingResolvesTheInstallInEffect:
    """--list/--list-all report on an install, so they walk up to it.

    Following the write path's user-scope default instead printed [0/23] on
    every row inside a project with a local install, while `superclaude doctor`
    called that same install healthy. Writing still follows the shell — only
    reporting walks up.
    """

    def _run(self, args, home, cwd, monkeypatch):
        from click.testing import CliRunner

        from superclaude.cli.main import main

        monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
        monkeypatch.chdir(cwd)
        return CliRunner().invoke(main, args)

    def _make_local_install(self, project: Path) -> None:
        (project / ".claude" / "superclaude").mkdir(parents=True)
        (project / "CLAUDE.local.md").write_text(
            "@.claude/superclaude/CLAUDE_SC.md\n", encoding="utf-8"
        )

    def test_list_all_reports_the_local_install(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        project = home / "project"
        project.mkdir()
        self._make_local_install(project)

        result = self._run(["install", "--list-all"], home, project, monkeypatch)

        assert "(scope: local)" in result.output
        assert str(project / ".claude") in result.output

    def test_list_reports_the_local_install(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        project = home / "project"
        project.mkdir()
        self._make_local_install(project)

        result = self._run(["install", "--list"], home, project, monkeypatch)

        assert "(scope: local)" in result.output

    def test_explicit_scope_still_wins(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        project = home / "project"
        project.mkdir()
        self._make_local_install(project)

        result = self._run(
            ["install", "--list-all", "--scope", "user"], home, project, monkeypatch
        )

        assert "(scope: user)" in result.output

    def test_falls_back_to_user_scope_with_no_install_above(
        self, tmp_path, monkeypatch
    ):
        home = tmp_path / "home"
        home.mkdir()
        elsewhere = home / "elsewhere"
        elsewhere.mkdir()

        result = self._run(["install", "--list-all"], home, elsewhere, monkeypatch)

        assert "(scope: user)" in result.output

    def test_home_install_is_not_reported_as_project(self, tmp_path, monkeypatch):
        """The walk-up skips $HOME, so a user install stays named user scope."""
        home = tmp_path / "home"
        (home / ".claude" / "superclaude").mkdir(parents=True)
        (home / ".claude" / "CLAUDE.md").write_text(
            "@superclaude/CLAUDE_SC.md\n", encoding="utf-8"
        )
        elsewhere = home / "elsewhere"
        elsewhere.mkdir()

        result = self._run(["install", "--list-all"], home, elsewhere, monkeypatch)

        assert "(scope: user)" in result.output


class TestWritePathKeepsTheShellAnchor:
    """Rebinding scope for the listing branches must not reach the install path.

    Both listing branches return, so it cannot today — this pins that, because
    the rebinding sits in the same function as the write path a few lines below.
    """

    def test_plain_install_still_targets_user_scope(self, tmp_path, monkeypatch):
        from click.testing import CliRunner

        from superclaude.cli.main import main

        home = tmp_path / "home"
        home.mkdir()
        project = home / "project"
        (project / ".claude" / "superclaude").mkdir(parents=True)
        (project / "CLAUDE.local.md").write_text(
            "@.claude/superclaude/CLAUDE_SC.md\n", encoding="utf-8"
        )
        monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.chdir(project)

        result = CliRunner().invoke(main, ["install", "--force"])

        assert "(scope: user)" in result.output
        assert (home / ".claude" / "superclaude" / "CLAUDE_SC.md").exists()


def _shipped_text(era: str, rel: str) -> str:
    """``rel`` as ``era``'s installer wrote it (tests/fixtures/legacy_installs).

    A retired agent or skill is superclaude's only when its text is a revision
    superclaude shipped, so a test that expects one removed seeds that text.
    """
    legacy = Path(__file__).resolve().parents[1] / "fixtures" / "legacy_installs"
    files = json.loads((legacy / f"{era}.json").read_text(encoding="utf-8"))["files"]
    blobs = json.loads((legacy / "_blobs.json").read_text(encoding="utf-8"))
    return blobs[files[f"$HOME/.claude/{rel}"]["blob"]]


class TestLegacySkillsArePrunedOnUpgrade:
    """Skills from a pre-removal release must not survive an upgrade.

    The layer was deleted, so there is no source dir to diff an install against.
    Without an explicit prune the directories stay forever: the two
    auto-invocable ones (confidence-check, verbalized-sampling) keep firing with
    no source left to explain them, and a local-scope install no longer
    git-excludes them, so they surface as untracked files in a team repo.
    """

    LEGACY = (
        "confidence-check",
        "finishing-a-development-branch",
        "ship",
        "simplicity-coach",
        "verbalized-sampling",
    )

    def _seed(self, base_path: Path, names) -> None:
        for name in names:
            d = base_path / "skills" / name
            d.mkdir(parents=True, exist_ok=True)
            text = (
                _shipped_text("ec6fa7e2p-user", f"skills/{name}/SKILL.md")
                if name in self.LEGACY
                else "---\nname: x\n---\n"
            )
            (d / "SKILL.md").write_text(text, encoding="utf-8", newline="")

    def test_install_removes_them(self, tmp_path):
        self._seed(tmp_path, self.LEGACY)

        success, _ = install_all(base_path=tmp_path, force=True, scope="project")

        assert success is True
        for name in self.LEGACY:
            assert not (tmp_path / "skills" / name).exists(), (
                f"{name} survived the install — an upgrade leaves it firing forever"
            )

    def test_install_preserves_skills_superclaude_never_shipped(self, tmp_path):
        """.claude/skills is shared; only the exact shipped names may be touched."""
        self._seed(tmp_path, [*self.LEGACY, "someone-elses-skill"])

        install_all(base_path=tmp_path, force=True, scope="project")

        assert (tmp_path / "skills" / "someone-elses-skill" / "SKILL.md").exists()

    def test_install_preserves_a_users_skill_under_a_retired_name(self, tmp_path):
        """The name alone is not superclaude's: only a shipped SKILL.md is."""
        mine = tmp_path / "skills" / "ship" / "SKILL.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("---\nname: ship\n---\nmy release checklist\n", "utf-8")

        install_all(base_path=tmp_path, force=True, scope="project")
        uninstall_all(base_path=tmp_path, dry_run=False)

        assert mine.read_text(encoding="utf-8").endswith("my release checklist\n")

    def test_uninstall_removes_them_too(self, tmp_path):
        self._seed(tmp_path, [*self.LEGACY, "someone-elses-skill"])

        uninstall_all(base_path=tmp_path, dry_run=False)

        for name in self.LEGACY:
            assert not (tmp_path / "skills" / name).exists()
        assert (tmp_path / "skills" / "someone-elses-skill").exists()

    def test_a_clean_install_says_nothing_about_them(self, tmp_path):
        """No legacy dirs present -> no cleanup line in the summary."""
        _success, message = install_all(base_path=tmp_path, force=True, scope="project")

        assert "pre-removal" not in message


def _retired_command_names() -> list:
    """Command names a release shipped and this one does not (the history)."""
    history = Path(__file__).resolve().parents[1] / "fixtures"
    names = json.loads(
        (history / "shipped_names_history.json").read_text(encoding="utf-8")
    )["names"].get("commands", [])
    return sorted(row["name"] for row in names if not row["shipped_now"])


class TestUnshippedFilesArePrunedOnUpgrade:
    """A file a release stopped shipping must not survive an upgrade.

    Installing copies files, so without a prune an upgrade leaves the old ones:
    /sc:spawn kept running its pre-removal body, and MCP_Serena.md outlived the
    Serena removal. In superclaude/ anything the source no longer ships goes. In
    commands/sc only a name a release shipped goes; a file the user made there
    stays, and install names it. In the shared agents/ only a file under a
    RETIRED_AGENT_FILES name holding a text superclaude shipped goes.
    """

    UNSHIPPED = (
        "commands/sc/spawn.md",
        "commands/sc/prompt.md",
        "commands/sc/workflow.md",
        "superclaude/core/CORE.md",
        "superclaude/core/rules/RULES_OLD.md",
        "superclaude/modes/MODE_UNIFIED.md",
        "superclaude/mcp/MCP_Serena.md",
        "superclaude/templates/old-scaffold/x.md",
        "agents/deep-research.md",
    )
    KEPT = (
        "agents/my-own-agent.md",
        "commands/sc/notes.txt",
        "commands/sc/mine.md",
        "superclaude/scripts/legacy_hook.py",
    )

    def _seed(self, base_path: Path, paths) -> None:
        for rel in paths:
            f = base_path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            text = (
                _shipped_text("19091b37-user", rel)
                if rel == "agents/deep-research.md"
                else "old body"
            )
            f.write_text(text, encoding="utf-8", newline="")

    @pytest.mark.parametrize("force", [True, False])
    def test_install_removes_them(self, tmp_path, force):
        self._seed(tmp_path, self.UNSHIPPED)

        success, message = install_all(base_path=tmp_path, force=force, scope="project")

        assert success is True
        for rel in self.UNSHIPPED:
            assert not (tmp_path / rel).exists(), f"{rel} survived the upgrade"
        assert not (tmp_path / "superclaude/templates/old-scaffold").exists()
        assert (tmp_path / "commands/sc/roadmap.md").exists()
        assert (tmp_path / "superclaude/core/rules/RULES_DOCS.md").exists()
        assert (tmp_path / "skills/sc-prompt/SKILL.md").exists()
        assert "no longer ships" in message

    def test_install_removes_command_shipped_before_but_not_now(self, tmp_path):
        """Every name in the shipped-names history that this release does not
        ship is superclaude's, so install removes it whatever it holds."""
        names = _retired_command_names()
        assert "spawn.md" in names
        sc_dir = tmp_path / "commands" / "sc"
        sc_dir.mkdir(parents=True)
        for name in names:
            (sc_dir / name).write_text("old body", encoding="utf-8")

        success, message = install_all(base_path=tmp_path, force=False, scope="project")

        assert success is True, message
        assert [n for n in names if (sc_dir / n).exists()] == []
        assert "no longer ships" in message
        assert "not shipped by SuperClaude" not in message

    @pytest.mark.parametrize("force", [True, False])
    def test_install_keeps_user_file_never_shipped_in_commands_sc(
        self, tmp_path, force
    ):
        """A .md no release shipped is the user's; install keeps it and says so."""
        mine = tmp_path / "commands" / "sc" / "mine.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("my command\n", encoding="utf-8")

        success, message = install_all(base_path=tmp_path, force=force, scope="project")

        assert success is True, message
        assert mine.read_text(encoding="utf-8") == "my command\n"
        assert "not shipped by SuperClaude" in message
        assert str(mine) in message
        assert "no longer ships" not in message

    def test_install_keeps_what_superclaude_does_not_own(self, tmp_path):
        """Other agents, the user's own commands, non-.md files and the legacy
        hook script copies stay."""
        self._seed(tmp_path, [*self.UNSHIPPED, *self.KEPT])

        install_all(base_path=tmp_path, force=True, scope="project")

        for rel in self.KEPT:
            assert (tmp_path / rel).exists(), f"{rel} was not superclaude's to remove"

    def test_uninstall_removes_retired_agents(self, tmp_path):
        """Uninstall removes only shipped agent names; a retired one needs the list."""
        self._seed(tmp_path, ["agents/deep-research.md", "agents/my-own-agent.md"])

        uninstall_all(base_path=tmp_path, dry_run=False)

        assert not (tmp_path / "agents/deep-research.md").exists()
        assert (tmp_path / "agents/my-own-agent.md").exists()

    def test_a_users_agent_under_a_retired_name_stays(self, tmp_path):
        """V-1: `pm-agent.md` is a common name; the user's own is not ours."""
        mine = tmp_path / "agents" / "pm-agent.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("---\nname: pm-agent\n---\nmine\n", encoding="utf-8")

        install_all(base_path=tmp_path, force=True, scope="project")
        uninstall_all(base_path=tmp_path, dry_run=False)

        assert mine.read_text(encoding="utf-8").endswith("mine\n")

    def test_a_clean_install_says_nothing_about_them(self, tmp_path):
        _success, message = install_all(base_path=tmp_path, force=True, scope="project")

        assert "no longer ships" not in message
        assert "not shipped by SuperClaude" not in message

    def test_update_removes_them_and_keeps_the_users_command(
        self, tmp_path, monkeypatch
    ):
        """`superclaude update` is the upgrade command: it prunes what a release
        shipped and keeps the user's own commands/sc file."""
        from click.testing import CliRunner

        from superclaude.cli.main import main

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
        monkeypatch.chdir(tmp_path)
        base = tmp_path / ".claude"
        self._seed(base, [*self.UNSHIPPED, *self.KEPT])

        result = CliRunner().invoke(main, ["update", "--scope", "project"])

        assert result.exit_code == 0, result.output
        for rel in self.UNSHIPPED:
            assert not (base / rel).exists(), f"{rel} survived the update"
        for rel in self.KEPT:
            assert (base / rel).exists(), f"{rel} was not superclaude's to remove"
        assert "no longer ships" in result.output
        assert "not shipped by SuperClaude" in result.output
        assert "mine.md" in result.output


class TestUninstallKeepsTheUsersCommands:
    """Uninstall removes from commands/sc only what a release shipped there.

    Install and verify-drift call a .md no release shipped the user's, so
    uninstall keeps it too, names it, and removes the directory only once empty.
    """

    def _install_with(self, tmp_path, extra=()):
        install_all(base_path=tmp_path, force=True, scope="project")
        sc_dir = tmp_path / "commands" / "sc"
        for name in extra:
            (sc_dir / name).write_text("mine\n", encoding="utf-8")
        return sc_dir

    def test_user_file_survives_and_is_named(self, tmp_path):
        sc_dir = self._install_with(tmp_path, ["mine.md", "notes.txt"])
        retired = _retired_command_names()
        for name in retired:
            (sc_dir / name).write_text("old body", encoding="utf-8")

        success, message = uninstall_all(base_path=tmp_path, scope="project")

        assert success is True, message
        assert sorted(p.name for p in sc_dir.iterdir()) == ["mine.md", "notes.txt"]
        assert (sc_dir / "mine.md").read_text(encoding="utf-8") == "mine\n"
        assert "not shipped by SuperClaude" in message
        assert str(sc_dir / "mine.md") in message
        assert str(sc_dir / "notes.txt") in message

    def test_kept_folder_is_marked_as_a_folder(self, tmp_path):
        sc_dir = self._install_with(tmp_path, ["mine.md"])
        (sc_dir / "sub").mkdir()

        success, message = uninstall_all(base_path=tmp_path, scope="project")

        assert success is True, message
        assert "Kept 2 file(s) or folder(s)" in message
        lines = message.splitlines()
        assert f"   {sc_dir / 'sub'}/" in lines
        assert f"   {sc_dir / 'mine.md'}" in lines

    def test_shipped_and_retired_files_go_and_the_empty_dir_with_them(self, tmp_path):
        sc_dir = self._install_with(tmp_path, _retired_command_names())

        success, message = uninstall_all(base_path=tmp_path, scope="project")

        assert success is True, message
        assert not sc_dir.exists()
        assert not (tmp_path / "commands").exists()
        assert "not shipped by SuperClaude" not in message

    def test_dry_run_names_kept_files_and_changes_nothing(self, tmp_path):
        sc_dir = self._install_with(tmp_path, ["mine.md"])
        before = sorted(p.name for p in sc_dir.iterdir())

        _ok, message = uninstall_all(base_path=tmp_path, scope="project", dry_run=True)

        assert sorted(p.name for p in sc_dir.iterdir()) == before
        assert "[DRY-RUN] Would keep" in message
        assert "not shipped by SuperClaude" in message
        assert str(sc_dir / "mine.md") in message


class TestUninstallCountsOnlyWhatItRemoved:
    """A step that finds nothing of superclaude's is skipped, as in a dry run."""

    @pytest.fixture
    def base(self, tmp_path, isolated_git_config):
        return init_git_repo(tmp_path / "repo") / ".claude"

    @pytest.mark.parametrize("scope", ["user", "project", "local"])
    def test_a_repeated_uninstall_removes_nothing(self, base, scope):
        assert install_all(base_path=base, force=True, scope=scope)[0]
        success, first = uninstall_all(base_path=base, scope=scope)
        assert success, first
        assert "Restart Claude Code" in first

        success, again = uninstall_all(base_path=base, scope=scope)

        assert success, again
        assert "Summary: 0 removed" in again, again
        assert "✅" not in again, again
        assert "Restart Claude Code" not in again

    @pytest.mark.parametrize("scope", ["user", "project", "local"])
    def test_a_dry_run_announces_the_count_the_run_reports(self, base, scope):
        assert install_all(base_path=base, force=True, scope=scope)[0]
        _ok, preview = uninstall_all(base_path=base, scope=scope, dry_run=True)
        _ok, real = uninstall_all(base_path=base, scope=scope)

        def count(text):
            return re.search(r"Summary.*?: (\d+) ", text).group(1)

        assert count(preview) == count(real), f"{preview}\n{real}"

    @pytest.mark.parametrize("scope", ["user", "project", "local"])
    def test_the_users_own_files_do_not_count(self, base, scope):
        assert install_all(base_path=base, force=True, scope=scope)[0]
        claude_md = base / "CLAUDE.md"
        settings = base / "settings.json"
        if scope == "local":
            claude_md = base.parent / "CLAUDE.local.md"
            settings = base / "settings.local.json"
        claude_md.write_text(
            claude_md.read_text(encoding="utf-8") + "\nMy own rule.\n",
            encoding="utf-8",
        )
        data = json.loads(settings.read_text(encoding="utf-8"))
        mine = {"hooks": [{"type": "command", "command": "my-tool"}]}
        data["hooks"].setdefault("Stop", []).append(mine)
        settings.write_text(json.dumps(data), encoding="utf-8")
        assert uninstall_all(base_path=base, scope=scope)[0]
        kept = (claude_md.read_bytes(), settings.read_bytes())

        _ok, preview = uninstall_all(base_path=base, scope=scope, dry_run=True)
        success, again = uninstall_all(base_path=base, scope=scope)

        assert success, again
        assert "Would remove" not in preview, preview
        assert "Summary: 0 removed" in again, again
        assert "✅" not in again, again
        assert (claude_md.read_bytes(), settings.read_bytes()) == kept
        assert b"My own rule." in kept[0]
        assert b"my-tool" in kept[1]

    @pytest.mark.parametrize("state", ["encoding", "read-only", "unterminated"])
    def test_a_legacy_gitignore_block_that_stays_is_not_counted(self, base, state):
        gitignore = base.parent / ".gitignore"
        block = b"# >>> superclaude >>>\n.claude/commands/sc/\n"
        if state != "unterminated":
            block += b"# <<< superclaude <<<\n"
        gitignore.write_bytes((b"caf\xe9/\n" if state == "encoding" else b"") + block)
        if state == "read-only":
            gitignore.chmod(0o444)
            if os.access(gitignore, os.W_OK):
                pytest.skip("running as root")
        before = gitignore.read_bytes()

        _ok, preview = uninstall_all(base_path=base, scope="local", dry_run=True)
        success, message = uninstall_all(base_path=base, scope="local")

        assert success, message
        assert "Would remove SC block" not in preview, preview
        assert "Summary: 0 removed" in message, message
        assert "✅" not in message, message
        if state != "unterminated":
            assert "remove its superclaude block by hand" in message
            assert "remove its superclaude block by hand" in preview
        assert gitignore.read_bytes() == before

    def test_a_block_left_beside_a_removed_one_is_skipped(self, base):
        assert install_all(base_path=base, force=True, scope="local")[0]
        block = "# >>> superclaude >>>\n.claude/commands/sc/\n# <<< superclaude <<<\n"
        (base.parent / ".gitignore").write_bytes(b"caf\xe9/\n" + block.encode())

        _ok, preview = uninstall_all(base_path=base, scope="local", dry_run=True)
        success, message = uninstall_all(base_path=base, scope="local")

        assert success, message
        for text in (preview, message):
            by_hand = [line for line in text.splitlines() if "by hand" in line]
            assert len(by_hand) == 1 and by_hand[0].startswith("⚠️"), text

        def counts(text):
            return re.search(r"Summary.*?: (\d+) .*?, (\d+) ", text).groups()

        # The .gitignore block, the retired skills and the MCP servers.
        assert counts(message)[1] == "3", message
        assert counts(preview) == counts(message)

    def test_a_block_that_could_not_be_rewritten_is_a_failure(self, base, monkeypatch):
        import superclaude.cli.install_git_exclude as module

        block = "# >>> superclaude >>>\n.claude/commands/sc/\n# <<< superclaude <<<\n"
        (base.parent / ".gitignore").write_text("mine/\n" + block, encoding="utf-8")

        def refuse(*_args):
            raise PermissionError("no")

        monkeypatch.setattr(module, "_write_lines", refuse)
        success, message = uninstall_all(base_path=base, scope="local")

        assert not success, message
        assert "0 removed" in message and "1 failed" in message, message


class TestHookCommandsCarryNoMachineBytes:
    """The registration is the same bytes on every machine, at every scope.

    Releases before the console entry baked two machine-specific halves into
    each command: the installer's interpreter and the directory holding a copy
    of the script. Project scope's committed settings.json was therefore
    rewritten by every teammate's install, and a linked git worktree — where
    Claude Code reads settings from the MAIN worktree but expands
    ``$CLAUDE_PROJECT_DIR`` to the linked one — broke every hook that named a
    directory through that variable. `superclaude hook <name>` names neither.
    """

    @staticmethod
    def _hook_commands(base, scope):
        """Commands as Claude Code will read them: from the settings file.

        Deliberately NOT ``.claude/hooks/hooks.json``. Both are written from the
        same content today, but the settings file is the one CC actually loads;
        asserting on the intermediate artifact would keep this test green
        through a regression in the merge path.
        """
        from superclaude.utils import settings_filename

        config = json.loads(
            (base / settings_filename(scope)).read_text(encoding="utf-8")
        )
        return [
            hook["command"]
            for event in config["hooks"].values()
            for group in event
            for hook in group["hooks"]
            if "superclaude" in hook.get("command", "")
        ]

    @pytest.mark.parametrize("scope", ["user", "project", "local"])
    def test_every_command_is_the_bare_console_entry(self, tmp_path, scope):
        base = tmp_path / ".claude"
        _installed, failed, messages = install_hooks(
            base_path=base, force=True, scope=scope
        )

        assert failed == 0, messages
        commands = self._hook_commands(base, scope)
        assert commands
        for command in commands:
            assert command.startswith("superclaude hook "), command
            assert str(tmp_path) not in command, "install directory baked in"
            assert sys.executable not in command, "interpreter baked in"
            assert "$CLAUDE_PROJECT_DIR" not in command, "worktree-fragile anchor"
            assert ".py" not in command, "script path baked in"

    def test_two_machines_write_byte_identical_settings(self, tmp_path, monkeypatch):
        """Project scope's whole promise: two developers, two interpreters, two
        checkout paths, one committed settings.json with no diff between them."""
        written = []
        for machine, interpreter in (
            ("alice", "/opt/homebrew/bin/python3.13"),
            ("bob", "C:/Users/bob/AppData/Local/Programs/Python/python.exe"),
        ):
            base = tmp_path / machine / "checkout" / ".claude"
            monkeypatch.setattr(sys, "executable", interpreter)
            _installed, failed, messages = install_hooks(
                base_path=base, force=True, scope="project"
            )
            assert failed == 0, messages
            written.append(
                (
                    (base / "settings.json").read_bytes(),
                    (base / "hooks" / "hooks.json").read_bytes(),
                )
            )

        assert written[0] == written[1]

    def test_the_installed_hooks_json_is_the_shipped_one_verbatim(self, tmp_path):
        from superclaude.cli.install_paths import _get_package_root

        base = tmp_path / ".claude"
        install_hooks(base_path=base, force=True, scope="project")

        shipped = (_get_package_root() / "hooks" / "hooks.json").read_bytes()
        assert (base / "hooks" / "hooks.json").read_bytes() == shipped


def _legacy_registration(base: Path, names: list[str], interpreter: str) -> None:
    """A settings.json the previous release would have written: resolved
    interpreter plus a script copy under <base>/superclaude/scripts/."""
    scripts = base / "superclaude" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    entries = []
    for name in names:
        (scripts / f"{name}.py").write_text("# previous release\n", encoding="utf-8")
        entries.append(
            {
                "matcher": "Bash",
                "hooks": [
                    {
                        "_comment": f"[superclaude] {name}",
                        "type": "command",
                        "command": f"{interpreter} {scripts}/{name}.py",
                        "timeout": 5,
                    }
                ],
            }
        )
    (base / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": entries}}), encoding="utf-8"
    )


def _sc_commands(base: Path, scope: str) -> list[str]:
    from superclaude.utils import settings_filename

    config = json.loads((base / settings_filename(scope)).read_text(encoding="utf-8"))
    return [
        hook["command"]
        for event in config["hooks"].values()
        for group in event
        for hook in group["hooks"]
    ]


class TestUpgradeFromALegacyRegistration:
    """The default (non-force) install over a previous release's registration.

    That release's commands named the installing machine's interpreter and
    checkout. Project scope now commits the file, so leaving those commands
    in place on the default upgrade exposed them for commit — while the
    legacy-scripts notice told the user to delete the directory those very
    commands still ran.
    """

    def test_non_force_rewrites_every_legacy_command(self, tmp_path):
        base = tmp_path / ".claude"
        _legacy_registration(
            base, ["destructive_guard", "loop_guard"], "/opt/py/bin/python3"
        )

        _i, failed, messages = install_hooks(base_path=base, force=False, scope="user")

        assert failed == 0, messages
        commands = _sc_commands(base, "user")
        assert commands and all(c.startswith("superclaude hook ") for c in commands), (
            commands
        )
        assert any("2 legacy command(s) rewritten" in m for m in messages), messages

    def test_notice_says_remove_after_restart_once_nothing_runs_the_copies(
        self, tmp_path
    ):
        base = tmp_path / ".claude"
        _legacy_registration(base, ["loop_guard"], "/opt/py/bin/python3")

        _i, _f, messages = install_hooks(base_path=base, force=False, scope="user")

        notice = [m for m in messages if m.startswith("ℹ️")]
        assert len(notice) == 1, messages
        assert "remove it after restarting" in notice[0]
        assert "do not remove" not in notice[0]

    def test_notice_forbids_removal_while_a_registration_still_runs_the_copies(
        self, tmp_path
    ):
        """A hook this release no longer ships stays in its legacy form on a
        non-force install, so the copies it runs must stay too."""
        base = tmp_path / ".claude"
        _legacy_registration(base, ["retired_thing"], "/opt/py/bin/python3")

        _i, _f, messages = install_hooks(base_path=base, force=False, scope="user")

        notice = [m for m in messages if m.startswith("ℹ️")]
        assert len(notice) == 1, messages
        assert "do not remove" in notice[0]
        # The refresh install and doctor name too; `install --force` would
        # also create an install.
        assert "'superclaude update --scope user'" in notice[0]
        assert (base / "superclaude" / "scripts" / "retired_thing.py").exists()


class TestConsoleScriptWarning:
    """The installer's only signal for the PATH blocker the request named.

    It reads the probe rather than a bare `shutil.which`: under `uv run` — every
    `make sync-*` target — which() found the venv shim the user's shell never
    sees, so the warning could not fire from the documented install path.
    """

    @staticmethod
    def _messages(monkeypatch, tmp_path, probe: dict) -> list[str]:
        from superclaude.cli import install_components

        monkeypatch.setattr(install_components, "probe_console_script", lambda: probe)
        _i, _f, messages = install_components.install_hooks(
            base_path=tmp_path / ".claude", force=True, scope="user"
        )
        return [m for m in messages if m.startswith("⚠️")]

    def test_missing_script_names_path_and_the_exit_code(self, tmp_path, monkeypatch):
        warnings = self._messages(
            monkeypatch,
            tmp_path,
            {"path": None, "excluded": None, "has_hook": None, "version": None},
        )

        assert len(warnings) == 1, warnings
        assert "PATH" in warnings[0] and "127" in warnings[0]

    def test_an_excluded_own_bin_is_named(self, tmp_path, monkeypatch):
        warnings = self._messages(
            monkeypatch,
            tmp_path,
            {
                "path": None,
                "excluded": "/repo/.venv/bin",
                "has_hook": None,
                "version": None,
            },
        )

        assert "/repo/.venv/bin" in warnings[0]

    def test_a_script_without_the_hook_subcommand_is_reported(
        self, tmp_path, monkeypatch
    ):
        warnings = self._messages(
            monkeypatch,
            tmp_path,
            {
                "path": "/usr/local/bin/superclaude",
                "excluded": None,
                "has_hook": False,
                "version": "4.8.0",
            },
        )

        assert len(warnings) == 1, warnings
        assert "no `hook` subcommand" in warnings[0] and "4.8.0" in warnings[0]

    def test_a_different_version_on_path_is_reported(self, tmp_path, monkeypatch):
        warnings = self._messages(
            monkeypatch,
            tmp_path,
            {
                "path": "/usr/local/bin/superclaude",
                "excluded": None,
                "has_hook": True,
                "version": "0.0.1",
            },
        )

        assert len(warnings) == 1, warnings
        assert "0.0.1" in warnings[0]

    def test_a_matching_script_warns_about_nothing(self, tmp_path, monkeypatch):
        from superclaude import __version__

        warnings = self._messages(
            monkeypatch,
            tmp_path,
            {
                "path": "/usr/local/bin/superclaude",
                "excluded": None,
                "has_hook": True,
                "version": __version__,
            },
        )

        assert warnings == []


class TestRegistrationFilesAreWrittenWithLF:
    """Project scope commits settings.json and hooks/hooks.json. Text mode with
    no newline argument writes CRLF on Windows, which would make every Windows
    teammate's install dirty both files. Windows is not available here, so the
    write sites are checked for the argument that pins the newline."""

    def test_settings_json_writer_pins_newline_and_encoding(
        self, tmp_path, monkeypatch
    ):
        from superclaude import utils

        seen = {}
        real_fdopen = os.fdopen

        def recording_fdopen(fd, *args, **kwargs):
            seen.update(kwargs)
            return real_fdopen(fd, *args, **kwargs)

        monkeypatch.setattr(utils.os, "fdopen", recording_fdopen)
        utils.atomic_write_json(tmp_path / "settings.json", {"hooks": {}})

        # "" and "\n" both disable translation: "" writes the text's own line
        # ending, which lets a CRLF settings file stay CRLF (C-21).
        assert seen.get("newline") in ("", "\n"), seen
        assert seen.get("encoding") == "utf-8", seen

    def test_hooks_json_copy_pins_newline_and_encoding(self, tmp_path, monkeypatch):
        from superclaude.cli import install_components

        seen = {}

        def recording_open(path, *args, **kwargs):
            if str(path).endswith("hooks.json") and args and "w" in args[0]:
                seen.update(kwargs)
            return builtins.open(path, *args, **kwargs)

        monkeypatch.setattr(install_components, "open", recording_open, raising=False)
        install_components.install_hooks(
            base_path=tmp_path / ".claude", force=True, scope="user"
        )

        assert seen.get("newline") == "\n", seen
        assert seen.get("encoding") == "utf-8", seen


class TestTeamIgnoreOfTheRegistrationIsReported:
    """Project scope stopped excluding settings.json so the team can commit it,
    but a team-level .gitignore can still hide it — this repository's own
    .gitignore does — and the install used to say nothing."""

    def test_install_all_names_the_rule(self, git_repo):
        (git_repo / ".gitignore").write_text(
            "# team rules\n.claude/settings.json\n", encoding="utf-8"
        )

        _ok, message = install_all(
            base_path=git_repo / ".claude", force=True, scope="project"
        )

        assert ".gitignore:2 ignores .claude/settings.json" in message, message
        assert "hooks/hooks.json" not in [
            line for line in message.splitlines() if "ignores" in line
        ], "hooks.json is not ignored here and must not be reported"

    def test_a_clean_repo_gets_no_ignore_warning(self, git_repo):
        _ok, message = install_all(
            base_path=git_repo / ".claude", force=True, scope="project"
        )

        assert "ignores .claude/" not in message, message


class TestOutputStylesInstallIntoClaudeCodesDirectory:
    """Output styles land where Claude Code reads them and leave the user's own alone.

    `<scope>/output-styles/` is Claude Code's directory, shared with styles the
    user wrote by hand. Install must put the shipped file there (not under
    `superclaude/`, which Claude Code never scans), and uninstall must remove
    only the shipped filenames, so a hand-written style survives.
    """

    SHIPPED = "plain-language.md"

    def test_install_copies_the_style_where_claude_code_scans(self, tmp_path):
        success, message = install_all(base_path=tmp_path, force=True, scope="project")

        assert success is True, message
        installed = tmp_path / "output-styles" / self.SHIPPED
        assert installed.is_file()
        assert "Output styles: 1 installed" in message
        source = _PACKAGE_ROOT / "output-styles" / self.SHIPPED
        assert installed.read_bytes() == source.read_bytes(), "copied verbatim"

    def test_listing_counts_it(self, tmp_path):
        install_all(base_path=tmp_path, force=True, scope="project")
        row = list_all_components(base_path=tmp_path, scope="project")["output-styles"]

        assert row["available"] >= 1
        assert row["installed"] == row["available"]

    def test_uninstall_removes_only_the_shipped_style(self, tmp_path):
        install_all(base_path=tmp_path, force=True, scope="project")
        own = tmp_path / "output-styles" / "my-team-voice.md"
        own.write_text("---\nname: Team Voice\n---\nBe terse.\n", encoding="utf-8")

        success, message = uninstall_all(base_path=tmp_path, scope="project")

        assert success is True, message
        assert not (tmp_path / "output-styles" / self.SHIPPED).exists()
        assert own.is_file(), "a hand-written style must survive uninstall"
        assert "SC output-styles file(s)" in message

    @pytest.mark.parametrize("component_dir", ["agents", "output-styles"])
    def test_uninstall_leaves_a_user_readme_alone(self, tmp_path, component_dir):
        """README.md is never shipped, so it is never superclaude's to remove.

        The agents-only uninstall built its removal set from the source glob
        including README.md, so a hand-written `.claude/agents/README.md` was
        deleted on uninstall. The shared helper excludes it for both directories.
        """
        install_all(base_path=tmp_path, force=True, scope="project")
        readme = tmp_path / component_dir / "README.md"
        readme.write_text("# our team's notes\n", encoding="utf-8")

        uninstall_all(base_path=tmp_path, scope="project")

        assert readme.is_file(), f"{component_dir}/README.md was never shipped"

    def test_uninstall_drops_the_directory_once_empty(self, tmp_path):
        install_all(base_path=tmp_path, force=True, scope="project")

        uninstall_all(base_path=tmp_path, scope="project")

        assert not (tmp_path / "output-styles").exists()

    def test_dry_run_names_it_without_removing(self, tmp_path):
        install_all(base_path=tmp_path, force=True, scope="project")

        _ok, message = uninstall_all(base_path=tmp_path, scope="project", dry_run=True)

        assert "Would remove: 1 SC output-styles file(s)" in message
        assert (tmp_path / "output-styles" / self.SHIPPED).is_file()

    def test_verify_drift_covers_it(self, tmp_path):
        from superclaude.cli.verify_drift import verify_drift

        install_all(base_path=tmp_path, force=True, scope="project")
        result = verify_drift(tmp_path, verbose=True)

        assert result["components"]["output-styles"]["files"][self.SHIPPED] == "OK"
