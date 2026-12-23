# QUESTIONS FOR ALI

Ranked by importance. Nothing here blocks the app: each one has a placeholder or a conservative default in
place. The first group changes the numbers you will make buying decisions on.

## Changes the numbers

1. **Check the fee tables against Seller Central (about 20 minutes, once).**
   Amazon's fee pages could not be read automatically, so the fulfillment, peak, storage and placement
   tables in `config/fees.yaml` come from third-party pages that agree with each other.
   In Seller Central, search Help for "FBA fulfillment fees", "Monthly inventory storage fee" and "FBA
   inbound placement service fee", compare, correct any number, and set `verified_against_amazon: true`
   and today's date on each block. `./run fees-check` lists the seven blocks.
   *Default in place: the transcribed numbers, flagged as unverified in Settings.*

2. **What does the 2027 fee card actually say?**
   Amazon announced it on November 5, 2026, effective January 15, 2027. Only the headline increases were
   found, so `us_2027_estimated` is 2026 plus those increases. Stock you buy now sells into that period.
   *Default: the estimate; affected deals carry a "2027 fees estimated" flag.*

3. **Do you have, or when will you have, a resale certificate?**
   Until `We have a resale certificate` is ticked under Settings > Costs, sales tax is added to every
   purchase shipped to a prep center in a taxed state. With Montana, Delaware, Oregon or New Hampshire
   prep centers it is zero either way.
   *Default: no certificate.*

4. **Which prep center, and how many units a month do you expect to send?**
   Volume decides the answer: Ready Set Prep N Pack ($1.25, no minimum) is the default; Urva ($0.55 with a
   $300 monthly minimum) is cheaper from about 240 units a month. Freight distance matters as much as the
   prep fee: see the UPS quotes at the top of `config/prep_centers.yaml`. Set both on the Prep centers page.
   *Default: Ready Set Prep N Pack at 300 units a month.*

5. **Real freight quotes.**
   Supplier-to-prep freight ($0.50/lb) and prep-to-Amazon shipping ($0.40/lb) are estimates. One real
   quote from a supplier and one Amazon partnered-carrier quote from the prep center will fix them.
   Montana is far from most distributors; if freight there is much higher, a Delaware center may be better.
   *Default: the estimates, on the high side.*

6. **Is 23 days from order to "available at Amazon" realistic for you?**
   It decides which toys are flagged as missing Christmas and when storage starts. Settings > Costs.
   *Default: 7 + 4 + 7 + 5 days.*

## Needed before real use

7. **Keepa.** Without Keepa data the app shows no deals (it no longer falls back to sample data).
   Decided 2026-11-30: start with Keepa Pro (€29 a month) and its Product Viewer export; an importer for
   that file gets built from a real export. The API plan (€49 a month) goes into `.env` as `KEEPA_API_KEY`.
   The Keepa adapter is written against the official package and tested with a stand-in, but it has
   **not been run against the live API**, since there was no key. Watch the first real run.

8. **Business name and postal address for email footers.**
   Required by CAN-SPAM, so sending is blocked until they are set (Settings > Business details). As sole
   proprietors this is your own names and a real mailing address; a PO box or virtual mailbox is allowed
   if you would rather not use a home address.
   *Default: empty; drafts show placeholders.*

9. **Your partner's name.** The second login is `partner`. Tell me the name and I will rename it, or
   leave it: the display name does not affect anything.

10. **Change both passwords.** They were generated into `.env`. Change them under Settings and delete the
    two `USERn_PASSWORD` lines.

11. **SMTP details**, if you want to send from the app instead of copying drafts into your own mail.

## Worth confirming

12. **Toy holiday rules for 2026.** The FBM thresholds on the Categories page (first sale by September 1,
    25 orders between mid-August and mid-October, and so on) are the long-standing ones from 2024 and
    2025 guides. Amazon's 2026 page could not be read. As a new seller you would sell toys through FBA
    anyway, which those rules do not restrict.

13. **Christmas inbound cutoff.** Set to December 10, 2026 as an estimate (`config/categories.yaml`,
    `season_inbound_cutoff`). Replace it with Amazon's published date. Next year, update the season dates.

14. **Prep center fine print to confirm before choosing.** Every priced center was re-read from its own site
    on 2026-12-01. Still worth asking: Ready Set charges extra receiving fees for units over 5 lb (its
    homepage says over 20 lb); Montana Prep Solutions says it is evaluating new accounts and its page still
    carries a 2021 footer; HexPrep does not list a poly bag price or minimums. Delaware Prep & Fulfillment
    and Prep Ninjas have no site of their own and were moved to quote-only.

15. **Suppliers marked "not verified".** Twelve supplier sites blocked or failed the automated read
    (KeHE, UNFI, Quality King, HLA, GTS, Alliance, ACD and others). They are real companies with their
    website on file and nothing else. Fill in what you learn.

16. **Should I push this to GitHub?** It is committed locally only. Say the word, or run
    `gh repo create amazon-arbitrage --private --source=. --push` yourself. `.env` and the database are
    git-ignored.

17. **Docker was not tested.** The Dockerfile and compose file are written but the Docker daemon was not
    running, so the image has not been built. Start Docker Desktop and run `docker compose build` before
    relying on `docs/DEPLOY.md`.

## Your call, no rush

18. **Is "my share = monthly sales / (FBA offers + 1)" too generous for a new account?** New sellers
    often win less of the Buy Box at first. If so, halve the suggested quantities for the first orders.

19. **Should a deal flagged "Misses the season" be able to pass?** Today it can if it still clears every
    threshold after the markdown. One sample toy does. Say so if you would rather they always fail.

20. **Monthly volume for the $39.99 plan fee.** Spread over 300 units a month. Tiny either way.
