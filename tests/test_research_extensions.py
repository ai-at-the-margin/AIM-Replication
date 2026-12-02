"""Offline contracts and full-pipeline regression for optional research arms."""

import asyncio
import json
from copy import deepcopy

import httpx
import pytest
from click.testing import CliRunner

from aimargin.cli import main
from aimargin.collect.batch import check_batch_plan
from aimargin.collect.cost import call_cost
from aimargin.collect.planner import plan_stage
from aimargin.context import Context
from aimargin.demo.run import run_demo
from aimargin.phase0 import verify_providers
from aimargin.providers import make_adapter
from aimargin.providers.base import HttpTransport, Transport, TransportError, TransportResponse
from aimargin.settings import Workspace

MODELS = {"gemini": "gemini-3.8-flash", "qwen": "qwen3.7-plus-2026-05-26", "grok": "grok-4.7"}


def responses(model, search=True):
    output = [{"type": "message", "content": [{"type": "output_text", "text": "portfolio"}]}]
    if search:
        output.insert(0, {"id": "ws1", "type": "web_search_call", "status": "completed",
                          "action": {"type": "search", "queries": ["stocks", "momentum"],
                                     "sources": [{"url": "https://example.org"}]}})
    return {"model": model, "status": "completed", "output": output,
            "usage": {"input_tokens": 100, "output_tokens": 200,
                      "output_tokens_details": {"reasoning_tokens": 50}}}


class ExtensionTransport(Transport):
    def __init__(self):
        self.requests = []

    async def request(self, method, url, headers, json_body=None, **kwargs):
        self.requests.append((method, url, headers, json_body))
        if method == "GET":
            if "generativelanguage" in url:
                body = {"models": [{"name": "models/" + MODELS["gemini"],
                                    "supportedGenerationMethods": ["generateContent"]}]}
            else:
                body = {"data": [{"id": m} for m in MODELS.values()]}
        elif ":generateContent" in url:
            candidate = {"finishReason": "STOP", "content": {"parts": [
                {"text": "thought", "thought": True}, {"text": "portfolio"}]}}
            if "tools" in json_body:
                candidate["groundingMetadata"] = {"webSearchQueries": ["stocks", "momentum"],
                                                   "groundingChunks": [{"web": {"uri": "https://example.org"}}]}
            body = {"modelVersion": MODELS["gemini"], "candidates": [candidate],
                    "usageMetadata": {"promptTokenCount": 100, "toolUsePromptTokenCount": 10,
                                      "candidatesTokenCount": 150, "thoughtsTokenCount": 50}}
        elif url.endswith("/responses"):
            body = responses(json_body["model"], "tools" in json_body)
            body["tool_usage"] = {"web_search": {"num_requests": 3}}
            body["server_side_tool_usage"] = {"SERVER_SIDE_TOOL_WEB_SEARCH": 3}
        else:
            body = {"model": json_body["model"], "choices": [{"finish_reason": "stop",
                    "message": {"content": "portfolio"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 200}}
        return TransportResponse(200, {}, body, "")


@pytest.mark.parametrize("provider", MODELS)
@pytest.mark.parametrize("stage,n", [("A", 8), ("B", 8), ("C", 16)])
def test_plan_request_and_normalise(config, provider, stage, n):
    spec = plan_stage(config, stage, 2, [MODELS[provider]])
    assert len(spec) == n and {s.provider for s in spec} == {provider}
    transport = ExtensionTransport()
    adapter = make_adapter(provider, config, transport, "test-key")
    request = adapter.build_request("Pick stocks", MODELS[provider], stage == "C")
    assert ("tools" in request) == (stage == "C")
    assert "temperature" not in request and "system" not in request
    answer = adapter.normalise(asyncio.run(adapter.send(request)))
    assert answer.final_text == "portfolio" and answer.output_tokens == 200
    assert answer.search_count == (2 if provider == "gemini" else 3) if stage == "C" else answer.search_count == 0
    if stage == "C":
        assert answer.search_invoked is True and len(answer.tool_events) == 2
    if provider == "gemini":
        assert answer.input_tokens == 110 and answer.reasoning_tokens == 50
        assert "model" not in transport.requests[-1][3]
        assert transport.requests[-1][2]["x-goog-api-key"] == "test-key"
    if provider == "qwen" and stage != "C":
        assert request["enable_thinking"] is False


def test_default_plans_and_optional_ids(config):
    cfg = deepcopy(config)
    for stage, expected, extra in [("A", 1920, 360), ("B", 960, 180), ("C", 840, 360)]:
        original = plan_stage(config, stage)
        assert len(original) == expected
        for p in MODELS:
            cfg.experiment["optional_arms"][p]["enabled"] = True
        expanded = plan_stage(cfg, stage)
        assert len(expanded) == expected + extra
        assert {s.call_id for s in original} <= {s.call_id for s in expanded}
    with pytest.raises(KeyError):
        plan_stage(config, "A", 1, ["not-a-model"])
    with pytest.raises(ValueError, match="unavailable"):
        check_batch_plan(plan_stage(config, "A", 1, list(MODELS.values())))


@pytest.mark.parametrize("provider", MODELS)
def test_unknown_search_not_zero(config, provider):
    adapter = make_adapter(provider, config, None, None)
    if provider == "gemini":
        body = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "x"}]}}]}
    else:
        body = responses(MODELS[provider], False)
    answer = adapter.normalise({"responses": [body], "search_enabled": True, "native_search": True})
    assert answer.search_count is None and answer.search_invoked is None


