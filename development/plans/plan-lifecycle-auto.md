# 월간 멸실·재건축 판정 자동화(E2E) 설계서

> **역사적 기록 (2026-12-18 확인):** 이 문서는 작성 당시의 `compose.pages.yaml`·Quick Tunnel 기준 설계입니다. 현행 운영은 `compose.named-tunnel.yaml`의 Named Tunnel과 고정 `https://api.jipfit.dev`를 쓰며, 아래 옛 Compose 명령·배포 전제를 현재 절차로 사용하지 않습니다. 현행 절차는 [운영 총괄 매뉴얼](../../operations/operations-overview.md#공개-연결-유지)을 따릅니다.

작성일: 2026-11-28
대상 저장소: 집핏 `전전심설/jipfit-prototype/jipfit`(팀 저장소, `backend` 브랜치)
이전 문서: 검증기 저장소 `jipfit_lifecycle`의 `PLAN_MONTHLY.md`(판정 규칙), `DESIGN.md`(B 트랙 구조)

> 이 문서는 구현 지시서다. 판정 규칙은 `PLAN_MONTHLY.md` 4-1~4-5절을 그대로 쓴다. 실행 위치, 실행 시점, 반영, 배포, 사람의 역할은 이 문서를 따른다. 둘이 어긋나면 이 문서가 우선한다.

---

## 0. 사용자 결정 (2026-11-28)

1. **멸실·재건축 판정은 월간 갱신의 한 단계다.** 기존 단지 기본정보 갱신(K-apt)처럼 매달 자동으로 실행한다. 사람이 검증기를 실행하지 않는다.
2. **확정 판정은 자동으로 반영하고 배포한다.** 게시 전 사람 확인 절차(`auto_confirmed.csv` 검토, `publish --hold`)는 없앤다.
3. **보류 단지는 검증기 실행 전 상태 그대로 배포한다.** 보류는 지도 마커와 존치 상태를 바꾸지 않는다.
4. **운영자가 손으로 하는 일은 보류 단지를 판정해 반영하는 것 하나뿐이다.**
5. **모든 과정은 집핏 폴더 안에서 이뤄진다.** 실행 중에 `jipfit_lifecycle` 폴더의 코드나 자료를 참조하지 않는다. 전환할 때 한 번 자료를 복사하는 것만 예외다(10절).

## 1. 무엇이 바뀌나

| 항목 | 지금 (2026-11-27 구현) | 바뀐 뒤 |
| :--- | :--- | :--- |
| 판정 코드 위치 | `jipfit_lifecycle/monthly.py`(별도 저장소) | 집핏 `backend/lifecycle_check/` 패키지 |
| 실행 | 사용자가 매달 하순 PC에서 `monthly.py run` | updater의 월간 작업이 매달 1일 06:00 KST에 실행 |
| DB 입력 | `pg_dump` 파일을 `pg_restore`로 읽음 | 운영 DB를 읽기 전용 트랜잭션으로 직접 읽음 |
| 대장 캐시 | `jipfit_lifecycle/source_cache` | 집핏 `lifecycle-data/` |
| 기준선 지문 | `jipfit_lifecycle/results/fingerprints/*.json` | 집핏 DB 표 `complex_lifecycle_fingerprints` |
| 게시 | 사용자가 `monthly.py publish`로 수신함에 복사 | 판정 단계가 묶음을 만들고 같은 작업에서 바로 반영 |
| 확정 전 확인 | 사용자가 `auto_confirmed.csv`를 보고 `--hold` | 자동 안전장치(6-2절). 사람 확인은 사후 |
| 보류 처리 | 다음 달 다시 판정, `--hold`는 매달 다시 지정 | 운영자가 `lifecycle_admin.py resolve`로 판정. 다음 달부터 그 판정 유지 |
| 배포 | DB 변경 → 07:45 Pages 작업 | 같음(바뀌지 않음) |

그대로 쓰는 것: 판정 규칙, `LifecycleResult` 계약, `apply_lifecycle_results`, `lifecycle_inbox.py`의 묶음 반영 함수(`parse_bundle`, `hold_trade_conflicts`, `apply_bundle`, `record`), `sync_derived`, `complex_lifecycle_batches` 표.

## 2. 출발점 (2026-11-28 확인)

- 집핏 `backend`는 `e215a9c`(월간 존치 판정 수신함 추가)까지 푸시됨. 운영 중인 updater 컨테이너는 아직 11-26 이미지다(수신함 코드 없음).
- `refresh.py`에는 일일 작업(`daily_worker`)과 월간 작업(`metadata_worker`)이 있다. 월간 작업은 매월 1일 06:00 KST 시간대에 실행되고, 실패하면 30분 간격으로 3회 다시 시도한다(`run_slot(..., max_retries=3, retry_delay=1800)`).
- 공개 사이트 배포 경로: 공개 API는 이 PC의 DB를 터널로 그대로 보여 준다. 정적 메타데이터는 GitHub 작업(`deploy-pages.yml`, 매일 07:45 KST)이 `/api/metadata-revision`이 바뀐 것을 보고 다시 만든다. 이 값에는 `complex_lifecycle_state`가 들어 있다(`main.metadata_revision`). **따라서 DB에 판정이 반영되면 배포는 추가 작업 없이 이뤄진다.**
- 검증기 `jipfit_lifecycle@d86dcdf`의 `monthly.py`와 그 의존 모듈은 약 5,500줄이다. 월간 흐름에 필요한 부분만 옮긴다(9절).
- 기준선 지문은 기준일 2026-11-26, 지번 9,219개로 만들어져 있다.

## 3. 전체 흐름

```text
[updater 월간 작업, 매월 1일 06:00 KST, 실패 시 30분 간격 3회 재시도]
  1. K-apt 기본정보 갱신            (지금과 같음)
  2. 검증 메타데이터 반영           (지금과 같음)
  3. 멸실·재건축 판정 단계 (신규)   lifecycle_check.run_month(today)
       a. 이번 달 실행 기록 확인      complex_lifecycle_runs. 이미 applied면 건너뜀
       b. DB 읽기                     complexes, trades, complex_lifecycle_state, complex_lifecycle_results
       c. 대상 식별                   법정동 코드 표(기준 자료 + 이번 달 보충분)
       d. 수집                        lifecycle-data/monthly/<YYYY-MM>/ 에 기본 대장 3종, 후보만 추가 대장
       e. 판정                        PLAN_MONTHLY.md 4-3·4-4 그대로
       f. 안전장치                    6-2절
       g. 묶음 작성                   lifecycle-data/batches/monthly-<YYYYMMDD>/
       h. 반영                        lifecycle_inbox.apply_inbox → 구별 apply_lifecycle_results + sync_derived
       i. 지문 갱신                   반영 기록과 같은 트랜잭션에서 complex_lifecycle_fingerprints
       j. 보고서                      lifecycle-data/reports/monthly-<YYYYMMDD>/
[updater 일일 작업, 매일 06:00]
  ... 기존 작업 뒤 apply_inbox(같은 batches 폴더) — 반영이 끝나지 않은 묶음을 이어서 반영

[DB 변경] → 공개 API 즉시 반영, 07:45 Pages 작업이 정적 메타데이터 재배포

[운영자, 필요할 때]
  lifecycle_admin.py holds            보류 목록 확인
  lifecycle_admin.py resolve ...      보류 단지 판정 반영 → 위와 같은 경로로 배포
```

## 4. 집핏 폴더 구성

### 4-1. 코드

| 경로 | 내용 |
| :--- | :--- |
| `backend/lifecycle_check/__init__.py` | `run_month`, `RULES_VERSION` |
| `backend/lifecycle_check/sources.py` | 공공 API 호출과 캐시(`official_sources`의 `fetch`, `cached`, `parcel_params`, `SourceError`, `complete_snapshot`, 형식 오류 보관). 인증키는 환경변수로만 받는다 |
| `backend/lifecycle_check/targets.py` | 대상 식별(`targets.identify`, `dong_codes`)과 빠진 법정동의 실거래 월 보충 수집(`collect_dong_codes`의 수집부) |
| `backend/lifecycle_check/facts.py` | 사실표(`complex_facts`, `register_calls`) |
| `backend/lifecycle_check/existence.py` | 현존 확인(`judge`, `real_cancellation`, `BASIC`, `HOUSING`) |
| `backend/lifecycle_check/demolition.py` | 말소 확정 조건(`cancelled_roster`, `holding_reason`, `current_homes`, `missing_calls`)과 그것이 쓰는 `auto_link`·`project_evidence`의 함수(`kapt_records`, `project_pages`, `lot_removals`, `val`) |
| `backend/lifecycle_check/common.py` | `verify_lifecycle`에서 쓰는 작은 함수(`name_key`, `residential`, `text`, `ymd`, `csv_rows` 등 실제로 부르는 것만) |
| `backend/lifecycle_check/collect.py` | 병렬 수집(`collect_registers.fetch_all`, `retry_brief_failures`, `keep_unreadable_responses`), 시간 한도 |
| `backend/lifecycle_check/monthly.py` | 지문, 갈래 나누기, `first_pass`, `cancellation`, `link_successor`, `judge_month`, 안전장치, 묶음·보고서 작성 |
| `backend/lifecycle_check/store.py` | DB 읽기(4표), 실행 기록, 지문 표 읽기·쓰기 |
| `backend/lifecycle_admin.py` | 운영자 명령(7·8·10절) |

- 패키지 이름을 따로 두는 이유: `backend`에 이미 `features.py`, `database.py` 같은 이름이 있어 검증기 모듈을 그대로 두면 이름이 겹친다.
- `backend/Dockerfile`의 COPY에 `lifecycle_check/`와 `lifecycle_admin.py`를 더한다.

### 4-2. 자료 폴더 `lifecycle-data/` (`.gitignore`에 추가)

| 경로 | 쓰기 | 내용 | 보존 |
| :--- | :--- | :--- | :--- |
| `reference/` | 전환 때 한 번 | 기준 캐시(기준일 2026-11-26). 법정동 코드(`trade_detail`), K-apt 기본정보(`kapt_info`), 정비사업 페이지(`public_documents`), 지문 기준 대장(`current`, `closed`, `demolition`) 등 판정 코드가 실제로 읽는 폴더만 | 영구, 읽기 전용 |
| `monthly/<YYYY-MM>/` | 월간 단계 | 이번 달 대장 캐시(`monthly.json` 표시 파일 포함) | 최근 2개월, 그 전은 반영 완료 뒤 삭제 |
| `batches/monthly-<YYYYMMDD>/` | 월간 단계 | `manifest.json`, `results.jsonl`, `proposals.jsonl`(6-2절), `fingerprints.json` | 영구(작음) |
| `reports/monthly-<YYYYMMDD>/` | 월간 단계 | `report.md`, `auto_confirmed.csv`, `review.csv`, `holds.csv` | 영구 |

- 기존 `lifecycle-inbox/` 마운트와 그 `.gitignore` 줄은 없앤다. 외부에서 묶음을 넣는 경로를 남기지 않는다.
- 폴더 이름이 `.`으로 시작하면 작성 중인 묶음이다(`apply_inbox`의 기존 규칙). 묶음은 `.monthly-<날짜>`로 쓰고 다 쓴 뒤 이름을 바꾼다.

### 4-3. `compose.yaml`의 `updater`

```yaml
    environment:
      ...
      JIPFIT_LIFECYCLE_DIR: /lifecycle-data/batches
      JIPFIT_LIFECYCLE_DATA: /lifecycle-data
      JIPFIT_LIFECYCLE_AUTO: ${JIPFIT_LIFECYCLE_AUTO:-0}
      JIPFIT_LIFECYCLE_MAX_AUTO: ${JIPFIT_LIFECYCLE_MAX_AUTO:-20}
    volumes:
      - ./verified-metadata:/metadata:ro
      - ./lifecycle-data:/lifecycle-data
      - ./lifecycle-data/reference:/lifecycle-data/reference:ro
```

- 인증키는 이미 있는 `MOLIT_SERVICE_KEY`를 쓴다(건축HUB 건축물대장·국토부 실거래가 같은 data.go.kr 키). 서울시 키와 K-apt 호출은 월간 판정에 필요 없다.
- `JIPFIT_LIFECYCLE_AUTO=1`일 때만 월간 단계가 돈다. 기본값 0은 운영자가 리허설(10절)을 마친 뒤 켜기 위한 것이다.

### 4-4. DB 표 (`backend/db/metadata_refresh.sql`, `IF NOT EXISTS`)

```sql
CREATE TABLE IF NOT EXISTS complex_lifecycle_runs (
    month text PRIMARY KEY,                -- 'YYYY-MM'
    status text NOT NULL CHECK (status IN ('collecting', 'judged', 'applied', 'disabled')),
    as_of date,
    batch text,
    attempts integer NOT NULL DEFAULT 0,
    remaining_calls integer,
    summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_error text,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS complex_lifecycle_fingerprints (
    parcel_key text PRIMARY KEY,
    as_of date NOT NULL,
    digest text NOT NULL,
    records jsonb NOT NULL,
    batch text                             -- 이 지문을 남긴 묶음, 시드는 'seed-20261126'
);
```

## 5. 월간 판정 단계

### 5-1. 위치와 순서

- `refresh.py`의 `metadata_worker.job`에서 `refresh_automatic_metadata`(K-apt)와 `apply_metadata` 뒤에 `run_lifecycle_month(slot_day)`를 부른다. K-apt가 고친 이름·주소를 읽고 판정하기 위해 순서를 이렇게 둔다.
- `run_once`(`--once`)에도 같은 순서로 넣는다.
- `lifecycle_provider` 연결점은 빈 제공자로 둔다. 같은 판정을 두 경로로 반영하지 않기 위해서다.

### 5-2. 한 번의 시도

1. `JIPFIT_LIFECYCLE_AUTO`가 1이 아니면 아무것도 하지 않는다(실패로 세지 않음).
2. `complex_lifecycle_runs`에서 이번 달 행을 잠그고(`SELECT ... FOR UPDATE` 또는 권고 잠금) 상태를 본다.
   - `applied`: 끝. 아무것도 하지 않는다.
   - `judged`: 묶음이 이미 있다. h단계(반영)부터 한다.
   - 없음·`collecting`: `attempts`를 1 올리고 b단계부터 한다.
3. **DB 읽기:** `REPEATABLE READ READ ONLY` 트랜잭션 하나에서 4표를 읽는다. 결과 자료형은 검증기의 `dump_rows`(COPY 텍스트)가 만들던 것과 같게 맞춘다(문자열, 빈 값 처리). 9-2절 일치 시험이 이를 확인한다.
4. **수집:** 이번 달 캐시에 없는 호출만 한다. 한 시도에 쓸 시간은 `JIPFIT_LIFECYCLE_COLLECT_MINUTES`(기본 90분)로 제한하고, 넘으면 받던 호출까지 마치고 멈춘다. 월간 작업의 임대 시간(7,200초)을 넘기지 않기 위해서다.
5. **수집이 덜 끝났을 때:** 남은 호출 수를 `remaining_calls`에 쓰고,
   - `attempts`가 4 미만이면 실패(`lifecycle:collecting`)를 돌려줘 30분 뒤 재시도를 받는다. K-apt 단계는 단계 기록 때문에 다시 하지 않는다.
   - `attempts`가 4(첫 시도 + 재시도 3회)면 받은 자료로 판정한다. 못 받은 지번은 검증기 규칙대로 처리된다: 현존 단지는 현존 유지, 그 외는 `수집미완` 보류.
6. **판정과 묶음 작성:** `as_of`는 판정하는 날(KST)이다. 캐시의 조회일이 `as_of`보다 늦지 않게 한다(검증기 `prepare_cache` 규칙). 판정이 끝나면 묶음을 쓰고 상태를 `judged`로 바꾼다.
7. **반영:** `apply_inbox(batches 폴더, today)`. `apply_inbox`가 묶음을 `applied`로 기록할 때(`record`), 묶음 폴더에 `fingerprints.json`이 있으면 같은 트랜잭션에서 지문 표를 갱신하고 그 달 실행 상태를 `applied`로 바꾸도록 넓힌다. 그래야 다음 날 일일 작업이 반영을 마무리해도 지문과 실행 상태가 함께 바뀐다. 반영 중 DB 오류가 나면 실패를 돌려준다. 재시도와 다음 날 일일 작업이 이어서 반영한다(결과 키가 같아 `noop`).
8. **보고:** 로그 한 줄과 보고서 폴더.

```text
Lifecycle monthly-20261201: 대상 9,290 / 수집 완료 / 현존 확인 12 / 자동 확정 3 / 보류 5(운영자 확인 4) / 후속 연결 2
```

### 5-3. 법정동 코드 보충

새로 등록된 단지의 법정동이 기준 자료의 `trade_detail`에 없으면 대상 식별에 실패한다. 수집 단계에서 검증기 `targets.py`가 내던 `trade_months_needed`의 달을 국토부 실거래 API로 받아 이번 달 캐시의 `trade_detail/`에 넣고, 코드 표는 기준 자료와 이번 달 보충분을 합쳐 만든다. 그래도 식별하지 못하면 `식별실패` 보류다.

### 5-4. 판정 버전

컨테이너에는 git이 없다. `verifier_version`은 `jipfit/lifecycle_check@<RULES_VERSION>+<패키지 .py 파일들의 SHA-256 앞 12자>`로 만든다. `RULES_VERSION`은 판정 규칙을 바꿀 때 올린다.

## 6. 자동 반영과 배포

### 6-1. 반영되는 것

| 판정 | DB | 지도 |
| :--- | :--- | :--- |
| 새 단지 현존 | 현재 판정 `present` | 변화 없음(마커 유지) |
| 말소 자동 확정 | `demolished`, 효력일, `existence_status`, 학습 제외 | 마커 제거 |
| 기존 멸실 단지 후속 연결 | 후속 ID 추가(효력일 이어쓰기, `PLAN_MONTHLY.md` 4-5) | 변화 없음 |
| 보류 | `pending_hold_code`만 기록 | **변화 없음(실행 전 상태 유지)** |
| 효력일 이후 거래가 있는 새 확정 | 수신함이 `말소후거래` 보류로 바꿈(기존 `hold_trade_conflicts`) | 변화 없음 |

`apply_lifecycle_results`는 `pending`을 받아도 현재 존치 판정과 마커를 바꾸지 않는다. 결정 3은 지금 계약으로 이미 성립한다. 구현은 이를 시험으로 고정한다(11절).

### 6-2. 자동 안전장치 (사람 사전 확인을 대신함)

1. **대량 확정 차단.** 한 달 자동 확정이 `JIPFIT_LIFECYCLE_MAX_AUTO`(기본 20)를 넘으면 그 달 자동 확정을 모두 `pending`(`hold_code=대량확정보류`)으로 바꿔 낸다. 원래 확정 결과는 `proposals.jsonl`에 그대로 둔다. 근거: 기준선 이전 전체 기간의 멸실·전면갱신이 225곳이다. 한 달에 20곳을 넘으면 자료 이상(API 응답 변화, 대량 재발급)일 가능성이 더 높다.
2. **효력일 이후 거래.** 기존 수신함 규칙 그대로 보류한다.
3. **판정 규칙 자체의 조건.** `PLAN_MONTHLY.md` 4-3의 7개 조건은 바꾸지 않는다. 마지막 계약이 첫 말소일보다 앞서야 확정된다.
4. **되돌리기.** 8절. 잘못된 자동 확정은 운영자가 사후에 되돌린다.

`proposals.jsonl`에는 보류로 바뀐 확정 결과의 원본(`LifecycleResult` 형식, `result_key`만 `proposal-` 접두)을 쓴다. 운영자가 `accept`로 그대로 반영할 수 있게 하기 위해서다(7-2절). 묶음의 SHA-256(`manifest.json`)에는 `results.jsonl`만 들어간다.

### 6-3. 배포

새로 만들 것은 없다. DB 반영 → 공개 API는 바로 바뀜 → 07:45 Pages 작업이 `metadata-revision` 변화를 보고 정적 메타데이터를 다시 만든다. `sync_derived`가 예측 재계산을 예약하면 기존 일일 경로가 처리한다.

## 7. 운영자 보류 처리

### 7-1. 보류 목록

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python lifecycle_admin.py holds
```

- 보류가 열려 있는 단지(보류일이 확정 판정일보다 늦은 단지, 검증기 `active_hold`와 같은 기준)를 보류 코드, 보류 시작일, 상세, 단지명·주소, 지금 지도 상태와 함께 출력하고 `lifecycle-data/reports/holds-<오늘>.csv`로도 쓴다.
- `--all`이 없으면 `수집미완`은 빼고 보여 준다(다음 달 자동 재판정).

| 보류 코드 | 뜻 | 운영자 조치 |
| :--- | :--- | :--- |
| `수집미완` | 대장을 다 받지 못함 | 없음. 다음 달 자동 재판정 |
| `식별실패` | 주소로 지번키를 만들지 못함 | 주소(구·지번)를 확인. 대장을 직접 보고 `resolve` |
| `기록없음` | 현행·폐쇄 주거동 기록이 모두 없음 | 건축HUB·K-apt로 확인 후 `resolve` |
| `일부존치` | 같은 연도의 현행·폐쇄 주거동이 함께 있음 | 남은 동이 단지 본체면 `present` |
| `범위미확인` | 말소 동수·세대수·총괄표제부가 맞지 않음 | 단지 전체가 말소됐는지 확인 |
| `말소후거래` | 마지막 계약이 말소일 이후 | 계약 성격 확인. 멸실이면 효력일 없이 `--trade-caution-from`으로 |
| `철거후거래` | 철거 대장·사업장 철거일이 마지막 계약보다 앞섬 | 위와 같음 |
| `단기말소` | 사용승인 5년 안 말소 | 대장 재발급인지 확인. 대부분 `present` |
| `타지번잔존` | 다른 지번에 같은 이름·연도 주거동이나 K-apt 단지 | 다른 지번 이전 등록인지 확인 |
| `대량확정보류` | 6-2절 1번 | `auto_confirmed.csv`를 보고 `accept`(일괄 또는 하나씩) |

### 7-2. 보류 판정 반영

```text
python lifecycle_admin.py resolve <complex_id> --existence present|demolished --evidence "<확인한 근거>"
       [--effective-date YYYY-MM-DD [--precision day|month|year]] [--trade-caution-from YYYY-MM-DD]
       [--successor-id <complex_id>] [--dry-run]
python lifecycle_admin.py accept --batch monthly-<YYYYMMDD> (--all | <complex_id> ...) [--dry-run]
```

- `resolve`는 `LifecycleResult`를 만들어 `apply_lifecycle_results` + `sync_derived`로 반영한다. `result_key` = `manual-<오늘 YYYYMMDD>:<내용 해시 16자>:<complex_id>`, `verifier_version` = `lifecycle_admin@manual`. 확정 판정이 이미 있으면 `correction_of`에 지금 결과 키를 넣는다(지금 `apply_lifecycle_baseline.correct`와 같은 방식). 이 함수를 `lifecycle_admin`으로 옮기고 `apply_lifecycle_baseline.py --correct`는 그것을 부르게 해 한 경로로 둔다.
- `evidence`는 집핏이 읽는 위치에 맞춰 `basis=운영자 확인; [trade_caution_from=<날짜>; ][successor_name=<이름>; ]note=<입력한 근거>`로 쓴다.
- `accept`는 `proposals.jsonl`의 원본 확정을 새 `result_key`(`accept-<오늘>:<complex_id>`)로 반영한다. 그사이 상태가 바뀐 단지(이미 운영자가 판정함)는 건너뛰고 알린다. 효력일 이후 거래 검사는 그대로 한다.
- `--dry-run`은 바뀔 내용(존치, 효력일, 학습 제외, 마커 숨김 여부)만 출력하고 DB를 바꾸지 않는다.
- 반영되면 배포는 6-3절 경로로 자동이다. 정적 메타데이터를 바로 바꾸려면 GitHub에서 `deploy-pages.yml`을 수동 실행한다.

### 7-3. 다음 달 동작

| 운영자 판정 | 다음 달 판정 단계 |
| :--- | :--- |
| `present` | 현존 단지 갈래. 자동 현존 규칙을 통과하지 못해도 지문이 같으면 유지(사람 결정 유지, `PLAN_MONTHLY.md` 4-1). 새 말소 기록이 생기면 다시 판정 |
| `demolished` | 존치는 다시 판정하지 않고 후속 연결만 한다 |
| 판정하지 않음 | 다시 전체 판정. 같은 보류 코드면 결과를 내지 않는다(목록에 계속 남음) |

운영자가 판정한 뒤 지문은 그 달 판정 단계가 남긴 값이므로, 판정 시점의 대장 기록을 기준으로 다음 변화를 본다. 추가 저장소는 필요 없다.

## 8. 되돌리기

```text
python lifecycle_admin.py revert --batch monthly-<YYYYMMDD> [--complex <complex_id> ...] [--dry-run]
```

- 그 묶음이 바꾼 단지마다 `complex_lifecycle_results`에서 묶음 직전의 확정 결과를 찾아, 그 존치·근거·효력일·후속 ID로 정정 결과(`correction_of` = 묶음의 결과 키)를 만들어 반영한다. 직전 확정이 없던 단지(새 단지)는 되돌릴 대상이 아니라 알리기만 한다(새 단지에 `present`를 넣은 것은 지도에 영향이 없다).
- 묶음이 바꾼 지문은 되돌리지 않는다. 다음 달 판정이 지금 대장 기록으로 다시 비교한다.
- 큰 사고에 대비한 전체 복원은 지금처럼 운영자의 `pg_dump` 백업이다(10절 1번).

## 9. 이식 원칙

### 9-1. 옮기는 범위

- 출발점은 `jipfit_lifecycle@d86dcdf`의 `monthly.py`가 실제로 부르는 함수들이다. 호출 그래프를 따라 필요한 함수만 옮기고, A 트랙 전용 코드(`build`, `--reconcile-review`, 근거 파일 적용, 명령행 진입점, 압축파일 입력)는 옮기지 않는다.
- 판정 규칙의 조건·상수·문구는 한 글자도 바꾸지 않는다. 바꾸는 것은 입력(덤프 → DB), 캐시 경로, 인증(환경변수), 출력 위치, 명령행 → 함수 호출뿐이다.
- 모듈마다 첫 줄 설명에 원본 파일과 커밋(`jipfit_lifecycle@d86dcdf:<파일>`)을 적는다.
- 집핏 실행 코드는 `jipfit_lifecycle` 경로를 참조하지 않는다. 시험에서만 일치 확인용으로 참조할 수 있다(9-2).

### 9-2. 일치 확인 (이식의 완료 기준)

같은 입력에서 이식한 코드와 원본 `monthly.py run --offline`의 출력이 같아야 한다.

- 입력: 원본 저장소의 기준 캐시(`source_cache`), 기준선 지문, 기준선 반영 후 상태(운영 DB 백업 또는 `results/export_20261126_085802/results.jsonl`로 만든 상태), 기준일 2026-11-26.
- 비교: `results.jsonl`(각 줄의 `verifier_version` 제외), `auto_confirmed.csv`, `review.csv`, `fingerprints.json`, 보고서 집계.
- 이 시험은 환경변수 `JIPFIT_LIFECYCLE_PARITY_SRC`(원본 저장소 경로)가 있을 때만 돈다. 전환 뒤에는 건너뛴다.
- 추가로 "상태를 지운 재생"(`PLAN_MONTHLY.md` 4-8)도 두 코드가 같은 집계를 내야 한다.

## 10. 1회 전환 절차 (운영자)

1. 운영 DB 전체 백업(`pg_dump -Fc`). 이미 만든 `before_monthly.dump`가 있으면 그것을 써도 된다.
2. 기준 자료 복사: `python backend/lifecycle_admin.py import-reference --from <jipfit_lifecycle>/source_cache --to lifecycle-data/reference`. 판정 코드가 읽는 폴더만 복사하고, 복사한 파일 수와 SHA-256 목록을 `lifecycle-data/reference/MANIFEST.json`에 남긴다. **이것이 외부 폴더를 읽는 유일한 단계다.**
3. updater 재빌드와 교체(`--no-deps`, 06:00 피하기). `JIPFIT_LIFECYCLE_AUTO`는 아직 0.
4. 지문 시드: `lifecycle_admin.py seed-fingerprints --as-of 2026-11-26`(복사한 기준 자료로 만듦). 기대값 지번 9,219개. 원본 `results/fingerprints/latest.json`과 내용이 같은지 함께 출력한다.
5. 리허설: `lifecycle_admin.py run --dry-run --offline`. 기준 자료만으로 판정하고 반영·지문 갱신 없이 `reports/rehearsal-<오늘>/`에 보고서를 쓴다. 기대: 자동 확정 0곳, 결과는 기준선 뒤 등록된 새 단지 몇 건.
6. 실제 수집 리허설(선택): `lifecycle_admin.py run --dry-run`. 이번 달 캐시를 채우므로 1일 실행 때 수집이 짧아진다.
7. `.env`에 `JIPFIT_LIFECYCLE_AUTO=1`을 넣고 updater를 다시 올린다. 다음 1일 06:00부터 자동이다. 바로 실행하려면 `lifecycle_admin.py run`(실제 반영).

> 1일 06:00이 지난 뒤 켜면 그 달 월간 작업 시간대가 이미 끝났을 수 있다. 그때는 7번의 `run`으로 그 달 판정을 직접 시작한다. `run`은 같은 실행 기록 표를 쓰므로 이후 자동 작업과 겹치지 않는다.

## 11. 시험

검증기의 `test_monthly.py` 중 판정·지문·후속 연결·묶음 시험을 `backend/test_lifecycle_check.py`로 옮기고, 아래를 더한다. DB 시험은 목 DB와 `JIPFIT_TEST_DSN` 격리 DB(있을 때만)로 한다.

| 시험 | 통과 조건 |
| :--- | :--- |
| 일치 확인 | 9-2절 (원본 경로가 있을 때) |
| 자동 꺼짐 | `JIPFIT_LIFECYCLE_AUTO` 없음·0 → 쿼리·호출 없음, 실패 없음 |
| 이미 반영한 달 | `applied`면 아무것도 안 함 |
| 수집 미완 재시도 | 1~3번째 시도는 실패 반환과 `remaining_calls` 기록, 4번째는 판정 진행. 현존 단지는 결과 없음, 새 단지는 `수집미완` |
| 시간 한도 | 한도를 넘으면 수집을 멈추고 캐시가 깨지지 않음 |
| `judged`에서 재개 | 묶음을 다시 만들지 않고 반영만 |
| 반영 중 오류 | 묶음 미기록, 지문 미갱신, 다음 시도에서 `noop`으로 이어 반영 |
| 지문 갱신 | 반영 기록과 같은 트랜잭션. 반영이 안 되면 지문도 그대로 |
| 보류는 상태 유지 | `pending` 반영 뒤 `existence`, `existence_status`, 마커 숨김, `metadata_revision`이 그대로 |
| 대량 확정 차단 | 한도 초과 시 모든 확정이 `대량확정보류`, `proposals.jsonl`에 원본 |
| `resolve` | 보류 → present/demolished, 확정 정정은 `correction_of`, 근거 형식, `--dry-run` 무변경 |
| `resolve` 다음 달 | present로 판정한 단지가 지문이 같으면 결과 없음 |
| `accept` | 원본 확정 반영, 이미 판정한 단지는 건너뜀, 효력일 이후 거래는 보류 |
| `revert` | 직전 확정으로 정정, 새 단지는 알림만 |
| 법정동 보충 | 빠진 동의 달만 받고 식별 성공 |
| DB 읽기 자료형 | 같은 행을 덤프 경로와 DB 경로로 읽은 값이 같음 |
| 기존 시험 | 백엔드 전체(`python -m unittest discover -s . -p "test_*.py"`, 지금 142건), `SqlPlaceholderTest`에 새 모듈 추가, 프런트엔드 |

## 12. 구현 순서와 완료 기준

1. **이식:** `lifecycle_check` 패키지와 DB 읽기. 9-2절 일치 확인 통과.
2. **월간 단계:** 실행 기록, 수집 한도·재시도, 안전장치, 묶음·보고서, 지문 표, `refresh.py` 연결, compose·Dockerfile·`.gitignore`.
3. **운영자 명령:** `holds`, `resolve`, `accept`, `revert`, `import-reference`, `seed-fingerprints`, `run [--dry-run] [--offline]`.
4. **시험:** 11절 전체와 기존 시험 통과.
5. **문서:** 집핏 `README.md`(또는 `docs/`)에 운영자용 월간 판정 안내(10절 전환, 7절 보류 처리, 8절 되돌리기)를 더한다.

## 13. 지킬 것

- 판정 규칙(현존 확인, 말소 확정 7조건, 후속 연결)을 새로 만들거나 완화하지 않는다. 거래가 없다는 이유나 K-apt 목록 누락만으로 멸실로 보지 않는다.
- 후속 단지 이름만으로 새 단지 ID를 만들지 않는다(후속 등록은 일일 신규 등록 몫).
- 멸실을 현존으로 되돌리는 결과는 자동 판정이 내지 않는다. 검토 목록(`review.csv`)에만 올린다. 되돌리기는 운영자 명령만 한다.
- `apply_lifecycle_results`와 `LifecycleResult` 계약은 바꾸지 않는다.
- psycopg3 SQL에 `%s` 외의 단독 `%`를 쓰지 않고, 자리표시 수와 파라미터 수를 맞춘다. 스키마 변경은 멱등하게.
- 기준 자료(`lifecycle-data/reference`)에는 쓰지 않는다.

## 14. 남은 확인과 한계

- **인증키:** `.env`의 `MOLIT_SERVICE_KEY`가 건축HUB 건축물대장 API 활용신청이 된 키인지 확인이 필요하다. 검증기 인증 파일은 "이상의 API는 이하의 인증키를 공유한다"로 같은 키를 쓴다.
- **고정된 참고 자료:** K-apt 기본정보와 정비사업 페이지는 기준 자료(2026-11-26)에 고정된다. 기준선 뒤 새 단지는 K-apt 현존 규칙의 도움을 받지 못하고 대장 규칙만으로 판정된다. 이 때문에 새 단지 보류가 늘면, 다음 단계로 집핏 월간 K-apt 갱신이 받은 자료를 판정에 넘기는 연결을 검토한다.
- **사전 확인 제거의 위험:** 대장 말소만 확인된 유형의 자동 확정은 A 트랙 62곳에서 현존 0이었으나, 그 표본은 서울 전체가 아니다. 첫 몇 달은 운영자가 `reports/.../auto_confirmed.csv`를 사후에 훑어보길 권한다(필수 절차는 아님).
- **예전 안내의 대체:** 2026-11-28에 안내한 수동 절차 중 4번(지문 만들기), 5번(리허설), 6번(월간 실행·게시)은 이 설계가 대체한다. 3번(updater 재배포)은 이 구현이 끝난 뒤 한 번 하면 된다.

## 15. 구현 담당 모델에 입력할 프롬프트

```text
집핏 저장소(%USERPROFILE%\Desktop\3-2\전전심설\jipfit-prototype\jipfit)에 월간 멸실·재건축 판정 자동화를 구현해 주세요. 설계서는 이 저장소 루트의 plan-lifecycle-auto.md입니다. 판정 규칙은 검증기 저장소(%USERPROFILE%\Desktop\3-2\jipfit_lifecycle)의 PLAN_MONTHLY.md 4-1~4-5절과 monthly.py(커밋 d86dcdf)가 원본입니다. 둘이 어긋나면 plan-lifecycle-auto.md를 따릅니다.

먼저 읽을 것
- 집핏: plan-lifecycle-auto.md 전체, backend/refresh.py(metadata_worker, daily_worker, run_once, run_slot), backend/lifecycle_inbox.py, backend/lifecycle_results.py, backend/apply_lifecycle_baseline.py(correct), backend/automatic_metadata.py(refresh_automatic_metadata), backend/db/metadata_refresh.sql, compose.yaml, backend/Dockerfile, .gitignore, backend/test_lifecycle_inbox.py, backend/test_lifecycle_db.py
- 검증기(읽기 전용): monthly.py와 그것이 부르는 targets.py, facts.py, existence.py, demolished.py, auto_link.py, project_evidence.py, official_sources.py, collect_registers.py, collect_housing_links.py, collect_dong_codes.py, export_results.py, verify_lifecycle.py의 해당 함수, test_monthly.py

작업 (설계서 12절 순서)
1. backend/lifecycle_check/ 패키지로 이식(설계서 4-1, 9절). monthly.py가 실제로 부르는 함수만 옮기고 판정 조건·상수·문구는 바꾸지 않습니다. 입력은 pg_dump 대신 운영 DB 읽기 전용 트랜잭션, 인증은 환경변수 MOLIT_SERVICE_KEY, 캐시는 lifecycle-data/ 아래입니다. 9-2절 일치 확인 시험을 먼저 통과시킵니다.
2. 월간 단계(설계서 5, 6절): complex_lifecycle_runs·complex_lifecycle_fingerprints 표, 수집 시간 한도와 4번째 시도 마감, 대량 확정 차단(proposals.jsonl), 묶음·보고서 작성, apply_inbox의 record 시점에 지문·실행 상태 갱신, refresh.py의 metadata_worker와 run_once 연결(K-apt와 apply_metadata 뒤), JIPFIT_LIFECYCLE_AUTO 기본 0.
3. backend/lifecycle_admin.py: holds, resolve, accept, revert, import-reference, seed-fingerprints, run [--dry-run] [--offline] (설계서 7, 8, 10절). apply_lifecycle_baseline.py --correct는 lifecycle_admin의 같은 함수를 부르게 합니다.
4. compose.yaml(updater 환경변수·볼륨, lifecycle-inbox 마운트 제거), backend/Dockerfile COPY, .gitignore(/lifecycle-data/ 추가, /lifecycle-inbox/ 제거).
5. 시험(설계서 11절)과 운영자 안내 문서(12절 5번).

지킬 것
- 실제 외부 API 호출, 운영 DB 접속, docker 명령 실행, 배포를 하지 않습니다. 수집 시험은 가짜 캐시와 가짜 fetch로, DB 시험은 목 DB나 JIPFIT_TEST_DSN 격리 DB로 합니다.
- 두 저장소 모두 git commit, push, 브랜치 생성, PR을 하지 않습니다. 검증기 저장소는 읽기만 하고 파일을 고치거나 만들지 않습니다(일치 확인 결과는 집핏 쪽 임시 폴더나 표준 출력으로).
- 집핏 실행 코드에서 jipfit_lifecycle 경로를 참조하지 않습니다. 시험의 일치 확인만 JIPFIT_LIFECYCLE_PARITY_SRC 환경변수로 원본을 참조합니다.
- 판정 규칙을 새로 만들거나 완화하지 않습니다. 거래 부재나 K-apt 목록 누락만으로 멸실로 보지 않고, 후속 단지 이름만으로 새 ID를 만들지 않으며, 자동 판정이 멸실을 현존으로 되돌리지 않습니다.
- apply_lifecycle_results와 LifecycleResult 계약은 바꾸지 않습니다. 월간 lifecycle_provider는 빈 제공자로 둡니다.
- psycopg3 SQL에 %s 외의 단독 %를 쓰지 않고 자리표시 수와 파라미터 수를 맞춥니다. 새 모듈은 SqlPlaceholderTest의 MODULES에 넣습니다. 스키마 변경은 IF NOT EXISTS로 멱등하게 합니다.
- 기존 시험이 깨지면 안 됩니다: backend에서 python -m unittest discover -s . -p "test_*.py"(지금 142건, skipped 3), frontend의 node --test *.test.mjs.
- plan*.md와 frontend/public/metadata/forecast-reference.json은 고치지 않습니다. 검증기 저장소의 문서도 고치지 않습니다.
- 일치 확인은 실제 자료로 한 번 돌립니다: JIPFIT_LIFECYCLE_PARITY_SRC=%USERPROFILE%\Desktop\3-2\jipfit_lifecycle, 기준 캐시 source_cache, 지문 results\fingerprints\latest.json, 상태는 results\export_20261126_085802\results.jsonl로 만든 상태, 기준일 2026-11-26, --offline. 차이가 나면 멈추지 말고 차이 건수와 원인을 보고합니다.

보고할 것
- 변경·추가한 파일 목록
- 실행한 시험과 결과(건수, 실패, 건너뜀)
- 일치 확인 결과: results.jsonl 건수와 불일치 건수, auto_confirmed·review 행 수 비교, 지문 지번 수
- 설계서와 다르게 구현한 부분과 이유
- 운영자가 전환(설계서 10절) 전에 확인해야 할 것
```
