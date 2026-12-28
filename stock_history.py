"""Summarize Keepa per-offer stock movement; never pretend declines are sales."""
from datetime import datetime, timezone
import json

WINDOWS = (7, 30, 90, 180, 365)
DAY = 1440
MAX_STOCK_AGE = 7 * DAY


def keepa_now():
    return int(datetime.now(timezone.utc).timestamp() // 60) - 21564000


def pairs(raw, stride, now):
    """Reject malformed histories instead of converting missing fields into zero."""
    if not isinstance(raw, list) or not raw or len(raw) % stride:
        return []
    result = []
    for i in range(0, len(raw), stride):
        record = tuple(raw[i:i + stride])
        if (any(type(v) is not int for v in record) or not 0 < record[0] <= now
                or (result and record[0] <= result[-1][0])):
            return []
        result.append(record)
    return result


def cap_clear(limits, start, end):
    """No observed cap over the interval (not a guarantee of uncapped stock)."""
    state = None
    for timestamp, value in limits:
        if timestamp <= start:
            state = value
        elif timestamp <= end:
            if value != -1:
                return False
        else:
            break
    return state in (None, -1)


def summarize_offer(offer, now):
    stocks = pairs(offer.get("stockCSV"), 2, now)
    raw_limits = offer.get("stockLimit")
    limits = pairs(raw_limits, 2, now)
    malformed_limits = raw_limits not in (None, []) and not limits
    prices = pairs(offer.get("offerCSV"), 3, now)
    price_latest = prices[-1] if prices else None
    last_update = offer.get("lastStockUpdate")
    fresh = (type(last_update) is int and 0 <= now-last_update <= MAX_STOCK_AGE
             and bool(stocks) and stocks[-1][0] <= last_update)
    current = None
    if fresh and stocks[-1][1] >= 0 and not malformed_limits and cap_clear(limits, stocks[-1][0], now):
        current = stocks[-1][1]
    result = {
        "seller_id": offer["sellerId"],
        "fulfilment": "FBA" if offer.get("isFBA") is True else (
            "FBM" if offer.get("isFBA") is False else "unknown"),
        "amazon": offer.get("isAmazon"),
        "last_stock_update_keepa_min": last_update if type(last_update) is int else None,
        "current_observed_stock_uncapped": current,
        "latest_offer_price_inc_shipping_gbp": (
            round((price_latest[1]+price_latest[2])/100, 2)
            if price_latest and price_latest[1] > 0 and price_latest[2] >= 0 else None),
        "stock_data_fresh": fresh,
        "stock_limit_evidence": "malformed" if malformed_limits else (
            "limit_history_available" if limits else "no_limit_history_returned"),
        "windows": {},
    }
    for days in WINDOWS:
        cutoff = now - days * DAY
        inside = [(t, v) for t, v in stocks if t >= cutoff]
        declines = increases = intervals = excluded = 0
        max_gap = 0
        for (t0, s0), (t1, s1) in zip(inside, inside[1:]):
            if s0 < 0 or s1 < 0 or malformed_limits or not cap_clear(limits, t0, t1):
                excluded += 1
                continue
            intervals += 1
            max_gap = max(max_gap, t1-t0)
            declines += max(0, s0-s1)
            increases += max(0, s1-s0)
        in_prices = [(t, p, ship) for t,p,ship in prices if t >= cutoff and p > 0 and ship >= 0]
        # A price can remain in effect throughout this window without changing.
        carry = [r for r in prices if r[0] < cutoff]
        if carry and carry[-1][1] > 0 and carry[-1][2] >= 0:
            in_prices.insert(0, carry[-1])
        values = [(p+ship)/100 for _,p,ship in in_prices]
        result["windows"][str(days)] = {
            "observed_uncapped_stock_decline_units": declines if intervals else None,
            "observed_uncapped_stock_increase_units": increases if intervals else None,
            "valid_intervals": intervals,
            "excluded_intervals": excluded,
            "stock_event_count": len(inside),
            "stock_event_span_days": round((inside[-1][0]-inside[0][0])/DAY, 2) if inside else None,
            "longest_valid_interval_days": round(max_gap/DAY,2) if intervals else None,
            "observed_price_low_gbp": round(min(values),2) if values else None,
            "observed_price_high_gbp": round(max(values),2) if values else None,
        }
    return result


def summarize_stock(p, now=None):
    """Only currently verified new offers, grouped by distinct seller.
    Individual FBA/FBM movements must not be added into a sales count.
    """
    now = keepa_now() if now is None else now
    offers, order = p.get("offers"), p.get("liveOffersOrder")
    empty = {"stock_evidence": "unavailable", "stock_sellers_with_data": 0,
             "stock_sellers_with_30d_intervals": 0, "seller_stock_history_json": ""}
    if p.get("offersSuccessful") is not True or not isinstance(offers,list) or not isinstance(order,list):
        return empty
    if any(type(i) is not int or i < 0 or i >= len(offers) for i in order) or len(set(order)) != len(order):
        return empty
    groups = {}
    for i in order:
        o = offers[i]
        if not isinstance(o,dict) or o.get("condition") != 1:
            continue
        seller = o.get("sellerId")
        last_seen = o.get("lastSeen")
        if (not isinstance(seller,str) or seller in ("","-1","-2") or type(last_seen) is not int
                or not 0 <= now-last_seen <= DAY):
            continue
        if not isinstance(o.get("stockCSV"),list) or not o.get("stockCSV"):
            continue
        item = summarize_offer(o,now)
        if not item["stock_data_fresh"]:
            continue
        groups.setdefault(seller,[]).append(item)
    usable = sum(any(x["windows"]["30"]["valid_intervals"] > 0 for x in group) for group in groups.values())
    return {"stock_evidence": "partial_observed_stock_movement_proxy" if groups else "unavailable",
            "stock_sellers_with_data": len(groups),
            "stock_sellers_with_30d_intervals": usable,
            "seller_stock_history_json": json.dumps(groups,separators=(",",":"),sort_keys=True) if groups else ""}
