"""
Drift Detection for superclaude Installation

Compares source files against installed files to detect drift
(content mismatches, missing files, extra files).

Coverage boundary: component *.md files (COMPONENTS, incl. core/rules/),
every file under each shipped directory of a directory component (templates,
skills) and CLAUDE_SC.md. The merged hooks.json is NOT drift-checked. In the
directories Claude Code shares with the user (agents/, output-styles/,
skills/) only names superclaude shipped count: a retired agent name is EXTRA, a
retired skill directory RETIRED while its SKILL.md is superclaude's (install
then removes its shipped files; what it keeps is the user's, not drift),
anything else is not ours. In commands/sc a retired command name is EXTRA; a
.md no release shipped is the user's (install keeps it), listed apart as
`not_shipped`, not drift.
Restated for the user in the `superclaude verify-drift` help text; keep the
two in step.
"""

from collections import Counter
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Dict, Optional

from .install_paths import (
    COMPONENTS,
    DIRECTORY_COMPONENTS,
    DIRECTORY_IGNORE,
    SHARED_TARGET_COMPONENTS,
    _get_package_root,
    _get_source_dir,
    _get_target_dir,
    dir_names,
    find_legacy_skills,
    find_retired_agents,
    find_unshipped_commands,
    md_names,
    scope_command,
)

# File status constants
OK = "OK"
MISSING = "MISSING"  # In source but not in target
DRIFTED = "DRIFTED"  # Content mismatch
EXTRA = "EXTRA"  # In target but not in source
RETIRED = "RETIRED"  # A retired skill directory still holding superclaude's files

# The files in a shared directory that a release shipped and this one does
# not, holding superclaude's text: the only unshipped files there that are ours.
_RETIRED_FILES = {"agents": find_retired_agents}


def _compare_files(source: Path, target: Path) -> str:
    """Compare two files by content. Returns status string."""
    if not target.exists():
        return MISSING
    try:
        source_content = source.read_text(encoding="utf-8")
        target_content = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return DRIFTED
    return OK if source_content == target_content else DRIFTED


def _compare_agent_with_scope_rewrite(source: Path, target: Path) -> str:
    """Re-compare an agent file accepting install-time memory-scope rewrites.

    Install rewrites agent frontmatter `memory: project` to the install scope
    (user/local); a raw compare would report every agent as DRIFTED on a clean
    non-project-scope install. The base path alone cannot tell user from local
    scope, so any valid scope variant counts as clean.
    """
    from .install_components import _rewrite_agent_memory_scope

    try:
        source_content = source.read_text(encoding="utf-8")
        target_content = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return DRIFTED
    for scope in ("user", "local"):
        if _rewrite_agent_memory_scope(source_content, scope) == target_content:
            return OK
    return DRIFTED


def _check_component(component: str, base_path: Path) -> Dict[str, str]:
    """Check a single component for drift. Returns {filename: status}."""
    source_dir = _get_source_dir(component)
    target_dir = _get_target_dir(component, base_path)
    results: Dict[str, str] = {}

    if not source_dir.exists():
        return results

    if component in DIRECTORY_COMPONENTS:
        results = _check_directory_component(source_dir, target_dir)
        if component == "skills":
            for skill_dir in find_legacy_skills(base_path):
                results[f"{skill_dir.name}/"] = RETIRED
        return results

    # Standard components: compare .md files (skip README)
    source_files = md_names(source_dir)

    for filename in sorted(source_files):
        source_file = source_dir / filename
        target_file = target_dir / filename
        status = _compare_files(source_file, target_file)
        if component == "agents" and status == DRIFTED:
            # Install rewrites `memory: project` to the install scope
            status = _compare_agent_with_scope_rewrite(source_file, target_file)
        results[filename] = status

    # Check for extra files in target. A shared directory holds the user's own
    # files too; marking them EXTRA made verify-drift fail on every clean install.
    extra = md_names(target_dir) - source_files
    if component in SHARED_TARGET_COMPONENTS:
        retired = _RETIRED_FILES.get(component)
        extra &= {p.name for p in retired(base_path)} if retired else set()
    if component == "commands":
        extra -= {p.name for p in find_unshipped_commands(base_path)}
    for filename in sorted(extra):
        results[filename] = EXTRA

    # core/rules/ nested modules (Phase 2-1 core-lite split) — compare
    # with rules/ key prefix so module drift is not silently invisible.
    if component == "core":
        rules_src = source_dir / "rules"
        rules_tgt = target_dir / "rules"
        src_rules = md_names(rules_src)
        for filename in sorted(src_rules):
            results[f"rules/{filename}"] = _compare_files(
                rules_src / filename, rules_tgt / filename
            )
        for filename in sorted(md_names(rules_tgt) - src_rules):
            results[f"rules/{filename}"] = EXTRA

    return results


