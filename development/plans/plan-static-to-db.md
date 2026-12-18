# 정적 메타데이터 걷어내기 · 시설 정보 DB 이전 설계

> **역사적 기록 (2026-12-18 확인):** 이 문서는 작성 당시의 `cloudflared`·`compose.pages.yaml` 기준 설계입니다. 현행 운영은 `compose.named-tunnel.yaml`의 Named Tunnel과 고정 `https://api.jipfit.dev`를 쓰며, 아래 옛 터널 구성·Compose 명령을 현재 절차로 사용하지 않습니다. 현행 절차는 [운영 총괄 매뉴얼](../../operations/operations-overview.md#공개-연결-유지)을 따릅니다.

> 작성 2026-11-28. 이 파일은 커밋하지 않는 작업 계획서다.
> 기준 코드: `backend` = `main` = `33bbd79`.
> 개정 2026-11-28: 구현자 검토에서 확인된 문제를 반영했다(14절).
> 목표 구조: **공공 API 호출 → DB 저장 → 화면은 API(DB)만 본다.** GitHub Actions는 "main 푸시 → 화면 빌드 → Pages 배포"만 한다.

## 0. 한눈에 보기

```
사용자 브라우저
   │
Cloudflare Pages ── 화면 파일만 (HTML·JS·CSS, 서울 예측 오차 참고범위 JSON)
   │ /api/*  (_worker.js 허용 목록)
터널 (cloudflared)
   │
┌──────── 운영 PC · Docker Compose ────────┐
│ api (FastAPI + 예측 모델)                 │  /api/complexes, /api/facilities(신규) …
│        │                                 │
│   PostgreSQL                             │
│        ▲                                 │
│ updater (refresh.py)                     │
│   일간 06:00  실거래·지표·지오코딩 → 모델 입력 → 단지별 시설 재계산(신규)
│   월간 1일 06:00  K-apt → 검증 메타데이터 → 시설 공공자료 갱신(신규) → 멸실 판정
└──────────────────────────────────────────┘
GitHub: main 푸시 → 빌드 → Pages 배포 (데이터는 다루지 않음)
```

## 1. 현재 상태와 바꾸는 이유 (확인한 사실)

| 항목 | 현재 | 문제 |
| :--- | :--- | :--- |
| 단지명·주소·준공연도·좌표·멸실 | DB에 있고 `/api/complexes`가 이미 전부 돌려준다(`complex_list.load_home_rows`, `live_only`는 쓰이지 않는 인자). 같은 내용을 정적 `public/metadata/{code}.json` 25개로도 배포 | 같은 자료가 두 곳에 있다. Actions가 매일 리비전을 비교해 main에 봇 커밋하므로 backend가 main보다 뒤처진다. 정기 실행이 5시간 넘게 늦기도 했다 |
| 세대수·주차·가까운 역·학교 | DB에 없다. `frontend/facilities/*.json` 스냅샷을 빌드 때 `build-facilities.mjs`가 단지에 붙여 정적 JSON에 넣는다 | 화면이 DB만 보게 하려면 이것만 새로 옮기면 된다 |
| 시설 원자료 갱신 | `tools/refresh-facilities.py`를 Actions가 매월 2일 07:30에 실행(키는 GitHub 시크릿) | 한 번도 실제로 돈 적이 없다(스냅샷: 공동주택 2023-08 사본, 역 2026-06, 학교 2024-09) |
| 서울 예측 오차 참고범위 | `public/metadata/seoul-forecast-reference.json`, 손으로 커밋 | 고정된 평가 결과라 갱신 대상이 아니다. **그대로 둔다** |

운영 PC가 꺼지면 지금도 가격·정렬 정보를 받을 수 없어 사이트가 동작하지 않는다. 그러므로 정적 파일을 없애도 가용성은 나빠지지 않는다.

## 2. 범위

**하는 것**
1. 시설 원자료 4종(공동주택·역·학교·학교 좌표 기준)을 DB 표로 옮긴다.
2. 단지별 시설 정보(세대수·세대당 주차·가까운 역·학교급별 가까운 학교)를 DB에서 계산해 저장한다.
3. 월간 갱신에 "시설 공공자료 갱신" 단계를 넣고, 일간 갱신 끝에 "단지별 시설 재계산"을 넣는다.
4. `/api/facilities`를 새로 만들고, 화면이 정적 JSON 대신 이 API를 읽게 한다.
5. 정적 메타데이터 경로(구별 JSON, 리비전 비교, 봇 커밋, `/api/metadata-revision`)를 걷어낸다.

**하지 않는 것**
- 일간 실거래 갱신, K-apt, 검증 메타데이터, 멸실 판정 로직, 예측 모델, 계정 기능은 바꾸지 않는다(호출 순서에 한 단계 끼우는 것만).
- 서울 참고범위 JSON과 Pages 주소, 터널 방식은 그대로 둔다.
- `git revert`로 옛 커밋을 되돌리지 않는다. 11-21 이후 커밋이 많으므로 새 작업으로 걷어낸다.

## 3. DB 설계 (`backend/db/metadata_refresh.sql` 끝에 추가, 멱등)

```sql
-- 원자료. 출처마다 통째로 교체한다.
CREATE TABLE IF NOT EXISTS facility_apartments (
    gu text NOT NULL, dong text NOT NULL, name text NOT NULL,
    latitude double precision NOT NULL, longitude double precision NOT NULL,
    households integer, parking integer
);
-- seq = 원본 파일·API 응답의 행 순서(0부터). 거리가 같을 때 먼저 나온 행을 고르기 위해 둔다.
CREATE TABLE IF NOT EXISTS facility_stations (
    seq integer PRIMARY KEY,
    name text NOT NULL, lines text NOT NULL,
    latitude double precision NOT NULL, longitude double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS facility_schools (
    seq integer PRIMARY KEY,
    name text NOT NULL, level text NOT NULL, address text NOT NULL,
    latitude double precision NOT NULL, longitude double precision NOT NULL
);
-- NEIS에는 좌표가 없다. 이름·학교급·도로명주소가 일치하는 학교만 이 좌표를 쓴다(현재 규칙 유지).
CREATE TABLE IF NOT EXISTS facility_school_anchors (
    name text NOT NULL, level text NOT NULL, address text NOT NULL,
    latitude double precision NOT NULL, longitude double precision NOT NULL,
    PRIMARY KEY (name, level, address)
);
-- 출처별 상태. 화면의 "자료 기준"과 월간 재시도 건너뛰기에 쓴다.
CREATE TABLE IF NOT EXISTS facility_sources (
    source text PRIMARY KEY CHECK (source IN ('apartments', 'stations', 'schools')),
    label text NOT NULL,            -- 예: '서울시 공동주택 아파트 정보 OA-15818 · 조회 2026-12-01'
    row_count integer NOT NULL,
    refreshed_month text,           -- 'YYYY-MM'. 그 달 공공 API 갱신 성공 표시. 시드는 NULL
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- 단지별 계산 결과(파생값). 언제든 원자료와 complexes로 다시 만들 수 있다.
CREATE TABLE IF NOT EXISTS complex_facilities (
    complex_id text PRIMARY KEY REFERENCES complexes(complex_id),
    households integer,
    parking double precision,       -- 총주차대수 ÷ 세대수. 확인된 0은 0, 모르면 NULL
    station jsonb,                  -- [역명, 노선, 거리(m), 위도, 경도] 또는 NULL
    schools jsonb,                  -- [[학교명, 학교급, 거리(m), 위도, 경도], …] 또는 NULL
    computed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
```

- **새 SQL 파일을 만들지 않고 `metadata_refresh.sql` 끝에 넣는다.**
  - 빈 볼륨을 처음 띄울 때 `backend/db/*.sql`은 이름 순서로 실행된다. `facilities.sql`처럼 `init.sql`보다 앞에 정렬되는 파일은 `complexes`가 생기기 전에 실행되어 외래키 때문에 초기화가 실패한다.
  - `metadata_refresh.sql`은 이미 `main.py` lifespan, `refresh.ensure_schema()`, `automatic_metadata`, `refresh_metadata`, Dockerfile이 적용하고 있어 연결 작업이 따로 필요 없다.
- `delete_complexes.py`의 `TABLES`에 `("complex_facilities", TARGET)`를 `complexes`보다 앞에 넣는다. 빼먹으면 `refuse_unlisted_tables`가 단지 삭제를 막는다.
- **`delete_complexes.restore()`는 옛 보관 파일도 받아야 한다.**
  - 지금 `restore()`는 보관 파일의 표 집합이 `TABLES`와 **정확히** 같아야 한다. `TABLES`에 표를 더하면 이미 만든 보관 파일(예: `results/export_20261126_085802/villa_archive.json`)을 복구할 수 없게 된다.
  - 허용 조건: 표 집합이 `TABLES`와 같거나, `TABLES`에서 `complex_facilities`만 빠진 경우. 그 밖은 지금처럼 거절한다. `ARCHIVE_VERSION`은 올리지 않는다.
  - 복구 반복문은 보관 파일에 없는 표를 건너뛴다(`document["tables"].get(table, [])`). `complex_facilities`는 파생값이므로 다음 `sync_complex_facilities()`가 다시 만든다.
- **거리가 같을 때의 선택을 JS와 맞춘다.**
  - `build-facilities.mjs`의 `nearest()`는 `d < meters`로 비교한다. 거리가 같으면 파일에서 먼저 나온 행이 이긴다.
  - 현재 `schools.json`에는 같은 학교급·같은 좌표인 묶음이 29개(60행) 있다(설계자 확인). DB에서 순서 없이 읽으면 이 묶음 근처 단지의 학교 이름이 바뀔 수 있다.
  - 그래서 역·학교 표에 `seq`(원본 순서)를 두고, `compute_facilities`에 넘길 때 `ORDER BY seq`로 읽는다. 비교도 엄격한 `<`로 해서 먼저 나온 행을 유지한다.
  - 시드는 파일의 `rows` 순서, 공공 API 갱신은 응답을 받은 순서로 `seq`를 매긴다.
  - 공동주택은 "정확히 하나일 때만 연결" 규칙이라 순서가 결과에 영향을 주지 않는다. `seq`를 두지 않는다.
- `station`·`schools`의 배열 순서는 지금 화면이 쓰는 형식(`build-facilities.mjs`의 `nearest()` 결과)과 똑같이 한다. 그래야 `app.jsx`를 고치지 않아도 된다.

### 초기 적재 (시드)
- `frontend/facilities/{apartments,stations,schools,school-anchors}.json`을 `backend/facilities_seed/`로 **옮긴다**(내용 그대로). 이미지에 복사한다.
- 시설 원자료 표가 비어 있으면, `ensure_facilities()`가 시드 파일로 채우고 `facility_sources`를 기록한다. `label`은 현재 `source` 문구를 그대로 쓰고, `refreshed_month`는 NULL로 둔다. 이어서 단지별 시설을 한 번 계산한다.
- 앵커(`facility_school_anchors`)는 매달 갱신하지 않는 기준 자료다. 표가 비었을 때만 시드에서 채운다. 신설 학교를 추가하는 방법은 운영 안내에 적는다(9절).
- **시드를 부르는 곳**: updater 시작 때만 부른다.
  - `refresh.main()`의 처음(`ensure_schema()` 다음)과 `run_once()`의 처음, 그리고 `facilities.py` CLI.
  - API `lifespan`과 `ensure_schema()`에는 넣지 않는다. API에 넣으면 기동이 늦어져 healthcheck가 실패할 수 있다. `ensure_schema()`는 `lifecycle_admin`·`delete_complexes`·`apply_lifecycle_baseline`·`backfill_history`도 부르므로, 넣으면 이 도구들이 실행될 때마다 시드 검사와 재계산이 끼어든다.
  - 시드나 첫 계산이 실패해도 updater를 멈추지 않는다. 예외 이름만 로그에 남기고 일간·월간 일정은 그대로 돈다. 다음 updater 시작이나 일간 sync에서 다시 시도된다.
  - 표가 비어 있는 동안 API는 `{"sources": [], "items": {}}`를 돌려준다. 화면은 시설을 "정보 없음"으로 보여 준다.
- 이렇게 하면 배포한 날부터 화면에 시설 정보가 나온다. 다만 시드는 옛 스냅샷이므로 배포 직후 공공자료 갱신을 한 번 실행한다(11절 4단계, 필수).

## 4. 백엔드 모듈 `backend/facilities.py` (신규)

`tools/refresh-facilities.py`와 `frontend/build-facilities.mjs`의 로직을 옮겨 하나로 합친다.

| 함수 | 하는 일 |
| :--- | :--- |
| `ensure_facilities(db)` | 원자료 표가 비었으면 시드에서 적재하고, `complex_facilities`가 비었으면 한 번 계산한다(3절). updater 시작과 CLI에서만 부른다 |
| `fetch_apartments()` · `fetch_stations(key)` · `fetch_schools(key, anchors)` | `refresh-facilities.py`의 `apartments`·`stations`·`schools`를 그대로 옮긴다. 출처 URL, 좌표 범위(위도 37~38.5, 경도 126~128), 오피스텔 제외, 역 페이지 넘김 검사, 학교 앵커 일치 규칙을 유지한다 |
| `refresh_sources(today, *, dry_run=False)` | 월간 단계(5-1절). 실패한 출처 이름 목록을 돌려준다 |
| `compute_facilities(complexes, catalog)` | 순수 함수. `build-facilities.mjs`의 `enrich()`를 옮긴다(4-1절) |
| `sync_complex_facilities(db)` | DB에서 단지와 원자료(역·학교는 `ORDER BY seq`)를 읽어 `compute_facilities` 결과로 `complex_facilities`를 한 트랜잭션에서 통째로 교체한다. 트랜잭션 처음에 `pg_advisory_xact_lock(<고정 상수>)`를 잡아 updater 일간·월간과 CLI가 동시에 돌아도 한 번에 하나만 교체한다 |
| `main()` (CLI) | `python facilities.py refresh [--dry-run]`, `python facilities.py sync`. 운영자가 리허설하거나 바로 반영할 때 쓴다 |

예외 로그는 지금 규칙대로 `type(exc).__name__`만 출력한다. 요청 URL에 키가 들어가기 때문이다.

### 4-1. 단지 매칭·거리 계산 (현재 규칙 그대로)
- **이름 정규화 `simple(name, dong)`**: NFKC → 소문자 → `[\s·._-]` 제거 → 끝의 `아파트` 제거 → 동 이름에서 `동`을 뗀 앞부분(2글자 이상)이 이름 앞에 붙어 있으면 제거한다.
- **세대수·주차**: 주소 `"서울특별시 {구} {동} …"`에서 구·동을 꺼낸다. (구, 동, 정규화 이름)이 같고 직선거리 350m 이내인 공동주택이 **정확히 하나**일 때만 후보로 삼는다. 그 공동주택을 **같은 자치구 안에서 한 단지만** 후보로 잡았을 때만 연결한다.
  - JS는 구별 파일마다 `enrich`를 호출하므로 "한 단지만" 판정은 자치구 단위다. 이 단위를 유지한다.
- **세대수가 0 이하면 NULL**로 둔다. 주차는 정수이고 0 이상일 때만 `주차/세대수`로 계산하고, 확인된 0은 0으로 둔다.
- **가까운 역·학교**: 좌표가 유효한 단지만 계산한다. 역 전체 중 가장 가까운 역 하나, 학교급(초·중·고)별로 가장 가까운 학교 하나를 고르고, 없는 학교급은 뺀다. 좌표가 없으면 `station`·`schools`를 NULL로 둔다(JS는 키가 없었고, 화면은 둘 다 "정보 없음"으로 보여 준다).
- **거리**: 하버사인 공식, 지구 반지름 6,371,008.8m. 반올림은 JS `Math.round`와 같게 `floor(x + 0.5)`를 쓴다(Python `round()`는 짝수 반올림이라 결과가 달라질 수 있다).
- **성능 목표**: 전체 약 9,300단지 재계산 60초 이내. 필요하면 numpy로 거리 계산을 벡터화한다.

## 5. 갱신 기능에 끼우는 위치 (`refresh.py`)

### 5-1. 월간 (`metadata_worker`의 `job`)
순서: **① K-apt 대조 → ② `verified-metadata/` 반영 → ③ 시설 공공자료 갱신(신규) → ④ 멸실 판정**

- ③을 ①②의 `try` 밖, 독립된 `try`에 둔다. ③이 실패해도 ④는 실행된다.
- ③은 ①②가 고친 단지명·주소·좌표를 쓰고, 오래 걸리는 ④(최대 90분 수집)보다 앞서 짧게 끝난다.
- `refresh_sources(today)`의 동작:
  1. 출처마다 `facility_sources.refreshed_month`가 이번 달이면 건너뛴다. 재시도할 때 성공한 출처를 다시 받지 않기 위해서다.
  2. 키가 없는 출처는 로그만 남기고 건너뛴다(실패로 세지 않음). 지금 Actions의 "bundled snapshot" 동작과 같다.
     - 역: `TDATA_SUBWAY_API_KEY`, 학교: `NEIS_API_KEY`. 공동주택은 키가 필요 없다.
  3. 받은 행 수가 기존의 70% 미만이면 거절하고 기존 자료를 유지한다(지금 규칙).
  4. 성공하면 그 출처의 표를 한 트랜잭션에서 통째로 교체하고 `facility_sources`(`label`, `row_count`, `refreshed_month`)를 갱신한다.
  5. 하나라도 바뀌었으면 마지막에 `sync_complex_facilities()`를 실행한다.
  6. 실패한 출처는 `facilities:<출처>` 라벨로 돌려줘 `failed`에 더한다. 그러면 월간 슬롯 재시도(30분 간격, 최대 4회)를 그대로 탄다. 4회를 다 쓰면 기존 자료를 유지하고 다음 달에 다시 시도한다.
- `run_once()`(수동 `--once`)에도 같은 위치에 넣는다.

### 5-2. 일간 (`daily_worker`의 `job`)
- 맨 끝(`apply_lifecycle_inbox` 다음)에 `sync_complex_facilities()`를 넣는다. 그날 생긴 새 단지·좌표 보완·주소 정정이 다음 날을 기다리지 않고 반영된다.
- 실패하면 `facilities:sync` 라벨을 `failed`에 더해 일간 재시도(10분 간격, 최대 4회)를 탄다. 실거래 갱신은 체크포인트가 있으므로 재시도해도 중복되지 않는다.

### 5-3. 환경 변수
- `compose.yaml` updater `environment`에 `NEIS_API_KEY: ${NEIS_API_KEY:-}`, `TDATA_SUBWAY_API_KEY: ${TDATA_SUBWAY_API_KEY:-}`를 더한다.
- `.env.example`에 두 키(빈 값)와 설명을 더한다.
- 실제 `.env`에 키를 넣는 것은 운영자가 한다. 구현자는 `.env`를 열거나 수정하지 않는다.

## 6. API (`backend/main.py`)

- **신규 `GET /api/facilities?district=<구 이름>`**
  ```json
  {"sources": ["서울시 공동주택 아파트 정보 … · 조회 2026-12-01", "…역…", "…학교…"],
   "items": {"<complex_id>": {"households": 206, "parking": 1.08,
                              "station": ["흑석", "9호선", 412, 37.5, 126.96],
                              "schools": [["…초등학교", "초등학교", 300, 37.5, 126.9]]}}}
  ```
  - `district`가 없거나 25개 구가 아니면 422를 돌려준다(`list_complexes`와 같은 검사).
  - `sources`는 `facility_sources.label`을 `apartments, stations, schools` 순서로 담는다. 화면의 "자료 기준 확인"이 쓰던 `facility-sources.txt` 내용을 대신한다.
  - 단지 목록(`/api/complexes`)에 섞지 않고 단지 단위로 따로 준다. 목록은 면적군 단위라 시설을 붙이면 같은 내용이 반복된다. 실측 결과 강남구 목록은 2,246행·948KB인데, 단지 수는 719개다. 따로 주면 전송량이 지금 정적 파일(강남 178KB)과 비슷하다.
- **삭제 `GET /api/metadata-revision`**: 공개 경로에서 쓰는 곳은 Actions 메타데이터 단계뿐인데, 그 단계를 없앤다.
  - **백엔드 안에 의존하는 곳이 두 군데 있다. 엔드포인트만 지우면 깨진다.**
    - `apply_lifecycle_baseline.metadata_revision_text()`: `from main import metadata_revision`을 불러 리비전을 출력한다.
    - `test_lifecycle_db.public_revision()`: `main.py` 소스에서 `def metadata_revision():` 아래 SQL을 문자열로 잘라 실행한다. `public_state()`가 이 값으로 적용·되돌리기 전후 상태를 비교한다.
  - 처리: 리비전 SQL을 **그대로** `apply_lifecycle_baseline.py`로 옮긴다.
    - 모듈 상수 `REVISION_SQL`과 함수 `metadata_revision(db)`(받은 연결로 실행해 md5 문자열을 돌려줌)를 둔다.
    - `metadata_revision_text()`는 이 함수를 쓰고, 실패 문구에서 `GET /api/metadata-revision` 안내를 뺀다.
    - `test_lifecycle_db.public_revision()`은 `apply_lifecycle_baseline.REVISION_SQL`을 실행한다. 소스 문자열 자르기는 없앤다.
  - 리비전 값이 지금과 같아야 한다(SQL을 바꾸지 않는다). `main.py`에서는 함수와 라우트를 함께 지운다.

## 7. 프런트엔드

| 파일 | 변경 |
| :--- | :--- |
| `staticData.js` | `hybridDistrict()`가 `/metadata/{code}.json` 대신 `/api/facilities?district=`를 읽는다. `/api/complexes?include_sort=true&district=` 행에 `facilities`를 `complex_id`로 붙인다. 시설 요청이 실패하면 시설 없이 목록만 보여 준다(지금 정적 파일 실패 때처럼). `mergeHomeRow`의 정적 좌표·주소 우선순위 처리는 필요 없어지므로 정리한다. `live_only=true` 인자는 빼도 된다(서버가 쓰지 않음) |
| `app.jsx` | `FacilityPanel`의 `/metadata/facility-sources.txt` 링크를 `sources` 문구 표시로 바꾼다. 시설 필드 형식은 같으므로 나머지는 그대로 둔다 |
| `_worker.js` | `methods`에서 `/api/metadata-revision`을 빼고 `"/api/facilities": "GET"`을 넣는다 |
| `package.json` | `build`를 `esbuild app.jsx --bundle --minify --outfile=dist/app.js`만 남긴다 |
| `Dockerfile` | `build-facilities.mjs`·`facilities/` 복사를 뺀다. **`dist/metadata/`는 지금 `build-facilities.mjs`가 만든다.** 그래서 빌드 단계에서 `mkdir -p dist/metadata`를 직접 한 뒤 `seoul-forecast-reference.json`을 복사한다. 빼먹으면 `cp`와 `COPY --from=build /web/dist/metadata/`가 실패한다 |
| 삭제 | `build-facilities.mjs`, `build-facilities.test.mjs`, `facilities/`(백엔드로 이동), `public/metadata/{11110…11740}.json` 25개, `public/metadata/verified-revision.txt` |
| 유지 | `public/metadata/seoul-forecast-reference.json`, `forecastReference.mjs`(URL `/metadata/seoul-forecast-reference.json` 그대로) |

## 8. GitHub Actions·도구

- **`deploy-pages.yml`**
  - `schedule` 두 개를 지운다. 실행 조건은 `push: main`과 `workflow_dispatch`만 남긴다.
  - "시설 공개자료 갱신"과 "월간 단지 기본정보 갱신" 단계를 지운다.
  - `permissions: contents: write`를 `read`로 바꾼다. 봇 커밋이 없어진다.
  - 빌드 단계: `npm run build` → `index.html·style.css·config.js·_worker.js`를 `dist/`로 복사 → `mkdir -p frontend/dist/metadata` → 서울 참고범위 JSON 검증 후 `dist/metadata/`로 복사 → `wrangler pages deploy`. `mkdir`만 새로 들어가고 나머지 순서는 지금과 같다(이유는 7절 Dockerfile과 같음).
  - `steps.metadata.outputs.skip` 조건은 메타데이터 단계와 함께 지운다. 빌드·배포 단계는 항상 실행한다.
  - 저장소 시크릿 `NEIS_API_KEY`, `TDATA_SUBWAY_API_KEY`는 더 쓰지 않는다. 지우는 것은 운영자가 판단한다.
- **`feature19-checks.yml`**: 경로 필터에 `backend/facilities.py`, `backend/facilities_seed/**`, `backend/db/**`(이미 있음)를 더한다.
- **삭제**: `tools/monthly-metadata.mjs`, `tools/refresh-facilities.py`(백엔드로 이동)
- **`export-pages.ps1`**: 옛 수동 업로드용이다. 구별 JSON 복사 줄이 의미를 잃으므로 지운다.
  - 이 스크립트를 안내하는 문서도 함께 고친다: `README.md` 221행 부근의 수동 Pages 배포 절차(`.\export-pages.ps1`), `docs/json-stage1-3.md` 54행. "Pages 배포는 main 푸시나 `deploy-pages.yml` 수동 실행"으로 바꾼다.

## 9. 문서

- `README.md`
  - 기능 36~39(세대수·주차·역·학교)와 47(정기 갱신)을 "월간 updater가 공공자료를 DB에 갱신"으로 고친다.
  - 5단계 월간 설명에 시설 단계를 더한다. 실행 순서는 ① K-apt → ② 검증 메타데이터 → ③ 시설 공공자료 → ④ 멸실 판정이다.
- `frontend/facilities/README.md` → `backend/facilities_seed/README.md`로 옮긴다.
  - 갱신 주체를 updater로 바꾼다.
  - 키 설명을 `.env`의 `NEIS_API_KEY`, `TDATA_SUBWAY_API_KEY`로 바꾼다.
  - 신설 학교는 `facility_school_anchors`에 검증한 좌표를 넣어야 반영된다는 점을 적는다. 운영자가 SQL로 넣는 방법을 한 줄 예시로 둔다.
- `docs/lifecycle-monthly.md`: "정적 메타데이터는 07:45 Pages 작업이 다시 배포", "정적 메타데이터를 바로 바꾸려면 `deploy-pages.yml`을 수동 실행" 문장을 지운다. 판정 결과는 API로 바로 보인다.
- 워크스페이스의 `ARCHITECTURE.md`(저장소 밖): 구조도와 4·5장을 새 구조로 고친다. 이 작업은 설계자가 한다.

## 10. 테스트

| 테스트 | 확인할 것 |
| :--- | :--- |
| `backend/test_facilities.py` (신규) | `build-facilities.test.mjs`의 세 경우를 옮긴다: 일대일 매칭과 거리(역 0m, 학교 111m), 애매한 매칭·350m 초과·좌표 없음은 모름, 확인된 주차 0과 모름 구분. 추가: 정규화(`simple`), 반올림이 `Math.round`와 같음, 자치구 단위의 한 단지만 판정, **거리가 같은 두 학교 중 `seq`가 작은 쪽 선택** |
| **동치 확인 (필수, 일회성)** | `origin/main`의 `public/metadata/*.json` 25개와 `frontend/facilities/*.json`을 입력으로 넣는다. 현재 `build-facilities.mjs`의 `enrich` 결과와 `compute_facilities` 결과가 **단지마다 같은지** 비교한다. 좌표 없음의 `undefined`는 `null`과 같은 것으로 본다. Python 쪽 입력은 시드 적재 후 DB에서 `ORDER BY seq`로 읽은 것과 같은 순서로 준다. 결과(일치 단지 수 / 전체)를 PR 설명에 적는다 |
| 월간 단계 | 이번 달 성공한 출처는 건너뜀 / 키 없으면 건너뛰고 실패 아님 / 70% 미만 거절 시 기존 유지 / 실패 라벨 `facilities:<출처>` / ③ 실패에도 ④ 실행. 순서 검사는 `run_lifecycle_month`·`apply_lifecycle_inbox`를 가로채는 기존 테스트가 있는 `test_lifecycle_check.py`와 `test_lifecycle_inbox.py`에 더한다. 이 두 파일의 `patch.object` 묶음에 `facilities` 호출도 가로채게 넣어, 기존 테스트가 실제 시설 갱신을 부르지 않게 한다 |
| 일간 단계 | `sync_complex_facilities` 호출과 실패 라벨 `facilities:sync`. `test_refresh_pipeline.py`에서 `ensure_schema`를 가로채는 테스트들도 `ensure_facilities`·`sync_complex_facilities`를 가로채야 하는지 확인한다 |
| 시드 | 빈 표 → 시드 적재(`seq`가 파일 순서) → `complex_facilities` 생성 / 표가 있으면 시드하지 않음 / 시드 실패 시 예외 이름만 로그, updater는 계속 |
| 동시 실행 | `sync_complex_facilities`가 `pg_advisory_xact_lock`을 잡는지(모의 DB에서 첫 쿼리 확인) |
| API | `/api/facilities` 형식, 422, `sources` 순서, 표가 비었을 때 빈 응답. `/api/metadata-revision` 없음 |
| 리비전 | `apply_lifecycle_baseline.metadata_revision(db)`가 옮기기 전 `main.metadata_revision()`과 같은 값을 돌려줌. `test_lifecycle_db.public_state()`가 `REVISION_SQL`로 동작 |
| `delete_complexes` | `complex_facilities` 보관·삭제·복원(`test_lifecycle_apply.py`·`test_lifecycle_db.py`의 표 목록에 반영). **추가: `complex_facilities`가 없는 옛 보관 파일을 복원할 수 있음 / 그 밖의 표가 빠지거나 더해진 파일은 계속 거절** |
| 빌드 | Docker web 빌드와 Actions 빌드에서 `dist/metadata/seoul-forecast-reference.json`이 생김 |
| 프런트 | `staticData.test.mjs`: 시설 API 병합, 시설 실패 시 목록 유지, worker 허용 목록(`/api/facilities` 허용, `/api/metadata-revision` 404). `build-facilities.test.mjs`는 지운다 |
| 화면 확인 | 로컬 web(:5173)에서 단지 선택 → "단지 규모와 주변 시설" 값과 자료 기준 문구, 세대수·주차·역·학교 필터, 비교 창의 시설 행 |

실행: `cd backend; python -m unittest discover -s . -p "test_*.py" -v`, `cd frontend; node --test *.test.mjs`, `npm run build`.

## 11. 배포 순서 (운영자)

> **12-01 06:00 첫 월간 멸실 판정이 끝난 뒤에 진행한다.** `complex_lifecycle_runs`의 2026-12 상태가 `applied`인지 확인한다. 판정 중에 updater를 다시 만들면 수집이 끊긴다. 재빌드는 05:30~07:30 KST를 피한다.

1. 시작 전 DB를 백업한다(`pg_dump -Fc`, `lifecycle-monthly.md` 1단계 명령 형식).
2. 작업 브랜치에서 api·updater만 다시 빌드한다. 공개 API는 로컬 체크아웃에서 돌기 때문이다.
   ```powershell
   docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps api updater
   ```
   - 시드가 자동 적재되는지 확인한다: `complex_facilities` 행 수가 좌표 있는 단지 수와 비슷해야 한다.
   - `/api/facilities?district=광진구`가 응답하는지 확인한다.
   - 이 시점부터 옛 Actions의 메타데이터 단계는 `/api/metadata-revision` 404로 실패한다. 화면 동작에는 영향이 없다.
3. `.env`에 `NEIS_API_KEY`, `TDATA_SUBWAY_API_KEY`를 넣고 updater만 다시 올린다. 키 없이 시작해도 시드로 동작한다.
4. **(필수)** 공공자료를 한 번 갱신한다. 12-01 월간 슬롯은 이미 끝났으므로, 이 단계를 건너뛰면 2027-01-01까지 옛 시드(공동주택 2023-08 등)가 그대로 보인다.
   먼저 리허설로 받은 행 수만 본다.
   ```powershell
   docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py refresh --dry-run
   ```
   세 출처 모두 기존 행 수의 70% 이상이면 `--dry-run`을 빼고 다시 실행한다. 성공한 출처는 `refreshed_month`가 이번 달로 기록되므로, 같은 달 안에 재실행해도 다시 받지 않는다.
5. PR을 main에 병합한다. Actions가 새 화면을 빌드해 Pages에 배포하고, 구별 JSON은 Pages에서 사라진다.
6. 공개 사이트에서 시설 정보·필터·비교를 확인하고, `python verify_public.py`를 실행한다(필요하면 시설 비교 항목을 추가).

**되돌리기**: 2단계 이후 문제가 생기면 `main` 직전 커밋으로 api·updater를 다시 빌드하고 Actions를 수동 실행한다.
- 시설 원자료 표 4개와 `facility_sources`는 남아 있어도 옛 코드가 읽지 않는다.
- **`complex_facilities`는 비워야 한다.** 옛 `delete_complexes`는 이 표를 모르므로, 행이 남아 있으면 `refuse_unlisted_tables`가 단지 삭제를 막는다(외래키 때문에 그냥 지울 수도 없다). 옛 코드로 되돌린 직후 `TRUNCATE complex_facilities;`를 실행한다. 파생값이라 다시 배포하면 sync가 다시 만든다.
- 되돌린 동안 새 단지가 생겨도 `complex_facilities`에는 행이 생기지 않는다(옛 updater는 이 표를 쓰지 않음).

## 12. 완료 기준

- 공개 사이트의 모든 데이터 요청이 `/api/*`이다. 브라우저 Network에 `/metadata/{code}.json` 요청이 없다(참고범위 JSON만 예외).
- 동치 확인에서 시설 결과가 단지마다 일치한다(차이가 있으면 원인을 PR에 적는다).
- 월간 로그에 시설 단계 결과가 남는다. 예: `Facilities 2026-12: apartments 2,7xx / stations 5xx / schools 1,3xx`.
- 일간 로그에 재계산 결과가 남는다. 예: `Facilities sync: 9,2xx complexes`.
- `deploy-pages.yml`에 `schedule`과 `contents: write`가 없고, main에 봇 커밋이 더 생기지 않는다.
- 모든 백엔드·프런트 테스트가 통과한다.

## 13. 구현자가 지킬 것

- `.env`와 키 값을 열거나 출력하지 않는다. 운영 DB에 직접 쓰는 명령은 실행하지 않는다(테스트는 모의 DB나 `JIPFIT_TEST_DSN` 사용).
- 범위 밖 리팩터링을 하지 않는다. 일간 실거래·K-apt·멸실 판정 코드는 호출 위치 추가 말고는 건드리지 않는다.
- 커밋은 `backend` 브랜치에, 기능 단위로 나눈다. 예: ① DB·시드·계산 ② 월간·일간 연결 ③ API·프런트(리비전 SQL 이전 포함) ④ Actions·문서 정리.
- 테스트 실행에 필요한 패키지 설치·이미지 다운로드는 프롬프트에서 허용한 범위만 한다. 운영 컨테이너(`db`·`api`·`web`·`updater`·`tunnel`)와 운영 DB 볼륨은 건드리지 않는다.

## 14. 개정 기록 (2026-11-28, 구현자 검토 반영)

| 지적 | 확인 | 반영 |
| :--- | :--- | :--- |
| `/api/metadata-revision`을 지우면 `apply_lifecycle_baseline`과 `test_lifecycle_db`가 깨진다 | 사실(`apply_lifecycle_baseline.py` 122행, `test_lifecycle_db.py` 215행) | 6절: 리비전 SQL을 `apply_lifecycle_baseline.py`로 옮김 |
| `TABLES`에 표를 더하면 옛 보관 파일 복원이 막힌다 | 사실(`restore()`가 표 집합 일치 요구, `villa_archive.json` 존재) | 3절: `complex_facilities`만 빠진 파일 허용, 10절 테스트 |
| 거리 동률 시 선택이 JS와 달라질 수 있다 | 사실(`nearest()`의 `<` 비교, `schools.json` 같은 좌표 묶음 29개·60행). 영향 단지 수는 미확인 | 3절: 역·학교 `seq` 열과 `ORDER BY seq` |
| 순서 검사 테스트 위치가 틀렸다 | 사실(`test_lifecycle_check.py`·`test_lifecycle_inbox.py`) | 10절 수정 |
| 시드를 어디서 부를지 | 설계 보완 | 3절: updater 시작과 CLI만, API·`ensure_schema`는 제외 |
| 그 밖 | 설계자 확인 | `dist/metadata` 직접 생성(7·8절), sync 잠금(4절), `export-pages.ps1` 안내 문서(8절), 배포 후 갱신 필수(11절), 되돌릴 때 `complex_facilities` 비우기(11절) |
