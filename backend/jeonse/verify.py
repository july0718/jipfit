"""Build-time pins independent of environment, manifests and deserialization."""
from hashlib import sha256
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent / "artifacts"


def verify():
    pins = {
        "jp6b4_manifest.json": "0833b976c2af9fcdd0eeaeac648266b3df8c21970387f5a29bec2c1f38345051",
        "jp1_activity_model.joblib": "2fbd70ba4b75ed786d9f841c4faeda2cfdbbcb4e5c1c0d5f2004e4c916f7f64d",
        "jp8r4_manifest.json": "b2c0c809637e7426419f407101ad8475ff21882248e3309e54d8d7749c313790",
        "jp8r4_runtime.py": "2a02db9f232b567da9d1226636c4d0d46d65c2b5e50239621b077d3f094d1db5",
        "jp8r4_quantile_model.joblib": "0913987a9a80060cd8d36635f576d399ca49a2d1941b1884de03977abc204f58",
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
