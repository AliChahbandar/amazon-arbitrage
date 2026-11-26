# Amazon Arbitrage Agent: Claude Code Build Prompt (v2)

You are building a complete deal-finding and supplier-outreach system for me (Ali). I'm starting an Amazon FBA business. I buy brand-name and high-margin products online from wholesalers, distributors and bulk deals, send them through a third-party prep center, and sell them on Amazon with FBA.

**I will be asleep while you work. Do not stop to ask me anything.** At every fork, pick the most reasonable option, log it with a one-line reason in `DECISIONS.md`, and keep going. Put anything you truly need from me in `QUESTIONS_FOR_ALI.md`, and build around it with placeholders or mocks so nothing blocks. By the end, everything should run end to end on sample data and switch to real data as soon as I add API keys.

## 1. Core principle: margin first

The whole system is built around **true net margin and ROI after every cost**. Every screen, report, filter and ranking leads with net profit per unit, net margin %, ROI %, and the pessimistic-scenario profit. Never show a deal without its full cost breakdown. Revenue and price spreads alone are never treated as wins.

## 2. Product categories

Don't limit the system to household items. Support configurable categories, each with its own referral-fee rate, typical size tier and seasonality. Start with:

- **Toys and games**, with strong Q4 seasonality. Research and encode Amazon's current holiday selling rules for toys, including any restrictions on new sellers, and flag them.
- **Kitchen and home** (utensils, storage, small gadgets)
- **Health, beauty and personal care** (deodorant, shampoo, soap, body wash)
- **Household and cleaning** (detergent and similar)
- **Grocery and pet supplies**, flagged as often gated with expiration-date prep rules

Add a **category comparison report** that ranks categories by average net margin, ROI, sell-through speed and gating difficulty across all deals found, so I can see where the money is.

## 3. Hard rules

- **Never buy, list, ship, or send any email on its own.** Purchases and outreach always need my click.
- **Use only official APIs and permitted data:** Keepa API, Amazon SP-API, distributor files I provide, and retailer APIs or feeds whose terms allow it. Don't scrape behind logins, don't bypass CAPTCHAs or bot protection, respect robots.txt, and rate-limit everything. Log any skipped source in `DECISIONS.md`.
- **Keys go in `.env` (git-ignored)**, with a `.env.example`.
- **Every fee and cost is config, not code**, with its source URL and the date you checked it.

## 4. Data sources (pluggable adapters in `sources/`)

- **Keepa API (primary).** Use the official `keepa` Python package. Look up by ASIN or UPC/EAN, up to 100 per batch. Keepa uses tokens that refill per minute, and options like `stats`, `buybox` and `offers` cost extra. Build a token-aware queue that waits instead of failing, and request `offers` only for deals that already pass the cheaper filters. Decode times as minutes since 2011-01-01 and prices as integer cents.
- **Amazon SP-API (stubbed and off until my seller account is live).** Use the Product Fees API (`getMyFeesEstimates`, up to 20 per batch, throttled) for official fees, falling back to the config model. Use Listings Restrictions to check gating. Document setup in the README.
- **Distributor price-list importer** for CSV/XLSX, with one saved column-mapping YAML per supplier (UPC, title, brand, case pack, case cost, MOQ).
- **Watchlist** file of UPCs/ASINs and known costs.
- **Online deal sources.** Research legitimate APIs and feeds for wholesale and retail deals. Build what's allowed, and document what you built and skipped in `docs/SOURCES.md`.

## 5. Full cost and margin model

Research current numbers before writing `config/fees.yaml`. Known as of late 2026, to verify:

- 2026 FBA fulfillment fees vary by **size tier, weight and price band** (under $10, $10 to $50, over $50).
- There's a **3.5% fuel and logistics surcharge** on fulfillment fees since April 17, 2026.
- **Holiday peak fees** run October 15, 2026 to January 14, 2027.
- **Storage fees** are much higher in October to December. Model them by expected months to sell.
- **Referral fees** vary by category. Encode each category's rate and thresholds.
- **Amazon ended its own US prep and labeling on January 1, 2026**, so a third-party prep center is required. Also model inbound placement fees and a defect-risk buffer.

**Prep centers.** Research at least 8 real US prep centers and record their published pricing in `config/prep_centers.yaml`: per-unit labeling fee (typically about $0.50 to $1.50), bagging or bundling extras, receiving fees, storage, minimums, monthly fees, and location. Note whether a sales-tax-free state applies. Let me pick a default prep center, and show the profit for each deal using that center's real rates, plus a comparison of the cheapest vs the default.

**Per-unit profit:**

```
net_profit = sale_price - unit_cost (pack-size adjusted)
  - referral_fee - fba_fee (tier, weight, price band, season)
  - fuel_surcharge - inbound_placement
  - freight_supplier_to_prep - prep_center_fees
  - shipping_prep_to_amazon - storage (by months to sell)
  - returns_reserve (default 2%, toys 4%) - seller_plan_allocation
ROI = net_profit / landed_cost;  margin = net_profit / sale_price
```

Use the 90-day average Buy Box price by default, and show today's price too. Run a **pessimistic scenario** (90-day low, 2x time to sell, and for seasonal items, assume a post-season markdown). Add an FBM comparison column as well.

## 6. Scoring and filters (`config/rules.yaml`)

