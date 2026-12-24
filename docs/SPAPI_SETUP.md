# Amazon SP-API setup

SP-API is **off** until you connect it. The app works without it, but it cannot tell which products your
account is allowed to sell, and every page says so. Turning it on does two things:

- **Every deal that makes the money rules is checked on Amazon** (Listings Restrictions), after each upload and
  on every hourly run. A deal only shows as passing once Amazon says your account can list it new. A product
  Amazon says you can't sell (no applications taken) is left out of the app altogether; each run says how many.
  "Needs approval" deals stay out of the passing list but can be found under **All**, with Amazon's reason and
  its Apply-to-sell link on the deal's breakdown. Answers are kept for a day; after an approval comes through,
  use **Settings > Check every deal again now**.
- Passing deals get Amazon's own fee estimate next to the app's.

Nothing in this integration lists, prices, buys or changes anything on Amazon. It makes two read-only
calls: `getMyFeesEstimates` and `getListingsRestrictions`.

## Steps

1. **Have a Professional seller account.** SP-API is not available on the Individual plan.
2. In Seller Central, open **Apps and Services > Develop Apps**. Complete the developer profile. Choose
   "private developer" (you are building for your own account), and select the **Product Listing** and
   **Pricing** roles. Private apps with these roles are usually approved quickly.
3. **Add a new app client.** Name it anything; API type "SP API". Select the same roles.
4. Open the app's **LWA credentials** and copy the **client ID** and **client secret**.
5. Click **Authorize app** (self-authorization) and copy the **refresh token**. It is shown once.
6. Find your **Seller ID** (merchant token) under Settings > Account Info > Merchant Token.
7. Paste into `.env`:

   ```
   SPAPI_ENABLED=true
   SPAPI_REFRESH_TOKEN=Atzr|...
   SPAPI_LWA_CLIENT_ID=amzn1.application-oa2-client....
   SPAPI_LWA_CLIENT_SECRET=...
   SPAPI_SELLER_ID=A1B2C3D4E5F6G7
   SPAPI_MARKETPLACE_ID=ATVPDKIKX0DER
   ```

   `ATVPDKIKX0DER` is the US marketplace.
8. Restart (`run.cmd serve` on Windows) and run `run.cmd doctor`, then press **Run** on the Deals page. The first
   check asks Amazon about every deal worth buying, about 4 a second, so a few hundred deals take a minute or
   two. Passing deals then carry a green "Can sell" chip; the rest are under the **All** tab with the reason.

## Limits the client respects

| Call | Batch | Rate |
|---|---|---|
| `POST /products/fees/v0/feesEstimate` | up to 20 items | one request every 2.1 seconds |
| `GET /listings/2021-08-01/restrictions` | 1 ASIN | at most 4 a second |

A throttled call (HTTP 429) backs off and retries; a failed batch is logged on the run and the config fee
model is used for those items.

## If something fails

- `invalid_grant` when the run starts: the refresh token was copied wrong or the app authorization was
  revoked. Authorize the app again.
- `Unauthorized` / `Access to requested resource is denied`: the app is missing a role, or the seller ID
  is wrong.
- Everything else is listed under Activity > Recent runs.

This integration was written from Amazon's published API reference and tested with stand-ins. It has not
been run against a live account, so check the first real run.
