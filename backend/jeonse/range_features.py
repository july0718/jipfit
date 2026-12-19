"""JP8-R4 inputs from the current repeatable-read snapshot. No retrospective issuance."""
from hashlib import sha256
import json

import numpy as np
import pandas as pd

from rental_ingest import CANCEL_FIELDS
from .activity_features import DISTRICTS

KEY = ["district", "apt", "exact_area"]
BAND = ["district", "band"]
NAMES = """종로구 중구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구
서대문구 마포구 양천구 강서구 구로구 금천구 영등포구 동작구 관악구 서초구 강남구 송파구 강동구""".split()
CODES = dict(zip(NAMES, DISTRICTS, strict=True))



def _month(m):
    return f"{m // 12:04d}-{m % 12 + 1:02d}"


def _history(db, t, digest):
    months = {_month(m): m for m in [*range(t-23, t-20), *range(t-13, t-1)]}
    editions = db.execute("""
        SELECT DISTINCT ON (district,month) district,month,collection_id,raw_count,sha256,
               extract(epoch FROM collected_at)::text,extract(epoch FROM recorded_at)::text
        FROM public.rental_activity_collections
        WHERE district=ANY(%s) AND month=ANY(%s)
          AND recorded_at <= transaction_timestamp() AND collected_at <= recorded_at
          AND recorded_at < %s::timestamptz
          AND collected_at >= (month || '-01 00:00:00+09')::timestamptz
        ORDER BY district,month,collected_at DESC
    """, (DISTRICTS, list(months), _month(t+1)+"-01 00:00:00+09")).fetchall()
    ledger = {cid: (d, months[m], n) for d, m, cid, n, *_ in editions if n > 0}
    if len(ledger) != 375 or {(d, m) for d, m, *_ in editions} != {
            (d, m) for d in DISTRICTS for m in months}:
        raise ValueError("Incomplete JP8 Seoul history including t-23..t-21")
    digest.update(json.dumps(editions).encode())
    # The raw renewal flag is per source position. Clean fingerprints can merge
    # multiple contracts with conflicting rights and are used only for linkage.
    records = db.execute("""
        SELECT r.collection_id, r.source_order, trim(r.apt_seq), r.exact_area,
               r.raw->>'contractType', r.raw->>'useRRRight',
               nullif(trim(r.raw->>'monthlyRent'),''), nullif(trim(r.raw->>'deposit'),''),
               p.complex_id,
               (r.raw->>'sggCd'=c.district AND
                (r.raw->>'dealYear')||'-'||lpad(r.raw->>'dealMonth',2,'0')=c.month AND
                r.apt_seq IS NOT DISTINCT FROM r.raw->>'aptSeq' AND
                r.use_rr_right IS NOT DISTINCT FROM r.raw->>'useRRRight' AND
                r.exact_area IS NOT DISTINCT FROM
                  coalesce(nullif(r.raw->>'excluUseAr',''),r.raw->>'exclUseAr')::numeric AND
                NOT EXISTS (
                    SELECT 1 FROM unnest(%s::text[]) AS flags(field)
                    WHERE upper(coalesce(trim(r.raw->>flags.field),'')) NOT IN ('','-','N','0','FALSE')
                )) IS TRUE
        FROM public.rental_activity_rows r JOIN public.rental_activity_collections c USING(collection_id)
        LEFT JOIN public.rental_trades p ON p.collection_id=r.collection_id
            AND p.fingerprint=r.fingerprint AND p.district=c.district
        WHERE r.collection_id=ANY(%s) ORDER BY r.collection_id,r.source_order
    """, (list(CANCEL_FIELDS), list(ledger)))
    seen = dict.fromkeys(ledger, 0)
    rows = []
    for cid, order, apt, area, kind, right, rent, dep, link, valid in records:
        d, m, _ = ledger[cid]
        seen[cid] += 1
        if (not valid or order != seen[cid] or kind not in ("", "갱신", "신규")
                or right not in ("", "사용")):
            raise ValueError("Unresolved JP8 source position or contract")
        if not apt or area is None or not area.is_finite() or area <= 0:
            continue
        if kind == "신규" and right == "" and rent and int(rent.replace(",", "")) == 0 and dep:
            amount = int(dep.replace(",", ""))
            if amount > 0:
                rows.append((d, apt, area, m, f"{cid}:{order}", amount, link))
    if any(seen[cid] != item[2] for cid, item in ledger.items()):
        raise ValueError("JP8 source count mismatch")
    return pd.DataFrame(rows, columns=KEY + ["ym", "rid", "y", "complex_id"])


