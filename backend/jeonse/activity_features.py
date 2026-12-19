"""JP6-B4. Origin t = year * 12 + month - 1, Asia/Seoul. Raw ledger only."""
from decimal import Decimal
from hashlib import sha256
import json

import numpy as np
import pandas as pd
from rental_ingest import CANCEL_FIELDS


DISTRICTS = """11110 11140 11170 11200 11215 11230 11260 11290 11305 11320
11350 11380 11410 11440 11470 11500 11530 11545 11560 11590 11620 11650
11680 11710 11740""".split()
KEY = ["district", "apt", "area"]
KINDS = ("new", "all", "paid", "renew")


class Incomplete(ValueError):
    """No complete, stable Seoul edition at this origin."""


def _month(m):
    return f"{m // 12:04d}-{m % 12 + 1:02d}"


def _edition(db, t):
    months = {_month(i): i for i in range(t - 13, t - 1)}
    # Both arrival in this ledger and original acquisition must precede sealing.
    rows = db.execute("""
        SELECT DISTINCT ON (district,month) district,month,collection_id,raw_count,
               sha256,extract(epoch FROM collected_at)::text,extract(epoch FROM recorded_at)::text
        FROM public.rental_activity_collections
        WHERE district=ANY(%s) AND month=ANY(%s)
          AND collected_at <= recorded_at AND recorded_at <= statement_timestamp()
          AND recorded_at < %s::timestamptz
          AND collected_at >= (month || '-01 00:00:00+09')::timestamptz
        ORDER BY district,month,collected_at DESC
    """, (DISTRICTS, list(months), _month(t+1) + "-01 00:00:00+09")).fetchall()
    if len(rows) != 300 or {(d, m) for d, m, _, n, *_ in rows if n > 0} != {
            (d, m) for d in DISTRICTS for m in months}:
        raise Incomplete("Incomplete Seoul history")
    return sha256(json.dumps(rows).encode()).hexdigest(), {
        cid: (d, months[m], n) for d, m, cid, n, *_ in rows}


def revision(db, t):
    return _edition(db, t)[0]


_SQL = """
WITH source AS (
    SELECT collection_id, source_order, c.district, c.month, trim(apt_seq) apt, exact_area,
           raw, apt_seq, use_rr_right, raw->>'contractType' kind,
           nullif(trim(raw->>'monthlyRent'),'') rent_text,
           nullif(trim(raw->>'deposit'),'') dep_text,
           trim(coalesce(nullif(raw->>'excluUseAr',''),raw->>'exclUseAr')) area_text
    FROM public.rental_activity_rows JOIN public.rental_activity_collections c USING(collection_id)
    WHERE collection_id=ANY(%s) {scope}
), parsed AS (
    SELECT *, replace(rent_text,',','')::numeric rent, replace(dep_text,',','')::numeric dep
    FROM source
)
SELECT collection_id, apt, exact_area, count(*),
       count(*) FILTER (WHERE rent=0 AND dep>0 AND kind='신규' AND use_rr_right=''),
       count(*) FILTER (WHERE rent>0),
       count(*) FILTER (WHERE rent=0 AND dep>0 AND kind='갱신'),
       count(*) FILTER (WHERE rent=0 AND dep>0 AND kind=''),
       bool_and((
           raw->>'sggCd'=district AND raw->>'dealMonth' ~ '^[0-9]{1,2}$'
           AND (raw->>'dealYear')||'-'||lpad(raw->>'dealMonth',2,'0')=month
           AND exact_area IS NOT DISTINCT FROM
               CASE WHEN area_text ~ '^[0-9]+([.][0-9]+)?$' THEN area_text::numeric END
           AND apt_seq IS NOT DISTINCT FROM raw->>'aptSeq'
           AND use_rr_right IS NOT DISTINCT FROM raw->>'useRRRight'
           AND NOT EXISTS (
               SELECT FROM unnest(%s::text[]) AS flags(field)
               WHERE upper(coalesce(trim(raw->>field),'')) NOT IN ('','N','0','FALSE','-')
           )
           AND kind IN ('','신규','갱신') AND use_rr_right IN ('','사용')
           AND (rent_text IS NULL OR rent_text ~ '^([0-9]+|[0-9]{1,3}(,[0-9]{3})+)$')
           AND (dep_text IS NULL OR dep_text ~ '^([0-9]+|[0-9]{1,3}(,[0-9]{3})+)$')
       ) IS TRUE), max(source_order)
FROM parsed GROUP BY collection_id, apt, exact_area
ORDER BY collection_id, min(source_order)
"""


