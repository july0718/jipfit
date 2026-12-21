# 신규 단지 일간 판정과 월간 멸실·재건축 판정 운영 안내

updater는 매일 등록된 미판정 단지를 확인하고 매월 전체 단지의 변화를 대조합니다. 운영자는 이월 경고와 보류 목록을 확인합니다. 아래 시각은 모두 한국 표준시(KST)입니다.

| 시작 | 작업 | 실패 시 |
| :--- | :--- | :--- |
| 매월 1일 02:00 | K-apt 대조 → 검증 자료 반영 → 시설 갱신 → 정비사업 수집 → 월간 존치 판정 | 실패 종료 30분 후 미완 단계만 재시도합니다. 최초 포함 3회 소진 또는 05:30 도달 시 다음 날 02:00에 재개합니다. 모두 끝나면 다음 달까지 쉽니다. |
| 매일 06:00 | 실거래 갱신을 시작합니다. 등록·주소 정리와 기존 묶음 반영 후 신규 단지를 판정합니다. | 일간 갱신은 10분 간격으로 최초 포함 최대 4회 시도합니다. 신규 판정만 실패하면 실거래를 다시 받지 않습니다. |

자동 월간 작업은 한국 시간 02:00부터 05:30 직전까지 실행합니다. 재기동 시 해당 회차의 횟수와 대기 시각을 복구합니다. 재시도 예정 시각이 05:30 이후이거나 정확히 05:30이면 다음 날로 넘깁니다. 05:30에는 실행 중인 월간 자식 프로세스도 종료합니다. 커밋된 결과와 저장된 캐시는 유지되고 미커밋 트랜잭션은 연결 종료 시 롤백됩니다. 다음 날 02:00에 미완 단계를 다시 확인합니다. 수동 명령에는 자동 마감을 적용하지 않습니다.

일간 판정은 등록일에 관계없이 등록 이력이 있고 판정 상태와 결과가 모두 없는 단지를 찾습니다. 제외·통합된 원본, 격리 및 운영자 보류 단지는 건너뜁니다. 후보가 없으면 바로 끝납니다. 월간과 같은 판정 잠금을 얻은 뒤 대상을 다시 확인하고 해당 지번만 기본 10분 동안 수집합니다. 잠금 충돌이나 수집 미완으로 남은 대상은 다음 일간에 다시 확인합니다. 근거가 부족하거나 멸실 후보인 단지는 운영자 보류로 남깁니다. 기존 판정과 월간 비교용 지문은 유지합니다.

설계는 [`development/plans/plan-lifecycle-auto.md`](../development/plans/plan-lifecycle-auto.md), 코드는 `backend/lifecycle_check/`와 `backend/lifecycle_admin.py`에 있습니다.

## 반영되는 것

| 판정 | DB | 지도 |
| :--- | :--- | :--- |
| 새 단지 현존 | 현재 판정 `present` | 변화 없음 |
| 월간 대장 말소 자동 확정 | `demolished`, 효력일, 학습 제외 갱신 | 마커 제거 |
| 기존 멸실 단지의 후속 연결 | 후속 ID 추가(효력일 유지) | 변화 없음 |
| 보류 | 보류 코드만 기록 | 변화 없음 |
| 효력일 이후 거래가 있는 새 확정 | `말소후거래` 보류 | 변화 없음 |

자동 판정은 멸실을 현존으로 되돌리지 않습니다. 그런 신호는 `review.csv`에만 올립니다.

## 자료 폴더 `lifecycle-data/` (Git에 올리지 않음)

| 경로 | 내용 | 보존 |
| :--- | :--- | :--- |
| `reference/` | 전환 때 복사한 기준 자료(2026-11-26). updater에는 읽기 전용 | 영구 |
| `monthly/<YYYY-MM>/` | 그 달에 받은 대장 | 최근 2개월 |
| `daily/<YYYY-MM-DD>/` | 신규 단지 지번의 일간 수집 캐시 | 월간 캐시와 별도 관리 |
| `batches/daily-new-<날짜>-<대상집합해시>/` | 일간 결과 묶음. `fingerprints.json` 없음 | 영구 |
| `reports/daily-new-<날짜>-<대상집합해시>/` | 일간 판정 보고서 | 영구 |
| `batches/monthly-<날짜>/` | `manifest.json`, `results.jsonl`, `proposals.jsonl`, `fingerprints.json` | 영구 |
| `reports/monthly-<날짜>/` | `report.md`, `auto_confirmed.csv`, `review.csv`, `holds.csv` | 영구 |

