"""
Per-clone git exclude management for superclaude.

Writes and removes a marker-delimited block of patterns into the per-clone
local exclude file (``.git/info/exclude``) — NOT the team-shared
``.gitignore`` — so superclaude's install artifacts are ignored without
polluting team-shared ignore rules. Per-clone is the whole point: every
teammate's own install writes their own block, with no coordination.

CC natively gitignores only ``settings.local.json``; for the rest of the
superclaude content (agents/skills/commands/superclaude/etc.) we manage
the exclude file ourselves.

The block is scope-dependent. Local scope excludes everything it installs —
none of it is the team's. Project scope excludes only rebuildable runtime
state: content and the hook registration (``settings.json``,
``hooks/hooks.json``) stay tracked, because sharing them is what the scope is
for, and every hook command is ``superclaude hook <name>`` — no interpreter, no
script path — so each teammate's install writes the same bytes.

The block is generated file-by-file from the shipped source inventory so
team-shared files co-located in the same directories (e.g. a team-authored
``.claude/agents/team-reviewer.md``) are not ignored — only files
superclaude actually installs are listed.

Backward-compat: the marker convention matches the previous
``.gitignore``-targeted implementation, so a legacy block found in
``.gitignore`` is migrated automatically (removed from ``.gitignore``)
during install/uninstall.

Worktree support: when ``<root>/.git`` is a file (a worktree pointer), the
block goes to the COMMON git directory's ``info/exclude`` — the one file git
reads for every worktree of the clone. ``.git/worktrees/<name>/info/exclude``
is never read (measured 2026-09-05, git 2.55: a pattern there leaves
``check-ignore`` at exit 1), which is what this module wrote until then.

The file holds one block per install directory (the top level and ``pkg/``,
say), told apart by the path prefix of its patterns: installing or removing
one leaves the others alone. Worktrees share the block of the same directory,
which git's layout dictates: installed at the same scope they write identical
blocks (the patterns are relative), a sibling worktree installed at a
DIFFERENT scope replaces the block — last install wins, so a project-scope
install in one worktree un-excludes a local-scope install in another — and a
removal from any worktree un-excludes them all.
"""

import re
import subprocess
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple

from .install_paths import (
    COMPONENTS,
    DIRECTORY_COMPONENTS,
    SHARED_TARGET_COMPONENTS,
    shipped_names,
)
from .install_settings import _encoding_problem, _line_ending, _read_only_problem

MARKER_START = "# >>> superclaude >>>"
MARKER_END = "# <<< superclaude <<<"


def _read_lines_lf(path: Path) -> Tuple[str, str]:
    """``path``'s text with LF line endings, and the line ending it uses most.

    A text-mode read and write turned git's LF ``info/exclude`` into CRLF on
    Windows, and a CRLF file into LF elsewhere, so every line of the file
    changed (Windows P8, W-3). The block logic works on LF text;
    ``_write_lines`` puts the file's own ending back. A file mixing both
    endings comes back in its majority ending.
    """
    text = path.read_bytes().decode("utf-8")
    return text.replace("\r\n", "\n"), _line_ending(text)


def _write_lines(path: Path, text: str, newline: str) -> None:
    """Write LF ``text`` to ``path`` in ``newline``, with no platform translation."""
    if newline != "\n":
        text = text.replace("\n", newline)
    path.write_bytes(text.encode("utf-8"))


# Marker text from before the block became scope-aware. Kept so an install that
# predates the rename replaces its block instead of leaving a second one behind.
# A second migration path is this module's established shape, not a new
# exception: _migrate_legacy_gitignore already carries the .gitignore ->
# info/exclude move for the same reason. The alternative — keeping the old text —
# would write "(local scope)" into every project-scope user's exclude file, which
# is a false statement in generated output.
_LEGACY_MARKER_PAIRS = [
    ("# >>> superclaude (local scope) >>>", "# <<< superclaude (local scope) <<<"),
]

_ALL_MARKER_PAIRS = [(MARKER_START, MARKER_END), *_LEGACY_MARKER_PAIRS]


# Paths a project-scope install must keep out of the team's history: runtime
# state, rebuildable and written inside the worktree by every install.
# Everything else a project install writes is machine-independent and stays
# tracked — including settings.json and hooks/hooks.json, whose commands are
# `superclaude hook <name>`. (Releases before the console entry baked the
# installing machine's interpreter into both, and listed them here.)
#
# `.claude/agent-memory/` is deliberately absent. A project-scope install creates
# it, so it shows up untracked, but committing reviewed team memory is a
# documented option (docs/research/agent-memory-utilization-ajitta-2026-07-24.md
# calls the PR diff the poisoning trust boundary). Excluding it here would take
# that choice away from the team; a team that does not want it says so in
# .gitignore, which is where team-level decisions belong.
_PROJECT_SCOPE_ENTRIES = [
    ".claude/.superclaude_hooks/",
    ".claude/insights.pending.jsonl",
]


