#!/usr/bin/env python3
"""Insight writer/harvester for /sc:insight command and session-lifecycle hooks.

Subcommands:
    append      Write a structured insight to .claude/insights.jsonl (stdin or --json)
    list        Show recent insights
    query       Filter insights by key=value
    stats       Type distribution
    harvest     Scan current session transcript for INSIGHT: markers → pending
    review      List entries in .claude/insights.pending.jsonl
    promote     Move a pending entry to insights.jsonl as a structured insight
    pending-count   Print count of pending entries (for SessionStart notice)

Invocation: `superclaude insight <subcommand>` — the console script carries the
environment where superclaude.utils resolves. Running this file under a bare
`python3` fails with ModuleNotFoundError unless that interpreter happens to have
the package; hooks avoid it by running `superclaude hook insight_writer <subcommand>`.

Hook integration:
    SessionEnd / PreCompact → harvest-from-hook (stdin JSON: reason/trigger + cwd)
    SessionStart            → pending-count-from-hook (stdin JSON: cwd)

Transcript discovery: the hook payload's `transcript_path` is the preferred
source and is used whenever the file exists (see cmd_harvest). Only when it is
absent or stale does the harvester fall back to rebuilding
~/.claude/projects/<encoded-cwd>/<session_id>.jsonl, where encoded-cwd comes
from superclaude.utils.claude_projects_dir_name (every non-alphanumeric → '-').
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from superclaude.utils import (
    claude_projects_dir_name,
    force_utf8_stdio,
    hook_state_dir,
    project_key,
    project_root,
    session_slug,
    user_claude_dir,
)


def _insight_file() -> Path:
    """Durable insight history — user data, anchored at the project root.

    Resolved per call rather than at import: the project anchor comes from the
    environment, and a CWD-relative literal would split the history whenever a
    hook or Bash call runs from a subdirectory.
    """
    return project_root() / ".claude" / "insights.jsonl"


def _pending_file() -> Path:
    """Raw INSIGHT: markers awaiting promotion. Same anchor as _insight_file()."""
    return project_root() / ".claude" / "insights.pending.jsonl"


VALID_TYPES = {"feedback", "decision", "discovery", "pattern", "metric", "annotation"}
# Match INSIGHT: at line start OR inline ('text INSIGHT: rest'). Word boundary
# prevents matching 'INSIGHTS:' or 'INSIGHTFUL:'. Lazy + lookahead lets multiple
# markers on the same physical line each produce their own entry. MULTILINE so
# $ binds end-of-line, not end-of-string.
MARKER_RE = re.compile(
    r"\bINSIGHT\s*:\s*(.+?)(?=\s*\bINSIGHT\s*:|$)",
    re.MULTILINE,
)
# Cap transcript scan to keep hook within 10s timeout on huge sessions.
TRANSCRIPT_TAIL_BYTES = 5 * 1024 * 1024  # 5 MB


# ---------- helpers ----------


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _now_iso() -> str:
    """ISO 8601 with second precision and colon offset (matches existing schema)."""
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> list[dict]:
    """Every parseable row in ``path``; a missing file or a bad line reads as nothing.

    A bad line is one that is not a JSON object: text that does not parse,
    JSON nested deeper than the parser recurses, a bare list, string or null.
    A byte that is not UTF-8 reads as U+FFFD, so one stray byte costs neither
    its row nor the rows after it.
    """
    if not path.exists():
        return []
    out: list[dict] = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                out.append(row)
    return out


def _write_jsonl(path: Path, entries: list[dict], mode: str = "a") -> None:
    _ensure_parent(path)
    with path.open(mode, encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def _git_user() -> str:
    try:
        r = subprocess.run(
            ["git", "config", "user.name"], capture_output=True, text=True, timeout=3
        )
        if r.returncode == 0:
            return r.stdout.strip().lower().replace(" ", "")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"


def _project_dir(cwd: str) -> Path:
    """Claude Code's transcript directory for ``cwd``.

    Fallback path only: cmd_harvest reads the hook payload's ``transcript_path``
    first and comes here when that file is missing. The folder name is the
    shared encoder's — a private copy here once left ``.`` unencoded and found
    no transcript for any dotted cwd.
    """
    return user_claude_dir() / "projects" / claude_projects_dir_name(cwd)


def _find_transcript(session_id: str | None, cwd: str) -> Path | None:
    pdir = _project_dir(cwd)
    if not pdir.exists():
        return None
    if session_id:
        cand = pdir / f"{session_id}.jsonl"
        if cand.exists():
            return cand
    # Fallback: most recently modified jsonl in the project dir
    files = sorted(pdir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


# ---------- write paths ----------


def cmd_append(args: argparse.Namespace) -> int:
    raw = args.json if args.json else sys.stdin.read()
    if not raw.strip():
        print("append: empty input", file=sys.stderr)
        return 2
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"append: invalid JSON — {e}", file=sys.stderr)
        return 2

    entries = payload if isinstance(payload, list) else [payload]
    cleaned: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            print(
                f"append: entry must be object, got {type(entry).__name__}",
                file=sys.stderr,
            )
            return 2
        # Defensive copy: avoid mutating caller's dict (cmd_promote etc.).
        entry = dict(entry)
        if "ts" not in entry:
            entry["ts"] = _now_iso()
        if "author" not in entry:
            entry["author"] = _git_user()
        for required in ("type", "insight"):
            if required not in entry:
                print(f"append: missing required field '{required}'", file=sys.stderr)
                return 2
        if not isinstance(entry["insight"], str) or not entry["insight"].strip():
            print("append: 'insight' must be a non-empty string", file=sys.stderr)
            return 2
        if entry["type"] not in VALID_TYPES:
            print(
                f"append: invalid type '{entry['type']}' — must be one of {sorted(VALID_TYPES)}",
                file=sys.stderr,
            )
            return 2
        if entry["type"] == "annotation":
            ref_ts = entry.get("ref_ts")
            if not ref_ts:
                print("append: annotation requires ref_ts", file=sys.stderr)
                return 2
            if not _annotation_target_exists(ref_ts):
                print(
                    f"append: ref_ts '{ref_ts}' does not match any non-annotation entry",
                    file=sys.stderr,
                )
                return 2
        cleaned.append(entry)

    _write_jsonl(_insight_file(), cleaned)

    print(f"appended {len(cleaned)} insight(s) to {_insight_file()}")
    return 0


def _annotation_target_exists(ref_ts: str) -> bool:
    return any(
        d.get("ts") == ref_ts and d.get("type") != "annotation"
        for d in _read_jsonl(_insight_file())
    )


# ---------- read paths ----------


def cmd_list(args: argparse.Namespace) -> int:
    rows = _read_jsonl(_insight_file())
    if not rows:
        print("(no insights yet)")
        return 0
    for d in rows[-args.limit :]:
        author = d.get("author") or "unknown"
        print(f"{d.get('ts')} [{author}] [{d.get('type')}] {d.get('insight')}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    rows = _read_jsonl(_insight_file())
    if not rows:
        print("(no insights yet)")
        return 0
    if "=" not in args.expr:
        print("query: expected key=value", file=sys.stderr)
        return 2
    key, value = args.expr.split("=", 1)
    if not key.isidentifier():
        print(f"query: invalid key '{key}' (must be identifier)", file=sys.stderr)
        return 2
    for d in rows:
        hit = value in (d.get("tags") or []) if key == "tags" else d.get(key) == value
        if hit:
            print(json.dumps(d, ensure_ascii=False, indent=2))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    rows = _read_jsonl(_insight_file())
    if not rows:
        print("(no insights yet)")
        return 0
    counts = Counter(
        d.get("type") for d in rows if args.all or d.get("type") != "annotation"
    )
    print("Type distribution:")
    for t, n in counts.most_common():
        print(f"  {n:>4}  {t}")
    print(f"Total: {sum(counts.values())}")
    return 0


# ---------- harvest ----------


# Marker ids already filed, kept past the pending row that carried them.
# Dedup read the pending file alone, and promote removes the row it promotes —
# so PreCompact harvest → promote → SessionEnd harvest of the same transcript
# re-created an entry the user had already dealt with. Deliberately not one of
# the prunable prefixes: a swept ledger forgets, and forgetting is the bug.
# Bounded instead, oldest first, because it only ever needs the recent past.
HARVEST_LEDGER_MAX = 2000


def _harvest_ledger_file() -> Path:
    return hook_state_dir() / f"insight_harvested_{project_key()}.json"


def _read_harvest_ledger() -> list[str]:
    try:
        data = json.loads(_harvest_ledger_file().read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # ValueError: bad JSON or bytes
        return []
    uuids = data.get("uuids") if isinstance(data, dict) else None
    return [str(u) for u in uuids] if isinstance(uuids, list) else []


def _extend_harvest_ledger(marker_ids: list[str]) -> None:
    if not marker_ids:
        return
    kept = (_read_harvest_ledger() + marker_ids)[-HARVEST_LEDGER_MAX:]
    path = _harvest_ledger_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"uuids": kept}), encoding="utf-8")
    except OSError:
        pass  # a lost ledger costs a duplicate, never a crash


def cmd_harvest(args: argparse.Namespace) -> int:
    """Scan transcript for INSIGHT: markers → append unique entries to pending.

    Pending file resolves through _pending_file() like every other writer, so
    harvest and promote never disagree about which project's file they are on.
    args.cwd stays the transcript anchor: Claude Code encodes the *session* cwd
    into the transcript directory name, which is not always the project root.
    """
    cwd = args.cwd or os.getcwd()
    # Claude Code names the transcript on stdin. Rebuilding the path from cwd and
    # session id, then falling back to the newest file in that directory, reads
    # the other window's live session whenever two are open on one repository.
    given = getattr(args, "transcript_path", None)
    transcript = Path(given) if given else None
    if transcript is None or not transcript.exists():
        transcript = _find_transcript(args.session_id, cwd)
    if not transcript:
        return 0  # silent: no transcript yet (e.g., first session)

    pending_path = _pending_file()

    existing_uuids: set[str] = set(_read_harvest_ledger())
    existing_uuids.update(e.get("uuid", "") for e in _read_jsonl(pending_path))

    new_entries: list[dict] = []
    awaiting_reply = False
    with transcript.open("rb") as raw_f:
        # Tail-only scan for huge transcripts. Small files read in full.
        size = transcript.stat().st_size
        if size > TRANSCRIPT_TAIL_BYTES:
            seek_pos = size - TRANSCRIPT_TAIL_BYTES
            # Only discard the first line if we landed mid-line. Peek the byte
            # before seek_pos: if it's '\n', we're already at line start.
            raw_f.seek(seek_pos - 1)
            prev = raw_f.read(1)
            if prev != b"\n":
                raw_f.readline()  # discard partial line
        # Decode after seek so we don't break inside a multi-byte sequence.
        f = (line.decode("utf-8", errors="replace") for line in raw_f)
        for raw in f:
            try:
                rec = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            # Assistant records are scanned too. Harvesting user records alone
            # meant the only producer was the user typing INSIGHT: by hand, which
            # happened 5 times in 10 months — the subsystem had no other source.
            if rec.get("type") not in ("user", "assistant"):
                continue
            # A sub-agent's transcript is not this session's lesson, and the
            # branch never saw the request it would be answering.
            if rec.get("isSidechain"):
                continue
            msg = rec.get("message", {})
            content = msg.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    c.get("text", "") if isinstance(c, dict) else str(c)
                    for c in content
                )
            if not isinstance(content, str):
                continue
            # The Stop hook's own request names the marker it is asking for.
            # Strip the sentinel rather than dropping the record: an answer that
            # quotes the prompt it is answering — "you asked for X, here it is" —
            # is a normal shape, and dropping it discarded the very line the
            # request had just asked for. The request text itself is written to
            # avoid a literal marker, so what remains cannot self-harvest.
            if REQUEST_SENTINEL in content:
                awaiting_reply = True
                if rec.get("type") == "user":
                    # This record *is* the request — Claude Code delivers a Stop
                    # reason in the user role, marked isMeta. The isMeta skip
                    # below must not run before this check: it would otherwise
                    # discard the request before its sentinel is ever seen, and
                    # awaiting_reply would never turn True at all (2026-08-29).
                    # Never harvest it either way.
                    continue
                # An assistant record carrying the sentinel is a reply quoting
                # the prompt it answers. Strip the sentinel and keep the reply:
                # dropping the record discarded the very line just asked for.
                content = content.replace(REQUEST_SENTINEL, " ")
            elif rec.get("type") == "user":
                # A genuine next turn (or a tool result) closes the window a
                # request opened. Closing it per-assistant-record instead once
                # missed real answers: extended thinking splits one logical
                # reply into several assistant records — a thinking block, then
                # the text block — sharing the same turn, and the marker can
                # land in either. Left open until a real user record intervenes,
                # the window still cannot leak into a later, unrelated turn: one
                # always sits between this reply and the next (2026-08-29).
                awaiting_reply = False
            # isMeta records other than the request above carry no lesson of
            # their own — system reminders, hook bookkeeping. Skipped only now,
            # after the sentinel check: skipping any earlier discarded the
            # request itself before its content was ever inspected, since
            # Claude Code delivers it marked isMeta too (2026-08-29).
            if rec.get("isMeta"):
                continue
            # An assistant marker counts only while answering a request. Every
            # other occurrence is the model explaining, quoting or repeating the
            # format — a document about this subsystem would otherwise file
            # itself (2026-05-08 false-positive batch). A user typing the marker
            # is explicit intent and always counts, regardless of this flag.
            if rec.get("type") == "assistant" and not awaiting_reply:
                continue
            for m in MARKER_RE.finditer(content):
                marker_text = m.group(1).strip()
                if not marker_text:
                    continue
                # Per-marker uuid: message uuid + offset hash for stable dedup
                base_uuid = rec.get("uuid", "")
                marker_id = f"{base_uuid}:{hashlib.md5(marker_text.encode('utf-8')).hexdigest()[:8]}"
                if marker_id in existing_uuids:
                    continue
                existing_uuids.add(marker_id)
                new_entries.append(
                    {
                        "harvested_at": _now_iso(),
                        "session_id": rec.get("sessionId") or args.session_id,
                        "source": args.source,
                        "user_ts": rec.get("timestamp"),
                        "raw_text": marker_text,
                        "uuid": marker_id,
                        "transcript": str(transcript),
                    }
                )

    if not new_entries:
        return 0

    _write_jsonl(pending_path, new_entries)
    _extend_harvest_ledger([e["uuid"] for e in new_entries])

    if not getattr(args, "quiet", False):
        print(
            f"🟡 harvested {len(new_entries)} pending insight(s) — /sc:insight --review"
        )
    return 0


# ---------- review / promote / pending-count ----------


def _write_pending(entries: list[dict]) -> None:
    if not entries:
        if _pending_file().exists():
            _pending_file().unlink()
        return
    _write_jsonl(_pending_file(), entries, mode="w")


def cmd_review(args: argparse.Namespace) -> int:
    pending = _read_jsonl(_pending_file())
    if not pending:
        print("(no pending insights)")
        return 0
    print(
        f"# {len(pending)} pending insight(s) — promote with: superclaude insight promote --index N --type TYPE"
    )
    for i, e in enumerate(pending):
        ts = e.get("user_ts") or e.get("harvested_at", "")
        src = e.get("source", "?")
        text = e.get("raw_text", "").replace("\n", " ")
        print(f"[{i}] ts={ts} source={src}")
        print(f"    {text[:200]}")
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    pending = _read_jsonl(_pending_file())
    if args.index < 0 or args.index >= len(pending):
        print(
            f"promote: index {args.index} out of range (have {len(pending)})",
            file=sys.stderr,
        )
        return 2
    p = pending[args.index]
    insight_text = (args.insight or p.get("raw_text", "")).strip()
    if not insight_text:
        print(
            f'promote: pending entry {args.index} has empty raw_text; pass --insight "..."',
            file=sys.stderr,
        )
        return 2
    entry = {
        "ts": _now_iso(),
        "type": args.type,
        "insight": insight_text,
        "author": _git_user(),
        "context": f"harvested from session {p.get('session_id', '?')} ({p.get('source', '?')})",
    }
    if args.tags:
        entry["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]

    payload = json.dumps(entry, ensure_ascii=False)
    rc = cmd_append(argparse.Namespace(json=payload))
    if rc != 0:
        # Append failed (validation error): preserve pending so user can retry.
        return rc

    # Append succeeded — only now is it safe to remove from pending.
    pending.pop(args.index)
    _write_pending(pending)
    print(
        f"promoted index {args.index} → {_insight_file()} (remaining pending: {len(pending)})"
    )
    return 0


def cmd_discard(args: argparse.Namespace) -> int:
    """Drop pending rows that will never be promoted (harvest false positives).

    Promotion was the only exit from pending, so noise — text that merely quoted
    the marker — could only be cleared by filing it as a real insight or by
    leaving the SessionStart notice permanently lit. No ledger write here: the
    uuid was filed at harvest time, so a discarded row stays discarded.
    """
    pending = _read_jsonl(_pending_file())
    try:
        indices = sorted(
            {int(tok) for tok in str(args.index).split(",") if tok.strip()},
            reverse=True,
        )
    except ValueError:
        print(
            f"discard: --index takes comma-separated integers, got {args.index!r}",
            file=sys.stderr,
        )
        return 2
    if not indices:
        print("discard: --index requires at least one index", file=sys.stderr)
        return 2
    out_of_range = [i for i in indices if i < 0 or i >= len(pending)]
    if out_of_range:
        # All-or-nothing: a typo in one index must not silently drop the others.
        listed = ", ".join(str(i) for i in sorted(out_of_range))
        print(
            f"discard: index {listed} out of range (have {len(pending)})",
            file=sys.stderr,
        )
        return 2
    # Descending, so each pop leaves the still-unprocessed lower indices valid.
    for i in indices:
        text = pending.pop(i).get("raw_text", "").replace("\n", " ")
        # Echo the text: discard has no undo, so scrollback is the only copy.
        print(f"discarded [{i}] {text[:120]}")
    _write_pending(pending)
    print(
        f"discarded {len(indices)} pending insight(s) (remaining pending: {len(pending)})"
    )
    return 0


def cmd_pending_count(args: argparse.Namespace) -> int:
    # Same resolver as cmd_harvest, so the SessionStart notice always reads the
    # pending file harvest wrote.
    n = len(_read_jsonl(_pending_file()))
    if n > 0:
        print(f"🟡 {n} pending insight(s) — run /sc:insight --review")
    return 0


# Marks the Stop hook's own request so harvest does not read it back as an
# insight, and so the model can see which turn it is answering.
REQUEST_SENTINEL = "[sc-insight-request]"

# Stop runs at the end of every assistant turn, not at the end of the session,
# so this asks about the work just done rather than about a session that is
# still running — the earlier "before finishing" wording asked for a
# retrospective on a task that had barely started. It deliberately never writes
# a literal marker, so the request cannot harvest as its own answer.
REQUEST_REASON = (
    f"{REQUEST_SENTINEL} This turn changed code. If that work produced a lesson "
    "worth keeping — a non-obvious cause, a decision and its reasoning, a trap "
    "that cost time — end your reply with one line beginning with the word "
    "INSIGHT followed by a colon and the lesson. One line, specific enough to "
    "act on months from now. If nothing here qualifies, say so in a few words "
    "and stop; do not invent one."
)


def _request_guard_file(session_id: str | None) -> Path:
    """One-shot marker so a session is asked at most once."""
    slug = session_slug(session_id) or "nosession"
    return hook_state_dir() / f"insight_prompt_{project_key()}_{slug}.json"


# Paths the framework itself writes inside a project worktree. A project- or
# local-scope install keeps its runtime cache, its pending markers and its agent
# memory store under <project>/.claude, and project scope gets no git-exclude
# block at all — so without this filter the framework's own files answered
# "did the session change code?" with yes, and a read-only session ended on a
# blocking Stop. Filtering here holds in every scope, which the exclude list
# alone cannot do.
_FRAMEWORK_OWNED_PATHS = (
    ".claude/.superclaude_hooks/",
    ".claude/insights.jsonl",
    ".claude/insights.pending.jsonl",
    ".claude/agent-memory/",
    ".claude/agent-memory-local/",
)


# Below the `timeout` in hooks.json of both callers — SessionStart (5 s) and
# Stop (10 s) — each of which runs git status once. Claude Code's timer starts
# first, so a value equal to a caller's timeout lets Claude Code kill the hook
# before this one fires. tests/unit/test_hook_timeouts.py holds the margin.
GIT_STATUS_TIMEOUT_SECONDS = 3


def _status_lines() -> list[str] | None:
    """Sorted `git status --porcelain` lines, framework-owned paths removed.

    Returns None when git cannot answer at all — no repository, no git on PATH,
    a timeout — which every caller treats as "do not prompt".
    """
    try:
        result = subprocess.run(
            # -uall: without it git collapses an untracked directory to a
            # single `?? .claude/` line, and a framework-owned path inside it
            # can no longer be recognised or filtered.
            ["git", "status", "--porcelain", "-uall"],
            cwd=str(project_root()),
            capture_output=True,
            text=True,
            timeout=GIT_STATUS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None

    lines = []
    for raw in result.stdout.splitlines():
        if len(raw) < 4:
            continue
        path = raw[3:]
        if " -> " in path:  # rename/copy: the destination is what exists now
            path = path.split(" -> ", 1)[1]
        path = path.strip().strip('"')
        if any(path.startswith(owned) for owned in _FRAMEWORK_OWNED_PATHS):
            continue
        lines.append(raw)
    return sorted(lines)


def _fingerprint(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _tree_fingerprint() -> str | None:
    """A hash of the working tree's status, or None when git cannot answer."""
    lines = _status_lines()
    if lines is None:
        return None
    return _fingerprint(lines)


