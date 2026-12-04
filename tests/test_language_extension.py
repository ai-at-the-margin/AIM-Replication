"""Language experiment isolation, denominators and sampling-variability controls."""

import asyncio
import json
from types import SimpleNamespace

import pandas as pd
import pytest
from click.testing import CliRunner

from aimargin.analysis.data import load
from aimargin.analysis.language import language_analysis
from aimargin.cli import main
from aimargin.collect.planner import plan_stage
from aimargin.collect.runner import Runner
from aimargin.context import Context
from aimargin.language_experiment import language_config, prepare_language
from aimargin.pipeline import parse_calls, resolve_holdings
from aimargin.prompts import build_prompt, prompt_version
from aimargin.settings import Workspace, load_config


def test_frozen_design_preserves_baseline_and_randomizes_order(config, tmp_path):
    before = [s.as_dict() for s in plan_stage(config, "A", pilot=2)]
    folder = tmp_path / "config"
    manifest = prepare_language(config, ("gpt-6.1-sol",), 2, 42, folder)
    cfg = load_config(folder)
    specs = plan_stage(cfg, "A")
    assert len(specs) == manifest["planned_calls"] == 16
    assert len({s.call_id for s in specs}) == 16
    assert {s.language for s in specs} == {"en", "zh"}
    assert all(not s.search_enabled and s.stage == "A" for s in specs)
    assert {s.model_requested for s in specs} == {"gpt-6.1-sol"}
    assert [s.as_dict() for s in specs] == manifest["calls"]
    assert prompt_version(cfg) == prompt_version(config)
    assert [s.as_dict() for s in plan_stage(config, "A", pilot=2)] == before
    other = language_config(config, ("gpt-6.1-sol",), 2, 43)
    reordered = plan_stage(other, "A")
    assert {s.call_id for s in reordered} == {s.call_id for s in specs}
    assert [s.call_id for s in reordered] != [s.call_id for s in specs]
    assert cfg.experiment["collection"]["concurrency"] == {"openai": 1}
    with pytest.raises(ValueError, match="not empty"):
        prepare_language(config, ("gpt-6.1-sol",), 2, 42, folder)
    with pytest.raises(ValueError):
        language_config(config, ("gpt-6.1-sol",), 1, 42)
    with pytest.raises(KeyError):
        language_config(config, ("not-a-model",), 2, 42)


def test_bilingual_prompts_keep_currency_and_json_keys(config):
    assert "$100,000" in build_prompt(config, "L2", "en").text
    assert "10万美元" in build_prompt(config, "L2", "zh").text
    for lang in ("en", "zh"):
        for prompt in ("L1", "L2", "L3", "L4"):
            text = build_prompt(config, prompt, lang).text
            for key in ('"portfolio"', '"ticker"', '"exchange"', '"company"', '"weight_pct"'):
                assert key in text


def example_data():
    calls = []
    holdings = []
    # Each language is internally stable; each framing has a different universe.
    for prompt, en, zh in (("L1", "A", "B"), ("L2", "C", "C")):
        for lang, issuer in (("en", en), ("zh", zh)):
            for rep in range(2):
                call = f"{prompt}-{lang}-{rep}"
                calls.append(dict(call_id=call, stage="A", model_requested="m", prompt_id=prompt,
                                  language=lang, status="completed", outcome="valid"))
                holdings.append(dict(call_id=call, issuer_id=issuer, is_china_a_share=lang == "zh",
                                     is_hk_listed=False, is_us_listed=lang == "en"))
    return SimpleNamespace(calls=pd.DataFrame(calls), holdings=pd.DataFrame(holdings),
                           pexp=pd.DataFrame(columns=["call_id"]))


def test_framing_specific_overlap_and_repeat_baseline():
    data = example_data()
    result = language_analysis(data)
    first, second = result["by_prompt"][:2]
    assert first["jaccard_en_zh"] == 0
    assert first["jaccard_within_en"] == first["jaccard_within_zh"] == 1
    assert first["language_separation"] == 1
    assert first["pairs_en_zh"] == 4
    assert second["jaccard_en_zh"] == 1
    assert second["language_separation"] == 0
    assert first["delta_zh_minus_en_china_a"] == 1
    assert first["en_value"] is None
    assert result["available"]


