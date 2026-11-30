"""R-ONE / odcloud collection (fake responses, no network), publication rules and the sentiment features."""
from datetime import date
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd

from districts import DISTRICTS
import feature_registry
from feature_providers import district_indicators, regime_age
import macro_series
import reb_stats

KEY = "SECRET-REB-KEY"
MOLIT = "SECRET/MOLIT+KEY=="


def payload(rows, total=None, code="INFO-000"):
    head = {"head": [{"list_total_count": len(rows) if total is None else total}, {"RESULT": {"CODE": code}}]}
    return {"SttsApiTblData": [head, {"row": rows}]}


NO_DATA = {"RESULT": {"CODE": "INFO-200", "MESSAGE": "no data"}}
ZONE_PATHS = {"도심권": "서울>강북지역>도심권", "동북권": "서울>강북지역>동북권", "서북권": "서울>강북지역>서북권",
              "서남권": "서울>강남지역>서남권", "동남권": "서울>강남지역>동남권"}
ZONE_VALUES = {"도심권": 90.0, "동북권": 100.0, "서북권": 110.0, "서남권": 120.0, "동남권": 130.0}


def zone_rows(values, table="A_2024_00076"):
    rows = [{"STATBL_ID": table, "CLS_FULLNM": "서울", "ITM_NM": "지수", "DTA_VAL": 99.0},
            {"STATBL_ID": table, "CLS_FULLNM": "서울>강북지역", "ITM_NM": "지수", "DTA_VAL": 98.0}]
    return rows + [{"STATBL_ID": table, "CLS_FULLNM": ZONE_PATHS[z], "ITM_NM": "지수", "DTA_VAL": v}
                   for z, v in values.items()]


def district_rows(value=100.0):
    return [{"CLS_FULLNM": f"{ZONE_PATHS[reb_stats.ZONE_OF[code]]}>{name}", "ITM_NM": "지수", "DTA_VAL": value}
            for code, name in DISTRICTS.items()] + [{"CLS_FULLNM": "서울", "ITM_NM": "지수", "DTA_VAL": 1.0}]


def buyer_rows(total, outside, district="강남구"):
    group = f"서울>{district}"
    return [{"GRP_FULLNM": group, "CLS_NM": "합계", "ITM_NM": "동(호)", "DTA_VAL": total},
            {"GRP_FULLNM": group, "CLS_NM": "관할시군구내", "ITM_NM": "동(호)", "DTA_VAL": total - outside},
            {"GRP_FULLNM": group, "CLS_NM": "관할시도외_서울", "ITM_NM": "동(호)", "DTA_VAL": 0},
            {"GRP_FULLNM": group, "CLS_NM": "관할시도외_기타", "ITM_NM": "동(호)", "DTA_VAL": outside},
            {"GRP_FULLNM": group, "CLS_NM": "합계", "ITM_NM": "면적", "DTA_VAL": 21.4},
            {"GRP_FULLNM": "서울", "CLS_NM": "합계", "ITM_NM": "동(호)", "DTA_VAL": 11041},
            {"GRP_FULLNM": "인천>중구", "CLS_NM": "합계", "ITM_NM": "동(호)", "DTA_VAL": 5}]


def stored(metric, district, values, start="2024-01"):
    months = pd.period_range(start, periods=len(values), freq="M")
    return [(district, str(m), metric, float(v), reb_stats.release_at(str(m))) for m, v in zip(months, values)]