def _session_baseline_file(session_id: str | None) -> Path:
    """Where SessionStart records what the tree looked like before the session."""
    slug = session_slug(session_id) or "nosession"
    return hook_state_dir() / f"insight_baseline_{project_key()}_{slug}.json"


def cmd_session_baseline(args: argparse.Namespace) -> int:
    """SessionStart: remember the tree so Stop can tell what this session did.

    Without it the gate could only ask "is the tree dirty now", which a
    repository dirty before the session started answers yes on the very first
    turn — spending the one request a session gets on a turn that changed
    nothing.
    """
    fingerprint = _tree_fingerprint()
    if fingerprint is None:
        return 0
    path = _session_baseline_file(getattr(args, "session_id", None))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"fingerprint": fingerprint, "at": _now_iso()}),
            encoding="utf-8",
        )
    except OSError:
        pass  # a missing baseline degrades to the proxy, it does not break Stop
    return 0


def _session_changed_code(session_id: str | None) -> bool:
    """Did *this* session change code, rather than "is the tree dirty".

    One git status, read for both the fingerprint and the no-baseline
    fallback: the Stop hook's timeout budget counts one call.
    """
    lines = _status_lines()
    if lines is None:
        return False
    try:
        recorded = json.loads(
            _session_baseline_file(session_id).read_text(encoding="utf-8")
        ).get("fingerprint")
    except (OSError, ValueError, RecursionError, AttributeError):
        recorded = None
    if not recorded:
        return bool(lines)
    return bool(_fingerprint(lines) != recorded)


