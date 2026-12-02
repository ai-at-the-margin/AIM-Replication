# Gemini Qwen and Grok optional experiments

## Scope and evidence

This extension adds three optional models to Stages A, B and C:

| Provider | Model ID | A/B protocol | C protocol |
|---|---|---|---|
| Google | `gemini-3.8-flash` | Native GenerateContent | GenerateContent + Google Search |
| Alibaba Model Studio | `qwen3.7-plus-2026-05-26` | Chat Completions | Responses + web_search |
| xAI | `grok-4.7` | Responses without tools | Responses + web_search |

The default roster, baseline analysis and existing call IDs are unchanged. All
three optional arms are disabled in `config/experiment.yaml`. The expanded
cohort includes all providers. Adding model configuration does not establish
account access, production availability, or live experimental findings.

Validation is offline: HTTP response fixtures, simulated collection, parsing,
issuer resolution, factor construction, expanded analysis, dashboard export,
and a rebuilt frontend. No real API calls or WRDS pulls were made to validate
this extension. Complete the small live pilot below before describing it as
production-verified. Missing or renamed model IDs fail visibly; the adapter
never silently substitutes another model.

This change is based on main at `10266bfeab536700363885d76f22c3f0d0f93b5d`.
It reuses the single-model planner interface proposed in PR #2, but does not
require merging PR #2 or include its Doubao provider. If merging both, preserve
both adapter registrations, optional arms, environment examples and tests;
planner/CLI changes overlap and must be reconciled rather than added twice.

## Setup on Windows

Run these commands from the repository root (the directory with pyproject.toml).
Python 3.11 or later is required. No new provider SDK is needed; the adapters use
the existing httpx transport. The compiled frontend is included.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[wrds,dev]"
```

Set credentials only for providers you want to test. Example variable names:

```powershell
$env:AIM_GEMINI_API_KEY = "YOUR_GOOGLE_API_KEY"
$env:AIM_QWEN_API_KEY = "YOUR_MODEl_STUDIO_API_KEY"
$env:AIM_QWEN_WORKSPACE = "YOUR_WORKSPACE_HOST_PREFIX"
$env:AIM_GROK_API_KEY = "YOUR_XAI_API_KEY"
```

Use your console's actual Model Studio endpoint. A workspace prefix selects
`https://PREFIX.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1`.
`AIM_QWEN_BASE_URL` overrides it with an exact base URL; otherwise the legacy
Singapore `dashscope-intl.aliyuncs.com/compatible-mode/v1` endpoint is used.
Keys and models are regional; confirm that the selected endpoint supports both
Chat Completions and Responses. Never put a key in a URL, notebook, or commit.

The CLI does not automatically load .env. PowerShell environment variables above
work directly. If you prefer .env, copy .env.example and load it into your shell
using a trusted local method; the Unix `source .env` example is not PowerShell.

Model listing and WRDS verification may still require network access/Duo. This
command lists models and probes WRDS without generating paid search responses:

```powershell
.\.venv\Scripts\aim.exe verify --no-search-test
```

Plain `aim verify` can make a paid search probe for every configured provider
whose key and model are available, even when its optional arm is disabled.

## Small paid pilot: 32 calls per model

Choose one model at a time. Two repetitions yield A=8, B=8, C=16, total=32.
Planning alone makes no inference calls. Do not run collection until you have
reviewed the estimate, account pricing and available credit.

```powershell
$model = "gemini-3.8-flash"
# Alternatives: qwen3.7-plus-2026-05-26 or grok-4.7
.\.venv\Scripts\aim.exe plan --stage A --pilot 2 --model $model --dry-run
.\.venv\Scripts\aim.exe collect --stage A --pilot 2 --model $model --max-cost-usd 1
.\.venv\Scripts\aim.exe plan --stage B --pilot 2 --model $model --dry-run
.\.venv\Scripts\aim.exe collect --stage B --pilot 2 --model $model --max-cost-usd 1
.\.venv\Scripts\aim.exe plan --stage C --pilot 2 --model $model --dry-run
.\.venv\Scripts\aim.exe collect --stage C --pilot 2 --model $model --max-cost-usd 1
```

The model filter must match the dry run. Optional models can be selected with
`--model` without enabling their arms globally. The extra spend limit is per
invocation, not a persistent account cap. Estimates can understate reasoning,
search context or unknown tool usage; in-flight requests can exceed estimates.
Use console limits/alerts as well. Rerunning skips completed calls; `--resume`
retries transport errors. Inspect truncated/invalid responses instead of
repeatedly spending until a valid portfolio appears.

