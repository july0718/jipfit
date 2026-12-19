"""Build-time pins independent of environment, manifests and deserialization."""
from hashlib import sha256
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent / "artifacts"


def verify():
    pins = {
        "jp6b4_manifest.json": "0833b976c2af9fcdd0eeaeac648266b3df8c21970387f5a29bec2c1f38345051",
        "jp1_activity_model.joblib": "2fbd70ba4b75ed786d9f841c4faeda2cfdbbcb4e5c1c0d5f2004e4c916f7f64d",
    }
    for name, expected in pins.items():
        if sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Frozen artifact mismatch: {name}")
    files = json.loads((ROOT / "jp6b4_manifest.json").read_bytes())["sha256"]
    for name in ("model_manifest.json", "jp6b_spec.json", "jp6b4_final_complex_map.csv", "jp6b4_area_allowlist.csv"):
        if sha256((ROOT / name).read_bytes()).hexdigest() != files[name]:
            raise ValueError(f"Frozen metadata mismatch: {name}")


if __name__ == "__main__":
    verify()