class FakeApi:
    """Answers R-ONE and odcloud URLs for 2025-01 only; remembers what was asked."""
    def __init__(self):
        self.urls = []

    def __call__(self, url, secrets=()):
        self.urls.append(url)
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        if "api.odcloud.kr" in url:
            data = [{"DELNG_OCCRRNC_YM": "202501", "DPST_ITEM": "01", "RNK1_ACNUT_CO": 100, "RNK2_ACNUT_CO": 5,
                     "SUBSCRPT_AREA_CODE": "100"},
                    {"DELNG_OCCRRNC_YM": "202501", "DPST_ITEM": "03", "RNK1_ACNUT_CO": 10, "RNK2_ACNUT_CO": 1,
                     "SUBSCRPT_AREA_CODE": "100"}]
            page = int(query["page"])
            return {"page": page, "matchCount": 2, "totalCount": 9999, "data": data[page - 1:page]}
        table, month = query["STATBL_ID"], query["WRTTIME_IDTFR_ID"]
        if month != "202501":
            return NO_DATA
        if table in ("A_2024_00076", "A_2024_00077"):
            return payload(zone_rows(ZONE_VALUES, table))
        if table == "A_2024_00055":
            return payload(district_rows(105.0))
        rows = buyer_rows(260, 43)
        page = int(query["pIndex"])
        return payload(rows[(page - 1) * 4:page * 4], total=len(rows))


class MappingAndParsingTests(unittest.TestCase):
    def test_all_25_districts_map_to_exactly_one_zone(self):
        mapped = [code for codes in reb_stats.ZONES.values() for code in codes]
        self.assertEqual(sorted(mapped), sorted(DISTRICTS))
        self.assertEqual(len(mapped), 25)

    def test_zone_values_spread_over_districts_and_missing_zone_fails(self):
        rows = reb_stats.month_rows("A_2024_00076", "2025-01", zone_rows(ZONE_VALUES))
        by_code = {row[0]: row[3] for row in rows}
        self.assertEqual(len(by_code), 25)
        self.assertEqual(by_code["11680"], 130.0)       # 강남구 -> 동남권
        self.assertEqual(by_code["11215"], 100.0)       # 광진구 -> 동북권
        self.assertEqual({row[2] for row in rows}, {"sale_supply_demand"})
        short = {z: v for z, v in ZONE_VALUES.items() if z != "서북권"}
        with self.assertRaisesRegex(ValueError, "서북권"):
            reb_stats.month_rows("A_2024_00077", "2025-01", zone_rows(short, "A_2024_00077"))

    def test_district_and_buyer_tables(self):
        found = reb_stats.district_values(district_rows(105.0))
        self.assertEqual(set(found), set(DISTRICTS))
        self.assertEqual(found["11140"], 105.0)
        self.assertEqual(reb_stats.buyer_values(buyer_rows(260, 43)), {"11680": (260.0, 43.0)})
        rows = reb_stats.month_rows("A_2024_00609", "2025-01", buyer_rows(260, 43))
        self.assertEqual({(r[2], r[3]) for r in rows}, {("buyers_total", 260.0), ("buyers_outside_seoul", 43.0)})

    def test_response_codes(self):
        self.assertEqual(reb_stats.rone_rows(NO_DATA), ([], 0))
        self.assertEqual(reb_stats.rone_rows(payload([], code="INFO-200")), ([], 0))
        with self.assertRaisesRegex(ValueError, "INFO-300"):
            reb_stats.rone_rows({"RESULT": {"CODE": "INFO-300"}})

    def test_paging_and_empty_month(self):
        api = FakeApi()
        rows = reb_stats.fetch_rone_month(KEY, "A_2024_00609", "2025-01", api)
        self.assertEqual(len(rows), 7)
        self.assertEqual(len(api.urls), 2)
        self.assertEqual(reb_stats.fetch_rone_month(KEY, "A_2024_00076", "2025-02", api), [])

    def test_odcloud_filter_is_encoded_and_uses_match_count(self):
        url = reb_stats.odcloud_url(MOLIT, 1)
        self.assertIn("cond%5BSUBSCRPT_AREA_CODE%3A%3AEQ%5D=100", url)
        self.assertNotIn("cond[", url)
        api = FakeApi()
        rows = reb_stats.collect_subscriptions(MOLIT, "2012-01", "2025-12", api)
        self.assertEqual(len(api.urls), 2)                  # matchCount 2 with one record per page
        self.assertEqual(rows, [("SEOUL", "2025-01", "subscription_accounts", 116.0, date(2025, 2, 28))])

    def test_collect_with_fake_responses(self):
        rows = reb_stats.collect({"REB_API_KEY": KEY, "MOLIT_SERVICE_KEY": MOLIT}, "2025-01", "2025-02",
                                 FakeApi(), delay=0)
        metrics = {}
        for _, _, metric, _, _ in rows:
            metrics[metric] = metrics.get(metric, 0) + 1
        self.assertEqual(metrics, {"sale_supply_demand": 25, "jeonse_supply_demand": 25, "rent_index": 25,
                                   "buyers_total": 1, "buyers_outside_seoul": 1, "subscription_accounts": 1})
        with self.assertRaises(ValueError):
            reb_stats.collect({"REB_API_KEY": KEY}, "2025-01", "2025-02", FakeApi())

    def test_errors_never_carry_the_keys(self):
        error = HTTPError(f"https://x/?KEY={KEY}", 500, "boom", {}, None)
        with patch("reb_stats.urllib.request.urlopen", side_effect=error), patch("reb_stats.time.sleep"):
            with self.assertRaises(ValueError) as caught:
                reb_stats.fetch_json(f"https://x/?KEY={KEY}", (KEY,))
        self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual(reb_stats.mask(f"a {MOLIT} b", MOLIT), "a [redacted] b")

    def test_merge_replaces_by_key(self):
        old = stored("rent_index", "11215", [100, 101])
        new = stored("rent_index", "11215", [200], start="2024-02")
        merged = {(d, m): v for d, m, _, v, _ in reb_stats.merge_rows(old, new)}
        self.assertEqual(merged, {("11215", "2024-01"): 100.0, ("11215", "2024-02"): 200.0})


