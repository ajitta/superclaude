"""Unit tests for superclaude install_settings module.

Tests hook identification, merge logic, and settings management.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


class TestIsSuperclaudeHook:
    """Tests for is_superclaude_hook identification logic."""

    @pytest.fixture(autouse=True)
    def _import(self):
        from superclaude.utils import is_superclaude_hook

        self.is_sc_hook = is_superclaude_hook

    def test_detects_session_init_command(self):
        """SC hook detected via the legacy resolved scripts path (user scope)."""
        hook = {
            "hooks": [
                {"command": "python ~/.claude/superclaude/scripts/session_init.py"}
            ]
        }
        assert self.is_sc_hook(hook) is True

    def test_detects_prettier_hook_command(self):
        """SC hook detected via the legacy project-scope scripts path."""
        hook = {
            "hooks": [
                {
                    "command": "python $CLAUDE_PROJECT_DIR/.claude/superclaude/scripts/prettier_hook.py"
                }
            ]
        }
        assert self.is_sc_hook(hook) is True

    def test_detects_test_runner_hook_command(self):
        """SC hook detected via the legacy Windows-backslash scripts path."""
        hook = {
            "hooks": [
                {
                    "command": "python C:\\Users\\x\\.claude\\superclaude\\scripts\\test_runner_hook.py"
                }
            ]
        }
        assert self.is_sc_hook(hook) is True

    def test_detects_unresolved_template_command(self):
        """SC hook detected via the legacy unresolved {{SCRIPTS_PATH}} form."""
        hook = {"hooks": [{"command": "python {{SCRIPTS_PATH}}/session_init.py"}]}
        assert self.is_sc_hook(hook) is True

    def test_detects_console_entry_command(self):
        """SC hook detected via `superclaude hook <name>`, the form every
        shipped command takes — no path, no interpreter to match on."""
        hook = {"hooks": [{"command": "superclaude hook session_init"}]}
        assert self.is_sc_hook(hook) is True

    def test_detects_console_entry_command_with_subcommand(self):
        hook = {
            "hooks": [{"command": "superclaude hook insight_writer harvest-from-hook"}]
        }
        assert self.is_sc_hook(hook) is True

    def test_user_hook_with_sc_script_name_not_detected(self):
        """User hook whose command merely contains an SC script name is NOT SC-owned."""
        hook = {"hooks": [{"command": "python ~/dotfiles/session_init.py"}]}
        assert self.is_sc_hook(hook) is False

    def test_user_hook_mentioning_superclaude_not_detected(self):
        """Bare 'superclaude' word (no scripts path, no bracket tag) is NOT SC-owned."""
        hook = {"hooks": [{"command": "superclaude doctor --quiet"}]}
        assert self.is_sc_hook(hook) is False

    def test_detects_superclaude_comment(self):
        """SC hook detected via [superclaude] prefix in _comment field."""
        hook = {"_comment": "[superclaude] session init hook", "hooks": []}
        assert self.is_sc_hook(hook) is True

    def test_plain_experimental_comment_not_detected(self):
        """Plain [experimental] comment without superclaude marker is NOT detected."""
        hook = {
            "_comment": "[experimental] Requires CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1",
            "hooks": [{"command": "echo team-hook"}],
        }
        assert self.is_sc_hook(hook) is False

    def test_user_hook_not_detected(self):
        """User hooks with npm/echo commands are NOT falsely detected."""
        hook = {"hooks": [{"command": "npm run lint"}]}
        assert self.is_sc_hook(hook) is False

    def test_user_hook_with_custom_comment(self):
        """User hooks with custom _comment are NOT falsely detected."""
        hook = {"_comment": "My custom linter hook", "hooks": [{"command": "eslint ."}]}
        assert self.is_sc_hook(hook) is False

    def test_empty_hook_entry(self):
        """Empty hook entry returns False."""
        assert self.is_sc_hook({}) is False

    def test_hook_with_empty_hooks_array(self):
        """Hook with empty hooks array and no markers returns False."""
        assert self.is_sc_hook({"hooks": []}) is False

    def test_detects_serena_recommended_via_comment(self):
        """SC-managed Serena hook detected via [superclaude] _comment prefix."""
        hook = {
            "_comment": "[superclaude] serena-recommended (snapshot 2026-04-27)",
            "hooks": [{"command": "serena-hooks remind --client=claude-code"}],
        }
        assert self.is_sc_hook(hook) is True

    def test_user_authored_serena_hook_not_detected(self):
        """User-authored Serena hook (no marker) treated as user hook, not SC."""
        hook = {
            "matcher": "",
            "hooks": [{"command": "serena-hooks remind --client=claude-code"}],
        }
        assert self.is_sc_hook(hook) is False


class TestMergeHookArrays:
    """Tests for _merge_hook_arrays merge logic."""

    @pytest.fixture(autouse=True)
    def _import(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        self.merge = _merge_hook_arrays

    SC_SCRIPTS = "~/.claude/superclaude/scripts"

    def _sc_hook(self, cmd=None):
        cmd = cmd or f"python {self.SC_SCRIPTS}/session_init.py"
        return {"hooks": [{"command": cmd}]}

    def _user_hook(self, cmd="npm run lint"):
        return {"hooks": [{"command": cmd}]}

    def test_merge_into_empty(self):
        """Merging SC hooks into empty array returns only SC hooks."""
        new = [self._sc_hook()]
        result = self.merge([], new)
        assert len(result) == 1
        assert (
            result[0]["hooks"][0]["command"]
            == f"python {self.SC_SCRIPTS}/session_init.py"
        )

    def test_preserves_user_hooks(self):
        """User hooks preserved alongside new SC hooks."""
        existing = [self._user_hook()]
        new = [self._sc_hook()]
        result = self.merge(existing, new)
        assert len(result) == 2
        commands = [h["hooks"][0]["command"] for h in result]
        assert "npm run lint" in commands
        assert f"python {self.SC_SCRIPTS}/session_init.py" in commands

    def test_adds_unregistered_script_without_force(self):
        """A script this release ships and the install lacks is added, not skipped.

        Superseding the old contract, which returned `existing` untouched the
        moment any superclaude hook was present. That froze an install's hook set
        while its content kept updating, and is how a shipped hook stayed
        unregistered in a real install for weeks.
        """
        v1 = f"python {self.SC_SCRIPTS}/session_init_v1.py"
        v2 = f"python {self.SC_SCRIPTS}/session_init_v2.py"
        existing = [self._user_hook(), self._sc_hook(v1)]
        new = [self._sc_hook(v2)]
        result = self.merge(existing, new, force=False)
        commands = [h["hooks"][0]["command"] for h in result]
        assert commands[: len(existing)] == [
            "npm run lint",
            v1,
        ], "existing entries must survive a non-force merge verbatim"
        assert v2 in commands

    def test_registered_script_is_not_re_added(self):
        """Same script, drifted command: still one registration, not two."""
        settled = f"python {self.SC_SCRIPTS}/session_init.py"
        reshipped = f"/usr/bin/python3 {self.SC_SCRIPTS}/session_init.py --verbose"
        existing = [self._user_hook(), self._sc_hook(settled)]

        result = self.merge(existing, [self._sc_hook(settled)], force=False)
        assert result == existing, "an identical hook was appended again"

        drifted = self.merge(existing, [self._sc_hook(reshipped)], force=False)
        assert drifted == existing, (
            "a path or flag change re-registered a hook that is already installed"
        )

    def test_one_script_shipped_twice_under_a_matcher(self):
        """Two subcommands of one script are two hooks, not one.

        A set-based presence check would see the first registration and call the
        second shipped hook already installed.
        """
        harvest = f"python {self.SC_SCRIPTS}/insight_writer.py harvest-from-hook"
        pending = f"python {self.SC_SCRIPTS}/insight_writer.py pending-count-from-hook"
        existing = [{"matcher": "", "hooks": [{"command": harvest}]}]
        new = [{"matcher": "", "hooks": [{"command": harvest}, {"command": pending}]}]

        result = self.merge(existing, new, force=False)

        commands = [h["command"] for entry in result for h in entry["hooks"]]
        assert commands.count(harvest) == 1, "already-registered hook was doubled"
        assert pending in commands, "second subcommand never reached the install"

    def test_force_replaces_sc_hooks(self):
        """Force=True replaces SC hooks while preserving user hooks."""
        v1 = f"python {self.SC_SCRIPTS}/session_init_v1.py"
        v2 = f"python {self.SC_SCRIPTS}/session_init_v2.py"
        existing = [self._user_hook(), self._sc_hook(v1)]
        new = [self._sc_hook(v2)]
        result = self.merge(existing, new, force=True)
        assert len(result) == 2
        commands = [h["hooks"][0]["command"] for h in result]
        assert "npm run lint" in commands
        assert v2 in commands
        assert v1 not in commands

    def test_no_duplicates_on_reinstall(self):
        """Force reinstall doesn't create duplicate SC hooks."""
        sc1 = self._sc_hook(f"python {self.SC_SCRIPTS}/session_init.py")
        sc2 = {"hooks": [{"command": f"python {self.SC_SCRIPTS}/prettier_hook.py"}]}
        existing = [self._user_hook(), sc1, sc2]
        new = [
            self._sc_hook(f"python {self.SC_SCRIPTS}/session_init.py"),
            {"hooks": [{"command": f"python {self.SC_SCRIPTS}/prettier_hook.py"}]},
        ]
        result = self.merge(existing, new, force=True)
        # User hook + 2 new SC hooks (old ones removed)
        sc_commands = [
            h["hooks"][0]["command"]
            for h in result
            if "session_init" in h["hooks"][0]["command"]
            or "prettier_hook" in h["hooks"][0]["command"]
        ]
        assert len(sc_commands) == 2


