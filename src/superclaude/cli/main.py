"""
superclaude CLI Main Entry Point

Provides command-line interface for superclaude operations.
"""

import re
import sys
from pathlib import Path

import click

from superclaude import __version__


@click.group()
@click.version_option(version=__version__, prog_name="superclaude")
def main():
    """
    superclaude - a Claude Code content framework

    A CLI that installs commands, agents, modes, output styles, rules, skills
    and hooks into Claude Code's content directories, plus a pytest plugin.
    """
    pass


def _scope_was_default() -> bool:
    """True when --scope was not passed and click supplied the default."""
    source = click.get_current_context().get_parameter_source("scope")
    return source is not None and source.name == "DEFAULT"


def _stdin_can_answer() -> bool:
    """Whether an interactive prompt could actually be answered.

    Not `sys.stdin.isatty()` alone: on Windows NUL is a character device, so
    isatty() reports a terminal even at DEVNULL. A terminal is taken at its
    word; anything else has to have bytes waiting, which is what separates
    `echo 1 | superclaude install` from `superclaude install < /dev/null`.
    """
    stream = sys.stdin
    if stream is None or getattr(stream, "closed", False):
        return False
    try:
        if stream.isatty():
            return True
    except (OSError, ValueError):
        return False
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        return False
    try:
        if hasattr(buffer, "peek"):
            return bool(buffer.peek(1))
        # An in-memory stream (a test runner's, typically) has no peek but can
        # be rewound, so look one byte ahead and put it back.
        if buffer.seekable():
            here = buffer.tell()
            waiting = buffer.read(1)
            buffer.seek(here)
            return bool(waiting)
    except (OSError, ValueError):
        return False
    return False


@main.command()
@click.option(
    "--force",
    is_flag=True,
    help="Force reinstall if components already exist",
)
@click.option(
    "--list",
    "list_only",
    is_flag=True,
    help="List available commands without installing",
)
@click.option(
    "--list-all",
    "list_all",
    is_flag=True,
    help="List all components and their installation status",
)
@click.option(
    "--scope",
    default="user",
    type=click.Choice(["user", "project", "local"]),
    help="Installation scope: user (~/.claude/), project (./.claude/ team-shared content), or local (./.claude/ personal, kept out of git via .git/info/exclude)",
)
@click.option(
    "--interactive",
    "-i",
    "interactive",
    is_flag=True,
    help="Step-by-step wizard: scope, optional git init, force, preview, confirm",
)
def install(
    force: bool, list_only: bool, list_all: bool, scope: str, interactive: bool
):
    """
    Install all superclaude components to Claude Code

    Installs:
    - Slash commands to commands/sc/
    - Agent definitions to agents/
    - Output styles to output-styles/ (select one via /config)
    - Behavioral modes to superclaude/modes/
    - Framework files to superclaude/ (core, mcp, templates)
    - Skills to skills/ (sc-author, sc-prompt)

    Scopes:
    - user (default): Install to ~/.claude/ (global, personal)
    - project: Install to ./.claude/ (team-shared; content AND the hook
      registration are committed — every command is `superclaude hook <name>`,
      so settings.json holds no machine-specific bytes)
    - local: Install to ./.claude/ (personal in team repo; kept out of git via .git/info/exclude, hooks to settings.local.json, CLAUDE.local.md at project root)

    Examples:
        superclaude install
        superclaude install --force
        superclaude install --scope project
        superclaude install --scope local
        superclaude install --list
    """
    from .install_components import install_all
    from .install_inventory import (
        list_all_components,
        list_available_commands,
        list_installed_commands,
    )
    from .install_paths import (
        found_installs_lines,
        get_base_path,
        has_install,
        resolve_reporting_target,
    )

    # Decide whether to run the interactive wizard.
    # Trigger paths:
    #  - Explicit -i/--interactive
    #  - No flags at all (every option still at its DEFAULT source)
    ctx = click.get_current_context()

    def _all_defaults() -> bool:
        for opt in ("force", "list_only", "list_all", "scope", "interactive"):
            src = ctx.get_parameter_source(opt)
            if src is None or src.name != "DEFAULT":
                return False
        return True

    if interactive or _all_defaults():
        from . import install_interactive

        # Whether anything can answer the wizard is decided *before* it opens.
        # It used to be inferred afterwards from click.Abort — but Click raises
        # Abort for Ctrl-C as well as for EOF, so cancelling installed to user
        # scope, and a user who had already chosen local or project scope got
        # user scope instead of a cancel. With the question settled up front, an
        # Abort inside the wizard can only mean a person aborted it, and -i
        # stops needing to be a special case.
        if not interactive and not _stdin_can_answer():
            click.echo()
            click.echo(
                "💡 No input available for the wizard — continuing with defaults "
                "(scope: user). Pass --scope/--force to choose explicitly."
            )
            click.echo()
        else:
            sys.exit(install_interactive.run_interactive_install())

    # Get base path based on scope
    base_path = get_base_path(scope)

    # --list and --list-all report on an install rather than write one: the rows
    # are installed/available counts and hook-registration drift for content
    # already on disk, not a preview of what install would put there. So they
    # resolve scope the way doctor and verify-drift do — walk up to the
    # install in effect — while writing below keeps the CWD anchor. One rule,
    # no exception: reporting follows the install, writing follows the shell.
    #
    # Listing the write-path default instead printed [0/23] on every row inside
    # a project with a local install, with nothing saying why, while
    # `superclaude doctor` called that same install healthy. Both listing
    # branches return, so rebinding here cannot reach the install path.
    if list_all or list_only:
        scope, base_path = resolve_reporting_target(
            None if _scope_was_default() else scope
        )

    # List all components mode
    if list_all:
        components = list_all_components(base_path=base_path, scope=scope)
        click.echo(f"📋 superclaude Components (scope: {scope}):\n")
        for name, info in components.items():
            status = f"{info['installed']}/{info['available']}"
            # Counts alone cannot say whether the registered hooks are the
            # shipped ones, so name the mismatch when there is one — and never
            # tick a row that names one.
            drift = ", ".join(
                f"{info[key]} {key}"
                for key in ("missing", "obsolete", "duplicate")
                if info.get(key)
            )
            if drift:
                icon = "⚠️ "
            elif info["installed"] == info["available"] and info["available"] > 0:
                icon = "✅"
            else:
                icon = "⬜"
            click.echo(f"   {icon} {info['description']:40} [{status}]")
            click.echo(f"      └─ {info['target_path']}")
            if drift:
                click.echo(f"      └─ {drift}")
        return

    # List commands only mode
    if list_only:
        available = list_available_commands()
        installed = list_installed_commands(base_path=base_path)

        click.echo(f"📋 Available Commands (scope: {scope}):")
        for cmd in available:
            status = "✅ installed" if cmd in installed else "⬜ not installed"
            click.echo(f"   /{cmd:20} {status}")

        click.echo(f"\nTotal: {len(available)} available, {len(installed)} installed")
        return

    # Hint: suggest --scope local when defaulting to user inside a git repo
    from .install_interactive import _has_git

    if _scope_was_default() and scope == "user" and _has_git(Path.cwd()):
        click.echo(
            "💡 Installing at the default user scope → ~/.claude, which applies "
            "in every repository. Since this is a git repo, --scope local is the "
            "alternative: a personal install inside it, kept out of git via .git/info/exclude, with its "
            "own settings."
        )
        click.echo()

    # --force reads as "refresh", so creating a scope with it is usually the
    # wrong scope: `install --force` from a local project wrote a user install
    # (gotcha sync-scope-creates). It still installs; it says so first.
    if force and not has_install(base_path):
        click.echo(
            f"⚠️  No superclaude install at {scope} scope ({base_path}): "
            "--force creates one here."
        )
        for line in found_installs_lines("update"):
            click.echo(line)
        click.echo()

    # Install all components
    click.echo(f"📦 Installing superclaude components (scope: {scope})...")
    click.echo()

    success, message = install_all(base_path=base_path, force=force, scope=scope)

    click.echo(message)

    if not success:
        sys.exit(1)