def _answer_collected_file(session_id: str | None) -> Path:
    """One-shot marker for the post-request harvest."""
    slug = session_slug(session_id) or "nosession"
    return hook_state_dir() / f"insight_answered_{project_key()}_{slug}.json"


def _collect_answer_once(args: argparse.Namespace) -> None:
    """Harvest the reply to this session's request, exactly once, silently.

    Stop output has to be either nothing or the block JSON, so the harvest
    notice is suppressed here; the SessionStart count reports the total.
    """
    marker = _answer_collected_file(getattr(args, "session_id", None))
    if marker.exists():
        return
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(_now_iso(), encoding="utf-8")
    except OSError:
        return
    try:
        cmd_harvest(
            argparse.Namespace(
                cwd=getattr(args, "cwd", None) or os.getcwd(),
                session_id=getattr(args, "session_id", None),
                source="stop",
                transcript_path=getattr(args, "transcript_path", None),
                quiet=True,
            )
        )
    except Exception:
        pass  # a Stop hook never fails the turn over a bookkeeping scan


def cmd_request(args: argparse.Namespace) -> int:
    """Stop hook: ask the model for one INSIGHT: line, at most once per session.

    The harvester works and has always worked; nothing produced the markers it
    scans for, so it returned zero for three and a half months. The manual entry
    point, /sc:insight, is typed a handful of times a year, and a rule attached to
    /sc:reflect or /sc:save inherits the same problem — those have to be typed
    too. A Stop hook is the only producer that does not.

    Four gates, because a Stop hook that blocks is intrusive by construction:
    the opt-out env var, Claude Code's own re-entry flag, one fire per session,
    and a working tree this session actually changed.
    """
    if os.environ.get("SUPERCLAUDE_INSIGHT_PROMPT", "1").lower() in (
        "0",
        "false",
        "no",
    ):
        return 0
    # Set by Claude Code when a Stop hook already continued this turn. Without
    # this check the block below would answer itself forever.
    if getattr(args, "stop_hook_active", False):
        return 0

    session_id = getattr(args, "session_id", None)
    guard = _request_guard_file(session_id)
    if guard.exists():
        # The answer lands in the turn after the ask, and Stop never harvested —
        # only PreCompact and SessionEnd do, so a session that ends without
        # either lost the line it had just requested. Collect it here, once.
        _collect_answer_once(args)
        return 0
    if not _session_changed_code(getattr(args, "session_id", None)):
        return 0

    try:
        guard.parent.mkdir(parents=True, exist_ok=True)
        guard.write_text(_now_iso(), encoding="utf-8")
    except OSError:
        return 0  # cannot guarantee one-shot, so do not ask at all

    print(json.dumps({"decision": "block", "reason": REQUEST_REASON}))
    return 0


