# 갱신 파이프라인 3차 검수 수정 계획

작성일: 2026-11-25
대상: 3차 검수에서 발견된 #1(치명), #2·#3(조건부), 참고사항 3건
원칙: 기존 안전장치(빈 API 응답으로 거래 삭제 금지, 잘못된 단지 ID로 별칭 금지)는 **약화하지 않는다.** 실패를 "막지 않고 격리"하는 방향으로만 고친다.

---

## 작업 순서 요약

| 순서 | 항목 | 파일 | 규모 | 배포 전 필수 |
|---|---|---|---|---|
| 1 | #1 K-apt LIKE 패턴 수정 | `backend/automatic_metadata.py` | 1줄 | ✅ |
| 2 | #1 재발 방지 테스트 (SQL 자리표시 검사) | `backend/test_refresh_pipeline.py` | 소 | ✅ |
| 3 | #2-A 잘못된 단지 동일성 결정은 "미결정"으로 취급 | `backend/refresh.py` | 소 | ✅ |
| 4 | #2-B 승인 월 재처리를 SAVEPOINT로 격리 + 실패 기록 | `backend/refresh.py`, `backend/db/metadata_refresh.sql` | 중 | ✅ |
| 5 | #3 과거 월 재확인: 하루 1회 제한·실패 백오프 적용 | `backend/refresh.py` | 소 | ✅ |
| 6 | 실제 PostgreSQL 통합 테스트 1종 | `backend/test_refresh_pipeline.py` (또는 신규 파일) | 중 | 권장 |
| 7 | README 재시도 설명 정정 | `README.md` | 1줄 | 권장 |
| 8 | 미사용 R2 게시 경로 정리 | 선택 스냅샷 게시 스크립트 | — | 제거 완료 |

---

## 1. #1 [치명] K-apt 캐시 정리 쿼리 (`automatic_metadata.py:593`)

### 원인
```sql
WHERE batch LIKE ('kapt-%-' || %s) AND batch < %s
```
psycopg3는 SQL 문자열의 `%`를 모두 자리표시로 해석하므로 `%-`에서 `ProgrammingError`가 난다. 이 쿼리는 단지명 반영·`kapt_verified_links`·근거·`complex_metadata_runs` 완료 기록과 **같은 트랜잭션**(508행 `with psycopg.connect(...) as db:`)에 있어 전부 롤백된다.

### 수정
LIKE 패턴을 SQL 안에서 만들지 않고 **파라미터로 통째로 넘긴다.** (`%%` 이스케이프보다 실수 여지가 적음)

```python
db.execute("""
    DELETE FROM kapt_metadata_cache
    WHERE batch LIKE %s AND batch < %s
""", (f"kapt-%-{district}", batch))
```

- `batch` 형식은 `kapt-YYYY-MM-<district>`(295행) → 같은 구 안에서 `batch < %s` 문자열 비교는 월 순서와 같다(월이 고정 폭). 기존 의미 그대로 유지.
- 구 코드는 숫자(`11530` 등)라 LIKE의 `_`·`%` 와일드카드와 충돌하지 않는다. 그래도 안전하게 하려면 `district`가 숫자인지 `assert district.isdigit()` 한 줄 추가.

### 배포 후 첫 실행에서 일어날 일 (확인 포인트)
- 그동안 매달 롤백되던 작업이 처음으로 커밋된다: 단지명 변경, `kapt_verified_links`, `complex_metadata_evidence`, `complex_metadata_runs` 기록.
- 쌓여 있던 지난달 이전 `kapt_metadata_cache` 행이 한 번에 삭제된다(정상 동작).
- 로그에 `K-apt <구> <월>: status=completed ... applied=N` 이 찍히고, "Metadata pending" 재시도 루프가 멈춰야 한다.
- 적용 전에 `SELECT batch, count(*) FROM kapt_metadata_cache GROUP BY 1 ORDER BY 1;` 로 누적량을 기록해 두고, 적용 후 줄었는지 비교.

### 부수 정리 (같은 커밋에서)
- 517–518행 `if not claimed: return` 은 `None`을 반환한다. `refresh_kapt()`가 `"partial"`만 검사하므로 지금은 문제가 없지만, 의도를 명확히 하기 위해 `return "completed"`로 바꾼다(다른 실행이 이미 완료 기록을 선점한 경우).

---