class FeatureTests(unittest.TestCase):
    KEYS = pd.DataFrame({"complex_id": ["서울특별시 광진구 구의동|1|a"], "area_group": [3]})

    def rows(self):
        out = []
        for code in ("11215", "11680"):
            base = 100.0 if code == "11215" else 120.0
            out += stored("sale_supply_demand", code, base + np.arange(20))
            out += stored("jeonse_supply_demand", code, base - np.arange(20))
            out += stored("rent_index", code, 100.0 * 1.01 ** np.arange(20))
            out += stored("buyers_total", code, [100.0] * 20)
            out += stored("buyers_outside_seoul", code, [10.0 + i for i in range(20)])
        out += stored("subscription_accounts", "SEOUL", 1000.0 + 10.0 * np.arange(20))
        return out

    def test_values(self):
        frame = reb_stats.features_frame(self.rows(), ["11215", "11680"], ["2025-02"]).set_index("district")
        row = frame.loc["11215"]
        # 2025-02 is index 13 of the series that starts in 2024-01.
        self.assertAlmostEqual(row.sale_supply_demand, 113.0)
        self.assertAlmostEqual(row.sale_supply_demand_change_3m, 3.0)
        self.assertAlmostEqual(row.jeonse_supply_demand_change_3m, -3.0)
        self.assertAlmostEqual(row.district_rent_index_change_12m, math.log(1.01 ** 12))
        self.assertAlmostEqual(row.outsider_buy_share_6m, sum(10 + i for i in range(8, 14)) / 600)
        self.assertAlmostEqual(row.subscription_accounts_yoy, (1130.0 / 1010.0 - 1) * 100)
        self.assertAlmostEqual(frame.loc["11680"].sale_supply_demand, 133.0)

    def test_short_history_is_nan(self):
        frame = reb_stats.features_frame(self.rows(), ["11215"], ["2024-04", "2024-12"]).set_index("month")
        self.assertTrue(math.isnan(frame.loc["2024-04", "district_rent_index_change_12m"]))
        self.assertTrue(math.isnan(frame.loc["2024-04", "subscription_accounts_yoy"]))
        self.assertTrue(math.isnan(frame.loc["2024-12", "subscription_accounts_yoy"]))
        self.assertFalse(math.isnan(frame.loc["2024-12", "outsider_buy_share_6m"]))
        self.assertTrue(math.isnan(frame.loc["2024-04", "outsider_buy_share_6m"]))   # only four months exist

    def test_release_date_is_end_of_next_month(self):
        self.assertEqual(reb_stats.release_at("2025-01"), date(2025, 2, 28))
        self.assertEqual(reb_stats.release_at("2025-12"), date(2026, 1, 31))

    def test_provider_sees_a_month_only_after_the_following_month_ends(self):
        rows = self.rows()      # 2024-01 .. 2025-08
        # Anchor 2025-02: 2024-12 was released on 2025-01-31; 2025-01 only on 2025-02-28.
        early = district_indicators.compute_frame(rows, self.KEYS, "2025-02")
        self.assertEqual(early.district_indicators_month[0], "2024-12")
        self.assertAlmostEqual(early.sale_supply_demand[0], 111.0)
        later = district_indicators.compute_frame(rows, self.KEYS, "2025-03")
        self.assertEqual(later.district_indicators_month[0], "2025-01")
        self.assertEqual(later.district_indicators_missing[0], "ok")

    def test_provider_missing_reasons(self):
        self.assertEqual(district_indicators.compute_frame(None, self.KEYS, "2025-03").district_indicators_missing[0],
                         "no_source")
        rows = self.rows()
        self.assertEqual(district_indicators.compute_frame(rows, self.KEYS, "2023-01").district_indicators_missing[0],
                         "not_published")
        stale = district_indicators.compute_frame(rows, self.KEYS, "2026-06")
        self.assertEqual(stale.district_indicators_missing[0], "stale")
        self.assertTrue(stale.sale_supply_demand.isna().all())
        unknown = pd.DataFrame({"complex_id": ["부산 해운대구 x|1|a"], "area_group": [3]})
        self.assertTrue(district_indicators.compute_frame(rows, unknown, "2025-03").sale_supply_demand.isna().all())

    def test_provider_reads_the_csv_when_the_table_is_missing(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "reb_extra.csv"
            macro_series.write_csv(path, self.rows())
            with patch.object(reb_stats, "DEFAULT_CSV", path):
                found = district_indicators.compute(None, self.KEYS, "2025-03")
        self.assertEqual(found.district_indicators_month[0], "2025-01")

    def test_providers_pass_the_registry_rules(self):
        definitions = feature_registry.provider_definitions([district_indicators, regime_age])
        self.assertEqual(set(reb_stats.FEATURE_NAMES) | set(regime_age.NAMES), set(definitions))
        self.assertEqual(feature_registry.provider_diagnostics([district_indicators, regime_age]),
                         [*district_indicators.DIAGNOSTICS, *regime_age.DIAGNOSTICS])

    def test_extra_table_and_declarations(self):
        with TemporaryDirectory() as raw:
            path, count = reb_stats.write_extra(self.rows(), raw)
            frame, declared = feature_registry.read_extra(path)
        self.assertEqual(set(declared), set(reb_stats.FEATURE_NAMES))
        self.assertEqual(list(frame.columns), ["district", "month", "available_at", *reb_stats.FEATURE_NAMES])
        self.assertEqual(count, len(frame))
        self.assertTrue({"11215", "11680"} <= set(frame.district.astype(str)))
        first = frame[(frame.district.astype(str) == "11215") & (frame.month == "2025-01")].iloc[0]
        self.assertEqual(first.available_at, "2025-02-28")
        shared = reb_stats.features_frame(self.rows(), ["11215"], ["2025-01"]).iloc[0]
        for name in reb_stats.FEATURE_NAMES:
            if not math.isnan(shared[name]):
                self.assertAlmostEqual(first[name], shared[name])
        self.assertTrue(all(d["asof"] == "release" and d["missing"] == "nan" for d in declared.values()))


if __name__ == "__main__":
    unittest.main()
