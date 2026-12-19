"""Internal JP8-R4 prospective issuance. Nothing in this module enables public serving."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
import types

import joblib
import numpy as np
import pandas as pd
import scipy

HERE = Path(__file__).resolve().parent
R4 = HERE / "artifacts"
MANIFEST = "b2c0c809637e7426419f407101ad8475ff21882248e3309e54d8d7749c313790"
RUNTIME = "2a02db9f232b567da9d1226636c4d0d46d65c2b5e50239621b077d3f094d1db5"
MODEL = "0913987a9a80060cd8d36635f576d399ca49a2d1941b1884de03977abc204f58"
KEY = ["district", "apt", "exact_area"]
LOG = ["log_10", "log_25", "log_50", "log_75", "log_90"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def code_digest():
    return digest(RUNTIME.encode() + Path(__file__).read_bytes()
                  + (HERE / "range_features.py").read_bytes())


def load_engine():
    data = (R4 / "jp8r4_manifest.json").read_bytes()
    path = R4 / "jp8r4_runtime.py"
    code = path.read_bytes()
    if digest(data) != MANIFEST or digest(code) != RUNTIME:
        raise ValueError("unapproved runtime or manifest")
    manifest = json.loads(data)
    rt = types.ModuleType("jp8r4_runtime")
    rt.__file__ = str(path)
    # The frozen research runtime inserts a lab-only dependency directory.
    # Execute verified bytes with a private sys.path so it cannot change import lookup.
    import builtins
    local_sys = types.SimpleNamespace(path=sys.path.copy())

    def runtime_import(name, *args, **kwargs):
        return local_sys if name == "sys" else builtins.__import__(name, *args, **kwargs)

    rt.__builtins__ = dict(vars(builtins), __import__=runtime_import)
    exec(compile(code, str(path), "exec"), vars(rt))
    if (sys.version_info[:2] != (3, 14) or rt.lgb.__version__ != "4.6.0"
            or (joblib.__version__, np.__version__, pd.__version__, scipy.__version__)
            != ("1.6.0", "2.5.4", "3.1.0", "1.18.1")
            or manifest["service"]["sha256"] != MODEL
            or manifest["features"] != rt.FEATURES or manifest["model_config"] != rt.CONFIG):
        raise ValueError("unapproved JP8 environment or configuration")
    engine = rt.load_service(R4 / "jp8r4_quantile_model.joblib", MODEL)
    if engine.district_code != manifest["district_code"]:
        raise ValueError("district mapping mismatch")
    return engine, rt


def month(t):
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def current(t):
    now = datetime.now(timezone(timedelta(hours=9)))
    if t != now.year * 12 + now.month - 1:
        raise ValueError("JP8 requires current KST month")


def calibrate(db, engine, t, contracts):
    # Only actual issues of this model can enter calibration. Labels stop at t-2.
    rows = db.execute("""
        SELECT m,district,apt,exact_area,cur,raw FROM public.jeonse_range_issues
        WHERE model_sha256=%s AND issue_kind='prospective' AND m IN (%s,%s)
        ORDER BY m,district,apt,exact_area
    """, (MODEL, t-8, t-5)).fetchall()
    if not rows:
        return None
    past = pd.DataFrame(rows, columns=["m", *KEY, "cur", "raw"])
    past[LOG] = np.stack(past.pop("raw"))
    # Freeze each issue once at m+5. At m+8 reuse its original contract IDs
    # and amounts, even if the source was collected again in the meantime.
    columns = ["m", *KEY, "rid", "ym", "y"]
    frozen = db.execute("""
        SELECT m,district,apt,exact_area,rid,ym,y FROM public.jeonse_range_outcomes
        WHERE m IN (%s,%s) ORDER BY m,district,apt,exact_area,rid
    """, (t-8, t-5)).fetchall()
    observed = pd.DataFrame(frozen, columns=columns)
    if t-5 in set(past.m) and t-5 not in set(observed.m):
        labels = contracts[contracts.ym.between(t-4, t-2)]
        fresh = past.loc[past.m.eq(t-5), ["m", *KEY]].merge(labels[columns[1:]], on=KEY)
        if not fresh.empty:
            observed = fresh if observed.empty else pd.concat([observed, fresh], ignore_index=True)
    if observed.empty:
        return None
    cal = past.merge(observed, on=["m", *KEY], validate="one_to_many")
    if cal.rid.isna().any() or not cal.rid.is_unique:
        raise ValueError("duplicate or missing contract ID")
    if len(observed) > len(frozen):
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO public.jeonse_range_outcomes (m,district,apt,exact_area,rid,ym,y)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, fresh[columns].itertuples(index=False, name=None))
    if set(cal.m) != {t-8, t-5} or set(cal.ym) != set(range(t-7, t-1)):
        return None
    return engine.offsets(t, cal)


class Shadow:
    def __init__(self):
        self.engine, self.runtime = load_engine()
        self.snapshot = None

    def publish(self, db, t):
        current(t)
        from . import range_features

        if db.info.transaction_status.name != "IDLE":
            raise ValueError("JP8 publication requires a fresh connection")
        # build owns the read-only repeatable-read transaction for both inputs and labels.
        x = range_features.build(db, t)
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            if not db.execute("SELECT pg_try_advisory_xact_lock(8084, %s)", (t,)).fetchone()[0]:
                raise ValueError("JP8 publication in progress")
            db.execute((HERE.parent / "db" / "jeonse_shadow.sql").read_text(encoding="utf-8"))
            contracts = x.attrs.pop("contracts")
            source = x.attrs.pop("source_sha256")
            x = x.sort_values(KEY).reset_index(drop=True)
            if not x.m.eq(t).all() or not x.source.eq(t-2).all():
                raise ValueError("incorrect JP8 source month")
            raw = self.engine.raw(x)
            offsets = calibrate(db, self.engine, t, contracts)
            adjusted = None if offsets is None else self.engine.predict(x, offsets)
            status = "raw_only" if offsets is None else "calibrated"
            visible = self.engine.displayable(x)
            inputs = x.assign(district_code=x.district.map(self.engine.district_code))[
                self.runtime.FEATURES].to_numpy(dtype="float32")
            version = digest(source.encode() + inputs.tobytes() +
                             x[[*KEY, "complex_id", "cur"]].to_csv(index=False).encode())
            code = code_digest()
            existing = db.execute("""
                SELECT district,apt,exact_area,raw,offsets,adjusted,data_sha256,code_sha256
                FROM public.jeonse_range_issues WHERE m=%s AND model_sha256=%s
            """, (t, MODEL)).fetchall()
            keys = list(x[KEY].itertuples(index=False, name=None))
            lookup = {key: i for i, key in enumerate(keys)}
            moves = None if offsets is None else offsets.tolist()
            if existing:
                if len(existing) != len(keys):
                    raise ValueError("incomplete JP8 issue")
                for district, apt, area, q, off, adj, data_id, code_id in existing:
                    i = lookup.get((district, apt, area))
                    if (i is None or version != data_id or code_id != code or q != raw[i].tolist()
                            or moves != off or adj != (None if adjusted is None else adjusted[i].tolist())):
                        raise ValueError("JP8 publication mismatch")
            else:
                with db.cursor() as cursor, cursor.copy("""
                    COPY public.jeonse_range_issues
                    (m,district,apt,exact_area,model_sha256,data_sha256,code_sha256,source_sha256,
                     complex_id,inputs,n,cur,raw,offsets,adjusted,calibration_status,exclusion)
                    FROM STDIN
                """) as stream:
                    for i, key in enumerate(keys):
                        reason = None if visible[i] else ("district" if key[0]=="11740" else "cur")
                        cid = x.complex_id.iat[i]
                        stream.write_row((t, *key, MODEL, version, code, source,
                                          None if pd.isna(cid) else cid, inputs[i].tolist(),
                                          int(x.n.iat[i]), float(x.cur.iat[i]), raw[i].tolist(),
                                          moves, None if adjusted is None else adjusted[i].tolist(),
                                          status, reason))
            current(t)
        self.snapshot = (t, x, lookup, visible, version, code)
        return dict(rows=len(x), inserted=0 if existing else len(x), displayable=int(visible.sum()),
                    origin_month=month(t), calibration_status=status, model_sha256=MODEL,
                    data_sha256=version, code_sha256=code)

    def examples(self):
        if self.snapshot is None:
            return []
        _, _, lookup, visible, *_ = self.snapshot
        return [(d, a, str(area)) for (d, a, area), i in lookup.items() if visible[i]]

    def predict(self, db, t, district, apt, area_exact):
        current(t)
        key = (district, apt, Decimal(str(area_exact)))
        result = dict(status="insufficient_data", range=None, model_version="JP8-R4",
                      origin_month=month(t), source_end=month(t-2), target_start=month(t+1),
                      target_end=month(t+3), unit="만원")
        if self.snapshot is None or self.snapshot[0] != t:
            # A restart must not require reissuing against a revised trade ledger.
            row = db.execute("""
                SELECT raw,offsets,adjusted,inputs,cur,exclusion FROM public.jeonse_range_issues
                WHERE m=%s AND district=%s AND apt=%s AND exact_area=%s AND model_sha256=%s
                  AND code_sha256=%s AND issue_kind='prospective'
            """, (t, *key, MODEL, code_digest())).fetchone()
            if row is None:
                raise ValueError("no matching JP8 issue")
            if row[5] is not None:
                return result
            unit = pd.DataFrame([row[3]], columns=self.runtime.FEATURES)
            if unit.m.iat[0] != t:
                raise ValueError("incorrect stored origin")
            unit = unit.assign(m=t, source=t-2, cur=row[4], district=district, apt=apt)
            if not self.engine.displayable(unit)[0]:
                return result
        else:
            _, x, lookup, visible, version, code = self.snapshot
            i = lookup.get(key)
            if i is None or not visible[i]:
                return result
            row = db.execute("""
                SELECT raw,offsets,adjusted FROM public.jeonse_range_issues
                WHERE m=%s AND district=%s AND apt=%s AND exact_area=%s AND model_sha256=%s
                  AND data_sha256=%s AND code_sha256=%s AND issue_kind='prospective'
            """, (t, *key, MODEL, version, code)).fetchone()
            unit = x.iloc[[i]]
        raw = self.engine.raw(unit)[0].tolist()
        if row is None or raw != row[0]:
            raise ValueError("JP8 raw prediction mismatch")
        if row[1] is None:
            return dict(result, status="calibration_unavailable", raw=raw)
        adjusted = self.engine.predict(unit, row[1])[0].tolist()
        if adjusted != row[2]:
            raise ValueError("JP8 calibrated prediction mismatch")
        return dict(result, status="ok", raw=raw, range=dict(lower=adjusted[0], upper=adjusted[4]))
