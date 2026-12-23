"""Unit tests for install_git_exclude module.

Covers add/remove of the SC local-scope marker block in
``.git/info/exclude``, idempotency, legacy ``.gitignore`` migration,
non-git silent skip, and worktree pointer-file handling.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import git, init_git_repo


@pytest.fixture(autouse=True)
def _isolated_git_config(isolated_git_config) -> None:
    """The developer's global git config (templates, excludes file) must not
    decide any test here; the resolver asks git itself, so repos are real."""


@pytest.fixture
def non_git_dir(tmp_path: Path, monkeypatch) -> Path:
    """A directory with no ``.git`` at all, and none above it.

    The resolver walks up to an enclosing repository, so the ceiling keeps a
    developer's repository around the temp directory out of the answer.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    return tmp_path


@pytest.fixture
def worktree_dir(tmp_path: Path) -> Path:
    """A linked worktree as ``git worktree add`` lays it out.

    Layout:
        tmp_path/main/.git/                          ← common gitdir
        tmp_path/main/.git/info/                     ← the info/exclude git reads
        tmp_path/main/.git/worktrees/feature/        ← worktree-specific gitdir
        tmp_path/main/.git/worktrees/feature/commondir  ← "../.." (relative)
        tmp_path/main/.git/worktrees/feature/info/   ← present; its exclude is never read
        tmp_path/feature/.git                        ← worktree pointer file

    The per-worktree ``info/`` is created so a regression back to it has
    somewhere to land and the assertions can see it.
    """
    main = init_git_repo(tmp_path / "main")
    worktree_root = tmp_path / "feature"
    git("-C", str(main), "worktree", "add", "-q", str(worktree_root))
    (main / ".git" / "worktrees" / "feature" / "info").mkdir(exist_ok=True)
    return worktree_root


