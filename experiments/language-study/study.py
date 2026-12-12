"""Freeze, run and publish the local dashboard for the two-model language study."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import duckdb
import httpx
from analysis import build_report

ROOT = Path(__file__).resolve().parent
PIPELINE = Path(os.environ.get("AIM_LANGUAGE_SOURCE", ROOT / ".aim-source")).expanduser().resolve()
PROJECT_ENV = ROOT.parents[1] / ".env"
PINNED_COMMIT = "db8cd76ebcfb814c00b2f207eca9168a8a3c4d9b"
CONFIG = ROOT / "config-v2"
PROTOCOL = ROOT / "protocol-v2.md"
LOCK = CONFIG / "study_lock.json"
DATA = ROOT / "data"
STUDY = DATA / "study-v2"
SMOKE = DATA / "luna-smoke-v2"
L4_SUPPLEMENT = DATA / "l4-supplement"
L4_REPORT = L4_SUPPLEMENT / "outputs" / "l4_supplement.json"
REFERENCE = Path(os.environ.get("AIM_LANGUAGE_REFERENCE_DIR", DATA / "reference")).expanduser().resolve()
MODELS = {"gpt-6-luna": "max", "deepseek-flash": "high"}
FRAMINGS = ("L1", "L2", "L3", "L4")
LANGUAGES = ("en", "zh")
REPS = 100
SEED = 20261211
OUTPUT_LIMITS = {"gpt-6-luna": 32768, "deepseek-flash": 8192}
SMOKE_ARGS = ("--pilot", "1", "--model", "gpt-6-luna")
SMOKE_CALLS = len(FRAMINGS) * len(LANGUAGES)
REFERENCE_DATE = "2026-11-09"
KEY_NAMES = ("AIM_OPENAI_API_KEY", "AIM_DEEPSEEK_API_KEY")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_checksum(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def verify_source():
    if not (PIPELINE / ".git").exists():
        raise ValueError("Set up the pinned PR #4 checkout using the study README.")
    git = ["git", "-c", f"safe.directory={PIPELINE.as_posix()}"]
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], cwd=PIPELINE, text=True).strip()
    changes = subprocess.check_output(
        [*git, "status", "--porcelain", "--untracked-files=all", "--", "src", "config", "pyproject.toml"],
        cwd=PIPELINE, text=True,
    )
    if head != PINNED_COMMIT or changes.strip():
        raise ValueError("The study requires the clean, pinned PR #4 source checkout.")


def config_hashes(directory):
    hashes = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.name != LOCK.name:
            hashes[path.relative_to(directory).as_posix()] = text_checksum(path)
    return hashes


def verify_design():
    verify_source()
    receipt = read_json(LOCK)
    if (receipt["sourceCommit"] != PINNED_COMMIT or receipt["configSha256"] != config_hashes(CONFIG)
            or receipt["protocolSha256"] != text_checksum(PROTOCOL)):
        raise ValueError("The frozen config or protocol changed. Use a new study workspace for a different design.")
    sys.path.insert(0, str(PIPELINE / "src"))
    from aimargin.collect.planner import plan_stage
    from aimargin.providers import make_adapter
    from aimargin.settings import load_config

    config = load_config(CONFIG)
    specs = plan_stage(config, "A")
    expected = Counter()
    for model in MODELS:
        for framing in FRAMINGS:
            for language in LANGUAGES:
                expected[model, framing, language] = REPS
    actual = Counter()
    ids = set()
    calls = []
    for call in specs:
        actual[call.model_requested, call.prompt_id, call.language] += 1
        ids.add(call.call_id)
        calls.append(call.as_dict())
    if actual != expected or len(ids) != sum(expected.values()):
        raise ValueError("The plan must contain 100 distinct calls in every model, framing and language cell.")
    serialized = json.dumps(calls, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(serialized.encode("utf-8")).hexdigest() != receipt["orderedCallsSha256"]:
        raise ValueError("The generated plan and frozen manifest differ.")
    # Build the actual provider requests offline for both languages and every framing.
    for spec in plan_stage(config, "A", pilot=1):
        adapter = make_adapter(spec.provider, config, None, None)
        payload = adapter.build_request(spec.prompt_text, spec.model_requested, spec.search_enabled)
        if spec.provider == "openai":
            prompt, effort, limit = payload["input"], payload["reasoning"]["effort"], payload["max_output_tokens"]
        else:
            if len(payload["messages"]) != 1 or payload["thinking"] != {"type": "enabled"}:
                raise ValueError("Expected a new one-turn DeepSeek conversation with reasoning enabled.")
            prompt, effort, limit = payload["messages"][0]["content"], payload["reasoning_effort"], payload["max_tokens"]
        if (spec.search_enabled or "tools" in payload or prompt != spec.prompt_text
                or effort != MODELS[spec.model_requested] or limit != OUTPUT_LIMITS[spec.model_requested]):
            raise ValueError(f"Unexpected provider request settings for {spec.model_requested}.")
    return {"models": list(MODELS), "reps_per_cell": REPS, "order_seed": SEED,
            "planned_calls": len(calls), "prompt_version": specs[0].prompt_version, "calls": calls}


def cli(workspace, *args, env=None):
    child = dict(os.environ if env is None else env, AIM_CONFIG_DIR=str(CONFIG),
                 PYTHONPATH=str(PIPELINE / "src"), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    subprocess.run([sys.executable, "-W", "ignore::FutureWarning", "-m", "aimargin.cli",
                    "--data-dir", str(workspace), *args], cwd=PIPELINE, env=child, check=True)


def key_environment(luna_only=False):
    required = KEY_NAMES[:1] if luna_only else KEY_NAMES
    values = {}
    if PROJECT_ENV.is_file():
        for line in PROJECT_ENV.read_text(encoding="utf-8-sig").splitlines():
            match = re.fullmatch(r"[ \t]*(?:export[ \t]+)?([A-Z_]+)[ \t]*=[ \t]*(.*)", line)
            if match and match[1] in required:
                values[match[1]] = re.sub(r"\s+#.*$", "", match[2]).strip().strip("\"'")
    for name in required:
        values[name] = values.get(name) or os.environ.get(name, "").strip()
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]+", values[name]):
            raise ValueError(f"Configure a valid {name} in the project's local .env file.")
    return dict(os.environ, **values)


def verify_access(env, luna_only=False):
    checks = (
        ("OpenAI Luna", "https://api.openai.com/v1/models/gpt-6-luna", KEY_NAMES[0]),
        ("DeepSeek model list", "https://api.deepseek.com/models", KEY_NAMES[1]),
        ("DeepSeek balance", "https://api.deepseek.com/user/balance", KEY_NAMES[1]),
    )
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        results = []
        for label, url, key_name in (checks[:1] if luna_only else checks):
            response = client.get(url, headers={"Authorization": "Bearer " + env[key_name]})
            if response.status_code != 200:
                raise ValueError(f"{label} returned HTTP {response.status_code}.")
            results.append(response.json())
    if results[0].get("id") != "gpt-6-luna":
        raise ValueError("GPT-6 Luna did not appear under the expected API ID.")
    if luna_only:
        print("Read-only access verified for GPT-6 Luna.")
        return
    _, deepseek, balance = results
    flash = None
    for model in deepseek.get("data", []):
        if model.get("id") == "deepseek-flash":
            flash = model
            break
    if not flash or "high" not in (flash.get("effort") or {}).get("supported_levels", []):
        raise ValueError("DeepSeek Flash or its high reasoning level is unavailable.")
    if balance.get("is_available") is not True:
        raise ValueError("DeepSeek reports insufficient available balance.")
    print("Read-only access verified for GPT-6 Luna, DeepSeek Flash at high, and DeepSeek billing.")


def native_plan(workspace):
    pilot_args = SMOKE_ARGS if workspace == SMOKE else ()
    marker = workspace / "processed" / ("dryrun_A_pilot1.json" if pilot_args else "dryrun_A.json")
    if marker.is_file():
        expected = SMOKE_CALLS if pilot_args else len(MODELS) * len(FRAMINGS) * len(LANGUAGES) * REPS
        if read_json(marker)["calls"] != expected:
            raise ValueError(f"Unexpected call count in {marker}.")
        print(f"Kept the original estimate for {workspace.name}.")
        return
    cli(workspace, "plan", "--stage", "A", "--dry-run", *pilot_args)


def workspace_counts(workspace):
    with duckdb.connect(str(workspace / "processed/aim.duckdb"), read_only=True) as store:
        return store.execute("SELECT count(*), count(*) FILTER (WHERE status = 'completed') FROM calls").fetchone()


def install_reference(workspace):
    destination = workspace / "processed"
    metadata = read_json(REFERENCE / "security_master.json")
    if metadata["asof"] != REFERENCE_DATE:
        raise ValueError(f"Expected an issuer reference dated {REFERENCE_DATE} in {REFERENCE}.")
    for name in ("security_master.parquet", "security_master.json"):
        target = destination / name
        if target.exists():
            if checksum(target) != checksum(REFERENCE / name):
                raise ValueError(f"The study's {name} differs from its declared issuer reference.")
        else:
            shutil.copyfile(REFERENCE / name, target)


def refresh_dashboard(manifest):
    report = build_report(STUDY, CONFIG, manifest)
    write_json(STUDY / "outputs/language_study.json", report)
    if L4_REPORT.is_file():
        supplement = read_json(L4_REPORT)
        if supplement["promptVersion"] == manifest["prompt_version"]:
            report["l4Supplement"] = supplement
    (ROOT / "dashboard/snapshot.js").write_text(
        "window.languageStudy = " + json.dumps(report, ensure_ascii=True, allow_nan=False) + ";\n", encoding="utf-8",
    )
    print(f"Dashboard refreshed with {report['totals']['completed']} of {report['totals']['planned']} responses.")


def report_smoke():
    with duckdb.connect(str(SMOKE / "processed/aim.duckdb"), read_only=True) as store:
        rows = store.execute("""
            SELECT c.model_requested, c.language, COUNT(*) AS recorded,
                COUNT(*) FILTER (WHERE c.status = 'completed') AS completed,
                COUNT(*) FILTER (WHERE p.outcome = 'valid' AND p.n_names_resolved = 10 AND p.n_issuers = 10) AS eligible,
                COUNT(*) FILTER (WHERE c.stop_reason IN ('length', 'incomplete:max_output_tokens')) AS truncated,
                AVG(c.input_tokens) AS mean_input_tokens, AVG(c.output_tokens) AS mean_output_tokens,
                SUM(c.est_cost_usd) AS estimated_usd
            FROM calls c LEFT JOIN portfolios p USING (call_id)
            GROUP BY ALL ORDER BY c.model_requested, c.language
        """).fetchdf()
    print(rows.to_string(index=False) if len(rows) else "No smoke calls have been recorded.")
    if len(rows) and rows["eligible"].sum() == SMOKE_CALLS and rows["truncated"].sum() == 0 and rows["estimated_usd"].notna().all():
        total = rows["estimated_usd"].sum()
        print(f"Scaling the smoke usage by {REPS} suggests ${total * REPS:.2f} for Luna's 800 study calls.")
    elif len(rows):
        print("Re-estimate Luna's study cost after checking complete responses across all eight smoke conditions.")
    print("The smoke workspace is separate from the main study.")


def command_line():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("prepare", help="Verify the frozen study and dry-run the main and smoke plans.")
    actions.add_parser("access", help="Check provider access and DeepSeek billing without inference.")
    collect = actions.add_parser("collect", help="Send billable requests using the frozen plan.")
    collect.add_argument("--smoke", action="store_true", help="Use the isolated eight-call Luna smoke workspace.")
    collect.add_argument("--resume", action="store_true", help="Retry prior transport errors for the same calls.")
    collect.add_argument("--max-cost-usd", type=float, required=True, help="Maximum estimated spend for this invocation.")
    report = actions.add_parser("report", help="Parse and resolve saved responses, then refresh the dashboard.")
    report.add_argument("--smoke", action="store_true", help="Verify parsing and resolution of the Luna smoke run.")
    return parser.parse_args()


def main():
    args = command_line()
    manifest = verify_design()
    if args.action == "prepare":
        native_plan(SMOKE)
        native_plan(STUDY)
        write_json(STUDY / "processed/language_design.json", manifest)
        refresh_dashboard(manifest)
        return
    if args.action == "access":
        verify_access(key_environment())
        return
    workspace = SMOKE if args.smoke else STUDY
    if args.action == "collect":
        if not math.isfinite(args.max_cost_usd) or args.max_cost_usd <= 0:
            raise ValueError("Set a positive, finite estimated spend limit.")
        env = key_environment(luna_only=args.smoke)
        verify_access(env, luna_only=args.smoke)
        options = list(SMOKE_ARGS) if args.smoke else []
        if args.resume:
            options.append("--resume")
        cli(workspace, "collect", "--stage", "A", "--skip-verify", "--yes", "--max-cost-usd",
            str(args.max_cost_usd), *options, env=env)
        return

    recorded, completed = workspace_counts(workspace)
    if recorded:
        cli(workspace, "parse", "--force")
    if completed:
        install_reference(workspace)
        cli(workspace, "resolve", "--asof", REFERENCE_DATE)
    if args.smoke:
        report_smoke()
    else:
        refresh_dashboard(manifest)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, httpx.HTTPError) as error:
        raise SystemExit(str(error)) from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None