`reference/`와 DB의 `complex_lifecycle_*` 표는 다음 달 판정의 기준이므로 함께 백업합니다. `operations\backup.ps1`이 둘을 한 폴더에 묶습니다([백업과 복원](backup.md)).

## 설정 (`.env`)

| 변수 | 기본값 | 뜻 |
| :--- | ---: | :--- |
| `JIPFIT_LIFECYCLE_AUTO` | `.env.example` 1 (줄이 없으면 0) | `1`일 때 일간·월간 자동 판정을 실행합니다 |
| `JIPFIT_LIFECYCLE_MAX_AUTO` | `20` | 한 달 자동 확정 한도. 넘으면 그 달 확정을 모두 `대량확정보류`로 둡니다 |
| `JIPFIT_LIFECYCLE_COLLECT_MINUTES` | `90` | 월간 시도당 수집 한도(분) |
| `JIPFIT_LIFECYCLE_READ_ONCE` | `1` | 한 번의 실행은 같은 캐시 파일을 디스크에서 한 번만 읽습니다. `0`은 문제 해결용으로, 매번 다시 읽습니다 |
| `JIPFIT_LIFECYCLE_RATE` | `2` | API 하나에 보내는 초당 최대 호출 수. 건축물대장·폐쇄말소대장·건축인허가·실거래가를 따로 셉니다 |
| `JIPFIT_LIFECYCLE_RATE_MIN` | `1` | HTTP 429로 속도를 낮출 때의 최저 초당 호출 수. `RATE`가 이보다 작으면 `RATE`가 최저값입니다 |

인증키는 `MOLIT_SERVICE_KEY`를 씁니다.

## 기존 운영 환경의 일정 전환

저장소 루트에서 아래 명령을 실행합니다. 05:30~07:30과 월간 작업 중에는 재빌드를 피합니다. 기존 기준 자료와 지문을 그대로 사용하며 아래 최초 설치의 복사·지문 저장 단계는 생략합니다.

```powershell
.\operations\backup.ps1
docker compose --profile updates up -d --build --no-deps updater
docker compose exec db psql -U jipfit -d jipfit -c "SELECT first_month FROM metadata_schedule;"
```

새 스키마를 처음 적용한 다음 달 1일 02:00부터 월간 일정을 적용합니다. 예를 들어 2026년 12월에 적용하면 첫 회차는 2027년 1월 1일 02:00입니다. 재시작해도 전환 월은 바뀌지 않습니다. 기존 월간 완료·소진 기록과 과거 묶음을 그대로 둡니다. 자동 판정을 켜면 배포 후 첫 일간 주기부터 이전에 등록된 미판정 단지도 처리합니다.

## 최초 설치 (한 번)

저장소 루트에서 실행합니다.

### 0. 먼저 확인

- `MOLIT_SERVICE_KEY`가 다음 네 가지 data.go.kr API에 모두 활용 신청된 키인지 확인합니다: 건축HUB **건축물대장**(`BldRgstHubService`), **폐쇄말소대장**(`ShtRgstHubService`), **건축인허가**(`ArchPmsHubService`, 철거·멸실), 국토부 **아파트 매매 실거래가 상세**(`RTMSDataSvcAptTradeDev`, 새 법정동 코드 확인).
- 한 달 조회가 대장 종류마다 약 9,300건(합계 약 28,000건)입니다. 각 API의 하루 호출 한도가 이보다 큰지 확인합니다.
- Docker에 메모리 여유가 있는지 확인합니다. 판정 중 updater는 약 1.2GB를 씁니다(2026-11-28 거래 145만 행, 판정만 측정: 1,114MB. 파일 한 번 읽기를 끄면 455MB).
- 디스크에 1.5GB 이상의 여유가 필요합니다(기준 자료 약 560MB와 월별 캐시).

