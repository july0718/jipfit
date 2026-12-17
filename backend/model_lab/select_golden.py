"""Record the two golden cases from the database (plan-model-lab §8). Reads only.

    python -m model_lab.select_golden [--as-of 2026-11]

normal: the Gwangjin-gu area group with the most trades in the last 12 months.
unpredictable: the first Gwangjin-gu area group (by id) that traded in the input window but fewer than three
times in its last 12 months, so it has no model input.
sparse (only for an artifact that opens sparse rows, eligibility.min_count12 = 1): the first Gwangjin-gu area
group (by id) with a model input and fewer than three trades in its last 12 months. It is served the short group
only (3, 6 months) with confidence_tier "medium" (contract-mid-horizons §3).
"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import math
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.rows import dict_row

from districts import DISTRICTS, GWANGJIN
from features import window_monthly
from inference import MODEL_PATH, indexed_reference_enabled
from model_contract import eligibility_of, load_artifact, model_version
from model_lab.golden import GOLDEN, answer, serving_model
from model_lab.panel import file_sha256, write_json
from refresh import window_trades

AS_OF = "2026-11"


def plain(value):
    """A model_inputs value as JSON stores it."""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def normal_row(db, anchor):
    with db.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT m.*, a.representative_area
            FROM model_inputs m JOIN area_groups a USING (complex_id, area_group)
            WHERE m.month = %s AND split_part(m.complex_id, ' ', 2) = %s
            ORDER BY m.count12 DESC, m.complex_id COLLATE "C", m.area_group
            LIMIT 1
        """, (str(anchor), DISTRICTS[GWANGJIN]))
        row = cursor.fetchone()
    if row is None:
        raise ValueError(f"No model input of {DISTRICTS[GWANGJIN]} for {anchor}")
    return {name: plain(value) for name, value in row.items()}


def sparse_row(db, anchor):
    with db.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT m.*, a.representative_area
            FROM model_inputs m JOIN area_groups a USING (complex_id, area_group)
            WHERE m.month = %s AND split_part(m.complex_id, ' ', 2) = %s AND m.count12 < 3
            ORDER BY m.complex_id COLLATE "C", m.area_group
            LIMIT 1
        """, (str(anchor), DISTRICTS[GWANGJIN]))
        row = cursor.fetchone()
    if row is None:
        raise ValueError(f"No sparse model input of {DISTRICTS[GWANGJIN]} for {anchor}: publish the inputs with "
                         "the model that opens sparse rows first")
    return {name: plain(value) for name, value in row.items()}


def unpredictable_group(db, anchor):
    periods, monthly = window_monthly(window_trades(db, anchor, GWANGJIN), anchor)
    counts = monthly["count"].unstack(level=2).reindex(columns=periods).iloc[:, -12:].sum(axis=1)
    published = {(cid, int(group)) for cid, group in db.execute(
        "SELECT complex_id, area_group FROM model_inputs WHERE month = %s", (str(anchor),)).fetchall()}
    found = sorted((cid, int(group)) for (cid, group), count in counts.items()
                   if count < 3 and (cid, int(group)) not in published)
    if not found:
        raise ValueError(f"Every area group traded in the window of {anchor} has a model input")
    return found[0]


def select(db, artifact_path, as_of=AS_OF):
    anchor = pd.Period(as_of, freq="M")
    artifact = load_artifact(artifact_path)
    flag = indexed_reference_enabled()
    row = normal_row(db, anchor)
    model = serving_model(artifact)
    growth, expected = answer(model, row, flag)
    cid, group = unpredictable_group(db, anchor)
    cases = [
        {"kind": "normal", "complex_id": row["complex_id"], "area_group": row["area_group"], "input": row,
         "growth": growth, "expected": expected},
        {"kind": "unpredictable", "complex_id": cid, "area_group": group},
    ]
    if eligibility_of(artifact)[0] == 1:
        sparse = sparse_row(db, anchor)
        sparse_growth, sparse_expected = answer(model, sparse, flag)
        cases.append({"kind": "sparse", "complex_id": sparse["complex_id"], "area_group": sparse["area_group"],
                      "input": sparse, "growth": sparse_growth, "expected": sparse_expected})
    return {
        "format": 1, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of": str(anchor), "indexed_reference": flag,
        "artifact": {"sha256": file_sha256(artifact_path), "model_version": model_version(artifact)},
        "cases": cases,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--as-of", default=AS_OF)
    parser.add_argument("--artifact", type=Path, default=MODEL_PATH)
    parser.add_argument("--output", type=Path, default=GOLDEN)
    args = parser.parse_args(argv)
    with psycopg.connect(connect_timeout=8) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        golden = select(db, args.artifact, args.as_of)
    write_json(args.output, golden)
    for case in golden["cases"]:
        print(f"{case['kind']}: {case['complex_id']} {case['area_group']}")
    print(f"Saved {args.output} (indexed reference {'on' if golden['indexed_reference'] else 'off'})")


if __name__ == "__main__":
    main()
