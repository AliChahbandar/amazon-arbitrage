# Arbitrage desk

A deal finder and supplier-outreach system for an Amazon FBA wholesale business. It takes supplier price
lists, looks each product up on Amazon, and ranks the deals by **true net profit, margin and ROI after
every cost**: referral fee, FBA fee, fuel surcharge, inbound placement, freight, prep center, storage,
returns, and the seller plan.

It never buys, lists, ships or emails on its own. Purchases are yours to place; an email leaves only when
one of you clicks Send on that one draft.

---

## Morning checklist for Ali

### 1. Open the dashboard (2 minutes)

```bash
cd "/Users/alichahbandar/Desktop/amazon arbitrage"
./run serve
```

Then open <http://127.0.0.1:8000>. Two accounts exist: **ali** and **partner**. Their passwords were
generated for you and are in the `.env` file in this folder (`USER1_PASSWORD` and `USER2_PASSWORD`).
Change both under Settings, then delete those two lines from `.env`.

Every number comes from real data. Until a Keepa key is in `.env` the app has no Amazon prices, so it shows
no deals and a yellow bar on every page says why. It never fills in invented numbers. (The test suite uses
built-in sample data through `ARB_FORCE_MOCK=true`; leave that `false`.)

### 2. What got built

| Area | What it does |
|---|---|
| Deals | Sortable table led by net profit, margin and ROI. Every row has a bar showing where the sale price goes and an expandable line-by-line breakdown in four scenarios: 90-day average, today, pessimistic, and FBM. Filter by category, supplier, review status and an optional spend limit. Approve, watch or reject, with your name recorded. **Contact supplier** on a deal opens that supplier's outreach record right there: status, drafts for an item price-and-stock check, account request or follow-up, notes, and for gated brands the distributors to ask for invoices. |
| Quick check | Paste a UPC or ASIN and a cost, get the full breakdown at once. |
| Order planner | Type an amount, see the best way to spend it: one deal or several, with total spend, expected profit, ROI, margin, pessimistic profit and weeks to sell. Notes the risk when one item takes most of the money. |
| Categories | Ranks categories by net margin, ROI, sell-through speed and gating difficulty. Includes the toy holiday rules. |
| Prep centers | 9 US prep centers priced from their own websites (re-checked 2026-12-01) plus 5 quote-only, cost per unit at your volume, default selection, cheapest-versus-default comparison. |
| Suppliers and outreach | 36 real wholesalers and distributors, a brand-to-distributor lookup for gated brands, a CRM (status, notes, follow-ups, price lists), five email templates, and click-to-send with CAN-SPAM guardrails. Upload a price list on a supplier's page and it goes straight into the deal finder. |
| Getting started | What wholesalers require, what you can get as sole proprietors today, when an LLC is worth it, and a shared checklist. |
| Automatic runs | While the dashboard is running, the deal finder re-checks every supplier item **every 60 minutes** by itself. Deals that start passing get a **New** chip for a day, and the Deals page shows when the next run is. Change the interval or turn it off under Settings > Automatic runs. It only looks: nothing is bought or emailed. |
| Settings | Business details, deal rules, costs, score weights, automatic runs, password. Validated before saving. |
| Activity | Who added notes, contacted suppliers, approved deals, changed settings. |
| Command line | `run`, `import-distributor`, `check`, `report`, `fees-check`, `doctor`, `serve`, `watch`. |

186 automated tests pass, including three fee and margin examples worked out by hand (a $7.99 deodorant,
a $19.99 detergent, a $14.99 toy at peak fees).

### 3. Accounts and keys to get, and where to paste them

Everything goes in `.env` in this folder. That file is git-ignored and is never committed.