### 1. DB 전체 백업

```powershell
.\operations\backup.ps1
```

DB 전체 덤프와 `lifecycle-data/`를 저장소 옆 `jipfit-backups\jipfit-backup-<날짜-시각>\`에 함께 남깁니다([백업과 복원](backup.md)). 덤프에는 계정 데이터가 들어 있으므로 저장소 폴더 안에 두지 않습니다.

### 2. 기준 자료 복사

updater를 다시 만들기 **전에** PC에서 실행합니다(Python 표준 라이브러리만 씁니다). `<jipfit_lifecycle>`은 검증기 저장소 경로입니다. 검증기 폴더를 읽는 단계는 이것뿐입니다.

```powershell
python backend/lifecycle_admin.py import-reference --from <jipfit_lifecycle>/source_cache --to lifecycle-data/reference
```

판정이 읽는 폴더만 복사하고 `lifecycle-data/reference/MANIFEST.json`에 파일 목록과 SHA-256을 남깁니다. 약 33,000개 파일, 560MB입니다.

### 3. updater 재빌드 (06:00 전후는 피함)

기준 자료를 준비하기 전에는 `.env`의 `JIPFIT_LIFECYCLE_AUTO`를 0으로 둡니다(`.env.example`을 복사했다면 1을 0으로 바꿉니다).

```powershell
docker compose --profile updates up -d --build --no-deps updater
```

### 4. 지문 저장

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py seed-fingerprints --as-of 2026-11-26
```

`지문 9,219개 지번 저장`과 `원본 지문과 같습니다`가 나와야 합니다.

### 5. 리허설 (반영 없음)

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py run --dry-run --offline
```

기준 자료만으로 판정해 `lifecycle-data/reports/rehearsal-<오늘>/`에 보고서를 씁니다. 자동 확정 0곳, 결과는 기준선 뒤 등록된 새 단지 몇 건이어야 합니다(2026-11-28 백업 기준 2곳, 모두 `수집미완`).

### 6. 실제 수집 리허설 (선택)

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py run --dry-run
```

이번 달 캐시를 채웁니다. 시간 한도로 남은 조회가 있으면 같은 명령을 다시 실행합니다. 7일 안에 시작한 캐시만 이어 씁니다.

### 7. 자동 실행 켜기

`.env`에 `JIPFIT_LIFECYCLE_AUTO=1`을 넣고 updater를 다시 올립니다.

```powershell
docker compose --profile updates up -d --no-deps updater
```

### 월간 판정 수동 재개