## 2. #1 재발 방지: 가짜 DB에서도 SQL 자리표시 검사

테스트가 못 잡은 이유는 가짜 cursor가 SQL 문자열만 비교했기 때문. 실제 DB 없이도 잡을 수 있게 **가짜 `execute`/`executemany`에 자리표시 검사기**를 넣는다.

```python
import re
_BAD_PCT = re.compile(r"%(?!s|b|t|%|\()")   # %s %b %t %% %(name)s 외의 % 는 오류

def check_placeholders(sql, params):
    if _BAD_PCT.search(sql):
        raise AssertionError(f"psycopg3가 해석할 수 없는 % 사용: {sql!r}")
    if params is not None and not isinstance(params, dict):
        if sql.count("%s") + sql.count("%b") + sql.count("%t") != len(params):
            raise AssertionError("자리표시 수와 파라미터 수 불일치")
```

- `FakeReconcileCursor.execute/executemany`, K-apt 테스트(287·295행 근처)의 가짜 DB `execute`에 모두 호출 추가.
- 추가로 **정적 검사 테스트 1개**: `automatic_metadata.py`, `refresh.py`, `refresh_metadata.py`, `features.py`, `fetch_macro.py`를 `ast`로 읽어 `.execute(...)`/`.executemany(...)` 첫 인자가 문자열 리터럴이면 위 정규식으로 검사. (fetch_macro.py 241–242행의 `'%04d-%02d' % ...` 는 execute 인자가 아니므로 대상 아님)
- 회귀 테스트: 수정 전 593행 SQL을 넣으면 실패하고, 수정 후 SQL은 통과하는지 확인.

---

## 3. #2-A 잘못된 단지 동일성 결정 (`refresh.py:136–143`)

### 현재
결정 테이블의 `target_id`가 `known_ids`에 없으면 `ValueError("Invalid reviewed complex ID for district")` → 구 전체 롤백.

### 수정
잘못된 결정은 **결정이 없는 것으로 취급**하고 경고만 남긴다. 그러면 해당 단지는 기존 로직대로 `held`(보류)로 빠지거나 정상 매칭되므로, 잘못된 ID로 별칭을 거는 위험은 여전히 없다.

```python
if cid in decisions:
    target = decisions[cid]
    if target == cid:
        continue
    if target in known_ids:
        aliases[cid] = target
        continue
    invalid_decisions.append((cid, target))   # 아래 일반 매칭/보류 로직으로 진행
```

- 루프 뒤에 `invalid_decisions`가 있으면 로그: `"{district} {month}: ignored invalid identity decision {cid}->{target}"`.
- 운영자가 볼 수 있도록 `refresh_identity_pending`의 해당 행을 `status='invalid_decision'`으로 표시(새 컬럼 불필요, 상태값만 추가). 이 상태는 `actionable_months()`의 `status='pending'` 조건에 걸리지 않으므로 **매일 재처리 대상에서 빠진다** → 무한 재시도 방지.
- 운영자가 결정을 고치면 다음 갱신에서 그 월의 보류 행이 다시 `pending`이 되도록, 결정 테이블 수정 시 `UPDATE refresh_identity_pending SET status='pending' WHERE status='invalid_decision' AND source_id=...` 를 하는 절차를 README 운영 절차에 추가.

---

## 4. #2-B 승인 월 재처리 격리 (`refresh.py:343–386`)

### 현재
승인 월(`pending_approvals`)이 일일 갱신과 같은 트랜잭션에서 처리되어, 한 달이 실패하면(예: `"Empty API month would remove existing trades"`) 최근 4개월 갱신과 모델 입력 갱신까지 매일 멈춘다.

### 설계
- **최근 창(window) 월은 지금처럼 필수**: `start..anchor` 범위 실패는 원래부터 구 실패가 맞다(원천 데이터 문제).
- **창 밖의 승인 월만** SAVEPOINT로 하나씩 격리한다. psycopg3에서 연결 트랜잭션 안의 `with db.transaction():` 은 SAVEPOINT가 된다.
- 실패한 승인 월은 새 테이블에 기록하고 **백오프 기간 동안 건너뛴다.**

#### 새 테이블 (`backend/db/metadata_refresh.sql`)
```sql
CREATE TABLE IF NOT EXISTS refresh_approval_failures (
    district text NOT NULL,
    month date NOT NULL,
    attempts integer NOT NULL DEFAULT 1,
    last_error text NOT NULL,
    last_attempt_on date NOT NULL,
    next_retry_on date NOT NULL,
    PRIMARY KEY (district, month)
);
```