def _files_under(root: Path) -> set:
    """Relative posix paths of the files under root that install would copy."""
    if not root.is_dir():
        return set()
    found = set()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(fnmatch(part, pat) for part in rel.parts for pat in DIRECTORY_IGNORE):
            continue
        found.add(rel.as_posix())
    return found


def _check_directory_component(source_dir: Path, target_dir: Path) -> Dict[str, str]:
    """Compare each shipped subdirectory file by file, keyed `<dir>/<path>`.

    EXTRA is looked for only inside the shipped directories: the target may be
    shared (`.claude/skills/`), and anything else there belongs to someone else.
    """
    results = {}
    for name in sorted(dir_names(source_dir)):
        source_files = _files_under(source_dir / name)
        target_files = _files_under(target_dir / name)
        for rel in sorted(source_files):
            results[f"{name}/{rel}"] = _compare_files(
                source_dir / name / rel, target_dir / name / rel
            )
        for rel in sorted(target_files - source_files):
            results[f"{name}/{rel}"] = EXTRA
    return results


def _check_claude_sc_md(base_path: Path) -> str:
    """Check CLAUDE_SC.md specifically."""
    package_root = _get_package_root()
    source = package_root / "CLAUDE_SC.md"
    target = base_path / "superclaude" / "CLAUDE_SC.md"

    if not source.exists():
        return MISSING
    return _compare_files(source, target)


def verify_drift(base_path: Path, verbose: bool = False) -> Dict[str, Any]:
    """
    Compare source vs installed files for each component.

    Args:
        base_path: Installation base path (e.g., ~/.claude)
        verbose: Include per-file details

    Returns:
        Dict with drift results per component and totals.
    """
    components = {}
    totals: Counter = Counter()

    for component in COMPONENTS:
        file_results = _check_component(component, base_path)
        counts = Counter(file_results.values())
        components[component] = {
            "ok": counts[OK],
            "drifted": counts[DRIFTED],
            "missing": counts[MISSING],
            "extra": counts[EXTRA],
            "retired": counts[RETIRED],
            "files": file_results if verbose else {},
        }
        totals.update(counts)

    sc_status = _check_claude_sc_md(base_path)
    totals[sc_status] += 1

    issues = totals[DRIFTED] + totals[MISSING] + totals[EXTRA] + totals[RETIRED]
    return {
        "components": components,
        "claude_sc_md": sc_status,
        "total_drifted": totals[DRIFTED],
        "total_missing": totals[MISSING],
        "total_extra": totals[EXTRA],
        "total_retired": totals[RETIRED],
        "not_shipped": find_unshipped_commands(base_path),
        "clean": issues == 0,
    }


def drift_advisory(base_path: Path, scope: str) -> Optional[str]:
    """One line saying how far an install is from this release, or None when clean.

    doctor's advisory tier (Q3): a non-force install keeps every existing file,
    so an upgraded install can run old content indefinitely while every check
    passes. Reported, not failed: an edited file is the user's choice.
    """
    result = verify_drift(base_path)
    counts = [
        (result[f"total_{status}"], status)
        for status in ("drifted", "missing", "extra", "retired")
    ]
    total = sum(count for count, _ in counts)
    if not total:
        return None
    parts = ", ".join(f"{count} {status}" for count, status in counts if count)
    return (
        f"ℹ️  {total} installed file(s) differ from this release ({parts}): run "
        f"{scope_command('update', scope, base_path)} to refresh them (it replaces "
        "local edits to superclaude's files)."
    )
