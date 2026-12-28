"""Retrieve evidence for Amazon UK FBA sourcing candidates."""
import argparse
import csv
import datetime
import json
from pathlib import Path
import sys
import config
from keepa_client import KeepaClient, KeepaError
from scoring import extract_fields, passes_filters, score_product, competition_key, passes_live_filters

def choose_sample(asins, day, n, recent=()):
    unique = list(dict.fromkeys(a for a in asins if a not in config.EXCLUDED_ASINS))
    if not unique:
        return []
    start = (day.toordinal() * n) % len(unique)
    rotated = unique[start:] + unique[:start]
    # Prefer ASINs not sampled in the preceding seven-day window.
    prior = set(recent)
    return ([a for a in rotated if a not in prior] + [a for a in rotated if a in prior])[:n]

def sample_history(path, today):
    try:
        previous = json.loads(path.read_text(encoding="utf-8")).get("sample_history", {})
    except (OSError, ValueError, AttributeError):
        previous = {}
    cutoff = (today - datetime.timedelta(days=6)).isoformat()
    return {day: brands for day, brands in previous.items()
            if cutoff <= day <= today.isoformat() and isinstance(brands, dict)} if isinstance(previous, dict) else {}

def write_csv(rows, path):
    fields = ["score"] + list(extract_fields({"domainId":2}, ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)

def run(client, out=Path(config.OUTPUT_DIR), today=None):
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    rows, done, errors, counts = [], [], [], {}
    categories = client.root_categories()
    if not categories:
        raise KeepaError("UK category data missing.")
    seen = set()
    history = sample_history(out / "latest_status.json", today)
    todays_samples = dict(history.get(today.isoformat(), {}))
    history[today.isoformat()] = todays_samples
    for brand in config.BRANDS:
        print(f"Scanning {brand}...", flush=True)
        try:
            found = client.find_asins_by_brand(brand, config.MAX_SALES_RANK,
                config.RESULTS_PER_BRAND, config.BRAND_ALIASES.get(brand))
            prior = set(a for brands in history.values() for a in brands.get(brand, []))
            sample = choose_sample([a for a in found if a not in seen], today, config.SAMPLE_PER_BRAND, prior)
            todays_samples[brand] = list(dict.fromkeys(todays_samples.get(brand, []) + sample))
            seen.update(sample)
            products = client.get_product_stats(sample)
            candidates = []
            for p in products:
                if p.get("asin") not in sample:
                    continue
                try:
                    f = extract_fields(p, brand, categories)
                except ValueError:
                    continue
                if passes_filters(f, config):
                    f["score"] = score_product(f)
                    candidates.append(f)
            candidates.sort(key=competition_key, reverse=True)
            checked = 0
            for f in candidates[:config.LIVE_CHECKS_PER_BRAND]:
                for p in client.get_product_stats([f["asin"]], live=True):
                    if p.get("asin") != f["asin"]:
                        continue
                    try:
                        fresh = extract_fields(p, brand, categories)
                    except ValueError:
                        continue
                    fresh["score"] = score_product(fresh)
                    if passes_live_filters(fresh, config):
                        rows.append(fresh)
                        checked += 1
                        break
            counts[brand] = {"found":len(found), "sampled":len(sample), "prequalified":len(candidates), "live_checks":min(len(candidates), config.LIVE_CHECKS_PER_BRAND), "live_rows":checked}
            done.append(brand)
        except KeepaError as err:
            errors.append({"brand": brand, "reason": str(err)})
            print(f"  {brand}: {err}", flush=True)
            if "wait limit" in str(err):
                break
    if not done:
        raise KeepaError("No brands completed. Previous output must not be treated as fresh.")
    rows.sort(key=lambda f:(config.BRANDS.index(f["brand"]),-f["score"]))
    write_csv(rows, out / f"candidates_{today.isoformat()}.csv")
    write_csv(rows, out / "latest.csv")
    manifest = {"schema_version":2,"domain_id":2,"generated_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "brands_requested":config.BRANDS,"brands_completed":done,"brand_counts":counts,"errors":errors,
        "sample_history":history,"discovery_strategy":"competition-first-v1","min_offer_count":config.MIN_OFFER_COUNT,"max_offer_count":config.MAX_OFFER_COUNT,"row_count":len(rows),"stock_history_requested":True,"rows_with_stock_history":sum(r["stock_sellers_with_data"]>0 for r in rows),"rows_with_30d_stock_intervals":sum(r["stock_sellers_with_30d_intervals"]>0 for r in rows),"token_usage":client.consumed,"partial":len(done)!=len(config.BRANDS)}
    path = out / "latest_status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    tmp.replace(path)
    print(json.dumps(manifest,indent=2),flush=True)
    return rows

def smoke(client):
    p = client.get_product_stats(["B001XRXY1G"], live=True)
    if len(p)!=1 or p[0].get("asin")!="B001XRXY1G":
        raise KeepaError("Smoke test: expected UK benchmark not returned.")
    s=p[0].get("stats") or {}
    if not isinstance(s.get("current"),list) or not isinstance(s.get("avg90"),list):
        raise KeepaError("Smoke test: expected price statistic arrays missing.")
    f=extract_fields(p[0],"Fluval",client.root_categories())
    print("SMOKE:",json.dumps({k:f[k] for k in (
        "asin","domain_id","sales_rank","sales_rank_drops_180","amazon_bought_last_month_min",
        "buy_box_gbp","buy_box_avg90_gbp","new_sellers_upper_bound","offer_evidence","bsr_percent_est","buy_box_avg365_reported_gbp","stock_evidence","stock_sellers_with_data","stock_sellers_with_30d_intervals"
    )}),flush=True)
    if f["sales_rank_drops_180"] is None or f["buy_box_avg90_gbp"] is None:
        raise KeepaError("Smoke test: rank drops or historical Buy Box not returned.")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--smoke",action="store_true")
    args=parser.parse_args()
    try:
        client=KeepaClient(config.KEEPA_API_KEY, config.DOMAIN, max_wait_seconds=config.MAX_WAIT_SECONDS)
        smoke(client) if args.smoke else run(client)
    except KeepaError as err:
        print(f"Scan failed: {err}",file=sys.stderr)
        sys.exit(1)

