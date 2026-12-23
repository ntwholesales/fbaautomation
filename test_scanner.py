import datetime as dt
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import config, main
from keepa_client import KeepaClient, KeepaError
from scoring import extract_fields, offer_evidence, passes_filters

NOW=int(dt.datetime.now(dt.timezone.utc).timestamp()/60)-21564000
def series(entries):
    row=[-1]*19
    for i,v in entries.items(): row[i]=v
    return row

def product(asin="TESTASIN01",domain=2):
    return {"asin":asin,"domainId":domain,"title":"Example","brand":"Ryobi",
        "salesRankReference":1,"trackingSince":NOW-200*1440,"lastUpdate":NOW,
        "monthlySold":50,"lastSoldUpdate":NOW,
        "stats":{"current":series({1:2500,3:200,11:2,18:3000}),
                 "avg90":series({11:3,18:3500}),"avg30":series({18:3400}),
                 "salesRankDrops180":65,"lastOffersUpdate":NOW,"lastBuyBoxUpdate":NOW},
        "offersSuccessful":True,"liveOffersOrder":[0,1],
        "offers":[{"condition":1,"sellerId":"one","isFBA":True,"isAmazon":False,"lastSeen":NOW},
                  {"condition":1,"sellerId":"two","isFBA":False,"isAmazon":False,"lastSeen":NOW}]}

CATS={"1":{"name":"DIY","productCount":50000,"domainId":2}}

class ScannerTests(unittest.TestCase):
    def test_prices_demand_and_sellers(self):
        f=extract_fields(product(),"Ryobi",CATS)
        self.assertEqual(f["buy_box_gbp"],30)
        self.assertEqual(f["buy_box_avg90_gbp"],35)
        self.assertEqual(f["conservative_price_gbp"],30)
        self.assertEqual(f["sales_rank_drops_180"],65)
        self.assertEqual(f["amazon_bought_last_month_min"],50)
        self.assertEqual(f["bsr_percent_est"],0.4)
        self.assertTrue(passes_filters(f,config))
        self.assertEqual(f["new_sellers_verified"],2)
        self.assertEqual(f["fba_new_sellers"],1)
        self.assertIn("amazon.co.uk",f["amazon_url"])

    def test_wrong_domain_rejected(self):
        with self.assertRaises(ValueError):
            extract_fields(product(domain=1),"Ryobi",CATS)

    def test_missing_crowded_stale(self):
        for val in (9,-2):
            p=product(); p["stats"]["current"][11]=val
            self.assertEqual(offer_evidence(p),{})
        p=product();p["offersSuccessful"]=False
        self.assertEqual(offer_evidence(p),{})
        p=product();p["stats"]["lastOffersUpdate"]=NOW-1500
        self.assertEqual(offer_evidence(p),{})
        p=product();p["stats"]["current"][11]=3
        self.assertEqual(offer_evidence(p)["new_sellers_upper_bound"],3)
        self.assertIsNone(offer_evidence(p)["new_sellers_verified"])
        p=product();p["stats"]["lastBuyBoxUpdate"]=NOW-1500
        self.assertIsNone(extract_fields(p,"Ryobi",CATS)["conservative_price_gbp"])

    def test_seller_dedup(self):
        p=product();p["offers"][1]["sellerId"]="one"
        self.assertEqual(offer_evidence(p)["new_sellers_verified"],1)

    def test_bounded_wait(self):
        c=KeepaClient("placeholder",max_wait_seconds=100)
        c._remember({"tokensLeft":-1,"refillRate":1,"refillIn":1000,"tokensConsumed":0})
        with patch("keepa_client.time.sleep") as sleep:
            c._wait_for(1)
            sleep.assert_called_once()
        self.assertGreater(c.waited,60)
        with self.assertRaises(KeepaError): c._wait_for(20)

    def test_request_transport_and_rate_limit(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        first=Mock(status_code=429);first.json.return_value={"tokensLeft":-1,"refillRate":1,"refillIn":1000,"tokensConsumed":0}
        second=Mock(status_code=200);second.json.return_value={"tokensLeft":5,"tokensConsumed":1,"products":[product()]}
        get=Mock(side_effect=[first,second])
        fake=SimpleNamespace(get=get,RequestException=RuntimeError)
        c=KeepaClient("placeholder",max_wait_seconds=150)
        with patch("keepa_client.requests",fake), patch("keepa_client.time.sleep"):
            result=c.get_product_stats(["TESTASIN01"])
        self.assertEqual(result[0]["domainId"],2)
        self.assertEqual(get.call_count,2)
        self.assertEqual(get.call_args.kwargs["params"]["domain"],2)
        self.assertEqual(get.call_args.kwargs["params"]["stats"],180)
        self.assertEqual(c.consumed,1)

    def test_entry_point_seven_brands_and_outputs(self):
        class Fake:
            consumed=10
            def root_categories(self):return CATS
            def find_asins_by_brand(self,brand,*args):return [brand.replace(" ","")+"_ASIN"]
            def get_product_stats(self,asins,**kwargs):return [product(a) for a in asins]
        with tempfile.TemporaryDirectory() as d:
            rows=main.run(Fake(),Path(d))
            self.assertEqual(len(rows),7)
            self.assertEqual([r["brand"] for r in rows],config.BRANDS)
            self.assertTrue((Path(d)/"latest.csv").exists())
            import json
            st=json.loads((Path(d)/"latest_status.json").read_text())
            self.assertEqual(st["brands_completed"],config.BRANDS)
            self.assertFalse(st["partial"])

if __name__=="__main__": unittest.main()
