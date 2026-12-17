"""Check an artifact, and optionally the API serving it, against the golden cases (plan-model-lab §8).

    python -m model_lab.check_golden --artifact PATH [--base-url http://127.0.0.1:8000]
    python -m model_lab.check_golden --all-districts --base-url http://127.0.0.1:8000

Offline: the recorded input row is predicted with PATH. The artifact the cases were recorded with must give the
recorded values; another artifact prints its new expected values. Online: the API serving PATH must answer the
same values, and must not predict the unpredictable case. --all-districts (online only) asks the home list of
every district and fails when one does not answer 200 with rows.
"""
import argparse
import json
import math
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from model_contract import eligibility_of, horizon_group, load_artifact, model_version
from model_lab.golden import GOLDEN, answer, load_golden, serving_model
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


def same_growth(found, recorded):
    """Equal raw growth; a horizon the row is not served is None on both sides."""
    return len(found) == len(recorded) and all(
        (a is None and b is None) or (a is not None and b is not None and close(a, b))
        for a, b in zip(found, recorded))


def short_only(expected):
    """What a served sparse case must look like (contract-mid-horizons §3): short-group horizons only, medium."""
    wrong = []
    if any(horizon_group(item["months"]) != "short" for item in expected["forecasts"]) or not expected["forecasts"]:
        wrong.append("sparse horizons")
    if expected.get("confidence_tier") != "medium":
        wrong.append("sparse confidence_tier")
    return wrong


def check_offline(artifact_path, golden_path=GOLDEN):
    golden, cases = load_golden(golden_path)
    artifact = load_artifact(artifact_path)
    normal = cases["normal"]
    model = serving_model(artifact)
    growth, expected = answer(model, normal["input"], golden["indexed_reference"])
    same = file_sha256(artifact_path) == golden["artifact"]["sha256"]
    result = {"same_artifact": same, "model_version": model_version(artifact), "growth": growth,
              "expected": expected}
    sparse = cases.get("sparse")
    # Only a model that opens sparse rows answers the sparse case; another one leaves it to the next recording.
    if sparse is not None and eligibility_of(artifact)[0] == 1:
        sparse_growth, sparse_expected = answer(model, sparse["input"], golden["indexed_reference"])
        result["sparse_expected"] = sparse_expected
        wrong = short_only(sparse_expected)
        if wrong:
            raise ValueError(f"The sparse case is served wrongly: {', '.join(wrong)}")
    if same:
        wrong = differences(expected, normal["expected"])
        if not same_growth(growth, normal["growth"]):
            wrong.insert(0, "growth")
        if sparse is not None and "sparse_expected" not in result:
            wrong.append("sparse case (this artifact keeps sparse rows closed)")
        elif sparse is not None:
            wrong += [f"sparse {name}" for name in differences(sparse_expected, sparse["expected"])]
            if not same_growth(sparse_growth, sparse["growth"]):
                wrong.append("sparse growth")
        if wrong:
            raise ValueError(f"The recorded artifact no longer gives the recorded values: {', '.join(wrong)}")
    return result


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
    sparse = cases.get("sparse")
    if sparse is not None and "sparse_expected" in offline:
        status, body = request(base_url, "/api/predict", {**key(sparse), "as_of": as_of})
        if status != 200:
            raise ValueError(f"/api/predict answered {status} for the sparse case")
        wrong = differences(body, offline["sparse_expected"]) + short_only(body)
        if wrong:
            raise ValueError(f"API values of the sparse case differ: {', '.join(wrong)}")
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


def check_all_districts(base_url):
    """Failures of /api/complexes over the districts /api/districts lists: [(district, status, rows)]."""
    status, districts = request(base_url, "/api/districts", {})
    if status != 200 or not districts:
        raise ValueError(f"/api/districts answered {status}")
    failures = []
    for district in districts:
        name = district["name"]
        # include_sort=true as the site asks it: only then does the list run the model (and can fail).
        status, homes = request(base_url, "/api/complexes", {"include_sort": "true", "district": name})
        rows = len(homes) if status == 200 and isinstance(homes, list) else 0
        if status != 200 or rows == 0:
            failures.append((name, status, rows))
    return failures, len(districts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--golden", type=Path, default=GOLDEN)
    parser.add_argument("--all-districts", action="store_true",
                        help="online only: every district's home list must answer 200 with rows")
    args = parser.parse_args(argv)
    if args.all_districts and not args.base_url:
        parser.error("--all-districts needs --base-url")
    if not args.artifact and not args.all_districts:
        parser.error("--artifact is required unless --all-districts is the only check")
    try:
        if args.artifact:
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
    if args.all_districts:
        try:
            failures, total = check_all_districts(args.base_url)
        except ValueError as error:
            raise SystemExit(f"District check failed: {error}")
        if failures:
            print("District  Status  Rows")
            for name, status, rows in failures:
                print(f"{name}  {status}  {rows}")
            raise SystemExit(f"District check failed: {len(failures)} of {total} districts: "
                             f"{', '.join(name for name, _, _ in failures)}")
        print(f"Districts: all {total} home lists answer 200 with rows.")


if __name__ == "__main__":
    main()
