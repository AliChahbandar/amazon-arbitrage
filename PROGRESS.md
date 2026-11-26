# PROGRESS

Build log for the Amazon Arbitrage Agent. Newest status at the bottom of each section.

## Plan

| # | Milestone | Status |
|---|-----------|--------|
| 1 | Research: 2026 FBA fees, peak fees, fuel surcharge, storage, placement, referral fees, toy holiday rules | done |
| 2 | Research: prep centers (published pricing), wholesalers/distributors, Keepa API shape | done |
| 3 | Project scaffold: pyproject, venv, git, `.env.example`, config YAMLs with source URL + checked date | done |
| 4 | Fee engine (`arb/fees.py`): size tiers, price bands, peak cards, fuel surcharge, storage, placement, referral | done |
| 5 | Margin engine (`arb/margin.py`): full breakdown, base / today / pessimistic / FBM scenarios, prep-center costs | done |
| 6 | Keepa decoding + market model, pack-size math | done |
| 7 | Sources: mock (60+ products), Keepa (token-aware queue), SP-API stub, distributor importer, watchlist, deal feeds | done |
| 8 | Scoring, filters, flags, buy quantity, pipeline, SQLite models | done |
| 9 | Order planner, category comparison report, CLI (`run`, `import-distributor`, `check`, `report`, `fees-check`, `doctor`, `serve`) | done |
| 10 | Dashboard: login, deals, quick check, categories, prep centers, planner, suppliers + outreach CRM, settings, getting started | done |
| 11 | Outreach: supplier seed DB, brand-to-distributor lookup, email templates, click-to-send SMTP with CAN-SPAM guardrails | done |
| 12 | Tests (fee math, margin, pack size, Keepa decoding, filters, importer, templating, auth, web smoke) | done |
| 13 | Docs: README + morning checklist, DECISIONS, QUESTIONS_FOR_ALI, docs/SOURCES.md, docs/DEPLOY.md, docs/SPAPI_SETUP.md, Dockerfile, optional scheduling | done |

## Research notes (2026-11-26)

- Amazon's own Seller Central fee pages are JavaScript shells to automated readers, so the rate cards were
  taken from third-party transcriptions that agree with each other row for row (amzprep.com and
  sellerguards.com for standard sizes). Every card in `config/fees.yaml` carries
  `verified_against_amazon: false` until Ali checks it against Seller Central. See DECISIONS.md.
- Referral fees, the Professional plan fee and the Individual per-item fee were read from Amazon's own
  `sell.amazon.com/pricing`.
- Toy holiday FBM thresholds for 2026 could not be confirmed from an Amazon page; the encoded numbers are
  the long-standing ones (2024-2025 guides) and are flagged unverified in the app.
- Prep centers: 6 read from the company's own pricing page, 2 relayed by a directory, 3 more listed from a
  directory only. Each record says which.
