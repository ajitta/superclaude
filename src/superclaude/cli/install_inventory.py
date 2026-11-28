"""
Listing & Uninstallation for superclaude

Handles listing available/installed components and full uninstallation.
"""

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from superclaude.utils import settings_filename

from .install_paths import (
    COMPONENTS,
    DIRECTORY_COMPONENTS,
    SHARED_TARGET_COMPONENTS,
    _get_package_root,
    _get_source_dir,
    _get_target_dir,
    dir_names,
    find_legacy_skills,
    find_retired_agents,
    get_base_path,
    kept_skill_files_notice,
    legacy_skill_files,
    md_names,
    remove_legacy_skill,
    shipped_command_files,
    shipped_md_names,
    shipped_names,
)
from .install_settings import (
    _hook_script_id,
    _load_settings,
    _split_entry,
    has_sc_import_line,
    remove_claude_md_import,
    uninstall_hooks_from_settings,
)


def list_available_commands() -> List[str]:
    """
    List all available commands.

    Returns:
        List of command names
    """
    return sorted(Path(n).stem for n in md_names(_get_source_dir("commands")))


def list_installed_commands(base_path: Path) -> List[str]:
    """
    List installed commands.

    Args:
        base_path: Base installation path

    Returns:
        List of installed command names
    """
    return sorted(Path(n).stem for n in md_names(base_path / "commands" / "sc"))


def _hook_identity_counts(hooks_section: dict, superclaude_only: bool) -> Counter:
    """Count hook registrations by (event, script, entry point).

    The matcher is deliberately out of the key: it is the user's to edit, and a
    narrowed matcher is still the same hook wired to the same script.
    """
    counts: Counter = Counter()
    for event, array in hooks_section.items():
        if not isinstance(array, list):
            continue
        for entry in array:
            if superclaude_only:
                inner, _user = _split_entry(entry)
            else:
                inner = entry.get("hooks", [])
            for hook in inner:
                script, subcommand = _hook_script_id(hook)
                counts[(event, script, subcommand)] += 1
    return counts


def _hook_registration_report(hooks_json: Path, settings_file: Path) -> Dict[str, int]:
    """Compare shipped hook identities against registered ones.

    Counting each side and comparing the two integers said `14/14 ✅` for
    fourteen obsolete registrations — the row certified an install whose
    settings pointed at scripts the release no longer ships. Identity is the
    only comparison that answers the question the row claims to answer.
    """
    shipped: Counter = Counter()
    if hooks_json.exists():
        try:
            config = json.loads(hooks_json.read_text(encoding="utf-8"))
            shipped = _hook_identity_counts(config.get("hooks", {}), False)
        except (json.JSONDecodeError, OSError):
            shipped = Counter()

    registered = _hook_identity_counts(
        _load_settings(settings_file).get("hooks", {}), True
    )

    matched = sum(min(count, registered[key]) for key, count in shipped.items())
    missing = sum(max(0, count - registered[key]) for key, count in shipped.items())
    duplicate = sum(max(0, registered[key] - count) for key, count in shipped.items())
    obsolete = sum(count for key, count in registered.items() if key not in shipped)

    return {
        "shipped": sum(shipped.values()),
        "matched": matched,
        "missing": missing,
        "duplicate": duplicate,
        "obsolete": obsolete,
    }


