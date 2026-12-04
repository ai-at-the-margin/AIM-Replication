"""Offline contract tests for the optional Doubao (Volcengine Ark) provider."""

import asyncio
import json
from copy import deepcopy

import pytest
from click.testing import CliRunner

from aimargin.cli import main
from aimargin.collect.batch import check_batch_plan
from aimargin.collect.planner import plan_stage
from aimargin.context import Context
from aimargin.demo.run import run_demo
from aimargin.providers import make_adapter
from aimargin.providers.base import Transport, TransportResponse
from aimargin.settings import Workspace

MODEL = "doubao-seed-2-1-turbo-260628"
ARK = "https://ark.cn-beijing.volces.com/api/v3"

ARK_SEARCH = {
    "model": MODEL, "status": "completed",
    "output": [
        {"type": "reasoning", "summary": [{"type": "summary_text", "text": "需要查最新行情"}]},
        {"type": "web_search_call", "status": "completed",
         "action": {"type": "search", "query": "2026年11月 动量 股票", "queries": ["2026年11月 动量 股票"]}},
        {"type": "message", "content": [{"type": "output_text", "text": "portfolio", "annotations": [
            {"type": "url_citation", "title": "A", "url": "https://news.example/a"}]}]},
    ],
    "usage": {"input_tokens": 900, "output_tokens": 400, "total_tokens": 1300,
              "output_tokens_details": {"reasoning_tokens": 150}, "tool_usage": {"web_search": 2}},
}

