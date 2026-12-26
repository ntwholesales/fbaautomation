import datetime as dt
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import config, main
from keepa_client import KeepaClient, KeepaError
from scoring import extract_fields, offer_evidence, passes_filters, competition_key, passes_live_filters

NOW=int(dt.datetime.now(dt.timezone.utc).timestamp()/60)-21564000
def series(entries):
    row=[-1]*19
    for i,v in entries.items(): row[i]=v
    return row

def product(asin="TESTASIN01",domain=2):
    return {"asin":asin,"domainId":domain,"title":"Example","brand":"Ryobi",
        "salesRankReference":1,"trackingSince":NOW-200*1440,"lastUpdate":NOW,
        "monthlySold":50,"lastSoldUpdate":NOW,
        "stats":{"current":series({1:2500,3:200,11:3,18:3000}),
                 "avg90":series({11:3,18:3500}),"avg30":series({18:3400}),
                 "salesRankDrops180":65,"lastOffersUpdate":NOW,"lastBuyBoxUpdate":NOW},
        "offersSuccessful":True,"liveOffersOrder":[0,1,2],
        "offers":[{"condition":1,"sellerId":"one","isFBA":True,"isAmazon":False,"lastSeen":NOW},
                  {"condition":1,"sellerId":"two","isFBA":False,"isAmazon":False,"lastSeen":NOW},
                  {"condition":1,"sellerId":"three","isFBA":False,"isAmazon":False,"lastSeen":NOW}]}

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
        self.assertEqual(f["new_sellers_verified"],3)
        self.assertEqual(f["fba_new_sellers"],1)
        self.assertIn("amazon.co.uk",f["amazon_url"])

    def test_wrong_domain_rejected(self):
        with self.assertRaises(ValueError):
            extract_fields(product(domain=1),"Ryobi",CATS)

    def test_missing_crowded_stale(self):
        for val in (16,-2):
            p=product(); p["stats"]["current"][11]=val
            self.assertEqual(offer_evidence(p),{})
        p=product();p["offersSuccessful"]=False
        self.assertEqual(offer_evidence(p),{})
        p=product();p["stats"]["lastOffersUpdate"]=NOW-1500
        self.assertEqual(offer_evidence(p),{})
        p=product();p["stats"]["current"][11]=4
        self.assertEqual(offer_evidence(p)["new_sellers_upper_bound"],4)
        self.assertIsNone(offer_evidence(p)["new_sellers_verified"])
        p=product();p["stats"]["lastBuyBoxUpdate"]=NOW-1500
        self.assertIsNone(extract_fields(p,"Ryobi",CATS)["conservative_price_gbp"])

    def test_wider_seller_bounds(self):
        for count in (3, 8, 9, 15, 16):
            p=product(); p["stats"]["current"][11]=count
            p["offers"]=[{"condition":1,"sellerId":f"seller{i}","isFBA":True,"isAmazon":False,"lastSeen":NOW} for i in range(count)]
            p["liveOffersOrder"]=list(range(count))
            f=extract_fields(p,"Ryobi",CATS)
            self.assertEqual(passes_live_filters(f,config),count<=15)
            if count<=15:
                self.assertEqual(f["new_sellers_verified"],count)
        p=product(); p["stats"]["current"][11]=15
        f=extract_fields(p,"Ryobi",CATS)
        self.assertEqual(f["new_sellers_upper_bound"],15)
        self.assertIsNone(f["new_sellers_verified"])
        self.assertFalse(passes_live_filters(f,config))

    def test_seller_dedup(self):
        p=product();p["offers"][1]["sellerId"]="one"
        self.assertEqual(offer_evidence(p)["new_sellers_verified"],2)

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
            self.assertEqual(st["min_offer_count"],3)
            self.assertEqual(st["max_offer_count"],15)

    def test_competition_before_demand(self):
        open_listing=extract_fields(product(),"Ryobi",CATS)
        dominant=dict(open_listing,amazon_buy_box_now=True,amazon_sells_it=True,
                      amazon_buy_box_share_180_pct=90, sales_rank_drops_180=5000)
        self.assertGreater(competition_key(open_listing),competition_key(dominant))
        self.assertFalse(passes_live_filters(dominant,config))
        self.assertTrue(passes_live_filters(open_listing,config))
        self.assertFalse(passes_live_filters(dict(open_listing,new_sellers_verified=2),config))
        self.assertFalse(passes_live_filters(dict(open_listing,new_sellers_verified=None),config))
        self.assertFalse(passes_filters(dict(open_listing,offer_count=2),config))

    def test_rotation_excludes_recent_and_owner_flagged(self):
        items=["ASIN"+str(i) for i in range(50)] + ["B0HBX8GS9N","B0D94NPDMD"]
        day=dt.date(2026,12,25)
        first=main.choose_sample(items,day,5)
        second=main.choose_sample(items,day+dt.timedelta(days=1),5,first)
        self.assertEqual(len(first),5)
        self.assertEqual(len(second),5)
        self.assertFalse(set(first)&set(second))
        self.assertFalse(set(first+second)&config.EXCLUDED_ASINS)

    def test_finder_budget_and_competition_filters(self):
        c=KeepaClient("placeholder")
        with patch.object(c,"_request",return_value={"asinList":["ASIN"]}) as request:
            c.find_asins_by_brand("Ryobi",100000,config.RESULTS_PER_BRAND)
            _,_,cost,selection=request.call_args.args
            self.assertEqual(cost,11)
            self.assertEqual(selection["current_COUNT_NEW_gte"],3)
            self.assertEqual(selection["current_COUNT_NEW_lte"],15)
            self.assertFalse(selection["buyBoxIsAmazon"])
            self.assertEqual(selection["buyBoxStatsSellerCount90_gte"],2)

if __name__=="__main__": unittest.main()