def _collect_entries(scope: str = "local") -> List[str]:
    """Enumerate the paths a scope's exclude block should carry.

    Agents, output styles and skills are listed by shipped name (file, or
    directory for skills) so team-shared content in ``.claude/agents/``,
    ``.claude/output-styles/`` and ``.claude/skills/`` keeps working. Commands
    and the superclaude core live in SC-only subdirectories, so directory-level
    ignores are safe there.

    Project scope gets the fixed runtime-state subset instead: its whole
    purpose is that the content — and the hook registration — IS committed.
    """
    if scope == "project":
        return list(_PROJECT_SCOPE_ENTRIES)

    entries: List[str] = []

    # Directories Claude Code shares with the user's own files: list the shipped
    # filenames, never the directory.
    for component in SHARED_TARGET_COMPONENTS:
        target_subdir = COMPONENTS[component][1]
        suffix = "/" if component in DIRECTORY_COMPONENTS else ""
        for name in sorted(shipped_names(component)):
            entries.append(f".claude/{target_subdir}/{name}{suffix}")

    entries.append(".claude/agent-memory-local/")
    entries.append(".claude/agent-memory/")
    # Runtime state and un-promoted markers: rebuildable, framework-owned, and
    # written inside the worktree by every project- or local-scope install.
    entries.append(".claude/.superclaude_hooks/")
    entries.append(".claude/insights.pending.jsonl")
    entries.append(".claude/commands/sc/")
    entries.append(".claude/superclaude/")
    entries.append(".claude/hooks/hooks.json")
    entries.append(".claude/settings.local.json")
    entries.append("CLAUDE.local.md")

    return entries


def _escape_prefix(prefix: str) -> str:
    """``prefix`` as literal gitignore pattern text.

    A directory name may hold a glob character, a backslash, or start with
    ``#`` or ``!``, which a pattern line would read as syntax. The prefix ends
    in ``/``, so trailing spaces never reach the end of a line.
    """
    escaped = re.sub(r"([\\*?\[])", r"\\\1", prefix)
    if escaped[:1] in ("#", "!"):
        escaped = "\\" + escaped
    return escaped


def _build_block(scope: str = "local", prefix: str = "") -> str:
    """The marker block for ``scope``, its patterns under ``prefix``.

    ``prefix`` is the install root's path from the repository's top level
    (``_resolve_git_exclude_file``): exclude patterns are relative to the top
    level, so an install in ``repo/pkg`` lists ``pkg/.claude/...``. A prefix
    also anchors ``CLAUDE.local.md``, which unprefixed matches at any depth.
    """
    escaped = _escape_prefix(prefix)
    lines = [MARKER_START]
    lines.extend(f"{escaped}{entry}" for entry in _collect_entries(scope))
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


class _Block(NamedTuple):
    start: int  # of the start marker
    end: int  # of the end marker
    prefix: str  # escaped, as its patterns carry it
    strays: List[int]  # start markers before it that no end marker closes


def _find_blocks(content: str) -> List[_Block]:
    """Every SC block, either marker generation.

    A start marker with no end marker before the next start is not a block:
    the lines after it may be the user's.
    """
    blocks: List[_Block] = []
    for start_marker, end_marker in _ALL_MARKER_PAIRS:
        pos = 0
        while (end := content.find(end_marker, pos)) != -1:
            starts = [
                pos + m.start()
                for m in re.finditer(re.escape(start_marker), content[pos:end])
            ]
            pos = end + len(end_marker)
            if starts:
                start = starts.pop()
                prefix = _block_prefix(content[start:end])
                blocks.append(_Block(start, end, prefix, starts))
    return blocks


def _block_prefix(block: str) -> str:
    """The escaped path prefix ``_build_block`` gave this block's patterns.

    Read off the runtime-state entry, which both scopes list. A block without
    it predates the entry, and with it subdirectory installs: top level.
    """
    entry = _PROJECT_SCOPE_ENTRIES[0]
    for line in block.split("\n"):
        if line.endswith(entry):
            return line[: -len(entry)]
    return ""


