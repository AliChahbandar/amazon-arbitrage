# DECISIONS

Every fork where I chose without asking, with a one-line reason. Where something was unclear I took the
conservative option (higher costs, stricter filters). Dated 2026-11-26.

## Fees and data quality

| # | Decision | Reason |
|---|---|---|
| 1 | Fulfillment, storage and placement tables were transcribed from third-party pages (amzprep.com, sellerguards.com, prepvia.com) and marked `verified_against_amazon: false`. | Amazon's Seller Central fee pages return an empty shell to automated readers. The standard-size tables agree row for row across two sources. |
| 2 | Referral fees and plan fees were read from Amazon's own `sell.amazon.com/pricing` and marked verified. | The only Amazon page that could be read. |
| 3 | The 2027 card (from Jan 15, 2027) is the 2026 non-peak card plus the announced per-band increases, flagged `estimated`. | Only the headline increases were published; stock bought now sells into that period, so ignoring it would understate costs. |
| 4 | Large-standard under-$10 increase for 2027 assumed equal to the $10-$50 figure ($0.12); bulky tiers assumed +$0.19. | Not published; the average increase is the least-wrong placeholder. |
| 5 | Bulky and extra-large figures use the price-band version (amzprep, forceget), not sellerguards' single column. | sellerguards says its bulky rows are not updated for 2026. |
| 6 | Small bulky limits set to 37 x 28 x 20 in, 50 lb; flagged unverified. | Sources disagree; this matches the announcement as best it can be reconstructed. |
| 7 | Large standard is billed on the greater of unit and dimensional weight (L x W x H / 139); small standard on unit weight. | Sources conflict; the greater-of rule is the higher-cost reading. |
| 8 | The 3.5% fuel and logistics surcharge is applied from Apr 17, 2026 with no end date, on top of peak rates. | Amazon gave no end date; no report of it being lifted. |
| 9 | Inbound placement uses "minimal shipment splits": the middle of the published range for the base case, the top for the pessimistic case. | The fee depends on destination region, which is unknown until a shipment is created. |
| 10 | Low-inventory-level fee and returns processing fee are shown as notes, not charged per unit. | They depend on our own stock level and return rate; the returns reserve covers the second. |
| 11 | Each fee is rounded to the cent, half up. | Matches how a fee statement reads and keeps the hand-checked tests exact. |
| 12 | Peak dates Oct 15, 2026 to Jan 14, 2027 and peak storage Oct to Dec come from the rate cards' own date ranges. | Stated in the sources and in the build prompt. |

## Cost model

| # | Decision | Reason |
|---|---|---|
| 13 | The fulfillment fee is averaged over the weeks the stock is expected to sell in. | A batch that sells across Jan 15 pays two different cards; one date would be wrong for half of it. |
| 14 | Storage is integrated day by day against a straight-line sell-down, with a half-month minimum, and picks up the aged-inventory surcharge after 180 days. | "By expected months to sell" taken literally; Oct-Dec rates are three times higher so the dates matter. |
| 15 | Landed cost (the ROI denominator) = product + sales tax + freight in + prep + shipping to Amazon + placement fee. | That is the cash out before Amazon pays; selling fees come out of the sale. |
| 16 | Sales tax on purchases is charged until `has_resale_certificate` is turned on, at the prep center's state rate. | You have no resale certificate yet. It makes the no-sales-tax prep states matter, which is real. |
| 17 | Freight: $0.50/lb supplier to prep, $0.40/lb prep to Amazon, with small per-unit minimums. | No quotes yet; these are on the high side of typical ground rates. Marked as estimates. |
| 18 | Defect and damage buffer 1% of unit cost; returns reserve 2% (toys 4%) of sale price. | Buffer was asked for without a number; 1% is a common allowance. Reserves as specified. |
| 19 | The $39.99 plan fee is spread over 300 units a month. | A modest first-months volume; editable. |
| 20 | Lead time 23 days: 7 to the prep center, 4 prep, 7 to Amazon, 5 check-in. | Check-in is slow in peak; longer is the conservative side. |
| 21 | Pessimistic case uses the lowest of the 90-day low, the average and today's price. | Guards against a price that is already below its 90-day low. |
| 22 | FBM column assumes $4.25 + $1.10/lb shipping, $0.45 packaging, $0.75 handling. | Rough commercial ground rates; it is a comparison column, not a plan. |

