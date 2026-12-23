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

## Final status (2026-11-26)

Everything in the plan is built, tested and running in mock mode. `./run serve` starts the dashboard.

- 173 tests pass (`PYTHONPATH=. .venv/bin/python -m pytest tests -q`).
- Mock run: 87 supplier lines, 85 deals, 16 pass, 49 fail on the numbers, 20 skipped, 2 codes not found, 0 errors.
- Every dashboard page and action was exercised through the test client, and the main pages were checked in a browser.

Not verified, stated plainly:

- The Keepa adapter has not been run against the live API (no key). It is tested with a stand-in.
- The SP-API client has not been run against a live seller account.
- Sending through a real SMTP server has not been tried (no credentials). The guardrails are tested with a stand-in transport.
- The Docker image has not been built (the Docker daemon was not running).
- The fee tables have not been checked against Seller Central (see QUESTIONS_FOR_ALI.md, item 1).
- Pushed to a private GitHub repository later on request (workflow files held back; see DECISIONS 68).

## Update: deals page tidy-up and outreach on the deal

- Deals page simplified: slimmer summary strip, one filter row (search, category, supplier, sort) with the
  rest under "More filters", eight columns instead of nine, at most three warning chips per row, the
  colour key moved under the table.
- "Contact supplier" on each deal opens the supplier's outreach record inside the deal: status, contact
  details, draft buttons (item price-and-stock check, account request or follow-up, new price list), emails
  already written about that deal, notes, and for gated brands the distributors to ask for invoices.
- New email template `item_inquiry`, filled in with the item, its UPC and the suggested quantity.
- Emails drafted from a deal remember the deal. Existing databases get the two new columns on start.

## Update (2026-11-27): looks for deals every hour

- The dashboard runs the deal finder by itself every 60 minutes (Settings > Automatic runs; 15 to 1440
  minutes, or off). `./run watch` does the same without the dashboard.
- Before each automatic run, changed price lists in `pricelists/` with a matching mapping are imported;
  after it, the day's reports are rewritten.
- One run at a time (thread and file lock). Keepa lookups now finish before the database is written, and
  SQLite uses write-ahead logging, so the dashboard stays usable during long runs.
- Deals that start passing are marked New for 24 hours; the Deals page shows the next run time and links to
  the new deals. Dashboard times are now shown in local time instead of UTC.
- Settings shows the Keepa tokens the schedule will use against the smallest plan.
- `scripts/keep_running_mac.sh install` keeps the dashboard running from login (not installed).
- 186 tests pass. Checked on the running dashboard: the first automatic run started 20 seconds after
  launch (85 deals, 16 pass), and the next was shown due an hour later.

## Update (2026-11-30): review pass, now on Windows

- Set up and run on Windows 10 (Python 3.12, current package versions: FastAPI 0.165, pandas 3.0, keepa 1.6).
- Fixed: email drafts and new suppliers opened on "no longer exists" (save happened after the redirect).
- Fixed: a failed Keepa lookup deleted deals and their reviews; they are now kept and marked "Not refreshed".
- Fixed: saving a setting ran a full Keepa lookup; it now re-prices from stored data.
- Fixed: Windows text encoding (reports, email templates, config), sample file rewritten on first run,
  "sent by hand" emails sendable again, unused redirect helper removed, Docker now mounts `pricelists/`.
- Added `run.cmd` / `setup.cmd` for Windows.
- 196 tests pass. Every dashboard page and action exercised against the running server.
- Checked the Keepa adapter's calls against the installed `keepa` 1.6 package source (signatures, raw
  responses, token status). Still not run against the live API: no key yet.

## Update (2026-12-23): Keepa Pro uploads, self-prep ROI, bought per month

- **Keepa Pro exports.** They can be uploaded on Settings and become the market data when there is no API key.
  Supplier pages offer "Codes for Keepa" downloads.
  - Design: `docs/superpowers/specs/2026-12-23-keepa-upload-and-self-prep-design.md`.
- **Self-prep economics** on every deal, and a "Self-prep winners" tab.
- **Per-supplier "price includes shipping"**, on for Qogita.
- **Deals table:** ROI is the default sort, and there is a sortable "Bought / month" column with a filter.
- **Tests:** 229 pass.
- **Checked on a copy of the real database:**
  - All 24,157 Qogita codes come out as 3 download files.
  - One uploaded row for the JM Solution snail mask switched the app to upload mode.
  - A run over all 24,157 items took 0.6 s.
  - The mask came out at 28% ROI with a prep center (fail) and 48.5% self-prepped (a self-prep winner).
- **Not verified yet:**
  - Keepa's real export column names. The reader matches columns by pattern and still has to be checked against
    a real export.
  - Whether Product Viewer accepts UPC/EAN lists.
