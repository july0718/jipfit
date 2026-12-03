
"""Evaluate the April 2025 Seoul HGB model without changing production data."""
import argparse
from hashlib import file_digest
import tempfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import psycopg

from districts import DISTRICTS, GWANGJIN
from evaluate_districts import audit_panel, train
from feature_registry import CORE_NAMES, compute_extra, load_providers, provider_definitions
from indexed_reference import uses_indexed_reference
from inference import predict_panel
from joint_model import HORIZONS
from macro_features import load_monthly_macro
from model_contract import CURRENT_JOINT_CURVE_FEATURES, CURRENT_JOINT_CURVE_SPEC, validate_artifact
from sequence_inputs import build_sequences
from train_seoul import TRADE_START, read_trades
from seoul_reference import build_reference, write_reference

ROOT = Path(__file__).resolve().parent
CUTOFF = pd.Period("2025-04", freq="M")
ASOF = pd.Period("2026-11", freq="M")
TESTS = pd.period_range("2025-04", "2025-09", freq="M")


def check_macro_coverage(macro_path, tests):
    """Stop before any training when an index file does not cover every test month."""
    short = {}
    for code in DISTRICTS:
        coverage, _ = load_monthly_macro(macro_path(code), tests)
        if not coverage.macro_complete.all():
            first_gap = coverage.loc[~coverage.macro_complete, "month"].min()
            short[code] = pd.Period(first_gap, freq="M") - 1
    if short:
        covered = min(short.values())
        covered = f"covered through {covered}" if covered >= tests[0] else f"{tests[0]} is not covered"
        raise ValueError(f"Incomplete macro inputs for {', '.join(short)}: {covered}; "
                         f"requested through {tests[-1]}")


def aggregate(frame, keys):
    result = frame.groupby(keys, as_index=False).agg(
        eligible=("eligible", "sum"),
        scored=("scored", "sum"),
        abs_error_sum=("abs_error_sum", "sum"),
        error_sum=("error_sum", "sum"),
        direction_hits=("direction_hits", "sum"),
    )
    result["mae_pp"] = result.abs_error_sum / result.scored
    result["bias_pp"] = result.error_sum / result.scored
    result["direction_pct"] = (
        100 * result.direction_hits / result.scored
    )
    result["coverage_pct"] = (
        100 * result.scored / result.eligible
    )
    return result.drop(
        columns=["abs_error_sum", "error_sum", "direction_hits"]
    )