## Prep centers

| # | Decision | Reason |
|---|---|---|
| 23 | Default prep center: Ready Set Prep N Pack (MT). | No monthly minimum and read from its own site; the safe choice while volume is unknown. Urva is cheaper per unit but bills a $300 minimum. |
| 24 | Monthly minimums, monthly fees and setup fees are spread per unit at the assumed volume (300 a month, setup over 12 months). | A $0.55 rate with a $300 minimum is really $1.00 a unit at 300 units. |
| 25 | A center whose unit minimum is above our volume is shown but never picked as "cheapest". | Dollan, McKenzie and Heroic need 400 to 1,000 units a month. |
| 26 | AMZ Prep's "$0.40" is marked a floor price and never picked as cheapest. | Its page says "starting at" for qualifying volume, with most extras quoted. |
| 27 | Every priced center is read from its own site (re-checked 2026-12-01; JavaScript-only pages in a real browser). Delaware Prep & Fulfillment and Prep Ninjas moved to quote-only. | Neither has a site of its own, and directories now say both quote per account, so the directory figures could not be confirmed. Any center read from a directory is still labelled "directory rates". |
| 28 | State sales tax uses base state rates only. | Local rates vary by address; base rate is enough to compare states. |

## Matching, filters and scoring

| # | Decision | Reason |
|---|---|---|
| 29 | "90-day price drop" = how far today's Buy Box is below its 90-day average. | Comparing to the 90-day high would flag every item that once spiked. |
| 30 | FBA offer count uses Keepa's live FBA count when offers were requested, otherwise the count of all new offers. | Offers cost 6+ tokens each, so they are requested only for deals that already pass; the fallback overcounts, which is the strict side. |
| 31 | Monthly sales use Keepa's "bought in past month", else sales-rank drops in 30 days. | Both are lower bounds, so share-of-sales is not inflated. |
| 32 | "Capped by supplier MOQ" is read as a floor: quantity is 6 to 8 weeks of stock, raised to the MOQ when the MOQ is higher, with a flag. | An MOQ is a minimum; when it exceeds 8 weeks of stock you need to see that, not have it hidden. |
| 33 | Pack size: a title-stated multi-pack multiplies the cost. A catalog-only item count multiplies it too and is flagged unclear. If the supplier line names the same number, it is treated as the same pack. | Under-counting a multi-pack turns a loss into a fake profit; over-counting only hides a deal behind a flag. |
| 34 | Gated-brand matching is on the brand field, or the first word of the title; short names such as "all" only on the brand field. | Stops "all" from matching every title. |
| 35 | Seasonal items that would land after the holiday cutoff get off-season velocity (45% of Q4 sales) and a 30% markdown in the pessimistic case. | Q4 sales figures overstate what late stock will do. Both numbers are config. |
| 36 | Christmas inbound cutoff set to Dec 10, 2026, marked an estimate. | Amazon had not published it; early-to-mid December is the usual range and earlier is safer. |
| 37 | Score weights: margin 30, ROI 30, velocity 15, competition 12.5, stability 12.5. | "Weight net margin and ROI most heavily": 60 of 100 points. |
| 38 | Category ranking: 35% margin, 35% ROI, 15% speed, 15% ease of entry, shrunk when few deals pass (n / (n + 2)). | One passing deal is not a pattern. |
| 39 | Cleaning products are their own category but use the Health & Household referral rule (8% up to $10, 15% above). | That is where Amazon files them. Detected by title keywords. |
| 40 | Missing package dimensions fall back to 10 x 8 x 4 in, 1.5 lb, with a flag. | Heavier than most small goods, so fees are not understated. |

## Order planner

