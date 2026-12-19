"""JP6-B4 detail service with atomic ledger editions and a fixed model."""
import csv
import io
import json
import logging
import platform
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP
from hashlib import sha256
from pathlib import Path
from threading import Lock

import joblib
import numpy as np
import pandas as pd
import scipy
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier

from . import activity_features as features

ROOT = Path(__file__).resolve().parent / "artifacts"
PIN = "0833b976c2af9fcdd0eeaeac648266b3df8c21970387f5a29bec2c1f38345051"
MODEL = "2fbd70ba4b75ed786d9f841c4faeda2cfdbbcb4e5c1c0d5f2004e4c916f7f64d"
GRADES = ("희소", "보통", "활발")
NOTICE = "최근 12개월 이 면적의 신규 전세 계약은 0건입니다. ‘활발’은 서울 내 상대 전망이며, 이와 비슷한 사례가 적어 해석에 주의해 주세요."
KEY = ["district", "apt", "exact_area"]


def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("JP6 digest mismatch")
    return data


def display(area):
    return (5 * int((area / 5).to_integral_value(ROUND_HALF_EVEN)),
            int((area * 100).to_integral_value(ROUND_HALF_UP)))


def roster(mapping, areas):
    def rows(data):
        return csv.DictReader(io.StringIO(data.decode("utf-8-sig")))

    links, reverse, groups = {}, set(), {}
    for row in rows(mapping):
        cid = row["complex_id"]
        key = row["district"], row["aptSeq"]
        if cid in links or key in reverse or not all((*key, cid)):
            raise ValueError("Ambiguous complex")
        links[cid] = key
        reverse.add(key)
        if row["enabled"] == "True":
            groups[cid] = set(map(int, row["allowed_area_groups"].split("|")))
    allowed, seen = {}, set()
    for row in rows(areas):
        cid, area = row["complex_id"], Decimal(row["exact_area"])
        group, label = display(area)
        if (group not in groups.get(cid, ()) or links[cid] != (row["district"], row["aptSeq"])
                or (group, label) != (int(row["area_group"]), int(row["display_key"]))
                or (cid, group, label) in seen):
            raise ValueError("Ambiguous area")
        allowed[cid, area] = (*links[cid], area)
        seen.add((cid, group, label))
    if (len(links), len(groups), len({k[:2] for k in seen}), len(allowed)) != (5626, 4386, 8369, 11712):
        raise ValueError("Roster size")
    return allowed


def boundaries(scores):
    if scores.ndim != 1 or not scores.size or not ((scores >= 0) & (scores <= 1)).all():
        raise ValueError("Invalid probabilities")
    values, idx, counts = np.unique(scores, return_inverse=True, return_counts=True)
    twice = 2 * counts.cumsum() - counts
    s = 5 * twice
    n = len(scores)
    cuts = np.array([values[s >= p*n].min(initial=np.inf) for p in (2, 8)])
    grades = cuts.searchsorted(scores, side="right")
    if not np.array_equal(grades, np.where(s < 2*n, 0, np.where(s >= 8*n, 2, 1))[idx]):
        raise ValueError("Inconsistent thresholds")
    return cuts, twice[idx] / (2*n), grades


def _checks(frame, x, scores, grades):
    return {key: (sha256(row.tobytes()).digest(), h.tobytes(), int(g))
            for key, row, h, g in zip(frame[KEY].itertuples(index=False, name=None),
                                      x.to_records(index=False), scores, grades, strict=True)}


