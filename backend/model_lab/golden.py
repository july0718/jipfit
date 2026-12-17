"""The golden cases file and what select_golden and check_golden share."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path

from inference import forecast, predict_growth
from model_contract import eligibility_of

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


KINDS = ({"normal", "unpredictable"}, {"normal", "unpredictable", "sparse"})


def serving_model(artifact):
    """The artifact's model with its eligibility stamped, as inference.load_model serves it."""
    model = artifact["model"]
    model.serving_min_count12, model.serving_mid_min_count12 = eligibility_of(artifact)
    return model


def answer(model, row, flag):
    """The raw log growth and the API values of one recorded input row. A horizon the row is not served (a sparse
    row's mid group, contract-mid-horizons §3) is None in the growth and absent from the forecasts."""
    with indexed_reference(flag):
        growth = [float(value) if math.isfinite(value) else None for value in predict_growth(model, [row])[0]]
        served = forecast(model, row)
    return growth, {"reference_price_manwon": served["reference_price_manwon"], "forecasts": served["forecasts"],
                    "confidence_tier": served["confidence_tier"]}


def load_golden(path=GOLDEN):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"No golden cases at {path}; record them with python -m model_lab.select_golden")
    golden = json.loads(path.read_text(encoding="utf-8"))
    cases = {case["kind"]: case for case in golden["cases"]}
    if set(cases) not in KINDS or len(cases) != len(golden["cases"]):
        raise ValueError("The golden file needs one normal and one unpredictable case (and at most one sparse case)")
    return golden, cases
