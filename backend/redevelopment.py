"""Validate and import publication-dated Seoul redevelopment snapshots.

  python redevelopment.py report
  python redevelopment.py snapshot --file verified.csv --published-on YYYY-MM-DD [--apply]

Snapshot mode validates a reconciled UTF-8 CSV. Its publication date is the earliest
date on which all supplied fields can be used, including households and completion
status. A partial snapshot does not establish supply of zero outside its verified rows.
"""
import argparse
import csv
from datetime import date
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg.types.json import Jsonb

from facilities import valid

SNAPSHOT_SQL = """CREATE TABLE IF NOT EXISTS redevelopment_project_snapshots (
    published_on date PRIMARY KEY,
    complete_coverage boolean NOT NULL,
    projects jsonb NOT NULL CHECK (jsonb_typeof(projects) = 'array')
)"""

SNAPSHOT_COLUMNS = (
    "project_id", "dong", "name", "latitude", "longitude", "planned_households",
    "project_approved_on", "management_disposal_on", "completed_on",
    "completion_status", "source",
)


def read_snapshot(path, published_on):
    """Read a reconciled export whose fields were all available on the supplied date."""
    projects = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if (len(reader.fieldnames or ()) != len(SNAPSHOT_COLUMNS)
                or set(reader.fieldnames or ()) != set(SNAPSHOT_COLUMNS)):
            raise ValueError("snapshot CSV columns must be: " + ", ".join(SNAPSHOT_COLUMNS))
        for number, raw in enumerate(reader, 2):
            try:
                if None in raw or None in raw.values():
                    raise ValueError
                row = {key: value.strip() for key, value in raw.items()}
                project_id = row["project_id"]
                if not project_id or project_id in projects or not row["name"] or not row["source"]:
                    raise ValueError
                lat, lon = float(row["latitude"]), float(row["longitude"])
                households = _parse_int(row["planned_households"])
                if not valid(lat, lon) or not households:
                    raise ValueError
                for field in ("project_approved_on", "management_disposal_on", "completed_on"):
                    value = date.fromisoformat(row[field]) if row[field] else None
                    if value is not None and value > published_on:
                        raise ValueError
                    row[field] = value.isoformat() if value else None
                approved = [row[field] for field in ("project_approved_on", "management_disposal_on")
                            if row[field]]
                completed = row["completed_on"]
                if (not approved or row["completion_status"] not in {"active", "completed"}
                        or (row["completion_status"] == "completed") != bool(completed)
                        or (completed and completed < max(approved))):
                    raise ValueError
            except ValueError:
                raise ValueError(f"invalid or duplicate snapshot project at CSV row {number}") from None
            row.update(latitude=lat, longitude=lon, planned_households=households)
            projects[project_id] = row
    if not projects:
        raise ValueError("snapshot contains no verified projects")
    return [projects[project_id] for project_id in sorted(projects)]


def store_snapshot(db, published_on, projects, *, complete_coverage=False):
    """Insert once per publication date. Accept identical retries without overwriting history."""
    with db.transaction():
        db.execute(SNAPSHOT_SQL)
        inserted = db.execute(
            "INSERT INTO redevelopment_project_snapshots VALUES (%s, %s, %s) "
            "ON CONFLICT (published_on) DO NOTHING RETURNING published_on",
            (published_on, complete_coverage, Jsonb(projects)),
        ).fetchone()
        if inserted is None:
            current = db.execute(
                "SELECT complete_coverage, projects FROM redevelopment_project_snapshots "
                "WHERE published_on = %s", (published_on,),
            ).fetchone()
            if current != (complete_coverage, projects):
                raise ValueError("a different snapshot already exists for this publication date")

def _parse_int(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        return None
    return int(text.replace(",", ""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("report", "snapshot"))
    parser.add_argument("--file", type=Path)
    parser.add_argument("--published-on", type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true", help="Write a verified snapshot to the explicit snapshot DSN")
    parser.add_argument("--complete-coverage", action="store_true", help="Assert that the snapshot covers the entire reporting area")
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        if args.file is None or args.published_on is None:
            parser.error("snapshot requires --file and --published-on")
        try:
            projects = read_snapshot(args.file, args.published_on)
            if args.apply:
                dsn = os.environ.get("JIPFIT_REDEVELOPMENT_SNAPSHOT_DSN")
                if not dsn:
                    parser.error("--apply requires JIPFIT_REDEVELOPMENT_SNAPSHOT_DSN")
                with psycopg.connect(dsn, connect_timeout=8) as db:
                    store_snapshot(db, args.published_on, projects, complete_coverage=args.complete_coverage)
        except (OSError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        except psycopg.Error as exc:
            raise SystemExit(f"snapshot database error ({exc.sqlstate or type(exc).__name__})") from None
        print(json.dumps({"published_on": args.published_on.isoformat(), "projects": len(projects),
                          "complete_coverage": args.complete_coverage, "applied": args.apply}))
        return 0
    if args.file or args.published_on or args.apply or args.complete_coverage:
        parser.error("snapshot options require the snapshot command")
    with psycopg.connect(connect_timeout=8) as db:
        if not db.execute("SELECT to_regclass('redevelopment_projects')").fetchone()[0]:
            print("redevelopment_projects: table not created yet")
            return 0
        total, located = db.execute(
            "SELECT count(*), count(latitude) FROM redevelopment_projects"
        ).fetchone()
        print(f"redevelopment_projects: {total:,} total, {located:,} geocoded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
