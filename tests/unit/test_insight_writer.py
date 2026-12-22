"""Unit tests for insight_writer.

Covers: append (escaping, validation, annotation refs), harvest (marker
detection, dedup, isMeta/assistant skip), review/promote round-trip,
pending-count, _project_dir using the shared Claude Code projects-dir encoder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path

import pytest

from superclaude.scripts import insight_writer as iw
from tests.conftest import init_git_repo


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """Run each test in an isolated project so .claude/ paths don't collide.

    CLAUDE_PROJECT_DIR is what project_root() anchors on, so chdir alone would
    let the insight files resolve to the real repo.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    return tmp_path


# ---------- _project_dir (shared Claude Code projects-dir encoder) ----------


class TestProjectDir:
    def test_windows_double_dash_after_drive(self, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: Path("H:/fakehome"))
        # ':\' becomes '--' (each separator → one dash, no coalescing)
        assert iw._project_dir(r"C:\Users\ajitta").name == "C--Users-ajitta"

    def test_unix_path(self, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: Path("H:/fakehome"))
        assert iw._project_dir("/home/ajitta/repo").name == "-home-ajitta-repo"

    def test_dotted_path_matches_observed_folder(self, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: Path("H:/fakehome"))
        # Observed in ~/.claude/projects/: '.' is encoded too. Keeping it named
        # a folder Claude Code never creates, so the transcript fallback found
        # nothing for any dotted cwd.
        assert (
            iw._project_dir(r"C:\Users\ajitta\.claude\mem-observer\sessions").name
            == "C--Users-ajitta--claude-mem-observer-sessions"
        )

    def test_uses_shared_encoder(self, monkeypatch):
        from superclaude.utils import claude_projects_dir_name

        fake_home = Path("H:/fakehome")
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        cwd = r"C:\Users\x\my_repo\.worktrees\a"
        assert iw._project_dir(cwd) == (
            fake_home / ".claude" / "projects" / claude_projects_dir_name(cwd)
        )
        assert not hasattr(iw, "_encode_cwd"), (
            "insight_writer must not keep its own copy of the encoder"
        )


# ---------- append ----------


def _run_append(json_str: str) -> int:
    return iw.cmd_append(argparse.Namespace(json=json_str))


class TestAppend:
    def test_escaping_special_chars(self, workdir):
        rc = _run_append(
            json.dumps(
                {
                    "type": "discovery",
                    "insight": 'quotes "x" backslash \\ unicode 한글 newline\nstill ok',
                }
            )
        )
        assert rc == 0
        line = (
            (workdir / ".claude" / "insights.jsonl").read_text(encoding="utf-8").strip()
        )
        d = json.loads(line)
        assert d["insight"].startswith('quotes "x"')
        assert "한글" in d["insight"]

    def test_auto_fills_ts_and_author(self, workdir):
        rc = _run_append(json.dumps({"type": "feedback", "insight": "x"}))
        assert rc == 0
        d = json.loads(
            (workdir / ".claude" / "insights.jsonl").read_text(encoding="utf-8")
        )
        assert "ts" in d
        assert d["author"]  # non-empty

    def test_rejects_invalid_type(self, workdir, capsys):
        rc = _run_append(json.dumps({"type": "bogus", "insight": "x"}))
        assert rc == 2
        assert "invalid type" in capsys.readouterr().err

    def test_rejects_missing_required(self, workdir, capsys):
        rc = _run_append(json.dumps({"type": "feedback"}))
        assert rc == 2
        assert "missing required" in capsys.readouterr().err

    def test_batch_append(self, workdir):
        rc = _run_append(
            json.dumps(
                [
                    {"type": "feedback", "insight": "a"},
                    {"type": "decision", "insight": "b"},
                ]
            )
        )
        assert rc == 0
        lines = (
            (workdir / ".claude" / "insights.jsonl")
            .read_text(encoding="utf-8")
            .strip()
            .split("\n")
        )
        assert len(lines) == 2

    def test_annotation_requires_ref_ts(self, workdir, capsys):
        rc = _run_append(json.dumps({"type": "annotation", "insight": "x"}))
        assert rc == 2
        assert "ref_ts" in capsys.readouterr().err

    def test_annotation_ref_must_exist(self, workdir, capsys):
        rc = _run_append(
            json.dumps(
                {
                    "type": "annotation",
                    "insight": "x",
                    "ref_ts": "2999-01-01T00:00:00+09:00",
                }
            )
        )
        assert rc == 2
        assert "does not match" in capsys.readouterr().err

    def test_annotation_ref_to_existing_passes(self, workdir):
        # Create a real entry first
        _run_append(
            json.dumps(
                {
                    "type": "discovery",
                    "insight": "base",
                    "ts": "2026-04-25T22:00:00+09:00",
                }
            )
        )
        rc = _run_append(
            json.dumps(
                {
                    "type": "annotation",
                    "insight": "links to base",
                    "ref_ts": "2026-04-25T22:00:00+09:00",
                }
            )
        )
        assert rc == 0

    def test_annotation_ref_to_other_annotation_rejected(self, workdir, capsys):
        # Create base + annotation, then try to annotate the annotation
        _run_append(
            json.dumps(
                {
                    "type": "discovery",
                    "insight": "base",
                    "ts": "2026-04-25T22:00:00+09:00",
                }
            )
        )
        _run_append(
            json.dumps(
                {
                    "type": "annotation",
                    "insight": "first ann",
                    "ref_ts": "2026-04-25T22:00:00+09:00",
                    "ts": "2026-04-25T22:01:00+09:00",
                }
            )
        )
        rc = _run_append(
            json.dumps(
                {
                    "type": "annotation",
                    "insight": "ann of ann",
                    "ref_ts": "2026-04-25T22:01:00+09:00",
                }
            )
        )
        assert rc == 2
        assert "does not match" in capsys.readouterr().err


# ---------- harvest ----------


def _make_transcript(project_dir: Path, session_id: str, records: list[dict]) -> Path:
    project_dir.mkdir(parents=True, exist_ok=True)
    p = project_dir / f"{session_id}.jsonl"
    with p.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    return p


def _harvest(workdir: Path, monkeypatch, session_id: str, source: str = "clear"):
    """Invoke harvest with a fake home so we can place transcripts."""
    fake_home = workdir / "fakehome"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    cwd_str = str(workdir)
    project_dir = iw._project_dir(cwd_str)
    return argparse.Namespace(
        cwd=cwd_str,
        session_id=session_id,
        source=source,
    ), project_dir


