"""First judgement for registered complexes with no result or operator decision."""
import hashlib
import json

from lifecycle_check import existence, sources, stage, store, verifier_version
from lifecycle_check.monthly import hold_mass_confirmations, prepare_cache, write_batch
from lifecycle_inbox import apply_inbox


def batch_name(day, ids):
    body = json.dumps(sorted(ids), ensure_ascii=False, separators=(",", ":")).encode()
    return f"daily-new-{day:%Y%m%d}-{hashlib.sha256(body).hexdigest()[:16]}"


def run_daily(slot_day, *, workers=stage.WORKERS):
    paths = stage.Paths()
    with store.connect() as lock:
        if not store.try_lock(lock):
            print(f"Lifecycle daily-new {slot_day}: 판정 잠금 충돌, 다음 일간으로 이월", flush=True)
            return ["lifecycle-new:locked"]
        ids = store.new_complex_ids(lock)
        if not ids:
            return []
        day = stage.judging_day(slot_day)
        # A crash can leave a published bundle with only some districts committed.
        if any(paths.batches.glob("daily-new-*")) or any(paths.batches.glob("monthly-*")):
            if apply_inbox(paths.batches, day):
                return ["lifecycle-new:apply"]
            ids = store.new_complex_ids(lock)
            if not ids:
                return []
        cache = paths.daily / day.isoformat()
        if problem := stage.input_problem(paths, cache, False):
            print(f"Lifecycle daily-new {slot_day}: {problem[1]}", flush=True)
            return [f"lifecycle-new:{problem[0]}"]
        with sources.read_once():
            tables, fingerprints = stage.read_inputs(day)
            existence._MANAGED.clear()
            prepare_cache(cache, paths.reference, day)
            remaining = stage.gather(tables, fingerprints, cache, paths.reference, workers,
                                     target_ids=ids, minutes=10)
            # Operator decisions made while collecting take precedence.
            ids &= store.new_complex_ids(lock)
            if not ids:
                return []
            as_of = stage.judging_day(day)
            version = verifier_version()
            outcome = stage.evaluate(tables, fingerprints, cache, paths.reference, as_of, version, target_ids=ids)
            batch = batch_name(slot_day, ids)
            for result in outcome["results"]:
                result["result_key"] = f"{batch}:{result['complex_id']}"
            guarded = hold_mass_confirmations(outcome, stage.states_of(tables), 0)
            deferred = len(ids) - len(guarded["results"])
            print(f"Lifecycle {batch}: 신규 {len(ids):,}, 이월 {deferred:,}", flush=True)
            if guarded["results"]:
                if not (paths.batches / batch).exists():
                    write_batch(guarded, paths.batches, paths.reports, as_of, version, daily_batch=batch)
                if apply_inbox(paths.batches, as_of):
                    return ["lifecycle-new:apply"]
            return ["lifecycle-new:collecting"] if remaining or deferred else []
