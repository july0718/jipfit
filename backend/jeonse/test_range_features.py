from decimal import Decimal
from hashlib import sha256
import unittest
from unittest.mock import Mock

import pandas as pd

from . import range_features as rf


T = 2026 * 12 + 11


class RangeFeatures(unittest.TestCase):
    def test_windows(self):
        rows = [("11110", "a", Decimal("60.0001"), T-lag, str(i), y, "서울 종로구 A")
                for i, (lag,y) in enumerate([(1,9999),(2,200),(7,300),(13,100),(14,700),
                                             (20,600),(21,100),(23,200),(24,500)])]
        rows.append(("11110", "b", Decimal("75"), T-3, "a", 300, None))
        h = pd.DataFrame(rows, columns=rf.KEY+["ym","rid","y","complex_id"])
        sale = pd.DataFrame({"sale_price":[5], "sale":[.2]}, index=["11110"])
        x = rf._features(h,T,sale)
        self.assertEqual(len(x), 1)
        a = x.iloc[0]
        self.assertEqual((a.n,a.n6,a.n3,a.age,a.band,a.band_n), (3,2,1,2,1,4))
        self.assertEqual((a.cur,a.q10,a.q90,a.old,a.exact_area), (200,120,280,150,Decimal("60.0001")))
        self.assertAlmostEqual(a.ratio, 200/60.0001/5)
        self.assertAlmostEqual(a.band_trend, 250/250-1)
        h.loc[h.ym.eq(T-2),"ym"] = T-6
        h = h[h.ym.ge(T-13)]
        a = rf._features(h,T,sale).iloc[0]
        self.assertEqual((a.cur,a.n3), (250,0))
        self.assertTrue(pd.isna(a.old) and pd.isna(a.gap))

    def test_contracts(self):
        db = Mock()
        editions, records = [], []
        for d in rf.DISTRICTS:
            for lag in [*range(2,14),21,22,23]:
                cid = len(editions)+1
                editions.append((d,rf._month(T-lag),cid,5,"hash","1","2"))
                for order, (right, rent) in enumerate([("", "0"), ("사용", "0"), ("", None),
                                                        ("", "0"), ("", "1")],1):
                    records.append((cid,order,"a",Decimal("45"),"신규",right,rent,"1,234",None,True))
        db.execute.side_effect = [Mock(fetchall=lambda: editions),records]
        h = rf._history(db,T,sha256())
        self.assertEqual(db.execute.call_args.args[1][0], list(rf.CANCEL_FIELDS))
        self.assertEqual(len(h), 750)
        self.assertTrue(h.rid.is_unique and h.y.eq(1234).all())
        records[0] = (*records[0][:-1], False)
        db.execute.side_effect = [Mock(fetchall=lambda: editions), records]
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            rf._history(db,T,sha256())
        db.execute.side_effect = [Mock(fetchall=lambda: editions[:-1])]
        with self.assertRaises(ValueError):
            rf._history(db,T,sha256())

    def test_sales(self):
        rows = [(f"서울 {name} a",60,T-lag,600 if lag>4 else 1200,60,i,False)
                for name in rf.NAMES for i,lag in enumerate(range(2,17))]
        rows += [("서울 종로구 a",60,T-2,99000,60,901,True)]
        db = Mock()
        db.execute.return_value.fetchall.return_value = rows
        x = rf._sales(db,T,sha256())
        self.assertTrue(x.sale.sub(.5).abs().lt(1e-12).all())
        self.assertEqual(db.execute.call_args.args[1], ("2025-08-01","2026-11-01"))
        with self.assertRaises(ValueError):
            rf.build(db, 2000*12)

    def test_area_collision(self):
        h = pd.DataFrame([("11110","a",Decimal(area),T-2,100,None)
                          for area in ("60","60.00000000000000001")],
                         columns=rf.KEY+["ym","y","complex_id"])
        with self.assertRaisesRegex(ValueError,"collide"):
            rf._features(h,T,None)


if __name__ == "__main__":
    unittest.main()