class TestResolveGitExcludeFile:
    def test_regular_repo_returns_info_exclude(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        result = _resolve_git_exclude_file(git_repo)
        assert result == (git_repo / ".git" / "info" / "exclude", "")

    def test_non_git_dir_returns_none(self, non_git_dir: Path):
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        assert _resolve_git_exclude_file(non_git_dir) is None

    def test_a_subdirectory_resolves_to_the_enclosing_repository(self, git_repo: Path):
        """A root inside a repository is that repository's: git reads only the
        top level's exclude file, so the block goes there, its patterns
        prefixed with the root's path from the top level."""
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        sub = git_repo / "pkg" / "sub"
        sub.mkdir(parents=True)
        exclude_file, prefix = _resolve_git_exclude_file(sub)
        assert (
            exclude_file.resolve() == (git_repo / ".git" / "info" / "exclude").resolve()
        )
        assert prefix == "pkg/sub/"

    def test_worktree_pointer_resolves_to_the_common_info_exclude(
        self, worktree_dir: Path
    ):
        """Git reads ``info/exclude`` through the common dir (per file:
        ``info/sparse-checkout`` stays per-worktree); the per-worktree
        ``info/exclude`` is never consulted (git 2.55, measured 2026-09-05).
        Until that day this resolver returned the per-worktree file."""
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        result, prefix = _resolve_git_exclude_file(worktree_dir)
        expected = worktree_dir.parent / "main" / ".git" / "info" / "exclude"
        assert result.resolve() == expected.resolve()
        assert "worktrees" not in result.parts
        assert prefix == ""

    def test_absolute_commondir_is_followed(self, worktree_dir: Path):
        """``commondir`` may be absolute (worktrees can live anywhere)."""
        main_gitdir = worktree_dir.parent / "main" / ".git"
        commondir = main_gitdir / "worktrees" / "feature" / "commondir"
        commondir.write_text(f"{main_gitdir.resolve().as_posix()}\n", encoding="utf-8")
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        result, _prefix = _resolve_git_exclude_file(worktree_dir)
        assert result.resolve() == (main_gitdir / "info" / "exclude").resolve()

    def test_pointer_without_commondir_uses_the_gitdir_itself(self, tmp_path: Path):
        """A ``--separate-git-dir`` checkout (like a submodule's
        ``.git/modules/<name>``) has a pointer file whose gitdir is a complete
        git directory with no ``commondir`` — its own ``info/exclude`` is the
        one git reads."""
        gitdir = tmp_path / "elsewhere" / "repo.git"
        gitdir.parent.mkdir()
        root = tmp_path / "wt"
        root.mkdir()
        git("init", "-q", f"--separate-git-dir={gitdir}", str(root))
        assert (root / ".git").is_file()
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        result, _prefix = _resolve_git_exclude_file(root)
        assert result.resolve() == (gitdir / "info" / "exclude").resolve()

    def test_stale_commondir_returns_none_and_creates_nothing(self, worktree_dir: Path):
        """A worktree whose repository moved or was deleted still has a
        ``commondir``; following it blindly had ``add_git_exclude`` mkdir the
        vanished git directory and report success (probed 2026-09-05)."""
        gone = worktree_dir.parent / "GONE" / "repo.git"
        commondir = (
            worktree_dir.parent
            / "main"
            / ".git"
            / "worktrees"
            / "feature"
            / "commondir"
        )
        commondir.write_text(f"{gone.as_posix()}\n", encoding="utf-8")
        from superclaude.cli.install_git_exclude import (
            _resolve_git_exclude_file,
            add_git_exclude,
        )

        assert _resolve_git_exclude_file(worktree_dir) is None
        ok, msg = add_git_exclude(worktree_dir)
        assert ok and "No enclosing git repository" in msg
        assert not gone.exists(), "conjured a git directory for a stale worktree"

    def test_stale_pointer_file_returns_none_and_creates_nothing(
        self, worktree_dir: Path
    ):
        """The repository a worktree's ``.git`` file points into moved
        (``git rev-parse`` exits 128): nothing to write, nothing conjured."""
        main = worktree_dir.parent / "main"
        main.rename(worktree_dir.parent / "moved")
        from superclaude.cli.install_git_exclude import (
            _resolve_git_exclude_file,
            add_git_exclude,
        )

        assert _resolve_git_exclude_file(worktree_dir) is None
        ok, msg = add_git_exclude(worktree_dir)
        assert ok and "No enclosing git repository" in msg
        assert not main.exists(), "conjured a git directory for a stale worktree"

    def test_malformed_git_pointer_file_returns_none(self, non_git_dir: Path):
        tmp_path = non_git_dir
        (tmp_path / ".git").write_text("not a gitdir pointer\n", encoding="utf-8")
        from superclaude.cli.install_git_exclude import _resolve_git_exclude_file

        assert _resolve_git_exclude_file(tmp_path) is None


class TestRepositorySubdirectoryInstall:
    """A local install in a repository's subdirectory writes the exclude block
    into the enclosing repository, and doctor fails when that block is missing:
    without it git at the top level sees every installed file as untracked."""

    @staticmethod
    def _install_local(root: Path) -> Path:
        from superclaude.cli.install_components import install_all

        base = root / ".claude"
        ok, message = install_all(base_path=base, force=False, scope="local")
        assert ok, message
        return base

    def test_local_install_in_repo_subdirectory_writes_prefixed_exclude(
        self, git_repo: Path
    ):
        from superclaude.cli.install_git_exclude import MARKER_START

        pkg = git_repo / "pkg"
        pkg.mkdir()
        self._install_local(pkg)

        exclude = (git_repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        assert MARKER_START in exclude
        block = exclude[exclude.index(MARKER_START) :].splitlines()
        assert "pkg/.claude/commands/sc/" in block
        assert "pkg/CLAUDE.local.md" in block
        status = git("-C", str(git_repo), "status", "--porcelain").stdout
        assert status == "", status

    def test_doctor_fails_when_subdir_local_install_has_no_exclude_block(
        self, git_repo: Path
    ):
        from superclaude.cli.doctor import _check_git_exclude
        from superclaude.cli.install_git_exclude import remove_git_exclude

        pkg = git_repo / "pkg"
        pkg.mkdir()
        base = self._install_local(pkg)
        assert _check_git_exclude(base, "local")["passed"]

        ok, message = remove_git_exclude(pkg)
        assert ok, message
        check = _check_git_exclude(base, "local")
        assert not check["passed"], check


class TestInstallsInSeveralDirectories:
    """Each install directory of a clone keeps its own block in the one
    ``info/exclude`` git reads."""

    ROOTS = ("", "a", "b")

    def _install(self, repo: Path) -> dict[str, Path]:
        bases = {}
        for name in self.ROOTS:
            root = repo / name
            root.mkdir(exist_ok=True)
            bases[name] = TestRepositorySubdirectoryInstall._install_local(root)
        return bases

    @staticmethod
    def _status(repo: Path) -> str:
        return git("-C", str(repo), "status", "--porcelain").stdout

    def test_a_later_install_keeps_the_earlier_ones_excluded(self, git_repo: Path):
        from superclaude.cli.doctor import _check_git_exclude

        bases = self._install(git_repo)

        assert self._status(git_repo) == ""
        for base in bases.values():
            assert _check_git_exclude(base, "local")["passed"], base

    def test_a_reinstall_replaces_only_its_own_block(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import MARKER_START, add_git_exclude

        self._install(git_repo)
        for name in self.ROOTS:
            ok, message = add_git_exclude(git_repo / name, "local")
            assert ok, message

        exclude = git_repo / ".git" / "info" / "exclude"
        text = exclude.read_text(encoding="utf-8")
        assert text.count(MARKER_START) == len(self.ROOTS)
        assert self._status(git_repo) == ""

    @pytest.mark.parametrize("gone", ROOTS)
    def test_removal_takes_only_its_own_block(self, git_repo: Path, gone: str):
        from superclaude.cli.install_git_exclude import (
            has_exclude_block,
            remove_git_exclude,
        )

        self._install(git_repo)
        ok, message = remove_git_exclude(git_repo / gone)

        assert ok, message
        for name in self.ROOTS:
            assert has_exclude_block(git_repo / name) is (name != gone), name

    def test_removing_every_install_restores_the_file(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import remove_git_exclude

        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("# mine\nscratch/\n", encoding="utf-8")
        self._install(git_repo)
        for name in self.ROOTS:
            ok, message = remove_git_exclude(git_repo / name)
            assert ok, message

        assert exclude.read_text(encoding="utf-8") == "# mine\nscratch/\n"

    def test_a_project_install_elsewhere_gives_no_replaced_local_warning(
        self, git_repo: Path
    ):
        from superclaude.cli.install_git_exclude import add_git_exclude

        (git_repo / "a").mkdir()
        assert add_git_exclude(git_repo, "local")[0]
        _ok, elsewhere = add_git_exclude(git_repo / "a", "project")
        _ok, in_place = add_git_exclude(git_repo, "project")

        assert "replaced a local-scope block" not in elsewhere
        assert "replaced a local-scope block" in in_place

    def test_a_directory_name_with_glob_characters_matches_its_own_block(
        self, git_repo: Path
    ):
        from superclaude.cli.install_git_exclude import (
            has_exclude_block,
            remove_git_exclude,
        )

        odd = git_repo / "#a[1]"
        odd.mkdir()
        TestRepositorySubdirectoryInstall._install_local(odd)
        assert self._status(git_repo) == ""
        assert has_exclude_block(odd)
        assert remove_git_exclude(odd)[0]
        assert not has_exclude_block(odd)

    @pytest.mark.parametrize(
        "markers",
        [
            "new( old( )old )new",
            "old( new( )new )old",
            "new( old( )new )old",
            "new( old( new( )new mine )old",
            "old( mine new( )old new( )new",
        ],
    )
    def test_overlapping_blocks_leave_the_users_lines(
        self, git_repo: Path, markers: str
    ):
        from superclaude.cli.install_git_exclude import (
            _LEGACY_MARKER_PAIRS,
            MARKER_END,
            MARKER_START,
            remove_git_exclude,
        )

        text = {
            "new(": MARKER_START,
            ")new": MARKER_END,
            "old(": _LEGACY_MARKER_PAIRS[0][0],
            ")old": _LEGACY_MARKER_PAIRS[0][1],
        }
        lines = ["u1"]
        for marker in markers.split():
            if marker == "mine":
                lines.append("u-inside")
            else:
                lines += [text[marker], ".claude/.superclaude_hooks/"]
        lines += ["u2", "u3", "u4 long"]
        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")

        wanted = [line for line in lines if line.startswith("u")]
        for _ in range(2):  # what is left must not pair up on a later run
            assert remove_git_exclude(git_repo)[0]
            kept = exclude.read_text(encoding="utf-8").splitlines()
            assert [line for line in kept if line.startswith("u")] == wanted

    @pytest.mark.parametrize("action", ["add", "remove"])
    def test_a_block_overlapping_another_directorys_keeps_the_users_line(
        self, git_repo: Path, action: str
    ):
        from superclaude.cli.install_git_exclude import (
            _LEGACY_MARKER_PAIRS,
            MARKER_END,
            MARKER_START,
            add_git_exclude,
            remove_git_exclude,
        )

        old_start, old_end = _LEGACY_MARKER_PAIRS[0]
        lines = ["a/", MARKER_START, "pkg/.claude/.superclaude_hooks/", old_start]
        lines += [MARKER_END, "keep-me/", old_end, "z/"]
        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")

        run = add_git_exclude if action == "add" else remove_git_exclude
        assert run(git_repo)[0]

        kept = exclude.read_text(encoding="utf-8").splitlines()
        assert {"a/", "keep-me/", "z/"} <= set(kept)
        assert "pkg/.claude/.superclaude_hooks/" in kept

    @pytest.mark.parametrize("action", ["add", "remove"])
    def test_a_tangle_of_blocks_and_stray_markers_keeps_the_users_lines(
        self, git_repo: Path, action: str
    ):
        from superclaude.cli.install_git_exclude import (
            _LEGACY_MARKER_PAIRS,
            MARKER_END,
            MARKER_START,
            add_git_exclude,
            has_exclude_block,
            remove_git_exclude,
        )

        old_start, old_end = _LEGACY_MARKER_PAIRS[0]
        lines = ["a/", old_start, "pkg/.claude/.superclaude_hooks/", "keep-me/"]
        lines += [MARKER_START, old_end, MARKER_START, ".claude/.superclaude_hooks/"]
        lines += [MARKER_END, "z/"]
        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")
        pkg = git_repo / "pkg"
        pkg.mkdir()

        run = add_git_exclude if action == "add" else remove_git_exclude
        assert run(pkg)[0]

        kept = exclude.read_text(encoding="utf-8").splitlines()
        assert {"a/", "keep-me/", "z/"} <= set(kept)
        assert has_exclude_block(git_repo)
        assert has_exclude_block(pkg) is (action == "add")

    def test_a_line_the_user_added_inside_the_block_stays(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            add_git_exclude,
            remove_git_exclude,
        )

        exclude = git_repo / ".git" / "info" / "exclude"
        assert add_git_exclude(git_repo, "local")[0]
        text = exclude.read_text(encoding="utf-8")
        exclude.write_text(text.replace(MARKER_END, "mine/\n" + MARKER_END), "utf-8")

        assert add_git_exclude(git_repo, "local")[0]
        assert remove_git_exclude(git_repo)[0]

        kept = exclude.read_text(encoding="utf-8")
        assert "mine/" in kept.splitlines()
        assert ".claude/" not in kept and "CLAUDE.local.md" not in kept

    def test_a_doubled_marker_does_not_pair_across_the_users_lines(
        self, git_repo: Path
    ):
        """Neither at once nor on a later run, when one marker is left over."""
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            MARKER_START,
            add_git_exclude,
            remove_git_exclude,
        )

        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        lines = ["u1", MARKER_START, "u2", MARKER_START, ".claude/.superclaude_hooks/"]
        lines += [MARKER_END, "keep-me/", "*.secret", MARKER_END, "u3"]
        exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")

        for _ in range(2):
            assert remove_git_exclude(git_repo)[0]
            assert add_git_exclude(git_repo, "local")[0]
        assert remove_git_exclude(git_repo)[0]

        kept = exclude.read_text(encoding="utf-8").splitlines()
        assert [line for line in kept if line and not line.startswith("# ")] == [
            "u1",
            "u2",
            "keep-me/",
            "*.secret",
            "u3",
        ]

    def test_a_directory_name_with_a_unicode_line_separator(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            _build_block,
            _strip_block,
        )

        prefix = "a\u2028b/"
        block = _build_block("local", prefix)
        assert MARKER_START not in _strip_block(block, prefix)[0]

    def test_an_unterminated_marker_does_not_swallow_the_next_block(
        self, git_repo: Path
    ):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
            remove_git_exclude,
        )

        exclude = git_repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"{MARKER_START}\nmine/\n", encoding="utf-8")
        assert add_git_exclude(git_repo, "local")[0]
        assert remove_git_exclude(git_repo)[0]

        assert "mine/" in exclude.read_text(encoding="utf-8")


class TestAddLocalGitExclude:
    def test_creates_block_in_empty_repo(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            MARKER_START,
            add_git_exclude,
        )

        ok, msg = add_git_exclude(git_repo)
        assert ok, msg
        exclude = (git_repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        assert MARKER_START in exclude
        assert MARKER_END in exclude
        assert ".claude/commands/sc/" in exclude
        assert "CLAUDE.local.md" in exclude

    def test_preserves_existing_exclude_content(self, git_repo: Path):
        exclude_file = git_repo / ".git" / "info" / "exclude"
        exclude_file.write_text(
            "# existing\n.beads/\n**/RECOVERY*.md\n", encoding="utf-8"
        )
        from superclaude.cli.install_git_exclude import add_git_exclude

        ok, _ = add_git_exclude(git_repo)
        assert ok
        content = exclude_file.read_text(encoding="utf-8")
        assert ".beads/" in content
        assert "**/RECOVERY*.md" in content
        assert "# existing" in content

    def test_idempotent_no_duplication(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
        )

        add_git_exclude(git_repo)
        add_git_exclude(git_repo)
        content = (git_repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        assert content.count(MARKER_START) == 1

    def test_non_git_dir_silent_skip(self, non_git_dir: Path):
        from superclaude.cli.install_git_exclude import add_git_exclude

        ok, msg = add_git_exclude(non_git_dir)
        assert ok
        assert "No enclosing git repository" in msg
        assert not (non_git_dir / ".gitignore").exists()

    def test_worktree_writes_to_the_common_exclude(self, worktree_dir: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
        )

        ok, _ = add_git_exclude(worktree_dir)
        assert ok
        main_gitdir = worktree_dir.parent / "main" / ".git"
        common_exclude = main_gitdir / "info" / "exclude"
        assert MARKER_START in common_exclude.read_text(encoding="utf-8")
        dead_exclude = main_gitdir / "worktrees" / "feature" / "info" / "exclude"
        assert not dead_exclude.exists(), "wrote the file git never reads"

    def test_worktree_remove_and_has_act_on_the_clones_one_file(
        self, worktree_dir: Path
    ):
        """One exclude file per clone: a block written from the worktree is
        visible from the main checkout, and removing it from the worktree
        un-excludes the main checkout too — git's layout, not a choice."""
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
            has_exclude_block,
            remove_git_exclude,
        )

        main_root = worktree_dir.parent / "main"
        ok, _ = add_git_exclude(worktree_dir)
        assert ok
        assert has_exclude_block(worktree_dir)
        assert has_exclude_block(main_root)

        ok, msg = remove_git_exclude(worktree_dir)
        assert ok and "removed" in msg
        assert not has_exclude_block(worktree_dir)
        assert not has_exclude_block(main_root)
        common_exclude = main_root / ".git" / "info" / "exclude"
        assert MARKER_START not in common_exclude.read_text(encoding="utf-8")

    def test_legacy_gitignore_block_migrated(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            MARKER_START,
            add_git_exclude,
        )

        legacy = (
            "# project shared\n"
            "node_modules/\n"
            f"\n{MARKER_START}\n.claude/commands/sc/\n{MARKER_END}\n"
        )
        gitignore = git_repo / ".gitignore"
        gitignore.write_text(legacy, encoding="utf-8")
        ok, _ = add_git_exclude(git_repo)
        assert ok
        # Legacy gitignore should no longer contain the SC block
        gi_content = gitignore.read_text(encoding="utf-8")
        assert MARKER_START not in gi_content
        assert "node_modules/" in gi_content
        # New location should
        exclude_content = (git_repo / ".git" / "info" / "exclude").read_text(
            encoding="utf-8"
        )
        assert MARKER_START in exclude_content


class TestRemoveLocalGitExclude:
    def test_removes_block_preserves_other_content(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
            remove_git_exclude,
        )

        exclude_file = git_repo / ".git" / "info" / "exclude"
        exclude_file.write_text("# template\n.beads/\n", encoding="utf-8")
        add_git_exclude(git_repo)
        ok, _ = remove_git_exclude(git_repo)
        assert ok
        content = exclude_file.read_text(encoding="utf-8")
        assert MARKER_START not in content
        assert ".beads/" in content
        assert "# template" in content

    def test_no_block_present_is_success(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import remove_git_exclude

        ok, msg = remove_git_exclude(git_repo)
        assert ok
        assert "had no sc block" in msg.lower() or "not found" in msg.lower()

    def test_non_git_dir_is_success(self, non_git_dir: Path):
        from superclaude.cli.install_git_exclude import remove_git_exclude

        ok, _ = remove_git_exclude(non_git_dir)
        assert ok

    def test_legacy_gitignore_block_also_removed(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            MARKER_START,
            remove_git_exclude,
        )

        legacy = (
            f"# shared\nnode_modules/\n\n"
            f"{MARKER_START}\n.claude/commands/sc/\n{MARKER_END}\n"
        )
        gitignore = git_repo / ".gitignore"
        gitignore.write_text(legacy, encoding="utf-8")
        ok, _ = remove_git_exclude(git_repo)
        assert ok
        gi_content = gitignore.read_text(encoding="utf-8")
        assert MARKER_START not in gi_content
        assert "node_modules/" in gi_content


class TestHasFunctions:
    def test_has_exclude_block_true_after_add(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            add_git_exclude,
            has_exclude_block,
        )

        assert not has_exclude_block(git_repo)
        add_git_exclude(git_repo)
        assert has_exclude_block(git_repo)

    def test_has_legacy_gitignore_block_true_when_present(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_END,
            MARKER_START,
            has_legacy_gitignore_block,
        )

        gitignore = git_repo / ".gitignore"
        gitignore.write_text(f"{MARKER_START}\n.foo\n{MARKER_END}\n", encoding="utf-8")
        assert has_legacy_gitignore_block(git_repo)

    def test_has_legacy_false_when_no_gitignore(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import has_legacy_gitignore_block

        assert not has_legacy_gitignore_block(git_repo)


class TestAgentMemoryLocalIsExcluded:
    """Local scope is the personal, gitignored install — its memory must be too.

    Creating the store at install time makes this material: without the entry,
    the first agent to write memory leaves untracked files in a team repository.
    """

    def test_entry_present(self):
        from superclaude.cli.install_git_exclude import _collect_entries

        assert ".claude/agent-memory-local/" in _collect_entries()


class TestFrameworkStateIsExcluded:
    """Runtime state the framework writes into the worktree must not be untracked.

    A local install left `.claude/.superclaude_hooks/` and any un-promoted
    `.claude/insights.pending.jsonl` visible to `git status`, which is both noise
    in the user's own diff and the signal the Stop hook reads as "this session
    changed code".
    """

    def test_runtime_paths_are_listed(self):
        from superclaude.cli.install_git_exclude import _collect_entries

        entries = _collect_entries()

        for path in (
            ".claude/.superclaude_hooks/",
            ".claude/insights.pending.jsonl",
            ".claude/agent-memory/",
            ".claude/agent-memory-local/",
        ):
            assert path in entries, f"{path} is written at runtime but not excluded"


class TestProjectScopeBlock:
    """What project scope may and may not keep out of the team's history.

    Project scope exists so the team shares `.claude/` — content and the hook
    registration alike. Every hook command is `superclaude hook <name>`, so
    settings.json and hooks/hooks.json are the same bytes on every checkout,
    and nothing an install writes is per-developer except runtime state.
    (Releases before the console entry baked the installing machine's absolute
    interpreter into both, and had to exclude them per clone.)
    """

    def test_block_excludes_only_runtime_state(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import _collect_entries

        entries = _collect_entries("project")

        assert entries == [
            ".claude/.superclaude_hooks/",
            ".claude/insights.pending.jsonl",
        ]

    def test_block_leaves_shared_content_tracked(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import _collect_entries

        entries = _collect_entries("project")

        for shared in (
            ".claude/superclaude/",
            ".claude/commands/sc/",
            ".claude/settings.json",
            ".claude/hooks/hooks.json",
        ):
            assert shared not in entries, (
                f"{shared} is machine-independent content; excluding it would "
                "defeat the scope"
            )
        assert not any(e.startswith(".claude/agents/") for e in entries)

    def test_local_scope_still_excludes_everything_it_installs(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import _collect_entries

        entries = _collect_entries("local")

        assert ".claude/superclaude/" in entries
        assert ".claude/commands/sc/" in entries
        assert ".claude/settings.local.json" in entries

    def test_written_block_reflects_the_scope(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            MARKER_START,
            add_git_exclude,
        )

        ok, msg = add_git_exclude(git_repo, "project")

        assert ok, msg
        content = (git_repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        assert MARKER_START in content
        assert ".claude/.superclaude_hooks/" in content
        assert ".claude/settings.json" not in content
        assert ".claude/superclaude/" not in content


class TestMarkerGenerationMigration:
    """The marker lost its ``(local scope)`` label once project scope used it.

    An install predating the rename must have its block replaced, not joined by
    a second one — two blocks would leave stale patterns behind forever.
    """

    def test_legacy_block_is_replaced_not_duplicated(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            _LEGACY_MARKER_PAIRS,
            MARKER_START,
            add_git_exclude,
        )

        legacy_start, legacy_end = _LEGACY_MARKER_PAIRS[0]
        exclude_file = git_repo / ".git" / "info" / "exclude"
        exclude_file.write_text(
            f"{legacy_start}\n.claude/stale-entry/\n{legacy_end}\n",
            encoding="utf-8",
        )

        ok, msg = add_git_exclude(git_repo, "local")

        assert ok, msg
        content = exclude_file.read_text(encoding="utf-8")
        assert legacy_start not in content
        assert ".claude/stale-entry/" not in content
        assert content.count(MARKER_START) == 1

    def test_removal_strips_a_legacy_block(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import (
            _LEGACY_MARKER_PAIRS,
            remove_git_exclude,
        )

        legacy_start, legacy_end = _LEGACY_MARKER_PAIRS[0]
        exclude_file = git_repo / ".git" / "info" / "exclude"
        exclude_file.write_text(
            f"user-pattern\n{legacy_start}\n.claude/superclaude/\n{legacy_end}\n",
            encoding="utf-8",
        )

        ok, msg = remove_git_exclude(git_repo)

        assert ok, msg
        content = exclude_file.read_text(encoding="utf-8")
        assert legacy_start not in content
        assert "user-pattern" in content


class TestFindTeamIgnores:
    """`git check-ignore -v` names the rule that hides a registration file."""

    def test_a_gitignore_rule_is_reported_with_its_source_and_line(
        self, git_repo: Path
    ):
        from superclaude.cli.install_git_exclude import find_team_ignores

        repo = git_repo
        (repo / ".gitignore").write_text(
            "# team rules\n.claude/settings.json\n", encoding="utf-8"
        )

        found = find_team_ignores(
            repo, [".claude/settings.json", ".claude/hooks/hooks.json"]
        )

        assert found == [(".gitignore", "2", ".claude/settings.json")]

    def test_nothing_ignored_is_an_empty_list(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import find_team_ignores

        assert find_team_ignores(git_repo, [".claude/settings.json"]) == []

    def test_a_tracked_file_is_never_reported(self, git_repo: Path):
        """git's own rule: an already-committed registration stays quiet even
        when a later ignore rule matches it."""
        from superclaude.cli.install_git_exclude import find_team_ignores

        repo = git_repo
        target = repo / ".claude" / "settings.json"
        target.parent.mkdir(parents=True)
        target.write_text("{}", encoding="utf-8")
        git("-C", str(repo), "add", ".claude/settings.json")
        git("-C", str(repo), "commit", "-q", "-m", "track")
        (repo / ".gitignore").write_text(".claude/settings.json\n", encoding="utf-8")

        assert find_team_ignores(repo, [".claude/settings.json"]) == []

    def test_a_non_repository_is_an_empty_list(self, tmp_path: Path):
        from superclaude.cli.install_git_exclude import find_team_ignores

        assert find_team_ignores(tmp_path, [".claude/settings.json"]) == []

    def test_a_negation_that_whitelists_the_file_is_not_an_ignore(self, git_repo: Path):
        """`.claude/*` + `!.claude/settings.json` is the common way to commit the
        registration while hiding the rest of .claude; check-ignore -v prints the
        negation as the winning rule, and it must not be reported as hiding."""
        from superclaude.cli.install_git_exclude import find_team_ignores

        repo = git_repo
        (repo / ".gitignore").write_text(
            ".claude/*\n!.claude/settings.json\n", encoding="utf-8"
        )

        found = find_team_ignores(
            repo, [".claude/settings.json", ".claude/hooks/hooks.json"]
        )

        assert found == [(".gitignore", "1", ".claude/hooks/hooks.json")]

    def test_a_per_clone_exclude_rule_is_not_a_team_rule(self, git_repo: Path):
        from superclaude.cli.install_git_exclude import find_team_ignores

        repo = git_repo
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "exclude").write_text(
            ".claude/settings.json\n", encoding="utf-8"
        )

        assert find_team_ignores(repo, [".claude/settings.json"]) == []


class TestCheckIgnoreParsing:
    """The `-v` line format, incl. a Windows drive letter in the source."""

    def test_a_drive_letter_source_keeps_its_line_number(self):
        from superclaude.cli.install_git_exclude import _parse_check_ignore

        line = "C:/Users/alice/.gitignore_global:3:.claude/settings.json\t.claude/settings.json"

        assert _parse_check_ignore(line + "\n") == [
            ("C:/Users/alice/.gitignore_global", "3", ".claude/settings.json")
        ]

    def test_negations_and_info_exclude_sources_are_dropped(self):
        from superclaude.cli.install_git_exclude import _parse_check_ignore

        stdout = (
            ".gitignore:2:!.claude/settings.json\t.claude/settings.json\n"
            ".git/info/exclude:49:.claude/hooks/hooks.json\t.claude/hooks/hooks.json\n"
            ".gitignore:7:.claude/agents/\t.claude/agents/x.md\n"
        )

        assert _parse_check_ignore(stdout) == [
            (".gitignore", "7", ".claude/agents/x.md")
        ]


class TestSharedDirectoriesAreExcludedPerFile:
    """`agents/` and `output-styles/` are Claude Code's, shared with user files.

    A local-scope install must exclude exactly the shipped filenames there: a
    directory-level ignore would hide a team's hand-written agent or style, and
    a missing entry leaves the personal install visible to `git status`.
    Project scope tracks them — that is what the scope is for.
    """

    def test_local_scope_lists_each_shipped_style_file(self):
        from superclaude.cli.install_git_exclude import _collect_entries
        from superclaude.cli.install_paths import shipped_md_names

        entries = _collect_entries("local")

        shipped = shipped_md_names("output-styles")
        assert shipped, "no output style ships"
        for name in shipped:
            assert f".claude/output-styles/{name}" in entries
        assert ".claude/output-styles/" not in entries, "directory-level ignore"

    def test_local_scope_still_lists_each_agent_file(self):
        from superclaude.cli.install_git_exclude import _collect_entries
        from superclaude.cli.install_paths import shipped_md_names

        entries = _collect_entries("local")

        for name in shipped_md_names("agents"):
            assert f".claude/agents/{name}" in entries

    def test_project_scope_tracks_them(self):
        from superclaude.cli.install_git_exclude import _collect_entries

        entries = _collect_entries("project")

        assert not any(e.startswith(".claude/output-styles/") for e in entries)