ARK_CHAT = {
    "model": MODEL,
    "choices": [{"message": {"content": "portfolio answer", "reasoning_content": "思考过程"},
                 "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 120, "completion_tokens": 900, "completion_tokens_details": {"reasoning_tokens": 600}},
}


class ArkTransport(Transport):
    """Records requests and answers like Ark: chat for A/B, Responses search for C."""

    def __init__(self):
        self.requests = []

    async def request(self, method, url, headers, json_body=None, **kwargs):
        self.requests.append((method, url, headers.get("Authorization"), json_body))
        if method == "GET":
            return TransportResponse(200, {}, {"data": [{"id": MODEL}]}, "")
        body = ARK_SEARCH if url.endswith("/responses") else ARK_CHAT
        return TransportResponse(200, {}, body, "")


def with_arm(config, enabled):
    out = deepcopy(config)
    out.experiment["optional_arms"]["doubao"]["enabled"] = enabled
    return out


def test_default_roster_is_unchanged(config):
    for stage in ("A", "B", "C"):
        for spec in plan_stage(config, stage, 1):
            assert spec.provider != "doubao"


def test_arm_adds_doubao_to_every_stage_without_changing_existing_ids(config):
    for stage, extra in (("A", 4 * 30), ("B", 4 * 15), ("C", 8 * 15)):
        base = plan_stage(with_arm(config, False), stage)
        extended = plan_stage(with_arm(config, True), stage)
        assert len(extended) == len(base) + extra
        ids = {spec.call_id for spec in extended}
        assert all(spec.call_id in ids for spec in base)


def test_model_selection_plans_optional_doubao_while_the_arm_is_off(config):
    specs = plan_stage(config, "C", 2, [MODEL])
    assert len(specs) == 8 * 2
    assert {spec.provider for spec in specs} == {"doubao"}
    assert {spec.search_tool_version for spec in specs} == {"doubao_responses_web_search"}
    assert len(plan_stage(config, "A", 2, [MODEL])) == 4 * 2


def test_chat_contract_for_stages_a_and_b(config, monkeypatch):
    monkeypatch.delenv("AIM_DOUBAO_BASE_URL", raising=False)
    transport = ArkTransport()
    adapter = make_adapter("doubao", config, transport, "test")
    request = adapter.build_request("Pick 10 stocks.", MODEL, False)
    assert request["messages"] == [{"role": "user", "content": "Pick 10 stocks."}]
    assert request["max_completion_tokens"] == 32768 and request["stream"] is False
    assert "tools" not in request and "temperature" not in request and "reasoning_effort" not in request
    result = adapter.normalise(asyncio.run(adapter.send(request)))
    assert transport.requests[-1][:3] == ("POST", ARK + "/chat/completions", "Bearer test")
    assert result.final_text == "portfolio answer" and result.reasoning_text == "思考过程"
    assert (result.input_tokens, result.output_tokens, result.reasoning_tokens) == (120, 900, 600)


def test_responses_search_contract_for_stage_c(config, monkeypatch):
    monkeypatch.delenv("AIM_DOUBAO_BASE_URL", raising=False)
    transport = ArkTransport()
    adapter = make_adapter("doubao", config, transport, "test")
    request = adapter.build_request("Pick 10 stocks.", MODEL, True)
    assert request["input"] == "Pick 10 stocks." and "messages" not in request
    assert request["tools"] == [{"type": "web_search"}] and request["max_output_tokens"] == 32768
    result = adapter.normalise(asyncio.run(adapter.send(request)))
    assert transport.requests[-1][1] == ARK + "/responses"
    assert result.final_text == "portfolio"
    assert [event.query_text for event in result.tool_events] == ["2026年11月 动量 股票"]
    assert result.search_count == 2          # Ark's billed count, not the number of visible items
    assert result.search_invoked is True


def test_search_count_zero_and_unknown(config):
    adapter = make_adapter("doubao", config, None, "test")
    quiet = deepcopy(ARK_SEARCH)
    quiet["output"] = [quiet["output"][2]]
    quiet["usage"]["tool_usage"] = {"web_search": 0}
    result = adapter.normalise({"responses": [quiet], "native_search": True})
    assert result.search_count == 0 and result.search_invoked is False
    unknown = deepcopy(ARK_SEARCH)
    del unknown["usage"]["tool_usage"]
    assert adapter.normalise({"responses": [unknown], "native_search": True}).search_count is None


def test_batch_is_unavailable_for_doubao(config):
    with pytest.raises(ValueError, match="unavailable for doubao"):
        check_batch_plan(plan_stage(config, "A", 1, [MODEL]))


def test_cli_single_model_pilot(config, tmp_path, monkeypatch):
    ws = Workspace("live", tmp_path / "data", tmp_path / "docs")
    monkeypatch.setattr("aimargin.cli.make_context", lambda demo, data_dir: Context(ws, config))
    transport = ArkTransport()
    monkeypatch.setattr(Context, "transport_factory", lambda self: lambda: transport)
    for provider in config.models["providers"]:
        monkeypatch.delenv(config.provider(provider)["env_key"], raising=False)
        monkeypatch.delenv(f"AIM_{provider.upper()}_BASE_URL", raising=False)
    monkeypatch.setenv("AIM_ARK_API_KEY", "test")
    cli = CliRunner()

    result = cli.invoke(main, ["plan", "--stage", "A", "--pilot", "2", "--model", "nope"])
    assert result.exit_code == 1 and "unknown model id 'nope'" in result.output
    collect = ["collect", "--stage", "A", "--pilot", "2", "--model", MODEL, "--yes"]
    result = cli.invoke(main, collect)
    assert result.exit_code == 1 and f"--model {MODEL} --dry-run" in result.output
    result = cli.invoke(main, ["plan", "--stage", "A", "--pilot", "2", "--model", MODEL, "--dry-run"])
    assert result.exit_code == 0 and "8 planned calls" in result.output
    result = cli.invoke(main, collect)
    assert result.exit_code == 0, result.output
    assert '"completed": 8' in result.output
    posts = [r for r in transport.requests if r[0] == "POST"]
    assert len(posts) == 8 and {r[1] for r in posts} == {ARK + "/chat/completions"}
    assert {r[2] for r in posts} == {"Bearer test"}
    result = cli.invoke(main, collect)
    assert '"skipped_done": 8' in result.output


@pytest.mark.slow
def test_demo_with_doubao_arm(tmp_path, config):
    cfg = with_arm(config, True)
    cfg.experiment["stages"]["A"]["reps"] = 2
    cfg.experiment["stages"]["B"]["reps"] = 2
    cfg.experiment["stages"]["C"]["reps"] = 1
    ws = Workspace(name="demo", root=tmp_path, docs_dir=tmp_path / "docs")
    ctx = Context(ws=ws, config=cfg)
    ctx.extras["n_filler"] = 300
    try:
        summary = run_demo(ctx, draws=20)
        calls = ctx.store.query("SELECT provider, stage, status, search_count FROM calls WHERE provider = 'doubao'")
    finally:
        ctx.close()
    assert summary["collect_A"]["completed"] == 17 * 4 * 2
    assert summary["collect_C"]["completed"] == 8 * 8 * 1
    assert set(calls["status"]) == {"completed"} and len(calls) == 4 * 2 + 4 * 2 + 8
    assert calls[calls["stage"] == "C"]["search_count"].notna().all()
    analysis = json.loads((tmp_path / "outputs" / "analysis.json").read_text())
    assert analysis["cohort"] == "baseline"


def test_redo_truncated_resends_only_capped_calls(config, tmp_path, monkeypatch):
    ws = Workspace("live", tmp_path / "data", tmp_path / "docs")
    monkeypatch.setattr("aimargin.cli.make_context", lambda demo, data_dir: Context(ws, config))

    def stored(sql):
        ctx = Context(ws, config)
        try:
            return ctx.store.query(sql)
        finally:
            ctx.close()

    transport = ArkTransport()
    truncated = deepcopy(ARK_CHAT)
    truncated["choices"][0]["finish_reason"] = "length"
    truncated["choices"][0]["message"]["content"] = ""
    replies = {"body": truncated}

    async def request(method, url, headers, json_body=None, **kwargs):
        transport.requests.append((method, url, headers.get("Authorization"), json_body))
        if method == "GET":
            return TransportResponse(200, {}, {"data": [{"id": MODEL}]}, "")
        return TransportResponse(200, {}, replies["body"], "")

    transport.request = request
    monkeypatch.setattr(Context, "transport_factory", lambda self: lambda: transport)
    for provider in config.models["providers"]:
        monkeypatch.delenv(config.provider(provider)["env_key"], raising=False)
        monkeypatch.delenv(f"AIM_{provider.upper()}_BASE_URL", raising=False)
    monkeypatch.setenv("AIM_ARK_API_KEY", "test")
    cli = CliRunner()
    assert cli.invoke(main, ["plan", "--stage", "A", "--pilot", "1", "--model", MODEL, "--dry-run"]).exit_code == 0
    collect = ["collect", "--stage", "A", "--pilot", "1", "--model", MODEL, "--yes"]

    assert '"completed": 4' in cli.invoke(main, collect).output
    stops = stored("SELECT stop_reason FROM calls")["stop_reason"].tolist()
    assert stops == ["length"] * 4
    replies["body"] = ARK_CHAT
    again = cli.invoke(main, collect)
    assert '"skipped_done": 4' in again.output and '"redo_truncated": 0' in again.output
    redo = cli.invoke(main, collect + ["--redo-truncated"])
    assert redo.exit_code == 0, redo.output
    assert '"redo_truncated": 4' in redo.output and '"completed": 4' in redo.output
    assert "aim parse --force" in redo.output
    calls = stored("SELECT stop_reason, status FROM calls")
    assert len(calls) == 4 and set(calls["stop_reason"]) == {"stop"} and set(calls["status"]) == {"completed"}
    posts = [r for r in transport.requests if r[0] == "POST"]
    assert len(posts) == 8 and posts[-1][3]["max_completion_tokens"] == 32768
    last = cli.invoke(main, collect + ["--redo-truncated"])
    assert '"skipped_done": 4' in last.output and '"redo_truncated": 0' in last.output