class TestHarvest:
    def test_extracts_user_insight_markers(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:00:00Z",
                    "message": {"role": "user", "content": "INSIGHT: dedup matters"},
                },
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u2",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:01:00Z",
                    "message": {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "INSIGHT: list content also works"}
                        ],
                    },
                },
            ],
        )
        rc = iw.cmd_harvest(ns)
        assert rc == 0
        pending = (
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
            .split("\n")
        )
        assert len(pending) == 2
        texts = [json.loads(p)["raw_text"] for p in pending]
        assert "dedup matters" in texts
        assert "list content also works" in texts

    def test_skips_meta(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": True,
                    "uuid": "u1",
                    "message": {"role": "user", "content": "INSIGHT: meta skip me"},
                },
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u2",
                    "message": {"role": "user", "content": "INSIGHT: keep me"},
                },
            ],
        )
        rc = iw.cmd_harvest(ns)
        assert rc == 0
        pending = (
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
            .split("\n")
        )
        assert len(pending) == 1
        assert "keep me" in json.loads(pending[0])["raw_text"]

    def test_idempotent(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {"role": "user", "content": "INSIGHT: dedup"},
                }
            ],
        )
        iw.cmd_harvest(ns)
        iw.cmd_harvest(ns)
        iw.cmd_harvest(ns)
        pending_path = workdir / ".claude" / "insights.pending.jsonl"
        assert len(pending_path.read_text(encoding="utf-8").strip().split("\n")) == 1

    def test_no_transcript_silent_success(self, workdir, monkeypatch):
        # No project dir at all
        fake_home = workdir / "fakehome"
        monkeypatch.setattr(Path, "home", lambda: fake_home)

        rc = iw.cmd_harvest(
            argparse.Namespace(cwd=str(workdir), session_id="missing", source="clear")
        )
        assert rc == 0
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()

    def test_no_markers_no_pending_file(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {"role": "user", "content": "no marker here"},
                }
            ],
        )
        iw.cmd_harvest(ns)
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()


# ---------- review / promote / pending-count ----------


class TestReviewPromote:
    def test_review_empty(self, workdir, capsys):
        rc = iw.cmd_review(argparse.Namespace())
        assert rc == 0
        assert "no pending" in capsys.readouterr().out

    def test_promote_round_trip(self, workdir, monkeypatch):
        # Seed pending
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:00:00Z",
                    "message": {"role": "user", "content": "INSIGHT: promote me"},
                }
            ],
        )
        iw.cmd_harvest(ns)
        assert (workdir / ".claude" / "insights.pending.jsonl").exists()

        rc = iw.cmd_promote(
            argparse.Namespace(
                index=0, type="discovery", insight=None, tags="harvest,a"
            )
        )
        assert rc == 0
        # Promoted entry in insights.jsonl
        line = (
            (workdir / ".claude" / "insights.jsonl").read_text(encoding="utf-8").strip()
        )
        d = json.loads(line)
        assert d["type"] == "discovery"
        assert d["insight"] == "promote me"
        assert d["tags"] == ["harvest", "a"]
        # Pending file removed when emptied
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()

    def test_promote_index_out_of_range(self, workdir, capsys):
        rc = iw.cmd_promote(
            argparse.Namespace(index=99, type="discovery", insight=None, tags=None)
        )
        assert rc == 2
        assert "out of range" in capsys.readouterr().err

    def test_pending_count_zero_silent(self, workdir, capsys):
        rc = iw.cmd_pending_count(argparse.Namespace(cwd=None))
        assert rc == 0
        assert capsys.readouterr().out == ""

    def test_pending_count_nonzero_prints(self, workdir, monkeypatch, capsys):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {"role": "user", "content": "INSIGHT: x"},
                }
            ],
        )
        iw.cmd_harvest(ns)
        capsys.readouterr()  # drain harvest output

        iw.cmd_pending_count(argparse.Namespace(cwd=None))
        out = capsys.readouterr().out
        assert "pending insight" in out


# ---------- discard ----------


def _seed_pending(workdir, monkeypatch, markers: list[str]):
    """Harvest one transcript carrying `markers`, leaving that many pending rows."""
    ns, pdir = _harvest(workdir, monkeypatch, "sess1")
    _make_transcript(
        pdir,
        "sess1",
        [
            {
                "type": "user",
                "isMeta": False,
                "uuid": f"u{i}",
                "sessionId": "sess1",
                "timestamp": "2026-04-25T22:00:00Z",
                "message": {"role": "user", "content": f"INSIGHT: {m}"},
            }
            for i, m in enumerate(markers)
        ],
    )
    iw.cmd_harvest(ns)
    return workdir / ".claude" / "insights.pending.jsonl"


