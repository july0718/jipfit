# 집핏 갱신 파이프라인 6차 수정 설계서 (추가 검수 결함 9건 전수 해결)

작성일: 2026-11-26  
대상 저장소: `C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit`  
목적: 5차 수정 이후 추가 검수에서 재현된 기능상 문제 9건(#1~#9)을 기존 55개 갱신 테스트·73개 백엔드 전체 테스트·23개 프런트엔드 테스트 회귀 없이 일괄 해결한다.

---

## 0. 공통 원칙 (절대 준수 불변식)

1. **기존 안전장치 유지**
   - 빈 실거래 API 응답으로 기존 거래를 삭제하지 않는다.
   - 식별이 모호하거나 무효·순환 결정이 걸린 단지에 자동 별칭을 걸거나 신규 등록하지 않는다.
   - 명시적 취소 순증이 없는 한 운영자 승인 없이 유효 거래를 이력(`trade_revisions`)으로 제거하지 않는다.
   - **기등록 단지의 별칭 변경(`A → B`)으로 인해 동일한 API 거래 1건이 두 단지에 동시에 유효 거래 2건으로 노출되지 않게 한다.**
2. **공유 선점 및 펜싱 무결성**
   - 상시 워커의 완료·실패·기한 연장은 **현재 유효한 선점 토큰(`claim_token`)을 보유한 워커만** 기록할 수 있다.
   - DB 시도 기록(`refresh_worker_attempts`)에 접근할 수 없어 공유 선점이 불가능한 동안에는 독립 워커들이 로컬 메모리에서 임의로 작업을 시작하지 않고 재시도 유예(`skip`)로 대기한다(Fail-Closed).
3. **무중단·멱등 스키마 및 구버전 상태 이관**
   - 스키마 변경과 구버전 잔여 상태 이관(#7 구형 미게시 체크포인트, #8 구형 `running` 재시도 행)은 `IF NOT EXISTS` 및 일회성 조건부 쿼리로 작성해 중복 실행돼도 이중 합산이나 상태 역전이 없어야 한다.
4. **psycopg3 SQL 자리표시 준수**
   - 모든 `.execute()` / `.executemany()` SQL 문자열에 `%s` 외의 단독 `%`를 넣지 않고 파라미터(`LIKE %s`)로 전달하며, 자리표시 수와 파라미터 튜플 길이를 정확히 맞춘다(`check_placeholders` 및 `SqlPlaceholderTest` 통과 필수).
5. **작업 경계 준수**
   - 로컬 파일 수정과 단위 테스트만 수행한다. `git commit`, `git push` 등 모든 Git 쓰기 명령과 Docker·운영 DB 직접 조작은 수행하지 않는다.

---

## 1. 목표 및 변경 범위

| 파일 경로 | 해결 항목 | 변경 요약 |
|---|---|---|
| `backend/db/metadata_refresh.sql` | #3, #7, #8 | `refresh_worker_attempts.claim_token text` 컬럼 추가(#3); 구버전 `running`+`next_attempt_at IS NOT NULL` 행을 `deferred`로 1회 이관(#8); 구버전 `slot_start IS NULL` 미게시 체크포인트를 `refresh_publish_pending`으로 1회 이관(#7) |
| `backend/refresh.py` | #1, #2, #3, #4, #7, #8, #9 | 결정 체인·무효·순환 종단 해석(`resolve_decisions`) 및 `actionable_months` 재귀 반영(#2); 기등록 단지 별칭(`A → B`) 시 확실한 1:1 거래는 같은 트랜잭션에서 소속 변경(`UPDATE trades SET complex_id`)하고 불확실·정정 동반 건은 단지 간 `pair_revisions`로 두 번째 유효 거래 공개 보류(#1); 구형 미게시 체크포인트 런타임 이관(#7); 펜싱 토큰(`claim_token`) 검증 및 실행 중 선점 기한 연장 하트비트(#3); DB 장애 시 공유 선점 불가 유예 정책(#4); 구형 `running` 재시도 행 런타임 정규화(#8); 단일 구 워커의 자동 조회(`metadata:<구>:auto-only`)와 검증 파일 포함(`metadata:<구>`) 키 분리(#9) |
| `backend/automatic_metadata.py` | #5, #6 | K-apt 단지 반영을 SAVEPOINT로 감싸고 `kapt_verified_links` 저장 직전 같은 행을 `FOR UPDATE`로 잠근 채 주소·이름·준공연도를 함께 재확인(#5); 완료된 배치(`automatic:kapt`) 및 선행 최신 월이 있으면 `cache_db`가 보류·캐시 행을 추가하지 못하게 차단하고 `not claimed`·조기 완료 분기에서 잔여 `pending` 정리(#6) |
| `backend/test_refresh_pipeline.py` | #1~#9 전체 | 기존 DB 장애 폴백 테스트를 새 Fail-Closed 정책에 맞게 갱신하고, #1~#9 전 항목 재현·검증 회귀 테스트 추가 |

그 외 파일(`molit.py`, `refresh_metadata.py`, `trade_revisions.sql`, `frontend/*` 등)은 수정하지 않는다.

---

## 2. DB 스키마 및 인터페이스 계약

### 2.1 스키마 및 업그레이드 이관 (`backend/db/metadata_refresh.sql`)

1. **`refresh_worker_attempts` 테이블 정의 및 마이그레이션 (#3)**
   - `CREATE TABLE IF NOT EXISTS refresh_worker_attempts (...)`에 `claim_token text` 컬럼을 포함한다.
   - `DO $$ BEGIN ... END $$;` 블록에 다음을 추가한다.
     ```sql
     ALTER TABLE IF EXISTS refresh_worker_attempts ADD COLUMN IF NOT EXISTS claim_token text;
     ```

2. **구버전 `running` 재시도 대기 행 이관 (#8)**
   - 구버전은 재시도 대기 상태를 `status = 'running'`이면서 `next_attempt_at IS NOT NULL`로 기록했다(신버전은 `running`일 때 항상 `next_attempt_at IS NULL`). `DO $$` 블록 이후(또는 내부)에서 다음 멱등 `UPDATE`를 실행한다.
     ```sql
     UPDATE refresh_worker_attempts
     SET status = 'deferred', lease_until = NULL, claim_token = NULL
     WHERE status = 'running' AND next_attempt_at IS NOT NULL;
     ```

3. **구버전 미게시 체크포인트 1회 이관 (#7)**
   - 구버전이 커밋한 체크포인트는 `slot_start IS NULL`이며 `refresh_publish_pending`에 적재되지 않았다. `slot_start`를 채우면서 미게시 증감량만 `refresh_publish_pending`으로 **단 한 번** 이관한다.
     ```sql
     WITH migrated_checkpoints AS (
         UPDATE daily_trade_checkpoints c
         SET slot_start = c.created_at
         WHERE c.slot_start IS NULL
         RETURNING c.district, c.day, c.added, c.removed, c.created_at
     )
     INSERT INTO refresh_publish_pending(district, day, added, removed)
     SELECT m.district, m.day, m.added, m.removed
     FROM migrated_checkpoints m
     WHERE (m.added <> 0 OR m.removed <> 0)
       AND NOT EXISTS (
           SELECT 1 FROM district_refresh_runs r
           WHERE r.district = m.district AND r.day = m.day AND r.finished_at >= m.created_at
       )
     ON CONFLICT (district, day) DO UPDATE
     SET added = refresh_publish_pending.added + EXCLUDED.added,
         removed = refresh_publish_pending.removed + EXCLUDED.removed;
     ```

### 2.2 내부 인터페이스 계약 (`backend/refresh.py`)

- `resolve_decisions(decisions, known_ids) -> tuple[dict[str, str], set[str], dict[str, str]]`
  - `(valid_aliases, self_confirmed, invalid_targets)` 반환.
- `pair_revisions(pending_rows, additions, aliases=None) -> tuple[Counter, list[tuple[int, tuple]]]`
  - `aliases`가 주어지면 `old_key[0]`을 `aliases.get(old_key[0], old_key[0])`로 사상해 별칭 대상 단지의 신규 거래 후보와도 1:1 매칭한다.
- `AttemptStore` (`MemoryAttemptStore` / `DbAttemptStore`)
  - `claim_attempt(worker, slot_start, now, *, max_attempts, retry_delay=600, lease_seconds=7200) -> tuple[str, tuple[int, str] | float]`
    - 선점 성공: `("claimed", (attempts, claim_token))`
    - 실행 불가/유예: `("skip", wait_seconds)`
  - `renew_lease(worker, slot_start, now, *, claim_token, lease_seconds=7200) -> bool`
  - `finish(worker, slot_start, status, next_attempt_at, *, attempts=None, claim_token=None) -> bool`
- `run_slot(worker, job, now=None, store=None, *, max_retries=3, retry_delay=600, now_fn=None, lease_seconds=7200, heartbeat_interval=None) -> float`
- `worker_names(district=None, metadata_dir=None) -> tuple[str, str]`
  - `base_meta = f"metadata:{district}" if district else "metadata"`
  - `metadata_key = base_meta if metadata_dir else f"{base_meta}:auto-only"`

---

## 3. 항목별 상세 설계 명세

### 묶음 A: 단지 식별 체인 해석 및 기등록 단지 별칭 변경 시 거래 정합성 (#1, #2)

#### A-1. #2 [높음·조건부] 다단계 별칭 체인·중간 무효 결정·순환 감지 (`backend/refresh.py`)

- **근본 원인**: `reconcile()`이 `decisions[cid]`의 1단계 `target in known_ids`만 확인하고 그 `target` 자체에 걸린 후속 결정을 추적하지 않아, `A → B → 없는단지`에서 `A`의 거래가 무효 상태인 `B`에 등록되고 `A → B → C`에서 `B`에 멈추며 `A ↔ B` 순환도 걸러내지 못한다.
- **해결 설계**:
  1. **`resolve_decisions(decisions, known_ids)` 구현**:
     ```python
     def resolve_decisions(decisions, known_ids):
         """Follow source -> target chains to their terminal target; flag cycles and unknown endpoints."""
         valid_aliases = {}
         self_confirmed = set()
         invalid_targets = {}
         for src in decisions:
             visited = set()
             curr = src
             while True:
                 if curr in visited:
                     invalid_targets[src] = curr
                     break
                 if curr not in decisions:
                     if curr in known_ids:
                         valid_aliases[src] = curr
                     else:
                         invalid_targets[src] = curr
                     break
                 nxt = decisions[curr]
                 if nxt == curr:
                     if curr == src:
                         self_confirmed.add(src)
                     elif curr in known_ids:
                         valid_aliases[src] = curr
                     else:
                         invalid_targets[src] = curr
                     break
                 visited.add(curr)
                 curr = nxt
         return valid_aliases, self_confirmed, invalid_targets
     ```
  2. **`reconcile()` 적용**:
     - `refresh_day is not None`일 때 `valid_aliases, self_confirmed, invalid_targets = resolve_decisions(decisions, known_ids)`를 계산한다(`refresh_day is None`이면 빈 컬렉션).
     - `for cid, name, address, built in complexes.values():` 루프에서:
       - `cid in decisions`인 경우:
         - `cid in self_confirmed` → `continue`
         - `cid in valid_aliases` → `aliases[cid] = valid_aliases[cid]; continue`
         - `cid in invalid_targets` → `invalid_decisions[cid] = invalid_targets[cid]`, `held[cid] = sorted(set(current_parcels.get(parcel, []) + incoming[parcel]) - {cid})`, `continue`
       - `cid in known_ids` → `continue`
       - 이름 일치 자동 매칭(`len(matches) == 1`)에서도 매칭된 기존 단지 `m = matches[0]`가 `invalid_targets`에 속해 있으면 별칭하지 않고 아래 `held` 분기로 넘기며, 정상인 경우 `aliases[cid] = valid_aliases.get(m, m)`으로 최종 대상에 연결한다.
     - 리매핑 맵은 이번 달 `complexes` 밖의 기등록 원본 단지까지 포괄하도록 `effective_aliases = {**valid_aliases, **aliases}`로 통합한다.
  3. **`actionable_months()` 동기화**:
     - SQL 내부에 `WITH RECURSIVE decision_walk` CTE를 두어 순환(`NOT (d.source_id = ANY(w.visited))`)과 무효 종단을 제외한 `valid_decisions(source_id, target_id)`만 재처리 대상으로 선택한다.
     - 또한 기등록 단지가 타 단지로 유효 별칭(`v.target_id <> v.source_id`)되었고 `trades`에 아직 `t.complex_id = v.source_id`인 미보류(또는 승인된) 거래가 남아 있는 과거 월도 `UNION`에 포함해 창 밖의 월까지 자동으로 소속 이관이 재실행되게 한다.
       ```sql
       SELECT month FROM (
           WITH RECURSIVE decision_walk(source_id, target_id, terminal_self, visited) AS (
               SELECT d.source_id, d.target_id, (d.source_id = d.target_id), ARRAY[d.source_id]
               FROM refresh_identity_decisions d
               WHERE d.district = %s
               UNION ALL
               SELECT w.source_id, d.target_id, (d.source_id = d.target_id), w.visited || d.source_id
               FROM decision_walk w
               JOIN refresh_identity_decisions d
                 ON d.district = %s AND d.source_id = w.target_id
               WHERE NOT w.terminal_self AND NOT (d.source_id = ANY(w.visited))
           ),
           valid_decisions AS (
               SELECT w.source_id, w.target_id
               FROM decision_walk w
               LEFT JOIN refresh_identity_decisions next_d
                 ON next_d.district = %s AND next_d.source_id = w.target_id
               WHERE w.terminal_self
                  OR (next_d.source_id IS NULL AND EXISTS (
                      SELECT 1 FROM complexes c
                      WHERE c.complex_id = w.target_id AND split_part(c.complex_id, ' ', 2) = %s
                  ))
           )
           SELECT DISTINCT r.month
           FROM refresh_missing_trades r JOIN trades t USING (trade_id)
           WHERE r.district = %s AND r.approved
             AND NOT EXISTS (
                 SELECT 1 FROM refresh_identity_pending p
                 WHERE p.district = r.district AND p.month = r.month
                   AND p.status IN ('pending', 'invalid_decision')
                   AND (t.complex_id = p.source_id OR t.complex_id = ANY(p.candidates))
             )
           UNION
           SELECT DISTINCT p.month
           FROM refresh_identity_pending p
           JOIN valid_decisions v ON v.source_id = p.source_id
           WHERE p.district = %s AND p.status IN ('pending', 'invalid_decision')
           UNION
           SELECT DISTINCT date_trunc('month', t.contract_date)::date AS month
           FROM trades t
           JOIN valid_decisions v ON v.source_id = t.complex_id
           WHERE v.target_id <> v.source_id
             AND NOT EXISTS (
                 SELECT 1 FROM refresh_missing_trades m
                 WHERE m.trade_id = t.trade_id AND NOT m.approved
             )
       ) months
       WHERE %s::date IS NULL OR NOT EXISTS (
           SELECT 1 FROM refresh_approval_failures f
           WHERE f.district = %s AND f.month = months.month AND f.next_retry_on > %s::date
       )
       ```

#### A-2. #1 [높음] 기등록 단지 별칭 변경(`A → B`) 시 기존 거래 소속 변경 및 불확실 시 공개 보류 (`backend/refresh.py`)

- **근본 원인**: `wanted`에서는 거래가 `B`로 리매핑되는데 DB `existing`에는 `A` 거래가 그대로 남아, `A` 거래는 미승인 누락(`pending`)으로 활성 유지되면서 `B`에는 새 거래가 곧바로 `INSERT`되어 API 1건이 활성 유효 2건으로 복제된다.
- **해결 설계 (`reconcile()` 내 단일 트랜잭션 처리)**:
  1. **확실한 1:1 대응 건의 즉시 소속 변경 (`UPDATE trades SET complex_id`)**:
     - `refresh_day is not None`일 때 `prior_missing`과 `approved`를 먼저 조회한 직후, `effective_aliases`(`src -> target`, `src != target`)에 속하고 `src not in held_candidates`인 기존 활성 거래들을 대상 키 `target_key = (target_cid, *key[1:])`별로 그룹핑한다(운영자가 이미 삭제 승인한 `tid in approved`는 제외).
     - 각 `target_key`에 대해 대상 단지의 순수 신규 필요 수량 `needed = max(0, wanted[target_key] - counts[target_key])`를 계산한다.
     - **`0 < len(cand_list) <= needed`이면 일대일 대응이 확실**하므로(참고: `needed > 0`이면 `wanted[target_key] >= 1`이므로 앞선 208~219행에서 `(target_cid, area_group)`이 이미 `area_groups`에 보장되어 외래키 제약이 항상 충족됨):
       - 같은 트랜잭션 안에서 기존 행들의 소속을 직접 변경한다:
         ```python
         cur.execute(
             "UPDATE trades SET complex_id=%s WHERE trade_id = ANY(%s)",
             (target_cid, moved_tids),
         )
         ```
       - 메모리 상의 `existing`과 `counts`도 즉시 갱신한다(`existing[src_key]`에서 `tid` 제거, `existing[target_key]`에 `tid` 추가, `counts[src_key] -= 1`, `counts[target_key] += 1`).
       - 이렇게 하면 `A`의 원거래가 `B`로 이관되어 `refresh_missing_trades`에 남지 않고, `additions = wanted - counts`에서도 자동 차감되어 `B`에 중복 `INSERT`가 일어나지 않는다(활성 거래 정확히 1건 유지).
     - **별칭 변경과 명시적 취소가 동시에 발생한 경우**:
       - `B` 자신의 유효 `absent`를 취소 처리하고도 남는 순증 취소분 `extra_cancel = max(0, wanted[(B, *attrs, True)] - counts[(B, *attrs, True)] - len(b_absent))`이 있을 때, `B`로 별칭된 원본 단지들의 미승인 유효 `absent` 합계가 `0 < len(aliased_absent) <= extra_cancel`이면 해당 원거래들도 명시적 취소(`cancelled_removed`)로 즉시 이력 이동한다.
     - **예측 입력 재게시 연동**:
       - 소속 변경(`reassigned_count > 0`)이 일어났고 해당 월이 예측 입력 기간(`anchor - 19 <= month <= anchor - 2`) 안에 있으면 `cur.execute("INSERT INTO refresh_publish_pending VALUES (%s,%s,0,0) ON CONFLICT (district,day) DO NOTHING", (district, refresh_day))`를 호출하고 `recheck_history()`에서도 이를 감지해 `needs_republish = True`가 반환되게 한다.
  2. **일대일 대응이 불확실한 건의 두 번째 유효 거래 공개 보류 (`pair_revisions` 확장)**:
     - 여러 원본 단지 거래 중 일부만 남았거나(`len(cand_list) > needed`, 예: `A1 → B` 1건 + `A2 → B` 1건인데 API에는 1건뿐) 별칭 변경과 함께 층·가격·면적이 정정되어 정확 일치 이관이 불가능한 경우, 기존 거래들은 `pending_rows`에 남는다.
     - `pair_revisions(pending_rows, additions, aliases=effective_aliases)`에서 각 보류 행 `(tid, old_key)`의 그룹 키를 `effective_cid = aliases.get(old_key[0], old_key[0])`로 사용한다.
     - 그러면 `A` 소속 보류 거래(`effective_cid == B`)와 `additions`의 `B` 소속 신규 유효 거래가 1:1로 짝지어져 **`additions`에서 제거(공개 보류)되고 `refresh_revision_pending`에 저장**된다. 따라서 어떤 경우에도 동일 거래가 `A`와 `B` 양쪽에 동시에 유효 거래로 공개되지 않는다.

---

### 묶음 B: 워커 선점 펜싱·하트비트·DB 장애 시 실행 정책·범위 키·레거시 이관 (#3, #4, #7, #8, #9)

#### B-1. #3 [중간·조건부] 펜싱 토큰(`claim_token`) 및 실행 중 선점 기한 연장 하트비트 (`backend/refresh.py`)

- **근본 원인**: `finish()`가 호출자의 선점 소유권을 확인하지 않아, 선점 기한이 만료된 뒤 뒤늦게 끝난 1번 워커가 2번 워커의 실행 중 선점(`running`)을 `deferred`로 덮어써 3번 워커까지 진입시킨다. 또한 2시간을 초과할 수 있는 장시간 작업 중 기한 연장 수단이 없다.
- **해결 설계**:
  1. **고유 선점 토큰(`claim_token`) 발급 및 검증**:
     - `import uuid` 및 `from threading import Event, Lock, Thread`를 사용한다.
     - `MemoryAttemptStore._rows[(worker, slot_start)]`를 `(attempts, status, next_attempt_at, lease_until, claim_token)` 5-튜플로 관리한다(`sync()`는 `claim_token=None` 기본 인자로 하위 호환 유지).
     - `claim_attempt`가 선점에 성공할 때 `token = uuid.uuid4().hex`를 생성해 저장하고 `("claimed", (new_attempts, token))`을 반환한다.
     - **`MemoryAttemptStore.finish(..., claim_token=None) -> bool`**:
       현재 행이 존재하고 `cur_token is not None and cur_token != claim_token`이면 **만료된 이전 선점자의 호출이므로 상태를 변경하지 않고 `False`를 반환**한다. 일치할 때만 `(recorded, status, next_attempt_at, None, None)`으로 갱신하고 `True`를 반환한다.
     - **`DbAttemptStore.finish(..., claim_token=None) -> bool`**:
       멀티 프로세스 환경을 보장하기 위해 DB 쿼리의 `WHERE` 절에서 `claim_token` 일치를 직접 강제한다(단, `claim` 시점 DB 장애 후 `finish` 시점 복구된 초기 행은 `claim_token IS NULL AND attempts < EXCLUDED.attempts` 조건으로 허용).
       ```sql
       INSERT INTO refresh_worker_attempts(
           worker, slot_start, attempts, status, next_attempt_at, lease_until, claim_token
       )
       VALUES (%s, %s, %s, %s, %s, NULL, NULL)
       ON CONFLICT (worker, slot_start) DO UPDATE
       SET attempts = GREATEST(refresh_worker_attempts.attempts, EXCLUDED.attempts),
           status = EXCLUDED.status,
           next_attempt_at = EXCLUDED.next_attempt_at,
           lease_until = NULL,
           claim_token = NULL
       WHERE refresh_worker_attempts.claim_token = %s
          OR (refresh_worker_attempts.claim_token IS NULL
              AND refresh_worker_attempts.attempts < EXCLUDED.attempts
              AND refresh_worker_attempts.status NOT IN ('done', 'exhausted'))
       RETURNING attempts
       ```
       - DB에서 `fetchone() is None`이면(다른 워커가 이미 새 `claim_token`으로 선점했거나 이미 종료됨) 로컬 폴백도 갱신하지 않고 `False`를 반환해 2번 워커의 선점을 완벽히 보호한다.
  2. **실행 중 선점 기한 연장 (`renew_lease` + 데몬 하트비트 스레드)**:
     - `MemoryAttemptStore.renew_lease(worker, slot_start, now, *, claim_token, lease_seconds=7200) -> bool`:
       현재 행이 `status == "running"`이고 `cur_token == claim_token`일 때만 `lease_until = now + timedelta(seconds=lease_seconds)`로 갱신하고 `True` 반환.
     - `DbAttemptStore.renew_lease(...) -> bool`:
       ```sql
       UPDATE refresh_worker_attempts
       SET lease_until = %s
       WHERE worker = %s AND slot_start = %s
         AND status = 'running' AND claim_token = %s
       ```
       `rowcount == 1`이면 로컬 폴백도 갱신하고 `True` 반환(DB 일시 오류 시에는 로컬 폴백만 연장하고 예외를 삼켜 진행 중인 작업을 죽이지 않음).
     - `run_slot(..., heartbeat_interval=None)`:
       - `hb_interval = heartbeat_interval if heartbeat_interval is not None else min(max(1.0, lease_seconds / 3.0), 600.0)`
       - 선점 직후 `stop_hb = Event()`와 데몬 스레드를 띄워 `while not stop_hb.wait(hb_interval): store.renew_lease(...)`를 수행하고, `job()` 종료 직후(및 `finally` 최상단) `stop_hb.set(); hb_thread.join(timeout=1.0)`으로 먼저 정지시킨 뒤 `store.finish(..., claim_token=claim_token)`을 호출한다.

#### B-2. #4 [중간·조건부] 공유 선점 불가(DB 장애) 동안의 Fail-Closed 유예 정책 (`backend/refresh.py`)

- **근본 원인**: `DbAttemptStore.claim_attempt`가 PostgreSQL 접근 실패 시 각 워커의 독립 메모리(`self._fallback`)에서 `("claimed", ...)`를 발급해, 두 워커가 동시에 작업을 시작한다.
- **해결 설계**:
  - `DbAttemptStore.claim_attempt(worker, slot_start, now, *, max_attempts, retry_delay=600, lease_seconds=7200)`에서 DB 접근 예외가 발생하면 **절대 `("claimed", ...)`를 반환하지 않는다.**
  - 대신 로컬 폴백(`self._fallback`)을 통해 프로세스 내 재시도 간격과 횟수 상한만 관리하며 항상 `("skip", wait_seconds)`를 반환한다:
    1. `mem = self._fallback.peek(worker, slot_start, now)` 확인:
       - `mem`이 `("done", "exhausted")`이면 `("skip", remaining)` 반환.
       - `mem`이 `"deferred"`이고 `next_attempt_at > now`이면 `("skip", min(remaining, max(1, (next_attempt_at - now).total_seconds())))` 반환.
    2. 새 실패 시도로 간주해 `att = (mem[0] if mem else 0) + 1`로 계산:
       - `att < max_attempts and (next_slot - now).total_seconds() > retry_delay`이면 로컬 폴백에 `(att, "deferred", now + timedelta(seconds=retry_delay), None, None)`을 기록하고 `("skip", retry_delay)` 반환.
       - 그렇지 않으면 로컬 폴백에 `(att, "exhausted", None, None, None)`을 기록하고 `("skip", remaining)` 반환.
  - 이로써 DB 장애 중에는 독립된 여러 워커 중 **어느 워커도 공유 선점 없이 작업을 시작하지 않으며**, 이후 DB가 복구되면 로컬에 기록된 대기 시각과 시도 횟수가 기존 폴백 병합 로직을 통해 DB에 안전하게 반영된다.

#### B-3. #7 & #8 [경미·업그레이드 시] 구버전 체크포인트 및 구버전 `running` 행 런타임 이관 (`backend/refresh.py`)

- **#7 런타임 이관 (`refresh()` 1단계 트랜잭션 내)**:
  - `ensure_schema()`가 모킹되거나 업그레이드 직후 실행되는 경우까지 보장하기 위해, `refresh()` 1단계에서 `lock_id` 획득 직후 체크포인트 조회 전에 구형 미이관 체크포인트(`slot_start IS NULL`)를 1회 이관한다.
    ```python
    legacy_cps = db.execute("""
        UPDATE daily_trade_checkpoints c
        SET slot_start = c.created_at
        WHERE c.district = %s AND c.slot_start IS NULL
        RETURNING c.day, c.added, c.removed, c.created_at
    """, (district,)).fetchall()
    for cp_day, cp_added, cp_removed, cp_created in legacy_cps:
        if not (cp_added or cp_removed):
            continue
        already_published = db.execute("""
            SELECT 1 FROM district_refresh_runs
            WHERE district=%s AND day=%s AND finished_at >= %s
        """, (district, cp_day, cp_created)).fetchone()
        if not already_published:
            db.execute("""
                INSERT INTO refresh_publish_pending VALUES (%s,%s,%s,%s)
                ON CONFLICT (district,day) DO UPDATE
                SET added=refresh_publish_pending.added + EXCLUDED.added,
                    removed=refresh_publish_pending.removed + EXCLUDED.removed
            """, (district, cp_day, cp_added, cp_removed))
    ```
  - `slot_start`가 즉시 `c.created_at`(`NOT NULL`)으로 바뀌므로 이후 재호출 시 절대 중복 이관되지 않는다.

- **#8 런타임 정규화 (`MemoryAttemptStore.claim_attempt`, `DbAttemptStore.claim_attempt`)**:
  - 행을 읽은 직후 `if status == "running" and next_attempt_at is not None:`이면 구버전이 남긴 재시도 대기 행이므로 즉시 `status = "deferred"`, `lease_until = None`, `claim_token = None`으로 정규화(DB 행도 `UPDATE`)한 뒤 후속 대기 시각 검사를 수행한다.

#### B-4. #9 [중간·조건부] 단일 구 상시 워커의 자동 조회와 검증 파일 적용 키 분리 (`backend/refresh.py:worker_names`)

- **해결 설계**:
  ```python
  def worker_names(district=None, metadata_dir=None):
      """Build scoped worker keys so partial district or auto-only runs never block fuller runs."""
      daily_key = f"daily:{district}" if district else "daily"
      base_meta = f"metadata:{district}" if district else "metadata"
      metadata_key = base_meta if metadata_dir else f"{base_meta}:auto-only"
      return daily_key, metadata_key
  ```
  - `--district 11215` 단독 실행은 `metadata:11215:auto-only`를 기록하므로, 같은 회차에 `--district 11215 --metadata-dir /metadata`로 실행하면 `metadata:11215` 키로 정상 진입해 검증 메타데이터 파일을 읽고 반영한다.

---

### 묶음 C: K-apt 검증 연결 저장 직전 행 잠금·재확인 및 완료 배치 보류 오염 차단 (#5, #6)

#### C-1. #5 [중간·조건부] K-apt 검증 연결 저장 직전 행 잠금(`FOR UPDATE`) 및 4필드 동시 검증 (`backend/automatic_metadata.py:604-675`)

- **근본 원인**:
  1. `update_complex()`가 0행을 반환한 뒤 다른 작업이 같은 이름을 적용했는지 확인하는 `SELECT`에 `FOR UPDATE`가 없어, 재확인 직후 `built`가 `2000 → 2015`로 바뀌어도 구 기준 `kapt_verified_links`가 저장된다.
  2. 처음부터 `old_name == name`이었던 경로의 `SELECT ... FOR UPDATE`에 `AND name=%s`가 없어, 저장 직전 이름이 바뀐 경우를 놓친다.
- **해결 설계**:
  - `for cid, address, old_name, code, name in kapt_matches(existing, source):` 내부에서 안전성(`protected`, `safe`) 통과 후 **단지별 SAVEPOINT(`with db.transaction():`)** 안에서 일관되게 처리한다.
    1. 먼저 대상 단지 행을 `FOR UPDATE`로 잠그며 현재 이름을 읽는다.
       ```python
       locked = db.execute("""
           SELECT name FROM complexes
           WHERE complex_id=%s AND address=%s AND built=%s
           FOR UPDATE
       """, (cid, address, expected_built)).fetchone()
       ```
       행이 없으면 충돌(`APPLY_CONFLICT`)로 처리한다.
    2. `cur_name = locked[0]`:
       - `cur_name == name`이면 `updated_name = False`로 둔다.
       - `cur_name == old_name` (`old_name != name`)이면 `updated_name = update_complex(db, cid, address, changes, expected_name=old_name, expected_built=expected_built)`를 실행한다.
       - 그 외(`cur_name`이 `old_name`도 `name`도 아님)이면 충돌로 처리한다.
    3. **`kapt_verified_links`를 저장하기 바로 직전에 같은 행을 `FOR UPDATE`로 잠근 채 `complex_id`·`address`·`name`·`built` 4가지가 모두 일치하는지 최종 재확인**한다(가짜 DB 훅에서 중간 시점에 상태를 변조하는 시나리오까지 완벽히 차단하며, 불일치 시 SAVEPOINT 롤백으로 앞선 변경도 함께 되돌린다).
       ```python
       verified_lock = db.execute("""
           SELECT 1 FROM complexes
           WHERE complex_id=%s AND address=%s AND name=%s AND built=%s
           FOR UPDATE
       """, (cid, address, name, expected_built)).fetchone()
       if not verified_lock:
           raise _KaptApplyConflict()
       ```
    4. 최종 재확인을 통과한 경우에만 같은 SAVEPOINT 안에서 `kapt_verified_links`와 (`updated_name`인 경우) `complex_metadata_evidence`를 저장한다. 충돌 시 SAVEPOINT 바깥에서 `concurrent_deferred += 1` 및 `defer_kapt_detail(db, batch, district, code, "APPLY_CONFLICT")`를 기록한다.

#### C-2. #6 [중간·조건부] 완료된 같은 달 K-apt 배치에 지연 실행이 `pending`을 남기지 않도록 차단 (`backend/automatic_metadata.py:278-304, 328, 460, 509, 573`)

- **근본 원인**: 같은 구·같은 달 두 실행이 겹쳐 선행 실행이 `automatic:kapt`(`completed`)를 커밋한 뒤, 후행 실행의 상세 조회가 실패하면 `autocommit=True`인 `cache_db`에 `pending` 행을 기록하고 573행 `if not claimed:`에서 정리 없이 종료해 `completed` 배치와 `pending` 행이 공존한다.
- **해결 설계 (3단계 차단·정리)**:
  1. **`cache_db` 쓰기 가드 (`defer_kapt_detail`, `EMPTY_DETAIL` 기록, `kapt_metadata_cache` 저장)**:
     이미 해당 `batch`가 `'automatic:kapt'`로 완료되었거나 더 최신 월(`batch > 현재`) 배치가 존재하면 아예 `INSERT`하지 않도록 `SELECT ... WHERE NOT EXISTS (...)`로 감싼다.
     ```python
     def defer_kapt_detail(db, batch, district, code, reason):
         db.execute("""
             INSERT INTO kapt_metadata_pending
                 (batch, district, kapt_code, reason, status, attempts, last_attempt_at, next_retry_at)
             SELECT %s, %s, %s, %s, 'pending', 1, NOW(), NOW() + INTERVAL '30 minutes'
             WHERE NOT EXISTS (
                 SELECT 1 FROM complex_metadata_runs r
                 WHERE (r.batch = %s AND r.checksum = 'automatic:kapt')
                    OR (r.batch LIKE %s AND r.batch > %s)
             )
             ON CONFLICT (batch, kapt_code) DO UPDATE SET
                 reason = EXCLUDED.reason,
                 status = 'pending',
                 attempts = kapt_metadata_pending.attempts + 1,
                 last_attempt_at = NOW(),
                 next_retry_at = NOW() + INTERVAL '30 minutes'
         """, (batch, district, code, reason, batch, f"kapt-%-{district}", batch))
     ```
     (`EMPTY_DETAIL` `INSERT`와 `kapt_metadata_cache` `INSERT`에도 동일한 `WHERE NOT EXISTS` 가드를 적용한다.)
  2. **`if not claimed:` 분기(573행) 잔여분 즉시 정리**:
     구별 K-apt advisory lock 안에서 다른 실행이 이미 `'automatic:kapt'` 완료를 선점했음을 확인한 경우, 후행 실행이 완료 직전에 남겼을 수 있는 잔여 `'pending'` 행과 캐시를 정리한 뒤 반환한다.
     ```python
     if not claimed:
         db.execute("""
             UPDATE kapt_metadata_pending
             SET status = 'resolved', next_retry_at = NULL
             WHERE batch = %s AND status = 'pending'
         """, (batch,))
         db.execute("DELETE FROM kapt_metadata_cache WHERE batch = %s", (batch,))
         return "completed"
     ```
  3. **조기 완료 반환 분기(328행) 자가 치유**:
     `if run_row and run_row[0] == "automatic:kapt":`에서도 동일하게 해당 `batch`의 잔여 `status = 'pending'` 행을 `'resolved'`로 정리하고 캐시를 삭제한 뒤 `"completed"`를 반환한다.

---

## 4. 단계별 구현 체크리스트 (구현 모델 실행용)

- [x] **[Neon] 1단계 — 스키마 및 구버전 이관 SQL 반영 (`backend/db/metadata_refresh.sql`)**
  - `refresh_worker_attempts`에 `claim_token text` 추가(`CREATE TABLE` 및 `ALTER TABLE IF EXISTS ... ADD COLUMN IF NOT EXISTS`)
  - 구형 `status = 'running' AND next_attempt_at IS NOT NULL` 행 `'deferred'` 이관 SQL 추가(#8)
  - 구형 `slot_start IS NULL` 미게시 체크포인트 `refresh_publish_pending` 일회성 이관 SQL 추가(#7)
- [x] **[Neon] 2단계 — 단지 식별 체인 및 기존 거래 소속 변경·보류 구현 (`backend/refresh.py`)**
  - `resolve_decisions()` 구현 및 `reconcile()`·`actionable_months()`에 다단계 체인·중간 무효·순환 감지 적용(#2)
  - `reconcile()`에서 확실한 1:1 별칭 거래는 `UPDATE trades SET complex_id=%s WHERE trade_id = ANY(%s)`로 한 트랜잭션 내 소속 변경하고, 불확실·정정 동반 건은 `pair_revisions(..., aliases=effective_aliases)`로 두 번째 유효 거래 공개 보류(#1)
  - `refresh()` 1단계에 구형 `slot_start IS NULL` 미게시 체크포인트 런타임 1회 이관 추가(#7)
- [x] **[Neon] 3단계 — 워커 펜싱·하트비트·DB 장애 유예·키 분리 구현 (`backend/refresh.py`)**
  - `MemoryAttemptStore`·`DbAttemptStore`에 `claim_token` 발급·검증 및 `renew_lease()` 구현, `run_slot()`에 데몬 하트비트 스레드 연결(#3)
  - `DbAttemptStore.claim_attempt`에서 DB 접근 실패 시 `("claimed", ...)` 대신 로컬 재시도 유예 `("skip", ...)` 반환(#4)
  - `claim_attempt`에서 `status == 'running' and next_attempt_at is not None` 런타임 `'deferred'` 정규화(#8)
  - `worker_names()`에서 단일 구 실행도 `metadata:<구>:auto-only` vs `metadata:<구>`로 분리(#9)
- [x] **[Neon] 4단계 — K-apt 잠금·재확인 및 완료 배치 보류 오염 차단 구현 (`backend/automatic_metadata.py`)**
  - 단지별 SAVEPOINT + `kapt_verified_links` 저장 직전 `SELECT 1 ... WHERE complex_id=%s AND address=%s AND name=%s AND built=%s FOR UPDATE` 최종 검증 적용(#5)
  - `defer_kapt_detail`·`EMPTY_DETAIL`·`kapt_metadata_cache`에 완료 배치 `WHERE NOT EXISTS` 가드 추가 및 `not claimed`·조기 완료 분기 잔여 `'pending'` 정리(#6)
- [x] **[Neon] 5단계 — 단위·회귀 테스트 보강 및 전체 검증 (`backend/test_refresh_pipeline.py`)**
  - `FakeReconcileCursor`·`FakeKaptDB`·기존 테스트 목(mock)을 새 SQL 파라미터 및 Fail-Closed 정책에 맞게 동기화
  - #1~#9 전체 재현 회귀 테스트(확실한 소속 변경 + 불확실 시 공개 보류, 다단계·무효·순환 결정 체인, 만료 선점자 `finish` 차단 및 하트비트 기한 연장, DB 장애 시 독립 두 워커 중복 실행 차단, K-apt 재확인 직후 준공연도 변경 및 동일 이름 경로 이름 변경 시 보류, 동월 선행 완료 후 후행 실패 시 `pending` 미잔류, 구버전 미게시 체크포인트 승계, 구버전 `running` 재시도 시각 준수, 단일 구 `auto-only` 후 `--metadata-dir` 실행) 추가 후 전체 테스트 통과 확인

---

## 5. 엣지 케이스 점검 및 검증 명령어

### 5.1 주의해야 할 엣지 케이스
- **`FakeKaptDB` 목(mock) 호환성**: 기존 K-apt 테스트들의 `FakeKaptDB`는 매칭되지 않는 `SELECT`에 빈 결과를 반환하므로, 새로 추가된 `SELECT name FROM complexes ... FOR UPDATE` 및 `SELECT 1 FROM complexes WHERE complex_id=%s AND address=%s AND name=%s AND built=%s FOR UPDATE` 쿼리와 `with db.transaction():` 컨텍스트 매니저를 기존 테스트의 `FakeKaptDB`에도 반드시 지원해야 한다.
- **`defer_kapt_detail` 파라미터 개수 변경**: `WHERE NOT EXISTS` 가드가 추가되면서 파라미터 수가 4개에서 7개(`(batch, district, code, reason, batch, f"kapt-%-{district}", batch)`)로 늘어나므로, `FakeKaptDB`에서 `INSERT INTO kapt_metadata_pending`을 가로챌 때 인덱스 및 완료 배치 여부(`state["runs"].get(batch) == "automatic:kapt"`)를 정확히 반영할 것.
- **하트비트 스레드 종료 보장**: `run_slot()`에서 예외나 `BaseException`이 발생해도 `stop_hb.set()`과 `hb_thread.join(timeout=1.0)`이 반드시 `store.finish()` 호출 **전**에 실행되도록 `try ... finally` 구조를 유지할 것.

### 5.2 검증 명령어
- **백엔드 전체 테스트 스위트 실행**:
  ```powershell
  Push-Location "C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit\backend"
  python -B -m unittest discover -s . -p "test_*.py" -v
  Pop-Location
  ```
  *(로컬 실행기에 `pandas`/`psycopg`가 없는 경우 `test_refresh_pipeline.py`와 `test_public_json.py`, `test_seoul_reference.py`를 인메모리 호환 스텁 또는 해당 가상환경/컨테이너 Python으로 실행해 실패·에러 0건을 확인한다.)*
- **프런트엔드 테스트**:
  ```powershell
  Push-Location "C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit\frontend"
  node --test
  Pop-Location
  ```
