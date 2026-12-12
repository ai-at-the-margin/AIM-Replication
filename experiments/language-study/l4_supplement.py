"""Collect fresh L4 repeats until each condition has 100 eligible portfolios."""

import argparse
import asyncio
import json
import os
from collections import defaultdict
from dataclasses import replace
from random import Random
from uuid import uuid4

import study
import yaml
from analysis import compare, read_records, shared_market_issuers, summarize_arm
from collect_funded import CreditTransport, FundedRunner

from aimargin.collect.planner import CallSpec, make_call_id
from aimargin.context import Context
from aimargin.pipeline import load_master, parse_calls, resolve_holdings
from aimargin.settings import Workspace, load_config

CAPS = {"openai": 0.43, "deepseek": 0.07}


def eligible(records):
    count = 0
    for record in records:
        count += bool(record["portfolio"])
    return count


def fresh_call(template, rep):
    call_id = make_call_id(template.stage, template.model_requested, template.prompt_id, template.language,
                           rep, template.search_enabled, template.search_tool_version, template.prompt_version)
    return replace(template, call_id=call_id, rep=rep)


def next_calls(templates, primary, supplemental, attempted, target, blocked):
    calls = []
    for template in templates.values():
        if template.provider in blocked:
            continue
        key = (template.model_requested, "L4", template.language)
        missing = target - eligible(primary[key]) - eligible(supplemental[key])
        rep = target
        while missing > 0:
            call = fresh_call(template, rep)
            rep += 1
            if call.call_id not in attempted:
                calls.append(call)
                missing -= 1
    Random(study.SEED + len(attempted)).shuffle(calls)
    return calls


def summarize(primary, supplemental, manifest):
    exchanges = yaml.safe_load((study.CONFIG / "exchanges.yaml").read_text(encoding="utf-8"))["exchanges"]
    target = manifest["reps_per_cell"]
    models = []
    complete = True
    attempts = 0
    costs = []
    for model in manifest["models"]:
        arms = {}
        original = []
        combined = []
        markets = []
        for language in study.LANGUAGES:
            key = (model, "L4", language)
            base_books, base_arm, _ = summarize_arm(primary[key], target, exchanges)
            _, new_arm, _ = summarize_arm(supplemental[key], len(supplemental[key]), exchanges)
            records = primary[key] + supplemental[key]
            all_books, all_arm, all_markets = summarize_arm(records, len(records), exchanges)
            original.append(base_books)
            combined.append(all_books)
            markets.append(all_markets)
            complete = complete and all_arm["eligible"] == target
            attempts += new_arm["recorded"]
            costs.append(new_arm["costUsd"])
            arms[language] = {"originalEligible": base_arm["eligible"], "originalTruncated": base_arm["truncated"],
                              "supplemental": new_arm, "combinedEligible": all_arm["eligible"], "combined": all_arm}
        models.append({"model": model, **arms, "originalOverlap": compare(*original, False, study.SEED),
                       "combinedOverlap": compare(*combined, False, study.SEED),
                       "sharedMarkets": shared_market_issuers(*markets)})
    return {"promptVersion": manifest["prompt_version"], "target": target, "models": models,
            "complete": complete, "attempts": attempts, "costUsd": sum(costs)}


