import unittest, json
from datetime import datetime, timezone
from unittest.mock import patch
from skill_context import news, fundamentals, large_prints, historical, risk_gate, safe
from engine import plan, scan, FEE, SLIP

class ContextTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,3,13,0,tzinfo=timezone.utc)
    def test_risk_pass_and_remaining_day_budget(self):
        p=plan(100,100,100)
        self.assertEqual(risk_gate(p,100,100,100,FEE,SLIP),"PASS")
        self.assertTrue(risk_gate(p,100,100,102,FEE,SLIP).startswith("BLOCK"))
    def test_tampered_order(self):
        p=plan(100,100,100);p["qty"]*=2
        self.assertTrue(risk_gate(p,100,100,100,FEE,SLIP).startswith("BLOCK"))
    def test_news_age_and_symbol(self):
        rss=b"<rss><channel><item><title>Bitcoin exploit report</title><link>https://example.com/a</link><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate></item><item><title>Old Bitcoin news</title><link>https://example.com/b</link><pubDate>Wed, 02 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        with patch("skill_context.fetch",return_value=rss):
            items=news("https://example.com/rss",self.now)["headlines"]
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["symbols"],["BTCUSDT"])
        self.assertIn("security",items[0]["tags"])
    def test_large_trade_direction_and_stale(self):
        t=int(self.now.timestamp()*1000)
        rows=[{"a":1,"T":t,"p":"50000","q":"3","m":False},{"a":2,"T":t,"p":"50000","q":"2","m":True}]
        with patch("skill_context.jget",return_value=rows):
            result=large_prints("BTCUSDT",self.now)
            self.assertEqual(result["net_taker_usdt"],50000)
        rows[0]["T"]=rows[1]["T"]=t-999999
        with patch("skill_context.jget",return_value=rows):
            self.assertEqual(safe(large_prints,"BTCUSDT",self.now)["status"],"unavailable")
    def test_fundamentals(self):
        row={"id":"btc-bitcoin","last_updated":self.now.isoformat(),"circulating_supply":19,"max_supply":21,"quotes":{"USD":{"price":100,"market_cap":1900,"volume_24h":100}}}
        with patch("skill_context.jget",return_value=row):
            self.assertAlmostEqual(fundamentals("BTCUSDT",self.now)["circulating_to_max"],19/21)
    def test_historical_no_signal(self):
        bars=[(i*3600000,100,100,100,100,10) for i in range(250)]
        r=historical(bars,scan,plan,FEE,SLIP)
        self.assertEqual(r["episodes"],0)
        self.assertIsNone(r["mean_net_R"])
if __name__=="__main__": unittest.main()
