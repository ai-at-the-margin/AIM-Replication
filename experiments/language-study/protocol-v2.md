# Language and issuer selection study, revision 2

This revision raises the GPT-6 Luna output limit from 8,192 to 32,768 tokens. Seven of its eight original smoke requests exhausted the smaller limit before yielding an eligible portfolio. DeepSeek uses an 8,192-token cap. [Original protocol](protocol.md)

## Question

Does switching between matched English and Mandarin prompts change the companies selected more than repeating the same prompt in the same language? Estimate this separately for GPT-6 Luna and DeepSeek V4.1 Flash 1017. The comparison concerns these two model configurations.

## Design

- Stage A only, with search and other tools off. Use PR #4’s four English and Mandarin investment framings and their output instructions. The language treatment includes the translated output instructions.
- GPT-6 Luna uses `gpt-6-luna` with `max` reasoning and a 32,768-token output limit. DeepSeek V4.1 Flash 1017 uses `deepseek-flash` with `high` reasoning and an 8,192-token output limit. Both limits include reasoning. Record the returned model ID and effective settings when the API supplies them.
- Assign 100 planned calls to each model × framing × language combination, for 1,600 calls. Every call starts a fresh conversation. Shuffle dispatch with the original seed in one collection window. Run up to eight calls per provider concurrently.
- Repeat Luna’s eight smoke conditions, one call per framing and language, in `data/luna-smoke-v2/`. Store the main study in `data/study-v2/`. Resume transport errors through the original call IDs in each workspace. Record refusals, truncations and invalid portfolios as outcomes.
- Preserve the exact prompts, dispatch order, provider settings and config checksums. A provider may update an alias. Record provider metadata during collection and investigate any detected change before pooling responses.

## Analysis

- The primary estimand is the mean of the two within-language issuer Jaccard similarities minus the cross-language similarity, for each of the eight model × framing combinations. Jaccard divides the number of shared canonical issuers by the number of distinct issuers in the two portfolios. Positive values indicate stronger within-language agreement.
- A portfolio is eligible for overlap and issuer-frequency calculations when its ten picks resolve to ten distinct issuers. Retain counts of planned, recorded, completed and eligible calls. Separately report parse outcomes, transport failures and flagged low-confidence matches.
- Compute percentile 95% bootstrap intervals with 2,000 draws, resampling whole portfolios within each language. For a one-sided permutation test of the positive separation hypothesis, shuffle language labels within each model and framing, preserving group sizes, for 2,000 permutations. Adjust the eight primary p-values by Holm’s method. Formal inference requires all planned slots to be recorded and at least two eligible portfolios per language in all eight comparisons. Interpret inference alongside the eligible counts.
- Secondary results show issuers’ selection frequencies among eligible portfolios and market shares by the exchange selected. A U.S.-listed ADR counts under the U.S. Mark an issuer as picked in all 100 observed runs when all 100 portfolios in its cell were eligible and contained it.

## L4 follow-up

Collect fresh repetitions at the frozen settings until each L4 condition has 100 eligible portfolios. Give the added calls new IDs and retain their outcomes separately. Use the combined L4 portfolios for descriptive overlap, issuer frequencies, and listing markets. Use the original fixed-attempt sample for the intervals and Holm-adjusted tests.

## Sources

Use the project’s licensed November 9, 2026 security master for issuer identity. Disclose the reference date and hold it fixed across models and languages.

- [PR #4](https://github.com/ai-at-the-margin/AIM-Replication/pull/4)
- [Artificial Analysis model comparison](https://artificialanalysis.ai/models/comparisons/deepseek-v4-1-flash-1017-vs-gpt-6-luna)
- [OpenAI model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [DeepSeek model and pricing](https://api-docs.deepseek.com/quick_start/pricing/)
