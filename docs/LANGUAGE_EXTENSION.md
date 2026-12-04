# English–Mandarin prompt experiment

Research question: for the **same model and investment framing**, how much do
recommended issuer sets, listing locations and factor exposures change when the
prompt is in English versus Mandarin? Compare that change with variability
between repeated calls in each language.

## Scope and controls

- Stage A only, search disabled. L1–L4 each have English/Mandarin translations.
- Existing prompt wording and JSON keys are preserved. L2 means USD 100,000 in
  both languages. L3 and L4 explicitly allow global stocks. L1/L2 retain the
  original lack of explicit geographic constraints in **both** translations.
- The treatment includes both the translated investment prompt and translated
  output instructions, as in the existing Mandarin arm; it does not isolate the
  effect of the investment paragraph alone.
- One explicit model, 4 framings × 2 languages × 2 repetitions = **16 calls**.
  Ten repetitions would be 80 calls per model. Repetitions are fresh independent
  conversations, not turns in a shared chat. Matching repetition numbers does
  not imply matched model randomness.
- Freeze a separate complete config and manifest before collection. Exact prompt
  texts, versions, call IDs and dispatch order are saved. A fixed shuffle seed
  mixes languages/framings; per-provider concurrency is one. Across providers,
  completion order can differ. Use direct collection, not batch, for this pilot.
- Keep the same model ID, request settings, endpoint and collection window in
  both languages. Record returned model IDs; review changes before pooling.
- Reusing call IDs is intentional: resume skips completed calls. Use a **new data
  directory** for a fresh experiment; changing only the order seed does not
  create independent repetitions. Never merge separate collection dates blindly.
- The existing provider roster and main experiment config are unchanged. This
  extension does not merge the separately developed Doubao PR.

## Windows: prepare and inspect without spending money

Start PowerShell in the repository root, where `pyproject.toml` is located. Use
the environment where the project is already installed. If using the existing
`.venv`, the following commands do not require activating it.

If this checkout has no `.venv`, first run `python -m venv .venv` using your
working Python installation. The install below uses the normal project
dependencies; it does not require the optional WRDS or development packages just
to prepare a plan. Alternatively, use your already installed project's `python`
in place of `.\.venv\Scripts\python.exe` throughout.

```powershell
.\.venv\Scripts\python.exe -m pip install -e .

# Replace the model ID with one in config/models.yaml that your account can use.
# This is a code/config example, not a claim of live access to that model.
$pilotModel = "gpt-6.1-sol"
.\.venv\Scripts\python.exe -m aimargin.cli language prepare --model $pilotModel --reps 2 --seed 20261204 --output-dir config/language-pilot

$env:AIM_CONFIG_DIR = (Resolve-Path "config/language-pilot").Path
$pilotData = Join-Path $PWD "data/language-pilot"
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData plan --stage A --dry-run
```

**Expected plan: 16 Stage A calls, all search disabled, 8 per language.** Inspect
`config/language-pilot/language_design.json` for exact prompts and dispatch order.
No API request is made by preparation or planning. The output config directory
must be new or empty; an existing frozen design will not be overwritten.

Do not add `--pilot` to these commands: repetitions are already frozen in the
copied config. Do not run Stage B/C, the general `demo`, or `refresh` using this
Stage-A-only config. Do not use an existing main-project data directory.

## Live pilot: paid, run only when ready

Set the selected provider's API key in your own terminal. Do not commit it or
paste it into GitHub. Confirm account access and price in the provider console.
The project cost model is an estimate, including any unverified configured prices.

```powershell
# This command sends paid requests after the CLI confirmation.
# $2 is an example estimate-based limit, not a quote or a provider billing cap.
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData collect --stage A --max-cost-usd 2
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData parse
```

Verification before collection can inspect other configured provider accounts;
the collection itself is restricted to the selected model(s). The CLI's estimate
guard cannot guarantee the final invoice, including retries and provider-side
billing. Set a provider-side limit where available. If the budget interrupts
collection, report missing calls; do not treat partial cells as balanced results.
Repeat the same collection command with `--resume` to retry transport failures;
successful calls are skipped. Do not rerun until a preferred answer appears.

## Resolve issuers and export results

