"""Independent M2 24-month intervals. W2 remains the sole public point forecast."""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import logging
import math
from pathlib import Path

import joblib

from feature_registry import expand_row
from inference import _reference_logs, feature_table

MODEL = Path(__file__).with_name("M2_24_supply_rel-research-2026-12.joblib")
REPORT = Path(__file__).with_name("sale_range24.json")
APPROVED_SHA256 = "2004be0fc693957ec6bf2c9bf3eaaeed9498384a45d11d5d44014e2f047b3703"
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    content = MODEL.read_bytes()
    if not sha256(content).hexdigest() == report["candidate_sha256"] == APPROVED_SHA256:
        raise ValueError("M2 model approval mismatch")
    artifact = joblib.load(BytesIO(content))
    if artifact["cutoff"] != report["service_cutoff"]:
        raise ValueError("M2 cutoff mismatch")
    model = artifact["model"]
    supply = report["supply_features"]
    if (set(supply) != {name for name in model.features if name.startswith("sup_")}
            or not all(math.isfinite(v) for v in supply.values())
            or not 0 < report["upper_log_offset"] == -report["lower_log_offset"]
            or not 0 <= report["coverage_pct"] <= 100 or report["n"] <= 0):
        raise ValueError("Invalid M2 calibration")
    return model, report


def _prepare(row, report):
    # Never backfill anchors before the sealed supply snapshot. Later rows use only
    # their own release-lagged inputs (available by the first day of that month).
    cutoff = report["service_cutoff"]
    count = float(row["count12"])
    area = float(row["representative_area"])
    if (row["month"] < cutoff or not math.isfinite(count) or count < 3
            or not math.isfinite(area) or area <= 0):
        return None
    data = expand_row(row)
    for name, sealed in report["supply_features"].items():
        live = data.get(name.removeprefix("sup_"))
        data[name] = (live if row["month"] > cutoff and isinstance(live, (int, float))
                      and math.isfinite(live) else sealed)
    return data


def _interval(row, growth, report):
    current, base = _reference_logs(row, 24)
    area = float(row["representative_area"])
    result = {"months": 24, "as_of": row["month"], "coverage_pct": report["coverage_pct"],
              "validation_n": report["n"]}
    for side, offset in (("low", "lower_log_offset"), ("high", "upper_log_offset")):
        rate = growth + report[offset]
        price = math.exp(base + rate) * area
        change = 100 * math.expm1(base - current + rate)
        if not math.isfinite(price) or not math.isfinite(change):
            return None
        result[f"{side}_price_manwon"] = price
        result[f"{side}_return_percent"] = change
    return result


def sale_ranges(rows):
    """Batch one complex's area groups. Missing intervals must not suppress W2."""
    if not rows:
        return {}
    try:
        model, report = _load()
        ready = []
        for row in rows:
            try:
                data = _prepare(row, report)
                if data is not None:
                    ready.append(data)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        if not ready:
            return {}
        growth = model.predict(feature_table(model, ready), months=[24])
        result = {}
        for row, (rate,) in zip(ready, growth, strict=True):
            try:
                result[row["area_group"]] = _interval(row, float(rate), report)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        return result
    except Exception as exc:
        log.warning("M2 interval unavailable (%s)", type(exc).__name__)
        return {}
