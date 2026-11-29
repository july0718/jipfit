"""Monthly sequence inputs over the 18-month input window (plan-model-lab §4).

The window, the trade aggregation (features.window_monthly) and the macro publication rules are those of the
table inputs, and rows follow the table's row order.
"""
from dataclasses import dataclass
import json

import numpy as np
import pandas as pd

from features import input_month_range, window_monthly
from macro_features import read_macro

MONTHS = 18
CHANNELS = ("rel_log_ppm", "trade_count", "has_trade", "policy_rate", "district_index_change_1m")


@dataclass
class SequenceBatch:
    values: np.ndarray   # (n, MONTHS, len(channels)) float32; NaN where a value is unknown.
    mask: np.ndarray     # (n, MONTHS) bool: the group traded in that month.
    channels: list

    def __len__(self):
        return len(self.values)

    def take(self, rows):
        """The batch of the given row positions (or boolean mask)."""
        return SequenceBatch(self.values[rows], self.mask[rows], self.channels)


def describe():
    """The ``sequence`` entry of an artifact trained on these inputs."""
    return {"months": MONTHS, "channels": list(CHANNELS)}


def concat(batches):
    channels = batches[0].channels
    if any(batch.channels != channels for batch in batches):
        raise ValueError("Sequence batches have different channels")
    return SequenceBatch(np.concatenate([b.values for b in batches]), np.concatenate([b.mask for b in batches]),
                         channels)


def _macro_series(macro, anchor, periods):
    """Policy rate and one-month district index change per window month, only as published by the anchor."""
    monthly = macro.reindex(pd.period_range(periods[0] - 1, periods[-1], freq="M"))
    start = anchor.to_timestamp()

    def known(name):
        return monthly[name].where(monthly[name + "_available_at"] <= start)

    policy = known("policy_rate")
    index = known("gwangjin_apt_index")
    change = np.log(index / index.shift(1))
    return policy.reindex(periods).to_numpy(float), change.reindex(periods).to_numpy(float)


def build_sequences(trades, anchors, macro_path, keys):
    """Sequences for the table rows in ``keys`` (complex_id, area_group, month, log_current), in their order.

    ``trades`` are the rows build_inputs receives; ``anchors`` the anchor months of the table.
    """
    raw, _, _ = read_macro(macro_path)
    macro = raw.set_index("reference_month")
    months = pd.to_datetime(trades.contract_date).dt.to_period("M")
    row_months = keys.month.astype(str).to_numpy()
    values = np.full((len(keys), MONTHS, len(CHANNELS)), np.nan, dtype=np.float32)
    mask = np.zeros((len(keys), MONTHS), dtype=bool)
    done = np.zeros(len(keys), dtype=bool)
    for anchor in anchors:
        anchor = pd.Period(anchor, freq="M")
        rows = np.flatnonzero(row_months == str(anchor))
        if not len(rows):
            continue
        first, last = input_month_range(anchor)
        periods, monthly = window_monthly(trades.loc[months.between(first, last)], anchor)
        wanted = pd.MultiIndex.from_arrays(
            [keys.complex_id.to_numpy()[rows], keys.area_group.to_numpy()[rows].astype(int)])
        table = monthly[["ppm", "count"]].unstack(level=2)
        table.index = pd.MultiIndex.from_arrays(
            [table.index.get_level_values(0), table.index.get_level_values(1).astype(int)])
        if not wanted.isin(table.index).all():
            raise ValueError(f"Sequence rows without trades in the input window of {anchor}")
        table = table.reindex(wanted)
        ppm = table["ppm"].reindex(columns=periods).to_numpy(float)
        count = table["count"].reindex(columns=periods).fillna(0).to_numpy(float)
        current = keys.log_current.to_numpy(float)[rows]
        policy, change = _macro_series(macro, anchor, periods)
        values[rows, :, 0] = np.log(ppm) - current[:, None]
        values[rows, :, 1] = count
        values[rows, :, 2] = count > 0
        values[rows, :, 3] = policy
        values[rows, :, 4] = change
        mask[rows] = count > 0
        done[rows] = True
    if not done.all():
        raise ValueError("Sequence rows outside the requested anchor months")
    # A zero price or area (kept by the publish query) has no logarithm: unknown, never infinite.
    values[~np.isfinite(values)] = np.nan
    return SequenceBatch(values, mask, list(CHANNELS))


def to_records(batch):
    """One JSON text per row for model_inputs.sequence; unknown values are null."""
    records = []
    for row in batch.values:
        cells = row.astype(float).astype(object)
        cells[np.isnan(row)] = None
        records.append(json.dumps({"channels": batch.channels, "values": cells.tolist()}, allow_nan=False))
    return records


def from_records(records, channels):
    """The stored sequences of model-input rows, refused unless their channels are the model's."""
    channels = list(channels)
    values = np.full((len(records), MONTHS, len(channels)), np.nan, dtype=np.float32)
    for position, record in enumerate(records):
        if record is None:
            raise ValueError("Model input lacks a sequence")
        if isinstance(record, str):
            record = json.loads(record)
        if list(record["channels"]) != channels:
            raise ValueError(f"Stored sequence channels {record['channels']} differ from the model's {channels}")
        values[position] = np.array(record["values"], dtype=np.float32)
    if "has_trade" not in channels:
        raise ValueError("Sequences need the has_trade channel")
    return SequenceBatch(values, values[:, :, channels.index("has_trade")] > 0, channels)