def list_all_components(
    base_path: Path, scope: str = "user"
) -> Dict[str, Dict[str, Any]]:
    """
    List all components with their installation status.

    Args:
        base_path: Base installation path
        scope: Installation scope, which decides whether hook registrations are
            read from settings.json or settings.local.json

    Returns:
        Dict with component info and status
    """
    result = {}
    package_root = _get_package_root()

    # Regular components
    for component, (_, _, description) in COMPONENTS.items():
        source_dir = _get_source_dir(component)
        target_dir = _get_target_dir(component, base_path)

        # Count source files (excluding README.md and __init__.py).
        # Directory components install per subdirectory (copytree), so count
        # subdirectories — not top-level *.md, which they have none of.
        #
        # Both sides are counted by *name*, and the installed side is the
        # intersection with the source, so a directory superclaude does not ship
        # is never counted as installed.
        if component in DIRECTORY_COMPONENTS:
            source_names = dir_names(source_dir)
            installed_count = sum(
                1 for name in source_names if (target_dir / name).is_dir()
            )
        else:
            source_names = shipped_md_names(component)
            installed_count = sum(
                1 for name in source_names if (target_dir / name).is_file()
            )
        source_count = len(source_names)

        result[component] = {
            "description": description,
            "target_path": str(target_dir),
            "available": source_count,
            "installed": installed_count,
        }

    # Hooks configuration (now in .claude/hooks/hooks.json)
    hooks_source = package_root / "hooks"
    hooks_target = base_path / "hooks"
    hooks_json_installed = (hooks_target / "hooks.json").exists()

    result["hooks"] = {
        "description": "Hook configuration",
        "target_path": str(hooks_target),
        "available": 1 if (hooks_source / "hooks.json").exists() else 0,
        "installed": 1 if hooks_json_installed else 0,
    }

    # The row above only says hooks.json arrived. Claude Code runs what is in
    # settings.json, and a non-force install used to leave that frozen while the
    # content kept updating — so the install read as current while a shipped hook
    # never fired. This row is the one that shows it.
    settings_file = base_path / settings_filename(scope)
    report = _hook_registration_report(hooks_source / "hooks.json", settings_file)
    result["hooks_registered"] = {
        "description": "Hooks registered in settings",
        "target_path": str(settings_file),
        "available": report["shipped"],
        "installed": report["matched"],
        "missing": report["missing"],
        "obsolete": report["obsolete"],
        "duplicate": report["duplicate"],
    }

    return result


def _uninstall_shared_component(
    component: str, base_path: Path, dry_run: bool
) -> Tuple[int, int, int, List[str]]:
    """Remove a component's shipped entries from a directory the user also writes to.

    ``agents/``, ``output-styles/`` and ``skills/`` are Claude Code's own content
    directories: the user's own agents, styles and skills, and other tools'
    skills, sit next to what superclaude installed, so only the names this
    release ships are removed (files, or whole directories for skills), and the
    directory goes only once it is empty.

    Returns:
        Tuple of (removed_count, skipped_count, failed_count, messages)
    """
    target_dir = _get_target_dir(component, base_path)
    label = COMPONENTS[component][1]  # the directory name: agents, output-styles
    if not target_dir.exists():
        return 0, 1, 0, [f"⏭️  Not found: {target_dir}/"]

    is_dir = component in DIRECTORY_COMPONENTS
    present = [
        target_dir / name
        for name in sorted(shipped_names(component))
        if (target_dir / name).is_dir() == is_dir and (target_dir / name).exists()
    ]
    kind = "dir(s)" if is_dir else "file(s)"
    if not present:
        return 0, 1, 0, [f"⏭️  No SC {label} found in: {target_dir}/"]

    if dry_run:
        return (
            1,
            0,
            0,
            [
                f"[DRY-RUN] Would remove: {len(present)} SC {label} {kind} "
                f"from {target_dir}/"
            ],
        )
    try:
        for entry in present:
            if is_dir:
                shutil.rmtree(entry)
            else:
                entry.unlink()
        if not any(target_dir.iterdir()):
            target_dir.rmdir()
            return 1, 0, 0, [f"✅ Removed: {target_dir}/ (empty after SC cleanup)"]
        return (
            1,
            0,
            0,
            [
                f"✅ Removed: {len(present)} SC {label} {kind} from {target_dir}/ "
                "(preserved non-SC files)"
            ],
        )
    except OSError as e:
        return 0, 0, 1, [f"❌ Failed to remove SC {label} from {target_dir}/: {e}"]