이번 달 판정만 직접 실행하려면 자동 판정이 끝났는지 확인하고 다음 명령을 실행합니다. 월초에는 02:00 이후에 실행해 자동 회차와 달이 일치하도록 합니다.

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py run
```

`run`은 자동 작업과 같은 실행 기록(`complex_lifecycle_runs`)을 써서 같은 달을 두 번 반영하지 않습니다. 온라인 수집이 덜 끝나면 부분 묶음을 발행하지 않습니다. 기준 자료만 확인할 때는 `--dry-run --offline`을 함께 사용합니다.

## 단계별 진행과 이월 경보 확인

```powershell
docker compose exec db psql -U jipfit -d jipfit -c "SET TIME ZONE 'Asia/Seoul'; SELECT target_month, step, status, last_attempt_on, attempts, next_attempt_at, first_failure_on, error_code FROM metadata_step_progress ORDER BY target_month DESC, step LIMIT 10;"
```

`refresh_worker_attempts`는 회차별 실행권을 기록합니다. 월간 전체가 소진되어도 멸실 판정은 끝났을 수 있으므로 위 조회에서 단계별로 확인합니다.

| 단계 | 실패 시 확인할 항목 |
| :--- | :--- |
| `kapt` | K-apt 서비스 상태와 `KAPT_SERVICE_KEY` 설정 |
| `verified` | `verified-metadata/`의 해당 검증 파일과 반영 오류 |
| `facilities` | `facility_sources`와 실패한 출처의 응답·키 설정 |
| `redevelopment` | 서울시 정비사업 자료와 `SEOUL_DATA_API_KEY` 설정 |
| `lifecycle` | 아래 월별 판정 상태와 남은 호출 수, 기준 자료·인증키 |

- `running`은 실행 중, `deferred`는 재시도 대기입니다. `exhausted`는 다음 회차까지 기다립니다. `done`은 완료, `disabled`는 기능 비활성입니다.
- 첫 이월부터 로그의 `WARNING`과 실패 일수·오류 코드를 확인합니다. 7일째 `OPERATOR CHECK`가 나오면 단계별 원인을 점검합니다. 인증키 값과 요청 URL은 공유하지 않습니다.
- 월간 캐시는 수집 시작 후 7일 미만일 때만 이어 씁니다. 이월 때문에 유효기간을 늘리지 않습니다. 대상 월이 바뀌면 전월 미완 단계는 `expired`로 종료하고, 이미 발행한 묶음은 우선 복구합니다.
- 05:30 마감과 06시 일간 시작 로그, 판정 잠금 충돌 및 이월 건수를 확인합니다. 수동 판정도 같은 판정 잠금을 사용합니다. K-apt와 대장 API는 각각 429 응답 시 감속합니다. 실거래와 판정 상세 조회의 공통 인증키 사용량은 별도로 확인합니다.

```powershell
docker compose --profile updates logs --tail 100 updater
```

```text
Lifecycle monthly-20261201: 대상 9,290 / 수집 완료 / 현존 확인 12 / 자동 확정 3 / 보류 5(운영자 확인 4) / 후속 연결 2
Lifecycle 파일 읽기: 디스크 31,632회(파일 31,632개) · 재사용 93,145회 · 최대 메모리 1,114MB · 판정 3분 6초
```

`파일 읽기` 줄은 실행(자동 시도, `run`, `run --dry-run`, `seed-fingerprints`)이 끝날 때 한 번 나옵니다.

- `디스크`와 `파일` 수가 같으면 파일마다 한 번만 읽은 것입니다. `재사용`은 읽어 둔 내용을 다시 쓴 횟수입니다.
- `최대 메모리`는 이번 실행만이 아니라 그 프로세스가 시작한 뒤의 최댓값입니다.
- `판정`은 수집을 뺀 판정 시간입니다. 판정하지 않은 실행(수집 재시도, 이미 반영한 달, 지문 저장)에는 없습니다.

수집 속도는 다음 줄로 확인합니다.

```text
Lifecycle 호출 속도: BldRgstHubService 초당 2.00회 · ShtRgstHubService 초당 2.00회 · ArchPmsHubService 초당 2.00회 · RTMSDataSvcAptTradeDev 초당 2.00회
Lifecycle 호출 속도 ArchPmsHubService 초당 2.00 → 1.00회 (HTTP 429)
다시 묻기 582건
```

- 첫 줄은 실행(자동 시도, `run`, `run --dry-run`)을 시작할 때의 API별 속도입니다. 낮아진 속도는 updater가 다시 시작할 때까지 다음 시도에도 이어집니다.
- 속도는 HTTP 429를 받으면 반으로 줄고 그 API만 5초 쉽니다. 성공이 200번 이어질 때마다 초당 0.25회씩 `JIPFIT_LIFECYCLE_RATE`까지 돌아옵니다. 속도가 바뀔 때만 줄이 나옵니다.
- `다시 묻기`는 기본 대장 조회 중 일시 오류(HTTP 429·502·503·504, 연결 실패, 응답 형식 불일치, 응답 코드 04·05)로 끝난 건수입니다. 60초 뒤 같은 시도에서 한 번 더 묻고, 바로 아래에 그 결과가 나옵니다. 수집 시간이 60초보다 적게 남았으면 묻지 않습니다.
- 초당 2회면 기본 대장 약 28,000건에 약 77분이 걸립니다. 속도가 낮아져 90분을 넘으면 남은 조회는 다음 시도가 이어받습니다.

```powershell
docker compose exec db psql -U jipfit -d jipfit -c "SELECT month, status, attempts, remaining_calls, batch, last_error FROM complex_lifecycle_runs ORDER BY month DESC LIMIT 3;"
```

첫 몇 달은 `reports/monthly-<날짜>/auto_confirmed.csv`를 훑어보는 것을 권합니다(필수 아님). 첫 실제 실행에서는 기준 자료의 K-apt 정보와 정비사업 페이지가 2026-11-26에 멈춰 있으므로, 새 단지 보류가 늘어나는지도 확인합니다.

## 보류 처리

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py holds
```

