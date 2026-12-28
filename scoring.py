"""Extract UK Keepa evidence, not buy recommendations."""
from datetime import datetime, timezone
import config
from stock_history import summarize_stock

def number(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 else None

def at(arr, idx):
    return number(arr[idx]) if isinstance(arr, list) and idx < len(arr) else None

def money(x):
    return round(x / 100, 2) if number(x) is not None and x > 0 else None

def stamp(x):
    x = number(x)
    return datetime.fromtimestamp((x + 21564000) * 60, timezone.utc).isoformat() if x and x < 20_000_000 else None

def recent(x, hours=24):
    ts = stamp(x)
    if ts is None:
        return False
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(ts)).total_seconds()
    return 0 <= age <= hours * 3600

def offer_evidence(p):
    s = p.get("stats") or {}
    offers, order = p.get("offers"), p.get("liveOffersOrder")
    # Missing, capped or stale data never becomes a verified seller count.
    if not (p.get("offersSuccessful") is True and recent(s.get("lastOffersUpdate"))
            and isinstance(offers, list) and isinstance(order, list)):
        return {}
    if len(order) >= 20 or len(set(order)) != len(order):
        return {}
    if any(not isinstance(i, int) or i < 0 or i >= len(offers) for i in order):
        return {}
    live = [offers[i] for i in order]
    if any(not isinstance(o, dict) or not number(o.get("condition")) for o in live):
        return {}
    new = [o for o in live if o["condition"] == 1]
    if any(not isinstance(o.get("sellerId"), str) or o["sellerId"] in ("", "-1", "-2")
           or not recent(o.get("lastSeen")) for o in new):
        return {}
    # The reported count is an independent upper bound on distinct sellers.
    count = at(s.get("current"), 11)
    if not new or count is None or count > config.MAX_OFFER_COUNT or len(new) > count:
        return {}
    # Duplicates may be collapsed by API. If fewer new offers than reported
    # we can verify only the configured upper bound, not exact distinct seller count.
    ids = {o["sellerId"] for o in new}
    exact = len(new) == count
    return {
        "new_sellers_verified": len(ids) if exact else None,
        "new_sellers_upper_bound": count,
        "fba_new_sellers": len({o["sellerId"] for o in new if o.get("isFBA") is True}) if exact else None,
        "amazon_active_new": any(o.get("isAmazon") is True for o in new) if exact else None,
        "offer_evidence": "complete" if exact else "new_offer_count_upper_bound",
    }