class TestDiscard:
    def test_discard_single_index(self, workdir, monkeypatch):
        pending_file = _seed_pending(workdir, monkeypatch, ["keep me", "drop me"])
        rc = iw.cmd_discard(argparse.Namespace(index="1"))
        assert rc == 0
        rows = [
            json.loads(line)
            for line in pending_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert [r["raw_text"] for r in rows] == ["keep me"]

    def test_discard_multiple_indices_are_all_dropped(self, workdir, monkeypatch):
        # Ascending input: the pops must run descending or the shift drops the
        # wrong rows — the exact footgun that motivated multi-index support.
        pending_file = _seed_pending(workdir, monkeypatch, ["a", "b", "c", "d"])
        rc = iw.cmd_discard(argparse.Namespace(index="0,1,2"))
        assert rc == 0
        rows = [
            json.loads(line)
            for line in pending_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert [r["raw_text"] for r in rows] == ["d"]

    def test_discard_removes_pending_file_when_emptied(self, workdir, monkeypatch):
        pending_file = _seed_pending(workdir, monkeypatch, ["only one"])
        assert iw.cmd_discard(argparse.Namespace(index="0")) == 0
        assert not pending_file.exists()

    def test_discard_does_not_append_to_insights(self, workdir, monkeypatch):
        _seed_pending(workdir, monkeypatch, ["noise"])
        iw.cmd_discard(argparse.Namespace(index="0"))
        assert not (workdir / ".claude" / "insights.jsonl").exists()

    def test_discard_out_of_range_drops_nothing(self, workdir, monkeypatch, capsys):
        # All-or-nothing: index 0 is valid but must survive the rejected batch.
        pending_file = _seed_pending(workdir, monkeypatch, ["a", "b"])
        rc = iw.cmd_discard(argparse.Namespace(index="0,99"))
        assert rc == 2
        assert "out of range" in capsys.readouterr().err
        rows = [
            line
            for line in pending_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(rows) == 2

    def test_discard_rejects_non_integer_index(self, workdir, monkeypatch, capsys):
        pending_file = _seed_pending(workdir, monkeypatch, ["a"])
        rc = iw.cmd_discard(argparse.Namespace(index="0,oops"))
        assert rc == 2
        assert "comma-separated integers" in capsys.readouterr().err
        assert pending_file.exists()

    def test_discard_empty_index_is_rejected(self, workdir, monkeypatch, capsys):
        _seed_pending(workdir, monkeypatch, ["a"])
        rc = iw.cmd_discard(argparse.Namespace(index=","))
        assert rc == 2
        assert "at least one index" in capsys.readouterr().err

    def test_discarded_marker_is_not_harvested_again(self, workdir, monkeypatch):
        # The harvest ledger files uuids at harvest time, so discard needs no
        # ledger write of its own — a re-harvest of the same transcript must
        # not resurrect the row the user threw away.
        pending_file = _seed_pending(workdir, monkeypatch, ["noise"])
        iw.cmd_discard(argparse.Namespace(index="0"))
        assert not pending_file.exists()

        ns, _ = _harvest(workdir, monkeypatch, "sess1")
        iw.cmd_harvest(ns)
        assert not pending_file.exists(), "a discarded marker came back as pending"

    def test_discard_echoes_text_before_dropping(self, workdir, monkeypatch, capsys):
        _seed_pending(workdir, monkeypatch, ["the only surviving copy"])
        iw.cmd_discard(argparse.Namespace(index="0"))
        assert "the only surviving copy" in capsys.readouterr().out


# ---------- read paths ----------

_ROWS = [
    {
        "ts": "2026-10-01T10:00:00+09:00",
        "author": "ajitta",
        "type": "feedback",
        "insight": "first",
        "tags": ["rules", "x"],
    },
    {
        "ts": "2026-10-01T11:00:00+09:00",
        "type": "decision",
        "insight": "no author",
        "tags": [],
    },
    {
        "ts": "2026-10-01T12:00:00+09:00",
        "author": "bob",
        "type": "annotation",
        "insight": "note",
        "ref_ts": "2026-10-01T10:00:00+09:00",
    },
    {
        "ts": "2026-10-01T13:00:00+09:00",
        "author": "bob",
        "type": "feedback",
        "insight": "last",
        "tags": ["rules"],
    },
]


class TestReadPaths:
    """list/query/stats read insights.jsonl in-process: no jq on PATH needed."""

    @pytest.fixture(autouse=True)
    def _seed(self, workdir):
        path = workdir / ".claude" / "insights.jsonl"
        path.parent.mkdir(parents=True)
        lines = [json.dumps(r, ensure_ascii=False) for r in _ROWS]
        lines.insert(2, "not json")  # a malformed line is skipped, not fatal
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_list_prints_the_last_rows(self, capsys):
        assert iw.cmd_list(argparse.Namespace(limit=3)) == 0
        assert capsys.readouterr().out.splitlines() == [
            "2026-10-01T11:00:00+09:00 [unknown] [decision] no author",
            "2026-10-01T12:00:00+09:00 [bob] [annotation] note",
            "2026-10-01T13:00:00+09:00 [bob] [feedback] last",
        ]

    def test_query_matches_a_field_and_a_tag(self, capsys):
        assert iw.cmd_query(argparse.Namespace(expr="type=feedback")) == 0
        matched = capsys.readouterr().out
        assert matched.count('"type": "feedback"') == 2
        assert '  "insight": "first",' in matched  # pretty-printed, indent 2

        assert iw.cmd_query(argparse.Namespace(expr="tags=rules")) == 0
        assert capsys.readouterr().out.count('"insight"') == 2

        assert iw.cmd_query(argparse.Namespace(expr="tags=x")) == 0
        assert capsys.readouterr().out.count('"insight"') == 1

    def test_query_rejects_a_bad_expression(self, capsys):
        assert iw.cmd_query(argparse.Namespace(expr="a-b=1")) == 2
        assert iw.cmd_query(argparse.Namespace(expr="nokey")) == 2
        assert capsys.readouterr().out == ""

    def test_stats_counts_types_and_hides_annotations_by_default(self, capsys):
        assert iw.cmd_stats(argparse.Namespace(all=False)) == 0
        out = capsys.readouterr().out
        assert "     2  feedback" in out
        assert "annotation" not in out
        assert "Total: 3" in out

        assert iw.cmd_stats(argparse.Namespace(all=True)) == 0
        out = capsys.readouterr().out
        assert "     1  annotation" in out
        assert "Total: 4" in out

    def test_an_empty_history_says_so(self, workdir, capsys):
        (workdir / ".claude" / "insights.jsonl").unlink()
        assert iw.cmd_list(argparse.Namespace(limit=5)) == 0
        assert iw.cmd_stats(argparse.Namespace(all=False)) == 0
        assert capsys.readouterr().out.count("(no insights yet)") == 2


# ---------- hook entry points: stdin payload → Namespace (S3) ----------


class TestHarvestFromHook:
    def test_translates_session_end_payload(self, workdir, monkeypatch, capsys):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:00:00Z",
                    "message": {"role": "user", "content": "INSIGHT: from hook"},
                }
            ],
        )
        # Real SessionEnd payloads carry 'reason' (SessionStart carries 'source').
        payload = json.dumps(
            {"session_id": "sess1", "cwd": str(workdir), "reason": "clear"}
        )
        monkeypatch.setattr("sys.stdin", _StdinMock(payload))
        rc = iw.main(["harvest-from-hook"])
        assert rc == 0
        pending = (workdir / ".claude" / "insights.pending.jsonl").read_text(
            encoding="utf-8"
        )
        d = json.loads(pending.strip())
        assert d["source"] == "clear"
        assert d["raw_text"] == "from hook"

    def test_precompact_trigger_field(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:00:00Z",
                    "message": {"role": "user", "content": "INSIGHT: pre-compact"},
                }
            ],
        )
        payload = json.dumps(
            {"session_id": "sess1", "cwd": str(workdir), "trigger": "manual"}
        )
        monkeypatch.setattr("sys.stdin", _StdinMock(payload))
        rc = iw.main(["harvest-from-hook"])
        assert rc == 0
        d = json.loads(
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
        )
        assert d["source"] == "manual"

    def test_malformed_payload_falls_back_to_other(self, workdir, monkeypatch):
        # Even with garbage stdin, harvest should not crash; cwd defaults to os.getcwd()
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "timestamp": "2026-04-25T22:00:00Z",
                    "message": {
                        "role": "user",
                        "content": "INSIGHT: still gets caught",
                    },
                }
            ],
        )
        monkeypatch.setattr("sys.stdin", _StdinMock("not-json {garbage"))
        rc = iw.main(["harvest-from-hook"])
        assert rc == 0
        d = json.loads(
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
        )
        assert d["source"] == "other"


class _StdinMock:
    def __init__(self, text: str) -> None:
        self._text = text

    def read(self) -> str:
        return self._text