def uninstall_all(
    base_path: Optional[Path] = None,
    scope: str = "user",
    dry_run: bool = False,
    keep_settings: bool = False,
    keep_mcp: bool = True,
) -> Tuple[bool, str]:
    """
    Uninstall all superclaude components.

    This function removes:
    1. .claude/superclaude/ directory (entire directory) and commands/sc/
    2. The shipped files in agents/ and output-styles/ (user files preserved)
    3. .claude/hooks/hooks.json file, and the agent memory store while empty
    4. superclaude hooks from settings.json (preserves user hooks; a file left
       empty is deleted)
    5. @superclaude import from CLAUDE.md (a file left with only the heading
       install wrote is deleted)
    6. MCP servers registered by superclaude at the given scope
       (scope-aware; user-added servers are preserved)

    Args:
        base_path: Installation base path (default: ~/.claude or ./.claude based on scope)
        scope: Installation scope ("user", "project", or "local")
        dry_run: If True, only show what would be removed
        keep_settings: If True, don't modify settings.json hooks
        keep_mcp: If True (default), don't remove MCP server registrations.
            MCP servers are a shared CC resource — other tools/agents may
            rely on them, so we preserve them by default. Pass False (via
            `uninstall --remove-mcp`) to also clean superclaude-registered
            servers at this scope.

    Returns:
        Tuple of (success: bool, message: str)
    """
    if base_path is None:
        base_path = get_base_path(scope)

    # Every input is read before the first delete: steps 1-5a delete content,
    # and a settings or CLAUDE file that step 6 or 7 then cannot read left the
    # hooks registered and the import pointing at deleted files.
    from .install_components import preflight_inputs

    refusal = preflight_inputs(base_path, scope, settings=not keep_settings)
    if refusal:
        return False, refusal
    if not keep_mcp:
        from .install_mcp import claude_cli_missing

        missing = claude_cli_missing()
        if missing:
            return False, f"❌ Nothing was changed: {missing}"

    messages = []
    removed = 0
    skipped = 0
    failed = 0

    # 1. Remove .claude/superclaude/ directory
    superclaude_dir = base_path / "superclaude"
    if superclaude_dir.exists():
        if dry_run:
            # Count items for dry-run display
            item_count = sum(1 for _ in superclaude_dir.rglob("*") if _.is_file())
            messages.append(
                f"[DRY-RUN] Would remove: {superclaude_dir}/ ({item_count} files)"
            )
            removed += 1
        else:
            try:
                shutil.rmtree(superclaude_dir)
                messages.append(f"✅ Removed: {superclaude_dir}/")
                removed += 1
            except Exception as e:
                messages.append(f"❌ Failed to remove {superclaude_dir}/: {e}")
                failed += 1
    else:
        messages.append(f"⏭️  Not found: {superclaude_dir}/")
        skipped += 1

    # 2. Remove from .claude/commands/sc/ the command files a release shipped
    #    (this one's and RETIRED_COMMAND_FILES). Anything else there is the
    #    user's, as install and verify-drift treat it: it stays and is named,
    #    and the directory goes only once empty.
    commands_sc_dir = base_path / "commands" / "sc"
    if commands_sc_dir.is_dir():
        try:
            entries = sorted(commands_sc_dir.iterdir())
        except OSError as e:
            entries = None
            messages.append(f"❌ Failed to read {commands_sc_dir}/: {e}")
            failed += 1
        if entries is not None:
            to_remove = shipped_command_files(commands_sc_dir)
            users_files = [p for p in entries if p not in to_remove]
            prefix = "[DRY-RUN] Would keep" if dry_run else "ℹ️  Kept"
            kept_lines = [
                f"{prefix} {len(users_files)} file(s) or folder(s) in "
                f"{commands_sc_dir} not shipped by SuperClaude (yours to keep "
                "or delete):",
                *(f"   {p}/" if p.is_dir() else f"   {p}" for p in users_files),
            ]
            if not to_remove and users_files:
                # Nothing of ours left: a repeat uninstall has nothing to do here.
                messages.append(f"⏭️  No SC command files in {commands_sc_dir}/")
                messages.extend(kept_lines)
                skipped += 1
            elif dry_run:
                messages.append(
                    f"[DRY-RUN] Would remove: {len(to_remove)} SC command file(s) "
                    f"from {commands_sc_dir}/"
                )
                messages.extend(kept_lines if users_files else [])
                removed += 1
            else:
                try:
                    for p in to_remove:
                        p.unlink()
                    if users_files:
                        messages.append(
                            f"✅ Removed: {len(to_remove)} SC command file(s) "
                            f"from {commands_sc_dir}/"
                        )
                        messages.extend(kept_lines)
                    else:
                        commands_sc_dir.rmdir()
                        commands_parent = commands_sc_dir.parent
                        if not any(commands_parent.iterdir()):
                            commands_parent.rmdir()
                            messages.append(
                                f"✅ Removed: {commands_sc_dir}/ "
                                f"(and empty {commands_parent.name}/)"
                            )
                        else:
                            messages.append(f"✅ Removed: {commands_sc_dir}/")
                    removed += 1
                except OSError as e:
                    messages.append(f"❌ Failed to remove {commands_sc_dir}/: {e}")
                    failed += 1
    else:
        messages.append(f"⏭️  Not found: {commands_sc_dir}/")
        skipped += 1

    # 3. Remove shipped files from the directories Claude Code shares with the
    #    user's own content (agents/, output-styles/, skills/); user-added
    #    entries stay.
    for component in SHARED_TARGET_COMPONENTS:
        c_removed, c_skipped, c_failed, c_messages = _uninstall_shared_component(
            component, base_path, dry_run
        )
        removed += c_removed
        skipped += c_skipped
        failed += c_failed
        messages.extend(c_messages)

    # 4. Remove skills a pre-removal release installed (install prunes them too)
    stale = find_legacy_skills(base_path)
    if stale:
        if dry_run:
            messages.append(
                f"[DRY-RUN] Would remove: {len(stale)} skill(s) from a pre-removal release"
            )
            try:
                for d in stale:
                    kept = len(legacy_skill_files(d)[1])
                    if kept:
                        messages.append(
                            f"[DRY-RUN] Would keep {kept} file(s) in {d}: superclaude "
                            "did not ship them (you added or edited them there)"
                        )
            except OSError as e:
                messages.append(f"❌ Failed to read legacy skills: {e}")
                failed += 1
            removed += 1
        else:
            # Kept lines go out even when a later skill fails: one already
            # reduced to the user's files is never matched again.
            notices = []
            try:
                for d in stale:
                    kept = remove_legacy_skill(d)
                    if kept:
                        notices.append(kept_skill_files_notice(d, kept))
                messages.append(
                    f"✅ Removed: {len(stale)} skill(s) from a pre-removal release "
                    f"(preserved non-superclaude skills)"
                )
                removed += 1
            except OSError as e:
                messages.append(f"❌ Failed to remove legacy skills: {e}")
                failed += 1
            finally:
                messages.extend(notices)
    else:
        messages.append("⏭️  No skills from a pre-removal release found")
        skipped += 1

    # 4a. Agents a later release removed: step 3 removes only shipped names
    #     (install prunes them too)
    retired = find_retired_agents(base_path)
    if retired:
        if dry_run:
            messages.append(
                f"[DRY-RUN] Would remove: {len(retired)} agent(s) a release removed"
            )
        else:
            try:
                for f in retired:
                    f.unlink()
                messages.append(
                    f"✅ Removed: {len(retired)} agent(s) a release removed"
                )
            except OSError as e:
                messages.append(f"❌ Failed to remove retired agents: {e}")
                failed += 1
        removed += 1

    # 5. Remove .claude/hooks/hooks.json file
    hooks_json = base_path / "hooks" / "hooks.json"
    if hooks_json.exists():
        if dry_run:
            messages.append(f"[DRY-RUN] Would remove: {hooks_json}")
            removed += 1
        else:
            try:
                hooks_json.unlink()
                messages.append(f"✅ Removed: {hooks_json}")
                removed += 1
                # Remove hooks directory if empty
                hooks_dir = base_path / "hooks"
                if hooks_dir.exists() and not any(hooks_dir.iterdir()):
                    hooks_dir.rmdir()
            except Exception as e:
                messages.append(f"❌ Failed to remove {hooks_json}: {e}")
                failed += 1
    else:
        messages.append(f"⏭️  Not found: {hooks_json}")
        skipped += 1

    # 5a. Remove the hook state directory (context dedup cache,
    # MCP fallback log, loop_guard counters). Every runtime path resolves through
    # superclaude.utils.hook_state_dir, so this one rmtree covers all of it — see
    # the two-class rule in that module's docstring.
    state_dir = base_path / ".superclaude_hooks"
    if state_dir.exists():
        if dry_run:
            messages.append(f"[DRY-RUN] Would remove: {state_dir}")
            removed += 1
        else:
            try:
                shutil.rmtree(state_dir)
                messages.append(f"✅ Removed: {state_dir}")
                removed += 1
            except Exception as e:
                messages.append(f"❌ Failed to remove {state_dir}: {e}")
                failed += 1

    # 5b. The agent memory store install creates: removed only while empty, since
    #     what agents saved there is the user's. Local scope's store loses its
    #     exclude in step 8, so a store left behind is about to show up in git.
    from .install_components import _AGENT_MEMORY_DIRS

    memory_dir = base_path / _AGENT_MEMORY_DIRS[scope]
    if memory_dir.is_dir() and not any(memory_dir.iterdir()):
        if dry_run:
            messages.append(f"[DRY-RUN] Would remove empty: {memory_dir}/")
        else:
            try:
                memory_dir.rmdir()
                messages.append(f"✅ Removed empty: {memory_dir}/")
            except OSError as e:
                messages.append(f"❌ Failed to remove {memory_dir}/: {e}")
                failed += 1
    elif memory_dir.is_dir() and scope == "local":
        from .install_git_exclude import _resolve_git_exclude_file

        if _resolve_git_exclude_file(base_path.parent) is not None:
            messages.append(
                f"⚠️  {memory_dir}/ holds agent memory and is kept, but the "
                "exclude block that kept it out of git goes with this uninstall: "
                "git now sees it as untracked. Delete it, or keep it out of "
                "commits."
            )

    # 6. Remove superclaude hooks from settings file (preserve user hooks)
    filename = settings_filename(scope)
    if keep_settings:
        messages.append(f"⏭️  Skipped: {filename} hooks (--keep-settings)")
        skipped += 1
    else:
        if dry_run:
            settings_file = base_path / filename
            if settings_file.exists():
                settings = _load_settings(settings_file)
                if "hooks" in settings:
                    # Inner hooks, matching what the rest of the CLI calls a
                    # hook — counting entries under-reported what uninstall
                    # actually removes.
                    sc_hook_count = sum(
                        len(_split_entry(entry)[0])
                        for hook_array in settings["hooks"].values()
                        if isinstance(hook_array, list)
                        for entry in hook_array
                    )
                    if sc_hook_count > 0:
                        messages.append(
                            f"[DRY-RUN] Would remove {sc_hook_count} superclaude hooks from {filename}"
                        )
                        removed += 1
                    else:
                        messages.append(f"⏭️  No superclaude hooks in {filename}")
                        skipped += 1
                else:
                    messages.append(f"⏭️  No hooks section in {filename}")
                    skipped += 1
            else:
                messages.append(f"⏭️  No {filename} found")
                skipped += 1
        else:
            success, msg = uninstall_hooks_from_settings(base_path, scope=scope)
            if success:
                messages.append(f"✅ {msg}")
                removed += 1
            else:
                messages.append(f"❌ {msg}")
                failed += 1

    # 7. Remove @superclaude import from CLAUDE.md (or CLAUDE.local.md for local scope)
    if scope == "local":
        claude_md_target = base_path.parent / "CLAUDE.local.md"
    else:
        claude_md_target = base_path / "CLAUDE.md"
    claude_md_label = claude_md_target.name

    if dry_run:
        if claude_md_target.exists():
            content = claude_md_target.read_text(encoding="utf-8")
            if has_sc_import_line(content):
                messages.append(
                    f"[DRY-RUN] Would remove superclaude import from {claude_md_label}"
                )
                removed += 1
            else:
                messages.append(f"⏭️  No superclaude import in {claude_md_label}")
                skipped += 1
        else:
            messages.append(f"⏭️  No {claude_md_label} found")
            skipped += 1
    else:
        success, msg = remove_claude_md_import(base_path, scope=scope)
        if success:
            messages.append(f"✅ {msg}")
            removed += 1
        else:
            messages.append(f"❌ {msg}")
            failed += 1

    # 8. Remove the .git/info/exclude block for the scopes that write one
    #    (and migrate any legacy block from .gitignore for backward-compat)
    if scope in ("local", "project"):
        project_root = base_path.parent
        if dry_run:
            from .install_git_exclude import (
                has_exclude_block,
                has_legacy_gitignore_block,
            )

            in_exclude = has_exclude_block(project_root)
            in_legacy = has_legacy_gitignore_block(project_root)
            if in_exclude or in_legacy:
                locations = []
                if in_exclude:
                    locations.append(".git/info/exclude")
                if in_legacy:
                    locations.append(".gitignore (legacy)")
                messages.append(
                    f"[DRY-RUN] Would remove SC block from {', '.join(locations)}"
                )
                removed += 1
            else:
                messages.append(f"⏭️  No SC block found in {project_root}")
                skipped += 1
        else:
            from .install_git_exclude import remove_git_exclude

            gi_ok, gi_msg = remove_git_exclude(project_root)
            messages.append(f"{'✅' if gi_ok else '❌'} {gi_msg}")
            if gi_ok:
                removed += 1
            else:
                failed += 1

    # 9. Remove superclaude-registered MCP servers (scope-aware, preserves user servers)
    if keep_mcp:
        messages.append(
            "⏭️  Skipped: MCP server cleanup (default; pass --remove-mcp to clean)"
        )
        skipped += 1
    else:
        from .install_mcp import uninstall_mcp_servers

        mcp_root = base_path.parent if scope in ("project", "local") else None
        mcp_removed, mcp_skipped, mcp_failed, mcp_messages = uninstall_mcp_servers(
            scope=scope,
            project_root=mcp_root,
            dry_run=dry_run,
        )
        messages.extend(mcp_messages)
        if mcp_removed == 0 and mcp_failed == 0:
            messages.append(f"⏭️  No superclaude MCP servers at {scope} scope")
            skipped += 1
        else:
            removed += mcp_removed
            failed += mcp_failed

    # 10. For project/local scope: rmdir empty .claude/ if nothing else remains
    if not dry_run and scope in ("project", "local"):
        if base_path.exists() and not any(base_path.iterdir()):
            try:
                base_path.rmdir()
                messages.append(f"✅ Removed empty: {base_path}/")
            except OSError:
                pass

    # Summary
    messages.append("")
    if dry_run:
        messages.append(
            f"📊 Summary (DRY-RUN): {removed} would be removed, {skipped} not found/skipped"
        )
        messages.append("\n💡 Run without --dry-run to actually remove components")
    else:
        messages.append(
            f"📊 Summary: {removed} removed, {skipped} skipped, {failed} failed"
        )
        messages.append(f"📁 Uninstall directory: {base_path}")

        if failed == 0 and removed > 0:
            messages.append("\n🔄 Restart Claude Code to complete the uninstall")

    overall_success = failed == 0
    return overall_success, "\n".join(messages)