def _eligible(db, candidates):
    """Current identity and all display candidates are a veto only, never model inputs."""
    ids = list({cid for cid, area in candidates})
    if not ids:
        return set()
    present = {row[0] for row in db.execute("""
        SELECT complex_id FROM complexes JOIN complex_lifecycle_state USING(complex_id)
        WHERE complex_id = ANY(%s) AND existence_status='현존' AND existence='present'
          AND pending_hold_code IS NULL AND pending_result_key IS NULL
    """, (ids,)).fetchall()}
    apts = list({key[1] for key in candidates.values()})
    links, reverse, displayed = defaultdict(set), defaultdict(set), defaultdict(set)
    for cid, district, apt, area in db.execute("""
        SELECT DISTINCT complex_id,district,trim(apt_seq),area FROM rental_trades
        WHERE complex_id=ANY(%s) OR trim(apt_seq)=ANY(%s)
        UNION ALL SELECT DISTINCT complex_id,NULL,NULL,area FROM trades WHERE complex_id=ANY(%s)
    """, (ids, apts, ids)).fetchall():
        if apt:
            links[cid].add((district, apt))
            reverse[district, apt].add(cid)
        displayed[cid, display(area)].add(area)
    return {(cid, area) for (cid, area), (d, a, _) in candidates.items()
            if cid in present and links[cid] == {(d, a)} and reverse[d, a] == {cid}
            and displayed[cid, display(area)] == {area}}


def _unambiguous(keys):
    groups = defaultdict(list)
    for d, a, area in keys:
        groups[d, a, display(area)].append((d, a, area))
    return {items[0] for items in groups.values() if len(items) == 1}


def _month(t):
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def failure(status):
    return dict(status=status, grade=None, zero_active_notice=False)


def _success(t, area, grade, k):
    notice = grade == 2 and k == 0
    result = dict(status="ok", grade=GRADES[grade], exclusive_m2=area,
                  origin_month=_month(t), data_through=_month(t-2),
                  target_start=_month(t+1), target_end=_month(t+3),
                  comparison="서울 내 상대평가", zero_active_notice=bool(notice))
    if notice:
        result["zero_active_message"] = NOTICE
    return result


@dataclass(frozen=True)
class Edition:
    t: int
    revision: str
    cuts: np.ndarray
    checks: dict
    eligible: frozenset
    summary: dict