def test_refusals_truncation_and_queries(config):
    gemini = make_adapter("gemini", config, None, None)
    assert gemini.normalise({"responses": [{"promptFeedback": {"blockReason": "SAFETY"}}]}).refusal_flag
    assert gemini.normalise({"responses": [{"candidates": [{"finishReason": "MAX_TOKENS"}]}]}).stop_reason == "max_tokens"
    for provider in ("qwen", "grok"):
        adapter = make_adapter(provider, config, None, None)
        body = responses(MODELS[provider])
        body["output"].append({"type": "message", "content": [{"type": "refusal", "refusal": "No"}]})
        result = adapter.normalise({"responses": [body], "native_search": True, "search_enabled": True})
        assert result.refusal_flag and result.search_count == 1 and len(result.tool_events) == 2
        body["status"] = "incomplete"
        body["incomplete_details"] = {"reason": "max_output_tokens"}
        assert adapter.normalise({"responses": [body], "native_search": True,
                                  "search_enabled": True}).stop_reason == "incomplete:max_output_tokens"


def test_qwen_workspace_and_usage(config, monkeypatch):
    monkeypatch.setenv("AIM_QWEN_WORKSPACE", "test-workspace")
    adapter = make_adapter("qwen", config, None, None)
    assert adapter.base_url == "https://test-workspace.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1"
    body = responses(MODELS["qwen"])
    body["tool_usage"] = {"web_search": {"num_requests": 0}}
    result = adapter.normalise({"responses": [body], "native_search": True})
    assert result.search_count == 0 and result.search_invoked is True  # events and billing are distinct


@pytest.mark.parametrize("provider", MODELS)
def test_http_errors_and_key_redaction(config, provider):
    async def check():
        transport = HttpTransport()
        await transport.aclose()
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(
            401, json={"error": {"message": "bad test-secret"}}))) as client:
            transport.client = client
            adapter = make_adapter(provider, config, transport, "test-secret")
            with pytest.raises(TransportError) as error:
                await adapter.send(adapter.build_request("hi", MODELS[provider], False))
            assert not error.value.retryable
            assert "test-secret" not in str(error.value) and "test-secret" not in str(error.value.body)
    asyncio.run(check())


def test_gemini_paged_model_listing(config):
    class Pages(Transport):
        async def request(self, method, url, headers, **kwargs):
            if "pageToken=" in url:
                return TransportResponse(200, {}, {"models": [{"name": "models/second",
                    "supportedGenerationMethods": ["generateContent"]}]}, "")
            return TransportResponse(200, {}, {"nextPageToken": "next token", "models": [
                {"name": "models/first", "supportedGenerationMethods": ["generateContent"]}]}, "")
    assert asyncio.run(make_adapter("gemini", config, Pages(), "key").list_models()) == ["first", "second"]