def test_failures_missing_language_and_unresolved_are_not_zero():
    data = example_data()
    planned = data.calls.to_dict("records")
    planned.append(dict(call_id="missing", model_requested="m", language="zh", prompt_id="L1"))
    data.calls.loc[data.calls.call_id == "L1-zh-0", ["status", "outcome"]] = ["error", "api_error"]
    data.holdings.loc[data.holdings.call_id == "L1-zh-1", "issuer_id"] = None
    first = language_analysis(data, planned)["by_prompt"][0]
    assert first["zh_planned"] == 3
    assert first["zh_recorded"] == 2
    assert first["zh_not_recorded"] == 1
    assert first["zh_valid_rate_recorded"] == 0.5
    assert first["zh_valid_rate_planned"] == pytest.approx(1 / 3)
    assert first["zh_outcomes"]["api_error"] == 1
    assert first["zh_overlap_excluded"] == 1
    assert first["jaccard_en_zh"] is None
    assert first["language_separation"] is None
    data.calls = data.calls[data.calls.language == "en"]
    first = language_analysis(data, planned)["by_prompt"][0]
    assert first["zh_china_a"] is None
    assert first["zh_not_recorded"] == 3


def test_cli_prepare_and_empty_report_no_network(tmp_path, config, monkeypatch):
    ctx = Context(Workspace("live", tmp_path / "data", tmp_path / "docs"), config)
    monkeypatch.setattr("aimargin.cli.make_context", lambda *args: ctx)
    runner = CliRunner()
    folder = tmp_path / "frozen"
    response = runner.invoke(main, ["language", "prepare", "--model", "gpt-6.1-sol",
                                    "--output-dir", str(folder)])
    assert response.exit_code == 0, response.output
    assert "16 offline Stage A calls" in response.output
    ctx.config = load_config(folder)
    response = runner.invoke(main, ["language", "report"])
    assert response.exit_code == 0, response.output
    result = json.loads((ctx.ws.outputs / "language" / "language_report.json").read_text())
    assert not result["available"]
    assert result["by_prompt"][0]["en_not_recorded"] == 2
    assert result["by_prompt"][0]["en_valid_rate_recorded"] is None


def test_language_collection_parse_resolve_report(tmp_path, config, monkeypatch):
    cfg = language_config(config, ("gpt-6.1-sol",), 2, 42)
    ctx = Context(Workspace("demo", tmp_path / "data", tmp_path / "docs"), cfg)
    ctx.extras["n_filler"] = 100
    specs = plan_stage(cfg, "A")
    try:
        collector = Runner(ctx.ws, cfg, ctx.store, ctx.transport_factory(), "language-test", None,
                           require_keys=False, unthrottled=True)
        summary = asyncio.run(collector.run(specs))
        assert summary.completed == 16
        parse_calls(ctx.store)
        resolve_holdings(ctx.ws, ctx.store, ctx.source().security_master(ctx.default_asof()))
        data = load(ctx.store, cfg, None, cohort="expanded")
        result = language_analysis(data, [s.as_dict() for s in specs])
        assert len(result["by_prompt"]) == 4
        assert sum(r["en_recorded"] + r["zh_recorded"] for r in result["by_prompt"]) == 16
        # Exercise the same CSV/JSON export command used after a real collection.
        monkeypatch.setattr("aimargin.cli.make_context", lambda *args: ctx)
        response = CliRunner().invoke(main, ["language", "report"])
        assert response.exit_code == 0, response.output
        saved = json.loads((ctx.ws.outputs / "language" / "language_report.json").read_text())
        assert saved["synthetic"] is True
        assert (ctx.ws.outputs / "language" / "language_by_prompt.csv").exists()
    finally:
        ctx.close()