| # | Decision | Reason |
|---|---|---|
| 41 | Money is added one supplier case at a time to whichever deal earns the most extra profit per extra dollar; deeper stock costs more storage, which is the only thing that spreads the money. | No cap and no forced split, as asked. If one deal is best, the plan is that deal with a plain risk note. |
| 42 | The planner buys at most 8 weeks of stock of one item by default; the limit is a field on the planner page (Settings holds the default). Changed from 26 on 2026-12-23. | At 26 weeks, $1,000 from the shortlist all went into one item that takes 25 weeks to sell. Ali found that confusing and wrong for a first order. |
| 43 | Lines under 2% of the spend are dropped and shown as unspent. | Leftover dollars otherwise become one-unit orders nobody would place. |
| 44 | Deals without a sales estimate are limited to the supplier minimum. | No basis for buying deeper. |

## Outreach

| # | Decision | Reason |
|---|---|---|
| 45 | Supplier records hold only what each company publishes: pages, general inboxes (sales@, info@, newaccounts@) and main phone lines. | "Use only public business contact info." No named individuals. |
| 46 | Suppliers whose sites blocked the automated read are included but marked "unverified", with nothing filled in from memory. | Better an honest gap than an invented contact. |
| 47 | "Sells to Amazon resellers" is "yes" only when the site says so (EE Distribution). Everything else is "ask them". | Most distributors do not publish a marketplace policy. |
| 48 | Brand-to-distributor links are marked "named on their site" or "usual route, confirm". | Only EE Distribution and Toysmith name their brands; the rest is the normal channel, not a verified authorization. |
| 49 | Emails say plainly that we sell through Amazon FBA. | A distributor that forbids it will say no now instead of closing the account later. |
| 50 | The email footer (business name, postal address, opt-out sentence) is added by code and restored if deleted. Sending is blocked until name, address, contact name and reply-to are set. | CAN-SPAM. |
| 51 | Templates mention an EIN or resale certificate only when those fields are filled in. | Never claim a document you do not hold. |
| 52 | Limits: 10 emails an hour, 40 a day, 20 seconds apart, follow-up reminder after 5 days. | Outreach, not bulk mail. Config. |
| 53 | "I sent it myself" records a draft as sent without sending. | Many suppliers only have a contact form. |
| 54 | Essendant is marked do-not-contact. | Its own homepage reports an assignment for the benefit of creditors (Sept 4, 2026). |

## Data sources

| # | Decision | Reason |
|---|---|---|
| 55 | Skipped: scraping Amazon, Walmart, Target, Costco or any retailer site; anything behind a login; anything with a CAPTCHA or bot wall. | Hard rule. See `docs/SOURCES.md`. |
| 56 | Built a generic permitted-feed adapter (CSV/JSON URL, robots.txt check, rate limit), off until a URL is configured. | No retailer or wholesaler offers an open deals API; feeds are how approved accounts get data. |
| 57 | SP-API is called with plain HTTPS (Login with Amazon token, no extra SDK) and is off. | Fewer dependencies; request signing has not been required since 2023. |
| 58 | Sample data uses real brand and product names with invented ASINs, UPCs, prices and costs, labelled SAMPLE everywhere. | Realistic screens without presenting anything as a real offer. |
| 59 | Sample data is shown only when `ARB_FORCE_MOCK=true`. With no Keepa key the app shows no deals and says why; the dashboard removes leftover sample suppliers and deals when it starts. | Ali is using the app for real decisions: an invented price on screen (a $44 detergent that sells for $18) is worse than an empty page. |

## App and repository

