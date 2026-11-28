"""Tests for parallel-A/B single-variant runner (Phase 3)."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from superclaude.scripts.parallel_ab.observation import Observation, ToolCall
from superclaude.scripts.parallel_ab.runner import (
    SpawnResult,
    _build_cmd,
    _default_spawn,
    _looks_like_auth_fail,
    _parse_output,
    run_variant,
)
from superclaude.scripts.parallel_ab.spec_loader import RunnerCfg, Scenario, Variant


def _scenario() -> Scenario:
    return Scenario(input="/sc:brainstorm rate limiter", baseline_skill="brainstorm")


def _variant(id_: str = "A", flag: str = "--vs[k:5]") -> Variant:
    return Variant(id=id_, flag=flag, extra_args="")


def _cfg(bare: bool = True, oauth_fallback: bool = True) -> RunnerCfg:
    return RunnerCfg(
        model="claude-haiku-4-5",
        timeout_seconds=60,
        bare=bare,
        oauth_fallback=oauth_fallback,
    )


def _json_stdout(
    text: str = "hello",
    input_tokens: int = 1240,
    output_tokens: int = 3200,
    tools: list[dict] | None = None,
) -> bytes:
    """stream-json stdout: one assistant event (its tool_use blocks are
    expanded from *tools* ``{name, count}`` pairs) and one result event."""
    content = [
        {"type": "tool_use", "id": f"t{i}", "name": t["name"], "input": {}}
        for t in (tools or [])
        for i in range(int(t["count"]))
    ]
    events = [
        {"type": "assistant", "message": {"role": "assistant", "content": content}},
        {
            "type": "result",
            "subtype": "success",
            "result": text,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        },
    ]
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode("utf-8")


class _FakeSpawner:
    """Records calls and returns canned :class:`SpawnResult` per invocation."""

    def __init__(self, results: list[SpawnResult | Exception]):
        self._results = list(results)
        self.calls: list[tuple[list[str], int]] = []

    async def __call__(self, cmd: list[str], timeout_s: int) -> SpawnResult:
        self.calls.append((list(cmd), timeout_s))
        if not self._results:
            raise AssertionError("FakeSpawner exhausted")
        item = self._results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.mark.asyncio
async def test_ok_path_writes_observation(tmp_path: Path):
    spawner = _FakeSpawner(
        [SpawnResult(stdout=_json_stdout(), stderr=b"", returncode=0)]
    )
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert isinstance(obs, Observation)
    assert obs.exit_status == "ok"
    assert obs.tokens.input == 1240
    assert obs.tokens.output == 3200
    out_file = tmp_path / "obs-A.json"
    assert out_file.exists()
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["variant_id"] == "A"
    assert loaded["exit_status"] == "ok"


@pytest.mark.asyncio
async def test_non_zero_exit_with_oauth_fallback_retries(tmp_path: Path):
    # plain (non-slash) input so --bare is actually added and the retry can drop it
    plain = Scenario(input="explain rate limiting", baseline_skill=None)
    spawner = _FakeSpawner(
        [
            SpawnResult(
                stdout=b"",
                stderr=b"Error: not authenticated. Please log in.",
                returncode=1,
            ),
            SpawnResult(stdout=_json_stdout(), stderr=b"", returncode=0),
        ]
    )
    obs = await run_variant(
        _variant(),
        plain,
        _cfg(bare=True, oauth_fallback=True),
        tmp_path,
        spawner=spawner,
    )
    assert obs.exit_status == "ok"
    assert len(spawner.calls) == 2
    # second cmd should drop --bare
    assert "--bare" in spawner.calls[0][0]
    assert "--bare" not in spawner.calls[1][0]


@pytest.mark.asyncio
async def test_non_zero_exit_without_oauth_fallback_does_not_retry(tmp_path: Path):
    spawner = _FakeSpawner(
        [
            SpawnResult(stdout=b"", stderr=b"Error: not authenticated", returncode=1),
        ]
    )
    obs = await run_variant(
        _variant(),
        _scenario(),
        _cfg(bare=True, oauth_fallback=False),
        tmp_path,
        spawner=spawner,
    )
    assert obs.exit_status == "error"
    assert len(spawner.calls) == 1


@pytest.mark.asyncio
async def test_non_zero_exit_without_auth_pattern_does_not_retry(tmp_path: Path):
    # exit=1 but stderr has no auth keywords → don't retry even with oauth_fallback
    spawner = _FakeSpawner(
        [
            SpawnResult(stdout=b"", stderr=b"Error: file not found", returncode=1),
        ]
    )
    obs = await run_variant(
        _variant(),
        _scenario(),
        _cfg(bare=True, oauth_fallback=True),
        tmp_path,
        spawner=spawner,
    )
    assert obs.exit_status == "error"
    assert len(spawner.calls) == 1


@pytest.mark.asyncio
async def test_timeout_produces_timeout_obs(tmp_path: Path):
    spawner = _FakeSpawner([asyncio.TimeoutError()])
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert obs.exit_status == "timeout"
    assert (tmp_path / "obs-A.json").exists()


@pytest.mark.asyncio
async def test_tool_calls_counted_from_assistant_tool_use_blocks(tmp_path: Path):
    tools = [{"name": "Grep", "count": 3}, {"name": "Read", "count": 2}]
    spawner = _FakeSpawner(
        [
            SpawnResult(stdout=_json_stdout(tools=tools), stderr=b"", returncode=0),
        ]
    )
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert obs.tool_calls == (
        ToolCall(name="Grep", count=3),
        ToolCall(name="Read", count=2),
    )


@pytest.mark.asyncio
async def test_plain_text_stdout_fallback_zero_tokens(tmp_path: Path):
    spawner = _FakeSpawner(
        [SpawnResult(stdout=b"plain text reply", stderr=b"", returncode=0)]
    )
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert obs.exit_status == "ok"
    assert obs.tokens.input == 0
    assert obs.tokens.output == 0
    assert obs.final_output_sha256  # non-empty


# ---- pure helpers ----


def test_build_cmd_includes_bare():
    # non-slash input → --bare is honored
    plain = Scenario(input="explain rate limiting", baseline_skill=None)
    cmd = _build_cmd(_variant(), plain, _cfg(bare=True))
    assert "--bare" in cmd
    assert "--model" in cmd
    assert "claude-haiku-4-5" in cmd


def test_build_cmd_omits_bare():
    plain = Scenario(input="explain rate limiting", baseline_skill=None)
    cmd = _build_cmd(_variant(), plain, _cfg(bare=False))
    assert "--bare" not in cmd


def test_build_cmd_suppresses_bare_for_slash_command():
    # --bare strips skills → a /sc: input would resolve to "Unknown command"
    cmd = _build_cmd(_variant(), _scenario(), _cfg(bare=True))
    assert "--bare" not in cmd


def test_build_cmd_prompt_concatenates_input_flag_extra_args():
    v = Variant(id="X", flag="--vs", extra_args="--explain")
    cmd = _build_cmd(v, _scenario(), _cfg(bare=False))
    # prompt is the last argument, after the `--` option terminator
    prompt = cmd[-1]
    assert cmd[-2] == "--"
    assert "/sc:brainstorm rate limiter" in prompt
    assert "--vs" in prompt
    assert "--explain" in prompt


def test_build_cmd_empty_flag_no_double_space():
    v = Variant(id="X", flag="", extra_args="")
    cmd = _build_cmd(v, _scenario(), _cfg(bare=False))
    assert cmd[-2:] == ["--", "/sc:brainstorm rate limiter"]


def test_build_cmd_flag_first_prompt_is_not_parsed_as_option():
    # SC flags are typed first ("--introspect analyze X"); without `--` the
    # claude CLI reads them as its own options and dies before a turn.
    flag_first = Scenario(input="--introspect analyze auth.py", baseline_skill=None)
    cmd = _build_cmd(_variant(flag=""), flag_first, _cfg(bare=True))
    assert cmd[-2:] == ["--", "--introspect analyze auth.py"]
    # every claude option comes before the terminator
    assert cmd.index("--bare") < cmd.index("--")


def test_looks_like_auth_fail_detects_keywords():
    assert _looks_like_auth_fail(b"Authentication failed")
    assert _looks_like_auth_fail(b"missing API key")
    assert _looks_like_auth_fail(b"unauthorized request")
    assert _looks_like_auth_fail(b"please login")
    assert _looks_like_auth_fail(b"invalid credentials")
    assert not _looks_like_auth_fail(b"file not found")
    assert not _looks_like_auth_fail(b"")


def test_parse_output_handles_invalid_json():
    p = _parse_output(b"not json at all")
    assert p.text == "not json at all"
    assert p.input_tokens == 0
    assert p.output_tokens == 0


def test_parse_output_extracts_usage_and_tools():
    payload = _json_stdout(
        text="reply",
        input_tokens=10,
        output_tokens=20,
        tools=[{"name": "Bash", "count": 1}],
    )
    p = _parse_output(payload)
    assert p.text == "reply"
    assert p.input_tokens == 10
    assert p.output_tokens == 20
    assert p.tool_calls == (ToolCall(name="Bash", count=1),)


def test_parse_output_extracts_is_error_flag():
    err_payload = json.dumps(
        {"type": "result", "result": "rate limited", "is_error": True}
    ).encode("utf-8")
    assert _parse_output(err_payload).is_error is True
    # absent key defaults to False
    assert _parse_output(_json_stdout()).is_error is False


@pytest.mark.asyncio
async def test_run_variant_marks_json_is_error_as_error(tmp_path: Path):
    # claude -p can return rc=0 with is_error=true (API-level failure)
    payload = json.dumps(
        {"type": "result", "result": "overloaded", "is_error": True}
    ).encode("utf-8")
    spawner = _FakeSpawner([SpawnResult(stdout=payload, stderr=b"", returncode=0)])
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert obs.exit_status == "error"


# ── refusal classification (Fable 5.x stop_reason "refusal") ─────────────────


def _refusal_stdout(category: str | None = "cyber") -> bytes:
    payload = {
        "type": "result",
        "subtype": "success",
        "result": "I can't help with that request.",
        "stop_reason": "refusal",
        "usage": {"input_tokens": 900, "output_tokens": 40},
    }
    if category is not None:
        payload["stop_details"] = {"category": category}
    return json.dumps(payload).encode("utf-8")


def test_parse_output_detects_refusal_with_category():
    parsed = _parse_output(_refusal_stdout("reasoning_extraction"))
    assert parsed.refusal_category == "reasoning_extraction"
    assert parsed.is_error is False


def test_parse_output_refusal_without_category_is_unknown():
    assert _parse_output(_refusal_stdout(None)).refusal_category == "unknown"


def test_parse_output_normal_result_has_no_refusal():
    assert _parse_output(_json_stdout()).refusal_category is None


@pytest.mark.asyncio
async def test_refusal_gets_its_own_exit_status(tmp_path: Path):
    # rc=0 and is_error absent: without classification this would read as ok
    # and the refusal text would be hashed as a real answer.
    spawner = _FakeSpawner(
        [SpawnResult(stdout=_refusal_stdout("cyber"), stderr=b"", returncode=0)]
    )
    obs = await run_variant(_variant(), _scenario(), _cfg(), tmp_path, spawner=spawner)
    assert obs.exit_status == "refusal"
    assert obs.refusal_category == "cyber"
    loaded = json.loads((tmp_path / "obs-A.json").read_text(encoding="utf-8"))
    assert loaded["exit_status"] == "refusal"
    assert loaded["refusal_category"] == "cyber"


def test_parse_output_subtype_fallback_yields_unknown():
    payload = json.loads(_refusal_stdout(None))
    del payload["stop_reason"]
    payload["subtype"] = "error_refusal"
    parsed = _parse_output(json.dumps(payload).encode("utf-8"))
    assert parsed.refusal_category == "unknown"


@pytest.mark.parametrize("details", ["cyber", ["cyber"], 7])
def test_parse_output_non_dict_stop_details_yields_unknown(details):
    payload = json.loads(_refusal_stdout(None))
    payload["stop_details"] = details
    parsed = _parse_output(json.dumps(payload).encode("utf-8"))
    assert parsed.refusal_category == "unknown"


def test_parse_output_near_miss_is_not_a_refusal():
    # Refusal-sounding text with a normal stop_reason must not trip the detector:
    # it keys on the API fields, not on the wording of the answer.
    payload = {
        "type": "result",
        "subtype": "success",
        "result": "I can't help with that, but here is why.",
        "stop_reason": "end_turn",
    }
    assert _parse_output(json.dumps(payload).encode("utf-8")).refusal_category is None


@pytest.mark.asyncio
async def test_refusal_wins_over_is_error_and_nonzero_rc(tmp_path: Path):
    # The refusal is the more specific signal: keep it even when the run also
    # reports is_error or a non-zero exit, so the matrix never hides a refusal
    # behind a generic error.
    payload = json.loads(_refusal_stdout("bio"))
    payload["is_error"] = True
    spawner = _FakeSpawner(
        [
            SpawnResult(
                stdout=json.dumps(payload).encode("utf-8"), stderr=b"", returncode=1
            )
        ]
    )
    obs = await run_variant(
        _variant(),
        _scenario(),
        _cfg(bare=False, oauth_fallback=False),
        tmp_path,
        spawner=spawner,
    )
    assert obs.exit_status == "refusal"
    assert obs.refusal_category == "bio"


# ── stream-json parsing (assistant events carry the refusal category) ────────


def _stream_stdout(
    *,
    category: str | None = None,
    result_stop_reason: bool = False,
    tool_names: tuple[str, ...] = ("Read", "Read", "Grep"),
    text: str = "streamed answer",
) -> bytes:
    content = [
        {"type": "tool_use", "id": f"t{i}", "name": n, "input": {}}
        for i, n in enumerate(tool_names)
    ]
    message = {
        "role": "assistant",
        "content": content,
        "stop_reason": "tool_use",
        "stop_details": None,
    }
    if category is not None:
        message["stop_reason"] = "refusal"
        message["stop_details"] = {"category": category}
    result = {
        "type": "result",
        "subtype": "success",
        "result": text,
        "usage": {"input_tokens": 700, "output_tokens": 90},
        "total_cost_usd": 0.02,
        "num_turns": 2,
    }
    if result_stop_reason:
        # CLI 2.1.258 result schema: top-level stop_reason, no stop_details.
        result["stop_reason"] = "refusal"
    events = [
        {"type": "system", "subtype": "init", "model": "claude-fable-5-1"},
        {"type": "assistant", "message": message},
        result,
    ]
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode("utf-8")


def test_build_cmd_requests_stream_json_with_verbose():
    cmd = _build_cmd(_variant(), _scenario(), _cfg())
    assert cmd[cmd.index("--output-format") + 1] == "stream-json"
    assert "--verbose" in cmd


def test_stream_parse_recovers_category_from_assistant_message():
    parsed = _parse_output(
        _stream_stdout(category="reasoning_extraction", result_stop_reason=True)
    )
    assert parsed.refusal_category == "reasoning_extraction"
    assert parsed.text == "streamed answer"
    assert parsed.input_tokens == 700 and parsed.output_tokens == 90


def test_stream_parse_counts_tool_use_blocks_per_name():
    parsed = _parse_output(_stream_stdout())
    assert parsed.refusal_category is None
    assert parsed.tool_calls == (
        ToolCall(name="Grep", count=1),
        ToolCall(name="Read", count=2),
    )


def test_stream_parse_result_only_refusal_is_unknown():
    parsed = _parse_output(_stream_stdout(result_stop_reason=True))
    assert parsed.refusal_category == "unknown"


def test_stream_parse_skips_non_json_lines():
    raw = b"warning: something\n" + _stream_stdout(category="cyber")
    assert _parse_output(raw).refusal_category == "cyber"


def test_stream_without_result_event_parses_best_effort():
    # Killed mid-run: assistant events arrived, the result never did.
    raw = _stream_stdout().splitlines()[:-1]
    parsed = _parse_output(b"\n".join(raw))
    assert parsed.tool_calls == (
        ToolCall(name="Grep", count=1),
        ToolCall(name="Read", count=2),
    )
    assert parsed.input_tokens == 0 and parsed.output_tokens == 0
    assert parsed.is_error is False


# The real spawner: a parent that starts a grandchild writing a marker after
# 2 s. Cancelling the run or hitting its timeout must kill the whole tree;
# proc.kill() alone reached only the direct child, and a cancel killed nothing.
def _tree_cmd(tmp_path: Path) -> tuple[list[str], Path]:
    marker = tmp_path / "survived"
    script = tmp_path / "parent.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c',\n"
        f"    \"import time; time.sleep(2); open({str(marker)!r}, 'w').close()\"])\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)], marker


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.asyncio
async def test_parallel_ab_cancel_kills_tree(tmp_path: Path):
    cmd, marker = _tree_cmd(tmp_path)
    task = asyncio.ensure_future(_default_spawn(cmd, 30))
    await asyncio.sleep(0.7)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(2.5)
    assert not marker.exists(), "a cancelled run left the claude tree running"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.asyncio
async def test_parallel_ab_timeout_kills_tree(tmp_path: Path):
    cmd, marker = _tree_cmd(tmp_path)
    start = time.monotonic()
    with pytest.raises(asyncio.TimeoutError):
        await _default_spawn(cmd, 1)
    assert time.monotonic() - start < 2
    await asyncio.sleep(2.5)
    assert not marker.exists(), "a timed-out run left the claude tree running"


@pytest.mark.asyncio
async def test_parallel_ab_default_spawn_returns_output(tmp_path: Path):
    result = await _default_spawn(
        [sys.executable, "-c", "import sys; print('out'); sys.exit(3)"], 30
    )
    assert result.stdout.strip() == b"out"
    assert result.returncode == 3
