"""
Component Installation & Orchestration for superclaude

Handles installing individual components, hooks/scripts, CLAUDE_SC.md,
and the top-level install_all orchestration.
"""

import json
import re
import shutil
from pathlib import Path
from typing import List, Tuple

from superclaude.utils import (
    is_legacy_hook_command,
    is_superclaude_hook,
    same_dir,
    settings_filename,
)

from .install_git_exclude import add_git_exclude, exclude_problem, find_team_ignores
from .install_paths import (
    COMPONENTS,
    DIRECTORY_COMPONENTS,
    DIRECTORY_IGNORE,
    _get_package_root,
    _get_source_dir,
    _get_target_dir,
    _run,
    config_dir_notices,
    console_script_problems,
    find_legacy_skills,
    find_unshipped,
    find_unshipped_commands,
    get_base_path,
    kept_skill_files_notice,
    probe_console_script,
    remove_legacy_skill,
    scope_command,
    shipped_names,
)
from .install_settings import (
    CLAUDE_SC_IMPORT,
    _load_settings,
    _split_entry,
    _unwritable_settings,
    check_claude_md_import,
    input_problems,
    merge_hooks_to_settings,
    update_claude_md_import,
)


def preflight_inputs(base_path: Path, scope: str, settings: bool = True) -> str | None:
    """Refusal text when a file this command edits cannot be edited safely, or None.

    Install, update and uninstall call this before their first write or delete:
    each used to change the tree first and then fail on the input — uninstall
    deleted every file and then crashed on a UTF-16 settings file, leaving its
    hooks registered. The files are the scope's settings file (unless
    ``settings`` is False), its CLAUDE file and, for the scopes that write one,
    the git exclude file.
    """
    problems = input_problems(base_path, scope, settings=settings)
    if scope in ("local", "project"):
        problem = exclude_problem(base_path.parent)
        if problem:
            problems.append(problem)
    if not problems:
        return None
    return "\n".join(
        [
            "❌ Nothing was changed: superclaude edits these files and cannot "
            "read or write them safely.",
            *(f"   - {problem}" for problem in problems),
        ]
    )


def settings_refusal(base_path: Path, scope: str) -> str | None:
    """Refusal text when the scope's settings file cannot be read or edited, or None.

    ``update`` and ``uninstall`` call this before they read the settings files
    to tell project from local scope, so a malformed file gets the same
    refusal ``preflight_inputs`` gives it.
    """
    problem = _unwritable_settings(base_path / settings_filename(scope))
    if problem is None:
        return None
    return (
        "❌ Nothing was changed: superclaude edits this file and cannot read "
        f"or write it safely.\n   - {problem}"
    )


def _rewrite_agent_memory_scope(content: str, scope: str) -> str:
    """Rewrite agent frontmatter `memory:` to match install scope.

    Source agents ship `memory: project`. Installing globally (`user`) or as
    personal-scope (`local`) requires a matching memory location so agent
    memory is not written into foreign cwds (user scope) or accidentally
    committed to the team repo (local scope).
    """
    if scope not in {"user", "project", "local"}:
        return content
    return content.replace("memory: project\n", f"memory: {scope}\n", 1)


# Where each scope's agents keep memory, per .claude/rules/agent-authoring.md.
# Unknown scopes (the removed `target`) have no entry on purpose: guessing a
# location would scatter agent memory into an arbitrary directory.
_AGENT_MEMORY_DIRS = {
    "user": "agent-memory",
    "project": "agent-memory",
    "local": "agent-memory-local",
}


# The value as YAML reads it: optional matching quotes, optional trailing comment.
_AGENT_MEMORY_LINE = re.compile(
    r"""^memory:[ \t]+(["']?)([^\s"'#]+)\1(?:[ \t]+#.*)?[ \t]*$""", re.MULTILINE
)


def _memory_store(value: str, base_path: Path) -> Path:
    """Where agents declaring `memory: <value>` keep memory, seen from ``base_path``."""
    base = get_base_path("user") if value == "user" else base_path
    return base / _AGENT_MEMORY_DIRS[value]


