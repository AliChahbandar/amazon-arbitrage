# Data sources: what is built and what was skipped

Rule for every source: official APIs and permitted data only. No scraping behind logins, no CAPTCHA or
bot-protection bypass, robots.txt respected, everything rate-limited. Checked 2026-11-26.

## Built

| Source | Adapter | State | Notes |
|---|---|---|---|
| **Keepa API** | `arb/sources/keepa_source.py` | On when `KEEPA_API_KEY` is set | Primary source. Official `keepa` Python package. Lookup by ASIN or UPC/EAN, 100 per batch. Token-aware queue: checks the token bucket before each batch and waits for the refill instead of failing. `stats=90` and the Buy Box on the first pass; `offers` (6 tokens per 10 offers) only for deals that already pass the cheaper filters. Times decoded as minutes since 2011-01-01, prices as integer cents (`arb/keepa_decode.py`). **Tested with a stand-in, not yet against the live API.** |
| **Amazon SP-API** | `arb/sources/spapi.py` | Off (`SPAPI_ENABLED=false`) | Product Fees `getMyFeesEstimates` (20 per batch, throttled to one request every 2.1 s) for official fees, falling back to the config model on any failure. Listings Restrictions for gating. Setup in `docs/SPAPI_SETUP.md`. |
| **Distributor price lists** | `arb/sources/distributor.py` | On | CSV and XLSX. One saved column mapping per supplier in `config/mappings/`. Headers can be guessed. Bad rows are skipped with a reason. |
| **Watchlist** | `arb/sources/watchlist.py` | On | CSV of UPC/ASIN and known cost. |
| **Permitted product feeds** | `arb/sources/feeds.py` | Off until a URL is added to `config/feeds.yaml` | Generic CSV/JSON feed reader for a URL a supplier or affiliate network has given you. Checks robots.txt, identifies itself, rate-limits, stops on 401/403/429. |
| **Sample data** | `arb/sources/mock.py`, `mock_data.py` | Only when `ARB_FORCE_MOCK=true` (the test suite). Never a fallback for a missing key. | 80 invented products in raw Keepa format across all six categories, four supplier price lists, a watchlist. |

## Skipped, and why

| Source | Why it was skipped |
|---|---|
| Scraping Amazon product or offer pages | Against Amazon's terms and behind bot protection. Keepa and SP-API cover the same data properly. |
| Scraping Walmart, Target, Costco, Sam's Club, BJ's and other retailer sites | Their terms forbid automated collection and they use bot protection. |
| Walmart Marketplace / Affiliate API | Open only to approved sellers or affiliates. If you are approved, its item feed can be added to `config/feeds.yaml`. |
| Target, Best Buy, Kohl's product APIs | No open API for price and stock (Best Buy's is for approved developers and is electronics, outside our categories). |
| Wholesale portals behind login (Faire, Qogita, Wholesale Pet, distributor B2B portals) | Logging in with a script is scraping behind a login. Download their price list by hand and use the importer. |
| Faire API | Exists for brands, not for retailers. |
| Deal aggregators and forums (Slickdeals, deal blogs, RSS deal feeds) | Terms forbid commercial reuse, and retail one-off deals do not suit a case-pack wholesale model. |
| Liquidation marketplaces (B-Stock, Liquidation.com, Direct Liquidation) | Auction lots behind login, with manifests rather than steady supply. Their invoices rarely work for ungating. |
| Supplier directories (Wholesale Central, SaleHoo, Worldwide Brands) | Directories of companies, not price data; some are paid. Useful by hand for finding suppliers. |
| Google Shopping / price comparison APIs | Content API is for merchants uploading their own catalog; there is no permitted read API for others' prices. |
| Amazon Product Advertising API | Requires an Associates account with qualifying sales, and its terms limit the data to driving traffic to Amazon. |

## Adding a feed later

If a supplier gives you a price-file URL, or an affiliate network approves you for a retailer's product
feed, add it to `config/feeds.yaml`:

```yaml
feeds:
  - name: Acme Wholesale daily feed
    enabled: true
    url: https://example.com/feeds/products.csv
    format: csv
    min_seconds_between_requests: 10
    columns: {code: upc, cost: wholesale_price, title: name, brand: brand}
```

## Research sources used for the config

| Topic | Source | Notes |
|---|---|---|
| Referral fees, plan fees | sell.amazon.com/pricing | Amazon's own page |
| FBA fulfillment rate card 2026 | amzprep.com/amazon-fba-fees, sellerguards.com/amazon-fba-fulfillment-fees.html | Agree on all 21 standard-size rows |
| Holiday peak rates | amzprep.com/holiday-peak-fulfillment-fees | Full peak table |
| Fuel and logistics surcharge | supplychaindive.com, Bloomberg, Digital Commerce 360 | News reports of Amazon's April 2 announcement |
| Storage, aged inventory, inbound placement | prepvia.com/blogs/amazon-fba-fee-changes-2026 | |
| 2027 changes | amzprep.com, forceget.com | Headlines only |
| Toy holiday rules | myamazonguy.com (2024-2025), kamranshahzad.com (2026), Amazon seller forums BFCM 2026 checklist | 2026 thresholds not confirmed by Amazon |
| Prep centers | Each company's own pricing page where readable; fbaprepfinder.com otherwise | Marked per center |
| Suppliers | Each company's own site | Marked per supplier |