@main.command()
@click.option(
    "--scope",
    default="user",
    type=click.Choice(["user", "project", "local"]),
    help="Uninstall scope: user (~/.claude/), project (./.claude/), or local (./.claude/ personal)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would be removed without actually removing",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Skip confirmation prompt",
)
@click.option(
    "--keep-settings",
    is_flag=True,
    help="Keep settings.json hooks (only remove files/directories)",
)
@click.option(
    "--remove-mcp",
    is_flag=True,
    help="Also remove superclaude-registered MCP servers (default: keep, since MCP is shared across tools)",
)
def uninstall(
    scope: str, dry_run: bool, yes: bool, keep_settings: bool, remove_mcp: bool
):
    """
    Uninstall all superclaude components from Claude Code

    Removes:
    - superclaude/ directory (core, modes, mcp, templates)
    - commands/sc/ directory (slash commands)
    - shipped files in agents/ and output-styles/ (your own files stay)
    - shipped skill directories in skills/ (your own skills stay)
    - hooks/hooks.json file
    - superclaude hooks from settings.json (preserves user hooks)
    - @superclaude import from CLAUDE.md

    Preserved by default (opt-in removal):
    - MCP servers registered by superclaude — shared with other CC tools/agents.
      Use --remove-mcp to clean them at the given scope (preserves user-added servers).

    Scopes:
    - user (default): Uninstall from ~/.claude/
    - project: Uninstall from ./.claude/ (team-shared)
    - local: Uninstall from ./.claude/ + remove CLAUDE.local.md + remove its .git/info/exclude block

    Examples:
        superclaude uninstall --dry-run        # Preview what will be removed
        superclaude uninstall --yes            # Skip confirmation
        superclaude uninstall --scope project  # Uninstall from current project
        superclaude uninstall --scope local    # Uninstall personal install (removes its exclude block)
        superclaude uninstall --keep-settings  # Keep settings.json hooks
        superclaude uninstall --remove-mcp     # Also remove superclaude-registered MCP servers
    """
    keep_mcp = not remove_mcp
    from superclaude.utils import detect_scope

    from .install_components import settings_refusal
    from .install_inventory import uninstall_all
    from .install_paths import found_installs_lines, get_base_path, has_install

    base_path = get_base_path(scope)

    # Project and local share ./.claude, so the install there may be the other
    # scope's. Uninstalling it under the wrong scope would delete its content
    # and leave its settings.json hooks and CLAUDE.md import behind, so refuse
    # as `update` does; a dry run refuses too, since the real run would.
    found = scope
    if scope != "user" and has_install(base_path):
        refusal = None if keep_settings else settings_refusal(base_path, scope)
        if refusal:
            click.echo(refusal)
            sys.exit(1)
        found = detect_scope(base_path.parent)
    if found != scope:
        click.echo(
            f"❌ The install at {base_path} is a {found} install, not {scope}; "
            "uninstall removes an install only at its own scope."
        )
        for line in found_installs_lines("uninstall"):
            click.echo(line)
        sys.exit(1)

    if dry_run:
        click.echo(f"🔍 Dry-run mode: Showing what would be removed (scope: {scope})\n")
    else:
        # Confirmation prompt (unless --yes)
        if not yes:
            click.echo(f"⚠️  This will remove superclaude from {base_path}")
            click.echo("   User hooks in settings.json will be preserved.\n")
            if not click.confirm("Do you want to continue?"):
                click.echo("❌ Uninstall cancelled")
                return
        click.echo(f"🗑️  Uninstalling superclaude components (scope: {scope})...")
        click.echo()

    success, message = uninstall_all(
        base_path=base_path,
        scope=scope,
        dry_run=dry_run,
        keep_settings=keep_settings,
        keep_mcp=keep_mcp,
    )
    click.echo(message)

    # A dry run fails only when uninstall refuses its inputs, and then the real
    # run would refuse too.
    if not success:
        sys.exit(1)


