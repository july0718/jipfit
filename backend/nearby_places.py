"""Display-only context for a forecast explanation."""
from functools import lru_cache
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent / "data" / "nearby_places.json"


@lru_cache(maxsize=1)
def _snapshot():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def nearby(complex_id):
    data = _snapshot()
    item = data.get("complexes", {}).get(complex_id)
    if item is None:
        return None
    return {**item, "source": data["source"], "as_of": data["as_of"], "note": "예측에 쓰지 않은 참고 정보"}