def _strip_block(content: str, prefix: Optional[str] = None) -> Tuple[str, bool]:
    """Return (content without the SC blocks of ``prefix``, whether any was found).

    ``prefix`` is the install root's path from the top level, unescaped; None
    strips every block. Both marker generations are stripped, so upgrading
    across the rename replaces the old block rather than appending a second
    one beside it.
    """
    wanted = None if prefix is None else _escape_prefix(prefix)
    cuts: List[Tuple[int, int]] = []
    taken: List[Tuple[int, int]] = []
    for block in _find_blocks(content):
        # In an edited file blocks can overlap. One that shares a marker with an
        # earlier block loses its markers only: its other lines may be the user's.
        # So do stray start markers, which would pair with a later end marker.
        marks = [*block.strays, block.start, block.end]
        if wanted is not None and block.prefix != wanted:
            taken.append((block.start, block.end))
        elif any(first <= mark <= last for first, last in taken for mark in marks[-2:]):
            cuts.extend((mark, mark) for mark in marks)
        else:
            cuts.append((block.start, block.end))
            cuts.extend((mark, mark) for mark in block.strays)
            taken.append((marks[0], block.end))
    # From the end, so offsets hold; a cut inside a larger one goes with it.
    for start, end in sorted(cuts, reverse=True):
        if not any(s < start and end < e for s, e in cuts):
            content = _cut_block(content, start, end)
    return content, bool(cuts)


def _cut_block(content: str, start: int, end: int) -> str:
    """``content`` without the block at ``start`` whose end marker is at ``end``."""
    end_of_line = content.find("\n", end)
    if end_of_line == -1:
        end_of_line = len(content)
    else:
        end_of_line += 1
    trimmed_before = content[:start].rstrip("\n")
    after = content[end_of_line:]
    if trimmed_before and after:
        return trimmed_before + "\n" + after
    if trimmed_before:
        return trimmed_before + "\n"
    return after


def _holds_local_block(content: str, prefix: str) -> bool:
    """Whether the SC block of ``prefix`` was written by a local-scope install.

    Only the local block lists ``CLAUDE.local.md`` (prefixed when installed in
    a subdirectory), under either marker generation; the legacy marker text
    says "(local scope)" for both scopes.
    """
    wanted = _escape_prefix(prefix)
    return any(
        block.prefix == wanted
        and f"{wanted}CLAUDE.local.md" in content[block.start : block.end].split("\n")
        for block in _find_blocks(content)
    )


def _resolve_git_exclude_file(project_root: Path) -> Optional[Tuple[Path, str]]:
    """Resolve the ``info/exclude`` git reads for a project root, and its prefix.

    ``git rev-parse --git-path info/exclude`` answers for every layout git
    knows: a regular ``.git/`` directory, a linked worktree (the COMMON
    directory's file — git resolves ``info/exclude`` through ``commondir``, so
    the per-worktree ``info/exclude`` is dead), a submodule's or
    ``--separate-git-dir`` pointer file. It fails (rc 128) for a malformed
    ``.git`` file and for a stale worktree whose repository moved or was
    deleted, which is the None this returns: no git directory may be conjured
    for them by ``add_git_exclude``'s ``mkdir(parents=True)``.

    A root inside a repository (``repo/pkg``) belongs to that repository: git
    reads only the top level's exclude file, and its patterns are relative to
    the top level. ``--show-prefix`` names the root's path from there
    (``"pkg/"``; ``""`` at the top level), and the block's patterns carry it.
    A root without its own ``.git`` is therefore not "not git": with no block
    there, git would see every installed file as untracked.

    Install is not a hot path, so the subprocess is affordable here;
    ``utils.main_worktree_root`` (called from hooks) keeps its plain file reads.

    Returns:
        (exclude file, the root's path prefix from the top level), or None when
        no work tree encloses the root (a plain directory, a bare repository, a
        ``.git`` directory itself), when git is unavailable, and for every git
        failure.
    """
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(project_root),
                "rev-parse",
                "--is-inside-work-tree",
                "--show-prefix",
                "--git-path",
                "info/exclude",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
    except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    lines = result.stdout.split("\n")
    if len(lines) < 3 or lines[0].strip() != "true":
        return None
    prefix = lines[1].strip("\r")
    exclude_file = Path(lines[2].strip())
    if not exclude_file.is_absolute():
        exclude_file = project_root / exclude_file
        if ".." in exclude_file.parts:
            # From a subdirectory git answers ``../.git/info/exclude``, relative
            # to its physical working directory: resolve it the same way, so
            # messages name the file and a symlinked root cannot misplace it.
            exclude_file = exclude_file.resolve()
    return exclude_file, prefix


def _no_repository_message(project_root: Path, action: str = "") -> str:
    """What install, uninstall and doctor say when no repository encloses a root."""
    suffix = f" ({action})" if action else ""
    return f"No enclosing git repository{suffix}: {project_root}"


