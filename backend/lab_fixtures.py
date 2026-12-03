"""Synthetic data shared by the model-tool tests: a small exported panel built by the real export code."""
from contextlib import redirect_stdout
from functools import lru_cache
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import CORE_FEATURES
from sequence_inputs import CHANNELS, SequenceBatch
from test_forecast_performance import holdout_trades

START = pd.Period("2022-01", freq="M")
ASOF = pd.Period("2026-11", freq="M")


def synthetic_trades(db, code, district, cutoff):
    """The rows train_seoul.read_trades would return."""
    return holdout_trades(code, district, cutoff)


class BackfilledDatabase:
    """Stands in for the connection: the backfill is complete; trades come from synthetic_trades."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        return self

    def fetchall(self):
        return [(code, 39) for code in DISTRICTS]


def synthetic_source():
    """Patches that make train_seoul read the synthetic trades."""
    import train_seoul

    return patch.multiple(train_seoul, TRADE_START=START, EXPECTED_BACKFILL_MONTHS=39,
                          read_trades=synthetic_trades)


FOLD_ORIGINS = pd.period_range("2019-01", "2026-06", freq="M")     # Long enough for every fold.
# W7 (plan-w7-mid24 §B2): F2018 (cutoff 2018-04) needs 24-month targets known by then, i.e. origins up to 2016-02.
MID_FOLD_ORIGINS = pd.period_range("2012-01", "2026-06", freq="M")
HOMES_PER_DISTRICT = 4


def fold_frame(origins=FOLD_ORIGINS, horizons=(3, 6, 12)):
    """Random panel rows (four homes per district and month) whose targets follow momentum6."""
    rng = np.random.default_rng(7)
    homes = [(f"서울특별시 {name} 시험동|{number}|단지{number}", code)
             for code, name in DISTRICTS.items() for number in range(1, HOMES_PER_DISTRICT + 1)]
    months = np.repeat(origins.astype(str).to_numpy(), len(homes))
    rows = len(months)
    frame = pd.DataFrame({"complex_id": [cid for cid, _ in homes] * len(origins),
                          "district": [code for _, code in homes] * len(origins),
                          "month": months, "area_group": 60})
    for definition in CORE_FEATURES:
        if definition.name != "area_group":
            frame[definition.legacy_name or definition.name] = rng.normal(0, 0.02, rows)
    anchors = pd.PeriodIndex(months, freq="M")
    frame = frame.assign(
        count12=rng.choice([3.0, 5.0, 8.0, 20.0], rows), months_since_trade=rng.choice([0.0, 2.0, 4.0], rows),
        built=rng.choice([1985.0, 1995.0, 2005.0, 2015.0], rows), log_current=rng.normal(7, 0.3, rows),
        representative_area=59.5)
    frame["indexed_log_current"] = frame.log_current + 0.01
    frame["eligible"] = True
    sparse = np.arange(rows) % 11 == 5
    frame.loc[sparse, "eligible"] = False
    frame.loc[sparse, "count12"] = rng.choice([1.0, 2.0], int(sparse.sum()))
    for horizon in horizons:
        target = 0.05 * horizon * frame.momentum6 + rng.normal(0.002 * horizon, 0.01, rows)
        # As in a real export: no target whose window lies beyond the last trade month.
        frame[f"y{horizon}"] = target.where(anchors.asi8 + horizon <= (ASOF - 2).ordinal)
    return frame


def write_panel(directory, frame, asof=ASOF):
    """Write a frame as an exported panel, with the current recipe's baseline measured by the export code."""
    from model_lab import export_panel
    from model_lab.panel import MANIFEST_FILE, PANEL_FILE, SEQUENCE_FILE, file_sha256, write_json

    directory = Path(directory)
    directory.mkdir()
    values = np.random.default_rng(11).normal(0, 0.02, (len(frame), 18, len(CHANNELS))).astype(np.float32)
    sequences = SequenceBatch(values, values[:, :, 2] > 0, list(CHANNELS))
    frame.to_parquet(directory / PANEL_FILE, index=False)
    np.savez(directory / SEQUENCE_FILE, values=sequences.values, mask=sequences.mask,
             channels=np.array(sequences.channels), row_id=np.arange(len(frame)))
    files = {name: file_sha256(directory / name) for name in (PANEL_FILE, SEQUENCE_FILE)}
    with redirect_stdout(StringIO()):
        baseline = export_panel.baseline_performance(frame, sequences, asof, files[PANEL_FILE])
    write_json(directory / MANIFEST_FILE, {"format": 1, "asof": str(asof), "extra_features": {}, "files": files,
                                           "baseline": baseline})
    return directory


@lru_cache(maxsize=1)
def fold_panel_directory():
    """One synthetic panel per test process that supports every evaluation fold."""
    from model_lab import export_panel

    temporary = TemporaryDirectory()
    directory = write_panel(Path(temporary.name) / "panel",
                            export_panel.panel_columns(fold_frame(), []))
    fold_panel_directory.temporary = temporary
    return directory


def mid_fold_frame():
    """fold_frame from 2012 with the 3/6/12/24-month targets: rows for all eight folds of a 24-month model."""
    return fold_frame(MID_FOLD_ORIGINS, (3, 6, 12, 24))


@lru_cache(maxsize=1)
def mid_fold_panel_directory():
    """One synthetic panel per test process for the W7 (3, 6, 12, 24) tools (plan-w7-mid24 §B2)."""
    from model_lab import export_panel

    temporary = TemporaryDirectory()
    directory = write_panel(Path(temporary.name) / "panel",
                            export_panel.panel_columns(mid_fold_frame(), []))
    mid_fold_panel_directory.temporary = temporary
    return directory


@lru_cache(maxsize=1)
def panel_directory():
    """One exported panel per test process (25 districts, two complexes each, 2022-01 .. 2026-09)."""
    from model_lab import export_panel

    temporary = TemporaryDirectory()
    directory = Path(temporary.name) / "panel"
    # The stand-in database has no trades to compute operational extra features from.
    with synthetic_source(), redirect_stdout(StringIO()), \
         patch.object(export_panel, "load_providers", lambda: []):
        export_panel.export(BackfilledDatabase(), ASOF, directory)
    panel_directory.temporary = temporary    # Removed when the process ends.
    return directory