@main.command()
@click.option("--servers", "-s", multiple=True, help="Specific MCP servers to install")
@click.option("--list", "list_only", is_flag=True, help="List available MCP servers")
@click.option(
    "--scope",
    default="user",
    type=click.Choice(["local", "project", "user"]),
    help="Installation scope",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would be installed without actually installing",
)
def mcp(servers, list_only, scope, dry_run):
    """
    Install and manage MCP servers for Claude Code

    Examples:
        superclaude mcp --list
        superclaude mcp --servers tavily --servers playwright
        superclaude mcp --scope project
        superclaude mcp --dry-run
    """
    from .install_mcp import install_mcp_servers, list_available_servers

    if list_only:
        list_available_servers()
        return

    click.echo(f"🔌 Installing MCP servers (scope: {scope})...")
    click.echo()

    success, message = install_mcp_servers(
        selected_servers=list(servers) if servers else None,
        scope=scope,
        dry_run=dry_run,
    )

    click.echo(message)

    if not success:
        sys.exit(1)


@main.command()
@click.option(
    "--scope",
    default="user",
    type=click.Choice(["user", "project", "local"]),
    help="Installation scope: user (~/.claude/), project (./.claude/ team-shared content), or local (./.claude/ personal, kept out of git via .git/info/exclude)",
)
def update(scope: str):
    """
    Re-install every component where an install exists

    Re-installs all components to match the current package version, like
    'install --force', but only where an install exists: at a scope with none
    it exits 1, names the install it found, and creates nothing.

    Scopes:
    - user (default): Update ~/.claude/
    - project: Update ./.claude/
    - local: Update ./.claude/ (personal, kept out of git via .git/info/exclude)

    Example:
        superclaude update
        superclaude update --scope project
    """
    from superclaude.utils import detect_scope

    from .install_components import install_all, settings_refusal
    from .install_paths import (
        found_installs_lines,
        get_base_path,
        has_install,
        scope_command,
    )

    base_path = get_base_path(scope)

    # Update refreshes an install; it never creates one. Run at a local-only
    # project with the default scope, it used to write a full user install
    # into ~/.claude, and from a subdirectory a second, nested project copy.
    # Project and local share ./.claude, so an install there of the other
    # scope is no install of this one: `update --scope local` over a project
    # install created a local one on top of it.
    found = scope
    if scope != "user" and has_install(base_path):
        refusal = settings_refusal(base_path, scope)
        if refusal:
            click.echo(refusal)
            sys.exit(1)
        found = detect_scope(base_path.parent)
    if found != scope:
        click.echo(
            f"❌ The install at {base_path} is a {found} install, not {scope}; "
            "update refreshes an install and creates none."
        )
        for line in found_installs_lines("update"):
            click.echo(line)
        sys.exit(1)
    if not has_install(base_path):
        click.echo(
            f"❌ No superclaude install at {scope} scope ({base_path}); update "
            "refreshes an install and creates none."
        )
        for line in found_installs_lines("update"):
            click.echo(line)
        click.echo(
            f"   To create one here: run {scope_command('install', scope, base_path)}"
        )
        sys.exit(1)

    click.echo(f"🔄 Updating superclaude to version {__version__} (scope: {scope})...")
    click.echo()

    success, message = install_all(base_path=base_path, force=True, scope=scope)

    click.echo(message)

    if not success:
        sys.exit(1)


