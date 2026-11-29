"""Opening dates of subway stations, per station and line (plan-model-lab §13-6).

  python station_openings.py load      # create the table and replace it with facilities_seed/station_openings.json
  python station_openings.py report    # station lines without an opening date, and dates without a station

The national station standard data has no opening date, so the seed is written from the operators' official
opening histories, each row naming its source: {"rows": [[역명, 노선, "YYYY-MM-DD", 출처], ...]}. Station and line
names are those of facility_stations (lines joined with "·"). Both commands are run by hand; nothing creates
the table automatically, and the features stay empty until it is loaded.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import unicodedata

import psycopg

SEED = Path(__file__).resolve().parent / "facilities_seed" / "station_openings.json"
TABLE_SQL = """CREATE TABLE IF NOT EXISTS facility_station_openings (
    name text NOT NULL, line text NOT NULL, opened_on date NOT NULL, source text NOT NULL,
    PRIMARY KEY (name, line))"""


def normalize(text):
    """A station or line name for matching: NFKC, without spaces and a trailing "(...)" note."""
    return re.sub(r"\([^)]*\)$", "", re.sub(r"\s", "", unicodedata.normalize("NFKC", str(text))))


def station_lines(stations):
    """(facility row position, name, line) per line of each (name, lines, latitude, longitude) station."""
    return [(position, normalize(name), normalize(line))
            for position, (name, lines, *_) in enumerate(stations) for line in str(lines).split("·") if line]


def read_seed(path=SEED):
    rows, seen = [], set()
    for number, row in enumerate(json.loads(Path(path).read_text(encoding="utf-8"))["rows"], start=1):
        if len(row) != 4 or not all(str(value).strip() for value in row):
            raise ValueError(f"Row {number} needs a station, a line, an opening date and a source")
        name, line, opened, source = row
        try:
            opened = date.fromisoformat(opened)
        except (TypeError, ValueError):
            raise ValueError(f"Row {number}: {opened!r} is not a YYYY-MM-DD date") from None
        key = normalize(name), normalize(line)
        if key in seen:
            raise ValueError(f"Row {number}: {name} {line} is listed twice")
        seen.add(key)
        rows.append((name, line, opened, source))
    return rows


def load(db, path=None):
    """Replace the table with the seed; an empty seed only creates the table."""
    rows = read_seed(path or SEED)
    with db.transaction():
        db.execute(TABLE_SQL)
        if rows:
            db.execute("DELETE FROM facility_station_openings")
            with db.cursor() as cursor:
                cursor.executemany("INSERT INTO facility_station_openings VALUES (%s, %s, %s, %s)", rows)
    return len(rows)


def unmatched(db):
    """(station lines without an opening date, opening rows without a station line), both sorted."""
    stations = {(name, line) for _, name, line in station_lines(
        db.execute("SELECT name, lines FROM facility_stations ORDER BY seq").fetchall())}
    openings = {(normalize(name), normalize(line)) for name, line in
                db.execute("SELECT name, line FROM facility_station_openings").fetchall()}
    return sorted(stations - openings), sorted(openings - stations)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("load", "report"))
    args = parser.parse_args(argv)
    with psycopg.connect(connect_timeout=8) as db:
        if args.command == "load":
            count = load(db)
            print(f"Station openings: {count} rows loaded" if count else
                  "Station openings: the seed has no rows; the table was only created")
        if not db.execute("SELECT to_regclass('facility_station_openings')").fetchone()[0]:
            raise SystemExit("No facility_station_openings table yet: run the load command")
        without, extra = unmatched(db)
    print(f"Station lines without an opening date: {len(without)} (left out of the features)")
    for name, line in without:
        print(f"  {name} {line}")
    print(f"Opening rows without a station: {len(extra)}")
    for name, line in extra:
        print(f"  {name} {line}")


if __name__ == "__main__":
    main()