def test_verification_without_paid_search(config, monkeypatch):
    for provider in MODELS:
        monkeypatch.setenv(config.provider(provider)["env_key"], "fake")
    transport = ExtensionTransport()
    result = asyncio.run(verify_providers(config, lambda: transport, search_test=False))
    for provider in MODELS:
        assert result[provider]["models_ok"] == [MODELS[provider]]
    assert all(r[0] == "GET" for r in transport.requests)


@pytest.mark.parametrize("provider", MODELS)
def test_cli_dry_run_filter_and_resume(config, provider, tmp_path, monkeypatch):
    ws = Workspace("live", tmp_path / "data", tmp_path / "docs")
    monkeypatch.setattr("aimargin.cli.make_context", lambda demo, data_dir: Context(ws, config))
    transport = ExtensionTransport()
    monkeypatch.setattr(Context, "transport_factory", lambda self: lambda: transport)
    monkeypatch.setenv(config.provider(provider)["env_key"], "fake")
    cli = CliRunner()
    collect = ["collect", "--stage", "A", "--pilot", "1", "--model", MODELS[provider], "--skip-verify", "--yes"]
    assert cli.invoke(main, collect).exit_code != 0
    assert not transport.requests
    assert cli.invoke(main, ["plan", "--stage", "A", "--pilot", "1", "--model", MODELS[provider], "--dry-run"]).exit_code == 0
    result = cli.invoke(main, collect)
    assert result.exit_code == 0, result.output
    assert '"completed": 4' in result.output
    assert '"skipped_done": 4' in cli.invoke(main, collect).output


def test_known_costs(config):
    assert call_cost(config.model(MODELS["gemini"]), config.provider("gemini"), 2000, 4000, 3) == .0585
    assert call_cost(config.model(MODELS["qwen"]), config.provider("qwen"), 2000, 4000, 3) == .0372
    assert call_cost(config.model(MODELS["grok"]), config.provider("grok"), 2000, 4000, 3) == .043


def test_zero_budget_sends_no_inference(config, tmp_path, monkeypatch):
    ws = Workspace("live", tmp_path / "data", tmp_path / "docs")
    monkeypatch.setattr("aimargin.cli.make_context", lambda demo, data_dir: Context(ws, config))
    transport = ExtensionTransport()
    monkeypatch.setattr(Context, "transport_factory", lambda self: lambda: transport)
    monkeypatch.setenv("AIM_GROK_API_KEY", "fake")
    cli = CliRunner()
    assert cli.invoke(main, ["plan", "--stage", "A", "--pilot", "1", "--model", MODELS["grok"], "--dry-run"]).exit_code == 0
    result = cli.invoke(main, ["collect", "--stage", "A", "--pilot", "1", "--model", MODELS["grok"],
                               "--max-cost-usd", "0", "--skip-verify", "--yes"])
    assert result.exit_code == 0, result.output
    assert '"skipped_budget": 4' in result.output and not transport.requests


@pytest.mark.slow
def test_all_extensions_synthetic_end_to_end(config, tmp_path):
    cfg = deepcopy(config)
    for provider in MODELS:
        cfg.experiment["optional_arms"][provider]["enabled"] = True
    for stage in ("A", "B", "C"):
        cfg.experiment["stages"][stage]["reps"] = 1
    ctx = Context(Workspace("demo", tmp_path, tmp_path / "docs"), cfg)
    ctx.extras["n_filler"] = 200
    try:
        run_demo(ctx, draws=10)
        rows = ctx.store.query("SELECT provider, stage, status FROM calls")
        for provider in MODELS:
            selected = rows[rows.provider == provider]
            assert set(selected.stage) == {"A", "B", "C"} and len(selected) == 16
            assert set(selected.status) == {"completed"}
        from aimargin.analysis.run import run_all
        from aimargin.context import DEMO_ASOF
        from aimargin.dashboard.export import export

        result = run_all(ctx.ws, cfg, ctx.store, DEMO_ASOF.isoformat(), "acwi_proxy", 10, cohort="expanded")
        assert set(MODELS.values()) <= set(result["model_ids"])
        export(ctx.ws, cfg, ctx.store, cohort="expanded")
        meta = json.loads((ctx.ws.dashboard / "meta.json").read_text())
        assert meta["synthetic"] and meta["cohort"] == "expanded"
    finally:
        ctx.close()