@main.command()
@click.option(
    "--verbose",
    is_flag=True,
    help="Show detailed diagnostic information",
)
@click.option(
    "--scope",
    default=None,
    type=click.Choice(["user", "project", "local"]),
    help="Scope to check (default: detected from the current directory or above)",
)
def doctor(verbose: bool, scope: str | None):
    """
    Check superclaude installation health

    Verifies:
        - pytest plugin loaded correctly
        - superclaude hooks registered in the scope's settings file
        - `superclaude` resolvable on PATH, which every hook command needs
        - CLAUDE_SC.md installed and imported

    Advisories (printed, exit code unchanged): installed files that differ
    from this release, hook registrations it does not ship, agents keeping
    memory outside this scope's store.

    Scope is detected by walking up from the working directory when not given,
    so a local- or project-scope install is checked where it actually lives,
    including from a subdirectory of the project.

    Examples:
        superclaude doctor
        superclaude doctor --verbose
        superclaude doctor --scope user
    """
    from .doctor import run_doctor

    results = run_doctor(scope=scope)

    click.echo(
        f"🔍 superclaude Doctor (scope: {results['scope']} — {results['base_path']})\n"
    )

    # Display results
    for check in results["checks"]:
        status_symbol = "✅" if check["passed"] else "❌"
        click.echo(f"{status_symbol} {check['name']}")

        if verbose and check.get("details"):
            for detail in check["details"]:
                click.echo(f"    {detail}")

    # Advisories warn without failing the run, so they print without --verbose.
    if results["advisories"]:
        click.echo()
        click.echo("Advisories (these do not fail doctor):")
        for advisory in results["advisories"]:
            click.echo(advisory)

    # Summary
    click.echo()
    total = len(results["checks"])
    passed = sum(1 for check in results["checks"] if check["passed"])

    if passed == total:
        click.echo("✅ superclaude is healthy")
    else:
        click.echo(f"⚠️  {total - passed}/{total} checks failed")
        sys.exit(1)


@main.command(name="verify-drift")
@click.option(
    "--scope",
    default=None,
    type=click.Choice(["user", "project", "local"]),
    help="Installation scope (default: detected from the current directory or above)",
)
@click.option("--verbose", is_flag=True, help="Show per-file details")
def verify_drift_cmd(scope: str | None, verbose: bool):
    """
    Check for installation drift between source and installed files.

    Compares installed content against the package source to detect:
    - MISSING: source file not installed
    - DRIFTED: installed file differs from source
    - EXTRA: installed file has no source counterpart
    - RETIRED: a skill directory no release ships now, still holding
      superclaude's files

    Coverage: component .md files (incl. core/rules/), every file of the
    shipped templates and skills, and CLAUDE_SC.md. In agents/,
    output-styles/ and skills/ your own files are not checked; only names
    superclaude shipped are. A file in commands/sc that superclaude never
    shipped is listed as yours, not drift; update keeps it.
    Not checked: the merged hooks.json.

    Examples:
        superclaude verify-drift
        superclaude verify-drift --verbose
        superclaude verify-drift --scope project
    """
    from .install_paths import resolve_reporting_target, scope_command
    from .verify_drift import OK, verify_drift

    # Defaulting to user scope reported a healthy local install as 85 missing
    # files under a "run superclaude install --force" remediation line. The
    # advice names `update --scope <s>`, as install and doctor do.
    scope, base_path = resolve_reporting_target(scope)
    click.echo(f"🔍 Checking installation drift (scope: {scope})...\n")

    result = verify_drift(base_path, verbose=verbose)

    # Display per-component results
    for comp, data in result["components"].items():
        ok = data["ok"]
        issues = data["drifted"] + data["missing"] + data["extra"] + data["retired"]
        total = ok + issues
        if total == 0:
            continue

        icon = "✅" if issues == 0 else "⚠️"
        click.echo(f"   {icon} {comp:15} {ok}/{total} OK", nl=False)
        parts = []
        if data["drifted"]:
            parts.append(f"{data['drifted']} drifted")
        if data["missing"]:
            parts.append(f"{data['missing']} missing")
        if data["extra"]:
            parts.append(f"{data['extra']} extra")
        if data["retired"]:
            parts.append(f"{data['retired']} retired")
        if parts:
            click.echo(f"  ({', '.join(parts)})")
        else:
            click.echo()

        # Verbose: show individual files
        if verbose and data.get("files"):
            for fname, status in data["files"].items():
                s_icon = {
                    "OK": "✅",
                    "DRIFTED": "🔶",
                    "MISSING": "❌",
                    "EXTRA": "➕",
                    "RETIRED": "🗑️",
                }
                click.echo(f"      {s_icon.get(status, '?')} {fname}: {status}")

    # CLAUDE_SC.md
    sc = result["claude_sc_md"]
    sc_icon = "✅" if sc == OK else "⚠️"
    click.echo(f"   {sc_icon} CLAUDE_SC.md: {sc}")

    if result["not_shipped"]:
        click.echo("\nℹ️  Yours, not shipped by SuperClaude (not drift):")
        for path in result["not_shipped"]:
            click.echo(f"   {path}")

    # Summary
    click.echo()
    if result["clean"]:
        click.echo("✅ No drift detected — installation matches source")
    else:
        retired = (
            f", {result['total_retired']} retired" if result["total_retired"] else ""
        )
        click.echo(
            f"⚠️  Drift detected: {result['total_drifted']} drifted, "
            f"{result['total_missing']} missing, {result['total_extra']} extra"
            f"{retired}"
        )
        click.echo(f"   Run {scope_command('update', scope, base_path)} to re-sync")
        sys.exit(1)


