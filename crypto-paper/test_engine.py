import unittest
from datetime import datetime, timezone, timedelta
from engine import initial, plan, scan, step, FEE, SLIP
class EngineTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,2,21,10,tzinfo=timezone.utc)
    def test_risk(self):
        p=plan(100,100,100)
        self.assertLessEqual(p["planned_risk"],1.000001)
        self.assertLessEqual(p["cost"],100.000001)
        loss=p["cost"]-p["qty"]*p["stop"]*(1-SLIP)*(1-FEE)
        gain=p["qty"]*p["target"]*(1-SLIP)*(1-FEE)-p["cost"]
        self.assertAlmostEqual(gain/loss,2)
    def test_missing_data(self):
        s=step(initial(self.now),{},{"BTCUSDT":"offline"},self.now)
        self.assertEqual(s["cash"],100)
        self.assertEqual(s["trades"],[])
        self.assertEqual(s["runs"][-1]["action"],"WAIT")
    def test_duplicate(self):
        s=step(initial(self.now),{}, {},self.now)
        step(s,{}, {},self.now)
        self.assertEqual(len(s["runs"]),1)
    def test_flat(self):
        bars=[(i*3600000,100,100,100,100,10) for i in range(250)]
        self.assertFalse(scan(bars)["signal"])
    def test_first_run_no_trade(self):
        bars=[(i*3600000,100,100,100,100,10) for i in range(250)]
        s=step(initial(self.now),{"BTCUSDT":(bars,100)}, {},self.now)
        self.assertEqual(s["trades"],[])
if __name__=="__main__": unittest.main()