For a full arm, remove `--pilot 2` from both plan and collect. One full model adds
A=120, B=60, C=120 calls. All three add 900 calls. Alternatively enable their
`optional_arms` flags. Batch is deliberately rejected for these new providers;
no unsupported batch endpoint or unimplemented discount is assumed.

## Analysis and dashboard

Real data needs a verified WRDS source and factor build as in RUNBOOK.md. The
factor snapshot must match the collection date; synthetic data is not a substitute.
After collection and factor construction:

```powershell
.\.venv\Scripts\aim.exe refresh --cohort expanded
.\.venv\Scripts\aim.exe dashboard serve
```

Open http://127.0.0.1:8765. Expanded analysis is written to
`data/outputs/expanded/analysis.json`; expanded figures to its figures folder.
`refresh` exports the expanded dataset to the dashboard. Its refresh button
preserves the exported cohort. Baseline remains available with plain `aim refresh`.
You can also export an already calculated expanded analysis explicitly:

```powershell
.\.venv\Scripts\aim.exe analyze --cohort expanded
.\.venv\Scripts\aim.exe figures --cohort expanded
.\.venv\Scripts\aim.exe dashboard export --cohort expanded
```

Model ordering, provider colours, factor-space plots, information-date controls,
and model cards now derive provider lists from metadata rather than two hardcoded
providers. The paper-comparison panel is intentionally baseline-only; expanded
research must not be presented as the original experimental population.

## Free offline check

`pytest` runs no real provider calls. The optional-provider end-to-end test enables
all three in a temporary synthetic world and verifies expanded dashboard export:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_research_extensions.py -q
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests
```

For an interactive synthetic preview, enable the three optional arms in your
local config, then run:

```powershell
.\.venv\Scripts\aim.exe demo
.\.venv\Scripts\aim.exe --demo analyze --cohort expanded
.\.venv\Scripts\aim.exe --demo dashboard export --cohort expanded
.\.venv\Scripts\aim.exe dashboard serve
```

Synthetic provider behaviour uses the simulator's generic fallback profile; it
does not model actual Gemini/Qwen/Grok preferences. Null knowledge cutoffs are
not invented dates. Information-date charts cannot compare stated cutoffs until
you supply documented dates in models.yaml.

## Measurement and costs

- Google usage: input includes `promptTokenCount` and `toolUsePromptTokenCount`;
  output includes `candidatesTokenCount` plus `thoughtsTokenCount`. Grounding
  queries and source URLs are retained. Missing grounding observations remain
  unknown, not proof of no search. Observed query counts are not an invoice.
- Qwen: A/B explicitly disables thinking to control pilot costs. C uses native
  Responses web_search, whose reasoning behaviour may differ. Treat that protocol
  difference as a methodological limitation, not a pure search-only intervention.
  `num_requests` is preferred to intent-detection `count`; billing must be
  reconciled with the console. Search queries can be unavailable.
- Grok: only web_search is enabled, never X/code/image tools. Prefer aggregate
  usage; otherwise count distinct visible search events, not duplicate query
  rows. Missing metadata remains unknown. Citation URLs are retained when supplied.
- All three: 8,192-token output caps, concurrency=1 and 6 requests/minute.
  Gemini uses LOW thinking; Grok uses its provider-default reasoning. These
  budget controls are explicit experimental settings, not matched compute.
  A capped response is recorded, not silently called a refusal or valid portfolio.
- Costs are estimates from known usage. Unknown searches can make them lower
  bounds. Gemini free search quotas, caching and promotional credits are not
  assumed. Rates are documented as of 2026-12-01, flagged unverified for the
  operator's account. Gemini rates change after 2026-12-31. Qwen rates correspond
  to Singapore. Verify region/model prices before spending.
- Raw API envelopes, parsing outcomes and failures remain auditable under
  git-ignored data directories. No credentials or WRDS-derived data belong in a PR.

## Official interface references

- https://ai.google.dev/api/generate-content
- https://ai.google.dev/gemini-api/docs/google-search
- https://ai.google.dev/gemini-api/docs/pricing
- https://www.alibabacloud.com/help/en/model-studio/web-search
- https://www.alibabacloud.com/help/en/model-studio/model-pricing
- https://docs.x.ai/developers/rest-api-reference/inference/responses
- https://docs.x.ai/developers/tools/web-search
- https://docs.x.ai/developers/pricing