열린 보류를 출력하고 `lifecycle-data/reports/holds-<오늘>.csv`로 저장합니다. `수집미완`은 `--all`을 붙여야 보입니다.

아래 `resolve`·`accept`·`revert`와 월간 묶음 반영은 그 구의 일간 실거래 갱신과 같은 잠금을 잡습니다. 06:00 갱신 중에 실행하면 그 구의 갱신이 끝날 때까지 기다렸다가 반영합니다.

| 보류 코드 | 뜻 | 조치 |
| :--- | :--- | :--- |
| `수집미완` | 과거 묶음 등에 남은 미수집 보류 | `holds --all`로 확인. 신규 미수집분은 일간·월간 각각 다음 시도로 이월 |
| `식별실패` | 주소로 지번키를 만들지 못함 | 주소(구·지번) 확인 후 대장을 직접 보고 `resolve` |
| `기록없음` | 현행·폐쇄 주거동 기록이 모두 없음 | 건축HUB·K-apt 확인 후 `resolve` |
| `일부존치` | 같은 연도의 현행·폐쇄 주거동이 함께 있음 | 남은 동이 단지 본체면 `present` |
| `범위미확인` | 말소 동수·세대수·총괄표제부가 맞지 않음 | 단지 전체가 말소됐는지 확인 |
| `말소후거래` | 마지막 계약이 말소일 이후 | 계약 성격 확인. 멸실이면 효력일 없이 `--trade-caution-from` |
| `철거후거래` | 철거 기록이 마지막 계약보다 앞섬 | 위와 같음 |
| `단기말소` | 사용승인 5년 안 말소 | 대장 재발급인지 확인. 대부분 `present` |
| `타지번잔존` | 다른 지번에 같은 이름·연도 주거동이나 K-apt 단지 | 다른 지번 이전 등록인지 확인 |
| `대량확정보류` | 월간 자동 확정 한도 초과 또는 일간 멸실 후보 | 월간은 `auto_confirmed.csv` 확인 후 `accept`, 일간은 근거 확인 후 개별 `resolve` |

### 판정 반영 (`resolve`)

먼저 `--dry-run`으로 바뀔 존치·효력일·학습 제외·마커를 확인합니다.

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py resolve "<complex_id>" --existence present --evidence "<확인한 근거>" --dry-run
```

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py resolve "<complex_id>" --existence demolished --evidence "<확인한 근거>" --effective-date 2026-11-30 --successor-id "<후속 complex_id>"
```

- `--precision day|month|year`는 `--effective-date`와 함께 씁니다(기본 `day`).
- 효력일 이후 계약이 있으면 거절합니다. `--effective-date` 없이 `--trade-caution-from <날짜>`를 쓰면 그 날짜부터의 계약을 학습에서 뺍니다.
- 효력일이 있는 멸실 단지를 다시 `demolished`로 판정할 때 `--effective-date`를 빼면 효력일이 지워집니다(명령이 알려 줍니다).
- 다음 달부터 이 판정이 유지됩니다. `present`로 둔 단지는 새 말소 기록이 생길 때만 다시 판정합니다.

### 월간 대량확정보류 (`accept`)