def has_legacy_gitignore_block(project_root: Path) -> bool:
    """Whether a legacy SC block exists in ``<root>/.gitignore``."""
    gitignore = project_root / ".gitignore"
    if not gitignore.exists():
        return False
    try:
        return bool(_find_blocks(gitignore.read_bytes().decode("utf-8", "replace")))
    except OSError:
        return False


def legacy_gitignore_problem(project_root: Path) -> Optional[str]:
    """Why the legacy ``.gitignore`` block must be removed by hand, or None.

    The file is the team's: rewriting one in another encoding as UTF-8 would
    change every byte the team wrote, and a read-only one stays as it is.
    """
    if not has_legacy_gitignore_block(project_root):
        return None
    gitignore = project_root / ".gitignore"
    try:
        gitignore.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return f"{gitignore} is not UTF-8; remove its superclaude block by hand"
    if _read_only_problem(gitignore):
        return f"{gitignore} is read-only; remove its superclaude block by hand"
    return None


def has_exclude_block(project_root: Path) -> bool:
    """Whether ``info/exclude`` holds the SC block of this install directory."""
    resolved = _resolve_git_exclude_file(project_root)
    if resolved is None or not resolved[0].exists():
        return False
    exclude_file, prefix = resolved
    try:
        return _strip_block(_read_lines_lf(exclude_file)[0], prefix)[1]
    except (OSError, UnicodeDecodeError):
        return False


def exclude_problem(project_root: Path) -> Optional[str]:
    """Why the exclude file git reads for ``project_root`` cannot be edited, or None.

    Install and uninstall rewrite it as UTF-8; one in a legacy code page
    crashed a local install at its last step, after every other file was
    written (install_settings._encoding_problem).
    """
    resolved = _resolve_git_exclude_file(project_root)
    if resolved is None:
        return None
    exclude_file = resolved[0]
    return _encoding_problem(exclude_file) or _read_only_problem(exclude_file)


def _migrate_legacy_gitignore(project_root: Path) -> Optional[str]:
    """Remove SC block from legacy ``.gitignore`` if present.

    Returns a status message when migration was performed (or attempted
    and failed), ``None`` when no legacy block was found.
    """
    gitignore = project_root / ".gitignore"
    if not gitignore.exists():
        return None
    if problem := legacy_gitignore_problem(project_root):
        return f"⚠️  {problem}"
    try:
        existing, newline = _read_lines_lf(gitignore)
    except UnicodeDecodeError:
        return None  # another encoding, and no block in it
    except OSError as e:
        return f"⚠️  Could not read legacy {gitignore}: {e}"
    stripped, had_block = _strip_block(existing)
    if not had_block:
        return None
    try:
        if stripped.strip():
            _write_lines(gitignore, stripped, newline)
        else:
            gitignore.unlink()
        return f"Migrated legacy SC block out of {gitignore}"
    except OSError as e:
        return f"⚠️  Failed to migrate legacy {gitignore}: {e}"


def add_git_exclude(project_root: Path, scope: str = "local") -> Tuple[bool, str]:
    """Add/refresh the superclaude block in ``.git/info/exclude``.

    Idempotent: this directory's existing block is replaced so subsequent
    installs pick up newly shipped agents, and so switching scope in place
    replaces the block rather than stacking a second one.

    Silent skip when no git work tree encloses ``project_root``; a root in a
    repository's subdirectory writes prefixed patterns into the top level's
    exclude file. Migrates a legacy block from
    ``<root>/.gitignore`` if present.

    Args:
        project_root: The checkout to write the exclude block into
        scope: Install scope deciding which paths the block lists
    """
    resolved = _resolve_git_exclude_file(project_root)
    if resolved is None:
        return True, _no_repository_message(project_root, "skipping exclude setup")
    exclude_file, prefix = resolved

    problem = _encoding_problem(exclude_file)
    if problem:
        return False, problem

    messages: List[str] = []
    legacy_msg = _migrate_legacy_gitignore(project_root)
    if legacy_msg is not None:
        messages.append(legacy_msg)

    block = _build_block(scope, prefix)
    replaced_local = False

    try:
        newline = "\n"
        if exclude_file.exists():
            existing, newline = _read_lines_lf(exclude_file)
            replaced_local = scope == "project" and _holds_local_block(existing, prefix)
            stripped, had_block = _strip_block(existing, prefix)
            base = stripped if had_block else existing
            separator = "" if base.endswith("\n") or not base else "\n"
            updated = base + separator + ("\n" if base else "") + block
            action = "refreshed" if had_block else "updated"
        else:
            exclude_file.parent.mkdir(parents=True, exist_ok=True)
            updated = block
            action = "created"
        _write_lines(exclude_file, updated, newline)
        messages.append(
            f".git/info/exclude {action} with SC {scope} block: {exclude_file}"
        )
        text = "; ".join(messages)
        if replaced_local:
            # Last install wins (module docstring), and the project block lists
            # none of a local install's files: say so rather than un-exclude a
            # sibling worktree's install silently.
            text += (
                "\n⚠️  This replaced a local-scope block. Git reads one exclude "
                "file for every worktree of this clone, so a local install in "
                "any worktree is no longer excluded: git now sees its files as "
                "untracked; keep them out of its commits."
            )
        return True, text
    except OSError as e:
        messages.append(f"Failed to write {exclude_file}: {e}")
        return False, "; ".join(messages)