def extract_fields(p, brand, categories=None):
    if p.get("domainId") != 2 or p.get("isRedirectASIN") is True:
        raise ValueError("Not a verified UK product.")
    s = p.get("stats") or {}
    cur, a90, a30 = (s.get(k) for k in ("current", "avg90", "avg30"))
    cat = (categories or {}).get(str(p.get("salesRankReference")), {})
    total = number(cat.get("productCount"))
    rank = at(cur, 3)
    # Estimated tracked product count, not official Amazon or observed SAS green.
    percentile = round(100 * rank / total, 4) if rank and total and rank <= total else None
    live = offer_evidence(p)
    recent_monthly = number(p.get("monthlySold")) if recent(p.get("lastSoldUpdate"), 30 * 24) else None
    current_bb = money(at(cur, 18)) if recent(s.get("lastBuyBoxUpdate")) else None
    avg_bb = money(at(a90, 18))
    # Keep history coverage honest: an average can cover <90 days for new listings.
    tracking = stamp(p.get("trackingSince"))
    history_age = (datetime.now(timezone.utc) - datetime.fromisoformat(tracking)).days if tracking else None
    bb_stats = s.get("buyBoxStats") or {}
    # UK Amazon retail seller ID, or the API's isAmazon flag for retrieved offers.
    amazon_ids = {"A3P5ROKL5A1OLE"}
    if s.get("buyBoxIsAmazon") is True and s.get("buyBoxSellerId"):
        amazon_ids.add(s["buyBoxSellerId"])
    for o in p.get("offers") or []:
        if o.get("isAmazon") is True and o.get("sellerId"):
            amazon_ids.add(o["sellerId"])
    amz_share = sum(float(v["percentageWon"]) for k,v in bb_stats.items()
                    if k in amazon_ids and isinstance(v, dict) and number(v.get("percentageWon")) is not None)
    amz_share = round(amz_share, 2) if bb_stats and any(k in amazon_ids for k in bb_stats) else None
    valid_winners = [v["percentageWon"] for k,v in bb_stats.items()
                     if isinstance(k,str) and k not in ("", "-1", "-2")
                     and isinstance(v,dict) and number(v.get("percentageWon")) is not None
                     and 0 < v["percentageWon"] <= 100]
    top_share = max(valid_winners, default=None)
    winner_count = len(valid_winners) if valid_winners else None
    fee = p.get("fbaFees") or {}
    return {
        "brand": brand, "actual_brand": p.get("brand"), "asin": p.get("asin"),
        "domain_id": 2, "title": p.get("title"), "model": p.get("model"),
        "part_number": p.get("partNumber"), "ean": "|".join(p.get("eanList") or []),
        "package_quantity": p.get("packageQuantity"), "sales_rank": rank,
        "rank_category_id": p.get("salesRankReference"), "rank_category": cat.get("name"),
        "category_product_count_est": total, "bsr_percent_est": percentile,
        "sales_rank_drops_180": number(s.get("salesRankDrops180")),
        "amazon_bought_last_month_min": recent_monthly, "monthly_sold_checked_at": stamp(p.get("lastSoldUpdate")),
        "tracking_since": tracking, "tracking_age_days": history_age,
        "parent_asin": p.get("parentAsin"), "offer_count": at(cur, 11),
        "avg_new_offers_90": at(a90, 11), "price_gbp": money(at(cur, 1)),
        "buy_box_gbp": current_bb, "buy_box_avg90_gbp": avg_bb, "buy_box_avg30_gbp": money(at(a30,18)),
        # This is a reported weighted average, not proof of full 365-day coverage.
        "buy_box_avg365_reported_gbp": money(at(s.get("avg365"),18)) if history_age is not None and history_age >= 365 else None,
        "conservative_price_gbp": min(current_bb, avg_bb) if current_bb and avg_bb and history_age is not None and history_age >= 90 else None,
        "buy_box_checked_at": stamp(s.get("lastBuyBoxUpdate")), "offers_checked_at": stamp(s.get("lastOffersUpdate")),
        "product_checked_at": stamp(p.get("lastUpdate")),
        "amazon_sells_it": money(at(cur, 0)) is not None, "amazon_buy_box_now": s.get("buyBoxIsAmazon"),
        "amazon_buy_box_share_180_pct": amz_share,
        "buy_box_top_seller_share_180_pct": top_share, "buy_box_winner_count_180": winner_count,
        "amazon_out_of_stock_90_pct": at(s.get("outOfStockPercentage90"), 0),
        "new_sellers_verified": live.get("new_sellers_verified"),
        "new_sellers_upper_bound": live.get("new_sellers_upper_bound"),
        "fba_new_sellers": live.get("fba_new_sellers"), "amazon_active_new": live.get("amazon_active_new"),
        "offer_evidence": live.get("offer_evidence", "unverified"),
        **(summarize_stock(p) if live else summarize_stock({})),
        "fba_pick_pack_fee_gbp": money(fee.get("pickAndPackFee")), "fee_checked_at": stamp(fee.get("lastUpdate")),
        "referral_fee_pct": number(p.get("referralFeePercentage")),
        "amazon_url": f"https://www.amazon.co.uk/dp/{p.get('asin')}",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }

def passes_filters(f, cfg):
    # Discovery filter only. A rank drop is not an exact sale.
    demand = (f["sales_rank_drops_180"] or 0) >= cfg.MIN_RANK_DROPS or (f["amazon_bought_last_month_min"] or 0) >= 50
    return bool(f["asin"] and f["sales_rank"] and f["sales_rank"] <= cfg.MAX_SALES_RANK
                and demand and f["offer_count"] is not None and cfg.MIN_OFFER_COUNT <= f["offer_count"] <= cfg.MAX_OFFER_COUNT
                and f["bsr_percent_est"] is not None and f["bsr_percent_est"] <= 1)

def score_product(f):
    return (min(100, f["sales_rank_drops_180"] or 0)
            + min(100, f["amazon_bought_last_month_min"] or 0)
            - 5*(f["offer_count"] or 9) - 50*bool(f["amazon_sells_it"]))

def competition_key(f):
    """Lexicographic priority: competition before capped demand score.
    Missing history is unknown, not proof of an open Buy Box.
    """
    share = f["amazon_buy_box_share_180_pct"]
    top = f["buy_box_top_seller_share_180_pct"]
    oos = f["amazon_out_of_stock_90_pct"]
    current = f["amazon_buy_box_now"]
    # Current Buy Box and history are separate signals, with unknown between clear/risky.
    dominated = (share is not None and share > 50) or (top is not None and top > 85)
    return (not dominated, current is not True, current is False,
            not f["amazon_sells_it"], oos if oos is not None else -1,
            -top if top is not None else -101, f["buy_box_winner_count_180"] or 0,
            score_product(f))

def passes_live_filters(f, cfg):
    # Only verified distinct active new sellers may establish both limits.
    n = f["new_sellers_verified"]
    share, top = f["amazon_buy_box_share_180_pct"], f["buy_box_top_seller_share_180_pct"]
    return (passes_filters(f, cfg) and f["offer_evidence"] == "complete"
            and n is not None and cfg.MIN_OFFER_COUNT <= n <= cfg.MAX_OFFER_COUNT
            and f["amazon_buy_box_now"] is not True
            and not (share is not None and share > 50)
            and not (top is not None and top > 85))