`accept`와 `revert`는 `monthly-YYYYMMDD` 묶음만 받습니다. `daily-new-` 묶음의 보류와 정정은 위의 `resolve`를 사용합니다.

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py accept --batch monthly-20261201 --all --dry-run
```

`--all` 대신 단지 ID를 하나 이상 적을 수 있습니다. 그사이 판정이 바뀐 단지는 건너뛰고, 효력일 이후 거래가 있으면 `말소후거래` 보류가 됩니다.

> **다음 달 1일 전에 처리하세요.** 처리하지 않은 `대량확정보류` 단지는 다음 달에 다시 판정합니다. 그달의 확정 수가 한도 이하이면 **자동 반영됩니다.** 반영하면 안 되는 단지는 `resolve --existence present`로 정합니다.

반영 결과는 공개 API에 바로 보입니다.

## 되돌리기

```powershell
docker compose --profile updates exec updater python lifecycle_admin.py revert --batch monthly-20261201 --complex "<complex_id>" --dry-run
```

`--complex`를 빼면 그 묶음이 바꾼 모든 단지를 되돌립니다. 묶음 직전의 확정 판정으로 정정합니다.

- 직전 확정이 없던 단지(새 단지)는 알리기만 합니다. 잘못 멸실 처리됐으면 `resolve --existence present`를 씁니다.
- `accept`나 `resolve`로 넣은 판정, 묶음 뒤에 다시 바뀐 단지는 건너뜁니다. `resolve`로 바로잡습니다.
- 지문은 되돌리지 않습니다. 다음 달이 지금 대장 기록으로 다시 비교합니다.
- 큰 사고는 1단계의 백업 폴더로 복원합니다([백업과 복원](backup.md)의 복원 절차).

## 문제가 생겼을 때

| 로그·상태 | 뜻 | 조치 |
| :--- | :--- | :--- |
| `lifecycle:collecting` | 수집이 덜 끝남 | 실패 종료 30분 후 다시 시도합니다. 3회째에도 미완이면 부분 발행 없이 다음 날 02:00에 재개합니다 |
| `collecting`인데 재시도가 끝남 | 당일 소진 또는 중단 | `remaining_calls`, `last_error`와 단계별 재시도 시각을 확인합니다. 월별 `attempts`는 누적 관측값입니다 |
| `judged` | 묶음은 만들었고 반영이 남음 | 기존 묶음 반영만 재개합니다. `applied`·`disabled`는 건너뜁니다 |
| `lifecycle:reference`, `lifecycle:key` | 기준 자료나 인증키가 없음 | 당일 반복 호출을 중단합니다. 기준 자료 마운트와 `.env`를 확인합니다 |
| `lifecycle:locked` | 다른 판정이 실행 중 | 끝난 뒤 다시 실행 |
| `lifecycle:month-changed` | 월말에 수집하다 달이 바뀜 | 새 달의 실행이 판정합니다 |
| `Lifecycle ...: rejected` | 묶음 파일이 손상됨 | 묶음은 반영되지 않습니다. 원인을 확인해야 합니다 |
| 메모리 부족이나 읽어 둔 파일이 의심됨 | 파일 한 번 읽기 문제 | `.env`에 `JIPFIT_LIFECYCLE_READ_ONCE=0`을 넣고 updater만 다시 올립니다(아래). 판정 결과는 같고 느려집니다 |
| `HTTP 429`가 많고 속도가 자주 내려감 | API의 초당 한도보다 빠름 | `.env`에서 `JIPFIT_LIFECYCLE_RATE`를 낮추고(예: `1`) updater만 다시 올립니다 |
| 수집이 늘 90분을 넘음 | 속도에 비해 조회가 많음 | 429가 거의 없으면 `JIPFIT_LIFECYCLE_RATE`를 올립니다(예: `3`). 그대로 두고 다음 시도에 맡겨도 됩니다 |

- 응답 형식 오류 원문은 인증키를 가린 채 `monthly/<YYYY-MM>/format_errors/`에 남습니다.
- **일간·월간 판정 중에는 `import-reference`를 하지 않습니다.** 실행은 한 번 읽은 기준 자료를 다시 확인하지 않습니다.

### 파일 한 번 읽기 끄기

`.env`에 `JIPFIT_LIFECYCLE_READ_ONCE=0`을 넣고 updater만 다시 올립니다(05:30~07:30 KST는 피함). 되돌릴 때는 그 줄을 지우고 같은 명령을 실행합니다.

```powershell
docker compose --profile updates up -d --no-deps updater
```

수동 실행 한 번만 끄려면 다시 올리지 않고 `exec` 뒤에 `-e JIPFIT_LIFECYCLE_READ_ONCE=0`을 붙입니다.

```powershell
docker compose --profile updates exec -e JIPFIT_LIFECYCLE_READ_ONCE=0 updater python lifecycle_admin.py run --dry-run
```
