"""Offline D0 capture (--capture once) and D5 comparison (default)."""
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["JIPFIT_INDEXED_REFERENCE"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import inference
import main

SHA = "6d31f101c93ab71d7c6a33c80b45e27a3eae8811b6f00d8d16338e73944b8c2a"
FILE = Path(__file__).with_suffix(".json")
MONTHS = (3, 6, 12)
QUERY = dict(complex_id="sample-A", area_group=85, as_of="2027-01")


async def request(path, query, status):
    messages = []

    async def send(message):
        messages.append(message)

    async def receive():
        return {"type": "http.request", "body": b""}

    await main.app(dict(type="http", method="GET", path="/api/" + path, headers=[],
                        query_string=urlencode(query).encode(), scheme="http",
                        server=("test", 80), http_version="1.1"), receive, send)
    body = json.loads(b"".join(m.get("body", b"") for m in messages))
    if messages[0]["status"] != status:
        raise AssertionError((path, status, body))
    body.pop("calculated_at", None)
    return {"status": status, "body": body}


class Fixture:
    row = None
    empty = False

    def execute(self, sql, params=()):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor.fetchall.return_value = []
        metrics = [dict(horizon=h, eligible=4, scored=3, mae_pp=2.125, bias_pp=-1.5,
                        direction_pct=100 / 3, coverage_pct=75.0) for h in MONTHS]
        if "FROM model_inputs" in sql:
            if tuple(params) != tuple(QUERY.values()):
                raise AssertionError(params)
            cursor.fetchone.return_value = self.row
        elif "FROM forecast_backtest_runs" in sql and not self.empty:
            cursor.fetchone.return_value = dict(model_sha256="a" * 64, model_cutoff="2023-12",
                                               test_start="2024-01", test_end="2024-01", as_of="2025-03")
        elif "forecast_backtest_metrics" in sql and not self.empty:
            cursor.fetchall.return_value = [dict(m, district="99999", month="2024-01", model="model")
                                            for m in metrics]
        elif "snapshot_rows" in sql:
            month = None if self.empty else QUERY["as_of"]
            cursor.fetchone.return_value = dict(first_month=month, latest_month=month,
                                               snapshot_rows=0 if self.empty else 4)
        elif "flat_mae_pp" in sql and not self.empty:
            cursor.fetchall.return_value = [dict(m, model_sha256=SHA, months=1, flat_mae_pp=3.0)
                                            for m in metrics]
        elif "DISTINCT horizon" in sql and not self.empty:
            cursor.fetchall.return_value = [dict(horizon=h) for h in MONTHS]
        return cursor


async def snapshot(db):
    if hashlib.sha256(inference.MODEL_PATH.read_bytes()).hexdigest() != SHA:
        raise ValueError("Unapproved artifact")
    model = main.app.state.model = inference.load_model()
    if inference.model_fingerprint()["sha256"] != SHA or tuple(inference.artifact_horizons(model)) != MONTHS:
        raise ValueError("Model contract mismatch")
    main.app.state.explain_baseline = inference.load_explain_baseline(model)
    # Synthetic information available at origin only. No targets or future observations.
    row = dict.fromkeys(model.features, 0.0)
    row.update(complex_id=QUERY["complex_id"], month=QUERY["as_of"], area_group=85,
               representative_area=84.97, log_current=math.log(1000), count6=5, count12=9,
               built=2010, age=17, month_cos=1, policy_rate=3.0, mortgage_rate=4.2)
    db.row = row
    out = dict(query=QUERY, input=row, features=list(model.features), eligibility=inference.serving_eligibility(model))
    out["normal"] = await request("predict", QUERY, 200)
    if [f["months"] for f in out["normal"]["body"]["forecasts"]] != list(MONTHS):
        raise AssertionError("Short forecast order changed")
    # Approved point model has no quantiles. Exercise interval serialization separately.
    main.app.state.explain_baseline = None
    with patch.object(inference, "run_model_quantiles", return_value=[[(-0.1, 0, 0.1)] * 3]):
        out["synthetic_interval"] = await request("predict", QUERY, 200)
    db.row = dict(row, count6=1, count12=1)
    out["insufficient"] = await request("predict", QUERY, 404)
    db.row = None
    out["missing"] = await request("predict", QUERY, 404)
    out["training"] = await request("predict", dict(QUERY, as_of="2026-11"), 404)
    out["invalid"] = await request("predict", dict(QUERY, area_group=0), 422)
    out["performance"] = await request("performance", {}, 200)
    db.empty = True
    out["empty"] = await request("performance", {}, 200)
    return out


def check_range_24(interval, case):
    numeric = {"low_price_manwon", "high_price_manwon", "low_return_percent",
               "high_return_percent", "coverage_pct"}
    if not isinstance(interval, dict) or interval.keys() != numeric | {"months", "as_of", "validation_n"}:
        raise AssertionError(f"/{case}/body/range_24 fields")
    if (type(interval["months"]) is not int or interval["months"] != 24
            or interval["as_of"] != QUERY["as_of"]
            or type(interval["validation_n"]) is not int or interval["validation_n"] <= 0
            or not all(type(interval[k]) in (int, float) and math.isfinite(interval[k]) for k in numeric)
            or not 0 <= interval["coverage_pct"] <= 100
            or not 0 < interval["low_price_manwon"] < interval["high_price_manwon"]
            or not -100 < interval["low_return_percent"] < interval["high_return_percent"]):
        raise AssertionError(f"/{case}/body/range_24 values")


def compare(expected, actual, path=""):
    if isinstance(expected, dict) and isinstance(actual, dict):
        if not path.startswith("/performance/") and not path.startswith("/empty/") and expected.keys() != actual.keys():
            raise AssertionError(path + " fields")
        for key, value in expected.items():
            compare(value, actual[key], path + "/" + key)
    elif isinstance(expected, list) and isinstance(actual, list):
        for i, (a, b) in enumerate(zip(expected, actual, strict=True)):
            compare(a, b, f"{path}/{i}")
    elif type(expected) is not type(actual) or expected != actual:
        raise AssertionError((path, expected, actual))


if __name__ == "__main__":
    with patch("psycopg.connect", side_effect=AssertionError("Offline only")), patch.object(main, "connect") as connect:
        connect.return_value.__enter__.return_value = Fixture()
        data = json.dumps(asyncio.run(snapshot(connect.return_value.__enter__.return_value)),
                          ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    actual = json.loads(data)
    # Check M2 separately before comparing the frozen short-term responses.
    for case in ("normal", "synthetic_interval"):
        body = actual[case]["body"]
        check_range_24(body.get("range_24"), case)
        del body["range_24"]
    if sys.argv[1:] == ["--capture"]:
        with FILE.open("x", encoding="utf-8", newline="\n") as output:
            output.write(json.dumps(actual, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    expected = json.loads(FILE.read_text(encoding="utf-8"))
    for case in ("normal", "synthetic_interval"):
        for item in expected[case]["body"]["forecasts"]:
            if item["months"] == 6:
                item["horizon_group"] = "mid"
    compare(expected, actual)
    print("PASS", SHA, "3/6/12", "6 predict + 2 performance")