def candidate_inputs(db, model, trades, panel, tests, macro_path):
    """The panel with what a format 2 model reads beyond the table: operational extra features and sequences.
    A format 1 model gets the panel as it is."""
    if not hasattr(model, "input_kind"):
        return panel, None
    extras = [name for name in model.features if name not in CORE_NAMES]
    if extras:
        providers = [provider for provider in load_providers()
                     if any(definition.name in extras for definition in provider.FEATURES)]
        definitions = provider_definitions(providers)
        lacking = [name for name in extras if name not in definitions]
        if lacking:
            raise ValueError(f"No operational provider for: {', '.join(lacking)}")
        parts = []
        for month in tests:
            rows = panel.loc[panel.month == str(month)]
            parts.append(compute_extra(db, rows, month, providers).set_index(rows.index))
        panel = panel.join(pd.concat(parts))
        for name in extras:
            if definitions[name].missing == "reject_row" and panel[name].isna().any():
                raise ValueError(f"Missing required values of {name}")
    sequence = None
    if model.input_kind == "sequence":
        sequence = build_sequences(trades, tests, macro_path, panel)
    return panel, sequence


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    parser.add_argument("--test-end", type=lambda value: pd.Period(value, freq="M"), default=TESTS[-1],
                        help="Last test month (default 2025-09). Any other value skips the public reference JSON.")
    args = parser.parse_args()
    if args.test_end < CUTOFF:
        parser.error(f"--test-end must not precede {CUTOFF}")
    tests = pd.period_range(CUTOFF, args.test_end, freq="M")
    # The public reference band is defined on exactly the default test months.
    publish_reference = args.test_end == TESTS[-1]

    artifact = joblib.load(args.model)

    if artifact.get("cutoff") != str(CUTOFF):
        raise ValueError("Model cutoff must be 2025-04")

    if set(artifact.get("scope", [])) != set(DISTRICTS):
        raise ValueError("Model scope is not Seoul's 25 districts")

    seoul = validate_artifact(artifact)["model"]

    rates = pd.read_csv(
        ROOT / "macro_raw.csv", index_col="reference_month"
    )
    indexes = pd.read_csv(
        ROOT / "seoul_audit_indexes.csv",
        index_col="reference_month",
    )

    price_scores = []
    records = []
    individual_seoul = []

    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)

        def macro_path(code):
            macro = rates.copy()
            macro["gwangjin_apt_index"] = indexes[code]
            path = temp / f"macro-{code}.csv"
            macro.to_csv(path)
            return path

        check_macro_coverage(macro_path, tests)

        with psycopg.connect(connect_timeout=8) as db:
            db.execute(
                "SET TRANSACTION ISOLATION LEVEL "
                "REPEATABLE READ READ ONLY"
            )

            # Refit only the Gwangjin comparison model
            # using data available at the same cutoff.
            print("Training historical Gwangjin baseline", flush=True)

            gw_macro = macro_path(GWANGJIN)
            gw_trades = read_trades(
                db, GWANGJIN, DISTRICTS[GWANGJIN], CUTOFF
            )

            origins = pd.period_range(
                TRADE_START + 19,
                CUTOFF - (int(HORIZONS.min()) + 2),
                freq="M",
            )

            gw_panel = audit_panel(
                gw_trades, gw_macro, origins
            ).assign(district=GWANGJIN)

            # The comparison model keeps the current recipe whatever the candidate is.
            gw_model = train(
                "gwangjin_2025",
                gw_panel,
                CUTOFF,
                CURRENT_JOINT_CURVE_SPEC,
                list(CURRENT_JOINT_CURVE_FEATURES),
            )

            print("Evaluating Seoul's 25 districts", flush=True)

            for code, district in DISTRICTS.items():
                path = macro_path(code)

                # ASOF=2026-11 reads transactions
                # through September 2026.
                trades = read_trades(db, code, district, ASOF)
                panel = audit_panel(trades, path, tests)
                panel, sequences = candidate_inputs(db, seoul, trades, panel, tests, path)

                for month in tests:
                    rows = (panel.month.astype(str) == str(month)).to_numpy()
                    test = panel[rows].copy()

                    if test.empty:
                        continue

                    predictions = {
                        "seoul": predict_panel(
                            seoul, test, None if sequences is None else sequences.take(rows)),
                        "gwangjin_2025": gw_model.predict(test),
                        "flat": np.zeros(
                            (len(test), len(HORIZONS))
                        ),
                    }

                    for name, prediction in predictions.items():
                        if not np.isfinite(prediction).all():
                            raise ValueError(
                                f"Non-finite prediction: {code}, {name}"
                            )

                    for j, h in enumerate(HORIZONS):
                        if month + int(h) + 2 > ASOF:
                            continue

                        y = pd.to_numeric(
                            test[f"y{h}"], errors="coerce"
                        ).to_numpy(dtype=float)

                        observed = np.isfinite(y)
                        if not observed.any():
                            # A mature district, month and horizon whose targets are all missing: its rows stay in
                            # the eligible count, so the coverage shows what could not be scored.
                            records.extend({"district": code, "month": str(month), "horizon": int(h),
                                            "model": name, "eligible": len(test), "scored": 0,
                                            "abs_error_sum": 0.0, "error_sum": 0.0, "direction_hits": 0}
                                           for name in predictions)
                            continue

                        actual = 100 * np.expm1(y[observed])

                        area = test.loc[observed, "representative_area"].to_numpy(dtype=float)
                        original = test.loc[observed, "log_current"].to_numpy(dtype=float)
                        indexed = test.loc[observed, "indexed_log_current"].fillna(
                            test.loc[observed, "log_current"]
                        ).to_numpy(dtype=float)
                        growth = predictions["seoul"][observed, j]
                        realized = area * np.exp(original + y[observed])
                        baseline = np.abs(area * np.exp(original + growth) - realized)
                        reference = indexed if uses_indexed_reference(code, int(h)) else original
                        candidate = np.abs(area * np.exp(reference + growth) - realized)
                        if not (np.isfinite(baseline).all() and np.isfinite(candidate).all()):
                            raise ValueError(f"Invalid price comparison for {code} {month}")
                        price_scores.append(dict(district=code, month=str(month), horizon=int(h),
                                                 n=len(area), base_sum=baseline.sum(),
                                                 indexed_sum=candidate.sum()))
                        for name, prediction in predictions.items():
                            predicted = (
                                100 * np.expm1(
                                    prediction[observed, j]
                                )
                            )

                            error = predicted - actual
                            if name == "seoul":
                                # Keep one row per scored complex/area/month/horizon.
                                # This report stays local; only aggregate quantiles are public.
                                scoped = test.loc[observed, ["complex_id", "area_group"]]
                                for (cid, area), actual_value, predicted_value in zip(
                                    scoped.itertuples(index=False, name=None), actual, predicted, strict=True
                                ):
                                    individual_seoul.append({
                                        "district": code,
                                        "month": str(month),
                                        "horizon": int(h),
                                        "model": "seoul",
                                        "complex_id": str(cid),
                                        "area_group": int(area),
                                        "predicted_return_percent": float(predicted_value),
                                        "actual_return_percent": float(actual_value),
                                        "residual_pp": float(actual_value - predicted_value),
                                    })

                            records.append({
                                "district": code,
                                "month": str(month),
                                "horizon": int(h),
                                "model": name,
                                "eligible": len(test),
                                "scored": len(actual),
                                "abs_error_sum": float(
                                    np.abs(error).sum()
                                ),
                                "error_sum": float(error.sum()),
                                "direction_hits": int(
                                    (
                                        np.sign(predicted)
                                        == np.sign(actual)
                                    ).sum()
                                ),
                            })

                print(f"Evaluated {code}", flush=True)

    if not records:
        raise ValueError("No eligible holdout observations")

    detail = pd.DataFrame(records)

    missing = set(DISTRICTS) - set(detail.district)
    if missing:
        raise ValueError(f"Unscored districts: {missing}")

    summary = aggregate(detail, ["horizon", "model"])
    by_district = aggregate(
        detail, ["district", "horizon", "model"]
    )
    by_month = aggregate(
        detail, ["month", "horizon", "model"]
    )

    reference = None
    if publish_reference:
        # Validate before writing; no fabricated quantiles from summary MAE/bias.
        with args.model.open("rb") as model_file:
            model_sha = file_digest(model_file, "sha256").hexdigest()
        reference = build_reference(individual_seoul, model_sha)

        # Independently cross-check individual residuals against the legacy summary.
        seoul_summary = summary.loc[summary.model == "seoul"].set_index("horizon")
        for item in reference["horizons"]:
            reported = seoul_summary.loc[item["months"]]
            if (item["sample_count"] != int(reported.scored)
                    or abs(item["mae_pp"] - float(reported.mae_pp)) > 1e-8
                    or abs(item["bias_pp"] - float(reported.bias_pp)) > 1e-8):
                raise ValueError("Individual Seoul residuals disagree with the aggregate holdout summary")

    prefix = args.output_prefix
    prefix.parent.mkdir(parents=True, exist_ok=True)

    summary.to_csv(
        prefix.parent / f"{prefix.name}-summary.csv",
        index=False,
    )
    by_district.to_csv(
        prefix.parent / f"{prefix.name}-district.csv",
        index=False,
    )
    by_month.to_csv(
        prefix.parent / f"{prefix.name}-month.csv",
        index=False,
    )
    detail.to_csv(
        prefix.parent / f"{prefix.name}-detail.csv",
        index=False,
    )
    pd.DataFrame(individual_seoul).to_csv(
        prefix.parent / f"{prefix.name}-seoul-residuals.csv",
        index=False,
    )
    prices = pd.DataFrame(price_scores)
    for label, keys in [("overall", ["horizon"]), ("district", ["district", "horizon"]),
                        ("month", ["month", "horizon"])]:
        totals = prices.groupby(keys)[["n", "base_sum", "indexed_sum"]].sum()
        totals["base_mae_manwon"] = totals.base_sum / totals.n
        totals["indexed_mae_manwon"] = totals.indexed_sum / totals.n
        totals["reduction_manwon"] = totals.base_mae_manwon - totals.indexed_mae_manwon
        totals.drop(columns=["base_sum", "indexed_sum"]).to_csv(
            prefix.parent / f"{prefix.name}-price-{label}.csv")
        if label == "overall":
            print(totals.to_string())
    if reference is not None:
        write_reference(
            reference, prefix.parent / f"{prefix.name}-seoul-reference.json"
        )

    print("\n=== SEOUL HOLDOUT SUMMARY ===")
    print(summary.round(3).to_string(index=False))
    saved = "\nSaved four CSV reports, local individual Seoul residuals"
    if reference is not None:
        print(saved + ", and public-safe aggregated reference JSON.", flush=True)
    else:
        print(saved + f". No reference JSON: the test months end in {args.test_end}, not {TESTS[-1]}.",
              flush=True)


if __name__ == "__main__":
    main()