async def collect(context, calls, journal):
    transport = CreditTransport(context.config, CAPS, journal)
    run_id = f"L4-{uuid4().hex}"
    runner = FundedRunner(context.ws, context.config, context.store, lambda: transport, run_id, None)
    result = await runner.run(calls)
    print(f"Received {result.completed} model responses from {len(calls)} new planned calls.")
    for message in result.messages:
        print(message)
    received = set(context.store.query("SELECT DISTINCT provider FROM calls WHERE run_id = ? AND status = 'completed'",
                                       [run_id])["provider"])
    stopped = transport.blocked.copy()
    for provider, reason in transport.skipped:
        if reason == "credit limit reached":
            stopped.add(provider)
    planned = set()
    for call in calls:
        planned.add(call.provider)
    no_responses = planned - received - stopped
    if no_responses:
        print(f"Paused {', '.join(sorted(no_responses))} after a wave with no returned responses.")
    return stopped | no_responses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Verify the minimum additional calls without sending them.")
    mode.add_argument("--report", action="store_true", help="Refresh results from the saved portfolios offline.")
    args = parser.parse_args()
    manifest = study.verify_design()
    target = manifest["reps_per_cell"]
    original_specs = {}
    for call in manifest["calls"]:
        if call["prompt_id"] == "L4":
            original_specs[call["call_id"]] = call
    primary = read_records(study.STUDY, original_specs)
    plan_path = study.L4_SUPPLEMENT / "processed/supplement_plan.json"
    if args.report:
        supplemental = read_records(study.L4_SUPPLEMENT, study.read_json(plan_path))
        study.write_json(study.L4_REPORT, summarize(primary, supplemental, manifest))
        study.refresh_dashboard(manifest)
        return

    templates = {}
    for call in original_specs.values():
        templates[call["model_requested"], call["language"]] = CallSpec(**call)
    for model, language in templates:
        if len(primary[model, "L4", language]) != target:
            raise ValueError("Complete the frozen L4 calls before collecting a supplement.")
    first_calls = next_calls(templates, primary, defaultdict(list), set(original_specs), target, set())
    print(f"Verified {len(first_calls)} missing L4 portfolios across the original four conditions.")
    if args.plan:
        needs = defaultdict(int)
        for call in first_calls:
            needs[call.model_requested, call.language] += 1
        for model, language in templates:
            print(f"{model} / {language}: {needs[model, language]} more eligible portfolios needed")
        return

    keys = study.key_environment()
    study.verify_access(keys)
    for name in study.KEY_NAMES:
        os.environ[name] = keys[name]
    workspace = Workspace("live", study.L4_SUPPLEMENT, study.L4_SUPPLEMENT / "docs")
    workspace.ensure()
    study.install_reference(workspace.root)
    config = load_config(study.CONFIG)
    journal = workspace.processed / "credit_attempts.jsonl"
    specs = study.read_json(plan_path) if plan_path.is_file() else {}
    reference = load_master(workspace)
    blocked = set()
    previous_attempted = None

    while True:
        context = Context(workspace, config)
        try:
            if len(context.store.query("SELECT call_id FROM calls LIMIT 1")):
                parse_calls(context.store)
                resolve_holdings(workspace, context.store, reference)
            attempted = set(context.store.query("SELECT call_id FROM calls")["call_id"])
        finally:
            context.close()
        if journal.is_file():
            for line in journal.read_text(encoding="utf-8").splitlines():
                attempted.add(json.loads(line)["call"])
        supplemental = read_records(workspace.root, specs)
        report = summarize(primary, supplemental, manifest)
        study.write_json(study.L4_REPORT, report)
        for model in report["models"]:
            print(f"{model['model']}: English {model['en']['combinedEligible']}/{target}, "
                  f"Mandarin {model['zh']['combinedEligible']}/{target} eligible.")
        calls = next_calls(templates, primary, supplemental, attempted | original_specs.keys(), target, blocked)
        if not calls:
            break
        if attempted == previous_attempted:
            raise RuntimeError("No attempts were recorded in the preceding wave. Check the collector before resuming.")
        previous_attempted = attempted
        for call in calls:
            specs[call.call_id] = call.as_dict()
        study.write_json(plan_path, specs)
        context = Context(workspace, config)
        try:
            newly_blocked = asyncio.run(collect(context, calls, journal))
            blocked.update(newly_blocked)
            if newly_blocked:
                print(f"Further requests paused for {', '.join(sorted(newly_blocked))}.")
        finally:
            context.close()

    study.refresh_dashboard(manifest)
    print(f"L4 supplemental collection used {report['attempts']} recorded calls and ${report['costUsd']:.4f} at configured rates.")
    if not report["complete"]:
        raise SystemExit("Some conditions still need eligible responses.")


if __name__ == "__main__":
    main()