class TestRequestFromHook:
    def test_payload_becomes_the_request_namespace(self, workdir, monkeypatch):
        # The hook path hands cmd_request a Namespace built from stdin, with the
        # same field set the `request` subcommand's parser would have produced.
        seen = []
        monkeypatch.setattr(iw, "cmd_request", lambda args: (seen.append(args), 0)[1])
        payload = json.dumps(
            {
                "session_id": "sess1",
                "cwd": str(workdir),
                "transcript_path": "t.jsonl",
                "stop_hook_active": True,
            }
        )
        monkeypatch.setattr("sys.stdin", _StdinMock(payload))
        assert iw.main(["request-from-hook"]) == 0
        assert vars(seen[0]) == {
            "session_id": "sess1",
            "cwd": str(workdir),
            "transcript_path": "t.jsonl",
            "stop_hook_active": True,
        }

    @pytest.mark.parametrize(
        "raw",
        ["not-json {garbage", "[" * 100_000 + "]" * 100_000],
        ids=["garbage", "nested-past-recursion-limit"],
    )
    def test_malformed_payload_defaults(self, workdir, monkeypatch, raw):
        seen = []
        monkeypatch.setattr(iw, "cmd_request", lambda args: (seen.append(args), 0)[1])
        monkeypatch.setattr("sys.stdin", _StdinMock(raw))
        assert iw.main(["request-from-hook"]) == 0
        ns = seen[0]
        assert (ns.session_id, ns.cwd, ns.transcript_path, ns.stop_hook_active) == (
            "",
            str(workdir),
            None,
            False,
        )


class TestJsonlHelpers:
    def test_read_skips_bad_lines_and_missing_file(self, tmp_path):
        p = tmp_path / "x.jsonl"
        assert iw._read_jsonl(p) == []
        p.write_text('{"a": 1}\nnot json\n\n{"b": 2}\n', encoding="utf-8")
        assert iw._read_jsonl(p) == [{"a": 1}, {"b": 2}]

    def test_read_survives_a_byte_that_is_not_utf8(self, tmp_path):
        # One stray byte (an editor saving cp949, a torn write) made every
        # `superclaude insight` read and the SessionStart pending count exit 1
        # with a UnicodeDecodeError traceback.
        p = tmp_path / "x.jsonl"
        p.write_bytes(b'{"a": 1}\n\xff\xfe\n{"text": "caf\xe9"}\n{"b": 2}\n')
        assert iw._read_jsonl(p) == [{"a": 1}, {"text": "caf\ufffd"}, {"b": 2}]

    def test_read_skips_rows_that_are_not_objects(self, tmp_path):
        p = tmp_path / "x.jsonl"
        deep = "[" * 100_000 + "]" * 100_000  # RecursionError, not ValueError
        p.write_text(f'[1, 2]\nnull\n"s"\n7\n{deep}\n{{"a": 1}}\n', encoding="utf-8")
        assert iw._read_jsonl(p) == [{"a": 1}]

    def test_an_undecodable_pending_file_does_not_break_the_cli(self, workdir, capsys):
        (workdir / ".claude").mkdir(exist_ok=True)
        (workdir / ".claude" / "insights.pending.jsonl").write_bytes(
            b'\xff\xfe\n{"text": "kept", "source": "manual"}\n'
        )
        assert iw.main(["pending-count"]) == 0
        assert "1 pending" in capsys.readouterr().out

    @pytest.mark.parametrize(
        "raw",
        [b'{"uuids": ["\xff\xfe"]}', b"[" * 100_000 + b"]" * 100_000],
        ids=["not-utf8", "nested-past-recursion-limit"],
    )
    def test_an_unreadable_harvest_ledger_reads_as_empty(
        self, tmp_path, monkeypatch, raw
    ):
        monkeypatch.setattr(iw, "hook_state_dir", lambda: tmp_path)
        iw._harvest_ledger_file().write_bytes(raw)
        assert iw._read_harvest_ledger() == []

    def test_write_appends_by_default_and_creates_parent(self, tmp_path):
        p = tmp_path / "nested" / "x.jsonl"
        iw._write_jsonl(p, [{"a": "한"}])
        iw._write_jsonl(p, [{"b": 2}])
        assert p.read_text(encoding="utf-8") == '{"a": "한"}\n{"b": 2}\n'
        iw._write_jsonl(p, [{"c": 3}], mode="w")
        assert iw._read_jsonl(p) == [{"c": 3}]


class TestPendingCountFromHook:
    def test_project_root_wins_over_stdin_cwd(self, workdir, monkeypatch, capsys):
        # The stdin payload's cwd is the *session* cwd and may be a
        # subdirectory. Counting must use the project root, the same anchor
        # harvest/promote/append use — otherwise the two ends of the pending
        # workflow read different files.
        subdir = workdir / "packages" / "api"
        subdir.mkdir(parents=True)
        (subdir / ".claude").mkdir()
        (subdir / ".claude" / "insights.pending.jsonl").write_text(
            '{"uuid": "decoy", "raw_text": "wrong file"}\n', encoding="utf-8"
        )
        pending = workdir / ".claude" / "insights.pending.jsonl"
        pending.parent.mkdir(parents=True)
        pending.write_text(
            '{"uuid": "u1", "raw_text": "x"}\n{"uuid": "u2", "raw_text": "y"}\n',
            encoding="utf-8",
        )
        payload = json.dumps(
            {"session_id": "sess1", "cwd": str(subdir), "source": "startup"}
        )
        monkeypatch.setattr("sys.stdin", _StdinMock(payload))
        rc = iw.main(["pending-count-from-hook"])
        assert rc == 0
        assert "2 pending insight" in capsys.readouterr().out

    def test_malformed_payload_falls_back_to_process_cwd(
        self, workdir, monkeypatch, capsys
    ):
        pending = workdir / ".claude" / "insights.pending.jsonl"
        pending.parent.mkdir(parents=True)
        pending.write_text('{"uuid": "u1", "raw_text": "x"}\n', encoding="utf-8")
        monkeypatch.setattr("sys.stdin", _StdinMock("not-json {garbage"))
        rc = iw.main(["pending-count-from-hook"])
        assert rc == 0
        assert "1 pending insight" in capsys.readouterr().out


# ---------- _now_iso (S5) + inline marker (S2) + tail-scan (S4) ----------


class TestTimestampFormat:
    def test_colon_offset_format(self):
        s = iw._now_iso()
        # ISO 8601 with colon offset: ...+HH:MM or ...-HH:MM, no microseconds
        assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$", s), s
        # The offset is the local one, not a naive timestamp or UTC
        assert (
            datetime.fromisoformat(s).utcoffset()
            == datetime.now().astimezone().utcoffset()
        )

    def test_consecutive_calls_monotonic(self):
        # Sanity: two calls produce parseable, ordered timestamps
        s1 = iw._now_iso()
        s2 = iw._now_iso()
        # fromisoformat handles colon offset directly
        d1 = datetime.fromisoformat(s1)
        d2 = datetime.fromisoformat(s2)
        assert d1 <= d2


