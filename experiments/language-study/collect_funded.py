"""Run the frozen study using separate cumulative provider credit limits."""

import argparse
import asyncio
import json
import math
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

import study

sys.path.insert(0, str(study.PIPELINE / "src"))
os.environ["AIM_CONFIG_DIR"] = str(study.CONFIG)

from aimargin.collect.planner import plan_stage
from aimargin.collect.runner import Runner, summarise_calls
from aimargin.context import Context
from aimargin.providers.base import CALL_CONTEXT, HttpTransport, TransportError
from aimargin.settings import Workspace, load_config
from aimargin.utils import stable_hash

ENDPOINTS = {
    "openai": ("https://api.openai.com/v1/responses", "gpt-6-luna", "input_tokens", "output_tokens"),
    "deepseek": ("https://api.deepseek.com/chat/completions", "deepseek-flash", "prompt_tokens", "completion_tokens"),
}
REJECTED = {400, 401, 402, 403, 404, 413, 422, 429}


class CreditPaused(Exception):
    """This call was left pending without sending a provider request."""


class CreditTransport(HttpTransport):
    def __init__(self, config, caps, journal):
        super().__init__(config.experiment["collection"]["timeout_s"])
        self.caps = {}
        self.prices = {}
        self.providers_by_url = {}
        for provider, endpoint in ENDPOINTS.items():
            self.caps[provider] = round(caps[provider] * 1_000_000)
            self.prices[provider] = config.model(endpoint[1])
            self.providers_by_url[endpoint[0]] = provider
        self.journal = journal
        self.entries = {}
        self.spent = Counter()
        self.reserved = Counter()
        self.blocked = set()
        self.skipped = Counter()
        self.changed = asyncio.Condition()
        self.cannot_resend = set()
        if journal.is_file():
            for line in journal.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                self.entries[(event["call"], event["attempt"])] = event
            for event in self.entries.values():
                self.spent[event["provider"]] += event["microusd"]
                if event["state"] != "rejected":
                    self.cannot_resend.add(event["call"])

    def cost(self, provider, input_tokens, output_tokens):
        prices = self.prices[provider]
        return math.ceil(input_tokens * prices["price_in_per_m"] + output_tokens * prices["price_out_per_m"])

    def record(self, provider, call, attempt, state, cost):
        event = {"provider": provider, "call": call, "attempt": attempt, "state": state, "microusd": cost}
        with self.journal.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    async def request(self, method, url, headers, json_body=None, content=None, files=None, data=None):
        provider = self.providers_by_url.get(url)
        if not provider or method != "POST" or not isinstance(json_body, dict):
            raise TransportError("Unexpected study endpoint or model.", retryable=False)
        _, model, input_key, output_key = ENDPOINTS[provider]
        if json_body.get("model") != model:
            raise TransportError("Unexpected study endpoint or model.", retryable=False)
        context = CALL_CONTEXT.get()
        call = context["call_id"]
        attempt = uuid4().hex
        if call in self.cannot_resend:
            self.skipped[(provider, "prior send may have been billed")] += 1
            raise CreditPaused()
        # Bound input by the entire small UTF-8 request plus message overhead.
        request_bytes = len(json.dumps(json_body, ensure_ascii=False).encode("utf-8"))
        reserve = self.cost(provider, request_bytes + 128, study.OUTPUT_LIMITS[model])
        async with self.changed:
            while (provider not in self.blocked and self.spent[provider] + reserve <= self.caps[provider]
                   and self.spent[provider] + self.reserved[provider] + reserve > self.caps[provider]):
                await self.changed.wait()
            if provider in self.blocked or self.spent[provider] + reserve > self.caps[provider]:
                self.skipped[(provider, "credit limit reached")] += 1
                raise CreditPaused()
            self.record(provider, call, attempt, "pending", reserve)
            self.reserved[provider] += reserve

        cost, state = reserve, "uncertain"
        try:
            response = await super().request(method, url, headers, json_body, content, files, data)
            usage = (response.json.get("usage") or {}) if isinstance(response.json, dict) else {}
            if isinstance(usage.get(input_key), int) and isinstance(usage.get(output_key), int):
                cost, state = self.cost(provider, usage[input_key], usage[output_key]), "reported"
            return response
        except TransportError as error:
            if error.status in REJECTED:
                cost, state = 0, "rejected"
            else:
                error.retryable = False
            details = error.body.get("error") if isinstance(error.body, dict) else None
            quota = isinstance(details, dict) and (
                details.get("type") == "insufficient_quota"
                or details.get("code") in {"insufficient_quota", "api_key_spend_limit_exceeded"}
            )
            if error.status in {401, 402, 403} or quota:
                self.blocked.add(provider)
                error.retryable = False
                print(f"{provider}: provider refused more requests (HTTP {error.status}, credit or access limit).")
            raise
        finally:
            async with self.changed:
                self.record(provider, call, attempt, state, cost)
                self.reserved[provider] -= reserve
                self.spent[provider] += cost
                self.changed.notify_all()


class FundedRunner(Runner):
    async def _execute(self, adapter, spec):
        try:
            return await super()._execute(adapter, spec)
        except CreditPaused:
            return 0.0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openai-usd", type=float, required=True)
    parser.add_argument("--deepseek-usd", type=float, required=True)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    caps = {"openai": args.openai_usd, "deepseek": args.deepseek_usd}
    for cap in caps.values():
        if not math.isfinite(cap) or cap <= 0:
            parser.error("Set positive, finite credit limits for both providers.")
    study.verify_design()
    config = load_config(study.CONFIG)
    specs = plan_stage(config, "A")
    processed = study.STUDY / "processed"
    marker = study.read_json(processed / "dryrun_A.json")
    ids = []
    providers = Counter()
    for spec in specs:
        ids.append(spec.call_id)
        providers[spec.provider] += 1
    if marker["plan_hash"] != stable_hash(ids):
        raise ValueError("The pending calls do not match the frozen dry run.")
    print(f"Verified frozen plan: {dict(providers)}. Credit limits: {caps}.")
    if args.plan:
        return

    keys = study.key_environment()
    study.verify_access(keys)
    for name in study.KEY_NAMES:
        os.environ[name] = keys[name]
    context = Context(Workspace("live", study.STUDY, study.STUDY / "docs"), config)
    journal = processed / "credit_attempts.jsonl"
    try:
        if not journal.exists() and len(context.store.query("SELECT call_id FROM calls LIMIT 1")):
            raise ValueError("The study already contains calls without a credit journal.")
        # Keep the pipeline's observed collection dates with the saved responses.
        window = processed / "collection_window.json"
        dates = study.read_json(window) if window.exists() else {}
        today = datetime.now().astimezone().date().isoformat()
        dates.setdefault("start", today)
        dates.update(end=today, configured=config.experiment["collection_window"])
        study.write_json(window, dates)

        async def run():
            transport = CreditTransport(config, caps, journal)
            run_id = f"A-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:6]}"
            runner = FundedRunner(context.ws, config, context.store, lambda: transport, run_id, None)
            summary = await runner.run(specs, resume=True)
            print(json.dumps(summary.as_dict(), indent=2))
            for provider in caps:
                print(f"{provider} credit guard used ${transport.spent[provider] / 1_000_000:.6f} at configured rates.")
            for (provider, reason), count in transport.skipped.items():
                print(f"{provider}: {count} pending calls left unsent ({reason}).")

        asyncio.run(run())
        print(summarise_calls(context.store).to_string(index=False))
        study.write_json(window, dict(dates, end=datetime.now().astimezone().date().isoformat()))
    finally:
        context.close()


if __name__ == "__main__":
    main()
