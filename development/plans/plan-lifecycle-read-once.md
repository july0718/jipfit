# 월간 판정 파일 한 번 읽기 설계 (2026-11-28)

> **역사적 기록 (2026-12-18 확인):** 아래의 “터널이 다시 만들어지면 공개 주소가 바뀝니다”는 작성 당시 Quick Tunnel 기준입니다. 현행 Named Tunnel은 고정 `https://api.jipfit.dev`를 쓰며, 터널 재기동만으로 Pages 주소를 바꾸지 않습니다. 현행 절차는 [운영 총괄 매뉴얼](../../operations/operations-overview.md#공개-연결-유지)을 따릅니다.

대상: `backend/lifecycle_check/` (커밋 `0bf39fb` 기준). 이 파일은 계획서이므로 커밋하지 않는다.

## 0. 목적과 원칙

- 한 번의 실행(자동 월간 시도 1회, `lifecycle_admin.py run`, `run --dry-run`, `seed-fingerprints`) 안에서 같은 캐시 파일을 디스크에서 두 번 이상 읽지 않는다.
- **판정 로직, 판정 순서, 결과, 보고서, DB 기록은 한 글자도 바꾸지 않는다.** 판정과 지문 비교는 지금처럼 모두 한다. 바뀌는 것은 "같은 파일을 다시 디스크에서 읽느냐, 이미 읽은 내용을 쓰느냐"뿐이다.
- 수집 → 재시도(30분 간격, 최대 4번 시도) → 판정의 흐름(`stage.advance`)도 그대로 둔다.

## 1. 현재 상태 (측정)

2026-11-28 실제 수집 리허설(`run --dry-run`) 기준.

- 기본 대장 캐시: 지번 9,187개 × 현행·폐쇄·철거 = 약 2만 7,500개 파일. 실제 내용은 철거 2.0MB, 전체 수십 MB 수준이다(du 값은 Windows 클러스터 크기 때문에 크게 보인다).
- 판정 단계에서 프로세스는 CPU를 거의 쓰지 않고 디스크 대기(D) 상태였다. 판정 한 번에 25~30분 이상 걸렸다.
- 원인: Windows 폴더를 Docker에 연결한 bind mount라 파일 열기 비용이 크고, 아래처럼 같은 파일을 여러 번 연다.
- 측정: 철거 대장 9,187개를 한 번 읽어 전부 메모리에 두면 RSS가 약 14MB 늘었다(22초). 컨테이너 메모리는 16GB. 기본 대장 전체를 메모리에 둬도 수백 MB 이하로 본다.

### 1-1. 한 번의 실행에서 같은 파일을 다시 읽는 곳

`sources.cached()`는 부를 때마다 `p.exists()` 다음 `read_text()` + `json.loads()`를 한다. 기억하는 것이 없다.

| 단계 | 함수 | 읽는 것 |
| :--- | :--- | :--- |
| gather | `stage.identified` → `targets.dong_codes(reference, cache)` | 실거래 월 파일 전부(`trade_detail`, 기준 캐시 782개·119MB + 월별 캐시). 실거래 월을 더 받으면 한 번 더 |
| gather | `collect_basic` → `facts.register_calls` | 기본 대장 3종 전부 (`cached`) |
| gather | `first_pass` → `existence.judge` | 단지마다 기본 대장 3종 (`complete_snapshot`). 같은 지번의 단지가 여럿이면 그만큼 반복 |
| gather | `first_pass` → `compare` → `parcel_fingerprint(cache)` | 지번마다 기본 대장 3종을 다시 |
| gather | `candidate_rows`, `collect_extra` → `extra_calls` | 말소 후보의 추가 대장 |
| gather | 마지막 남은 조회 수 (`register_calls`, `extra_calls`) | 기본 대장 3종 전부를 또 |
| judge | `identified` → `dong_codes` | 실거래 월 파일 전부를 또 |
| judge | `first_pass` (gather와 같은 내용) | 기본 대장 3종을 두 번 더 |
| judge | `judge_month` → `demolition.current_homes(cache)` | 월별 현행 대장 폴더 전부 |
| judge | `judge_month` → `demolition.kapt_records(reference)` | K-apt 기본정보 1,539개 (`existence._MANAGED`와 별도로 또 읽음) |
| judge | `judge_month` → `demolition.project_pages(reference)` | 공공문서 2,132개 메타 + 본문(.bin, 335MB)과 HTML 파싱 |
| judge 이후 | `cancellation`, `cancelled_after_trade`, `first_cancellation`, `demolition.py` 판정 함수 | 후보 지번의 대장을 다시 |
| seed | `baseline_fingerprints` → `cached_parcels(reference)` 후 `parcel_fingerprint(reference)` | 기준 캐시 기본 대장을 두 번 |

기본 대장 파일 하나가 한 실행에서 대략 6~7번 열린다.

## 2. 설계

### 2-1. 실행 범위 읽기 저장소 (`sources.py`)

새 객체 하나를 `sources.py`에 둔다. 이름 예: `ReadOnce`.

- `with sources.read_once():` 블록 안에서만 켜진다. 블록이 끝나면 저장한 내용을 모두 버린다. 블록이 겹치면 바깥 블록의 저장소를 그대로 쓴다.
- 업데이터는 오래 사는 프로세스이므로, 저장소가 실행과 실행 사이(다음 시도, 다음 달)에 남으면 안 된다.
- `fetch_all`의 스레드에서도 같은 저장소를 봐야 한다. `ThreadPoolExecutor`는 `contextvars`를 넘기지 않으므로 **모듈 전역 변수 + `threading.Lock`**으로 만든다.
- 키: `os.path.abspath(str(path))`. 파일 시스템을 건드리지 않는 문자열 정규화만 쓴다.
- 환경변수 `JIPFIT_LIFECYCLE_READ_ONCE=0`이면 블록 안에서도 저장하지 않는다(지금과 같은 동작). 비교 검증과 문제 시 되돌리기용이다. 기본값은 켜짐.

함수:

- `read_json(path)`: 저장소가 켜져 있으면 처음 한 번만 디스크에서 읽고 파싱한 객체를 저장해 돌려준다. 이후에는 같은 객체를 돌려준다. 꺼져 있으면 지금처럼 매번 읽는다.
  - 파일이 없으면 "없음"을 저장하고 `FileNotFoundError`를 지금과 같이 낸다(또는 `cached`가 쓰는 별도 함수에서 `None`). 같은 파일의 존재 확인도 다시 디스크에 묻지 않는다.
  - 파싱 오류(`json.JSONDecodeError` 등)는 저장하지 않고 지금과 같이 예외를 낸다.
- `read_bytes(path)`: `.bin` 같은 본문용. 같은 규칙.
- `cached(cache, service, params)`: `p.exists()` + `read_text` 대신 위 저장소를 쓴다. 반환값은 지금과 같다(없으면 `None`).
- `fetch()`: 파일을 쓰고 `tmp.replace(p)`한 뒤, **방금 쓴 텍스트를 `json.loads`한 결과**를 저장소의 그 경로에 넣는다. 쓴 dict를 그대로 넣지 말고 다시 파싱한 값을 넣어, 디스크에서 다시 읽은 것과 같은 값이 되게 한다. `refresh=True`로 덮어쓴 경우도 같다.
- `stats()`: 디스크 읽기 수, 저장소 재사용 수, 파일 수.

### 2-2. 폴더 전체를 훑는 함수

모두 파일 읽기를 `read_json` / `read_bytes`로 바꾼다. 폴더 목록(`glob`)은 지금처럼 매번 한다(목록 비용은 작고, 월별 캐시는 실행 중에 파일이 늘어난다).

| 함수 | 바꾸는 것 |
| :--- | :--- |
| `targets.dong_codes` | 파일 읽기를 `read_json`으로 |
| `demolition.kapt_records` | 파일 읽기를 `read_json`으로 |
| `demolition.project_pages` | 메타는 `read_json`, 본문은 `read_bytes`로. 결과(파싱한 HTML 줄)는 **기준 캐시 폴더일 때만** 블록 안에서 함수 결과째 기억한다. 기준 캐시는 실행 중에 쓰지 않는다(`prepare_cache`가 막는다) |
| `demolition.current_homes` | 파일 읽기를 `read_json`으로 |
| `monthly.cached_parcels` | 파일 읽기를 `read_json`으로 |

`existence._MANAGED`와 `clear()` 호출은 그대로 둔다.

### 2-3. 블록을 여는 곳

- `stage.run_month`: 잠금을 잡은 뒤 `rehearse` / `advance` 호출 전체를 `with sources.read_once():`로 감싼다. 자동 시도 한 번, `run`, `run --dry-run`이 모두 여기를 지난다.
- `lifecycle_admin.py`의 `seed_fingerprints`: `baseline_fingerprints` 호출을 감싼다.
- `monthly.prepare_cache`가 오래된 월별 캐시를 `rmtree`할 때는 저장소를 모두 비운다. 블록이 이미 열린 뒤 지워지는 경우를 막는다.
- 다른 명령(`holds`, `resolve`, `accept`, `revert`, `import-reference`)은 블록을 열지 않는다.

### 2-4. 공유 객체 변경 금지

저장소는 같은 객체를 여러 호출에 돌려준다. 호출하는 쪽이 받은 snapshot, rows 목록, row dict를 제자리에서 바꾸면(`sort()`, `append`, `pop`, 항목 대입, `setdefault`, `update`, `del`) 다음 호출 결과가 달라진다.

- 구현 전에 `lifecycle_check/*.py`와 `lifecycle_admin.py`에서 `cached` / `complete_snapshot` / `read_json` 결과를 받는 모든 곳을 확인하고 표로 남긴다(변경 없음 / 있음 → 그 자리에서 복사).
- 테스트로도 막는다(3-1의 "저장소 불변").

### 2-5. 실행 기록 한 줄

실행이 끝날 때(블록을 닫을 때) 로그 한 줄을 낸다.

```
Lifecycle 파일 읽기: 디스크 27,612회(파일 27,612개) · 재사용 151,203회 · 최대 메모리 1,034MB · 판정 4분 12초
```

- 최대 메모리는 `resource.getrusage(RUSAGE_SELF).ru_maxrss`.
- "판정" 시간은 `stage.judge` 호출 시간. 수집 시간은 이미 로그에 나오는 진행 줄로 충분하다.
- 이 줄 말고 기존 로그 문구는 바꾸지 않는다.

## 3. 검증

### 3-1. 자동 테스트 (`backend/test_lifecycle_read_once.py`, 새 파일)

1. **한 번만 읽기**: 임시 캐시에 기본 대장·추가 대장·실거래·K-apt·공공문서 파일을 만들고, `Path.read_text` / `read_bytes`를 감싸 경로별 호출 수를 센다. `stage.judge` 또는 `rehearse(offline=True)`와 `baseline_fingerprints`를 블록 안에서 실행하면 모든 경로가 1회 이하.
2. **결과 동일**: 같은 입력으로 `JIPFIT_LIFECYCLE_READ_ONCE=0`과 `1`에서 `stage.judge` 결과의 `encode_results(results)`, `encode_results(proposals)`, `report_text`, `summary`가 같다.
3. **쓰기 반영**: 블록 안에서 `cached`로 "없음"을 본 뒤 `fetch`가 파일을 쓰면, 다음 `cached`는 새 내용을 돌려준다. `refresh=True` 덮어쓰기도 같다. 디스크 재읽기 없이.
4. **블록 밖**: 블록이 끝난 뒤 파일 내용을 바꾸면 다음 `cached`는 새 내용을 읽는다. 블록 밖에서는 저장하지 않는다.
5. **스레드**: `fetch_all`(가짜 `ask`/`parse`)로 여러 스레드가 동시에 같은 저장소를 읽고 써도 예외 없이 경로별 디스크 읽기 1회 이하.
6. **저장소 불변**: 판정 전후로 저장소 전체의 `json.dumps(sort_keys=True)` 해시가 같다.
7. **캐시 삭제**: `prepare_cache`가 오래된 캐시를 지우면 저장소가 비워진다.

기존 `test_lifecycle_check.py`(89개), `test_lifecycle_parity.py`, `test_lifecycle_apply.py`, `test_lifecycle_db.py`, `test_lifecycle_inbox.py`는 모두 그대로 통과해야 한다.

### 3-2. 실제 캐시로 비교 (구현 후 1회, 업데이터 컨테이너 안)

DB에 쓰지 않고 API를 부르지 않는다. 2026-11 월별 캐시(`/lifecycle-data/monthly/2026-11`)로 판정만 두 번 해 비교한다. 구현자는 이 비교를 할 수 있는 작은 스크립트를 커밋하지 않는 임시 파일로 만들어, 실행 명령과 결과만 보고한다.

- `store.load_inputs`로 입력을 읽고(읽기 전용), `stage.judge(tables, fingerprints, cache, reference, date(2026,11,28))`를 `READ_ONCE=0`과 `1`로 한 번씩 실행.
- `encode_results`, `report_text`가 바이트 단위로 같아야 한다.
- 두 실행의 판정 시간, 디스크 읽기 수, 최대 메모리를 보고한다.

## 4. 바꾸지 않는 것

- 판정 규칙, 판정 함수의 순서와 호출 횟수(같은 계산을 두 번 하는 `first_pass` 중복도 이번에는 그대로 둔다. 파일 읽기가 없어지면 계산만 남아 짧다).
- 수집 방식, 작업자 수(8), 재시도, 시간 한도, 4번 시도 흐름.
- DB 스키마, 배치 형식, 보고서 형식, 기존 로그 문구.
- `refresh.py`, `compose.yaml`, `Dockerfile`(새 파일이 `lifecycle_check/` 안이면 기존 `COPY lifecycle_check/*.py`로 들어간다).
- `jipfit_lifecycle` 폴더와의 동등성(`test_lifecycle_parity.py`)은 유지한다.

## 5. 위험

| 위험 | 대응 |
| :--- | :--- |
| 호출하는 쪽이 공유 객체를 바꿔 결과가 달라짐 | 2-4 점검표 + 테스트 6 |
| 저장소가 실행 사이에 남아 다음 달에 옛 내용을 씀 | 블록 범위 + 테스트 4 |
| 메모리 증가 | 측정치상 수백 MB 이하. 3-2에서 최대 메모리 보고. 2GB를 넘으면 공공문서 본문(.bin)은 결과만 기억하고 원본 바이트는 버린다 |
| 다른 프로세스가 실행 중에 같은 캐시를 씀 | 월간 실행은 advisory lock으로 하나뿐이고, 기준 캐시는 `import-reference`로만 바뀐다. 실행 중 `import-reference`는 하지 않는다(운영 안내에 한 줄 추가) |
| 저장소에 문제가 생김 | `.env`에 `JIPFIT_LIFECYCLE_READ_ONCE=0`을 넣고 `--no-deps updater`로 다시 올리면 지금 동작으로 돌아간다 |

## 6. 문서

- `docs/lifecycle-monthly.md`: 매달 확인 항목에 "파일 읽기" 로그 줄 설명, 문제 해결 표에 `JIPFIT_LIFECYCLE_READ_ONCE=0` 한 줄, "월간 실행 중에는 `import-reference`를 하지 않는다" 한 줄.
- `README.md`의 환경변수 목록에 `JIPFIT_LIFECYCLE_READ_ONCE`.

## 7. 일정

- 2026-12-01 06:00 KST 첫 자동 실행 전에 구현·테스트·배포(`docker compose ... up -d --build --no-deps updater`)를 끝내면 첫 실행부터 적용된다. 05:30~07:30 KST에는 updater를 다시 올리지 않는다.
- 늦어지면 지금 코드로 12월 실행을 하고(느릴 뿐 결과는 같다), 이후 배포한다.

## 8. 구현 모델에 줄 프롬프트

```text
작업 폴더: C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit (팀 저장소, 브랜치 backend)
설계서: plan-lifecycle-read-once.md (먼저 끝까지 읽고 그대로 구현하세요. 이 파일은 커밋하지 않습니다)
배경 설계서: plan-lifecycle-auto.md, 운영 안내: docs/lifecycle-monthly.md

할 일
월간 멸실·재건축 판정(backend/lifecycle_check/)이 한 번의 실행 안에서 같은 캐시 파일을 디스크에서
여러 번(기본 대장 파일당 6~7번) 읽습니다. Windows bind mount라 이것 때문에 판정이 25~30분 걸립니다.
설계서 2장대로 실행 범위의 읽기 저장소(sources.read_once)를 만들어, 한 실행 안에서 파일마다
디스크 읽기를 최대 1번으로 줄이세요.

지켜야 할 것
1. 판정 규칙·순서·결과·보고서·DB 기록·기존 로그 문구를 바꾸지 마세요. 판정과 지문 비교는 지금처럼 모두 합니다.
   바뀌는 것은 이미 읽은 파일을 다시 디스크에서 읽지 않는다는 것뿐입니다.
2. 수집·재시도·시간 한도·4번 시도 흐름(stage.advance), 작업자 수, refresh.py, compose.yaml, Dockerfile은 건드리지 마세요.
3. 저장소는 with sources.read_once(): 블록 안에서만 켜지고 블록이 끝나면 비웁니다. fetch_all 스레드에서도
   보이도록 모듈 전역 + threading.Lock으로 만드세요. JIPFIT_LIFECYCLE_READ_ONCE=0이면 꺼집니다.
4. fetch()가 파일을 쓰면 방금 쓴 텍스트를 다시 json.loads한 값으로 저장소를 갱신하세요.
5. 구현 전에 cached / complete_snapshot / read_json 결과를 받는 모든 곳에서 제자리 변경이 있는지 확인하고
   표로 보고하세요. 변경이 있으면 그 자리에서 복사하세요.
6. 블록은 stage.run_month(잠금 뒤 rehearse/advance 전체)와 lifecycle_admin.py seed_fingerprints에서만 엽니다.
   prepare_cache가 캐시를 지우면 저장소를 비웁니다.
7. 블록을 닫을 때 설계서 2-5의 "Lifecycle 파일 읽기: ..." 한 줄을 출력하세요.
8. 테스트: backend/test_lifecycle_read_once.py에 설계서 3-1의 7가지를 만드세요. 기존 lifecycle 테스트 5개 파일
   (test_lifecycle_check, _parity, _apply, _db, _inbox)이 모두 통과해야 합니다.
9. 설계서 3-2의 실제 캐시 비교를 업데이터 컨테이너 안에서 한 번 하세요. DB에 쓰지 말고 API도 부르지 마세요.
   비교 스크립트는 커밋하지 않는 임시 파일로 두고, 명령과 결과(결과 동일 여부, 판정 시간, 디스크 읽기 수,
   최대 메모리, READ_ONCE=0/1 각각)만 보고하세요.
10. 문서: 설계서 6장대로 docs/lifecycle-monthly.md와 README.md를 고치세요.

운영 주의 (로컬 DB와 컨테이너가 공개 사이트를 서비스 중입니다)
- 컨테이너는 updater만 다시 올리고 항상 --no-deps를 붙이세요(tunnel이 다시 만들어지면 공개 주소가 바뀝니다).
  --remove-orphans는 쓰지 마세요. 05:30~07:30 KST에는 updater를 다시 올리지 마세요.
- lifecycle_admin.py run(반영), resolve, accept, revert, seed-fingerprints, import-reference는 실행하지 마세요.
- 커밋·푸시는 하지 마세요. 사용자가 직접 backend 브랜치에 커밋합니다. plan*.md와
  frontend/public/metadata/forecast-reference.json은 커밋 대상이 아닙니다.

보고 형식
- 바꾼 파일과 각 파일에서 바꾼 내용 요약
- 2-4 제자리 변경 점검표
- 테스트 실행 명령과 결과(통과/실패 수)
- 3-2 비교 결과
- 사용자가 할 일: 커밋할 파일 목록과 updater 배포 명령
```