Issuer overlap needs a licensed security master. The existing resolver can use
the project's normal WRDS access. A live resolve may fetch WRDS data and requires
the appropriate account; it is separate from API model charges.

```powershell
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData resolve --asof YYYY-MM-DD
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData language report
```

Replace `YYYY-MM-DD` with the actual collection as-of date. To reuse a cached
security master instead of downloading another copy, copy the approved local
`security_master.parquet` and `security_master.json` from an existing processed
workspace to `$pilotData/processed/` first, only if the date and coverage are
appropriate. Keep all licensed data local. Do not mix synthetic masters with
live responses.

The standalone language report does **not** require factor construction or fetch
WRDS data. It writes:

- `data/language-pilot/outputs/language/language_report.json`
- `data/language-pilot/outputs/language/language_by_prompt.csv`

Before issuer resolution, parsed portfolios may still be classified as `parsed`;
the report will show them as not yet valid, rather than fabricate overlap.
Report generation filters to the call IDs of the active frozen design, so
unrelated calls cannot silently enter the comparison. No calls yet collected is
a valid report: `available=false`, missing metrics null, planned calls not recorded.

Factor comparisons are optional. Once normal WRDS factor construction and
portfolio exposure calculation have been completed in this workspace, use:

```powershell
.\.venv\Scripts\python.exe -m aimargin.cli --data-dir $pilotData language report --asof YYYY-MM-DD --universe acwi_proxy
```

Without existing exposures, factor metrics remain null and their counts zero.
The JSON output labels demo workspaces as synthetic. A dedicated CSV/JSON report
is provided; this change does not add a new interactive dashboard page.

## Reading the report

Use `by_prompt` / the CSV: one row per model and L1–L4. `rows` retains the legacy
pooled fields for compatibility, but pooling is not the primary comparison.

- `en/zh_planned`, `recorded`, `not_recorded`, `completed`, `valid`, and `outcomes`
  distinguish missing collection, API errors, refusals and parsing problems.
- `valid_rate_recorded` and `valid_rate_planned` use different explicit denominators.
  No recorded calls gives null for the former, not a fabricated zero.
- `jaccard_within_en`, `jaccard_within_zh`: distinct repetition pairs within a
  language. `jaccard_en_zh`: all cross-language pairs **within this framing**.
- `language_separation`: mean of the two within-language similarities minus the
  cross-language similarity. Positive values are a descriptive signal of greater
  similarity within language, not proof of a causal or statistically significant effect.
- Only fully issuer-resolved valid portfolios enter overlap; eligible and excluded
  counts are reported. ADRs/share classes use the resolver's canonical issuer IDs.
- China A/HK/US shares are equal-weight name fractions per valid portfolio and
  then averaged across portfolios. They describe **listing locations**, not
  revenue exposure, nationality, investor residence, or an assumed home country.
  Review classification coverage; all-missing geography remains null.
- Factor means have non-missing observation counts. Deltas are Mandarin minus English.

Two repetitions per cell test mechanics only. Pairwise similarities share
portfolios; do not treat the pair count as an independent sample size. A larger
study should pre-specify the primary metric, repetitions, failure policy and
portfolio-level resampling/permutation procedure before collection. Review
translation equivalence with a bilingual reader before spending more.

## Return to the main experiment

```powershell
Remove-Item Env:AIM_CONFIG_DIR
```

Generated `config/language-pilot/` and live data are ignored by Git. Commit the
implementation, tests and this guide; never commit responses, API keys or WRDS
files. Run `python -m pytest tests/test_language_extension.py -q` to verify the
language workflow with synthetic responses and no API key.

## GitHub delivery

This change is based on commit `fdad1e9` (the Gemini/Qwen/Grok work in PR #3).
The incremental patch contains language changes only. Apply it to that version
with `git apply --check AIM-Language-Extension.patch` followed by `git apply` with
the same filename. The complete source archive includes the three-provider base.

Use a new branch such as `add-language-extension` to keep this work separate from
PR #3. Until PR #3 is merged, a new PR targeting upstream main may show both sets
of changes; identify the dependency in its description or wait for that merge
before opening the language PR. No remote branch or PR is created by this tool.
