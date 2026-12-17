"""The "확정된 미래 정보(참고)" context of a forecast explanation: facts, not forecasts (2구간 기획).

Reads the static snapshot data/future_info.json (build_future_info.py). It is not a model input and does not
change any forecast, model or contribution.
"""
from functools import lru_cache
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent / "data" / "future_info.json"
NOTE = "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다."


@lru_cache(maxsize=1)
def _snapshot():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def future_info(complex_id):
    """Planned stations and approved renewal projects within 1 km of the complex; None without a located complex
    in the snapshot (or without the snapshot). Empty lists mean nothing within 1 km."""
    data = _snapshot()
    item = data.get("complexes", {}).get(complex_id)
    if item is None:
        return None
    return {"stations": item["stations"], "projects": item["projects"], "radius_m": data["radius_m"],
            "sources": data["sources"], "as_of": data["as_of"], "note": NOTE}
