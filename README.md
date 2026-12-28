# Amazon UK FBA candidate scanner (Keepa API)
 
The scheduled job uses the existing GitHub Actions KEEPA_API_KEY secret.
Do not paste the key into chat, commit it, share it, or print API request URLs.
The scanner does not purchase products or contact suppliers.

## What it does
- Searches Ryobi, BaByliss (including PRO), Fluval, Logitech, Philips, Remington and HyperX in UK domain 2.
- Competition-first discovery: up to 100 results for the same 11-token Product Finder cost, three to fifteen new offers (not sellers), non-Amazon current Buy Box and a historical rotation signal (at least two winners and no seller over 85% in 90 days). Five rotating samples per brand, prioritizing those not sampled in the last seven days, and at most one live check per brand. Output requires three to fifteen verified distinct new sellers and excludes observed dominant Amazon or single-seller Buy Box history. SellerAmp eligibility, BB/PL alerts and actual supplier costs are separate checks.
- Exports UK ASIN, GBP prices, 180-day rank drops, Amazon's variation-specific monthly bought minimum where recent, 90-day and current Buy Box, estimated category percentile, live seller evidence and fee estimates.
- Treats incomplete seller evidence as unverified and verifies domainId on every product.
- Writes output/latest.csv and output/latest_status.json, including coverage, configured offer bounds and partial-run errors. Empty fresh CSV means no candidates. No raw seller IDs, API key or full responses are exported.
- Excludes the five benchmark ASINs and two owner-flagged PL/BB ASINs from discovery. A live smoke test uses one benchmark without writing it to latest.csv.

A row is NOT a buy recommendation. Rank drops are not actual units sold; category percentile is estimated using Keepa's category product count, not SellerAmp's green indicator. Recheck seller count/time, historical prices, supplier cost, exact UK model/pack/plug, prep and FBA fees, eligibility and VAT before purchase.

## Run
Install dependencies from requirements.txt, then:
  python -m unittest -v test_scanner
  python main.py
  python main.py --smoke

GitHub Actions starts at 01:17 UTC to allow refill waits; actual start may be delayed.
Scanner changes on main trigger unit tests and a live smoke test before the full scan.
The output-only commit does not trigger the job again. The scan waits at most 4 hours for tokens.
It does not purchase extra API allowance or change the Keepa plan.

API definitions: https://keepa.com/api-docs/statistics-object.html,
https://keepa.com/api-docs/product-object.html, https://keepa.com/api-docs/offer-object.html.


### Seller-level stock-history trial

Only the existing bounded live checks request `stock=1`, `history=1` and
`days=365`. This incurs at most two additional tokens per successful live
product (usually at most seven products/day, so up to 14 extra tokens), within
the same one-token-per-minute subscription and existing wait ceiling. The
preliminary requests, seller-count criteria and sampling limits are unchanged.
No extra product request is made for the stock add-on.

`seller_stock_history_json` groups currently fresh new offers by actual seller ID,
with separate FBA/FBM records, stock validity/freshness and 7/30/90/180/365-day
observed stock movements, event spans, excluded intervals and observed
price ranges. Stock history can be missing, capped, sparse or stale; the
scanner ignores intervals with negative observations or detected purchase caps,
does not allocate declines straddling the start of a window, and does not count
missing or stale stock as zero. A positive observed decline is **not audited
sales**. It may reflect stock movements, removals, corrections, replenishment,
or quantity restrictions. Do not aggregate FBA and FBM into seller sales or
claim complete market coverage. Keepa generally supplies stock for only some
offers, often the top ten. The manifest records coverage for exported candidates;
the yearly Buy Box average is only the reported weighted value and must be
checked for sufficient history. Source verification, SellerAmp alerts, exact
demand, competition, margin, and documentation remain necessary.