| # | Decision | Reason |
|---|---|---|
| 60 | Passwords are hashed with scrypt (standard library); sessions are signed cookies; every form carries a CSRF token; five failed logins lock that name for five minutes. | "Simple, secure login" without extra dependencies. |
| 61 | I generated the two passwords and a session secret into `.env` (git-ignored, mode 600). | You were asleep; the accounts had to exist for `serve` to work. Change them in Settings. |
| 62 | Account names are `ali` and `partner`. | Your partner's name is not known. See QUESTIONS. |
| 63 | Launcher script `./run` instead of an installed `arb` command. | macOS marks files inside `.venv` on the Desktop as hidden, and Python then skips the file an editable install depends on. `./run` works regardless. |
| 64 | Business details are stored in the database, not in a config file. | The database is git-ignored; a postal address should not land in a repository. |
| 65 | Amazon fees are read-only in the dashboard; rules and our own costs are editable. | A slip in a fee table would silently change every deal. Edit the YAML on purpose instead. |
| 66 | A run started from the dashboard runs inside the request. | Simple and fine for sample data. With Keepa a large list can take minutes while tokens refill; the hourly automatic runs (71) do this in the background instead. |
| 67 | Fonts and htmx are bundled in the repository; no CDN calls. | Works offline and leaks nothing to third parties. |
| 68 | Pushed to a private GitHub repository on your request. The two GitHub Actions workflow files are kept locally until the GitHub login has the `workflow` permission. | GitHub refuses workflow files without it. |
| 69 | Docker files were written but not built. | The Docker daemon was not running on this machine. |
| 70 | Tests run against a pinned config snapshot in `tests/fixtures/config`. | Editing rules from the dashboard must not break the hand-checked math tests. |

## Automatic runs (added 2026-11-27, on request: "consistently looking for deals, once every hour")

| # | Decision | Reason |
|---|---|---|
| 71 | The deal finder runs every 60 minutes inside the dashboard process, on by default; interval 15 to 1440 minutes, set under Settings > Automatic runs. `./run watch` does the same without the dashboard. | You asked for hourly. Running inside `./run serve` needs no cron, no extra service and works the same in Docker. Overrides the spec's "scheduling off by default" because you asked for it. |
| 72 | The clock restarts after any finished run, including one started by hand, and after a failed attempt. | A run by hand already checked everything; a broken run should not retry every 30 seconds. |
| 73 | One run at a time, enforced with a thread lock and a file lock (`data/run.lock`). A run that is due while another is going waits; a run by hand says so instead of queueing. Settings changes that would recalculate say "from the next run" when a run is in progress. | Two runs at once would fight over the database and double the Keepa tokens. |
| 74 | All Keepa lookups happen before the first database write of a run, and SQLite uses write-ahead logging with a 30 second lock wait. | Keepa runs can wait minutes for tokens; the dashboard must stay usable meanwhile. |
| 75 | A deal that starts passing gets a timestamp; it shows a "New" chip for 24 hours, and the Deals summary links to "N new in the last day". | With hourly runs you need to see what changed, not re-read the whole list. No email or push alert: nothing is sent without your click. |
| 76 | Before each automatic run, price lists saved in `pricelists/` as NAME.csv/.xlsx with `config/mappings/NAME.yaml` are imported, only when the file changed. Files without a mapping are listed as run problems. `pricelists/` contents are git-ignored. | Lets a supplier's updated list flow in by saving the file. Supplier price lists are business data. |
| 77 | Each automatic run rewrites the day's reports in `data/reports/` (one set of files per day). | The reports stay current without piling up 24 files a day. |
| 78 | Settings shows the Keepa tokens a run costs (about 3 per product code) against the smallest plan (about 28,800 a day). At once an hour that plan covers about 400 product codes; beyond that, runs wait for tokens and get slower rather than fail. | Hourly runs are the main Keepa cost; you should see it before it bites. |
| 79 | Dashboard times are shown in this computer's time zone (they are stored in UTC). | "Next run at 01:08" has to match your clock. |
| 80 | `scripts/keep_running_mac.sh install` keeps the dashboard running at login through a LaunchAgent. Not installed for you. | Automatic runs only happen while the dashboard runs; installing a login item on your Mac is your call. |

## Review pass on Windows (2026-11-30)

