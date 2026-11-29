"""Check an artifact, and optionally the API serving it, against the golden cases (plan-model-lab §8).

    python -m model_lab.check_golden --artifact PATH [--base-url http://127.0.0.1:8000]

Offline: the recorded input row is predicted with PATH. The artifact the cases were recorded with must give the
recorded values; another artifact prints its new expected values. Online: the API serving PATH must answer the
same values, and must not predict the unpredictable case.
"""
import argparse
import json
import math
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from model_contract import load_artifact, model_version
from model_lab.golden import GOLDEN, answer, load_golden
from model_lab.panel import file_sha256

TOLERANCE = 1e-10


def close(a, b):
    return math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE)


def differences(found, expected):
    """Names of the API values that differ."""
    result = []
    if not close(found["reference_price_manwon"], expected["reference_price_manwon"]):
        result.append("reference_price_manwon")
    if [f["months"] for f in found["forecasts"]] != [f["months"] for f in expected["forecasts"]]:
        return [*result, "horizons"]
    for new, old in zip(found["forecasts"], expected["forecasts"]):
        result += [f"{old['months']}m {key}" for key in ("price_manwon", "return_percent")
                   if not close(new[key], old[key])]
    return result


def check_offline(artifact_path, golden_path=GOLDEN):
    golden, cases = load_golden(golden_path)
    artifact = load_artifact(artifact_path)
    normal = cases["normal"]
    growth, expected = answer(artifact["model"], normal["input"], golden["indexed_reference"])
    same = file_sha256(artifact_path) == golden["artifact"]["sha256"]
    if same:
        wrong = differences(expected, normal["expected"])
        if not all(close(a, b) for a, b in zip(growth, normal["growth"], strict=True)):
            wrong.insert(0, "growth")
        if wrong:
            raise ValueError(f"The recorded artifact no longer gives the recorded values: {', '.join(wrong)}")
    return {"same_artifact": same, "model_version": model_version(artifact), "growth": growth,
            "expected": expected}


def request(base_url, path, params):
    """(status, body) of a GET; HTTP errors are statuses, not exceptions."""
    try:
        with urlopen(f"{base_url.rstrip('/')}{path}?{urlencode(params)}", timeout=30) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, None


def check_online(base_url, offline, golden_path=GOLDEN):
    golden, cases = load_golden(golden_path)
    normal, unpredictable = cases["normal"], cases["unpredictable"]
    as_of = golden["as_of"]

    def key(case):
        return {"complex_id": case["complex_id"], "area_group": case["area_group"]}

    status, body = request(base_url, "/api/predict", {**key(normal), "as_of": as_of})
    if status != 200:
        raise ValueError(f"/api/predict answered {status} for the normal case")
    if body.get("model_version") != offline["model_version"]:
        raise ValueError(f"The API serves {body.get('model_version')}, not {offline['model_version']}")
    wrong = differences(body, offline["expected"])
    if wrong:
        raise ValueError(
            f"API values differ from the offline values: {', '.join(wrong)}. Check that the API serves this "
            f"artifact, JIPFIT_INDEXED_REFERENCE={int(golden['indexed_reference'])}, and that the database input "
            "has not been republished since the cases were recorded (record them again if it has).")
    status, latest = request(base_url, "/api/predict", key(normal))
    if status != 200 or latest["as_of"] != as_of:
        found = latest["as_of"] if latest else status
        raise ValueError(f"The service month is {found}, not {as_of}: the home list cannot be checked. "
                         "Record the golden cases again for the service month.")
    status, _ = request(base_url, "/api/predict", {**key(unpredictable), "as_of": as_of})
    if status != 404:
        raise ValueError(f"The unpredictable case must be 404, the API answered {status}")
    district = unpredictable["complex_id"].split(" ")[1]
    status, homes = request(base_url, "/api/complexes", {"district": district})
    if status != 200:
        raise ValueError(f"/api/complexes answered {status}")
    listed = [home for home in homes if home["complex_id"] == unpredictable["complex_id"]
              and home["area_group"] == unpredictable["area_group"]]
    if len(listed) != 1 or listed[0]["predictable"] is not False:
        raise ValueError("The home list must show the unpredictable case with predictable=false")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--artifact", required=True, type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--golden", type=Path, default=GOLDEN)
    args = parser.parse_args(argv)
    try:
        offline = check_offline(args.artifact, args.golden)
        if offline["same_artifact"]:
            print("Offline: the recorded values are reproduced.")
        else:
            print(f"Offline: new artifact {offline['model_version']}; expected values:")
            print(json.dumps({"growth": offline["growth"], **offline["expected"]}, ensure_ascii=False, indent=2))
        if args.base_url:
            check_online(args.base_url, offline, args.golden)
            print("Online: the API matches, and the unpredictable case is not predicted.")
    except ValueError as error:
        raise SystemExit(f"Golden check failed: {error}")


if __name__ == "__main__":
    main()