@main.command(name="author-check")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--type",
    "type_",
    type=click.Choice(
        ["skill", "agent", "command", "output-style", "memory", "generic"]
    ),
    default=None,
    help="Document type (default: inferred from the path)",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["md", "xml"]),
    default=None,
    help="Body format (default: xml when the body starts with a tag)",
)
@click.option(
    "--with",
    "with_paths",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Another document loaded together with PATH (repeatable; N3, N4)",
)
def author_check_cmd(
    path: str, type_: str | None, fmt: str | None, with_paths: tuple[str, ...]
):
    """
    Check a file Claude reads as instructions (used by /sc-author).

    Claude Code ignores a bad frontmatter field or a broken reference without
    an error; this reports them. One finding per line, `path:line: CODE grade:
    message`, then `N errors, M warnings`.

    Rules: F (frontmatter fields), R (skill references), S (size, emphasis),
    X (XML structure, with --format xml or an XML body), N (pointers to
    nothing, tools an agent lacks; with --with, conflicting or repeated
    instructions across the documents loaded together).

    Exit: 0 no errors, 1 errors found, 2 usage error or a file that is not
    UTF-8 text.

    Examples:
        superclaude author-check .claude/agents/reviewer.md
        superclaude author-check .claude/skills/deploy/SKILL.md --format xml
        superclaude author-check CLAUDE.md --with .claude/rules/testing.md
    """
    from .author_check import NotTextError, check, summary

    try:
        findings = check(
            Path(path),
            type_=type_,
            fmt=fmt,
            with_paths=[Path(p) for p in with_paths],
        )
    except NotTextError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(2)
    for finding in findings:
        click.echo(finding.render())
    click.echo(summary(findings))
    if any(f.severity == "error" for f in findings):
        sys.exit(1)


