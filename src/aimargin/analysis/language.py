"""English vs Mandarin (BUILD_BRIEF §8.7, optional arm)."""

from __future__ import annotations

from itertools import combinations, product
from typing import Any

import numpy as np
import pandas as pd

from .data import FACTOR_COLS, FREEFORM, AnalysisData
from .overlap import jaccard


def _mean(values) -> float | None:
    finite = []
    for value in values:
        if pd.notna(value) and np.isfinite(float(value)):
            finite.append(float(value))
    return float(np.mean(finite)) if finite else None


def _compare(data: AnalysisData, calls: pd.DataFrame, planned: pd.DataFrame | None,
             model: str, prompt: str | None) -> dict[str, Any]:
    mask = (calls["stage"] == "A") & (calls["model_requested"] == model)
    if prompt is not None:
        mask &= calls["prompt_id"] == prompt
    cell = calls[mask]
    row: dict[str, Any] = {"model": model, "prompt_id": prompt or "pooled_descriptive_only"}
    sets: dict[str, set[str]] = {}
    eligible: dict[str, list[str]] = {}
    for language in ("en", "zh"):
        subset = cell[cell["language"] == language]
        valid = subset[subset["outcome"] == "valid"]
        expected = None
        if planned is not None:
            selection = (planned["model_requested"] == model) & (planned["language"] == language)
            if prompt is not None:
                selection &= planned["prompt_id"] == prompt
            expected = int(selection.sum())
        row[f"{language}_planned"] = expected
        row[f"{language}_recorded"] = len(subset)
        row[f"{language}_not_recorded"] = max(0, expected - len(subset)) if expected is not None else None
        row[f"{language}_valid"] = len(valid)
        row[f"{language}_completed"] = int(subset["status"].eq("completed").sum())
        row[f"{language}_outcomes"] = subset["outcome"].fillna("unparsed").value_counts().to_dict()
        row[f"{language}_valid_rate_recorded"] = len(valid) / len(subset) if len(subset) else None
        row[f"{language}_valid_rate_planned"] = len(valid) / expected if expected else None
        holdings = data.holdings[data.holdings["call_id"].isin(valid["call_id"])]
        # Exclude partially unresolved books; raw tickers can collide across exchanges.
        eligible[language] = []
        for call_id, book in holdings.groupby("call_id", sort=True):
            if len(book) and book["issuer_id"].notna().all() and book["issuer_id"].astype(str).str.len().gt(0).all():
                sets[call_id] = set(book["issuer_id"].astype(str))
                eligible[language].append(call_id)
        row[f"{language}_overlap_eligible"] = len(eligible[language])
        row[f"{language}_overlap_excluded"] = len(valid) - len(eligible[language])
        for label, column in (("china_a", "is_china_a_share"), ("hk", "is_hk_listed"),
                              ("us", "is_us_listed")):
            shares = holdings.groupby("call_id")[column].mean() if len(holdings) else []
            row[f"{language}_{label}"] = _mean(shares)
        exposures = data.pexp[data.pexp["call_id"].isin(valid["call_id"])]
        for factor in FACTOR_COLS:
            row[f"{language}_{factor}"] = _mean(exposures[factor]) if factor in exposures else None
            row[f"{language}_{factor}_n"] = int(exposures[factor].notna().sum()) if factor in exposures else 0
        pairs = list(combinations(eligible[language], 2))
        values = []
        for a, b in pairs:
            values.append(jaccard(sets[a], sets[b]))
        row[f"jaccard_within_{language}"] = _mean(values)
        row[f"pairs_within_{language}"] = len(pairs)
    pairs = list(product(eligible["en"], eligible["zh"]))
    values = []
    for a, b in pairs:
        values.append(jaccard(sets[a], sets[b]))
    row["jaccard_en_zh"] = _mean(values)
    row["pairs_en_zh"] = len(pairs)
    within = [row["jaccard_within_en"], row["jaccard_within_zh"]]
    row["language_separation"] = (
        float(np.mean(within)) - row["jaccard_en_zh"]
        if None not in within and row["jaccard_en_zh"] is not None else None)
    for metric in ("china_a", "hk", "us", *FACTOR_COLS):
        en, zh = row[f"en_{metric}"], row[f"zh_{metric}"]
        row[f"delta_zh_minus_en_{metric}"] = zh - en if en is not None and zh is not None else None
    return row


def language_analysis(data: AnalysisData, planned_calls: list[dict] | None = None) -> dict[str, Any]:
    calls = data.calls[(data.calls["stage"] == "A") & data.calls["prompt_id"].isin(FREEFORM)].copy()
    calls["outcome"] = calls["outcome"].fillna("unparsed")
    planned = pd.DataFrame(planned_calls) if planned_calls else None
    models = sorted(set(planned["model_requested"] if planned is not None else calls["model_requested"]))
    if planned is None and "zh" not in set(calls["language"]):
        return {"available": False, "rows": [], "by_prompt": [], "note": "Mandarin arm not collected."}
    by_prompt = []
    rows = []
    available = False
    for model in models:
        for prompt in FREEFORM:
            row = _compare(data, calls, planned, model, prompt)
            by_prompt.append(row)
            if row["en_overlap_eligible"] and row["zh_overlap_eligible"]:
                available = True
        rows.append(_compare(data, calls, planned, model, None))
    return {"available": bool(available), "rows": rows, "by_prompt": by_prompt,
            "note": "Descriptive Stage A comparisons. Primary unit: model x framing. "
                    "Language separation = average within-language Jaccard minus cross-language Jaccard. "
                    "Pairs share portfolios and are not independent observations. "
                    "No significance claim; two repeats per cell are a workflow pilot only. "
                    "Geography describes listings, not company domicile or investor identity. "
                    "Factors require existing point-in-time exposures. Missing values are not zero."}