def build(db, t, *, district=None, apt=None, apartments=None):
    """One apartment still includes all areas. The batch validates all ledger totals."""
    digest, ledger = _edition(db, t)
    if apt is not None or district is not None:
        if apartments is not None or apt is None or district is None:
            raise ValueError("Expected both district and apt")
        apartments = [(district, apt)]
    single = apartments is not None
    params = ()
    scope = ""
    ids = list(ledger)
    if single:
        pairs = list(apartments)
        districts = {d for d, _ in pairs}
        if not districts.issubset(DISTRICTS):
            raise ValueError("Invalid district")
        ids = [cid for cid, (d, _, _) in ledger.items() if d in districts]
        scope = "AND (c.district,trim(apt_seq)) IN (SELECT * FROM unnest(%s::text[],%s::text[]))"
        params = ([d for d, _ in pairs], [a for _, a in pairs])
    sql = _SQL.replace("{scope}", scope)
    totals = dict.fromkeys(ids, 0)
    cells = []
    for cid, key, area, n, new, paid, renew, unknown, valid, hi in db.execute(
            sql, (ids, *params, list(CANCEL_FIELDS))):
        d, month, expected = ledger[cid]
        if not valid or hi > expected:
            raise ValueError("Invalid source row")
        totals[cid] += n
        if key and area is not None and area.is_finite() and area > 0:
            cells.append((d, key, float(area), area, month, n, new, paid, renew, unknown))
    if not single and any(n != ledger[cid][2] for cid, n in totals.items()):
        raise Incomplete("Source row counts")
    frame = pd.DataFrame(cells, columns=KEY + ["exact_area", "month", "all_n", "new_n",
                                                "paid_n", "renew_n", "unknown_n"])
    if revision(db, t) != digest:
        raise Incomplete("Edition changed")
    if single and frame.empty:
        return _features(frame, t)
    return _validated(frame, t, single)


def from_cells(cells, t):
    """Offline JP01 inspection only. Float keys cannot recover original decimal text."""
    history = cells.loc[cells.month.between(t - 13, t - 2)].copy()
    if "exact_area" not in history:
        history["exact_area"] = history.area.map(lambda x: Decimal(str(x)))
    return _validated(history, t, False)


def _validated(h, t, single):
    counts = ["new_n", "paid_n", "renew_n"]
    if "unknown_n" in h:
        counts.append("unknown_n")
    nums = h[counts + ["all_n", "month"]]
    if (nums.isna().any().any() or not all(pd.api.types.is_integer_dtype(x) for x in nums.dtypes)
            or (nums < 0).any().any() or (nums > np.iinfo(np.int32).max).any().any()
            or (h[counts].sum(axis=1) > h.all_n).any()):
        raise ValueError("Invalid counts")
    h = h[h.all_n > 0].sort_values("month", kind="stable")
    if not single and set(zip(h.district, h.month)) != {
            (d, m) for d in DISTRICTS for m in range(t - 13, t - 1)}:
        raise Incomplete("Missing positive cells")
    if (h[KEY + ["exact_area"]].isna().any().any() or h.apt.str.strip().eq("").any()
            or not np.isfinite(h.area).all() or (h.area <= 0).any()
            or h.duplicated(KEY + ["month"]).any()
            or h[KEY + ["exact_area"]].drop_duplicates().duplicated(KEY).any()
            or not h.exact_area.astype(float).eq(h.area).all()):
        raise ValueError("Invalid, duplicate or colliding keys")
    return _features(h, t)


def _features(h, t):
    keys = h.drop_duplicates(KEY, ignore_index=True)[KEY + ["exact_area"]]
    cells = h.groupby(KEY, sort=False, observed=True).ngroup().to_numpy(dtype=int)
    apt = keys.groupby(KEY[:2], sort=False, observed=True).ngroup().to_numpy(dtype=int)
    offsets = h.month.to_numpy(dtype=int) - (t - 13)
    angle = 2 * np.pi * (t % 12) / 12
    out = dict(keys.items())
    out.update(x_area=keys.area.astype("float64"), x_sin=np.float32(np.sin(angle)),
               x_cos=np.float32(np.cos(angle)))
    for kind in KINDS:
        values = np.zeros((len(keys), 12), dtype=np.int64)
        values[cells, offsets] = h[kind + "_n"]
        pooled = np.zeros((apt.max(initial=-1) + 1, 12), dtype=np.int64)
        np.add.at(pooled, apt, values)
        for name, matrix, take in (("x_" + kind, values, slice(None)), ("x_apt_" + kind, pooled, apt)):
            active = matrix > 0
            for width in (3, 6, 12):
                col = "x_k" if (name, width) == ("x_new", 12) else f"{name}{width}"
                total = matrix[:, -width:].sum(axis=1)
                if (total > np.iinfo(np.int32).max).any():
                    raise OverflowError(col)
                out[col] = total.astype(np.int32)[take]
                out[f"{name}_months{width}"] = active[:, -width:].sum(axis=1, dtype=np.int8)[take]
            # Newest permitted month is t-2. Missing event has lag 14.
            lag = np.where(active.any(axis=1), 2 + active[:, ::-1].argmax(axis=1), 14)
            out[name + "_lag"] = lag.astype(np.int8)[take]
    return pd.DataFrame(out)
