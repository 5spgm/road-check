import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import chitose as c

U = timezone.utc
NOW = datetime(2026, 12, 31, 8, 40, tzinfo=U)
TAF = ("TAF RJCC 310505Z 3106/0112 14014KT 6000 -SHSN FEW005 BKN012 TEMPO 3106/3110 0700 SHSN VV005 "
       "TEMPO 3110/3112 1500 -SHSNRA FEW001 BKN005 TEMPO 3112/3118 2000 SHRA BR FEW005 BKN008 "
       "TEMPO 3118/3121 4000 -SHRASN BR BECMG 3121/0100 33016KT TEMPO 3121/0103 33020G30KT 0500 SHSN BLSN VV004")
def fl(*mins): return [{"actual_on": c.iso(NOW - timedelta(minutes=m))} for m in mins] + [{"actual_on": None}]

class T(unittest.TestCase):
    def test_metar(self):
        m = c.parse_metar("METAR RJCC 310830Z 14013KT 110V180 2300 -SHSN FEW005 SCT007 BKN009 M00/M01 Q1006", NOW)
        self.assertEqual((m["vis"], m["ceil"], m["level"], m["wx"]), (2300, 900, 1, ["弱い雪"]))
    def test_rvr_and_trend(self):
        m = c.parse_metar("METAR RJCC 310730Z 17004KT 100V230 1400 R19R/P2000N R19L/P2000N -SHSN FEW006 BKN011 M01/M02 Q1007 TEMPO 0300 +SN", NOW)
        self.assertEqual((m["rvr"], m["vis"], m["level"]), (2000, 1400, 1))
        self.assertEqual(c.judge(c.elements("36010KT 0300 R01L/0400N +SN VV001"))[0], 3)
    def test_calm(self): self.assertEqual(c.judge(c.elements("35008KT CAVOK"))[0], 0)
    def test_crosswind(self):
        self.assertEqual(c.judge(c.elements("26030G40KT 9999 FEW030"))[0], 3)
        self.assertEqual(c.crosswind(c.elements("35030KT")), 2)
    def test_taf_new_year(self):
        h = c.parse_taf(TAF, NOW); by = {x["t"]: x for x in h}
        self.assertEqual((h[0]["t"], h[-1]["t"]), ("2026-12-31T08:00:00Z", "2027-01-01T11:00:00Z"))
        self.assertEqual(by["2026-12-31T21:00:00Z"]["level"], 3); self.assertTrue(by["2026-12-31T21:00:00Z"]["temp"])
        self.assertEqual(by["2027-01-01T02:00:00Z"]["level"], 3)
        self.assertLess(by["2027-01-01T03:00:00Z"]["level"], 2)
    def test_24h(self): self.assertEqual(c.near(31, 24, NOW), datetime(2027, 1, 1, tzinfo=U))
    def test_landings(self):
        self.assertEqual(c.landings(fl(5, 12, 70), NOW)["level"], 0)
        self.assertEqual(c.landings(fl(35, 70), NOW)["level"], 2)
        self.assertEqual(c.landings(fl(75), NOW)["level"], 3)
        self.assertIsNone(c.landings([], NOW))
        self.assertEqual(c.landings(fl(75), NOW)["n60"], 0)
        n = NOW + timedelta(hours=8)
        self.assertEqual(c.landings(fl(5), n)["level"], 0)  # 夜間は判定しない
    def test_capped(self):
        self.assertFalse(c.landings(fl(3, 8), NOW)["capped"])
        self.assertTrue(c.landings(fl(*range(1, 16)), NOW)["capped"])
    def test_budget(self):
        u = lambda n, mins: {"usage": {"month": "2026-12", "n": n, "last": c.iso(NOW - timedelta(minutes=mins))}}
        self.assertEqual(c.aero_due(u(5, 30), NOW, 0), (5, "wait"))
        self.assertEqual(c.aero_due(u(5, 30), NOW, 1), (5, None))
        self.assertIsNotNone(c.aero_due(u(900, 90), NOW, 3)[1])
        self.assertEqual(c.aero_due(u(900, 90), datetime(2027, 1, 1, 0, tzinfo=U), 3), (0, None))
        self.assertIsNotNone(c.aero_due(None, NOW + timedelta(hours=8), 3)[1])
if __name__ == "__main__": unittest.main()
