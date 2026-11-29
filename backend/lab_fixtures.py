"""Synthetic data shared by the model-tool tests: a small exported panel built by the real export code."""
from contextlib import redirect_stdout
from functools import lru_cache
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from districts import DISTRICTS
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


@lru_cache(maxsize=1)
def panel_directory():
    """One exported panel per test process (25 districts, two complexes each, 2022-01 .. 2026-09)."""
    from model_lab import export_panel

    temporary = TemporaryDirectory()
    directory = Path(temporary.name) / "panel"
    with synthetic_source(), redirect_stdout(StringIO()):
        export_panel.export(BackfilledDatabase(), ASOF, directory)
    panel_directory.temporary = temporary    # Removed when the process ends.
    return directory