#### 헬퍼 (refresh.py)
```python
APPROVAL_BACKOFF_DAYS = (1, 3, 7, 14)   # 이후 14일 고정

def actionable_months(db, district, today=None):
    # 기존 UNION 쿼리 + today가 주어지면
    #   LEFT JOIN refresh_approval_failures f ... WHERE f.next_retry_on IS NULL OR f.next_retry_on <= today
    ...

def replay_approved_month(db, month, district, today):
    """승인 월 1개를 SAVEPOINT 안에서 재처리. 성공 시 (a, r), 실패 시 None."""
    try:
        with db.transaction():
            complexes, rows = fetch_month(month.strftime("%Y%m"), district)
            a, r = reconcile(db, month, complexes, rows, district, refresh_day=today)
        db.execute("DELETE FROM refresh_approval_failures WHERE district=%s AND month=%s",
                   (district, month.start_time.date()))
        return a, r
    except Exception as exc:          # SAVEPOINT만 롤백됨, 바깥 트랜잭션은 유지
        record_approval_failure(db, district, month, today, type(exc).__name__)
        print(f"{district} approved {month}: deferred ({type(exc).__name__})", flush=True)
        return None
```
- `record_approval_failure`: `INSERT ... ON CONFLICT DO UPDATE SET attempts=attempts+1, last_error, last_attempt_on=today, next_retry_on=today + backoff[min(attempts, len-1)]`.
- `attempts >= 3` 이면 로그를 `APPROVAL BLOCKED ...` 로 바꿔 운영자 확인이 필요함을 표시.
- 예외 메시지 원문 대신 `type(exc).__name__`만 남기되, `ValueError`이고 알려진 안전 메시지(`"Empty API month would remove existing trades"`, `"existing trades differ from API"`)면 그 문구를 기록(automatic_metadata.py의 `safe_reasons` 방식과 동일).

#### `refresh()` 적용 위치
| 경로 | 행 | 변경 |
|---|---|---|
| 오늘 이미 실행 + 승인 재처리 | 348–352 | 루프를 `replay_approved_month`로 교체. `needs_publish`는 **성공한** 월 기준으로 계산 |
| 체크포인트 있음 + 승인 있음 | 369–374 | 동일하게 교체 |
| 첫 실행(창 동기화) | 380–385 | `window = set(pd.period_range(start, anchor))` 는 기존처럼 직접 `reconcile`(실패 시 구 실패). `set(pending_approvals) - window` 만 `replay_approved_month`로 |

- `pending_approvals = actionable_months(db, district, today)` 로 호출해 백오프 중인 월은 처음부터 제외.
- 결과: 승인 데이터가 잘못돼도 그 구의 최근 4개월 갱신, `fetch_macro`, `publish()`(모델 입력)는 정상 진행된다.

#### 주의
- SAVEPOINT 안에서 `fetch_month`(외부 API 호출)를 하면 트랜잭션·advisory lock을 잡은 채 네트워크를 기다린다. 이는 **현재 코드도 동일**하므로 이번 범위에서는 바꾸지 않는다. (후속 개선: 승인 월 API 응답을 트랜잭션 밖에서 먼저 받아 두기)

---

## 5. #3 과거 월 재확인 대기열 정지 (`refresh.py:436–440`)

### 현재
`pending_old`가 있으면 "오늘 이미 확인했는지" 검사를 건너뛰고 항상 그 달을 먼저 고른다. 그 달이 계속 실패하면 매일·재시도마다 같은 달만 시도하고 2006년부터 도는 일반 대기열은 멈춘다.