| What | Where to get it | Line in `.env` |
|---|---|---|
| **Keepa API key** (needed for real data) | <https://keepa.com/#!api>. A paid data subscription; the smallest plan refills about 20 tokens a minute, which is enough to start. | `KEEPA_API_KEY=` |
| **Amazon seller account** | <https://sell.amazon.com>. Professional plan, $39.99 a month. | nothing to paste yet |
| **SP-API credentials** (later, optional) | After the seller account is live. Steps in `docs/SPAPI_SETUP.md`. Gives official fee estimates and tells you whether a listing is gated for your account. | `SPAPI_*`, then `SPAPI_ENABLED=true` |
| **Email (SMTP)** | Gmail: turn on 2-step verification, create an App Password, use `smtp.gmail.com`, port `587`. Any provider works. | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` |

After editing `.env`, stop the server (Ctrl+C) and run `./run serve` again. When the dashboard starts it removes
any sample suppliers and deals left from an older version.

### 4. Where to start

- **Prep center.** The default is **Ready Set Prep N Pack** (Helena, Montana): $1.25 a unit, no monthly
  minimum, $60 one-time registration, no sales tax state. It is the safe choice while volume is unknown.
  Look at **Urva Prep Center** (Newark, Delaware) next: $0.55 a unit for wholesale, but a $300 monthly
  minimum, so it is cheaper from about 240 units a month (full $0.55 rate from about 545), and it is
  close to the NJ/NY/PA and Midwest distributors. A 30 lb UPS Ground box from Easton, PA costs $34.83 to
  Delaware and $105.99 to Montana (ups.com quote, 2026-12-01), so freight can outweigh the prep fee.
  The Prep centers page recalculates this for any volume you type in.
- **Suppliers to contact first.** *EE Distribution* (toys; its own site says it ships to FBA warehouses,
  $250 first order). *Wholesale Pet* (its sign-up form has a marketplace-seller option). *Phillips Pet
  Food & Supplies*, *Norpro*, *Palko Services* and *Frontier Co-op* ask only for a tax ID and resale
  certificate. Skip *Southern Hobby* (physical stores only) and *Essendant* (winding down).
- **Before any email can be sent**, fill in Settings > Business details. The business name and postal
  address go in the footer of every email, so they must be real.

### 5. Top things to review

1. **`QUESTIONS_FOR_ALI.md`**, ranked by importance. The first three change the numbers.
2. **Check the fee tables against Seller Central once.** Amazon's fee pages could not be read
   automatically, so the fulfillment, storage and placement numbers come from third-party pages that
   agree with each other. Run `./run fees-check` to see the list. Details in `DECISIONS.md`.
3. **Toys bought today miss Christmas.** With a 23-day lead time, stock ordered on November 26 lands about
   December 19, after the estimated December 10 cutoff. Every toy is flagged, sales are estimated at
   off-season speed and the pessimistic case includes a 30% markdown. That is why almost no toy passes.
4. **`DECISIONS.md`** lists every judgment call with a one-line reason.
5. **Automatic runs need the dashboard running.** If you close `./run serve` or the Mac sleeps, nothing
   runs until it is back. To keep it running from login, run `scripts/keep_running_mac.sh install` once
   (`uninstall` removes it). With Keepa, hourly runs cost about 3 tokens per product code; Settings shows
   whether your plan covers it.

---

## Everyday use

```bash
./run doctor                      # is everything set up?
./run serve                       # dashboard at http://127.0.0.1:8000, looks for deals every hour
./run watch                       # the hourly deal finder without the dashboard (servers)
./run run                         # analyse every imported price list, store the deals
./run check 012345678905 4.25     # one product: UPC or ASIN, and your cost
./run report                      # write deals.csv, categories.csv, summary.md to data/reports/
./run fees-check                  # which fee numbers still need a human check
./run import-distributor list.xlsx --supplier "Acme Wholesale" --save-mapping acme
./run set-password ali            # reset a dashboard password
```

`./run` uses the virtualenv in `.venv`. If that folder is missing (new machine), run `./setup.sh` first.

**On Windows** (PowerShell or Command Prompt), use `run.cmd` and `setup.cmd` instead: `.\setup.cmd` once,
then `.\run.cmd serve`, `.\run.cmd doctor` and so on, with the same commands as above.

### Importing a supplier price list

Easiest: open the supplier in the dashboard, upload the CSV or Excel file under "Price lists", then press
"Run the deal finder".

Each supplier has one saved column mapping in `config/mappings/<name>.yaml`. The importer can guess the
mapping from the file's headers; `--save-mapping NAME` saves the guess so you can correct it. Copy
`config/mappings/_template.yaml` to write one by hand. A row with a bad UPC or a missing cost is skipped
and listed with its row number; it never stops the import.

### Keepa data without the API (Keepa Pro website)

No `KEEPA_API_KEY`? Use a Keepa Pro export instead (Keepa Pro's Product Viewer handles about 36,000 products a day):

1. On a supplier's page, click **Codes for Keepa**. Big lists come in parts of 10,000.
2. In Product Viewer, choose the **UPC / EAN / GTIN** tab, paste one part and press **Load List** (5,000 at a
   time loads noticeably faster than 10,000). Export the table as CSV or Excel with all active columns. Keep these columns
   visible: Buy Box current and 90 days avg., Sales Rank, Bought in past month, offer counts, ASIN, Product
   Codes (UPC and EAN) and the package size and weight.
3. Upload the file on **Settings > Keepa data uploaded by hand**, then press "Run the deal finder".

Once any upload exists and there is no API key, the app uses the uploaded data. The
newest upload wins for each product. Deals built on data older than 7 days get a "Keepa data N days old"
flag. An API key, if one is added later, takes over.

### Self-prep and bought per month

- **Self-prep ROI.** Every deal also shows what it makes if we label and ship to Amazon ourselves, with no
  prep-center fee: supplies $0.15 a unit, our time not counted. Change both on Settings.
- **Self-prep winners tab.** It lists deals that fail with a prep center but pass when self-prepped.
- **Pass/fail stays on prep-center costs.**
- **"Price includes shipping to us"** on a supplier page (on for Qogita) sets freight from that supplier to $0.
- **The deals page sorts by ROI by default.**
- **Bought / month** (all sellers, from Keepa) can be sorted, and filtered under More filters.

### Watchlist

A CSV with columns `code,cost,notes` (UPC or ASIN). The test suite's sample one is `data/sample/watchlist.csv`.

### How the profit is worked out

```
net_profit = sale_price - unit_cost (pack-size adjusted)
  - referral_fee - fba_fee (tier, weight, price band, season)
  - fuel_surcharge - inbound_placement
  - freight_supplier_to_prep - prep_center_fees
  - shipping_prep_to_amazon - storage (by months to sell)
  - returns_reserve (2%, toys 4%) - seller_plan_allocation
  - sales tax on the purchase (only until we hold a resale certificate) - defect buffer