class TestInlineMarker:
    def test_inline_INSIGHT_in_middle_of_message(self, workdir, monkeypatch):  # noqa: N802 — INSIGHT literal under test
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {
                        "role": "user",
                        "content": "lots of context first INSIGHT: real one",
                    },
                }
            ],
        )
        iw.cmd_harvest(ns)
        d = json.loads(
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
        )
        assert d["raw_text"] == "real one"

    def test_word_boundary_ignores_INSIGHTS(self, workdir, monkeypatch):  # noqa: N802 — INSIGHTS literal under test
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {
                        "role": "user",
                        "content": "many INSIGHTS: not a marker",
                    },
                }
            ],
        )
        iw.cmd_harvest(ns)
        # No marker → no pending file
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()

    def test_lowercase_insight_and_hyphen_separator_do_not_match(
        self, workdir, monkeypatch
    ):
        """Regression: /context output (stored as a synthetic user message) lists
        agent and skill token meters like 'insight-analyst: 63 tokens' and
        'sc:insight: 24 tokens'. The marker must require uppercase INSIGHT and
        a colon separator, otherwise these are false-harvested.
        """
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        context_stdout = (
            "<local-command-stdout> Context Usage\n"
            "├ insight-analyst: 63 tokens\n"
            "├ sc:insight: 24 tokens\n"
            "**(insight-analyst, self-review, project-initializer)** absorbed\n"
            "Insight: lowercase prefix should also be ignored\n"
        )
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {"role": "user", "content": context_stdout},
                }
            ],
        )
        iw.cmd_harvest(ns)
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()


class TestMultiMarkerSameLine:
    def test_two_markers_on_one_line_yields_two_entries(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {
                        "role": "user",
                        "content": "INSIGHT: first INSIGHT: second",
                    },
                }
            ],
        )
        iw.cmd_harvest(ns)
        pending = (
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
            .split("\n")
        )
        assert len(pending) == 2
        texts = [json.loads(p)["raw_text"] for p in pending]
        assert texts == ["first", "second"]

    def test_markers_across_multiple_lines(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {
                        "role": "user",
                        "content": "line one INSIGHT: a\nline two INSIGHT: b",
                    },
                }
            ],
        )
        iw.cmd_harvest(ns)
        pending = (
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
            .split("\n")
        )
        texts = sorted(json.loads(p)["raw_text"] for p in pending)
        assert texts == ["a", "b"]


class TestFindTranscriptFallback:
    def test_session_id_missing_falls_back_to_most_recent(self, workdir, monkeypatch):
        # Set up a fake home with two transcripts
        fake_home = workdir / "fakehome"
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        cwd = str(workdir)
        pdir = iw._project_dir(cwd)
        pdir.mkdir(parents=True)
        old = pdir / "old.jsonl"
        new = pdir / "new.jsonl"
        old.write_text("{}\n", encoding="utf-8")
        new.write_text("{}\n", encoding="utf-8")
        # Force mtimes so 'new' is newer
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        # No session_id supplied → fallback to most-recent
        result = iw._find_transcript(None, cwd)
        assert result is not None
        assert result.name == "new.jsonl"

    def test_session_id_no_match_falls_back(self, workdir, monkeypatch):
        fake_home = workdir / "fakehome"
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        cwd = str(workdir)
        pdir = iw._project_dir(cwd)
        pdir.mkdir(parents=True)
        only = pdir / "only.jsonl"
        only.write_text("{}\n", encoding="utf-8")
        # session_id "nonexistent" → no direct hit, fall back to most-recent
        result = iw._find_transcript("nonexistent-id", cwd)
        assert result is not None
        assert result.name == "only.jsonl"

    def test_no_project_dir_returns_none(self, workdir, monkeypatch):
        fake_home = workdir / "fakehome"
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        result = iw._find_transcript("any", str(workdir))
        assert result is None


class TestTailScanBoundary:
    def test_seek_landing_exactly_at_line_start_keeps_first_line(
        self, workdir, monkeypatch, tmp_path
    ):
        """When tail seek lands exactly after a \\n, the next line is complete and
        must NOT be discarded as a partial line."""
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        pdir.mkdir(parents=True, exist_ok=True)
        path = pdir / "sess1.jsonl"

        # Build a record that, when serialized + newline, has known byte length.
        # Pad early portion to (TRANSCRIPT_TAIL_BYTES - 1) bytes so the boundary
        # falls exactly between '\n' and the start of the next record.
        pad_record = {
            "type": "user",
            "isMeta": False,
            "uuid": "pad",
            "message": {"role": "user", "content": "x"},
        }
        target_record = {
            "type": "user",
            "isMeta": False,
            "uuid": "target",
            "message": {"role": "user", "content": "INSIGHT: keep me"},
        }
        pad_line = json.dumps(pad_record) + "\n"

        with path.open("wb") as f:
            written = 0
            # Fill up to exactly TRANSCRIPT_TAIL_BYTES - 1 with pad lines
            while written + len(pad_line) <= iw.TRANSCRIPT_TAIL_BYTES - 1:
                f.write(pad_line.encode("utf-8"))
                written += len(pad_line)
            # Pad to exact boundary with shorter records if needed
            short = b'{"type":"user","isMeta":false,"uuid":"x","message":{"role":"user","content":"x"}}\n'
            while written + len(short) <= iw.TRANSCRIPT_TAIL_BYTES - 1:
                f.write(short)
                written += len(short)
            # Write filler until exactly boundary
            remaining = iw.TRANSCRIPT_TAIL_BYTES - 1 - written
            if remaining > 0:
                # Build a record with adjustable content length
                filler_obj = {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "f",
                    "message": {"role": "user", "content": "y"},
                }
                base = json.dumps(filler_obj) + "\n"
                # Adjust 'y' field to make total = remaining
                overhead = len(base) - 1  # everything except 'y'
                # We need len(content) such that total line len == remaining
                content_len = remaining - overhead
                if content_len < 1:
                    # Just write the base; close enough — test still useful
                    f.write(base.encode("utf-8"))
                    written += len(base)
                else:
                    filler_obj["message"]["content"] = "y" * content_len
                    line = (json.dumps(filler_obj) + "\n").encode("utf-8")
                    f.write(line)
                    written += len(line)
            # Now write the target record, which starts at byte position written
            target_line = (json.dumps(target_record) + "\n").encode("utf-8")
            f.write(target_line)

        # Verify: file size > TRANSCRIPT_TAIL_BYTES so tail-scan engages
        assert path.stat().st_size > iw.TRANSCRIPT_TAIL_BYTES
        iw.cmd_harvest(ns)
        pending = workdir / ".claude" / "insights.pending.jsonl"
        assert pending.exists(), "target line was discarded — boundary handling bug"
        d = json.loads(pending.read_text(encoding="utf-8").strip())
        assert d["raw_text"] == "keep me"


class TestAppendDoesNotMutateInput:
    def test_input_dict_unchanged_after_append(self, workdir):
        original = {"type": "feedback", "insight": "x"}
        _run_append(json.dumps(original))  # JSON serialization already insulates
        # The defensive copy primarily protects in-process reuse; verify the
        # internal append helper does not back-mutate when called with a dict ref
        live = {"type": "discovery", "insight": "live"}
        live_copy = dict(live)
        iw.cmd_append(argparse.Namespace(json=json.dumps(live)))
        assert live == live_copy  # JSON path, untouched
        # Direct internal invocation: simulate cmd_promote-like path
        # cmd_append rebuilds entries from json.loads, so caller's `live` is
        # already isolated. The defensive copy guards future internal callers.


