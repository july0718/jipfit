"""Offline T13/T14 and district-month publication tests."""
from datetime import date
from decimal import Decimal
import unittest
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

import pandas as pd

import rental_ingest as ingest

TODAY = date(2026, 9, 20)
MONTH = pd.Period("2026-09", freq="M")
BASE = dict(sggCd="11530", umdNm="구로동", jibun="1", aptNm="가", excluUseAr="59.97",
            dealYear="2026", dealMonth="9", dealDay="5", deposit="30,000", monthlyRent="0",
            floor="3", buildYear="1990", contractType="신규")


def clean(*changes):
    return ingest.clean_month([BASE | fields for fields in changes], "11530", "202609", TODAY,
                              lambda dong, lot, name, day, year: "A" if lot == "1" else None)


def item(**changes):
    node = ET.Element("item")
    for key, value in (BASE | changes).items():
        ET.SubElement(node, key).text = value
    return node


class CleaningTests(unittest.TestCase):
    def test_cancellation_suppresses_identical_contract_in_either_order(self):
        cancelled = {"deposit": "30000.00", "cdealType": "O"}
        self.assertEqual(clean({}, cancelled), [])
        self.assertEqual(clean(cancelled, {}, {}, {"floor": "4"}), clean({"floor": "4"}))

    def test_t13_original_precision_and_numeric_duplicates(self):
        jeonse, monthly, zero_deposit = clean({}, {"deposit": "30000.0", "excluUseAr": "59.970"},
                                               {"monthlyRent": "60"}, {"deposit": "0", "monthlyRent": "95"})
        self.assertEqual(jeonse[:-1], ("11530", "A", 60, Decimal("59.97"), date(2026, 9, 5),
                                       3, 30000, 0, "jeonse", "new"))
        self.assertEqual(monthly[6:9], (30000, 60, "monthly"))
        self.assertEqual(zero_deposit[6:9], (0, 95, "monthly"))
        self.assertEqual(len(clean({}, {"floor": ""}, {"excluUseAr": "59.971"})), 3)

    def test_t13_invalid_source(self):
        for field, values in {
            "cdealType": ["O"], "cdealDay": ["20260910"], "cancelYn": ["Y"], "jibun": [""],
            "monthlyRent": ["", " ", "-1", "NaN", "Inf", "1,2"], "deposit": ["0", "-1", "Infinity", ""],
            "dealDay": ["21", "31", "0", "x"], "dealMonth": ["8"], "sggCd": ["11215"],
            "excluUseAr": ["", "-1", "NaN", "0", "Infinity"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assertEqual(clean({field: value}), [])

    def test_t14_right_takes_precedence(self):
        for fields, expected in [
            ({"useRRRight": "갱신요구권사용"}, "renewal"), ({"useRRRight": "Y"}, "renewal"),
            ({"contractType": "갱신"}, "renewal"), ({"contractType": ""}, "unknown"),
            ({"useRRRight": "미사용"}, "new"), ({"contractType": "미상"}, "unknown"),
        ]:
            self.assertEqual(clean(fields)[0][9], expected)
        self.assertEqual(len(clean({}, {"contractType": "갱신"}, {"contractType": ""})), 3)


class PublicationTests(unittest.TestCase):
    def test_response_page_number_required_only_for_public_collection(self):
        xml = ("<response><header><resultCode>000</resultCode></header>"
               "<body>{}<totalCount>0</totalCount></body></response>")
        self.assertEqual(ingest.source.parse_page(xml.format("")), ([], 0))
        for number in ("", "<pageNo>1</pageNo>", "<pageNo>2</pageNo>" * 2):
            with self.assertRaises(ingest.source.RentResponseError):
                ingest.source.parse_page(xml.format(number), expected_page=2)
        self.assertEqual(ingest.source.parse_page(xml.format("<pageNo>2</pageNo>"), expected_page=2), ([], 0))

    def test_repeat_or_missing_identity_aborts_snapshot(self):
        no_lot = item()
        no_lot.remove(no_lot.find("jibun"))
        batch = [item(), item(floor="4")]
        for pages in ([(batch, 4), (batch[::-1], 4)], [([no_lot], 1)], [([item(jibun="")], 1)]):
            client = MagicMock()
            client.page.side_effect = pages
            with self.assertRaises(ingest.source.RentResponseError):
                ingest.fetch_month(client, "11530", "202609")
            client.page.assert_any_call("11530", "202609", 1, verify_page=True)

    def test_missing_or_changed_page_and_wrong_district(self):
        for pages in ([([item()], 2), ([], 2)], [([item()], 2), ([item()], 3)], [([item(sggCd="11215")], 1)]):
            client = MagicMock()
            client.page.side_effect = pages
            with self.assertRaises(ingest.source.RentResponseError):
                ingest.fetch_month(client, "11530", "202609")

    def test_recollect_even_if_previously_published(self):
        client = MagicMock()
        client.page.side_effect = [([item()], 1), ([], 0)]
        self.assertEqual(ingest.fetch_month(client, "11530", "202609"), [BASE])
        self.assertEqual(ingest.fetch_month(client, "11530", "202609"), [])

    def test_incomplete_stored_snapshot_aborts_before_delete(self):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (2,)
        db.execute.return_value.fetchall.return_value = [(BASE,)]
        with self.assertRaises(ValueError):
            ingest.publish_month(db, "11530", MONTH, TODAY)
        self.assertFalse(any("DELETE" in call.args[0] for call in db.execute.call_args_list))

    @patch.object(ingest.source, "linker", return_value=lambda *args: "A")
    def test_replace_in_transaction_and_propagate_failure(self, linker):
        db = MagicMock()
        insert = db.cursor.return_value.__enter__.return_value.executemany
        insert.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            ingest.publish_month(db, "11530", MONTH, TODAY, [BASE])
        self.assertEqual(db.execute.call_args.args[1], ("11530", date(2026, 9, 1), date(2026, 10, 1)))
        self.assertIs(db.transaction.return_value.__exit__.call_args.args[0], RuntimeError)
        insert.side_effect = None
        self.assertEqual(ingest.publish_month(db, "11530", MONTH, TODAY, []), 0)


if __name__ == "__main__":
    unittest.main()