@main.command(
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    add_help_option=False,
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def insight(args):
    """
    Capture and review session insights (/sc:insight backend).

    Forwards to insight_writer's own parser, so `superclaude insight --help`
    lists every subcommand. This entry point exists because the script imports
    superclaude.utils, which only an interpreter holding the package can
    resolve — a bare `python3 insight_writer.py` raises ModuleNotFoundError.
    The console script always carries its own environment; the hooks reach the
    same script as `superclaude hook insight_writer <subcommand>`.

    Examples:
        superclaude insight review
        superclaude insight list --limit 20
        superclaude insight promote --index 0 --type discovery --tags harvest
        superclaude insight append --json '{"type":"feedback","insight":"..."}'
    """
    from superclaude.scripts.insight_writer import main as insight_main

    sys.exit(insight_main(list(args), prog="superclaude insight"))


@main.command(
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    add_help_option=False,
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def hook(args):
    """
    Run one hook script by name — the form every hooks.json command takes.

    The console script dispatches this subcommand in cli/entry.py before click
    is imported (why: cli/hook_dispatch.py); this registration is the --help
    listing and the fallback for a console script generated by a previous
    release.

    Examples:
        superclaude hook --help
        echo '{}' | superclaude hook file_size_guard
        superclaude hook insight_writer pending-count-from-hook
    """
    from .hook_dispatch import run_hook

    sys.exit(run_hook(list(args)))


@main.command(
    name="auto-improve",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    add_help_option=False,
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def auto_improve_cmd(args):
    """
    Run the autonomous code-improvement loop (/sc:auto-improve backend).

    Forwards to the worker's own parser, so `superclaude auto-improve --help`
    lists every flag. This entry point exists because the worker imports
    superclaude.scripts.auto_improve.*, which only the installing interpreter
    can resolve — a bare `python -m superclaude.scripts.auto_improve` outside a
    checkout raises ModuleNotFoundError. The console script always carries its
    own environment.

    Examples:
        superclaude auto-improve --project . --eval-cmd 'pytest --json-report' --metric summary.passed --budget 8h
        superclaude auto-improve --project . --status
        superclaude auto-improve --project . --eval-cmd 'python eval.py' --metric pass_rate --dry-run
    """
    from superclaude.scripts.auto_improve.cli import main as auto_improve_main

    sys.exit(auto_improve_main(list(args), prog="superclaude auto-improve"))


@main.command(
    name="parallel-ab",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    add_help_option=False,
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def parallel_ab_cmd(args):
    """
    Run N prompt variants in parallel and aggregate the results.

    Forwards to the harness's own parser, so `superclaude parallel-ab --help`
    lists every flag. This entry point exists because the harness imports
    superclaude.scripts.parallel_ab.*, which only the installing interpreter
    can resolve — a bare `python -m superclaude.scripts.parallel_ab` outside a
    checkout raises ModuleNotFoundError. The console script always carries its
    own environment.

    Examples:
        superclaude parallel-ab docs/experiments/brainstorm-ab-2026-05-14/variants.yaml
        superclaude parallel-ab variants.yaml --out-dir /tmp/ab-run
    """
    from superclaude.scripts.parallel_ab.cli import main as parallel_ab_main

    sys.exit(parallel_ab_main(list(args), prog="superclaude parallel-ab"))


# --- `superclaude context` -------------------------------------------------
#
# context_loader.py and context_reset.py both import superclaude.*, so neither
# is runnable under a bare `python3 X.py` outside the package (see
# .claude/rules/gotchas/hooks.md `script-needs-console-entry`). `reset` gives
# context_reset.py its human path; `explain` gives context_loader.py a dry run.
#
# `explain` runs the loader as a subprocess, exactly the way
# tests/unit/test_context_loader.py's run_loader does, and never imports it for
# execution. The loader is the UserPromptSubmit hot path (hooks.json, 5s
# timeout) with no in-process test coverage, so the answer is taken from the
# real thing rather than from a second copy of its matching logic.

# Markers context_loader prints. Parsed rather than re-derived so the file list,
# the tiers and the Tier 2 token counts all come from the loader itself.
_CTX_HINT_RE = re.compile(r'^<sc-context-hint src="([^"]+)">(.*)</sc-context-hint>$')
_CTX_INSTRUCTION_RE = re.compile(r'^<sc-context src="([^"]+)">$')
_CTX_INJECT_RE = re.compile(r'^<context-inject file="([^"]+)" tokens="~(\d+)">$')
_CTX_LOAD_RE = re.compile(r'^<context-load file="(.+)"/>$')
_CTX_DIRECTIVE_RE = re.compile(r'^<sc-directive flag="([^"]+)">')
_CTX_TOTAL_RE = re.compile(r"^<!-- Context loaded: \d+ files \(~(\d+) tokens\) -->$")
_CTX_SKIPPED_RE = re.compile(r"^<!--.*Budget exceeded: skipped (.+) -->$")
_CTX_NOTICE_RE = re.compile(r"^<!--\s*(.*?)\s*-->$")


def _context_content_root() -> tuple[Path, str | None]:
    """Content root a dry run should read, plus a note when the anchors disagree.

    ``SUPERCLAUDE_PATH`` wins because that is the loader's own first priority.
    Otherwise a scoped install is looked for under ``$CLAUDE_PROJECT_DIR`` —
    the anchor ``claude_base()`` resolves from — with the CWD as the fallback
    when that variable is unset, then user scope when neither directory holds a
    ``.claude/superclaude``.

    Reading the variable is not the same as calling ``project_root()``, which
    .claude/rules/gotchas/hooks.md `cli-vs-hook-cwd` reserves for hook code, and
    the two cases pull in opposite directions: ``install_paths`` decides where
    the USER wants content written and so follows the shell, while this reports
    what the HOOK would read and so has to follow the hook's anchor. Under the
    CWD rule alone, an ``explain`` run from a subdirectory of a project-scope
    install silently answers user scope. When the anchors disagree the caller
    prints both rather than picking one in silence.

    Returns:
        (content root, note naming the disagreement, or None when they agree)
    """
    import os

    from superclaude.utils import user_claude_dir

    override = os.environ.get("SUPERCLAUDE_PATH")
    if override:
        return Path(override), None

    def scoped(base: Path) -> Path:
        local = base / ".claude" / "superclaude"
        return local if local.is_dir() else user_claude_dir() / "superclaude"

    anchor = os.environ.get("CLAUDE_PROJECT_DIR")
    if not anchor:
        return scoped(Path.cwd()), None

    from_anchor = scoped(Path(anchor))
    from_cwd = scoped(Path.cwd())
    if from_anchor == from_cwd:
        return from_anchor, None
    return from_anchor, (
        f"$CLAUDE_PROJECT_DIR={anchor} decides this, as it does for the hook; "
        f"this directory alone would have answered {from_cwd}"
    )


def _packaged_loader() -> Path:
    """The context_loader.py this CLI runs: the one shipped in this package.

    It is also the one the UserPromptSubmit hook runs — hooks.json registers
    ``superclaude hook context_loader``, which imports this same module — so
    there is no installed copy to drift from.
    """
    return Path(__file__).resolve().parent.parent / "scripts" / "context_loader.py"


def _run_loader_isolated(prompt: str, content_root: Path) -> str:
    """Run context_loader.py on ``prompt`` without touching real hook state.

    Every write the loader makes lands under ``hook_state_dir()``, which resolves
    from ``$CLAUDE_PROJECT_DIR``. Pointing the child at a throwaway directory
    with a ``.claude/superclaude`` marker therefore redirects all of it — the
    session dedup cache AND the ``mcp_fallbacks.json`` ledger, which
    hooks/mcp_fallback.py writes on a server's first reference in a session —
    and the directory is deleted when this returns. ``SUPERCLAUDE_PATH`` is
    passed explicitly so the redirect does not also move the content being
    explained. The session id is synthetic and derived from the prompt, so it
    can never collide with a live session's cache.

    Only the child's environment is built here; ``os.environ`` is not modified.
    """
    import hashlib
    import json
    import os
    import subprocess
    import tempfile

    loader = _packaged_loader()
    if not loader.is_file():
        raise click.ClickException(f"context_loader.py not found at {loader}")

    session_id = "sc-explain-" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

    with tempfile.TemporaryDirectory(prefix="sc-context-explain-") as sandbox:
        (Path(sandbox) / ".claude" / "superclaude").mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["CLAUDE_PROJECT_DIR"] = sandbox
        env["SUPERCLAUDE_PATH"] = str(content_root)
        try:
            result = subprocess.run(
                [sys.executable, str(loader)],
                input=json.dumps({"prompt": prompt, "session_id": session_id}),
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            raise click.ClickException(
                "context_loader.py did not finish in 60s"
            ) from None

    if result.returncode != 0:
        raise click.ClickException(
            f"context_loader.py exited {result.returncode}: {result.stderr.strip()}"
        )
    return result.stdout


def _parse_loader_output(stdout: str, content_root: Path) -> dict:
    """Turn the loader's stdout into the pieces the report prints."""
    from superclaude.scripts.context_loader import estimate_tokens

    contexts: list[dict] = []
    directives: list[str] = []
    notices: list[str] = []
    dropped: list[str] = []
    total: int | None = None

    lines = stdout.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]

        hint = _CTX_HINT_RE.match(line)
        if hint:
            contexts.append(
                {
                    "file": hint.group(1),
                    "tier": 0,
                    "tokens": estimate_tokens(hint.group(2)),
                }
            )
            i += 1
            continue

        instruction = _CTX_INSTRUCTION_RE.match(line)
        if instruction:
            body: list[str] = []
            i += 1
            while i < len(lines) and lines[i] != "</sc-context>":
                body.append(lines[i])
                i += 1
            i += 1
            contexts.append(
                {
                    "file": instruction.group(1),
                    "tier": 1,
                    "tokens": estimate_tokens("\n".join(body)),
                }
            )
            continue

        inject = _CTX_INJECT_RE.match(line)
        if inject:
            i += 1
            while i < len(lines) and lines[i] != "</context-inject>":
                i += 1
            i += 1
            # The loader declares the count it charged against the budget; a
            # recount here could disagree with the number that did the dropping.
            contexts.append(
                {
                    "file": inject.group(1),
                    "tier": 2,
                    "tokens": int(inject.group(2)),
                }
            )
            continue

        load = _CTX_LOAD_RE.match(line)  # CLAUDE_CONTEXT_INJECT=0 (directive mode)
        if load:
            named = load.group(1)
            rel = named[len(str(content_root)) :].lstrip("/\\") or named
            contexts.append({"file": rel, "tier": None, "tokens": None})
            i += 1
            continue

        directive = _CTX_DIRECTIVE_RE.match(line)
        if directive:
            directives.append(directive.group(1))
            i += 1
            continue

        summary = _CTX_TOTAL_RE.match(line)
        if summary:
            total = int(summary.group(1))
            i += 1
            continue

        skipped = _CTX_SKIPPED_RE.match(line)
        if skipped:
            dropped = [name.strip() for name in skipped.group(1).split(",")]
            i += 1
            continue

        notice = _CTX_NOTICE_RE.match(line)
        if notice and notice.group(1):
            notices.append(notice.group(1))
            i += 1
            continue

        i += 1

    if total is None:
        total = sum(c["tokens"] or 0 for c in contexts)
    return {
        "contexts": contexts,
        "directives": directives,
        "notices": notices,
        "dropped": dropped,
        "total": total,
    }


def _attribute_triggers(prompt: str) -> dict[str, str]:
    """Map context file -> the trigger that would have fired for it.

    The loader stays the authority on WHICH files inject; this only explains
    WHY, by reading context_loader's own TRIGGER_MAP and COMPOSITE_FLAGS. The
    lowercased *scannable* prompt (quoted and fenced text blanked, as
    ``check_triggers`` does) and the composites-before-patterns order mirror
    ``check_triggers``; a file the loader emitted with no attribution is
    reported as such rather than guessed at.
    """
    from superclaude.scripts.context_loader import (
        COMPOSITE_FLAGS,
        TRIGGER_MAP,
        scannable_prompt,
    )

    lowered = scannable_prompt(prompt).lower()
    attribution: dict[str, str] = {}
    for flag, entries in COMPOSITE_FLAGS.items():
        if flag in lowered:
            for context_file, _ in entries:
                attribution.setdefault(context_file, f"composite flag {flag}")
    for pattern, context_file, _ in TRIGGER_MAP:
        found = pattern.search(lowered)
        if found:
            attribution.setdefault(context_file, f'matched "{found.group(0)}"')
    return attribution


@main.group(name="context")
def context_group():
    """Inspect and reset context_loader state.

    `explain` is a dry run: it shows which context files a prompt would inject
    and what they cost. `reset` clears the dedup cache so contexts re-inject.
    """


@context_group.command(
    name="explain", context_settings={"ignore_unknown_options": True}
)
@click.argument("prompt", nargs=-1, type=click.UNPROCESSED)
def context_explain(prompt):
    """
    Dry run: show which context files PROMPT would inject, and why.

    Runs this package's context_loader.py — the same module the
    UserPromptSubmit hook runs as `superclaude hook context_loader` — as a
    subprocess against a throwaway state directory and a synthetic session id,
    so the report cannot consume the dedup entries or the one-per-session MCP
    hints of a live session. Nothing under the real .superclaude_hooks/ is read
    or written. The loader that ran is named in the output.

    The run always simulates a FRESH session: a live session that already
    received one of these files would not receive it again.

    Examples:
        superclaude context explain "--tavily research this"
        superclaude context explain --brainstorm a new CLI
    """
    from ..utils import DEFAULT_CONTEXT_MAX_TOKENS, int_env

    # Same default as context_loader.MAX_TOKENS_ESTIMATE, which that module
    # freezes at import: reading the env here is what keeps the reported budget
    # equal to the one the freshly-started child actually enforced.
    budget = int_env("CLAUDE_CONTEXT_MAX_TOKENS", DEFAULT_CONTEXT_MAX_TOKENS)

    text = " ".join(prompt).strip()
    if not text:
        raise click.UsageError('PROMPT is required, e.g. "--tavily research this"')

    content_root, root_note = _context_content_root()
    if not content_root.is_dir():
        click.echo(f"⚠️  content root not found: {content_root}")
        click.echo(
            "   install content first (superclaude install) or set SUPERCLAUDE_PATH"
        )

    report = _parse_loader_output(
        _run_loader_isolated(text, content_root), content_root
    )
    attribution = _attribute_triggers(text)

    click.echo(f"prompt:  {text}")
    click.echo(f"content: {content_root}")
    if root_note:
        click.echo(f"         {root_note}")
    click.echo(f"budget:  {budget} tokens")
    click.echo(f"loader:  {_packaged_loader()}")
    click.echo("session: dry run — fresh session simulated, no cache read or written")
    click.echo("")

    contexts = report["contexts"]
    if not contexts:
        click.echo("would inject no context files.")
    else:
        click.echo(
            f"would inject {len(contexts)} context file(s) "
            f"(~{report['total']} of {budget} tokens):"
        )
        for entry in contexts:
            tier = "tier ?" if entry["tier"] is None else f"tier {entry['tier']}"
            cost = "     " if entry["tokens"] is None else f"~{entry['tokens']:<5}"
            why = attribution.get(
                entry["file"], "no matching trigger (composite or dedup)"
            )
            click.echo(f"  {tier}  {cost} {entry['file']}  <- {why}")

    if report["dropped"]:
        click.echo("")
        click.echo("dropped by the token budget:")
        for name in report["dropped"]:
            click.echo(f"  {name}")

    if report["directives"]:
        click.echo("")
        click.echo("execution directives (behavioral, no file injection):")
        for flag in report["directives"]:
            click.echo(f"  {flag}")

    if report["notices"]:
        click.echo("")
        click.echo("loader notices:")
        for note in report["notices"]:
            click.echo(f"  {note}")


@context_group.command(name="reset")
@click.option(
    "--session",
    "session_id",
    default=None,
    metavar="ID",
    help="Session to reset. Defaults to $CLAUDE_CODE_SESSION_ID, then to the "
    "project-only cache name.",
)
def context_reset_cmd(session_id):
    """
    Delete this project's context dedup cache so contexts re-inject.

    The same reset the SessionStart hook runs on /clear and /compact (as
    `superclaude hook context_reset`), exposed with a human-readable report.

    Also prunes hook state older than 7 days and the MCP fallback ledger, so
    MCP fallback hints re-arm. Everything removed is a rebuildable cache.

    The target is resolved as: --session, then $CLAUDE_CODE_SESSION_ID, then the
    project-only cache name. That variable is not set in every environment, so
    the resolved path and the removed count are always printed.

    Examples:
        superclaude context reset
        superclaude context reset --session abc123
    """
    import os

    from superclaude.scripts.context_reset import reset_context_cache
    from superclaude.utils import context_cache_file

    if session_id:
        source = "--session"
    else:
        session_id = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
        source = "$CLAUDE_CODE_SESSION_ID" if session_id else "project-only fallback"

    # Mirrors reset_context_cache's own target list (context_reset.py): the
    # session file, plus the project-only name a pre-session-keying run left.
    # De-duplicated because session_slug() strips an id to [A-Za-z0-9_-], so one
    # that sanitizes to empty (`--session '///'`) names the same file twice —
    # printed twice, and counted twice in "reset N cache file(s)".
    candidates = [context_cache_file(session_id)]
    if session_id:
        candidates.append(context_cache_file())
    targets = list(dict.fromkeys(candidates))

    click.echo(f"session: {session_id or '(none)'} — from {source}")
    for target in targets:
        click.echo(f"cache:   {target}")

    existed = [t for t in targets if t.exists()]
    reset_context_cache(session_id)
    removed = [t for t in existed if not t.exists()]

    for target in removed:
        click.echo(f"removed: {target}")
    if removed:
        click.echo(f"reset {len(removed)} cache file(s)")
    else:
        looked = ", ".join(str(t) for t in targets)
        click.echo(f"nothing to reset (looked at {looked})")


if __name__ == "__main__":
    main()