| # | Decision | Reason |
|---|---|---|
| 81 | The dashboard's database session commits before the response is sent (`Depends(db, scope="function")`); FastAPI 0.121 or newer is required. | Since FastAPI 0.121 the default commits after the response, so the browser followed "Draft email" or "Add supplier" redirects before the save and landed on "no longer exists". |
| 82 | A deal whose supplier line is still on a price list but could not be looked up in a run (Keepa down, out of tokens) is kept with its last numbers, its review and a "Not refreshed" warning. Only deals whose supplier line is gone are removed. | Before, one failed Keepa call deleted every affected deal with the approvals and notes on it. |
| 83 | Saving a setting re-prices the stored deals from the market data saved with them (`pipeline.rescore_deals`) instead of a full run. Prices, offers and sales update at the next real run. | A full run on every save spent Keepa tokens and could keep the page waiting for minutes while tokens refilled. |
| 84 | Every text file is read and written as UTF-8; report CSVs carry a byte-order mark. | Windows otherwise uses its own code page: a "★" in an Amazon title stopped the reports, and a curly apostrophe saved by Notepad in an email template went out garbled. The mark makes Excel open the CSVs as UTF-8. |
| 85 | `run.cmd` and `setup.cmd` do on Windows what `./run` and `./setup.sh` do on a Mac. `.gitattributes` keeps shell scripts LF and batch files CRLF. The CLI's hints name the right one. | The project moved to a Windows computer, where `./run` cannot start. |
| 86 | Sample price lists are written only when one is missing. | They are committed; rewriting the spreadsheet on every first run left a modified file in git. |
| 87 | An email recorded as "sent by hand" cannot also be sent from the app. | It could have gone to the supplier twice. |

## Keepa Pro uploads and self-prep (2026-12-23, on request)

| # | Decision | Reason |
|---|---|---|
| 88 | Keepa Pro (website) exports uploaded on Settings are a market-data source. Order of use: API key, then uploads. With neither there are no deals (decision 59); sample data only with `ARB_FORCE_MOCK=true`. | Keepa Pro (€29/mo) loads about 36,000 products a day by hand, against about 9,600 a day for the €49 API plan. A one-off "analyze this file" button would have fought the hourly run and the sample data. |
| 89 | Export columns are found by pattern, not exact name. A missing FBA count falls back to all new offers, and a missing hazmat column adds a "Hazmat not checked" flag. | Keepa's headers carry emoji and units, and a real export has not been seen yet. Counting all sellers gives a smaller, safer share of sales. |
| 90 | The newest upload wins per ASIN. Codes match without leading zeros. A code on two listings goes to the better seller. Data older than 7 days is flagged. | A UPC, its 13- or 14-digit GTIN and the EAN all have to find the listing. Prices move, so old numbers have to look old. |
| 91 | Self-prep is an extra column, not a switch: supplies $0.15 a unit, our time $0, Florida tax 7.5% only without a resale certificate. Pass/fail, score and quantity stay on prep-center costs. A "Self-prep winners" tab lists deals that only work self-prepped. | The team wants the best ROI with a prep center first, and self-prep only for small orders where it is worth it. The JM mask only works self-prepped. |
| 92 | Per-supplier "price includes shipping" sets freight from that supplier to $0 in every scenario. It is on for Qogita. | Qogita's prices are delivered. Charging freight on top understated its ROI by about $0.30 a unit. |
| 93 | The deals page sorts by ROI by default and shows "Bought / month" (all sellers) with a sort and a minimum filter. | The team asked to find the best ROI and products that sell very often. |
| 94 | Resale certificate setting turned on. | We hold a Florida Annual Resale Certificate, so purchases for resale carry no sales tax. |
| 95 | Passing deals need 25% ROI and 12% margin. Fast sellers (1,000+ bought a month, all sellers) need 20% ROI and 10% margin. The pessimistic-case check applies to both. The lower bar is never stricter than the normal one. Self-prep uses the same bar. The fast-seller bar is off (0) unless set. | The team will take a lower return on products that sell very often. Margin had to come down with ROI: at Amazon's fees a 15% margin means about 26 to 41% ROI on anything under $50, so lowering ROI alone would have changed nothing. |
| 96 | No dollar minimum per unit (min_net_profit 0). Only ROI and margin decide. | The team judges deals by percentage return. The pessimistic-case check stays: it guards against losing money, not a dollar target. |