Defaults: net profit of at least $2.00 per unit, ROI of at least 30%, net margin of at least 15%, and still profitable in the pessimistic case. Skip listings where Amazon itself was in stock more than 30% of the last 90 days, with more than 15 FBA offers, or with a 90-day price drop over 15%. Flag (don't skip) hazmat, gated brands (P&G, Unilever, Henkel and similar, plus major toy brands), fuzzy matches, pack-size ambiguity, and seasonal timing risk, such as toys that can't reach Amazon before the holiday peak ends.

**Buy quantity:** my share of sales = estimated monthly sales ÷ (FBA offers + 1). Suggest 6 to 8 weeks of stock, capped by supplier MOQ, with no spending cap by default (the optional spend filter applies only if we turn it on).

**Score (0 to 100):** weight net margin and ROI most heavily, then velocity, competition and price stability. Document the weights.

## 7. Web dashboard (the "site")

Build a local web app with FastAPI and simple HTML/HTMX (no heavy frontend). It should have:

- **Deals page:** a sortable table led by net profit, margin and ROI, with expandable cost breakdowns and category filters.
- **Quick check:** paste a UPC/ASIN and a cost to get an instant full-profit breakdown.
- **Categories page:** the margin comparison by category.
- **Prep centers page:** the comparison table and default selection.
- **Suppliers and outreach:** see section 8.
- **Settings:** edit rules and costs with validation.

## 8. Wholesaler outreach (in the dashboard)

- **Supplier finder.** Research and seed a database of legitimate US wholesalers and authorized distributors for each category (company, website, category, contact page or email if publicly listed, MOQ, whether they accept Amazon resellers, and notes). Use only public business contact info.
- **Brand-to-distributor lookup.** For a gated brand, list the authorized distributors to contact for invoices that support ungating.
- **Outreach CRM.** Track statuses (not contacted, emailed, replied, application sent, approved, rejected), notes, follow-up dates and price lists received. Attach received price lists straight to the importer.
- **Email templates.** Write professional templates for a first inquiry (asking for an account application, price list and MOQ), a follow-up, a brand-authorization request, and a price-list request. Auto-fill them with my business details from settings.
- **Sending.** Draft emails in the app, and send only when I click Send. Use my own SMTP or Gmail settings from `.env`, include my real business name, address and an opt-out line, and make sure everything follows CAN-SPAM. Rate-limit sends, and remind me about follow-ups.
- Note in the app that I'll need a business entity, an EIN and a resale certificate, since most wholesalers ask for them.

## 9. Tech, structure and quality

Use Python 3.11+, SQLite with SQLAlchemy, pydantic, pandas, httpx (with retries), jinja2, FastAPI, and typer. The CLI needs `run`, `import-distributor`, `check`, `report`, `fees-check`, `doctor`, and `serve` (starts the dashboard). If no Keepa key is set, use **mock mode** with realistic sample data for 50+ products across all categories: good deals, thin-margin traps, Amazon-on-listing traps, pack-size mismatches and seasonal toys. Also include sample suppliers and prep centers.

Write tests for the fee and margin math (hand-checked examples: a $7.99 deodorant, a $19.99 detergent, a $14.99 toy at peak fees), pack-size math, Keepa decoding, filters, the importer, and email templating. All tests must pass. One bad row or failed API call must never stop a run. Commit to git after each milestone. Add optional daily scheduling through cron or GitHub Actions, off by default.

## Our setup, budget and users

- **Two users.** It's me and one business partner. Add simple, secure login (hashed passwords, sessions) with two accounts, created on first run from `.env`. Show who added notes, contacted suppliers or approved deals.
- **Hosting.** It runs locally on my computer first. The code lives in a GitHub repo, so never commit secrets or the database. Make it easy to deploy later on a cheap host with my own domain, with HTTPS, and include a Dockerfile and a short deploy guide in `docs/DEPLOY.md`. Because it may be public, keep every page behind login.
- **No fixed budget.** The goal is the best deals, period. Never cap spending or force splitting across items: if putting everything into one great deal is best, show that. Add an **optional spend filter** (presets: under $1,000, $3,000, $5,000, or custom, off by default) that hides deals whose minimum order exceeds it. Add an **Order planner** page where we can type an amount and see the best way to spend it, whether that's one deal or several. Include freight and prep fees, and show total spend, expected profit, ROI, margin, pessimistic-case profit, and how long the stock should take to sell. When one item takes most of the money, show a plain note about the risk (for example, a price drop or slow sales), but don't block it.
- **Business status.** We'll open an Amazon seller account soon but **have no LLC yet**. Add a "Getting started" checklist page explaining what wholesalers usually require (EIN, resale certificate, business license), what we can get as sole proprietors right now, and when an LLC becomes worth it. Mark which suppliers in the database will work with sole proprietors. In outreach emails, use the business name from settings, which can be our own names for now.

## 10. How to work and finish

1. Write a plan in `PROGRESS.md`, then research fees, prep centers, suppliers, and toy holiday rules first.
2. When something is unclear, take the conservative option (higher costs, stricter filters) and log it.
3. Finish only when everything is built, tested and running in mock mode, with the dashboard working at `serve`.
4. Add a **"Morning checklist for Ali"** to the README: what got built, how to open the dashboard, which accounts and keys to get (Keepa, Amazon seller account, SP-API, email SMTP) and where to paste them, which prep center and suppliers to look at first, and the top things to review. Rank `QUESTIONS_FOR_ALI.md` by importance.

If you finish early, polish the dashboard, add more realistic sample data, and harden the error handling.