def _sales(db, t, digest):
    # This snapshot has no per-trade revision/availability timestamps. Its
    # cancellation state cannot be used for historical origins or backfilling.
    rows = db.execute("""
        SELECT complex_id,area_group,extract(year FROM contract_date)::int*12+
               extract(month FROM contract_date)::int-1 AS ym,
               price_manwon::float8,area::float8,trade_id,is_cancelled
        FROM public.trades WHERE contract_date >= %s::date AND contract_date < %s::date
        ORDER BY trade_id
    """, (_month(t-16)+"-01", _month(t-1)+"-01")).fetchall()
    digest.update(_month(t).encode())
    for row in rows:
        digest.update(repr(row).encode())
    df = pd.DataFrame(rows, columns=["complex_id","group","ym","price","area","id","cancelled"])
    df = df.loc[df.cancelled.eq(False)].copy()
    df["district"] = df.complex_id.str.split(" ").str[1].map(CODES)
    if (df.district.isna().any() or not df.area.gt(0).all() or not df.price.gt(0).all()
            or df.groupby("district").ym.nunique().reindex(DISTRICTS).ne(15).any()):
        raise ValueError("Incomplete JP8 sale edition")
    df["ppm"] = df.price / df.area
    keys = ["district", "complex_id", "group"]
    monthly = df.groupby(keys + ["ym"]).ppm.agg(["size", "median"]).reset_index()

    def price(m):
        count = monthly[monthly.ym.between(m-13, m-2)].groupby(keys)["size"].sum()
        current = monthly[monthly.ym.between(m-7, m-2)].groupby(keys)["median"].median()
        eligible = current[count.reindex(current.index).ge(3)]
        return np.exp(np.log(eligible).groupby(level="district").median()).reindex(DISTRICTS)

    now, before = price(t), price(t-3)
    if now.isna().any() or before.isna().any():
        raise ValueError("Missing eligible district sale")
    return pd.DataFrame({"sale_price": now, "sale": now / before - 1})


def _features(h, t, sale):
    w = h[h.ym.between(t-13, t-2)].copy()
    w["area"] = w.exact_area.astype(float)
    if w.groupby("area").exact_area.nunique().gt(1).any():
        raise ValueError("Distinct areas collide in float64")
    w["ppm"] = w.y / w.area
    w["band"] = np.select([w.area <= 60, w.area <= 85], [0, 1], default=2)
    g = w.groupby(KEY)
    x = g.y.quantile([.1,.25,.5,.75,.9]).unstack()
    x.columns = ["q10","q25","q50","q75","q90"]
    x["n"], x["age"] = g.size(), t - g.ym.max()
    x["spread"] = (x.q90 - x.q10) / x.q50
    x["cur"], x["ppm"] = x.q50, g.ppm.median()
    for length in (6, 3):
        recent = w[w.ym >= t-length-1].groupby(KEY)
        x[f"n{length}"] = recent.size().reindex(x.index, fill_value=0)
        x["cur"] = recent.y.median().reindex(x.index).fillna(x.cur)
        x["ppm"] = recent.ppm.median().reindex(x.index).fillna(x.ppm)
    x["trend"] = x.cur / x.q50 - 1
    x["old"] = h[h.ym.between(t-23, t-21)].groupby(KEY).y.median()
    x["gap"] = x.cur / x.old - 1
    x["band"], x["area"] = g.band.first(), g.area.first()
    linked = w.dropna(subset=["complex_id"])
    links = linked.groupby(KEY[:2]).complex_id
    reverse = linked.groupby(["district","complex_id"]).apt.nunique()
    unique = links.first().where(links.nunique().eq(1))
    unique = unique.where(unique.isin(reverse[reverse.eq(1)].index.get_level_values(1)))
    x = x[x.n >= 3].reset_index().join(unique.rename("complex_id"), on=KEY[:2])
    x["complex_id"] = x.complex_id.astype(object).where(x.complex_id.notna(), None)
    bands = w.groupby(BAND).y
    context = bands.size().rename("band_n").to_frame()
    context["band_trend"] = w[w.ym >= t-4].groupby(BAND).y.median() / bands.median() - 1
    x = x.join(context, on=BAND).join(sale, on="district")
    x["m"], x["source"] = t, t-2
    x["ratio"] = x.pop("ppm") / x.pop("sale_price")
    if not np.isfinite(x[["sale", "ratio"]]).all().all() or not x.ratio.gt(0).all():
        raise ValueError("Missing sale or invalid ratio")
    return x


def build(db, t):
    """Own or reuse a repeatable-read snapshot. t = year*12+month-1."""
    from .shadow import current
    current(t)
    digest = sha256()
    idle = db.info.transaction_status.name == "IDLE"
    with db.transaction():
        if idle:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        elif db.execute("SHOW transaction_isolation").fetchone()[0] not in ("repeatable read", "serializable"):
            raise ValueError("JP8 requires a consistent snapshot")
        # A sales snapshot has no per-row acquisition timestamp. Never replay
        # today's revisions as an older origin, even in an externally opened tx.
        db_month = db.execute("""
            SELECT to_char(transaction_timestamp() AT TIME ZONE 'Asia/Seoul', 'YYYY-MM')
        """).fetchone()[0]
        if db_month != _month(t):
            raise ValueError("JP8 snapshot month mismatch")
        history = _history(db, t, digest)
        sale = _sales(db, t, digest)
    result = _features(history, t, sale)
    result.attrs["source_sha256"] = digest.hexdigest()
    result.attrs["contracts"] = history.loc[history.ym.between(t-13,t-2), KEY+["ym","rid","y"]]
    result.attrs["sale_edition"] = _month(t)
    result.attrs["old_complete"] = True
    return result