## First real Keepa exports and the Qogita review (2026-12-23)

| # | Decision | Reason |
|---|---|---|
| 97 | The export reader follows the real Excel export: "Amazon: 90 days OOS" is a fraction of time out of stock, a blank FBA count with FBM offers means no FBA sellers, blank offer counts mean none, "Monthly Sales Trends: Bought in past month" is the sales figure, "Imported by Code" joins the matched codes, and "Is HazMat" or a "Hazardous Materials" text marks hazmat. | Checked against five real exports (21,000 listings). Read the other way, Amazon looked in stock on every listing and every deal was skipped. |
| 98 | A listing with no sales-rank drops in 30 days and no "bought in past month" counts as 0 sales a month and is skipped (`min_monthly_sales`, default 1). | 43 of the first 79 passes had not sold once in a month. |
| 99 | Testers, samples and not-for-resale items are skipped. | Amazon does not allow them to be sold as new. |
| 100 | A "(24 Pieces)" listing against a one-item supplier price, and a counter display ("Display 2-Packs (12 Jars)"), are priced as the whole box and marked unclear. A supplier mapping can say every line is one retail item (`pack_qty_default: 1`, set for Qogita). | Qogita prices one item, and "Pack of 18" in its titles is the lot. Read as a multipack, a $2.66 soap bar looked like 18 bars for $2.66. |
| 101 | Designer fragrance and prestige beauty houses join the gated-brand warning list. Brand names match without accents. | They filled most of the first passing list, and new sellers are usually refused them. "Lancôme" missed "Lancome". |
| 102 | Price stability scores neutral when the export has no 90-day low. | Without the low, every listing scored full marks for stability. |
| 103 | Rejected deals drop off the deals list (the Review filter brings them back), and deals marked Watching have their own tab. | The shortlist from a 24,000-item catalog has to be easy to find. |
| 104 | Fee rate cards are built once per run, not per lookup. | Rebuilding them was most of a 13-minute run over 13,000 deals; it now takes about 2 minutes. |

## Amazon approval check (2026-12-23, on request)

| # | Decision | Reason |
|---|---|---|
| 105 | With SP-API connected, a deal passes only once Amazon's Listings Restrictions API says our account may list the ASIN in New condition. "Needs approval" (Amazon takes an application) and "can't sell" (it does not) are held back with Amazon's reason and its Apply-to-sell link; so is a deal Amazon could not be asked about. The check covers every deal that makes the money rules, including self-prep winners, and runs before the first database write. | The team asked that nothing it cannot sell be shown. A hand check in Seller Central on 2026-12-23 found every one of the 37 Qogita deals with 300+ sales a month and 50%+ self-prep ROI restricted for our account, most with applications closed. |
| 106 | Answers are kept a day (`listing_checks`). A failed check falls back to an older answer when there is one, is never stored, and stops after 5 failures in a row. Settings > "Check every deal again now" forgets them all. | Hourly runs must not re-ask about every deal. Broken keys should give one clear error, not thousands of calls. An approval can come through at any time. |
| 107 | Uploading a Keepa export or a price list starts a run in the background straight away. | So new items are priced and checked on Amazon without anyone pressing Run. |
| 108 | Without SP-API nothing is checked, and every page says so. | The app cannot know what our account may sell without asking Amazon, and it never guesses (decision 59). |
| 109 | A product Amazon says our account can't sell, with no applications taken, is not kept as a deal at all, whether or not it makes the money rules: a stored "no" removes it on the next run or settings save. Each run counts how many were left out. "Needs approval" deals stay, held back, with the Apply link. | Asked for on 2026-12-23: "if it's no, don't even put it on the app". The first real check found 241 of 594 products refused; they only filled the Skipped tab. Approval-required products are still worth knowing about, since an application can open them up. |
