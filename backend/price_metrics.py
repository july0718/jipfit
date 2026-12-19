"""Offline verification of the April 2025 Seoul holdout. No DB access or inference."""
import csv
from hashlib import sha256
from io import StringIO
from math import isclose, isfinite
from pathlib import Path
from statistics import fmean, median

from seoul_reference import ASOF, HORIZONS, build_reference, check_file

OFFICIAL_MODEL_SHA = "a14c58a98323f0e39c609f95599590be5c6211018425f84ddeb5c27e8bc5f8fc"


def price_ape(predicted, actual):
    if not all(x is not None and isfinite(x) for x in (predicted, actual)) or actual <= 0:
        return None
    value = abs(predicted - actual) / actual * 100
    return value if isfinite(value) else None


def return_ape(predicted, actual):
    """Both returns must be percentages relative to the same origin price."""
    if not all(x is not None and isfinite(x) for x in (predicted, actual)) or actual <= -100:
        return None
    value = abs(predicted - actual) / (100 + actual) * 100
    return value if isfinite(value) else None


def verified_csv(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Unverified holdout file: {path.name}")
    return csv.DictReader(StringIO(data.decode("utf-8-sig")))


def official_prices(prefix, published):
    """Reproduce the three approved aggregates only. Fail closed on any source change."""
    base = Path(prefix)
    source = base.with_name(base.name + "-seoul-residuals.csv")
    summary = verified_csv(base.with_name(base.name + "-summary.csv"),
                           "d97c7b34a638a62ebd1001e1d78ff956c83f92c6a12d6c875a376ae661010d9f")
    totals = {int(r["horizon"]): r for r in summary if r["model"] == "seoul"}
    reference = check_file(published)
    if (reference != check_file(base.with_name(base.name + "-seoul-reference.json"))
            or reference["model_sha256"] != OFFICIAL_MODEL_SHA):
        raise ValueError("Historical model or reference mismatch")
    records = list(verified_csv(source, "151b1db1543627370308a125adfeaab906ea4d7fafa592c390b06c7f9a0d0770"))
    rebuilt = build_reference(records, reference["model_sha256"])
    errors = {h: [] for h in HORIZONS}
    seen = set()
    for row in records:
        h = int(row["horizon"])
        key = row["month"], row["complex_id"], int(row["area_group"]), h
        if key in seen:
            raise ValueError("Duplicate holdout key")
        seen.add(key)
        # The latest origin must be final even at the longest horizon (target + 2).
        if month_index(row["month"]) + h + 2 > month_index(ASOF):
            raise ValueError("Immature holdout observation")
        ape = return_ape(float(row["predicted_return_percent"]), float(row["actual_return_percent"]))
        if ape is None:
            raise ValueError("Invalid holdout pair")
        errors[h].append(ape)
    result = []
    for item in rebuilt["horizons"]:
        h = item["months"]
        ref = next(r for r in reference["horizons"] if r["months"] == h)
        total = totals[h]
        if (len(errors[h]) != int(total["scored"]) or len(errors[h]) != ref["sample_count"]
                or any(not isclose(item[k], ref[k], abs_tol=1e-9)
                       for k in ("mae_pp", "bias_pp", "p10_pp", "p90_pp"))
                or any(not isclose(item[k], float(total[k]), abs_tol=1e-9) for k in ("mae_pp", "bias_pp"))):
            raise ValueError("Holdout totals differ")
        result.append(dict(horizon=h, price_n=len(errors[h]), price_mape_pct=fmean(errors[h]),
                           price_medape_pct=median(errors[h]), missing=int(total["eligible"]) - len(errors[h])))
    return result


def month_index(month):
    year, number = map(int, month.split("-"))
    return year * 12 + number
