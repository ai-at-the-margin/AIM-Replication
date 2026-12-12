# English and Mandarin stock selection study

This Stage A study measures whether two portfolios share more issuers when a prompt is repeated in the same language than when it switches between English and Mandarin. It uses GPT-6 Luna and DeepSeek V4.1 Flash 1017 across four matched prompt levels, with 100 calls per model, language, and prompt level. Web search is off. The [protocol](protocol-v2.md) defines the primary comparison and the L4 follow-up.

## Reproduce the frozen plan

Run these commands from the repository root in a Python 3.11 or newer environment. The detached checkout supplies the exact planner and providers used in the study. The wrapper, configuration, and dashboard live on the contribution branch. [PR #4](https://github.com/ai-at-the-margin/AIM-Replication/pull/4)

```sh
git fetch https://github.com/ai-at-the-margin/AIM-Replication.git refs/pull/4/head
git worktree add --detach experiments/language-study/.aim-source db8cd76ebcfb814c00b2f207eca9168a8a3c4d9b
python -m pip install -e experiments/language-study/.aim-source
python experiments/language-study/study.py prepare
```

Set `AIM_LANGUAGE_SOURCE` to reuse an existing clean checkout at the pinned commit. `prepare` verifies the configuration and ordered call checksum, saves the full manifest under `data/study-v2/processed/`, and creates the study and smoke dry runs. It also renders the local [dashboard](dashboard/index.html) from the records available on disk.

## Optional live collection

Set `AIM_OPENAI_API_KEY` and `AIM_DEEPSEEK_API_KEY` in the environment or in the local repository-root `.env`. `access` checks provider availability without sending inference requests.

```sh
python experiments/language-study/study.py access
python experiments/language-study/collect_funded.py --openai-usd 10 --deepseek-usd 4.60 --plan
```

Adjust the two provider limits to your own budget. Removing `--plan` starts paid collection. The guards use token-based estimates, with DeepSeek priced at peak rates. The study saves each raw response and its call ID for resuming. The dry run assumes 2,000 output tokens per call. Use a small paid smoke run to estimate reasoning usage before collecting the full study.

```sh
python experiments/language-study/study.py collect --smoke --max-cost-usd 0.15
python experiments/language-study/study.py report --smoke
```

## Resolve and review results locally

Use an authorized copy of the November 9, 2026 issuer reference. Put `security_master.parquet` and its `security_master.json` metadata in the study’s local `data/reference/` directory or point `AIM_LANGUAGE_REFERENCE_DIR` to their directory. Then parse, resolve, and rebuild the dashboard.

```sh
python experiments/language-study/study.py report
python experiments/language-study/l4_supplement.py --plan
```

After the main study is complete, `l4_supplement.py` sends paid requests at the original settings to reach 100 eligible portfolios per L4 condition. The dashboard shows the combined sample by default and offers **Original 100 attempts** for the initial study and its statistical tests. Use `l4_supplement.py --report` to rebuild the combined dashboard from saved records offline.

The dashboard opens from `dashboard/index.html` and loads the generated `dashboard/snapshot.js`. The data directory, source worktree, and generated snapshot are ignored. Consult the repository’s WRDS terms before sharing derived results outside the project. [Build brief](../../BUILD_BRIEF.md)