# ---------- main ----------


def build_parser(prog: str = "insight_writer") -> argparse.ArgumentParser:
    # python -OO (PYTHONOPTIMIZE=2) strips the module docstring.
    description = __doc__.split("\n")[0] if __doc__ else None
    p = argparse.ArgumentParser(prog=prog, description=description)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("append")
    a.add_argument("--json", help="JSON object or array (default: stdin)")
    a.set_defaults(fn=cmd_append)

    ls = sub.add_parser("list")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(fn=cmd_list)

    q = sub.add_parser("query")
    q.add_argument("expr", help="key=value (e.g. type=feedback, tags=rules)")
    q.set_defaults(fn=cmd_query)

    s = sub.add_parser("stats")
    s.add_argument("--all", action="store_true", help="include annotations")
    s.set_defaults(fn=cmd_stats)

    h = sub.add_parser("harvest")
    h.add_argument(
        "--source", default="other", help="hook source (clear|compact|other|...)"
    )
    h.add_argument("--session-id", default=os.environ.get("CLAUDE_SESSION_ID"))
    h.add_argument("--cwd", default=None)
    h.add_argument("--transcript-path", default=None)
    h.set_defaults(fn=cmd_harvest)

    r = sub.add_parser("review")
    r.set_defaults(fn=cmd_review)

    pr = sub.add_parser("promote")
    pr.add_argument("--index", type=int, required=True)
    pr.add_argument("--type", required=True, choices=sorted(VALID_TYPES))
    pr.add_argument("--insight", help="override raw_text")
    pr.add_argument("--tags", help="comma-separated tags")
    pr.set_defaults(fn=cmd_promote)

    dc = sub.add_parser("discard")
    dc.add_argument("--index", required=True, help="comma-separated indices to drop")
    dc.set_defaults(fn=cmd_discard)

    # No --cwd: the pending file is anchored on project_root(), so accepting a
    # cwd here would be a flag that silently does nothing.
    pc = sub.add_parser("pending-count")
    pc.set_defaults(fn=cmd_pending_count)

    sb = sub.add_parser("session-baseline")
    sb.add_argument("--session-id", default=os.environ.get("CLAUDE_SESSION_ID"))
    sb.set_defaults(fn=cmd_session_baseline)

    rq = sub.add_parser("request")
    rq.add_argument("--session-id", default=os.environ.get("CLAUDE_SESSION_ID"))
    rq.add_argument("--cwd", default=None)
    rq.add_argument("--transcript-path", default=None)
    rq.add_argument("--stop-hook-active", action="store_true")
    rq.set_defaults(fn=cmd_request)

    return p