ROI = net_profit / landed_cost        margin = net_profit / sale_price
```

- **Sale price** is the 90-day average Buy Box. Today's price is shown beside it.
- **Pessimistic case**: the 90-day low, twice the time to sell, the high end of the placement fee and, for
  seasonal goods bought for the season, a post-season markdown.
- **Landed cost** is the cash that leaves before Amazon pays: product, sales tax, freight, prep, shipping to
  Amazon and the placement fee.
- **Filters**:
  - There is no dollar minimum per unit; only the percentages count. Every deal still has to stay
    profitable in the pessimistic case.
  - Normal deals also need 25% ROI and a 12% margin.
  - Fast sellers (1,000+ bought a month across all sellers, from Keepa) need only 20% ROI and a 10% margin.
    Passing that way adds a "Passes on the fast-seller bar" note.
  - All of these are on Settings. Margin and ROI are linked: a 15% margin alone blocks almost every deal under
    about 26% ROI, so lowering one without the other changes little.
- **Skips**: listings are skipped when Amazon was in stock more than 30% of the last 90 days, when there are
  more than 15 FBA offers, or when the price is more than 15% below its 90-day average.
- **Flags** warn without hiding the deal: hazmat, gated brand, fuzzy match, unclear pack size, seasonal
  timing, expiration dated, missing dimensions.
- **Buy quantity**: my share of sales = monthly sales / (FBA offers + 1); 6 to 8 weeks of stock, in whole
  supplier cases, never below the supplier minimum. No spending cap unless the spend filter is turned on.
- **Score (0 to 100)**: net margin 30, ROI 30, velocity 15, competition 12.5, price stability 12.5.
  Change the weights under Settings.

### Where every number lives

| File | Contents |
|---|---|
| `config/fees.yaml` | Amazon fees: size tiers, three fulfillment rate cards (2026 non-peak, holiday peak, estimated 2027), fuel surcharge, storage, inbound placement. Each block has a source URL and the date checked. |
| `config/categories.yaml` | Categories: referral fee, returns reserve, seasonality, gating notes, toy holiday rules. |
| `config/prep_centers.yaml` | Prep center pricing with source and date. |
| `config/costs.yaml` | Our own assumptions: freight, lead times, reserves, default prep center. |
| `config/rules.yaml` | Automatic-run interval, filters, flags, quantity rules, score weights. |
| `config/suppliers_seed.yaml`, `config/brand_distributors.yaml` | Supplier database and the gated-brand lookup. |
| `config/email_templates/` | The four email templates. |

Nothing about fees or costs is hard-coded.

### Automatic runs (every hour)

While `./run serve` is running, the deal finder runs by itself every 60 minutes (20 seconds after start if
the last run is older than that). Each automatic run:

1. imports any price list saved in `pricelists/` as `NAME.csv` or `NAME.xlsx` that is new or changed, using
   `config/mappings/NAME.yaml` (the supplier name comes from the mapping),
2. re-checks every supplier item on Keepa and recalculates every deal,
3. rewrites today's reports in `data/reports/`.

If an item cannot be looked up in a run (Keepa down or out of tokens), its deal keeps its last numbers and
your review, with a **Not refreshed** warning, instead of disappearing. Saving a setting re-prices the deals
from the market data already stored; it does not look anything up on Keepa again.

Pressing "Run the deal finder" restarts the clock. Only one run happens at a time; if one is still going,
the next waits. Deals that start passing are marked **New** for 24 hours, and "N new in the last day" on
the Deals page filters to them.

- **Interval or off:** Settings > Automatic runs (15 to 1440 minutes), or `schedule:` in `config/rules.yaml`.
- **Keep it running:** `scripts/keep_running_mac.sh install` starts the dashboard at login and restarts it
  if it stops (log in `data/dashboard.log`). A sleeping Mac runs nothing; for around-the-clock runs, host
  it (`docs/DEPLOY.md`).
- **Without the dashboard:** `./run watch`.
- **Keepa tokens:** about 3 per product code per run. The smallest plan (about 20 tokens a minute) covers
  roughly 400 codes at once an hour. With more, runs wait for tokens and take longer; they do not fail.

`scripts/daily_run.sh` (cron) and `.github/workflows/daily-run.yml` still work if you prefer a fixed daily
run instead.

### Tests

```bash
PYTHONPATH=. .venv/bin/python -m pytest tests -q
```

Tests use a pinned copy of the config in `tests/fixtures/config`, so editing fees or rules from the
dashboard does not break the hand-checked examples. When you correct a fee in `config/fees.yaml`, copy the
file to `tests/fixtures/config/` and update the expected numbers in `tests/test_fees.py`.

### Hosting it later

See `docs/DEPLOY.md`. A `Dockerfile` and `docker-compose.yml` (with automatic HTTPS) are included. Every
page is behind login.

### Project layout

```
arb/
  fees.py          Amazon fee engine          margin.py     per-unit profit, scenarios
  prep.py          prep center costs          packsize.py   pack-size math
  keepa_decode.py  Keepa time and price decoding            market.py  listing snapshot
  scoring.py       filters, flags, quantity, score          pipeline.py  the run
  planner.py       order planner              reports.py    category comparison, exports
  scheduler.py     automatic runs (every hour by default)
  sources/         keepa, mock (sample data), spapi, distributor importer, watchlist, feeds
  outreach/        email templates, click-to-send mailer
  web/             dashboard (FastAPI, Jinja, HTMX)
  cli.py           the ./run commands
config/            every fee, cost and rule
docs/              SOURCES.md, DEPLOY.md, SPAPI_SETUP.md
tests/             186 tests
```