def _shares_base(value: str, base_path: Path) -> bool:
    """Whether an install at scope ``value`` can be the one at ``base_path``.

    Project and local scope install to the `.claude` of the directory they run
    from, so either can live anywhere; user scope only at ~/.claude.
    """
    return value != "user" or same_dir(base_path, get_base_path("user"))


def _other_memory_values(base_path: Path, scope: str) -> dict:
    """The `memory:` values other than ``scope`` in the shipped agents here.

    `memory: project` counts only when the agent files are tracked by git, the
    mark of a team's project install: user and local installs made before the
    scope rewrite (v4.20.1) carry it too, and upgrading those must keep working.
    A user install never counts it — `.claude` at $HOME is user scope (see
    `detect_scope`), and a dotfiles repo tracking it is no team install.

    A value that names no scope (a hand edit) names no store to move away
    from, and advice built from it would be an invalid `--scope`, so it is
    ignored.

    Returns:
        ``{value: [agent paths]}``
    """
    agents_dir = _get_target_dir("agents", base_path)
    found: dict = {}
    for name in sorted(shipped_names("agents")):
        path = agents_dir / name
        try:
            match = _AGENT_MEMORY_LINE.search(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        value = match.group(2) if match else None
        if value and value != scope and value in _AGENT_MEMORY_DIRS:
            found.setdefault(value, []).append(path)

    project_files = found.get("project")
    if project_files:
        tracked = scope != "user" and _run(
            ["git", "-C", str(base_path.parent), "ls-files", "--"]
            + [str(p) for p in project_files]
        )
        if not (tracked and tracked.returncode == 0 and tracked.stdout.strip()):
            del found["project"]
    return found


def find_agent_memory_conflict(
    base_path: Path, scope: str, force: bool = False
) -> str | None:
    """Explain why installing ``scope`` here would move agent memory, or None.

    Project and local scope both install to ``./.claude/agents``, and a local
    install at $HOME shares ``~/.claude/agents`` with user scope, so one scope
    installed over another rewrites the same agent files. With --force every
    agent's `memory:` moves to the new scope's store (over a team's committed
    project install that also dirties tracked files); without it the files keep
    the old value while the new scope's store is created and never used.

    A value naming a scope that cannot live here is no other install: user
    scope never installs outside ~/.claude. It is an older release's value —
    every agent shipped `memory: user` from d174e600 to df5b8a35, at every
    scope. A forced install (``update``) rewrites it and says so
    (``agent_memory_move_notice``); a non-force one would keep it, so it
    refuses and names ``update`` for this scope. The advice once named
    `--scope user` there, which writes or uninstalls another install entirely.
    Advice never names a scope whose base is not this one.
    """
    found = _other_memory_values(base_path, scope)
    if not found:
        return None
    agents_dir = _get_target_dir("agents", base_path)
    values = ", ".join(f"memory: {s}" for s in sorted(found))
    here = sorted(s for s in found if _shares_base(s, base_path))
    if not here:
        if force:
            return None
        stores = ", ".join(str(_memory_store(s, base_path)) for s in sorted(found))
        return (
            f"❌ The agents in {agents_dir} keep their memory in {stores} "
            f"({values}, from an older release), not in this {scope} install's "
            f"store, and a non-force install keeps that value. Run "
            f"{scope_command('update', scope, base_path)} to rewrite `memory:` "
            f"to {scope}; agents then keep their memory in "
            f"{_memory_store(scope, base_path)}."
        )
    lead = (
        f"❌ The agents in {agents_dir} were installed for another scope "
        f"({values}). Installing scope '{scope}' over them would move where "
        "every agent keeps its memory."
    )
    if "project" in here:
        # Uninstalling would delete the team's committed files from the tree.
        return (
            f"{lead} They are a committed team install: run "
            f"{scope_command('install', 'project', base_path)} instead."
        )
    if len(here) == 1:
        return (
            f"{lead} Run {scope_command('install', here[0], base_path)} instead, "
            f"or {scope_command('uninstall', here[0], base_path)} first."
        )
    steps = " and ".join(scope_command("uninstall", s, base_path) for s in here)
    return f"{lead} Run {steps} first."


def _declared_memory(base_path: Path, scope: str) -> dict:
    """``{value: agent count}`` for every `memory:` value other than ``scope``.

    Unlike ``_other_memory_values`` there is no git gate: this guards nothing,
    it reports. A user or local install from before the scope rewrite (v4.20.1)
    keeps `memory: project`, and Claude Code then writes agent memory into
    every project it runs in.
    """
    agents_dir = _get_target_dir("agents", base_path)
    found: dict = {}
    for name in sorted(shipped_names("agents")):
        try:
            match = _AGENT_MEMORY_LINE.search(
                (agents_dir / name).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError):
            continue
        value = match.group(2) if match else None
        if value and value != scope and value in _AGENT_MEMORY_DIRS:
            found[value] = found.get(value, 0) + 1
    return found


def _store_label(value: str, scope: str, base_path: Path) -> str:
    """Where agents declaring `memory: <value>` keep memory, said for a user to read."""
    if value == "user" or scope != "user":
        return str(_memory_store(value, base_path))
    # project or local agents installed at user scope resolve against the CWD
    return f"the .claude/{_AGENT_MEMORY_DIRS[value]}/ of every project"


def agent_memory_move_notice(base_path: Path, scope: str) -> str | None:
    """What a forced install's `memory:` rewrite moves, or None.

    Read before the rewrite. ``find_agent_memory_conflict`` has already let the
    install through, so every value here is an older release's: the era's
    `memory: user`, or the `memory: project` user and local installs kept from
    before v4.20.1, which moved silently.
    """
    moved = sorted(_declared_memory(base_path, scope))
    if not moved:
        return None
    sources = ", ".join(_store_label(s, scope, base_path) for s in moved)
    return (
        f"ℹ️  Agent memory moves to {_memory_store(scope, base_path)}: the agents "
        f"declared {', '.join(f'memory: {s}' for s in moved)} (an older "
        f"release's value), and what they saved in {sources} stays there."
    )


def agent_memory_advisory(base_path: Path, scope: str) -> str | None:
    """Which installed agents keep memory outside this scope's store, or None.

    A non-force install keeps every existing agent and its `memory:` value.
    """
    found = _declared_memory(base_path, scope)
    if not found:
        return None
    declared = "; ".join(
        f"{count} declare `memory: {value}`, so their memory goes to "
        f"{_store_label(value, scope, base_path)}"
        for value, count in sorted(found.items())
    )
    return (
        f"ℹ️  Agents in {_get_target_dir('agents', base_path)}: {declared}, not to "
        f"{_memory_store(scope, base_path)}. Run "
        f"{scope_command('update', scope, base_path)} to rewrite them."
    )


def ensure_agent_memory_dir(base_path: Path, scope: str) -> Path | None:
    """Create the agent memory store this scope's agents will be pointed at.

    Install rewrites every agent's `memory:` to match the scope, but nothing
    created the directory that rewrite names. The one real local install on
    record had 23 agents each declaring a store that did not exist.

    Args:
        base_path: The scope's .claude directory
        scope: Installation scope

    Returns:
        The directory, or None for a scope with no documented location
    """
    name = _AGENT_MEMORY_DIRS.get(scope)
    if not name:
        return None
    directory = base_path / name
    # OSError propagates on purpose. Swallowing it returned the same None as an
    # unsupported scope, and the caller could not tell "no store by design" from
    # "the store could not be created" — so agents were rewritten to point at a
    # directory that did not exist while the install reported success.
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _safe_target_path(target: Path, base_path: Path) -> bool:
    """Check that a target path is safe (not a symlink to outside base_path).

    Args:
        target: Target path to validate
        base_path: Expected base directory

    Returns:
        True if the path is safe, False if it's a symlink to an unexpected location
    """
    if not target.exists():
        return True
    resolved = target.resolve()
    base_resolved = base_path.resolve()
    return resolved == base_resolved or base_resolved in resolved.parents


def install_component(
    component: str, base_path: Path, force: bool = False, scope: str = "user"
) -> Tuple[int, int, int, List[str]]:
    """
    Install a single component.

    Args:
        component: Component name
        base_path: Base installation path
        force: Force reinstall

    Returns:
        Tuple of (installed_count, skipped_count, failed_count, failed_names)
    """
    source_dir = _get_source_dir(component)
    target_dir = _get_target_dir(component, base_path)

    if not source_dir.exists():
        return 0, 0, 1, [f"Source not found: {source_dir}"]

    target_dir.mkdir(parents=True, exist_ok=True)

    installed = 0
    skipped = 0
    failed = 0
    failed_names = []

    # Copy .md files (excluding README.md and filtered MCP docs)
    for source_file in source_dir.glob("*.md"):
        # Skip README files
        if source_file.stem.upper() == "README":
            continue

        target_file = target_dir / source_file.name
        if target_file.exists() and not force:
            skipped += 1
            continue
        try:
            if component == "agents":
                content = source_file.read_text(encoding="utf-8")
                target_file.write_text(
                    _rewrite_agent_memory_scope(content, scope),
                    encoding="utf-8",
                )
            else:
                shutil.copy2(source_file, target_file)
            installed += 1
        except Exception as e:
            failed += 1
            failed_names.append(f"{source_file.name}: {e}")

    # core/rules/ holds on-demand rule modules (Phase 2-1 core-lite split)
    # routed by context_loader — copy nested .md preserving layout.
    if component == "core":
        for source_file in source_dir.glob("rules/*.md"):
            if source_file.stem.upper() == "README":
                continue
            target_file = target_dir / "rules" / source_file.name
            target_file.parent.mkdir(parents=True, exist_ok=True)
            if target_file.exists() and not force:
                skipped += 1
                continue
            try:
                shutil.copy2(source_file, target_file)
                installed += 1
            except Exception as e:
                failed += 1
                failed_names.append(f"rules/{source_file.name}: {e}")

    # Directory components install one source subdirectory per unit, copied
    # whole: templates for /sc:init, skills for /sc-author and /sc-prompt.
    if component in DIRECTORY_COMPONENTS:
        for sub_dir in source_dir.iterdir():
            if not sub_dir.is_dir():
                continue
            if sub_dir.name.startswith(("_", ".")):
                continue
            target_sub = target_dir / sub_dir.name
            if target_sub.exists() and not target_sub.is_dir():
                failed += 1
                failed_names.append(
                    f"{sub_dir.name}: {target_sub} exists and is not a directory"
                )
                continue
            if target_sub.exists() and not force:
                skipped += 1
                continue
            try:
                if target_sub.exists():
                    if not _safe_target_path(target_sub, target_dir):
                        failed += 1
                        failed_names.append(f"{sub_dir.name}: symlink outside target")
                        continue
                    shutil.rmtree(target_sub)
                shutil.copytree(
                    sub_dir,
                    target_sub,
                    ignore=shutil.ignore_patterns(*DIRECTORY_IGNORE),
                )
                installed += 1
            except Exception as e:
                failed += 1
                failed_names.append(f"{sub_dir.name}: {e}")

    return installed, skipped, failed, failed_names


def install_claude_sc_md(base_path: Path, force: bool = False) -> Tuple[bool, str]:
    """
    Install CLAUDE_SC.md to ~/.claude/superclaude/

    Args:
        base_path: Base installation path
        force: Force reinstall

    Returns:
        Tuple of (success, message)
    """
    package_root = _get_package_root()
    source_file = package_root / "CLAUDE_SC.md"
    target_dir = base_path / "superclaude"
    target_file = target_dir / "CLAUDE_SC.md"

    if not source_file.exists():
        return False, f"CLAUDE_SC.md not found at {source_file}"

    target_dir.mkdir(parents=True, exist_ok=True)

    if target_file.exists() and not force:
        return True, "CLAUDE_SC.md already exists (use --force to reinstall)"

    try:
        shutil.copy2(source_file, target_file)
        return True, "CLAUDE_SC.md installed"
    except Exception as e:
        return False, f"Failed to install CLAUDE_SC.md: {e}"


def install_hooks(
    base_path: Path, force: bool = False, scope: str = "user"
) -> Tuple[int, int, List[str]]:
    """
    Install the hook registration.

    This function:
    1. Copies hooks/hooks.json to <base>/hooks/hooks.json, verbatim
    2. Merges its hooks into this scope's settings file

    Every command is ``superclaude hook <name>``. The console script resolves
    its own interpreter and its own copy of the package, so nothing here is
    rewritten per machine and a project-scope settings.json is the same bytes on
    every teammate's checkout. Earlier releases copied the scripts to
    ``<base>/superclaude/scripts/`` and baked the installer's interpreter and
    that directory into each command; a hook command no longer carries a path
    at any scope, so the worktree anchor question (which directory the command
    should name) no longer arises.

    Args:
        base_path: Base installation path
        force: Replace this scope's superclaude hook registrations
        scope: Installation scope ("user", "project", or "local")

    Returns:
        Tuple of (installed_count, failed_count, messages)
    """
    package_root = _get_package_root()
    hooks_source = package_root / "hooks"
    hooks_target = base_path / "hooks"

    installed = 0
    failed = 0
    messages = []

    messages.extend(_console_script_warnings())

    hooks_json_file = hooks_source / "hooks.json"
    if not hooks_json_file.exists():
        messages.append("hooks.json not found, skipping hooks configuration")
        return installed, failed, messages

    try:
        hooks_content = hooks_json_file.read_text(encoding="utf-8")
    except OSError as e:
        failed += 1
        messages.append(f"Failed to read hooks.json: {e}")
        return installed, failed, messages

    # 1. Copy hooks.json to <base>/hooks/hooks.json. Build output, not user
    # content: rewritten regardless of --force so the file on disk describes
    # the release that is installed. newline pinned: text mode would write CRLF
    # on Windows into a file project scope commits (atomic_write_json pins the
    # same for settings.json).
    try:
        hooks_target.mkdir(parents=True, exist_ok=True)
        with open(
            hooks_target / "hooks.json", "w", encoding="utf-8", newline="\n"
        ) as f:
            f.write(hooks_content)
        installed += 1
        messages.append("hooks.json installed")
    except OSError as e:
        failed += 1
        messages.append(f"Failed to install hooks.json: {e}")

    # 2. Merge hooks into the settings file (what Claude Code actually reads)
    try:
        hooks_config = json.loads(hooks_content)
        merge_success, merge_msg = merge_hooks_to_settings(
            base_path=base_path, hooks_config=hooks_config, scope=scope, force=force
        )

        if merge_success:
            installed += 1
            messages.append(f"✓ {merge_msg}")
        else:
            failed += 1
            messages.append(f"✗ {merge_msg}")
    except json.JSONDecodeError as e:
        failed += 1
        messages.append(f"Failed to parse hooks.json for merge: {e}")
    except OSError as e:
        failed += 1
        messages.append(f"Failed to merge hooks to settings.json: {e}")

    legacy_scripts = base_path / "superclaude" / "scripts"
    if legacy_scripts.is_dir():
        messages.append(_legacy_scripts_notice(legacy_scripts, base_path, scope))

    return installed, failed, messages


def _console_script_warnings() -> List[str]:
    """Warn when the `superclaude` Claude Code's hook shell will find cannot run hooks.

    Every registration is `superclaude hook <name>`, so the hooks work only where
    that shell resolves a console script of this release. The probe
    (install_paths.probe_console_script) searches this process's PATH minus the
    running interpreter's own bin — under `uv run` that is the project venv,
    which the user's shell sees only while activated — and asks the script it
    finds whether it has the `hook` subcommand and which version it is. Still a
    proxy: the hook shell inherits the launching shell's PATH (measured
    2026-09-05 on macOS; Windows unmeasured), not this process's.
    """
    problems = console_script_problems(probe_console_script())
    if not problems:
        return []
    return ["⚠️  " + ". ".join(problems) + "."]


def _registered_sc_commands(settings_file: Path) -> List[str]:
    """Commands of every superclaude-owned inner hook in a settings file."""
    hooks = _load_settings(settings_file).get("hooks", {})
    if not isinstance(hooks, dict):
        return []
    return [
        hook.get("command", "")
        for array in hooks.values()
        if isinstance(array, list)
        for entry in array
        if isinstance(entry, dict) and is_superclaude_hook(entry)
        for hook in _split_entry(entry)[0]
    ]


def _legacy_scripts_notice(legacy_scripts: Path, base_path: Path, scope: str) -> str:
    """What to tell the user about script copies a previous release installed.

    Never removed by the installer. Whether a running Claude Code session keeps
    its start-of-session hook commands or reloads a rewritten settings file is
    version-dependent (observed to reload, 2026-09-05), a registration a
    non-force install left in legacy form (a hook this release no longer ships)
    still runs these files, and python's "can't open file" is exit 2, the
    blocking code on PreToolUse and Stop — deleting them can block every tool
    call in a live session. Which advice is right depends on the settings file
    just written: while any registration still names the copies, telling the
    user to delete them would turn a working install into a blocked one.
    """
    settings_file = base_path / settings_filename(scope)
    still_used = sum(
        1
        for cmd in _registered_sc_commands(settings_file)
        if is_legacy_hook_command(cmd)
    )
    if still_used:
        return (
            f"ℹ️  {still_used} registration(s) in {settings_file.name} still run the "
            f"script copies under {legacy_scripts} — do not remove that directory; "
            f"{scope_command('update', scope, base_path)} rewrites every "
            "registration to `superclaude hook <name>`."
        )
    return (
        f"ℹ️  {legacy_scripts} holds script copies from a release whose hooks ran "
        "them directly; hooks now run `superclaude hook <name>`. Left in place for "
        "sessions still on the previous registration — remove it after restarting "
        "Claude Code."
    )


def install_all(
    base_path: Path, force: bool = False, scope: str = "user"
) -> Tuple[bool, str]:
    """
    Install all superclaude components.

    Args:
        base_path: Base installation path
        force: Force reinstall if components exist
        scope: Installation scope ("user", "project", or "local")

    Returns:
        Tuple of (success: bool, message: str)
    """
    refusal = preflight_inputs(base_path, scope)
    if refusal:
        return False, refusal

    conflict = find_agent_memory_conflict(base_path, scope, force)
    if conflict:
        return False, conflict

    messages = []
    if scope == "user":
        messages.extend(config_dir_notices())
    # Read before the agents are rewritten below.
    memory_moves = agent_memory_move_notice(base_path, scope) if force else None
    total_installed = 0
    total_skipped = 0
    total_failed = 0

    # Agents are rewritten to this scope's `memory:` value below; the store that
    # rewrite names has to exist for it to mean anything.
    try:
        ensure_agent_memory_dir(base_path, scope)
    except OSError as e:
        total_failed += 1
        messages.append(f"❌ Agent memory store: {e}")

    # Upgrade path: drop skills a pre-removal release installed. Uninstall prunes
    # them too, but nobody upgrading runs uninstall, and leaving them means the
    # auto-invocable ones keep firing with no source left to explain them. Only
    # the files superclaude shipped go; one the user added or edited stays.
    stale_skills = find_legacy_skills(base_path)
    if stale_skills:
        # A skill already reduced to the user's files no longer matches, so its
        # Kept line is said now or never, even when a later skill fails.
        notices = []
        try:
            for d in stale_skills:
                kept = remove_legacy_skill(d)
                if kept:
                    notices.append(f"   {kept_skill_files_notice(d, kept)}")
            messages.append(
                f"🧹 Removed {len(stale_skills)} skill(s) from a pre-removal release"
            )
        except OSError as e:
            total_failed += 1
            messages.append(f"❌ Legacy skill cleanup: {e}")
        finally:
            messages.extend(notices)

    # Same upgrade path for files a release stopped shipping.
    unshipped = find_unshipped(base_path)
    if unshipped:
        try:
            for p in unshipped:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
            messages.append(
                f"🧹 Removed {len(unshipped)} file(s) this release no longer ships"
            )
        except OSError as e:
            total_failed += 1
            messages.append(f"❌ Unshipped file cleanup: {e}")
    users_commands = find_unshipped_commands(base_path)
    if users_commands:
        messages.append(
            f"ℹ️  Kept {len(users_commands)} file(s) in commands/sc not shipped by "
            "SuperClaude (yours to keep or delete):"
        )
        messages.extend(f"   {p}" for p in users_commands)

    # Install each component
    for component, (_, _, description) in COMPONENTS.items():
        installed, skipped, failed, failed_names = install_component(
            component, base_path, force, scope
        )

        total_installed += installed
        total_skipped += skipped
        total_failed += failed

        if installed > 0:
            messages.append(f"✅ {description}: {installed} installed")
        if skipped > 0:
            messages.append(f"⏭️  {description}: {skipped} skipped")
        if failed > 0:
            messages.append(f"❌ {description}: {failed} failed")
            for name in failed_names:
                messages.append(f"   - {name}")
        if component == "agents" and memory_moves:
            messages.append(f"   {memory_moves}")

    # Install the hook registration
    hooks_installed, hooks_failed, hooks_messages = install_hooks(
        base_path, force, scope
    )
    total_installed += hooks_installed
    total_failed += hooks_failed

    if hooks_installed > 0:
        messages.append(f"✅ Hook registration: {hooks_installed} installed")
    if hooks_failed > 0:
        messages.append(f"❌ Hook registration: {hooks_failed} failed")
    for msg in hooks_messages:
        messages.append(f"   {msg}")

    # Install CLAUDE_SC.md
    success, msg = install_claude_sc_md(base_path, force)
    messages.append(f"{'✅' if success else '❌'} {msg}")
    if not success:
        total_failed += 1

    # Check and update CLAUDE.md import (CLAUDE.local.md for local scope)
    messages.append("")
    has_import, check_msg = check_claude_md_import(base_path, scope=scope)
    if has_import:
        messages.append(f"✅ {check_msg}")
    else:
        update_success, update_msg = update_claude_md_import(base_path, scope=scope)
        if update_success:
            messages.append(f"✅ {update_msg}")
        else:
            # Counted, not merely warned: without the import the framework is
            # installed and inert, which is the state the summary would
            # otherwise call a success.
            total_failed += 1
            messages.append(f"⚠️  {update_msg}")
            messages.append(f"   Add manually: {CLAUDE_SC_IMPORT}")

    # Add the .git/info/exclude block (per-clone, not shared via the team
    # .gitignore). CC doesn't auto-ignore agents/skills/etc., so we manage the
    # per-clone exclude ourselves. Local scope excludes everything it installs;
    # project scope only the files that cannot be shared — see
    # install_git_exclude._collect_entries.
    if scope in ("local", "project"):
        project_root = base_path.parent
        gi_ok, gi_msg = add_git_exclude(project_root, scope)
        messages.append(f"{'✅' if gi_ok else '⚠️ '} {gi_msg}")
        # Project scope stopped excluding the registration so the team can
        # commit it, but a team-level .gitignore (this very repository carries
        # `.claude/settings.json`) or a global excludes file can still hide it —
        # silently, with install reporting success. Tracked files are never
        # reported, so an already-committed registration stays quiet.
        if scope == "project":
            for source, line, path in find_team_ignores(
                project_root, [".claude/settings.json", ".claude/hooks/hooks.json"]
            ):
                messages.append(
                    f"⚠️  {source}:{line} ignores {path} — project scope commits the "
                    "hook registration, and this rule keeps it out of the team's "
                    "history; remove the rule, or use --scope local for a personal "
                    "install"
                )
        if not gi_ok:
            total_failed += 1

    # Summary
    messages.append("")
    messages.append(
        f"📊 Summary: {total_installed} installed, {total_skipped} skipped, {total_failed} failed"
    )
    messages.append(f"📁 Installation directory: {base_path}")

    # Skip-if-exists stays (Q3); what it kept that differs from this release is
    # reported, so a non-force upgrade cannot pass for a current install.
    if not force:
        from .verify_drift import verify_drift

        drifted = verify_drift(base_path)["total_drifted"]
        if drifted:
            messages.append(
                f"\nℹ️  {drifted} installed file(s) differ from this release and "
                "were kept: a non-force install skips files that exist. Run "
                f"{scope_command('update', scope, base_path)} to refresh them (it "
                "replaces local edits to superclaude's files)."
            )
        memory = agent_memory_advisory(base_path, scope)
        if memory:
            messages.append(memory)

    messages.append("\n🔄 Restart Claude Code to use the new components")

    overall_success = total_failed == 0
    return overall_success, "\n".join(messages)
