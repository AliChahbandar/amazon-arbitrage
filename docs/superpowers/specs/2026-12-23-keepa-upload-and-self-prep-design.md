# Keepa Pro upload and self-prep ROI: design

Date: 2026-12-23. Status: approved and built (the user asked to build it and push). The parser is still to be
checked against a real Keepa export.

## Why

KeyStoneSellers (two partners, first products) wants Keepa data without paying €49 a month for the API.
Keepa Pro, the €29-a-month website, has a Product Viewer that imports and exports lists in bulk, up to about
36,000 products a day ([keepa.com/data](https://keepa.com/data)). That is enough to scan the whole 24,157-item
Qogita catalog in one day, plus the new suppliers' price lists. Today the app only reads Keepa through the API.
Without a key it runs on built-in sample data.

The one good Qogita product found by hand, the JM Solution snail mask, only works when the team preps it
themselves: about 42–59% ROI self-prepped against 10–22% with a prep center. The app only counts prep-center
costs, so a full scan would hide items like it.

The user chose to show a self-prep ROI next to the prep-center ROI. They also said "we want to look for best roi
even with prep centers", so prep-center ROI stays the main measure.

## Goals

1. Upload Keepa Product Viewer exports. The app matches rows to every supplier's items by UPC, EAN or ASIN and
   runs the normal deal analysis: fees, ROI, quantity, flags and score.
2. Each supplier page has a download of its codes, ready to paste into Product Viewer.
3. Every deal shows self-prep profit and ROI next to the prep-center numbers. A filter finds the items that only
   work self-prepped.
4. The deals page leads with prep-center ROI, best first.
5. Added on request ("find products that are bought super often"): a "Bought / month" column (all sellers, from
   Keepa), sortable, with a "bought at least" filter.

## Non-goals

- No scraping or automating keepa.com. The Keepa step stays manual.
- No change to the Keepa API path. If `KEEPA_API_KEY` is set, the API is used and uploads are ignored.
- Self-prep does not decide pass/fail, score or quantity. Those stay prep-center based.
- No SP-API work.

## Anti-goals

- Sample deals mixed in with real upload-based deals.
- Old Keepa data that looks current.
- Self-prep numbers that leave out real costs. With a resale certificate they reproduce the earlier hand
  calculation for the JM mask: $4.80 landed against $4.82 by hand. Without one, the 7.5% Florida tax adds
  $0.31 a unit.

## Constraints

- **Unknowns:**
  - The exact Keepa export column names won't be known until the user sends a sample export.
  - Whether Product Viewer accepts UPC/EAN lists, and how many codes it takes per import, is unconfirmed.
  - Building starts once the sample arrives, and the parser is written against it.
- **Missing fields:** the export probably lacks live FBA offer counts and a hazmat flag, and may lack monthly
  sales. Every missing field must degrade gracefully.
- **Existing stack and patterns:**
  - Python, FastAPI, SQLite.
  - Uploads live under `data/uploads/`.
  - Columns are added by the automatic `ALTER TABLE ... ADD COLUMN` step in `arb/db.py`.
  - Tests go in `tests/` (pytest).

## Approaches considered

**Getting Keepa data in:**

- **Uploads become a market-data source (chosen).**
  - `get_market_source()` picks, in order: the Keepa API if a key is set, then the uploaded Keepa data if any
    exists, then sample data.
  - Manual and automatic runs work unchanged, and spend nothing.
- **A one-off "analyze this file" button that writes deals directly (rejected).**
  - The hourly run, still in sample mode, would mark those deals "Not refreshed" and mix in sample deals.
  - It would also duplicate the run's database logic.
- **Converting export rows into fake Keepa API product objects so `from_keepa` decodes them (rejected).**
  - Those objects hold compressed price-history arrays, so faking them is brittle.
  - Build `MarketData` straight from the columns instead. `analyze_market()` already takes `MarketData`.

**Self-prep (the user picked B):**

- A. Keep prep-center only. Rejected by the user.
- B. Add a self-prep ROI next to the prep-center ROI, with a filter. **Chosen.**
- A global switch between prep center and self-prep was not offered, because it hides the comparison.

## Design

### 1. Keepa upload

**Settings page, Market data section:**
- An "Upload Keepa export" input (.csv or .xlsx). Several files are allowed.
- It shows how many products are held, the dates of the newest and oldest uploads, and a list of uploads, each
  with a delete button.
- Upload cap: 50 MB. Keepa exports with many columns are large, and the price-list cap of 15 MB stays as is.

**Parsing:**
- **Headers:** a header-alias table, matched case-insensitively. It ignores emoji and extra spaces (for example
  "Buy Box 🚚: Current").
- **Fields:**
  - ASIN.
  - UPC and EAN lists (comma-separated).
  - Title, brand, root category.
  - Buy Box current, 90-day average, 90-day low and 90-day high. If these are missing, fall back to the New price
    columns with `price_source = "new"`.
  - Sales rank: current and 90-day average.
  - Bought in past month. If missing, estimate monthly sales from sales-rank drops over 30 days, the same way
    `from_keepa` does.
  - FBA offer count. If missing, use the total New offer count, which means more competitors and a safer share.
  - Amazon in-stock % over 90 days, if present.
  - Package length, width, height and weight, converted from the unit named in the header (cm, mm, g, kg, in, lb).
  - Number of items and package quantity.
  - Hazmat, if present. If absent, add a "Hazmat not checked" flag.
- **Values:** strip currency symbols and thousands separators. Treat blank and "-" as empty.
- **Unknown columns:** ignored.
- **Rejected uploads:** an upload with no ASIN column or no price column is refused with a message naming what is
  missing.

**Storage:**
- Table `keepa_uploads`: id, filename, rows, uploaded_at, uploaded_by.
- Table `keepa_snapshots`: asin (primary key), codes (JSON), market (`MarketData` JSON), captured_at, upload_id.
- A newer upload replaces older rows for the same ASIN.
- Raw files are kept under `data/uploads/keepa/`. Deleting an upload removes the rows it still owns.

**Matching:**
- Every UPC, EAN and ASIN maps to its ASIN. Leading zeros are ignored for matching, as in
  `KeepaSource._index`.
- When a code maps to several ASINs, keep the one with the highest monthly sales.

**Source and pipeline:**
- `KeepaUploadSource` has name `keepa_upload` and `is_mock = False`.
- `lookup(codes)` returns `{code: MarketData}`. `with_offers` is ignored.
- `status()` returns the product count and upload dates.
- The pipeline accepts either a raw Keepa product (API) or a `MarketData` (upload) and calls `analyze_market`
  directly for the latter. The builder picks the cleanest seam.

**Mode:**
- The sample-data banner and `ensure_sample_data()` apply only when there is neither an API key nor an upload.
- `run_pipeline` already drops sample suppliers and deals when the source is not mock.

**Staleness:**
- `MarketData.last_update` is the upload time.
- A new warning flag, "Keepa data N days old", appears past `keepa_upload_max_age_days` (default 7, in
  `rules.yaml`).
- Items on a price list but in no upload count as not found, and their existing deals get "Not refreshed", as
  today.

### 2. Codes for Keepa

- A "Codes for Keepa" button on each supplier page downloads a .txt file, one code per line. Codes are
  deduplicated and invalid ones skipped.
- Above a per-file cap (default 10,000, configurable, to be set from Product Viewer's real limit), it offers
  Part 1, Part 2 and so on.
- An option, "Only codes with no Keepa data or data older than 7 days", saves Keepa quota on re-scans.

### 3. Self-prep ROI

**New block in `config/costs.yaml`:**

```yaml
self_prep:
  supplies_per_unit: 0.15   # labels, bags, boxes, tape (estimate)
  labor_per_unit: 0.0       # our own time; not counted unless set
  sales_tax_pct: 7.5        # Riverview, Hillsborough County FL; only used while has_resale_certificate is false
```

**Per-supplier "Price includes shipping to us" checkbox:**
- Stored as `suppliers.price_includes_shipping`. Set it on for Qogita, which ships to the door with duties
  included.
- When it is on, freight from the supplier is $0 in every scenario, prep center and self-prep alike. This also
  fixes Qogita's prep-center ROI, which currently counts about $0.30 a unit of freight it doesn't pay.
- When it is off, self-prep uses the same supplier freight estimate as today, shipped to our address instead.

**Economics:**
- A new `CostBreakdown` scenario `self_prep` at the 90-day average price, the same price as base.
  - Prep fees = supplies + labor.
  - Freight in follows the rule above.
  - Shipping to Amazon uses the same partnered-carrier rate as today.
  - Placement, FBA fee, fuel, storage, referral, returns, defect buffer and seller plan are the same as base.
  - Sales tax uses `self_prep.sales_tax_pct` only while `has_resale_certificate` is false.
- `DealEconomics` gains `self_prep`.
- Self-prep never appears as the "cheapest prep center" suggestion.

**Deal storage:**
- New `deals` columns: `self_prep_profit`, `self_prep_roi_pct`, `self_prep_pass` (bool).
- `self_prep_pass` is true when the deal clears min ROI and min profit with self-prep economics and every non-money
  rule passes.
- `rescore_deals()` fills them as well.

**Deals page:**
- A "Self-prep ROI" column next to ROI, sortable.
- A new status tab, "Self-prep winners": deals that are not "pass" but have `self_prep_pass`.
- The default sort changes from net profit to ROI (prep center), highest first.

**Deal detail:**
- A self-prep column in the cost breakdown, next to base, today, pessimistic and FBM, with the note "Your own time
  isn't counted."

## Left to the builder

- The exact header-alias table, taken from the user's sample export.
- The pipeline seam for `MarketData` versus raw Keepa products.
- Exact template placement within the existing pages.

## Calls made without the user (check these)

- Uploads live on the Settings page and are global, not per supplier.
- Data counts as out of date after 7 days.
- Self-prep supplies cost $0.15 a unit, the same estimate as the earlier hand calculation, and the team's own time
  costs $0.
- A per-supplier "price includes shipping" checkbox, on for Qogita.
- The deals page sorts by ROI by default instead of net profit.
- When the FBA seller count is missing, the total seller count is used.

## Before building

- The user confirms that Product Viewer accepts UPC/EAN lists.
- The user saves one exported file to `D:\KeyStoneSellers\`, to set the column table and the per-file code cap.
