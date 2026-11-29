"""The golden cases file and what select_golden and check_golden share."""
from contextlib import contextmanager
import json
import os
from pathlib import Path

from inference import forecast, predict_growth

GOLDEN = Path(__file__).resolve().with_name("golden_cases.json")
FLAG = "JIPFIT_INDEXED_REFERENCE"


@contextmanager
def indexed_reference(enabled):
    """Serve with the recorded reference setting, whatever this shell has."""
    before = os.environ.get(FLAG)
    os.environ[FLAG] = "1" if enabled else "0"
    try:
        yield
    finally:
        if before is None:
            del os.environ[FLAG]
        else:
            os.environ[FLAG] = before


def answer(model, row, flag):
    """The raw log growth and the API values of one recorded input row."""
    with indexed_reference(flag):
        growth = [float(value) for value in predict_growth(model, [row])[0]]
        served = forecast(model, row)
    return growth, {"reference_price_manwon": served["reference_price_manwon"], "forecasts": served["forecasts"]}


def load_golden(path=GOLDEN):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"No golden cases at {path}; record them with python -m model_lab.select_golden")
    golden = json.loads(path.read_text(encoding="utf-8"))
    cases = {case["kind"]: case for case in golden["cases"]}
    if set(cases) != {"normal", "unpredictable"}:
        raise ValueError("The golden file needs one normal and one unpredictable case")
    return golden, cases
