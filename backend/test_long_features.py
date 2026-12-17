"""Tests for Step 3 long-horizon collectors and feature providers (no network, no skips)."""
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pandas as pd

import building_ledger
import feature_registry
from feature_providers import complex_fundamentals, long_macro, supply_pipeline
import macro_series
from model_lab.export_panel import provider_columns
from molit import area_group
import redevelopment


class CollectorHelperTests(unittest.TestCase):
    def test_macro_series_supply_and_household_extraction(self):
        supply_rows = [
            {"C1_NM": "서울", "C2_NM": "계", "PRD_DE": "202501", "DT": "1000"},
            {"C1_NM": "경기", "C2_NM": "계", "PRD_DE": "202501", "DT": "3000"},
            {"C1_NM": "인천", "C2_NM": "계", "PRD_DE": "202501", "DT": "500"},
            {"C1_NM": "부산", "C2_NM": "계", "PRD_DE": "202501", "DT": "800"},
        ]
        seoul, metro = macro_series.extract_metro_supply(supply_rows)
        self.assertEqual(seoul["2025-01"], 1000.0)
        self.assertEqual(metro["2025-01"], 4500.0)

        hh_rows = [
            {"ITM_ID": "T1", "C1": "11", "C1_NM": "서울특별시", "PRD_DE": "202501", "DT": "4400000"},
            {"ITM_ID": "T1", "C1": "11215", "C1_NM": "광진구", "PRD_DE": "202501", "DT": "170000"},
            {"ITM_ID": "T1", "C1": "11140", "C1_NM": "중구", "PRD_DE": "202501", "DT": "70000"},
            {"ITM_ID": "T1", "C1": "26110", "C1_NM": "중구", "PRD_DE": "202501", "DT": "22000"},
            {"ITM_ID": "other", "C1": "11140", "C1_NM": "중구", "PRD_DE": "202501", "DT": "80000"},
        ]
        hh = macro_series.extract_seoul_households(hh_rows)
        self.assertEqual(hh["SEOUL"]["2025-01"], 4400000.0)
        self.assertEqual(hh["11215"]["2025-01"], 170000.0)
        self.assertEqual(hh["11140"]["2025-01"], 70000.0)
        self.assertEqual(set(hh), {"SEOUL", "11215", "11140"})

    def test_building_ledger_summary(self):
        recap = [{"platArea": "10000", "totArea": "24000", "bcRat": "18.5", "vlRat": "210.0", "hhldCnt": "300", "mainBldCnt": "4"}]
        self.assertEqual(building_ledger.summarize_ledger_items(recap), (10000.0, 24000.0, 18.5, 210.0, 300, 4))

    def test_building_ledger_uses_verified_parcels_and_reports_unmatched(self):
        known = "서울특별시 광진구 구의동"
        unknown = "서울특별시 광진구 광장동"
        lots = [(known, "631-1"), (known, "산0012-0003"), (known, "0042"), (unknown, "7")]
        targets = [{"complex_id": f"{place}|{lot}|단지", "address": f"{place} {lot}"} for place, lot in lots]
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchall.return_value = targets
        response = {"response": {"header": {"resultCode": "00"}, "body": {"items": {}}}}
        with TemporaryDirectory() as raw_dir:
            root = Path(raw_dir)
            trade_detail = root / "reference" / "trade_detail"
            trade_detail.mkdir(parents=True)
            (trade_detail / "test.json").write_text(
                json.dumps({"rows": [{"sggCd": "11215", "umdNm": "구의동", "umdCd": "10300"}]}),
                encoding="utf-8",
            )
            output = StringIO()
            with patch.object(building_ledger, "data_dir", return_value=root), redirect_stdout(output), \
                 patch.object(building_ledger, "urlopen",
                              side_effect=lambda *a, **k: BytesIO(json.dumps(response).encode())) as opened:
                self.assertEqual(building_ledger.collect(db, "test-key"), 0)
        self.assertNotIn("regions", cursor.execute.call_args.args[0])
        self.assertIn("1 unmatched parcels", output.getvalue())
        expected = [("0", "0631", "0001"), ("1", "0012", "0003"), ("0", "0042", "0000")]
        self.assertEqual(opened.call_count, 6)
        for index, call in enumerate(opened.call_args_list):
            query = parse_qs(urlsplit(call.args[0].full_url).query)
            self.assertEqual((query["sigunguCd"][0], query["bjdongCd"][0]), ("11215", "10300"))
            self.assertEqual(tuple(query[key][0] for key in ("platGbCd", "bun", "ji")), expected[index // 2])

    def test_building_probe_distinguishes_link_from_parcel_match(self):
        parcel = {"sigunguCd": "11215", "bjdongCd": "10300", "platGbCd": "0", "bun": "631", "ji": "1"}
        for rows, expected in (([], False), ([parcel], True), ([{**parcel, "ji": "2"}], False)):
            with self.subTest(rows=rows), patch.object(building_ledger, "_query_hub", return_value=rows) as query:
                output = StringIO()
                with redirect_stdout(output):
                    status = building_ledger.probe_guui_parcel("test-key")
                query.assert_called_once_with(building_ledger.RECAP_URL, "test-key", num_rows=1,
                                              **{**parcel, "bun": "0631", "ji": "0001"})
                result = json.loads(output.getvalue())
                self.assertEqual(result["api_status"], "success")
                self.assertEqual(result["parcel_match"], expected)
                self.assertEqual(status, 0 if expected else 1)
                self.assertNotIn("test-key", output.getvalue())

    def test_kosis_non_json_diagnostics_do_not_expose_request_or_body(self):
        url = "https://example.invalid/?apiKey=test-key"
        samples = ((b"", "empty"), (b"<html>test-key</html>", "HTML"),
                   (b"<error>test-key</error>", "XML/markup"), (b'{"test-key"', "malformed JSON"))
        for body, kind in samples:
            with self.subTest(kind=kind):
                response = MagicMock()
                response.__enter__.return_value = response
                response.read.return_value = body
                response.status = 200
                response.headers.get_content_type.return_value = "text/plain"
                response.geturl.return_value = url
                with patch.object(macro_series.urllib.request, "urlopen", return_value=response):
                    with self.assertRaises(ValueError) as caught:
                        macro_series._fetch_json(url, "KOSIS test metadata")
                self.assertIn(f"received {kind} (HTTP 200", str(caught.exception))
                self.assertNotIn("test-key", str(caught.exception))

    def test_kosis_xml_metadata_probe(self):
        label = "KOSIS DT_1B040B3 metadata"
        body = b"<result><row><objId>A</objId><itmId>11</itmId><itmNm>Seoul</itmNm></row></result>"
        with patch.object(macro_series, "_fetch_payload", return_value=(body, 200, "text/xml", False)) as fetch, \
             patch.dict(macro_series.os.environ, {"KOSIS_API_KEY": "test-key"}), redirect_stdout(StringIO()) as out:
            self.assertEqual(macro_series.main([
                "probe", "--table", "DT_1B040B3", "--metadata", "--metadata-format", "xml",
            ]), 0)
        url, request_label = fetch.call_args.args
        self.assertEqual(request_label, label)
        query = parse_qs(urlsplit(url).query)
        self.assertEqual((query["format"], query["type"]), (["xml"], ["ITM"]))
        self.assertIn('"ITM_ID": "11"', out.getvalue())
        self.assertNotIn("test-key", out.getvalue())

        error = b"<error><err>21</err><errMsg>test-key</errMsg></error>"
        with patch.object(macro_series, "_fetch_payload", return_value=(error, 200, "text/xml", False)):
            with self.assertRaisesRegex(ValueError, r"API error \(code 21\)$"):
                macro_series._fetch_kosis_metadata_xml(url, label)

    def test_kosis_metadata_and_single_classification_probe(self):
        metadata = [{"OBJ_ID": "region", "ITM_ID": "11", "ITM_NM": "서울특별시"}]
        with patch.object(macro_series, "_fetch_json", side_effect=[metadata, []]) as fetch, \
             patch.dict(macro_series.os.environ, {"KOSIS_API_KEY": "test-key"}), redirect_stdout(StringIO()) as out:
            self.assertEqual(macro_series.main(["probe", "--table", "DT_1B040B3", "--metadata"]), 0)
            self.assertEqual(macro_series.main([
                "probe", "--table", "DT_1B040B3",
            ]), 0)
        first, second = [parse_qs(urlsplit(call.args[0]).query) for call in fetch.call_args_list]
        self.assertEqual((first["method"], first["type"], first["orgId"]), (["getMeta"], ["ITM"], ["101"]))
        expected_codes = {"11", *macro_series.DISTRICTS}
        self.assertEqual(set(second["objL1"][0].split("+")), expected_codes)
        self.assertEqual(second["itmId"], ["T1"])
        self.assertNotIn("objL2", second)
        self.assertIn("서울특별시", out.getvalue())
        self.assertNotIn("test-key", out.getvalue())

    def test_kosis_bisects_cell_limits_with_no_overlap(self):
        calls = []

        def response(url, label):
            query = parse_qs(urlsplit(url).query)
            start, end = (query[field][0] for field in ("startPrdDe", "endPrdDe"))
            calls.append((start, end))
            if start != end:
                return {"err": 31}
            if start == "202501":
                return {"err": 30}
            return [{"PRD_DE": start, "PRD_SE": "M", "DT": 0}]

        with patch.object(macro_series, "_fetch_json", side_effect=response):
            result = list(macro_series._kosis_windows("key", "116", "table", "2024-12", "2025-03"))
        self.assertEqual([r["PRD_DE"] for r in result], ["202412", "202502", "202503"])
        self.assertEqual([a for a, b in calls if a == b], ["202412", "202501", "202502", "202503"])
        with patch.object(macro_series, "_fetch_json", return_value={"err": 31}):
            with self.assertRaisesRegex(ValueError, r"116/table 2025-01\.\.2025-01: cell limit"):
                list(macro_series._kosis_windows("key", "116", "table", "2025-01", "2025-01"))

    def test_year_to_date_totals_become_monthly_values(self):
        totals = {"2024-11": 30.0, "2024-12": 50.0, "2025-01": 2.0, "2025-02": 7.0, "2025-03": 6.0, "2025-05": 20.0}
        self.assertEqual(macro_series.monthly_from_cumulative(totals),
                         {"2024-12": 20.0, "2025-01": 2.0, "2025-02": 5.0, "2025-03": -1.0})

    def test_kosis_waits_out_the_minute_call_limit(self):
        answers = [{"err": "40"}, [{"PRD_DE": "202501", "PRD_SE": "M", "DT": 1}]]
        with patch.object(macro_series, "_fetch_json", side_effect=answers), \
             patch.object(macro_series.time, "sleep") as sleep, redirect_stdout(StringIO()):
            rows = macro_series._kosis_fetch_raw("key", "116", "table", "2025-01", "2025-01")
        self.assertEqual((len(rows), sleep.call_count), (1, 1))
        with patch.object(macro_series, "_fetch_json", return_value={"err": "40"}), \
             patch.object(macro_series.time, "sleep") as sleep, redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, "code 40"):
                macro_series._kosis_fetch_raw("key", "116", "table", "2025-01", "2025-01")
        self.assertEqual(sleep.call_count, macro_series.KOSIS_LIMIT_RETRIES)

    def test_macro_collection_refuses_empty_source_and_does_not_publish(self):
        with patch.object(macro_series, "fetch_ecos_series", return_value={}), \
             patch.object(macro_series, "write_csv") as write, \
             patch.dict(macro_series.os.environ, {"KOSIS_API_KEY": "test-key", "ECOS_API_KEY": "test-key"}):
            with self.assertRaisesRegex(SystemExit, "ECOS 901Y009/0.*zero valid observations"):
                macro_series.main(["refresh", "--csv-only"])
        write.assert_not_called()
        with patch.object(macro_series, "fetch_ecos_series", return_value={"2025-01": 1}), \
             patch.object(macro_series, "fetch_kosis_jeonse_indexes", return_value={}), \
             patch.object(macro_series, "_kosis_fetch_raw", return_value=[]):
            with self.assertRaisesRegex(ValueError, "DT_MLTM_1946.*zero valid observations"):
                macro_series.collect_all("ecos", "kosis", "2025-01")

    def test_kosis_supply_probes_request_declared_totals_and_region_levels(self):
        cases = {
            "DT_MLTM_5386": {
                "itmId": "13103766971T1", "objL1": "13102766971A.0001", "objL2": "13102766971B.0001",
                "objL3": "13102766971C.0002+13102766971C.0003+13102766971C.0004",
            },
            "DT_MLTM_5328": {
                "itmId": "13103871088T1", "objL1": "13102871088A.0002+13102871088A.0006+13102871088A.0010",
                "objL2": "13102871088B.0002", "objL3": "13102871088C.0001",
                "objL4": "13102871088D.0001",
            },
        }
        for table, expected in cases.items():
            with self.subTest(table=table), patch.dict(macro_series.os.environ, {"KOSIS_API_KEY": "key"}), \
                 patch.object(macro_series, "_fetch_json", return_value=[]) as fetch, redirect_stdout(StringIO()):
                macro_series.main(["probe", "--table", table, "--end-month", "2025-01"])
            query = parse_qs(urlsplit(fetch.call_args.args[0]).query)
            self.assertEqual({field: query[field][0] for field in expected}, expected)

        rows = [
            {"ITM_ID": "13103766971T1", "C1": "13102766971A.0001", "C2": "13102766971B.0001",
             "C3": f"13102766971C.000{region}", "PRD_DE": "202501", "DT": value}
            for region, value in ((2, 0), (3, 4), (4, 6))
        ]
        self.assertEqual(macro_series.extract_metro_supply(rows, "DT_MLTM_5386"),
                         ({"2025-01": 0.0}, {"2025-01": 10.0}))
        with self.assertRaisesRegex(ValueError, "unexpected supply item or classification"):
            macro_series.extract_metro_supply([{**rows[0], "C2": "13102766971B.0002"}], "DT_MLTM_5386")

    def test_kosis_partial_metro_is_missing_and_zero_is_valid(self):
        rows = [
            {"C1_NM": "서울", "PRD_DE": "202501", "DT": "0"},
            {"C1_NM": "경기", "PRD_DE": "202501", "DT": "1"},
            {"C1_NM": "인천", "PRD_DE": "202501", "DT": "-"},
        ]
        self.assertEqual(macro_series.extract_metro_supply(rows), ({"2025-01": 0.0}, {}))

    def test_redevelopment_snapshot_feeds_panel_only_after_publication(self):
        first = date(2025, 9, 2)
        second = date(2025, 11, 9)
        with TemporaryDirectory() as directory:
            sample = Path(directory) / "projects.csv"
            header = ",".join(redevelopment.SNAPSHOT_COLUMNS) + "\n"
            row = "probe,other,External project,37.543,127.08,827,2025-08-01,,"
            sample.write_text(header + row + ",active,fixture\n", encoding="utf-8")
            active = redevelopment.read_snapshot(sample, first)
            sample.write_text(header + row + "2025-11-01,completed,fixture\n", encoding="utf-8")
            completed = redevelopment.read_snapshot(sample, second)
            with self.assertRaisesRegex(ValueError, "invalid or duplicate"):
                redevelopment.read_snapshot(sample, first)

        cid = "probe|probe|reference"
        queries = []

        def execute(sql, params=()):
            queries.append(sql)
            result = MagicMock()
            if "to_regclass('district_monthly_indicators')" in sql:
                result.fetchone.return_value = (None,)
            elif "to_regclass('redevelopment_project_snapshots')" in sql:
                result.fetchone.return_value = ("present",)
            elif "FROM complexes" in sql:
                result.fetchall.return_value = [(cid, 37.54, 127.08)]
            elif "FROM redevelopment_project_snapshots" in sql:
                result.fetchall.return_value = [
                    (date(2025, 12, 10), False, completed), (second, True, completed), (first, True, active),
                ]
            else:
                self.fail(f"unexpected SQL: {sql}")
            return result

        db = MagicMock()
        db.execute.side_effect = execute
        months = pd.period_range("2025-09", "2026-01", freq="M")
        frame = pd.DataFrame({"complex_id": cid, "area_group": 60, "month": months.astype(str)})
        with redirect_stdout(StringIO()):
            result = provider_columns(db, frame, months, [supply_pipeline])
        values = result.redev_approved_1km_hh.tolist()
        self.assertEqual(values[1:4], [827, 827, 0])
        self.assertTrue(math.isnan(values[0]) and math.isnan(values[-1]))
        self.assertEqual(result.supply_missing.tolist(), ["redev_unpublished", "ok", "ok", "ok", "redev_partial"])
        self.assertEqual(sum("FROM redevelopment_project_snapshots" in sql for sql in queries), 1)

    def test_redevelopment_normalize_api_projects_filters_dates_and_coverage(self):
        published_on = date(2026, 12, 1)
        rows = [
            {
                "ZONE_CD": "P-FUTURE",
                "ZONE_NM": "미래인가구역",
                "BJDONG_NM": "구의동",
                "ADDR": "서울특별시 광진구 구의동 1",
                "HSHLD_CNT": "500",
                "BIZ_APPR_YMD": "2026-12-05",
                "LAT": "37.54",
                "LON": "127.08",
            },
            {
                "ZONE_CD": "P-ACTIVE",
                "ZONE_NM": "진행구역",
                "BJDONG_NM": "구의동",
                "ADDR": "서울특별시 광진구 구의동 2",
                "HSHLD_CNT": "1,200",
                "BIZ_APPR_YMD": "20250501",
                "CMPL_YMD": "2026.12.10",
                "LAT": "37.541",
                "LON": "127.081",
            },
            {
                "ZONE_CD": "P-DONE",
                "ZONE_NM": "준공구역",
                "BJDONG_NM": "구의동",
                "ADDR": "서울특별시 광진구 구의동 3",
                "HSHLD_CNT": "800",
                "BIZ_APPR_YMD": "2024/01/01",
                "CMPL_YMD": "2025-06-01",
                "LAT": "37.542",
                "LON": "127.082",
            },
        ]
        projects, complete = redevelopment.normalize_api_projects(rows, published_on, {}, service_label="TbSeoulRedevStatus")
        self.assertFalse(complete)
        self.assertEqual([p["project_id"] for p in projects], ["P-ACTIVE", "P-DONE"])
        self.assertEqual(projects[0]["completion_status"], "active")
        self.assertIsNone(projects[0]["completed_on"])
        self.assertEqual(projects[0]["planned_households"], 1200)
        self.assertEqual(projects[1]["completion_status"], "completed")
        self.assertEqual(projects[1]["completed_on"], "2025-06-01")

        def make_batch(total, with_coords):
            return [
                {
                    "ZONE_CD": f"Z-{i}",
                    "ZONE_NM": f"구역{i}",
                    "BJDONG_NM": "구의동",
                    "HSHLD_CNT": "100",
                    "BIZ_APPR_YMD": "2025-01-01",
                    **({"LAT": "37.54", "LON": "127.08"} if i < with_coords else {}),
                }
                for i in range(total)
            ]

        _, cov_49 = redevelopment.normalize_api_projects(make_batch(49, 49), published_on, {})
        _, cov_47_of_50 = redevelopment.normalize_api_projects(make_batch(50, 47), published_on, {})
        _, cov_48_of_50 = redevelopment.normalize_api_projects(make_batch(50, 48), published_on, {})
        self.assertFalse(cov_49)
        self.assertFalse(cov_47_of_50)
        self.assertTrue(cov_48_of_50)

    def test_redevelopment_reads_the_real_tbseoulredevstatus_fields(self):
        # Field names as the Seoul Open API sends them (probe of 2026-12-02).
        row = {"CODE": "2730", "SEQ_NO": "350", "ZONE_NM": "대선제분1구역5지구", "DISTRICT": "영등포구",
               "JIBUN_ADDR": "문래동3가8-2", "ROAD_ADDR": "영신로23길17", "TOT_BUILT_HOUSEHOLDS": "300",
               "BIZ_IMPLEMENTATION_INIT_YMD": "2025-06-19", "BIZ_IMPLEMENTATION_LAST_YMD": "",
               "MGMT_DISPOSITION_INIT_YMD": "2026-03-16", "BIZ_STAGE": "관리처분"}
        address = "서울특별시 영등포구 문래동3가 8-2"
        projects, _ = redevelopment.normalize_api_projects([row], date(2026, 12, 1), {address: (37.51, 126.89)})
        self.assertEqual(len(projects), 1)
        project = projects[0]
        self.assertEqual((project["project_id"], project["dong"], project["planned_households"]),
                         ("2730", "문래동3가", 300))
        self.assertEqual((project["project_approved_on"], project["management_disposal_on"]),
                         ("2025-06-19", "2026-03-16"))
        for lot, gu, expected in (("목2동523-45번지일대", "양천구", ("목2동", "서울특별시 양천구 목2동 523-45")),
                                  ("양천구목동903", "양천구", ("목동", "서울특별시 양천구 목동 903")),
                                  ("신설동91-1일원", "동대문구", ("신설동", "서울특별시 동대문구 신설동 91-1"))):
            self.assertEqual(redevelopment._seoul_lot({"DISTRICT": gu, "JIBUN_ADDR": lot}), expected)

    def test_redevelopment_geocode_addresses_skips_http_on_cache_hit(self):
        db = MagicMock()
        db.execute.return_value.fetchall.return_value = [("광진구 구의동 1", 37.54, 127.08)]
        with patch.object(redevelopment, "_http_get_json") as http_get:
            coords = redevelopment.geocode_addresses(db, ["광진구 구의동 1"], "id", "secret")
        http_get.assert_not_called()
        self.assertEqual(coords["광진구 구의동 1"], (37.54, 127.08))

    def test_redevelopment_collect_monthly_skips_same_month_complete_snapshot(self):
        db = MagicMock()
        db.__enter__.return_value = db
        db.execute.return_value.fetchone.return_value = (date(2026, 12, 1),)
        with patch.dict(redevelopment.os.environ, {"SEOUL_DATA_API_KEY": "test-key"}), \
                patch.object(redevelopment.psycopg, "connect", return_value=db), \
                patch.object(redevelopment, "fetch_seoul_redevelopment") as fetch_api:
            result = redevelopment.collect_monthly(date(2026, 12, 15))
        fetch_api.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertEqual(result["existing_published_on"], "2026-12-01")


class LongProviderTests(unittest.TestCase):
    def test_all_new_providers_pass_feature_registry_rules(self):
        defs = feature_registry.provider_definitions([supply_pipeline, long_macro, complex_fundamentals])
        self.assertIn("seoul_starts_12m_ratio", defs)
        self.assertIn("redev_approved_1km_hh", defs)
        self.assertIn("real_mortgage_rate", defs)
        self.assertIn("recon_headroom", defs)

    def test_supply_pipeline_blocks_future_releases_and_excludes_self_complex(self):
        complexes = {"서울특별시 광진구 구의동|1|현대": (37.5400, 127.0800)}
        keys = pd.DataFrame({"complex_id": ["서울특별시 광진구 구의동|1|현대"], "area_group": [84]})
        # The expected reference month is November, while its actual release can be delayed.
        indicators = [("SEOUL", "2025-11", "households", 100000.0, date(2025, 12, 15))]
        for month in pd.period_range("2024-12", "2025-11", freq="M"):
            released = (month + 2).start_time.date()
            indicators.append(("SEOUL", str(month), "starts", 1000.0, released))
        indicators.append(("SEOUL", "2025-12", "starts", 999999.0, date(2026, 2, 1)))

        # 3 renewal projects:
        # 1) Self (10m away, 500 hh) -> MUST BE EXCLUDED
        # 2) Nearby external approved before anchor (400m away, 800 hh) -> INCLUDED
        # 3) Nearby external approved AFTER anchor (400m away, 900 hh) -> EXCLUDED
        renewals = [
            ("구의동", "현대정비", 37.54005, 127.0800, 500, date(2025, 1, 1), None, None),
            ("구의동", "외부1구역", 37.5435, 127.0800, 800, date(2025, 6, 1), None, None),
            ("구의동", "미래구역", 37.5435, 127.0800, 900, date(2026, 2, 1), None, None),
        ]
        # The release table says each month is out on the 1st of the second month after it.
        schedule = {("starts", str(month)): (month + 2).start_time.date()
                    for month in pd.period_range("2024-12", "2025-12", freq="M")}
        with patch.dict(macro_series.SUPPLY_RELEASES, schedule, clear=True):
            out = supply_pipeline.compute_frame(complexes, indicators, renewals, keys, "2026-01")
            self.assertAlmostEqual(out.seoul_starts_12m_ratio.iloc[0], 12000.0 / 100000.0)
            self.assertEqual(out.redev_approved_1km_hh.iloc[0], 800.0)
            # December is due at the next anchor. If its release is delayed by one day, no older total is used.
            indicators[-1] = (*indicators[-1][:-1], date(2026, 2, 2))
            delayed = supply_pipeline.compute_frame(complexes, indicators, renewals, keys, "2026-02")
            self.assertTrue(math.isnan(delayed.seoul_starts_12m_ratio.iloc[0]))

    def test_long_macro_respects_available_at_and_computes_spreads(self):
        keys = pd.DataFrame({"complex_id": ["서울특별시 광진구 구의동|1|현대"], "area_group": [84]})
        indicators = [
            ("KR", "2024-11", "cpi", 100.0, date(2024, 12, 5)),
            ("KR", "2025-11", "cpi", 103.0, date(2025, 12, 5)),
            ("KR", "2025-12", "cpi", 200.0, date(2026, 1, 5)),  # Future on 2026-01-01!
            ("KR", "2025-12", "ktb3y", 3.0, date(2026, 1, 1)),
            ("KR", "2025-12", "ktb10y", 3.6, date(2026, 1, 1)),
            ("KR", "2025-12", "housing_csi", 112.0, date(2026, 1, 1)),
            ("11215", "2024-11", "jeonse_index", 100.0, date(2024, 12, 31)),
            ("11215", "2025-11", "jeonse_index", 105.0, date(2025, 12, 31)),
            ("11215", "2024-11", "households", 100000.0, date(2024, 12, 15)),
            ("11215", "2025-11", "households", 102000.0, date(2025, 12, 15)),
        ]
        sale_indexes = {"11215": {"2025-11": 110.0}}
        out = long_macro.compute_frame(indicators, keys, "2026-01", sale_indexes=sale_indexes)
        self.assertAlmostEqual(out.cpi_yoy.iloc[0], 3.0)
        self.assertAlmostEqual(out.term_spread.iloc[0], 0.6)
        self.assertAlmostEqual(out.housing_csi.iloc[0], 112.0)
        self.assertAlmostEqual(out.district_jeonse_index_change_12m.iloc[0], math.log(1.05))
        self.assertAlmostEqual(out.district_sale_to_jeonse_gap.iloc[0], math.log(110.0 / 105.0))
        self.assertAlmostEqual(out.district_hh_growth_12m.iloc[0], 2.0)

    def test_panel_reads_shared_sources_once_and_reloads_for_next_panel(self):
        cid = "서울특별시 광진구 구의동|1|단지"
        origins = pd.period_range("2026-01", periods=2, freq="M")
        frame = pd.DataFrame({"complex_id": [cid] * 2, "area_group": [85] * 2, "month": origins.astype(str)})
        indicators = [
            ("SEOUL", "2025-11", "unsold", 0, date(2025, 12, 31)),
            ("SEOUL", "2025-12", "unsold", 8, date(2026, 1, 2)),
            ("KR", "2025-11", "housing_csi", 100, date(2025, 12, 31)),
            ("KR", "2025-12", "housing_csi", 105, date(2026, 1, 2)),
        ]
        queries = []

        def execute(sql, params=()):
            queries.append(sql)
            result = MagicMock()
            if "to_regclass('redevelopment_project_snapshots')" in sql:
                result.fetchone.return_value = (None,)
            elif "to_regclass" in sql:
                result.fetchone.return_value = ("present",)
            elif "FROM district_monthly_indicators" in sql:
                result.fetchall.return_value = indicators
            elif "FROM complexes" in sql:
                result.fetchall.return_value = [(cid, 37.5400, 127.0800)]
            elif "FROM redevelopment_projects" in sql:
                # The legacy table still holds usable-looking rows even without a published snapshot.
                result.fetchall.return_value = [
                    ("구의동", "다른 구역", 37.5435, 127.0800, 900, date(2026, 1, 2), None, None)
                ]
            return result

        db = MagicMock()
        db.execute.side_effect = execute
        providers = [long_macro, supply_pipeline]
        with patch.object(long_macro, "_load_sale_indexes", return_value={}) as sale, \
             patch.object(long_macro.mortgage_provider, "values_at", return_value={}), redirect_stdout(StringIO()):
            out = provider_columns(db, frame, origins, providers)
            sale.assert_called_once()
            self.assertEqual(sum("FROM district_monthly_indicators" in sql for sql in queries), 1)
            self.assertFalse(any("redevelopment_projects" in sql for sql in queries))
            self.assertFalse(any("FROM complexes" in sql for sql in queries))
            provider_columns(db, frame, origins, providers)
            self.assertEqual(sale.call_count, 2)
            self.assertEqual(sum("FROM district_monthly_indicators" in sql for sql in queries), 2)
        self.assertEqual(out.seoul_unsold_log.tolist(), [0.0, math.log1p(8)])
        self.assertEqual(out.housing_csi.tolist(), [100, 105])
        self.assertTrue(out.redev_approved_1km_hh.isna().all())
        self.assertEqual(out.supply_missing.tolist(), ["redev_unpublished", "redev_unpublished"])

    def test_supply_rolling_sum_uses_exact_calendar_window(self):
        series = [("2025-06", 1), ("2025-07", 0), ("2025-08", 2)]
        self.assertEqual(supply_pipeline._rolling_sum(series, 3, end="2025-08"), 3)
        self.assertTrue(math.isnan(supply_pipeline._rolling_sum(series, 3, end="2025-09")))
        self.assertTrue(math.isnan(supply_pipeline._rolling_sum(
            [("2025-05", 4), series[0], series[2]], 3, end="2025-08",
        )))
        self.assertEqual(supply_pipeline._rolling_sum(
            series + [("2025-09", 100)], 3, end="2025-08",
        ), 3)

    def test_provider_uses_trade_area_group_and_unweighted_ratio_mean(self):
        cid = "complex"
        areas = [Decimal(n) for n in ("59.82", "84.1", "82.5", "87.5")]
        groups = [60, 85, 80, 90]
        self.assertEqual([area_group(area) for area in areas], groups)
        keys = pd.DataFrame({"complex_id": [cid] * 4, "area_group": groups})
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (None, None, "complex_unit_types")
        db.execute.return_value.fetchall.side_effect = [
            [(cid, 2020)],
            [(cid, area, area * 2) for area in areas] + [(cid, Decimal("84.2"), Decimal("105.25"))],
        ]
        found = complex_fundamentals.compute(db, keys, "2026-01")
        self.assertEqual(found.exclusive_ratio.tolist(), [0.5, 0.65, 0.5, 0.5])

    def test_complex_fundamentals_computes_headroom_and_handles_missing(self):
        cid = "서울특별시 광진구 구의동|1|현대"
        keys = pd.DataFrame({"complex_id": [cid], "area_group": [84]})
        out = complex_fundamentals.compute_frame(
            built_map={cid: 1991},
            building_map={cid: {"vl_rat": 180.0, "bc_rat": 18.0, "hhld_cnt": 500}},
            facilities_map={cid: {"households": 500, "parking": 1.2, "schools": [["구의초", "초등학교", 250, 37.5, 127.0]]}},
            excl_map={(cid, 84): 0.78},
            keys=keys,
            anchor="2026-01",
        )
        # age = 35 -> (35-25) * (250-180) / 100 = 7.0
        self.assertAlmostEqual(out.recon_headroom.iloc[0], 7.0)
        self.assertAlmostEqual(out.exclusive_ratio.iloc[0], 0.78)
        self.assertAlmostEqual(out.log_households.iloc[0], math.log(500.0))
        self.assertEqual(out.elem_school_dist_m.iloc[0], 250.0)


if __name__ == "__main__":
    unittest.main()