class Activity:
    def __init__(self):
        pins = json.loads(checked(ROOT / "jp6b4_manifest.json", PIN))["sha256"]

        def read(name):
            return checked(ROOT / name, pins[name])

        meta = self.meta = json.loads(read("model_manifest.json"))
        spec = json.loads(read("jp6b_spec.json"))
        data = read("jp1_activity_model.joblib")
        self.allowed = roster(read("jp6b4_final_complex_map.csv"), read("jp6b4_area_allowlist.csv"))
        if (spec["id"] != "JP6-B-2025-09-v1" or meta["version"] != "JP6-B-2025-09"
                or not MODEL == meta["model_sha256"] == spec["model"]["sha256"] == sha256(data).hexdigest()
                or platform.python_version() not in ("3.14.11", "3.14.4", "3.15.2")
                or any(lib.__version__ != meta["versions"][lib.__name__]
                       for lib in (np, pd, scipy, sklearn, joblib))):
            raise ValueError("Incompatible JP6 service")
        model = self.model = joblib.load(io.BytesIO(data))
        if (type(model) is not HistGradientBoostingClassifier or model.get_params() != meta["params"]
                or model.classes_.tolist() != [0, 1] or model.random_state != 20261219
                or list(model.feature_names_in_) != meta["features"] or len(meta["features"]) != 59):
            raise ValueError("Model schema")
        self._lock = Lock()
        self._edition = None
        self._provenance = dict(
            manifest_sha256=PIN, model_sha256=MODEL,
            schema_sha256=sha256(json.dumps(meta["dtypes"]).encode()).hexdigest(),
            code_sha256=sha256(Path(__file__).read_bytes() + Path(features.__file__).read_bytes()).hexdigest(),
            versions={**meta["versions"], "python": platform.python_version()})

    def score(self, frame):
        x = frame.iloc[:, 4:]
        if (list(x) != self.meta["features"] or x.dtypes.astype(str).to_dict() != self.meta["dtypes"]
                or not np.isfinite(x.to_numpy()).all() or frame.duplicated(KEY).any()):
            raise ValueError("Feature schema")
        return x, self.model.predict_proba(x)[:, 1]

    def refresh(self, db, t):
        with self._lock:
            self._refresh(db, t)

    def ensure_current(self, db, t):
        edition = self._edition
        if edition and edition.t == t and edition.revision == features.revision(db, t):
            return
        if not self._lock.acquire(blocking=False):
            raise features.Incomplete("Refresh in progress")
        try:
            edition = self._edition
            if not edition or edition.t != t or edition.revision != features.revision(db, t):
                self._refresh(db, t)
        finally:
            self._lock.release()

    def _refresh(self, db, t):
        if t < self.meta["m"]:
            raise features.Incomplete("Before frozen roster")
        rev = features.revision(db, t)
        frame = features.build(db, t)
        x, scores = self.score(frame)
        cuts, _, grades = boundaries(scores)
        checks = _checks(frame, x, scores, grades)
        unique = _unambiguous(checks)
        candidates = {pair: key for pair, key in self.allowed.items() if key in unique}
        eligible = frozenset(_eligible(db, candidates))
        summary = dict(**self._provenance, sealed_at=datetime.now(timezone.utc).isoformat(),
                       origin_month=_month(t), data_through=_month(t-2), revision=rev,
                       rows=len(scores), candidates=len(candidates), eligible=len(eligible),
                       cuts=[float(c) if np.isfinite(c) else None for c in cuts],
                       empty=[bool(np.isinf(c)) for c in cuts],
                       ties=[int(sum(scores == c)) for c in cuts],
                       grade_counts={g: int((grades == i).sum()) for i, g in enumerate(GRADES)})
        if features.revision(db, t) != rev:
            raise features.Incomplete("Source changed")
        self._edition = Edition(t, rev, cuts, checks, eligible, summary)

    def stats(self):
        edition = self._edition
        return {} if edition is None else dict(edition.summary)

    def examples(self):
        edition = self._edition
        return [] if edition is None else sorted((cid, format(a, "f")) for cid, a in edition.eligible)

    def predict(self, db, t, complex_id, exclusive_m2):
        return self.predict_batch(db, t, [(complex_id, exclusive_m2)])[0]

    def predict_batch(self, db, t, pairs):
        try:
            return self._predict(db, t, pairs)
        except features.Incomplete:
            return [failure("updating") for _ in pairs]
        except Exception as exc:
            logging.getLogger(__name__).warning("Activity blocked (%s)", type(exc).__name__)
            return [failure("unavailable") for _ in pairs]

    def _predict(self, db, t, pairs):
        edition = self._edition
        if edition is None or edition.t != t or features.revision(db, t) != edition.revision:
            raise features.Incomplete("No current edition")
        keys = [(cid, Decimal(area)) for cid, area in pairs]
        candidates = {pair: self.allowed[pair] for pair in keys if pair in edition.eligible}
        if not candidates:
            return [failure("insufficient") for _ in pairs]
        apartments = sorted({key[:2] for key in candidates.values()})
        scope = (dict(district=apartments[0][0], apt=apartments[0][1]) if len(apartments) == 1
                 else dict(apartments=apartments))
        # Rebuild A over [t-13,t-2] before restricting to each exact D.
        frame = features.build(db, t, **scope)
        wanted = set(candidates.values())
        unique = _unambiguous(frame[KEY].itertuples(index=False, name=None))
        frame = frame.loc[[key in wanted for key in frame[KEY].itertuples(index=False, name=None)]]
        if len(frame) != len(wanted):
            raise ValueError("Missing monthly key")
        x, scores = self.score(frame)
        grades = edition.cuts.searchsorted(scores, side="right")
        checks = _checks(frame, x, scores, grades)
        if any(edition.checks[key] != value for key, value in checks.items()):
            raise ValueError("Live inference mismatch")
        counts = dict(zip(checks, frame.x_k, strict=True))
        valid = _eligible(db, candidates)
        if features.revision(db, t) != edition.revision or self._edition is not edition:
            raise features.Incomplete("Edition changed")
        return [_success(t, raw, checks[candidates[pair]][2], counts[candidates[pair]])
                if pair in valid and candidates[pair] in unique else failure("insufficient")
                for pair, (_, raw) in zip(keys, pairs, strict=True)]
