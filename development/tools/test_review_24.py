import unittest
from unittest.mock import patch

import review_24 as review


class ReviewTests(unittest.TestCase):
    def test_sf_cutoffs(self):
        for lag, issue, seen, last in ((14, "2025-11", "2025-09", "2023-09"),
                                       (12, "2025-09", "2025-07", "2023-07")):
            row = dict(month="2024-09", lag=str(lag), issue=issue, seen=seen,
                       last_u=last, base="0.02", bond="0.31")
            self.assertEqual(review.sf_values(row), (lag, (0.02, 0.31)))
            for field in ("issue", "seen", "last_u"):
                with self.subTest(lag=lag, field=field), self.assertRaises(ValueError):
                    review.sf_values({**row, field: review.shift(row[field], 1)})

    def test_reject_unapproved_bytes(self):
        with patch.object(review.Path, "read_bytes", return_value=b"changed"):
            with self.assertRaises(ValueError):
                review.read_rows("04_joint/predictions.csv")

    def test_probabilities(self):
        for p in ("NaN", "inf", "-0.01", "1.01"):
            with self.assertRaises(ValueError):
                review.probability(p)

    @unittest.skipUnless(review.SOURCE.is_dir(), "로컬 검토 원장 없음")
    def test_local_review(self):
        html = review.render()
        self.assertEqual(html.count("<option>"), 78)
        self.assertEqual(html.count("<section hidden>"), 78)
        self.assertEqual(html.count("하락확률"), 312)
        self.assertEqual(html.count("기존 SF "), 156)
        self.assertIn("2024-09 → 2026-09", html)
        self.assertIn("관측 상한 t+10 (2025-07)", html)
        self.assertIn("관측 상한 t+12 (2025-09)", html)
        self.assertIn("채권 0% 대조</b><strong>하락확률 0.77%", html)
        self.assertIn("기존 SF 25.34% · SF+채권 23.82%", html)
        self.assertIn(review.NOTICE, html)
        self.assertIn('<input type="checkbox" disabled> 급락 가정 OFF', html)
        self.assertIn("location.protocol === 'file:'", html)
        for token in ("fetch(", "/api/", "pair24", "Brier", "checked"):
            self.assertNotIn(token, html)
        self.assertNotIn(review.ROOT / "jipfit", review.OUTPUT.resolve().parents)
        for name in review.HASHES:
            review.read_rows(name)