### 수정
```python
with psycopg.connect(connect_timeout=8) as db:
    db.execute("SELECT pg_advisory_xact_lock(%s)", (lock_id,))
    # 1) 하루 1회 예산을 모든 경로에 공통 적용
    if db.execute("SELECT 1 FROM historical_rechecks WHERE district=%s AND checked_on=%s",
                  (district, today)).fetchone():
        return
    # 2) 백오프가 끝난 승인 월만 우선
    pending_old = [m.start_time.date() for m in actionable_months(db, district, today)
                   if m.start_time.date() <= cutoff]
    if pending_old:
        target_date = pending_old[0]
        is_approval = True
    else:
        ... 기존 generate_series 대기열 ...
```
- 승인 월 처리 실패 시: 기존 `historical_rechecks` 실패 기록에 더해 `record_approval_failure()`도 호출 → 다음 날부터 백오프로 빠지고 **일반 대기열이 다시 진행된다.**
- 성공 시 `refresh_approval_failures` 행 삭제.
- 하루 1회 검사가 공통이 되므로 `daily_worker`의 10분 간격 재시도(최대 3회)에서도 같은 달을 반복하지 않는다.
- 4번(#2-B)과 같은 테이블·헬퍼를 공유하므로 **4번과 같은 커밋**으로 묶는다.

---

## 6. 실제 PostgreSQL 통합 테스트 (권장)

#1 같은 문제는 가짜 DB로는 근본적으로 한계가 있다. 최소 1종의 실제 DB 테스트를 둔다.

- 환경변수 `JIPFIT_TEST_DATABASE_URL`이 있을 때만 실행(`unittest.skipUnless`), 없으면 건너뜀 → 기존 테스트 실행 방식은 그대로.
- 로컬 실행: `compose.yaml`의 `postgres:18`을 임시 DB로 띄우고 `ensure_schema()` 실행.
- 시나리오:
  1. `refresh_kapt_district()`의 적용 트랜잭션(508행 이후)을 `kapt_listing`/`kapt_body`만 가짜로 바꿔 실행 → `complex_metadata_runs`에 `automatic:kapt` 행이 생기고, 지난달 `kapt_metadata_cache` 행이 삭제되는지 확인.
  2. 존재하지 않는 `target_id` 결정 + 빈 API 응답 승인 월을 넣고 `refresh()` 실행 → 최근 창 월은 커밋되고, `refresh_approval_failures`에 기록되며, 구가 실패 목록에 들어가지 않는지 확인.
  3. 2번 상태에서 `recheck_history()`를 같은 날 두 번 호출 → 두 번째는 아무 것도 하지 않고, 다음 날(백오프 중)에는 일반 대기열 월을 고르는지 확인.

---

## 7. 참고사항 처리

| 항목 | 조치 |
|---|---|
| README 재시도 설명 (`README.md:193`) | "실패하면 한 시간 뒤 재시도합니다" → "실패하면 10분 간격으로 최대 3회 재시도하고, 그래도 실패하면 다음 날 06시에 다시 실행합니다. 메타데이터(K-apt) 갱신은 30분 간격으로 최대 3회 재시도합니다." 그리고 승인 월 실패 시 백오프(1·3·7·14일) 동작과 `refresh_approval_failures` 조회 방법을 운영 절차에 추가 |
| 미사용 R2 게시 경로 | 코드와 관련 테스트를 제거했습니다. 로컬 JSON 내보내기·검사는 별도 도구로 제공합니다. |
| 매일 워크플로가 Pages/터널 접속 불가 시 빨간 실패 | 기능 영향 없음. 원하면 접속 확인 단계에 `continue-on-error: true` + `::warning::` 출력으로 바꾸는 별도 작업 |

---

## 8. 검증 체크리스트

- [ ] `python -m unittest backend/test_refresh_pipeline.py` 전부 통과 (자리표시 검사기 추가 후 기존 테스트도 통과해야 함)
- [ ] 수정 전 593행 SQL로 회귀 테스트가 실패하는 것 확인 후 수정본으로 통과
- [ ] (가능하면) 6번 통합 테스트 통과
- [ ] 배포 후 첫 메타데이터 실행 로그에 `status=completed`, "Metadata pending" 반복 없음
- [ ] `SELECT * FROM complex_metadata_runs WHERE batch LIKE 'kapt-2026-11-%';` 에 구별 기록 생성
- [ ] `kapt_metadata_cache`에 이번 달(`2026-11`) batch만 남음
- [ ] `SELECT * FROM refresh_approval_failures;` 로 막혀 있던 승인 월이 있는지 확인하고 운영자가 원인 처리

## 9. 커밋 단위

1. `fix(kapt): pass LIKE pattern as parameter so monthly K-apt refresh commits` — 1, 2번
2. `fix(refresh): isolate approved-month replays and back off failed approvals` — 3, 4, 5번 (+ 스키마)
3. `test: add optional PostgreSQL integration test for refresh pipeline` — 6번
4. `docs: correct refresh retry description` — 7번