def main(argv: list[str] | None = None, prog: str = "insight_writer") -> int:
    if argv is None:
        argv = sys.argv[1:]

    # Hook entry points: SessionStart/PreCompact/SessionEnd/Stop pipe the event
    # JSON to stdin. The subcommands take a plain Namespace, so it is built from
    # the payload here rather than rendered to argv and parsed back.
    if argv and argv[0] in (
        "request-from-hook",
        "harvest-from-hook",
        "pending-count-from-hook",
    ):
        try:
            data = json.loads(sys.stdin.read() or "{}")
        except (json.JSONDecodeError, RecursionError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        session_id = str(data.get("session_id", ""))
        cwd = str(data.get("cwd", os.getcwd()))
        transcript_path = (
            str(data["transcript_path"]) if data.get("transcript_path") else None
        )
        if argv[0] == "request-from-hook":
            return cmd_request(
                argparse.Namespace(
                    session_id=session_id,
                    cwd=cwd,
                    transcript_path=transcript_path,
                    stop_hook_active=bool(data.get("stop_hook_active")),
                )
            )
        if argv[0] == "pending-count-from-hook":
            # SessionStart is the only event that runs before the session can
            # change anything, so the baseline is recorded here rather than in a
            # fifteenth hook and a second interpreter spawn.
            cmd_session_baseline(argparse.Namespace(session_id=session_id))
            return cmd_pending_count(argparse.Namespace())
        # SessionEnd carries 'reason', PreCompact 'trigger'.
        source = data.get("reason") or data.get("trigger") or "other"
        return cmd_harvest(
            argparse.Namespace(
                source=str(source),
                session_id=session_id,
                cwd=cwd,
                transcript_path=transcript_path,
            )
        )

    args = build_parser(prog).parse_args(argv)
    rc: int = args.fn(args)
    return rc


if __name__ == "__main__":
    force_utf8_stdio()
    sys.exit(main())
