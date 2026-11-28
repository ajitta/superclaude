"""scripts/uninstall_legacy.sh run for real inside a sandbox HOME.

HOME and CLAUDE_CONFIG_DIR both point into tmp_path, so the real ~/.claude is
never read or written.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "uninstall_legacy.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="uninstall_legacy.sh is a POSIX bash script",
)


def _sandbox(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "config"
    plugin = config / "plugins" / "superclaude@superclaude"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text("{}\n", encoding="utf-8")
    (config / "superclaude.json").write_text("{}\n", encoding="utf-8")
    (config / "superclaude_config.json").write_text("{}\n", encoding="utf-8")
    (config / "history.jsonl").write_text("keep\n", encoding="utf-8")
    (config / "settings.json").write_text(
        json.dumps(
            {
                "enabledPlugins": {"superclaude@superclaude": True},
                "model": "opus",
            }
        ),
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(config),
    }
    return home, config, env


def _run(env):
    return subprocess.run(
        ["bash", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_uninstall_legacy_removes_every_item_and_cleans_settings(tmp_path):
    home, config, env = _sandbox(tmp_path)

    proc = _run(env)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (config / "plugins" / "superclaude@superclaude").exists()
    assert not (config / "superclaude.json").exists()
    assert not (config / "superclaude_config.json").exists()
    assert (config / "history.jsonl").read_text(encoding="utf-8") == "keep\n"
    settings = json.loads((config / "settings.json").read_text(encoding="utf-8"))
    assert settings == {"model": "opus"}
    assert "Removed 4 superclaude-related item(s)" in proc.stdout
    backups = list(home.glob(".claude-superclaude-backup-*"))
    assert len(backups) == 1
    assert (backups[0] / "superclaude.json").exists()
    assert (backups[0] / "plugins" / "superclaude@superclaude" / "plugin.json").exists()
    assert (backups[0] / "settings.json").exists()


def test_uninstall_legacy_reads_home_dot_claude_without_config_dir(tmp_path):
    home, config, env = _sandbox(tmp_path)
    shutil.move(str(config), str(home / ".claude"))
    env.pop("CLAUDE_CONFIG_DIR")

    proc = _run(env)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (home / ".claude" / "superclaude.json").exists()


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores directory permissions",
)
def test_uninstall_legacy_keeps_item_when_backup_fails(tmp_path):
    home, config, env = _sandbox(tmp_path)
    # The backup directory is created under HOME; a read-only HOME makes
    # every backup fail while the config directory stays writable.
    home.chmod(0o555)
    try:
        proc = _run(env)
    finally:
        home.chmod(0o755)

    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "backup failed" in out.lower()
    assert (config / "plugins" / "superclaude@superclaude" / "plugin.json").exists()
    assert (config / "superclaude.json").exists()
    assert (config / "superclaude_config.json").exists()
    settings = json.loads((config / "settings.json").read_text(encoding="utf-8"))
    assert settings["enabledPlugins"] == {"superclaude@superclaude": True}
