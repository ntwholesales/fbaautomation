"""Keepa API requests with a bounded, refill-aware token budget."""
import json
import math
import time
import config
try:
    import requests
except ImportError:
    requests = None

class KeepaError(Exception):
    pass

class KeepaClient:
    def __init__(self, api_key, domain=2, timeout=45, max_wait_seconds=14400):
        if not api_key:
            raise KeepaError("No Keepa API key configured.")
        if domain != 2:
            raise KeepaError("This scanner accepts only UK Keepa domain 2.")
        self.key = api_key
        self.domain = domain
        self.timeout = timeout
        self.max_wait = max_wait_seconds
        self.waited = 0
        self.tokens = None
        self.rate = 1
        self.refill = 60
        self.observed = time.monotonic()
        self.consumed = 0

    def _remember(self, data):
        if isinstance(data.get("tokensLeft"), (int, float)):
            self.tokens = data["tokensLeft"]
            self.rate = max(float(data.get("refillRate") or 1), 0.01)
            self.refill = max(float(data.get("refillIn") or 60000) / 1000, 1)
            self.observed = time.monotonic()
        self.consumed += max(0, int(data.get("tokensConsumed") or 0))

    def _wait_for(self, cost):
        if self.tokens is None:
            return
        elapsed = time.monotonic() - self.observed
        # Estimate next refill(s) from the last server-provided balance.
        if self.tokens >= cost:
            return
        replenishments = math.ceil((cost - self.tokens) / self.rate)
        seconds = max(0, self.refill + (replenishments - 1) * 60 + 2 - elapsed)
        if self.waited + seconds > self.max_wait:
            raise KeepaError("Configured token wait limit reached.")
        if seconds:
            print(f"  Waiting {seconds:.0f}s for existing Keepa token allowance.", flush=True)
            time.sleep(seconds)
            self.waited += seconds

    def _request(self, endpoint, params, cost, payload=None):
        if requests is None:
            raise KeepaError("Install requests from requirements.txt.")
        url = "https://api.keepa.com/" + endpoint
        query = {"key": self.key, "domain": self.domain, **params}
        for attempt in range(3):
            self._wait_for(cost)
            try:
                if payload is None:
                    resp = requests.get(url, params=query, timeout=self.timeout)
                else:
                    resp = requests.post(url, params=query, json=payload, timeout=self.timeout)
            except requests.RequestException as err:
                if attempt < 2:
                    print(f"  Keepa {endpoint} {type(err).__name__}; retrying once allowance permits.", flush=True)
                    time.sleep(5 * (attempt+1))
                    continue
                raise KeepaError(f"Keepa {endpoint} connection error ({type(err).__name__}).") from None
            if resp.status_code == 429:
                try:
                    data=resp.json()
                except ValueError:
                    data={}
                self._remember(data)
                if self.tokens is None:
                    raise KeepaError("Keepa rate-limited the request; balance unknown.")
                continue
            if resp.status_code != 200:
                raise KeepaError(f"Keepa {endpoint} HTTP {resp.status_code}.")
            try:
                data=resp.json()
            except ValueError:
                raise KeepaError(f"Keepa {endpoint} returned invalid JSON.") from None
            if not isinstance(data, dict):
                raise KeepaError(f"Keepa {endpoint} returned an unexpected response.")
            self._remember(data)
            if data.get("error"):
                raise KeepaError(f"Keepa {endpoint} returned an API error.")
            return data
        raise KeepaError("Keepa rate limit persisted after bounded retries.")

    def find_asins_by_brand(self, brand, max_sales_rank, per_page=50, aliases=None):
        selection = {
            "brand": aliases or [brand],
            "current_SALES_gte": 1, "current_SALES_lte": max_sales_rank,
            "current_COUNT_NEW_gte": config.MIN_OFFER_COUNT, "current_COUNT_NEW_lte": config.MAX_OFFER_COUNT,
            "current_BUY_BOX_SHIPPING_gte": 1,
            # Discovery filters: actual seller count and SellerAmp alerts still require verification.
            "buyBoxIsAmazon": False,
            "buyBoxIsUnqualified": False,
            "buyBoxStatsTopSeller90_lte": 85,
            "buyBoxStatsSellerCount90_gte": 2,
            "sort": [["current_SALES", "asc"]],
            "perPage": per_page, "page": 0,
        }
        data = self._request("query", {}, 10 + math.ceil(per_page / 100), selection)
        return data.get("asinList") or []

    def get_product_stats(self, asins, stats_days=180, live=False):
        if not asins:
            return []
        # Callers keep batches small; never use a giant metered offer request.
        if len(asins) > 10 or (live and len(asins) != 1):
            raise KeepaError("Batch exceeds configured scanner size.")
        params = {"asin": ",".join(asins), "stats": stats_days}
        if live:
            # Only existing finalist requests receive the stock-history add-on.
            # Up to 2 additional tokens; do not issue a second product request.
            params.update({"offers": 20, "only-live-offers": 1, "update": 0,
                           "stock": 1, "history": 1, "days": 365})
        else:
            params["history"] = 0
        data = self._request("product", params, 15 if live else len(asins))
        return [p for p in (data.get("products") or []) if p.get("domainId") == self.domain]

    def root_categories(self):
        data = self._request("category", {"category": 0, "parents": 0}, 1)
        return {str(k): v for k, v in (data.get("categories") or {}).items()
                if v.get("domainId") == self.domain}

