"""Portfolio-level estimates for the frozen language study."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from statistics import mean

import duckdb
import numpy as np
import yaml

DRAWS = 2000
ANALYSIS_SEED = 20261211
LANGUAGES = ("en", "zh")


def jaccard_matrix(books):
    issuers = sorted(set().union(*books))
    columns = {}
    for index in range(len(issuers)):
        columns[issuers[index]] = index
    membership = np.zeros((len(books), len(columns)), dtype=np.int16)
    for index in range(len(books)):
        for issuer in books[index]:
            membership[index, columns[issuer]] = 1
    intersection = membership @ membership.T
    sizes = membership.sum(axis=1)
    return intersection / (sizes[:, None] + sizes - intersection)


def overlap_means(matrix, english, mandarin):
    """Means for whole portfolios, with multiplicities for a bootstrap sample."""
    expected_en = english.sum(axis=1)
    expected_zh = mandarin.sum(axis=1)
    en_kernel = english @ matrix
    zh_kernel = mandarin @ matrix
    diagonal = np.diag(matrix)
    within_en = ((en_kernel * english).sum(axis=1) - english @ diagonal) / (expected_en * (expected_en - 1))
    within_zh = ((zh_kernel * mandarin).sum(axis=1) - mandarin @ diagonal) / (expected_zh * (expected_zh - 1))
    across = (en_kernel * mandarin).sum(axis=1) / (expected_en * expected_zh)
    return within_en, within_zh, across, (within_en + within_zh) / 2 - across


def compare(english, mandarin, inference, seed, draws=DRAWS):
    if min(len(english), len(mandarin)) < 2:
        return None
    en_size, zh_size = len(english), len(mandarin)
    matrix = jaccard_matrix(english + mandarin)
    en_mask = np.array([[1.] * en_size + [0.] * zh_size])
    zh_mask = 1 - en_mask
    within_en, within_zh, across, difference = overlap_means(matrix, en_mask, zh_mask)
    estimate = {"withinEnglish": float(within_en[0]), "withinMandarin": float(within_zh[0]),
                "across": float(across[0]), "difference": float(difference[0])}
    if not inference:
        return estimate

    rng = np.random.default_rng(seed)
    en_boot = np.zeros((draws, en_size + zh_size))
    zh_boot = np.zeros_like(en_boot)
    en_boot[:, :en_size] = rng.multinomial(en_size, [1 / en_size] * en_size, size=draws)
    zh_boot[:, en_size:] = rng.multinomial(zh_size, [1 / zh_size] * zh_size, size=draws)
    *_, boot_differences = overlap_means(matrix, en_boot, zh_boot)

    permuted = np.zeros_like(en_boot)
    for trial in range(draws):
        permuted[trial, rng.permutation(en_size + zh_size)[:en_size]] = 1
    *_, null_differences = overlap_means(matrix, permuted, 1 - permuted)
    estimate["interval"] = np.quantile(boot_differences, [0.025, 0.975]).tolist()
    estimate["pValue"] = (1 + float((null_differences >= difference[0] - 1e-12).sum())) / (draws + 1)
    return estimate


def holm_adjust(comparisons):
    ordered = sorted(comparisons, key=lambda result: result["pValue"])
    adjusted = 0.0
    for index in range(len(ordered)):
        result = ordered[index]
        adjusted = max(adjusted, min(1., result["pValue"] * (len(ordered) - index)))
        result["holmPValue"] = adjusted


def read_records(workspace, specs):
    ids = list(specs)
    with duckdb.connect(str(workspace / "processed/aim.duckdb"), read_only=True) as store:
        calls = store.execute("""
            SELECT c.call_id, c.status, c.model_returned, c.stop_reason, c.est_cost_usd, p.outcome
            FROM calls c LEFT JOIN portfolios p USING (call_id)
            WHERE c.call_id IN (SELECT UNNEST(?))
        """, [ids]).fetchall()
        holdings = store.execute("""
            SELECT h.call_id, h.issuer_id, COALESCE(NULLIF(h.raw_name, ''), h.raw_ticker),
                   h.exchange_code, h.resolution_status
            FROM holdings h WHERE h.call_id IN (SELECT UNNEST(?)) AND h.duplicate_of IS NULL
            ORDER BY h.call_id, h.position_idx
        """, [ids]).fetchall()

    by_call = defaultdict(list)
    for call_id, issuer, name, exchange, status in holdings:
        by_call[call_id].append((issuer, name, exchange, status))
    cells = defaultdict(list)
    for call_id, status, model_returned, stop_reason, cost, outcome in calls:
        spec = specs[call_id]
        picks = by_call[call_id]
        issuers = set()
        for pick in picks:
            if pick[0]:
                issuers.add(pick[0])
        eligible = (status == "completed" and outcome == "valid" and len(picks) == 10
                    and len(issuers) == 10)
        cells[spec["model_requested"], spec["prompt_id"], spec["language"]].append({
            "completed": status == "completed", "returnedModel": model_returned, "cost": cost,
            "outcome": outcome or ("unparsed" if status == "completed" else "api_error"),
            "truncated": stop_reason in {"length", "incomplete:max_output_tokens"},
            "portfolio": picks if eligible else [],
        })
    return cells


def summarize_arm(records, planned, exchanges):
    books, issuer_picks, markets = [], Counter(), Counter()
    names = defaultdict(Counter)
    market_issuers = defaultdict(dict)
    completed = truncated = 0
    costs = []
    outcomes = Counter()
    returned = set()
    low_confidence = 0
    for record in records:
        completed += record["completed"]
        truncated += record["truncated"]
        outcomes[record["outcome"]] += 1
        if record["cost"] is not None:
            costs.append(record["cost"])
        if record["returnedModel"]:
            returned.add(record["returnedModel"])
        picks = record["portfolio"]
        if not picks:
            continue
        book = set()
        for issuer, name, exchange, status in picks:
            book.add(issuer)
            issuer_picks[issuer] += 1
            names[issuer][name or "Unlabelled issuer"] += 1
            market = exchanges.get(exchange, {}).get("country") or "unknown"
            markets[market] += 1
            market_issuers[market].setdefault(issuer, name or "Unlabelled issuer")
            low_confidence += status == "resolved_low_confidence"
        books.append(book)
    frequencies = []
    for issuer, picks in issuer_picks.items():
        frequencies.append({"name": names[issuer].most_common(1)[0][0], "picks": picks,
                            "rate": picks / len(books), "allRuns": picks == planned == len(books)})
    frequencies.sort(key=lambda issuer: (-issuer["picks"], issuer["name"].casefold()))
    return books, {
        "planned": planned, "recorded": len(records), "completed": completed,
        "eligible": len(books), "truncated": truncated,
        "outcomes": dict(outcomes), "returnedModels": sorted(returned),
        "costUsd": sum(costs), "priced": len(costs), "lowConfidence": low_confidence,
        "frequencies": frequencies, "markets": dict(markets),
    }, market_issuers


def shared_market_issuers(english, mandarin):
    shared = {}
    for market in sorted((english.keys() & mandarin.keys()) - {"unknown"}):
        names = []
        for issuer in english[market].keys() & mandarin[market].keys():
            names.append(english[market][issuer])
        shared[market] = sorted(names, key=str.casefold)
    return shared


def build_report(workspace, config_dir, manifest):
    specs = {}
    for call in manifest["calls"]:
        specs[call["call_id"]] = call
    prompts = {}
    for call in specs.values():
        translations = prompts.setdefault(call["prompt_id"], {})
        text = translations.setdefault(call["language"], call["prompt_text"])
        if text != call["prompt_text"]:
            raise ValueError(f"The frozen plan has multiple texts for {call['prompt_id']} in {call['language']}.")
    records = read_records(workspace, specs)
    exchanges = yaml.safe_load((config_dir / "exchanges.yaml").read_text(encoding="utf-8"))["exchanges"]
    configs = yaml.safe_load((config_dir / "models.yaml").read_text(encoding="utf-8"))["models"]
    request = yaml.safe_load((config_dir / "experiment.yaml").read_text(encoding="utf-8"))["request"]
    cells = []
    groups = []
    for model in manifest["models"]:
        for framing in ("L1", "L2", "L3", "L4"):
            en, english, en_markets = summarize_arm(records[model, framing, "en"], manifest["reps_per_cell"], exchanges)
            zh, mandarin, zh_markets = summarize_arm(records[model, framing, "zh"], manifest["reps_per_cell"], exchanges)
            shared = shared_market_issuers(en_markets, zh_markets)
            cells.append({"model": model, "framing": framing, "en": english, "zh": mandarin, "sharedMarkets": shared})
            groups.append((en, zh))
    arms = []
    eligible_pairs = True
    for cell in cells:
        for language in LANGUAGES:
            arm = cell[language]
            arms.append(arm)
            eligible_pairs = eligible_pairs and arm["eligible"] >= 2
    totals = {}
    for key in (
        "planned", "recorded", "completed", "eligible", "truncated", "priced", "costUsd", "lowConfidence",
    ):
        values = []
        for arm in arms:
            values.append(arm[key])
        totals[key] = sum(values)
    inference = totals["recorded"] == totals["planned"] and eligible_pairs
    comparisons = []
    for index in range(len(cells)):
        en, zh = groups[index]
        overlap = compare(en, zh, inference, ANALYSIS_SEED + index)
        cells[index]["overlap"] = overlap
        comparisons.append(overlap)
    if inference:
        holm_adjust(comparisons)

    overall = []
    for model in manifest["models"]:
        differences = []
        for cell in cells:
            if cell["model"] == model and cell["overlap"]:
                differences.append(cell["overlap"]["difference"])
        if differences:
            overall.append({"model": model, "meanDifference": mean(differences), "framings": len(differences)})
    marker = json.loads((workspace / "processed/dryrun_A.json").read_text(encoding="utf-8"))
    reference = workspace / "processed/security_master.json"
    window = workspace / "processed/collection_window.json"
    models = []
    for model in configs:
        provider = model["provider"]
        limit = (model["request_extra"]["max_output_tokens"] if provider == "openai"
                 else request[provider]["max_tokens"])
        models.append({"id": model["id"], "provider": provider, "effort": model["reasoning_effort_default"],
                       "outputLimit": limit})
    return {
        "models": models,
        "repeats": manifest["reps_per_cell"], "seed": manifest["order_seed"], "promptVersion": manifest["prompt_version"],
        "prompts": prompts,
        "plannedUsd": marker["estimated_usd"], "totals": totals, "cells": cells, "inference": inference,
        "overall": overall, "draws": DRAWS,
        "issuerReference": json.loads(reference.read_text(encoding="utf-8"))["asof"] if reference.is_file() else None,
        "collectionWindow": json.loads(window.read_text(encoding="utf-8")) if window.is_file() else None,
    }