class TestTranscriptTailScan:
    def test_huge_transcript_only_scans_tail(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        # Build a transcript: one early marker, then padding > 5MB, then a late marker
        early = {
            "type": "user",
            "isMeta": False,
            "uuid": "early",
            "message": {"role": "user", "content": "INSIGHT: very early"},
        }
        late = {
            "type": "user",
            "isMeta": False,
            "uuid": "late",
            "message": {"role": "user", "content": "INSIGHT: recent"},
        }
        padding_record = {
            "type": "user",
            "isMeta": False,
            "uuid": "pad",
            "message": {"role": "user", "content": "x" * 1000},
        }
        pdir.mkdir(parents=True, exist_ok=True)
        path = pdir / "sess1.jsonl"
        with path.open("w", encoding="utf-8") as f:
            f.write(json.dumps(early) + "\n")
            # Pad past TRANSCRIPT_TAIL_BYTES so 'early' falls outside the tail window
            target = iw.TRANSCRIPT_TAIL_BYTES + 100_000
            written = path.stat().st_size
            while written < target:
                f.write(json.dumps(padding_record) + "\n")
                f.flush()
                written = path.stat().st_size
            f.write(json.dumps(late) + "\n")
        iw.cmd_harvest(ns)
        pending = (
            (workdir / ".claude" / "insights.pending.jsonl")
            .read_text(encoding="utf-8")
            .strip()
        )
        # 'early' is outside the tail window; only 'recent' should be harvested.
        texts = [json.loads(line)["raw_text"] for line in pending.split("\n")]
        assert "recent" in texts
        assert "very early" not in texts


class TestModelEmittedMarkers:
    """The model has to be able to produce a marker, or nothing ever does.

    Harvest scanned user records only, so the sole producer was the user typing
    `INSIGHT:` by hand — which happened 5 times in 10 months. 138 entries exist,
    none after 2026-05-08, with the hooks installed and exiting 0 throughout
    (A5). Per D3 the subsystem is repaired rather than retired.
    """

    def test_assistant_marker_is_harvested(self, workdir, monkeypatch):
        """The request is part of the fixture because it is part of the flow.

        An assistant marker is harvested when it answers the Stop hook's
        request. Unprompted ones are the model explaining the format rather
        than reporting a lesson — see TestHarvestOnlyTakesAnsweredMarkers.
        """
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                {
                    "type": "assistant",
                    "uuid": "a1",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "text",
                                "text": "Done. INSIGHT: a per-event-type hook merge froze installs",
                            }
                        ],
                    },
                },
            ],
        )

        assert iw.cmd_harvest(ns) == 0

        pending = (workdir / ".claude" / "insights.pending.jsonl").read_text(
            encoding="utf-8"
        )
        assert "a per-event-type hook merge froze installs" in pending

    def test_the_request_itself_is_not_harvested(self, workdir, monkeypatch):
        """The prompt asking for a marker must not read as one."""
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "message": {
                        "role": "user",
                        "content": iw.REQUEST_SENTINEL + " emit one INSIGHT: line",
                    },
                }
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert not (workdir / ".claude" / "insights.pending.jsonl").exists()


class TestInsightRequestHook:
    """A Stop hook is the only producer that does not have to be typed."""

    def _run(self, workdir, monkeypatch, dirty=True, stop_hook_active=False):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(workdir))
        monkeypatch.delenv("SUPERCLAUDE_INSIGHT_PROMPT", raising=False)
        monkeypatch.setattr(iw, "_session_changed_code", lambda _session: dirty)
        return iw.cmd_request(
            argparse.Namespace(session_id="sess1", stop_hook_active=stop_hook_active)
        )

    def test_asks_once_when_the_tree_changed(self, workdir, monkeypatch, capsys):
        rc = self._run(workdir, monkeypatch)

        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["decision"] == "block"
        assert iw.REQUEST_SENTINEL in out["reason"]

    def test_second_stop_in_the_same_session_is_silent(
        self, workdir, monkeypatch, capsys
    ):
        """One extra turn per session at most — never a loop."""
        self._run(workdir, monkeypatch)
        capsys.readouterr()

        self._run(workdir, monkeypatch)

        assert capsys.readouterr().out.strip() == ""

    def test_clean_tree_is_silent(self, workdir, monkeypatch, capsys):
        self._run(workdir, monkeypatch, dirty=False)
        assert capsys.readouterr().out.strip() == ""

    def test_reentry_is_silent(self, workdir, monkeypatch, capsys):
        """stop_hook_active means this hook already spoke — never answer twice."""
        self._run(workdir, monkeypatch, stop_hook_active=True)
        assert capsys.readouterr().out.strip() == ""

    def test_opt_out_is_honoured(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("SUPERCLAUDE_INSIGHT_PROMPT", "0")
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(workdir))
        monkeypatch.setattr(iw, "_session_changed_code", lambda _session: True)

        iw.cmd_request(argparse.Namespace(session_id="sess1", stop_hook_active=False))

        assert capsys.readouterr().out.strip() == ""


@pytest.fixture
def committed_repo(tmp_path, monkeypatch, isolated_git_config):
    """The shared builder with a tracked file to dirty, anchored for the hook
    resolvers."""
    init_git_repo(tmp_path, files={"tracked.txt": "hello\n"})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    return tmp_path


class TestFrameworkStateIsNotAUserChange:
    """superclaude's own runtime files must not read as "the session changed code".

    The gate asked whether `git status --porcelain` printed anything. In a
    project- or local-scope install the framework writes its context cache,
    pending-insight file and agent-memory store inside the worktree, and nothing
    excludes them for project scope at all — so a session that read one file and
    edited nothing ended with a blocking Stop asking for a lesson it did not
    have. This repository only looked clean because its .gitignore was written
    by hand.
    """

    def test_runtime_cache_is_ignored(self, committed_repo):
        import superclaude.scripts.insight_writer as iw

        state = committed_repo / ".claude" / ".superclaude_hooks"
        state.mkdir(parents=True)
        (state / "claude_context_abc.txt").write_text("cached\n", encoding="utf-8")

        assert iw._status_lines() == []

    def test_pending_insights_are_ignored(self, committed_repo):
        import superclaude.scripts.insight_writer as iw

        (committed_repo / ".claude").mkdir()
        (committed_repo / ".claude" / "insights.pending.jsonl").write_text(
            '{"text": "x"}\n', encoding="utf-8"
        )

        assert iw._status_lines() == []

    def test_agent_memory_is_ignored(self, committed_repo):
        import superclaude.scripts.insight_writer as iw

        memory = committed_repo / ".claude" / "agent-memory" / "system-architect"
        memory.mkdir(parents=True)
        (memory / "notes.md").write_text("note\n", encoding="utf-8")

        assert iw._status_lines() == []

    def test_a_real_edit_still_counts(self, committed_repo):
        import superclaude.scripts.insight_writer as iw

        (committed_repo / "tracked.txt").write_text("edited\n", encoding="utf-8")

        assert iw._status_lines()

    def test_a_new_source_file_still_counts(self, committed_repo):
        import superclaude.scripts.insight_writer as iw

        (committed_repo / "new_module.py").write_text("x = 1\n", encoding="utf-8")

        assert iw._status_lines()