class TestMergeHooksToSettings:
    """Integration tests for merge_hooks_to_settings with tmp_path."""

    @pytest.fixture
    def base_path(self, tmp_path: Path):
        """Create a base .claude directory for testing."""
        base = tmp_path / ".claude"
        base.mkdir()
        return base

    SC_SCRIPTS = "~/.claude/superclaude/scripts"

    def _sc_hooks_config(self):
        """Sample SC hooks config for testing."""
        return {
            "hooks": {
                "SessionStart": [
                    {
                        "_comment": "[superclaude] session init",
                        "hooks": [
                            {"command": f"python {self.SC_SCRIPTS}/session_init.py"}
                        ],
                    }
                ],
                "PostToolUse": [
                    {
                        "hooks": [
                            {"command": f"python {self.SC_SCRIPTS}/prettier_hook.py"}
                        ],
                    }
                ],
            }
        }

    @pytest.mark.parametrize(
        "content",
        [
            '{"permissions": {"ask": ["Bash"]}, "model": "opus",}',  # trailing comma
            '{"permissions": {"ask": ["Bash"]}, // a comment\n "model": "opus"}',
            '["not", "an", "object"]',  # valid JSON, wrong root
        ],
    )
    def test_unparseable_settings_left_untouched(self, base_path: Path, content):
        """A settings file that is not a JSON object is never rewritten.

        2026-10-17 audit: `_load_settings` returned {} for an unparseable file,
        the merge added hooks to that {} and wrote it back, so one trailing
        comma in a hand-edited settings.json silently dropped the user's
        permissions, model and every other key. The install must fail and name
        the file instead.
        """
        from superclaude.cli.install_settings import merge_hooks_to_settings

        settings_file = base_path / "settings.json"
        settings_file.write_text(content, encoding="utf-8")

        success, msg = merge_hooks_to_settings(
            base_path, self._sc_hooks_config(), scope="user"
        )

        assert success is False
        assert "settings.json" in msg and "JSON" in msg
        assert settings_file.read_text(encoding="utf-8") == content

    @pytest.mark.parametrize("content", ["", "\n  \n"])
    def test_empty_settings_file_reads_as_an_empty_object(
        self, base_path: Path, content
    ):
        """V-4: `touch settings.json` holds no settings to lose, so the merge
        writes into {} instead of refusing it as invalid JSON."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        settings_file = base_path / "settings.json"
        settings_file.write_text(content, encoding="utf-8")

        success, msg = merge_hooks_to_settings(
            base_path, self._sc_hooks_config(), scope="user"
        )

        assert success is True, msg
        assert json.loads(settings_file.read_text(encoding="utf-8"))["hooks"]

    def test_creates_settings_from_scratch(self, base_path: Path):
        """Creates settings.json when it doesn't exist."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        success, msg = merge_hooks_to_settings(
            base_path, self._sc_hooks_config(), scope="user"
        )
        assert success is True

        settings = json.loads((base_path / "settings.json").read_text())
        assert "hooks" in settings
        assert "SessionStart" in settings["hooks"]
        assert "PostToolUse" in settings["hooks"]

    def test_preserves_existing_settings(self, base_path: Path):
        """Existing env/other settings preserved during merge."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        # Pre-existing settings
        existing = {"env": {"FOO": "bar"}, "permissions": {"allow": ["Read"]}}
        (base_path / "settings.json").write_text(json.dumps(existing))

        success, _ = merge_hooks_to_settings(
            base_path, self._sc_hooks_config(), scope="user"
        )
        assert success is True

        settings = json.loads((base_path / "settings.json").read_text())
        assert settings["env"]["FOO"] == "bar"
        assert settings["permissions"]["allow"] == ["Read"]
        assert "hooks" in settings

    def test_uninstall_removes_only_sc_hooks(self, base_path: Path):
        """Uninstall removes SC hooks but preserves user hooks."""
        from superclaude.cli.install_settings import (
            merge_hooks_to_settings,
            uninstall_hooks_from_settings,
        )

        # First install SC hooks
        merge_hooks_to_settings(base_path, self._sc_hooks_config(), scope="user")

        # Manually add a user hook
        settings = json.loads((base_path / "settings.json").read_text())
        settings["hooks"]["PostToolUse"].append(
            {"hooks": [{"command": "npm run lint"}]}
        )
        (base_path / "settings.json").write_text(json.dumps(settings))

        # Uninstall
        success, _ = uninstall_hooks_from_settings(base_path)
        assert success is True

        settings = json.loads((base_path / "settings.json").read_text())
        # User hook should remain
        assert "PostToolUse" in settings["hooks"]
        post_cmds = [h["hooks"][0]["command"] for h in settings["hooks"]["PostToolUse"]]
        assert "npm run lint" in post_cmds
        assert f"python {self.SC_SCRIPTS}/prettier_hook.py" not in post_cmds
        # SessionStart should be gone entirely (was only SC hooks)
        assert "SessionStart" not in settings["hooks"]

    def _sc_hooks_config_with_echo(self):
        """SC hooks config including echo-only hooks (TeammateIdle, TaskCompleted)."""
        config = self._sc_hooks_config()
        config["hooks"]["TeammateIdle"] = [
            {
                "_comment": "[superclaude] experimental",
                "hooks": [
                    {"command": "echo '[superclaude] Teammate idle — assign next task'"}
                ],
            }
        ]
        config["hooks"]["TaskCompleted"] = [
            {
                "_comment": "[superclaude] experimental",
                "hooks": [
                    {
                        "command": "echo '[superclaude] Task completed — aggregate results'"
                    }
                ],
            }
        ]
        return config

    def test_idempotent_reinstall_no_duplicates(self, base_path: Path):
        """Running merge twice should NOT create duplicate hook entries."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        config = self._sc_hooks_config_with_echo()

        # First install
        merge_hooks_to_settings(base_path, config, scope="user")
        # Second install (re-install)
        merge_hooks_to_settings(base_path, config, scope="user")

        settings = json.loads((base_path / "settings.json").read_text())
        for hook_type in [
            "SessionStart",
            "PostToolUse",
            "TeammateIdle",
            "TaskCompleted",
        ]:
            entries = settings["hooks"].get(hook_type, [])
            assert len(entries) == len(config["hooks"][hook_type]), (
                f"{hook_type}: expected {len(config['hooks'][hook_type])} entries, got {len(entries)}"
            )

    def test_detection_after_comment_stripping(self, base_path: Path):
        """Hooks remain detectable after _comment fields are stripped (as Claude Code does)."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        config = self._sc_hooks_config_with_echo()

        # First install
        merge_hooks_to_settings(base_path, config, scope="user")

        # Simulate Claude Code stripping _comment fields
        settings = json.loads((base_path / "settings.json").read_text())
        for hook_type, hook_array in settings["hooks"].items():
            for entry in hook_array:
                entry.pop("_comment", None)
        (base_path / "settings.json").write_text(json.dumps(settings, indent=2))

        # Re-install should NOT duplicate
        merge_hooks_to_settings(base_path, config, scope="user")

        settings = json.loads((base_path / "settings.json").read_text())
        for hook_type in ["TeammateIdle", "TaskCompleted"]:
            entries = settings["hooks"].get(hook_type, [])
            assert len(entries) == 1, (
                f"{hook_type}: expected 1 entry after re-install, got {len(entries)}"
            )

    def test_uninstall_echo_only_hooks_after_comment_stripping(self, base_path: Path):
        """Uninstall removes echo-only hooks even after _comment is stripped."""
        from superclaude.cli.install_settings import (
            merge_hooks_to_settings,
            uninstall_hooks_from_settings,
        )

        config = self._sc_hooks_config_with_echo()
        merge_hooks_to_settings(base_path, config, scope="user")

        # Strip _comment fields (simulating Claude Code behavior)
        settings = json.loads((base_path / "settings.json").read_text())
        for hook_type, hook_array in settings["hooks"].items():
            for entry in hook_array:
                entry.pop("_comment", None)
        (base_path / "settings.json").write_text(json.dumps(settings, indent=2))

        # Uninstall should still remove all SC hooks
        success, _ = uninstall_hooks_from_settings(base_path)
        assert success is True

        # Every hook was superclaude's (no user hooks mixed in), so nothing is
        # left and the file goes, at user scope too (audit C-12, Q11 b).
        assert not (base_path / "settings.json").exists(), (
            "TeammateIdle/TaskCompleted echoes should be removed after uninstall"
        )


class TestHookDedup:
    """Tests for _dedup_hook_array and idempotent merge behavior.

    Regression: third-party installers (e.g., serena-hooks) re-add identical
    entries on each `make sync-user`, accumulating duplicates that
    `is_superclaude_hook` does not catch (no SC marker). Five real reverts
    were observed in production before this fix.
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from superclaude.cli.install_settings import (
            _dedup_hook_array,
            _hook_entry_signature,
            merge_hooks_to_settings,
        )

        self.dedup = _dedup_hook_array
        self.signature = _hook_entry_signature
        self.merge = merge_hooks_to_settings

    def test_signature_matches_identical_entries(self):
        a = {
            "matcher": "",
            "hooks": [{"type": "command", "command": "serena-hooks remind"}],
        }
        b = {
            "matcher": "",
            "hooks": [{"type": "command", "command": "serena-hooks remind"}],
        }
        assert self.signature(a) == self.signature(b)

    def test_signature_distinguishes_matcher(self):
        a = {"matcher": "", "hooks": [{"command": "x"}]}
        b = {"matcher": "Bash", "hooks": [{"command": "x"}]}
        assert self.signature(a) != self.signature(b)

    def test_signature_ignores_comment_metadata(self):
        a = {"matcher": "", "hooks": [{"command": "x"}]}
        b = {"_comment": "some note", "matcher": "", "hooks": [{"command": "x"}]}
        assert self.signature(a) == self.signature(b)

    def test_dedup_collapses_triplicate(self):
        entry = {"matcher": "", "hooks": [{"command": "serena-hooks remind"}]}
        result = self.dedup([entry, entry, entry])
        assert len(result) == 1
        assert result[0] == entry

    def test_dedup_preserves_distinct(self):
        a = {"matcher": "", "hooks": [{"command": "cmd-a"}]}
        b = {"matcher": "", "hooks": [{"command": "cmd-b"}]}
        result = self.dedup([a, b, a])
        assert result == [a, b]

    def test_dedup_idempotent_on_clean_array(self):
        a = {"matcher": "", "hooks": [{"command": "cmd-a"}]}
        b = {"matcher": "Bash", "hooks": [{"command": "cmd-b"}]}
        clean = [a, b]
        assert self.dedup(clean) == clean

    def test_dedup_empty_array(self):
        assert self.dedup([]) == []

    def test_merge_cleans_third_party_duplicates_on_skip_path(self, tmp_path):
        """Existing array gets deduped even when SC hooks already present (skip path).

        This is the actual production bug: SC hooks exist (skip merge), but
        third-party entries pile up across reinstalls because no path cleans them.
        """
        base_path = tmp_path / ".claude"
        base_path.mkdir()

        # Pre-existing settings.json: SC hooks present + 3 duplicate serena entries
        sc_entry = {
            "hooks": [
                {"command": "python ~/.claude/superclaude/scripts/session_init.py"}
            ]
        }
        third_party = {
            "matcher": "",
            "hooks": [{"type": "command", "command": "serena-hooks remind"}],
        }
        existing = {
            "hooks": {"PreToolUse": [sc_entry, third_party, third_party, third_party]}
        }
        (base_path / "settings.json").write_text(json.dumps(existing, indent=2))

        # Re-run install with same SC hooks (no force) - should hit skip path
        hooks_config = {"hooks": {"PreToolUse": [sc_entry]}}
        success, _ = self.merge(base_path, hooks_config, scope="user", force=False)
        assert success is True

        result = json.loads((base_path / "settings.json").read_text())
        pretooluse = result["hooks"]["PreToolUse"]
        # 3 serena duplicates collapsed to 1; SC hook preserved
        assert len(pretooluse) == 2
        serena_count = sum(
            1
            for e in pretooluse
            if any(
                "serena-hooks remind" in h.get("command", "")
                for h in e.get("hooks", [])
            )
        )
        assert serena_count == 1, f"Expected 1 serena entry, got {serena_count}"

    def test_merge_idempotent_with_third_party_accumulation(self, tmp_path):
        """Running merge N times with a third-party adding 1 entry each time stays bounded."""
        base_path = tmp_path / ".claude"
        base_path.mkdir()

        sc_entry = {
            "hooks": [
                {"command": "python ~/.claude/superclaude/scripts/session_init.py"}
            ]
        }
        third_party = {
            "matcher": "",
            "hooks": [{"type": "command", "command": "serena-hooks remind"}],
        }

        # Initial install
        hooks_config = {"hooks": {"PreToolUse": [sc_entry]}}
        self.merge(base_path, hooks_config, scope="user", force=False)

        # Simulate third-party installer adding entries across 4 syncs
        for _ in range(4):
            settings = json.loads((base_path / "settings.json").read_text())
            settings["hooks"]["PreToolUse"].append(third_party)
            (base_path / "settings.json").write_text(json.dumps(settings, indent=2))
            # Subsequent SC merge should dedup the accumulated third-party entries
            self.merge(base_path, hooks_config, scope="user", force=False)

        result = json.loads((base_path / "settings.json").read_text())
        pretooluse = result["hooks"]["PreToolUse"]
        serena_count = sum(
            1
            for e in pretooluse
            if any(
                "serena-hooks remind" in h.get("command", "")
                for h in e.get("hooks", [])
            )
        )
        assert serena_count == 1, (
            f"After 4 accumulation rounds, expected 1 serena entry, got {serena_count}"
        )


