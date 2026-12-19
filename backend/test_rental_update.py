"""Offline checks for the updater, publication transaction and quota handling."""
import ast
from contextlib import redirect_stdout
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from io import BytesIO, StringIO
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pandas as pd

import refresh
import rental_update as job
from test_rental_ingest import BASE, item

NOW = datetime(2026, 9, 20, 10, tzinfo=job.source.KST)
TODAY = NOW.date()
T = pd.Period(TODAY, freq="M")
D = "11530"


def connection():
    db = MagicMock()
    db.execute.return_value.fetchone.side_effect = [(True,), None]
    db.execute.return_value.fetchall.return_value = []
    return db


class RentalUpdateTests(unittest.TestCase):
    def test_rental_refresh_has_no_model_writers(self):
        for module in (job, job.ingest, job.source):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    method = getattr(node.func, "attr", getattr(node.func, "id", ""))
                    self.assertNotIn(method, {"fit", "partial_fit", "train", "save_model",
                                              "dump", "to_pickle", "promote_model"})
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(".joblib", node.value)

    def test_missing_rent_kept_only_in_ledger(self):
        source = item()
        source.remove(source.find("monthlyRent"))
        client = MagicMock()
        client.page.return_value = ([source], 1)
        records = job.ingest.fetch_month(client, D, "202609")
        raw, clean = job.ingest.prepare_month(records, D, "202609", TODAY, lambda *args: "A")
        self.assertEqual(len(raw), 1)
        self.assertEqual(clean, [])

    def test_empty_manual_snapshot_does_not_delete(self):
        db = MagicMock()
        self.assertEqual(job.ingest.publish_month(db, D, T, TODAY, []), 0)
        self.assertFalse(any("DELETE" in c.args[0] for c in db.execute.call_args_list))
        db.cursor.assert_not_called()

    def setUp(self):
        clock = patch.object(job, "datetime")
        clock.start().now.return_value = NOW
        self.addCleanup(clock.stop)

    def test_recent_and_missing_only(self):
        jobs = list(job.pending_months([D], TODAY, {}))
        self.assertEqual([T.ordinal - m.ordinal for _, m in jobs], [*range(14), *range(21, 26)])
        latest = {(d, str(m)): TODAY for d, m in jobs}
        self.assertFalse(list(job.pending_months([D], TODAY, latest)))
        del latest[D, str(T - 23)]
        self.assertEqual(list(job.pending_months([D], TODAY.replace(day=21), latest)),
                         [(D, T - i) for i in (0, 1, 2, 23)])

    @patch.object(job.source, "linker", return_value=lambda *args: "A")
    def test_success_and_duplicate_event(self, linker):
        db, client = connection(), MagicMock()
        client.page.return_value = ([item(excluUseAr="59.97123", aptSeq="123", useRRRight="")] * 2, 2)
        db.execute.return_value.fetchall.return_value = [
            (d, str(m), TODAY) for d, m in job.pending_months([D], TODAY, {}) if m != T]
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (17,)
        self.assertEqual(job.update(db, client, [D], TODAY), 0)
        client.page.assert_called_once_with(D, "202609", 1, verify_page=True)
        stream = cursor.copy.return_value.__enter__.return_value
        raw = [call.args[0] for call in stream.write_row.call_args_list]
        self.assertEqual([r[:2] for r in raw], [(17, 1), (17, 2)])
        self.assertEqual(raw[0][3:6], ("123", "", Decimal("59.97123")))
        trade, = cursor.executemany.call_args.args[1]
        self.assertEqual(trade[-4:], (raw[0][-1], "123", "", 17))
        digest = cursor.execute.call_args.args[1][-1]
        cursor.fetchall.return_value = [(NOW, digest)]
        records = [BASE | dict(excluUseAr="59.97123", aptSeq="123", useRRRight="")] * 2
        self.assertEqual(job.ingest.publish_month(db, D, T, TODAY, records, collected_at=NOW), 1)
        with self.assertRaises(ValueError):
            job.ingest.publish_month(db, D, T, TODAY, [BASE], collected_at=NOW)
        cursor.copy.assert_called_once()
        cursor.executemany.assert_called_once()

    def test_cancelled_and_ambiguous_metadata(self):
        records = [BASE | dict(aptSeq=k, useRRRight="N") for k in ("a", "b")]
        raw, rows = job.ingest.prepare_month(records, D, "202609", TODAY, lambda *args: "A")
        self.assertEqual(rows[0][-2:], (None, "N"))
        raw, rows = job.ingest.prepare_month(records + [BASE | dict(cancelYn="Y")], D, "202609",
                                             TODAY, lambda *args: "A")
        self.assertFalse(rows)
        self.assertEqual([row[-1] for row in raw], [None] * 3)

    def test_stop_before_fetch(self):
        db, client = MagicMock(), MagicMock()
        db.execute.return_value.fetchone.side_effect = [(False,), (True,), (1,)]
        self.assertEqual(job.update(db, client, [D], TODAY.replace(day=1)), 0)
        self.assertEqual(job.update(db, client, [D], TODAY), 1)
        self.assertEqual(job.update(db, client, [D], TODAY), 2)
        client.page.assert_not_called()

    def test_empty_snapshot_keeps_previous_publication(self):
        db, client = connection(), MagicMock()
        client.page.return_value = ([], 0)
        with patch.object(job, "pending_months", return_value=[(D, T)]):
            self.assertEqual(job.update(db, client, [D], TODAY), 1)
        db.transaction.assert_not_called()

    @patch.object(job.source.sources.Pace, "wait")
    def test_quota_stops_first_request(self, wait):
        for reply, expected in (
            (HTTPError("https://x/?serviceKey=SECRET", 429, "", {}, None), "HTTP 429"),
            (BytesIO(b"<r><cmmMsgHeader><returnReasonCode>22</returnReasonCode></cmmMsgHeader></r>"), "portal 22"),
        ):
            with patch.object(job.source, "urlopen", side_effect=[reply]) as send, redirect_stdout(StringIO()) as out:
                db = connection()
                self.assertEqual(job.update(db, job.source.Client("SECRET"), [D], TODAY), 2)
                send.assert_called_once()
                self.assertIn("INSERT INTO rental_update_quota", db.execute.call_args.args[0])
                self.assertIn(expected, out.getvalue())
                self.assertNotIn("SECRET", out.getvalue())
                db.transaction.assert_not_called()

    @patch.object(job, "run", return_value=2)
    @patch("sys.argv", ["refresh.py", "--rentals-only", "--district", D])
    def test_explicit_exit_without_sales(self, run):
        with patch.object(refresh, "run_once") as sales, self.assertRaises(SystemExit) as stopped:
            refresh.main()
        run.assert_called_once_with([D])
        sales.assert_not_called()
        self.assertEqual(stopped.exception.code, 2)
