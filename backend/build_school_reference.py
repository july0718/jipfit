"""Run python build_school_reference.py PATH_TO_JIPFIT_MODEL_LAB to refresh the static disclosure snapshot."""
import argparse
from collections import defaultdict
import csv
import json
from math import ceil, isfinite
from pathlib import Path

OUTPUT = Path(__file__).parent / "data" / "school_reference.json"
RATES = ("retake_rate", "elite_share", "univ4_rate")
TOP_SHARE = 0.2     # Same definition as X7c (link_schools.py top): the highest 20% of Seoul middle schools.


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source)


def ratio(value):
    number = float(value)
    if not 0 <= number <= 1:
        raise ValueError(f"Invalid school ratio {value}")
    return number


def top_middle_schools(source):
    """school_keys of the top 20% middle schools by 3-year elite-school rate (X7c: with coordinates, not 광역모집).

    Returns (top keys, schools counted). ceil(0.2 * n) schools, descending rate, ties broken by file order."""
    placed = {r["SHL_IDF_CD"] for r in rows(source / "school_match.csv")
              if r["latitude"] and r["longitude"] and isfinite(float(r["latitude"])) and isfinite(float(r["longitude"]))}
    middle = [r for r in rows(source / "school_metrics.csv")
              if r["학교급"] == "중" and int(r["광역모집중"]) == 0 and r["school_key"] in placed and r["mid_elite_rate_3y"]]
    middle.sort(key=lambda r: -float(r["mid_elite_rate_3y"]))     # sorted() is stable
    return {r["school_key"] for r in middle[:ceil(TOP_SHARE * len(middle))]}, len(middle)


def build(lab):
    source = lab / "scripts/X7_school"
    districts = {r["district_name"]: r["school_group"] for r in rows(source / "school_groups.csv")}
    metrics = {r["db_school_key"]: r for r in rows(source / "school_metrics.csv") if r["학교급"] == "중"}
    top, _ = top_middle_schools(source)
    nearby = defaultdict(dict)
    near_top = defaultdict(bool)
    for link in rows(source / "data/middle_links.csv"):
        school = metrics[link["school_key"]]
        if school["학교명"] != link["school_name"] or link["same_district"] != "True":
            raise ValueError(f"Check middle school link {link}")
        near_top[link["complex_id"]] |= school["school_key"] in top
        nearby[link["complex_id"]][int(link["rank"])] = {
            "name": school["학교명"], "distance_m": round(float(link["distance_m"])),
            "elite_rate": round(ratio(school["mid_elite_rate_3y"]), 6),
        }

    complexes, groups = {}, {}
    for row in rows(lab / "extra/x7_school.csv"):
        key = row["complex_id"]
        if key in complexes:
            raise ValueError(f"Duplicate complex {key}")
        links = nearby.pop(key, {})
        if not links and not any(row[f"x7_high_{k}_grp"] for k in RATES):
            complexes[key] = None
            continue
        if set(links) != {1, 2, 3}:
            raise ValueError(f"Incomplete middle schools for {key}")
        group = districts[key.split()[1]]
        rates = {k: ratio(row[f"x7_high_{k}_grp"]) for k in RATES}
        if groups.setdefault(group, rates) != rates:
            raise ValueError(f"Inconsistent rates for {group}")
        complexes[key] = {"school_group": group, "middle_schools": [links[i] for i in (1, 2, 3)],
                          "mid_top20": near_top[key]}

    if nearby or len(groups) != 11:
        raise ValueError("Unmatched complexes or missing school groups")
    # Rank the original proportions before rounding. Equal proportions share the same rank.
    ranked = {}
    for group, rates in groups.items():
        ranks = {k: 1 + sum(other[k] > v for other in groups.values()) for k, v in rates.items()}
        ranked[group] = {"ranks": ranks, **{k: round(v, 6) for k, v in rates.items()}}
    return {"source": "학교알리미 2024~2026 공시 3년 평균", "groups": ranked, "complexes": complexes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    snapshot = build(parser.parse_args().lab)
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
                      encoding="utf-8", newline="\n")