class TestNewlyShippedHookReachesAnExistingInstall:
    """A hook added in a later release must reach an install that predates it.

    The merge used to skip a whole event type once any superclaude hook existed
    under it, so an install updated without --force froze its hook set at
    whatever was written first while its markdown kept updating. That is how
    prettier_hook.py ended up shipped-but-unregistered in a real install with
    twelve of the thirteen hooks present.
    """

    SC = "~/.claude/superclaude/scripts"

    @pytest.fixture
    def base_path(self, tmp_path: Path):
        base = tmp_path / ".claude"
        base.mkdir()
        return base

    def _settled_install(self, base_path: Path, extra: list | None = None) -> Path:
        """An install carrying the previous release's PostToolUse hook only."""
        settings_file = base_path / "settings.json"
        settings = {
            "hooks": {
                "PostToolUse": [
                    {
                        "matcher": "Edit|Write",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python {self.SC}/test_runner_hook.py",
                                "timeout": 120,
                            }
                        ],
                    },
                    *(extra or []),
                ]
            }
        }
        settings_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        return settings_file

    def _shipped(self) -> dict:
        """This release ships prettier alongside test_runner on the same matcher."""
        return {
            "hooks": {
                "PostToolUse": [
                    {
                        "matcher": "Edit|Write",
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"python {self.SC}/prettier_hook.py",
                                "timeout": 30,
                            },
                            {
                                "type": "command",
                                "command": f"python {self.SC}/test_runner_hook.py",
                                "timeout": 120,
                            },
                        ],
                    }
                ]
            }
        }

    @staticmethod
    def _registered_scripts(settings_file: Path) -> set:
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
        return {
            hook["command"].rsplit("/", 1)[-1]
            for entry in settings["hooks"]["PostToolUse"]
            for hook in entry["hooks"]
        }

    def test_missing_hook_is_added_without_force(self, base_path: Path):
        from superclaude.cli.install_settings import merge_hooks_to_settings

        settings_file = self._settled_install(base_path)

        success, msg = merge_hooks_to_settings(
            base_path, self._shipped(), scope="user", force=False
        )

        assert success is True, msg
        assert self._registered_scripts(settings_file) == {
            "prettier_hook.py",
            "test_runner_hook.py",
        }, "a newly shipped hook never reached the install"

    def test_existing_entries_are_left_alone(self, base_path: Path):
        """Only additions. A user's timeout edit survives a non-force merge."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        settings_file = self._settled_install(base_path)
        before = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"][
            "PostToolUse"
        ]

        merge_hooks_to_settings(base_path, self._shipped(), scope="user", force=False)

        after = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"][
            "PostToolUse"
        ]
        assert after[: len(before)] == before, "an existing entry was rewritten"

    def test_repeat_merge_adds_nothing(self, base_path: Path):
        """Idempotent: the second non-force merge is a no-op."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        settings_file = self._settled_install(base_path)

        merge_hooks_to_settings(base_path, self._shipped(), scope="user", force=False)
        once = settings_file.read_text(encoding="utf-8")
        merge_hooks_to_settings(base_path, self._shipped(), scope="user", force=False)

        assert settings_file.read_text(encoding="utf-8") == once

    def test_user_hooks_survive(self, base_path: Path):
        """A non-superclaude entry under the same event type is untouched."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        user_entry = {
            "matcher": "Edit",
            "hooks": [{"type": "command", "command": "python /home/me/mine.py"}],
        }
        settings_file = self._settled_install(base_path, extra=[user_entry])

        merge_hooks_to_settings(base_path, self._shipped(), scope="user", force=False)

        entries = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"][
            "PostToolUse"
        ]
        assert user_entry in entries


class TestInnerHookOwnership:
    """Ownership is per inner hook, not per outer entry.

    One Claude settings entry carries a single matcher and a list of inner
    hooks, so a user's own command can sit next to a superclaude one. Judging
    the whole entry superclaude-owned made `--force` and `uninstall` delete the
    user's command with it — silently, and against the docstring's own promise
    to preserve user hooks.
    """

    @staticmethod
    def _mixed_entry(user_first: bool = False):
        sc = {
            "type": "command",
            "command": "python .../superclaude/scripts/prettier_hook.py",
        }
        user = {"type": "command", "command": "npm run user-lint"}
        inner = [user, sc] if user_first else [sc, user]
        return {"matcher": "Edit", "hooks": inner}

    def test_force_keeps_the_user_hook_in_its_entry(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        shipped = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /new/superclaude/scripts/prettier_hook.py",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays([self._mixed_entry()], shipped, force=True)

        commands = [h["command"] for entry in merged for h in entry.get("hooks", [])]
        assert "npm run user-lint" in commands
        assert any("/new/superclaude/scripts/prettier_hook.py" in c for c in commands)
        assert not any(c.startswith("python .../") for c in commands), (
            "the previous superclaude command survived a force merge"
        )

    def test_force_keeps_a_leading_user_hook_too(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        merged = _merge_hook_arrays(
            [self._mixed_entry(user_first=True)], [], force=True
        )

        commands = [h["command"] for entry in merged for h in entry.get("hooks", [])]
        assert commands == ["npm run user-lint"]

    def test_uninstall_keeps_the_user_hook(self, tmp_path):
        from superclaude.cli.install_settings import uninstall_hooks_from_settings

        base = tmp_path / ".claude"
        base.mkdir()
        settings_file = base / "settings.json"
        settings_file.write_text(
            json.dumps({"hooks": {"PostToolUse": [self._mixed_entry()]}}),
            encoding="utf-8",
        )

        success, message = uninstall_hooks_from_settings(base, scope="user")

        assert success, message
        remaining = json.loads(settings_file.read_text(encoding="utf-8"))
        commands = [
            h["command"]
            for array in remaining.get("hooks", {}).values()
            for entry in array
            for h in entry.get("hooks", [])
        ]
        assert commands == ["npm run user-lint"]

    def test_force_does_not_reorder_user_entries(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        user_entry = {
            "matcher": "Write",
            "hooks": [{"type": "command", "command": "user-a"}],
        }
        sc_entry = {
            "matcher": "Edit",
            "hooks": [
                {"type": "command", "command": "python /old/superclaude/scripts/x.py"}
            ],
        }
        shipped = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /new/superclaude/scripts/x.py",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays([sc_entry, user_entry], shipped, force=True)

        assert merged[-1]["hooks"][0]["command"].startswith("python /new/")
        assert [e["matcher"] for e in merged[:-1]] == ["Write"]


class TestHookIdentityCarriesTheSubcommand:
    """One script, two entry points, is two hooks.

    Identity was the bare `.py` filename, so a release that moved a script to a
    new subcommand could not deliver it: the old registration matched, the new
    subcommand was called already-present, and the wrong entry point kept
    running. The rule has to survive flag drift, though, or every re-shipped
    option appends a duplicate.
    """

    def test_a_different_subcommand_is_a_different_hook(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/insight_writer.py pending-count-from-hook",
                    }
                ],
            }
        ]
        shipped = [
            {
                "matcher": "",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/insight_writer.py harvest-from-hook",
                    },
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/insight_writer.py pending-count-from-hook",
                    },
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)
        commands = [h["command"] for entry in merged for h in entry.get("hooks", [])]

        assert sum("harvest-from-hook" in c for c in commands) == 1
        assert sum("pending-count-from-hook" in c for c in commands) == 1

    def test_flag_drift_does_not_append_a_duplicate(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/loop_guard.py --threshold 5",
                    }
                ],
            }
        ]
        shipped = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/loop_guard.py",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)
        commands = [h["command"] for entry in merged for h in entry.get("hooks", [])]

        assert len(commands) == 1, commands

    def test_a_user_matcher_edit_is_preserved_not_duplicated(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [
            {
                "matcher": "clear|startup",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/context_reset.py",
                    }
                ],
            }
        ]
        shipped = [
            {
                "matcher": "clear|compact|startup",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python /sc/superclaude/scripts/context_reset.py",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)

        assert len(merged) == 1, merged
        assert merged[0]["matcher"] == "clear|startup"


class TestForceSweepsRetiredEvents:
    """`--force` means "replace with what this release ships", everywhere.

    The merge walked only the event types present in the new config, so a
    superclaude hook left on an event a later release dropped kept firing — and
    kept calling a script that is no longer shipped.
    """

    def test_a_retired_event_is_removed(self, tmp_path):
        from superclaude.cli.install_settings import merge_hooks_to_settings

        base = tmp_path / ".claude"
        base.mkdir()
        settings_file = base / "settings.json"
        settings_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "TeammateIdle": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "python /sc/superclaude/scripts/gone.py",
                                    }
                                ]
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )

        shipped = {
            "hooks": {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python /sc/superclaude/scripts/insight_writer.py request-from-hook",
                            }
                        ]
                    }
                ]
            }
        }

        success, message = merge_hooks_to_settings(base, shipped, "user", force=True)

        assert success, message
        events = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"]
        assert "TeammateIdle" not in events
        assert "Stop" in events

    def test_a_user_hook_on_a_retired_event_survives(self, tmp_path):
        from superclaude.cli.install_settings import merge_hooks_to_settings

        base = tmp_path / ".claude"
        base.mkdir()
        settings_file = base / "settings.json"
        settings_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "TeammateIdle": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "python /sc/superclaude/scripts/gone.py",
                                    },
                                    {"type": "command", "command": "notify-send idle"},
                                ]
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )

        success, message = merge_hooks_to_settings(
            base, {"hooks": {"Stop": []}}, "user", force=True
        )

        assert success, message
        events = json.loads(settings_file.read_text(encoding="utf-8"))["hooks"]
        commands = [
            h["command"] for e in events.get("TeammateIdle", []) for h in e["hooks"]
        ]
        assert commands == ["notify-send idle"]


class TestHookIdentityAcrossCommandForms:
    """`superclaude hook <name>` and the previous release's `<python>
    <dir>/<name>.py` are the same hook — as is the console script invoked by
    an absolute path.

    Identity decides what a non-force upgrade appends. If two forms read as
    different hooks, an install over an existing registration appends every
    shipped hook beside its twin — and a doubled loop_guard trips its circuit
    breaker at half the intended error count. Pinning `~/.local/bin/superclaude`
    is exactly the workaround a user reaches for when Claude Code's hook shell
    has a narrow PATH, so that form has to be both owned and identified.
    """

    LEGACY = "/usr/bin/python3 /home/x/.claude/superclaude/scripts"
    PINNED = "/Users/alice/.local/bin/superclaude hook loop_guard"
    PINNED_WINDOWS = "C:/Users/bob/.local/bin/superclaude.exe hook loop_guard"
    # A directory with a space forces quoting — the default all-users Windows
    # location and any "First Last" user name produce exactly this.
    PINNED_QUOTED = (
        '"C:/Program Files/Python312/Scripts/superclaude.exe" hook loop_guard'
    )
    PINNED_QUOTED_POSIX = "'/Users/first last/.local/bin/superclaude' hook loop_guard"

    def test_console_entry_and_legacy_path_are_the_same_hook(self):
        from superclaude.cli.install_settings import _hook_script_id

        current = _hook_script_id(
            {"command": "superclaude hook insight_writer harvest-from-hook"}
        )
        legacy = _hook_script_id(
            {"command": f"{self.LEGACY}/insight_writer.py harvest-from-hook"}
        )

        assert current == legacy == ("insight_writer", "harvest-from-hook")

    def test_the_subcommand_still_separates_entry_points(self):
        from superclaude.cli.install_settings import _hook_script_id

        harvest = _hook_script_id(
            {"command": "superclaude hook insight_writer harvest-from-hook"}
        )
        request = _hook_script_id(
            {"command": "superclaude hook insight_writer request-from-hook"}
        )

        assert harvest != request

    def test_an_option_is_not_a_subcommand(self):
        from superclaude.cli.install_settings import _hook_script_id

        assert _hook_script_id({"command": "superclaude hook loop_guard --quiet"}) == (
            "loop_guard",
            "",
        )

    @pytest.mark.parametrize(
        "suffix",
        [
            "| tee /tmp/lg.log",
            "2>>/tmp/hooks.log",
            "; echo ok",
            "|| true",
            "&& echo done",
        ],
    )
    def test_a_shell_operator_after_the_name_is_not_a_subcommand(self, suffix):
        """A user who wraps our command in a pipeline runs the same hook; the
        operator must not become an identity of its own, or the shipped hook is
        appended beside it on every non-force install."""
        from superclaude.cli.install_settings import _hook_script_id

        assert _hook_script_id(
            {"command": f"superclaude hook loop_guard {suffix}"}
        ) == (
            "loop_guard",
            "",
        )

    def test_a_command_in_neither_form_falls_back_to_its_text(self):
        from superclaude.cli.install_settings import _hook_script_id

        assert _hook_script_id({"command": "npm   run lint"}) == ("npm run lint", "")

    @pytest.mark.parametrize(
        "command", [PINNED, PINNED_WINDOWS, PINNED_QUOTED, PINNED_QUOTED_POSIX]
    )
    def test_a_path_prefixed_console_script_is_the_same_hook(self, command):
        from superclaude.cli.install_settings import _hook_script_id
        from superclaude.utils import is_superclaude_hook

        assert _hook_script_id({"command": command}) == ("loop_guard", "")
        assert is_superclaude_hook({"hooks": [{"command": command}]}) is True

    def test_a_pinned_console_path_is_kept_and_not_doubled(self):
        """The user's workaround for a narrow hook-shell PATH survives a
        non-force install: not appended beside, not rewritten away."""
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [{"matcher": "Edit", "hooks": [{"command": self.PINNED}]}]
        shipped = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "_comment": "[superclaude] x",
                        "command": "superclaude hook loop_guard",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)

        assert [h["command"] for e in merged for h in e["hooks"]] == [self.PINNED]

    def test_a_non_force_upgrade_rewrites_a_legacy_command_and_keeps_the_users_edits(
        self,
    ):
        """The command is ours; the matcher, timeout and position are the
        user's. A legacy `<python> <dir>/<name>.py` command names the installing
        machine, which a committed project-scope settings.json must not carry,
        so it is rewritten in place — nothing appended, nothing else touched."""
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [
            {
                "matcher": "Edit|Write",
                "hooks": [
                    {
                        "_comment": "[superclaude] safety — circuit breaker",
                        "type": "command",
                        "command": f"{self.LEGACY}/loop_guard.py",
                        "timeout": 7,
                    }
                ],
            }
        ]
        shipped = [
            {
                "matcher": "Edit|Write|Bash",
                "hooks": [
                    {
                        "_comment": "[superclaude] safety — circuit breaker",
                        "type": "command",
                        "command": "superclaude hook loop_guard",
                        "timeout": 5,
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)

        assert len(merged) == 1 and len(merged[0]["hooks"]) == 1
        assert merged[0]["matcher"] == "Edit|Write"
        assert merged[0]["hooks"][0]["timeout"] == 7
        assert merged[0]["hooks"][0]["command"] == "superclaude hook loop_guard"
        assert existing[0]["hooks"][0]["command"].endswith("loop_guard.py"), (
            "the caller's objects were mutated; the changed-or-not comparison "
            "in merge_hooks_to_settings relies on them staying as loaded"
        )
        assert _merge_hook_arrays(existing, shipped, force=True) == shipped

    def test_a_legacy_hook_this_release_no_longer_ships_is_left_alone(self):
        from superclaude.cli.install_settings import _merge_hook_arrays

        existing = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "_comment": "[superclaude] retired",
                        "command": f"{self.LEGACY}/retired_thing.py",
                    }
                ],
            }
        ]
        shipped = [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "_comment": "[superclaude] x",
                        "command": "superclaude hook loop_guard",
                    }
                ],
            }
        ]

        merged = _merge_hook_arrays(existing, shipped, force=False)
        commands = [h["command"] for e in merged for h in e["hooks"]]

        assert commands == [
            f"{self.LEGACY}/retired_thing.py",
            "superclaude hook loop_guard",
        ]


def _shipped_hooks_config() -> dict:
    root = Path(__file__).resolve().parents[2] / "src" / "superclaude"
    return json.loads((root / "hooks" / "hooks.json").read_text(encoding="utf-8"))


class TestMergeWritesOnlyWhenTheHooksChange:
    """A committed settings.json must not be dirtied by an install that had
    nothing to merge.

    The merge used to save unconditionally, so a file another writer had last
    saved — Claude Code's own settings UI ends the file with a newline, this
    installer did not — came back modified on every teammate's install while
    the message said "already registered". Zero churn is the whole point of
    making the file team-shared.
    """

    def _settings_with_shipped_hooks(self, base: Path, force_layout: bool) -> bytes:
        config = _shipped_hooks_config()
        text = json.dumps({"hooks": config["hooks"]}, indent=4, ensure_ascii=False)
        if force_layout:
            text += "\n"
        base.mkdir(parents=True, exist_ok=True)
        (base / "settings.json").write_text(text, encoding="utf-8")
        return (base / "settings.json").read_bytes()

    @pytest.mark.parametrize("force", [False, True])
    def test_an_already_current_file_is_not_rewritten(self, tmp_path, force):
        from superclaude.cli.install_settings import merge_hooks_to_settings

        base = tmp_path / ".claude"
        before = self._settings_with_shipped_hooks(base, force_layout=True)

        ok, message = merge_hooks_to_settings(
            base, _shipped_hooks_config(), scope="project", force=force
        )

        assert ok, message
        assert (base / "settings.json").read_bytes() == before, (
            "the file was re-serialised although the hooks section did not change"
        )
        assert "already registered" in message

    def test_a_legacy_registration_is_rewritten_and_the_message_says_so(self, tmp_path):
        from superclaude.cli.install_settings import merge_hooks_to_settings

        base = tmp_path / ".claude"
        base.mkdir(parents=True)
        legacy = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {
                                "_comment": "[superclaude] safety",
                                "type": "command",
                                "command": (
                                    "/opt/py/bin/python3 /home/x/.claude/superclaude/"
                                    "scripts/destructive_guard.py"
                                ),
                                "timeout": 5,
                            }
                        ],
                    }
                ]
            }
        }
        (base / "settings.json").write_text(json.dumps(legacy), encoding="utf-8")

        ok, message = merge_hooks_to_settings(
            base, _shipped_hooks_config(), scope="user", force=False
        )

        assert ok, message
        assert "1 legacy command(s) rewritten" in message
        written = json.loads((base / "settings.json").read_text(encoding="utf-8"))
        commands = [
            h["command"]
            for array in written["hooks"].values()
            for entry in array
            for h in entry["hooks"]
        ]
        assert all(c.startswith("superclaude hook ") for c in commands), commands

    def test_force_removing_a_retired_legacy_hook_does_not_claim_a_rewrite(
        self, tmp_path
    ):
        """The count is of rewrites, not of legacy commands that went away for
        any reason: a retired hook `--force` deletes was not rewritten."""
        from superclaude.cli.install_settings import merge_hooks_to_settings

        base = tmp_path / ".claude"
        base.mkdir(parents=True)
        retired = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {
                                "_comment": "[superclaude] retired",
                                "type": "command",
                                "command": "/opt/py/bin/python3 /h/.claude/superclaude/scripts/retired_thing.py",
                            }
                        ],
                    }
                ]
            }
        }
        (base / "settings.json").write_text(json.dumps(retired), encoding="utf-8")

        ok, message = merge_hooks_to_settings(
            base, _shipped_hooks_config(), scope="user", force=True
        )

        assert ok, message
        assert "rewritten" not in message, message


class TestRemoveClaudeMdImport:
    """Uninstall takes the import's heading with it, old spelling included."""

    @pytest.mark.parametrize("heading", ["# SuperClaude Framework", "# superclaude"])
    def test_heading_removed_with_the_import(self, tmp_path: Path, heading: str):
        from superclaude.cli.install_settings import remove_claude_md_import

        claude_md = tmp_path / "CLAUDE.md"
        claude_md.write_text(
            f"# My notes\nkeep this\n\n{heading}\n@superclaude/CLAUDE_SC.md\n",
            encoding="utf-8",
        )

        ok, message = remove_claude_md_import(tmp_path, scope="user")

        assert ok, message
        assert claude_md.read_text(encoding="utf-8") == "# My notes\nkeep this\n"


class TestCheckClaudeMdImport:
    """Both path spellings of the import line count: a file written on
    Windows may carry backslashes, and Claude Code resolves either."""

    @pytest.mark.parametrize(
        ("scope", "line"),
        [
            ("user", "@superclaude/CLAUDE_SC.md"),
            ("user", "@superclaude\\CLAUDE_SC.md"),
            ("local", "@.claude/superclaude/CLAUDE_SC.md"),
            ("local", "@.claude\\superclaude\\CLAUDE_SC.md"),
        ],
        ids=["user-slash", "user-backslash", "local-slash", "local-backslash"],
    )
    def test_either_separator_is_detected(self, tmp_path: Path, scope, line):
        from superclaude.cli.install_settings import check_claude_md_import

        base = tmp_path / ".claude"
        base.mkdir()
        target = (
            tmp_path / "CLAUDE.local.md" if scope == "local" else base / "CLAUDE.md"
        )
        target.write_text(f"# Project\n\n{line}\n", encoding="utf-8")

        has_import, message = check_claude_md_import(base, scope)
        assert has_import, message
        assert "already imports" in message

    def test_a_different_import_is_not_this_one(self, tmp_path: Path):
        from superclaude.cli.install_settings import check_claude_md_import

        base = tmp_path / ".claude"
        base.mkdir()
        (base / "CLAUDE.md").write_text("@other/CLAUDE_SC.md\n", encoding="utf-8")

        has_import, message = check_claude_md_import(base, "user")
        assert not has_import
        assert "does not import" in message


# Each hooks value Claude Code's settings schema rejects, with the key the
# refusal has to name. The installer read every level as the right type and
# raised AttributeError or TypeError: install after copying its content,
# uninstall after deleting it.
_HOOK = {"type": "command", "command": "echo hi"}
MALFORMED_HOOKS = [
    ([], "hooks"),
    ({"Stop": "x"}, "hooks.Stop"),
    ({"Stop": ["echo hi"]}, "hooks.Stop[0]"),
    ({"Stop": [{"hooks": "x"}]}, "hooks.Stop[0].hooks"),
    ({"Stop": [{"hooks": ["x"]}]}, "hooks.Stop[0].hooks[0]"),
    (None, "hooks"),
    ({"Stop": [{"matcher": ["Bash"], "hooks": [_HOOK]}]}, "hooks.Stop[0].matcher"),
    ({"Stop": [{"_comment": 5, "hooks": [_HOOK]}]}, "hooks.Stop[0]._comment"),
    (
        {"Stop": [{"hooks": [{**_HOOK, "command": 123}]}]},
        "hooks.Stop[0].hooks[0].command",
    ),
    (
        {"Stop": [{"hooks": [{**_HOOK, "_comment": 5}]}]},
        "hooks.Stop[0].hooks[0]._comment",
    ),
    (
        {"Stop": [{"hooks": [{**_HOOK, "type": ["command"]}]}]},
        "hooks.Stop[0].hooks[0].type",
    ),
    (
        {"Stop": [{"hooks": [{**_HOOK, "timeout": {"s": 5}}]}]},
        "hooks.Stop[0].hooks[0].timeout",
    ),
]


# A leaf of the wrong type inside an entry superclaude owns: the scope
# detection that update and uninstall run reads these commands.
MALFORMED_HOOKS += [
    (
        {"Stop": [{"hooks": [{**_HOOK, "command": None}]}]},
        "hooks.Stop[0].hooks[0].command",
    ),
    (
        {"Stop": [{"hooks": [{**_HOOK, "command": ["x"]}]}]},
        "hooks.Stop[0].hooks[0].command",
    ),
    ({"Stop": [{"hooks": {}}]}, "hooks.Stop[0].hooks"),
]


@pytest.mark.parametrize("scope", ["user", "project", "local"])
@pytest.mark.parametrize("command", ["install", "update", "uninstall"])
@pytest.mark.parametrize(
    ("hooks", "key"),
    MALFORMED_HOOKS,
    ids=[json.dumps(h) for h, _key in MALFORMED_HOOKS],
)
def test_malformed_hooks_shapes_are_refused_before_any_write(
    tmp_path: Path, monkeypatch, command: str, scope: str, hooks, key: str
) -> None:
    from click.testing import CliRunner

    from superclaude.cli.main import main
    from superclaude.utils import settings_filename
    from tests.unit.cli_helpers import all_output
    from tests.unit.test_install_upgrade_scenarios import (
        fresh_install,
        sandbox,
        scope_base,
        snapshot,
    )

    args = [command, "--scope", scope] + (["--yes"] if command == "uninstall" else [])
    if command == "install":
        home, project = sandbox(tmp_path, monkeypatch)
        base = scope_base(home, project, scope)
        installed: dict = {}
    else:
        _home, _project, base = fresh_install(tmp_path, monkeypatch, scope)
    settings = base / settings_filename(scope)
    if command != "install":
        installed = json.loads(settings.read_text(encoding="utf-8")).get("hooks", {})
    if isinstance(hooks, dict):
        # The malformed event first, then superclaude's own entries, so scope
        # detection reaches the bad leaf before it finds a hook of ours.
        hooks = {**hooks, **{k: v for k, v in installed.items() if k not in hooks}}
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps({"model": "opus", "hooks": hooks}, indent=2) + "\n",
        encoding="utf-8",
    )
    before = snapshot(tmp_path)

    result = CliRunner().invoke(main, args)

    output = all_output(result)
    assert result.exception is None or isinstance(result.exception, SystemExit), output
    assert result.exit_code == 1, output
    assert "Traceback" not in output, output
    assert str(settings) in output and f"{key} is " in output, output
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("command", ["update", "uninstall"])
def test_unreadable_settings_is_named_before_the_scope_is_guessed(
    tmp_path: Path, monkeypatch, command: str
) -> None:
    """A project install whose settings.json cannot be read, beside a
    hand-written CLAUDE.local.md import: scope detection would call it a local
    install, so the refusal must name the settings file instead."""
    from click.testing import CliRunner

    from superclaude.cli.main import main
    from tests.unit.cli_helpers import all_output
    from tests.unit.test_install_upgrade_scenarios import fresh_install, snapshot

    _home, project, base = fresh_install(tmp_path, monkeypatch, "project")
    settings = base / "settings.json"
    settings.write_text('{"hooks": ', encoding="utf-8")
    (project / "CLAUDE.local.md").write_text(
        "@.claude/superclaude/CLAUDE_SC.md\n", encoding="utf-8"
    )
    before = snapshot(tmp_path)
    args = [command, "--scope", "project"] + (
        ["--yes"] if command == "uninstall" else []
    )

    result = CliRunner().invoke(main, args)

    output = all_output(result)
    assert result.exit_code == 1, output
    assert f"{settings} is not valid JSON" in output, output
    assert "local install" not in output, output
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "hook",
    [
        {"command": 5},
        {"command": ["x"]},
        {"command": None},
        {"command": "echo hi", "_comment": 5},
    ],
)
def test_inner_hook_with_non_string_leaf_is_not_ours(hook) -> None:
    from superclaude.utils import is_superclaude_hook, is_superclaude_inner_hook

    assert is_superclaude_inner_hook(hook) is False
    assert is_superclaude_hook({"hooks": [hook]}) is False


@pytest.mark.parametrize(
    "entry",
    [
        {"hooks": "x"},
        {"hooks": {}},
        {"hooks": ["x"]},
        {"hooks": None},
        {"hooks": 5},
        {"_comment": 5},
    ],
)
def test_hook_entry_with_wrong_shape_is_not_ours(entry) -> None:
    from superclaude.utils import is_superclaude_hook

    assert is_superclaude_hook(entry) is False


def test_same_command_with_and_without_timeout_merges_without_error(tmp_path: Path):
    """Valid settings: one entry runs a command twice, once with a timeout. The
    dedup signature sorted (type, command, None) against (type, command, 5) and
    raised TypeError."""
    from superclaude.cli.install_settings import merge_hooks_to_settings

    base = tmp_path / ".claude"
    base.mkdir()
    entry = {"hooks": [dict(_HOOK), {**_HOOK, "timeout": 5}]}
    (base / "settings.json").write_text(
        json.dumps({"hooks": {"Stop": [entry]}}), encoding="utf-8"
    )
    shipped = {"hooks": {"Stop": [{"hooks": [{**_HOOK, "command": "echo sc"}]}]}}

    success, message = merge_hooks_to_settings(base, shipped, "user")

    assert success, message
    stop = json.loads((base / "settings.json").read_text(encoding="utf-8"))["hooks"][
        "Stop"
    ]
    assert stop[0] == entry
