"""The exported panel on disk: panel.parquet, sequences.npz, macro/ and manifest.json."""
from dataclasses import dataclass
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd

from sequence_inputs import SequenceBatch

PANEL_FILE = "panel.parquet"
SEQUENCE_FILE = "sequences.npz"
MANIFEST_FILE = "manifest.json"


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
