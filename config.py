"""Amazon UK FBA candidate scanner; no purchasing or account actions."""
import os
try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None
if load_dotenv:
    load_dotenv()

KEEPA_API_KEY = os.getenv("KEEPA_API_KEY", "")
DOMAIN = 2
BRANDS = ["Ryobi", "BaByliss", "Fluval", "Logitech", "Philips", "Remington", "HyperX"]
BRAND_ALIASES = {
    "BaByliss": ["BaByliss", "BaBylissPRO", "BaByliss PRO"],
    "Logitech": ["Logitech", "Logitech G"],
}
MAX_SALES_RANK = 100_000     # discovery only, not green BSR
MIN_OFFER_COUNT = 3          # offers are a discovery proxy, not distinct sellers
MAX_OFFER_COUNT = 15           # conservative new-offer upper bound
MIN_RANK_DROPS = 50           # demand proxy, not units sold
RESULTS_PER_BRAND = 100        # same Product Finder charge: 10 + 1 per 100
SAMPLE_PER_BRAND = 5          # bounded to fit the existing 1-token/minute plan
LIVE_CHECKS_PER_BRAND = 1     # more expensive, 20 offers max per candidate
MAX_WAIT_SECONDS = 4 * 60 * 60
OUTPUT_DIR = "output"
EXCLUDED_ASINS = {
    "B07SVZ6SYW", "B001XRXY1G", "B07MTXLFXV", "B07DT9TTL2", "B01LPCPBQ4",
    "B0HBX8GS9N", "B0D94NPDMD",  # owner-confirmed PL/BB flags
}