class TestSessionBaselineDecidesTheAsk:
    """ "Is the tree dirty" is not "did this session change code".

    A repository dirty before the session started satisfied the old gate on the
    very first turn, so the one request a session gets was spent on a turn that
    changed nothing. Recording a fingerprint at SessionStart and diffing at Stop
    asks the question the prompt text actually claims to ask.
    """

    def test_pre_existing_dirt_does_not_trigger(
        self, monkeypatch, committed_repo, capsys
    ):
        import superclaude.scripts.insight_writer as iw

        monkeypatch.setattr(
            iw, "hook_state_dir", lambda: committed_repo / ".git" / "sc-state"
        )
        (committed_repo / "tracked.txt").write_text(
            "dirty before the session\n", encoding="utf-8"
        )

        iw.main(["session-baseline", "--session-id", "s1"])
        capsys.readouterr()

        iw.main(["request", "--session-id", "s1"])

        assert capsys.readouterr().out.strip() == "", (
            "a session that changed nothing was asked for a lesson"
        )

    def test_a_change_after_the_baseline_triggers(
        self, monkeypatch, committed_repo, capsys
    ):
        import superclaude.scripts.insight_writer as iw

        monkeypatch.setattr(
            iw, "hook_state_dir", lambda: committed_repo / ".git" / "sc-state"
        )

        iw.main(["session-baseline", "--session-id", "s2"])
        capsys.readouterr()
        (committed_repo / "tracked.txt").write_text(
            "changed during the session\n", encoding="utf-8"
        )

        iw.main(["request", "--session-id", "s2"])

        payload = json.loads(capsys.readouterr().out)
        assert payload["decision"] == "block"

    def test_without_a_baseline_it_falls_back_to_the_proxy(
        self, monkeypatch, committed_repo, capsys
    ):
        """An install whose SessionStart hook is not registered still works."""
        import superclaude.scripts.insight_writer as iw

        monkeypatch.setattr(
            iw, "hook_state_dir", lambda: committed_repo / ".git" / "sc-state"
        )
        (committed_repo / "tracked.txt").write_text("dirty\n", encoding="utf-8")

        iw.main(["request", "--session-id", "s3"])

        payload = json.loads(capsys.readouterr().out)
        assert payload["decision"] == "block"


def _assistant(uuid: str, text: str, **extra) -> dict:
    record = {
        "type": "assistant",
        "isMeta": False,
        "uuid": uuid,
        "sessionId": "sess1",
        "timestamp": "2026-08-22T10:00:00Z",
        "message": {"role": "assistant", "content": text},
    }
    record.update(extra)
    return record


def _pending_texts(workdir):
    path = workdir / ".claude" / "insights.pending.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)["raw_text"]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class TestHarvestOnlyTakesAnsweredMarkers:
    """An assistant marker counts when it answers the request, not otherwise.

    Widening the scan from user records to every assistant record gave the
    subsystem a producer, and simultaneously made every explanation of the
    marker into an entry: a document quoting it, a review of this very file, a
    reply repeating an earlier answer. A user typing the marker is explicit
    intent and still always counts.
    """

    def test_an_unprompted_assistant_marker_is_not_harvested(
        self, workdir, monkeypatch
    ):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [_assistant("a1", "The format is a line beginning INSIGHT: like this.")],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == []

    def test_an_answer_to_the_request_is_harvested(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "Done. INSIGHT: the cache key needed the session id."),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["the cache key needed the session id."]

    def test_the_request_is_recognized_even_when_claude_code_marks_it_is_meta(
        self, workdir, monkeypatch
    ):
        """Claude Code delivers the Stop hook's block reason as an isMeta record.

        The top-level filter dropped every isMeta record before its content
        was ever inspected, so the sentinel was never seen and no reply's
        marker ever counted — found live in a real transcript on 2026-08-29,
        independent of the reply-splitting bug fixed above.
        """
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": True,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "Done. INSIGHT: the cache key needed the session id."),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["the cache key needed the session id."]

    def test_a_user_typed_marker_never_needs_a_request(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": "INSIGHT: typed by hand"},
                }
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["typed by hand"]

    def test_a_reply_quoting_the_request_still_yields_its_marker(
        self, workdir, monkeypatch
    ):
        """The sentinel marks the request, not everything that mentions it."""
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant(
                    "a1",
                    f"You asked {iw.REQUEST_SENTINEL} for a lesson. "
                    "INSIGHT: quoting the prompt is not disqualifying.",
                ),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["quoting the prompt is not disqualifying."]

    def test_a_later_unrelated_assistant_turn_is_not_harvested(
        self, workdir, monkeypatch
    ):
        """The window closes on the next real user turn — it must not leak past it.

        A sticky flag let every assistant record for the rest of the scan
        through once any request had been answered, so a later turn merely
        documenting the marker format harvested itself. Regression for the
        2026-05-08 false-positive batch: this file's own spec, authored later
        in the same session, harvested its `INSIGHT:` code-span mentions.
        """
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "Done. INSIGHT: the cache key needed the session id."),
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u2",
                    "sessionId": "sess1",
                    "message": {
                        "role": "user",
                        "content": "document the insight command",
                    },
                },
                _assistant(
                    "a2",
                    "The pending file stores raw `INSIGHT:` markers harvested "
                    "from transcripts.",
                ),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["the cache key needed the session id."]

    def test_a_reply_split_across_assistant_records_is_still_harvested(
        self, workdir, monkeypatch
    ):
        """Extended thinking splits one logical reply into several records.

        A thinking block and its text block land as separate assistant
        records sharing one turn, no user record between them. Closing the
        window on the first assistant record — instead of the next real user
        record — missed the marker whenever it landed in a later block: the
        actual 2026-08-29 regression, not the synthetic 2026-05-08 one.
        """
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1-thinking", ""),
                _assistant("a1-text", "INSIGHT: the cache key needed the session id."),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == ["the cache key needed the session id."]

    def test_sub_agent_records_are_skipped(self, workdir, monkeypatch):
        """A sub-agent's transcript is not this session's lesson."""
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "INSIGHT: from a branch", isSidechain=True),
            ],
        )

        assert iw.cmd_harvest(ns) == 0
        assert _pending_texts(workdir) == []


