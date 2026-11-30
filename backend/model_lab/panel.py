"""The exported panel on disk: panel.parquet, sequences.npz, eligibility.parquet, coverage.csv, macro/ and
manifest.json.

panel.parquet also holds sparsely traded rows (eligible=False): groups with a recent price but fewer than
three trades in 12 months. Training and the judged comparison use only eligible rows.
"""
from dataclasses import dataclass
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import check_extra, join_extra, read_extra
from sequence_inputs import SequenceBatch

PANEL_FILE = "panel.parquet"
SEQUENCE_FILE = "sequences.npz"
MANIFEST_FILE = "manifest.json"
ELIGIBILITY_FILE = "eligibility.parquet"
COVERAGE_FILE = "coverage.csv"


@dataclass
class Panel:
    frame: pd.DataFrame
    sequences: SequenceBatch    # Same rows, same order as the frame.
    manifest: dict

    @property
    def asof(self):
        return pd.Period(self.manifest["asof"], freq="M")

    @property
    def sha256(self):
        return self.manifest["files"][PANEL_FILE]

    @property
    def training_exclusions(self):
        """False for a comparison panel that kept the excluded trades."""
        return self.manifest.get("training_exclusions", True)

    @property
    def info(self):
        """The ``panel`` entry of an artifact trained on this panel."""
        return {"asof": str(self.asof), "sha256": self.sha256, "training_exclusions": self.training_exclusions}


@dataclass
class Extras:
    """The extra features available next to a panel: their missing-value policy and what to report."""
    missing: dict       # name -> "nan" | "reject_row" (operational columns of the panel and the CSV)
    added: list         # Names joined from the CSV.
    warnings: list


def with_extra(panel, path=None):
    """The panel's frame, joined with checked extra-feature CSVs: one path or a list of paths, joined in order.
    A table keyed by complex_id or by district and month (plan-model-env §3) may appear in any mix."""
    missing = {name: entry["missing"] for name, entry in panel.manifest.get("extra_features", {}).items()}
    if path is None or isinstance(path, (list, tuple)) and not path:
        return panel.frame, Extras(missing, [], [])
    paths = [path] if isinstance(path, (str, Path)) else list(path)
    frame, added, warnings = panel.frame, [], []
    for one in paths:
        table, declarations = read_extra(one)
        warnings += check_extra(table, declarations)
        frame = join_extra(frame, table, declarations)
        empty = [name for name in declarations if frame[name].isna().all()]
        if empty:
            raise ValueError(f"No panel row matches the extra values of: {', '.join(empty)}")
        missing.update({name: entry["missing"] for name, entry in declarations.items()})
        added += list(declarations)
    return frame, Extras(missing, added, warnings)


def rejected_rows(frame, features, missing):
    """Rows without a value of a ``reject_row`` extra feature the model uses."""
    rejected = np.zeros(len(frame), dtype=bool)
    for name in features:
        if missing.get(name) == "reject_row":
            rejected |= frame[name].isna().to_numpy()
    return rejected


def file_sha256(path):
    with Path(path).open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                          encoding="utf-8")


def read_manifest(directory):
    return json.loads((Path(directory) / MANIFEST_FILE).read_text(encoding="utf-8"))


def load_panel(directory):
    """Read a panel, refusing any file that differs from the manifest."""
    directory = Path(directory)
    manifest = read_manifest(directory)
    for name, expected in manifest["files"].items():
        if file_sha256(directory / name) != expected:
            raise ValueError(f"Panel file differs from the manifest: {name}")
    frame = pd.read_parquet(directory / PANEL_FILE)
    with np.load(directory / SEQUENCE_FILE) as stored:
        if not np.array_equal(stored["row_id"], np.arange(len(frame))):
            raise ValueError("Sequence rows do not follow the panel rows")
        sequences = SequenceBatch(stored["values"], stored["mask"], [str(name) for name in stored["channels"]])
    if len(sequences) != len(frame):
        raise ValueError("Panel and sequences differ in length")
    return Panel(frame, sequences, manifest)