def remove_git_exclude(project_root: Path) -> Tuple[bool, str]:
    """Remove this directory's superclaude block from ``.git/info/exclude``.

    Also removes a legacy block from ``<root>/.gitignore`` if present; one the
    user has to remove (``legacy_gitignore_problem``) is the caller's to report.
    The exclude file itself is preserved (only the marker block is
    stripped) — git's default template comments and any user content
    remain intact.
    """
    legacy_msg = None
    if not legacy_gitignore_problem(project_root):
        legacy_msg = _migrate_legacy_gitignore(project_root)

    def report(ok: bool, text: str) -> Tuple[bool, str]:
        return ok, "; ".join(filter(None, (text, legacy_msg)))

    def nothing_here(text: str) -> Tuple[bool, str]:
        return report(True, "" if legacy_msg else text)

    resolved = _resolve_git_exclude_file(project_root)
    if resolved is None:
        return nothing_here(_no_repository_message(project_root))
    exclude_file, prefix = resolved

    if not exclude_file.exists():
        return nothing_here(
            f".git/info/exclude not found (nothing to remove): {exclude_file}"
        )

    problem = _encoding_problem(exclude_file)
    if problem:
        return report(False, problem)

    try:
        existing, newline = _read_lines_lf(exclude_file)
        stripped, had_block = _strip_block(existing, prefix)
        if not had_block:
            return nothing_here(f".git/info/exclude had no SC block: {exclude_file}")
        _write_lines(exclude_file, stripped, newline)
        return report(True, f".git/info/exclude SC block removed: {exclude_file}")
    except OSError as e:
        return report(False, f"Failed to update {exclude_file}: {e}")


# One `git check-ignore -v` line: `<source>:<linenum>:<pattern>\t<path>`. The
# source is matched greedily so a Windows drive letter (`C:/Users/x/.gitignore`)
# keeps its line number.
_CHECK_IGNORE_LINE_RE = re.compile(
    r"^(?P<source>.*):(?P<line>\d+):(?P<pattern>.*)\t(?P<path>.*)$"
)


def _parse_check_ignore(stdout: str) -> List[Tuple[str, str, str]]:
    """(source, line, path) for every rule that actually hides its path.

    Two kinds of line are dropped. A negation pattern (`!.claude/settings.json`)
    is printed by `-v` as the winning rule, yet it means the path is NOT
    ignored — reporting it would tell the user to delete the whitelist that
    makes the file committable. A rule from an `info/exclude` file is per-clone
    (superclaude's own block, or the user's), not a team rule, so it is not what
    this check is about.
    """
    found: List[Tuple[str, str, str]] = []
    for line in stdout.splitlines():
        match = _CHECK_IGNORE_LINE_RE.match(line)
        if not match:
            continue
        if match["pattern"].startswith("!"):
            continue
        if match["source"].replace("\\", "/").endswith("info/exclude"):
            continue
        found.append((match["source"], match["line"], match["path"]))
    return found


def find_team_ignores(
    project_root: Path, paths: List[str]
) -> List[Tuple[str, str, str]]:
    """Team-level ignore rules that hide ``paths`` from the team's history.

    Project scope promises the hook registration is committed, and this module
    stopped excluding it — but a team-level ``.gitignore`` or a global excludes
    file can still hide it, silently: install reports success and nothing ever
    reaches the repository. ``git check-ignore -v`` names the rule that wins.
    Tracked files are never reported (git's own rule), so an already-committed
    registration stays quiet; negation patterns and per-clone ``info/exclude``
    rules are dropped by ``_parse_check_ignore``.

    Returns:
        (source, line, path) per ignored path; empty when nothing is ignored,
        when this is not a git repository, or when git is unavailable.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(project_root), "check-ignore", "-v", "--", *paths],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:  # 1: nothing ignored; 128: not a repository
        return []
    return _parse_check_ignore(result.stdout)