class TestHarvestRemembersWhatItPromoted:
    """Dedup has to outlive the pending row it was reading.

    Marker ids were read only from the pending file, and promote removes the row
    it promotes. `PreCompact` harvest → promote → `SessionEnd` harvest of the
    same transcript therefore re-created an entry the user had already filed.
    """

    def test_a_promoted_marker_is_not_harvested_again(self, workdir, monkeypatch):
        ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "INSIGHT: promoted once, harvested once"),
            ],
        )

        iw.cmd_harvest(ns)
        assert len(_pending_texts(workdir)) == 1

        iw.cmd_promote(
            argparse.Namespace(
                index=0, type="discovery", tags=None, author=None, insight=None
            )
        )
        assert _pending_texts(workdir) == []

        iw.cmd_harvest(ns)
        assert _pending_texts(workdir) == [], (
            "an already-promoted marker came back as pending"
        )


class TestTranscriptComesFromThePayload:
    """Claude Code names the transcript; guessing it can read another window's.

    `_find_transcript` rebuilt the path from cwd and session id and fell back to
    the most recently modified file in that directory — which, with two windows
    open on one repository, is the other window's live session.
    """

    def test_the_given_path_wins_over_the_guess(self, workdir, monkeypatch):
        _ns, pdir = _harvest(workdir, monkeypatch, "sess1")
        _make_transcript(
            pdir,
            "sess1",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u1",
                    "sessionId": "sess1",
                    "message": {"role": "user", "content": "INSIGHT: the guessed one"},
                }
            ],
        )
        named = _make_transcript(
            workdir / "elsewhere",
            "other",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "u2",
                    "sessionId": "other",
                    "message": {"role": "user", "content": "INSIGHT: the named one"},
                }
            ],
        )

        iw.cmd_harvest(
            argparse.Namespace(
                cwd=str(workdir),
                session_id="sess1",
                source="clear",
                transcript_path=str(named),
            )
        )

        assert _pending_texts(workdir) == ["the named one"]


class TestStopCollectsItsOwnAnswer:
    """The reply arrives a turn after the ask, and Stop used to never read it.

    Only PreCompact and SessionEnd harvest, so a session that ended without
    either — a closed terminal, a crash — asked for a lesson and then threw the
    answer away.
    """

    def test_the_next_stop_harvests_the_reply(self, workdir, monkeypatch, capsys):
        _ns, pdir = _harvest(workdir, monkeypatch, "sess-answer")
        monkeypatch.setattr(iw, "_session_changed_code", lambda _session: True)
        monkeypatch.delenv("SUPERCLAUDE_INSIGHT_PROMPT", raising=False)

        def _request():
            return iw.cmd_request(
                argparse.Namespace(
                    session_id="sess-answer",
                    stop_hook_active=False,
                    cwd=str(workdir),
                    transcript_path=None,
                )
            )

        _request()
        assert json.loads(capsys.readouterr().out)["decision"] == "block"

        _make_transcript(
            pdir,
            "sess-answer",
            [
                {
                    "type": "user",
                    "isMeta": False,
                    "uuid": "r1",
                    "message": {"role": "user", "content": iw.REQUEST_REASON},
                },
                _assistant("a1", "INSIGHT: the answer must survive a lost SessionEnd"),
            ],
        )

        _request()

        assert capsys.readouterr().out.strip() == "", "Stop spoke twice in one session"
        assert _pending_texts(workdir) == ["the answer must survive a lost SessionEnd"]

    def test_it_collects_only_once(self, workdir, monkeypatch, capsys):
        _ns, pdir = _harvest(workdir, monkeypatch, "sess-once")
        monkeypatch.setattr(iw, "_session_changed_code", lambda _session: True)
        monkeypatch.delenv("SUPERCLAUDE_INSIGHT_PROMPT", raising=False)
        calls = []
        real_harvest = iw.cmd_harvest
        monkeypatch.setattr(
            iw, "cmd_harvest", lambda args: (calls.append(args), real_harvest(args))[1]
        )

        for _ in range(3):
            iw.cmd_request(
                argparse.Namespace(
                    session_id="sess-once",
                    stop_hook_active=False,
                    cwd=str(workdir),
                    transcript_path=None,
                )
            )
        capsys.readouterr()

        assert len(calls) == 1


# ---------- CLI entry point ----------


class TestCliEntryPoint:
    """`superclaude insight` is the only invocation that always resolves.

    The script imports superclaude.utils, which is absent from the install tree
    (~/.claude/superclaude/ ships content, not the package), so a bare
    `python3 .../insight_writer.py` raises ModuleNotFoundError. Hooks reach it
    as `superclaude hook insight_writer <subcommand>`; everything user-facing
    goes through `superclaude insight`, the same console script.
    """

    def test_parser_builds_without_a_module_docstring(self, monkeypatch):
        """python -OO (PYTHONOPTIMIZE=2) strips docstrings; `superclaude insight`
        goes through build_parser (the hooks do not), so it must not need the
        module's."""
        monkeypatch.setattr(iw, "__doc__", None)
        args = iw.build_parser().parse_args(["pending-count"])
        assert args.cmd == "pending-count"

    def test_subcommand_is_registered(self):
        from superclaude.cli.main import main as cli

        assert "insight" in cli.commands

    def test_review_routes_through_cli(self, workdir):
        from click.testing import CliRunner

        from superclaude.cli.main import main as cli

        pending = workdir / ".claude" / "insights.pending.jsonl"
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(
            json.dumps({"ts": "2026-08-29T00:00:00Z", "raw_text": "marker one"}) + "\n",
            encoding="utf-8",
        )

        result = CliRunner().invoke(cli, ["insight", "review"])

        assert result.exit_code == 0, result.output
        assert "marker one" in result.output

    def test_options_forward_to_argparse(self, workdir):
        from click.testing import CliRunner

        from superclaude.cli.main import main as cli

        payload = json.dumps({"type": "discovery", "insight": "forwarded through cli"})
        result = CliRunner().invoke(cli, ["insight", "append", "--json", payload])

        assert result.exit_code == 0, result.output
        stored = (workdir / ".claude" / "insights.jsonl").read_text(encoding="utf-8")
        assert "forwarded through cli" in stored

    def test_usage_names_the_console_script(self):
        # prog must read 'superclaude insight', not 'insight_writer' — a user
        # copying the usage line has to get a command that actually runs.
        assert iw.build_parser("superclaude insight").prog == "superclaude insight"
        assert iw.build_parser().prog == "insight_writer"

    def test_command_doc_prescribes_cli_not_bare_python(self):
        doc = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "superclaude"
            / "commands"
            / "insight.md"
        ).read_text(encoding="utf-8")

        # The gotcha line quotes the broken form deliberately; every other
        # mention would be an instruction to run it.
        prescriptions = [
            line
            for line in doc.splitlines()
            if "python3" in line and "never-bare-python" not in line
        ]
        assert prescriptions == [], prescriptions
        assert "superclaude insight review" in doc
