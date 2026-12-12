# Language and issuer selection study

## Question

Does switching between matched English and Mandarin prompts change the companies selected more than repeating the same prompt in the same language? Estimate this separately for GPT-6 Luna and DeepSeek V4.1 Flash 1017. The comparison concerns these two model configurations.

## Design

- Stage A only, with search and other tools off. Use PR #4’s four English and Mandarin investment framings and their output instructions. The language treatment includes the translated output instructions.
- GPT-6 Luna uses `gpt-6-luna` with `max` reasoning. DeepSeek V4.1 Flash 1017 uses the `deepseek-flash` API alias with `high` reasoning. Both have an 8,192-token output limit, including reasoning. Record the returned model ID and effective settings when the API supplies them.
- Assign 100 planned calls to each model × framing × language combination, for 1,600 calls. Every call starts a fresh conversation. Shuffle dispatch order with a fixed seed in one collection window. Run up to eight calls per provider concurrently.
- The smoke plan uses one call per combination in its own workspace. Exclude smoke calls from the main study. Resume transport errors through the original call IDs. Record refusals, truncations and invalid portfolios as outcomes.
- Preserve the exact prompts, dispatch order, provider settings, and config checksums. A provider may update an alias. Record provider metadata during the collection window and investigate any detected change before pooling its responses.

## Analysis

- The primary estimand is the mean of the two within-language issuer Jaccard similarities minus the cross-language similarity, for each of the eight model × framing combinations. Jaccard divides the number of shared canonical issuers by the number of distinct issuers in the two portfolios. Positive values indicate stronger within-language agreement.
- A portfolio is eligible for the overlap and the issuer-frequency calculations when its ten picks resolve to ten distinct issuers. Retain counts of planned, recorded, completed and eligible calls. Separately report parse outcomes, transport failures, and flagged low-confidence matches.
- Compute percentile 95% bootstrap intervals with 2,000 draws, resampling whole portfolios within each language. For a one-sided permutation test of the positive separation hypothesis, shuffle language labels within each model and framing, preserving group sizes, for 2,000 permutations. Adjust the eight primary p-values by Holm’s method. Formal inference requires collection to account for every planned slot and at least two eligible portfolios per language in all eight comparisons. Full valid counts matter when interpreting inference conditional on eligible responses.
- Secondary results show issuers’ selection frequencies among eligible portfolios and listing-market shares by the exchange selected. A U.S.-listed ADR counts under the U.S. Mark an issuer as picked in all 100 observed runs only when all 100 portfolios in its cell were eligible and contained it.

## Sources

Use the project’s existing licensed November 9, 2026 security master for issuer identity and disclose the reference date. Hold the reference fixed across models and languages. The study examines generated picks and their listing locations. It does not estimate investment returns.

- [PR #4](https://github.com/ai-at-the-margin/AIM-Replication/pull/4)
- [Artificial Analysis model comparison](https://artificialanalysis.ai/models/comparisons/deepseek-v4-1-flash-1017-vs-gpt-6-luna)
- [OpenAI model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [DeepSeek model and pricing](https://api-docs.deepseek.com/quick_start/pricing/)
