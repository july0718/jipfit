# 집핏 운영·작동 흐름 안내

> 기준: 2026-12-03, `main` d9358bd(backend 전체 병합: 평형 수집·모델 실험실·CI 정비·구별 잠금·예측 성능·감사 1~4차 반영). 이 문서는 전체 흐름을 한눈에 보는 안내서입니다. 세부 절차는 끝의 [관련 문서](#관련-문서)를 따릅니다.
> 예측 성능 화면과 과거 검증은 [예측 성능 화면 운영 안내](forecast-performance.md), 모델 후보 비교·교체·되돌리기는 [모델 승격 안내](model-promotion.md)를 따릅니다.

## 한 줄 요약

> 공공 데이터를 매일 모아 운영 PC의 DB에 쌓고, 그걸로 가격 전망을 계산해, Cloudflare Pages 화면에서 보여 줍니다.

모든 흐름의 중심은 **운영 PC의 PostgreSQL**입니다. 수집은 DB에 쓰고, 서비스는 DB를 읽습니다. 화면(Pages)과 데이터(운영 PC)는 분리되어 있어서, 운영 PC에 문제가 생겨도 사이트는 열리고 데이터 부분만 오류를 보여 줍니다.

```text
            ┌──────────── ① 모은다 (자동, 06:00) ───────────┐
공공 데이터 ─┤                                               ├─► DB ─► ③ 보여준다 ─► 사용자
            └──── ② 다듬는다 (입력 계산 · 멸실 판정) ────────┘
                              ▲
                    ④ 사람이 관리한다 (배포 · 점검 · 보류 처리 · 백업)
```

## 구성 요소

| 위치 | 구성 | 역할 |
| :--- | :--- | :--- |
| 운영 PC · Docker Compose | `db` (PostgreSQL 18) | 단지·면적군·거래·모델 입력·시설·계정·생애주기. 호스트 `127.0.0.1:55432` → 컨테이너 `5432` |
| | `api` (FastAPI, `:8000`) | 조회·예측·계정 API. 시작할 때 모델을 메모리에 올림 |
| | `web` (Nginx, `127.0.0.1:5173`) | 운영 PC에서 보는 로컬 화면 |
| | `updater` (`refresh.py`) | 일간·월간 자동 갱신. `--profile updates`로 띄움 |
| | `tunnel` (cloudflared) | Pages Worker → `api:8000` 연결. `-f compose.pages.yaml`로 띄움 |
| Cloudflare Pages | 정적 파일 + Pages Worker | React 화면, 오차 요약 JSON, `/api/*` 전달 |
| GitHub | Actions | `main` 병합 시 프런트만 Pages에 배포 |

`deployment/alternatives/caddy/compose.deploy.yaml`의 Caddy gateway(80/443으로 직접 공개)는 대안 구성이며 현재 쓰지 않습니다.

## ① 모은다: 바깥 데이터를 DB로

updater 안에서 두 개의 시계가 돌아갑니다. 회차마다 실행 기록을 DB(`refresh_worker_attempts`)에 남기므로, 재시작해도 같은 회차를 두 번 돌리지 않습니다.

### 매일 06:00 KST

| 출처 | 가져오는 것 | 들어가는 곳 |
| :--- | :--- | :--- |
| 국토부 실거래 API | 25개 구 아파트 매매 | `trades`, `complexes`, `area_groups` |
| 한국은행, 한국부동산원 | 기준금리, 구별 매매가격지수(`ECOS_API_KEY`, `KOSIS_API_KEY`, 필수) | 모델 입력 계산(②-2) |
| 한국은행 ECOS | 주담대 금리(하루 한 번) | 모델 입력의 실험용 피처(현행 모델은 쓰지 않음) |
| 네이버 지오코딩 | 좌표 없는 단지의 위도·경도 | `complexes` |
| `verified-metadata/new-*.json` | 운영자가 승인한 개별 수정 | `complexes` |
| 건축HUB 전유공용면적 | 최근 거래가 들어온 단지의 공급면적·평형 | `complex_unit_types`, `complex_supply_checks` |

- 최근 4개 계약월(`M-3 … M`)을 매일 다시 받습니다. 신고 기한과 뒤늦은 정정·취소 때문에 최근 몇 달은 계속 바뀝니다.
- 구마다 하루 한 달씩 과거월을 2006년까지 거슬러 다시 확인합니다.
- 처음 수집하는 구는 19개월 전부터, 며칠 쉬었으면 마지막 성공 시점부터 따라잡습니다.
- 실거래에 처음 보는 단지가 나오면 기존 단지의 별칭인지 먼저 보고, 아니면 새 ID로 등록합니다. 삭제한 단지 ID(`complex_exclusions`)는 다시 등록하지 않습니다.
- 이어서 남은 생애주기 묶음을 반영하고, 새 거래가 들어온 단지의 공급면적·평형을 받은 뒤(`JIPFIT_SUPPLY_MINUTES`, 기본 20분 한도), 단지별 시설(가까운 역·학교·생활시설)을 다시 계산합니다.
- 끝으로 그 달의 예측을 실시간 추적용으로 저장하고(`forecast_snapshots`), 결과가 확정된 지난 예측을 한 번 채점합니다(`forecast_outcomes`). 실패하면 `forecast:snapshot`·`forecast:outcomes`로 일간 재시도에 들어갑니다.

### 매월 1일 06:00 KST

| 순서 | 출처 | 처리 |
| :--- | :--- | :--- |
| 1 | K-apt | 이름·주소·준공연도를 DB와 비교해 **변경 후보로만 기록**. 실제 수정은 운영자 승인 파일로 |
| 2 | `verified-metadata/YYYY-MM.json` | 이번 달까지의 검증 파일 전체 반영 |
| 3 | 서울 열린데이터(공동주택·대규모점포·병원·주요 공원), NEIS(학교·학원), T-data(지하철역) | 시설 원자료 갱신. 새 자료가 기존의 70% 미만이면 교체 보류. 생활시설 주소는 `facility_geocode` 캐시를 먼저 쓰고 새 주소만 네이버 지오코딩([주변 생활시설 갱신](nearby-refresh.md)) |
| 4 | 서울 열린데이터(정비사업 현황) | 정비사업 스냅샷(`redevelopment_projects`·`redevelopment_project_snapshots`). 키 없으면 건너뜀 |
| 5 | 건축HUB 대장 API 등 | 단지 생애주기 판정(②-4). `JIPFIT_LIFECYCLE_AUTO=1`일 때 |

### 실패하면

| 구분 | 재시도 | 그래도 실패하면 |
| :--- | :--- | :--- |
| 일간 | 10분 간격 3회 | 다음 날 06:00. 빠진 범위까지 따라잡음 |
| 월간 | 30분 간격 3회 | 다음 달 1일 |
| 승인 파일이 실제 거래와 충돌 | 1·3·7일, 이후 14일 간격 | `refresh_approval_failures`에 남기고 계속 재확인 |

한 구가 실패해도 다른 구는 계속 진행하고, 완료한 구·월은 체크포인트로 건너뜁니다. 거래는 받았는데 입력 게시만 실패하면 게시만 다시 시도합니다.

## ② 다듬는다: 원자료를 쓸 수 있는 상태로

```text
②-1 거래 정제 (매일) ─► ②-2 예측 입력 생성 (매일) ─► ②-3 예측 모델 (요청마다 계산)
                              ▲
②-4 단지 생애주기 (매월) ─────┘ 멸실 이후 거래를 입력에서 제외
```

### ②-1 거래 정제

- 주소·지번·이름으로 단지 ID를 정합니다. 애매하면 결정하지 않고 `refresh_identity_pending`에 남깁니다.
- 전용면적을 5㎡ 단위 면적군으로 묶습니다.
- 어제의 DB와 오늘 받은 자료를 대조합니다. 새 거래는 추가, 취소는 표시(삭제하지 않음), 정정은 원본을 `trade_revisions`에 보관한 뒤 교체, 같은 거래가 여러 건이면 건수를 유지합니다.

### ②-2 예측 입력 생성

- 기준월 M에 대해 `M-19 … M-2`(18개월)의 거래를 씁니다. 취소 거래와 학습 제외 거래는 뺍니다.
- 금리와 구별 지수는 실제 공표 시점에 맞춰 붙여 미래 정보가 섞이지 않게 합니다.
- 단위면적 중위가격, 거래량, 모멘텀, 변동성, 준공 후 경과월, 계절성, 거시지표 변화를 만듭니다.
- 최근 6개월로 기준가격을 구할 수 있고 최근 12개월 거래가 3건 이상인 면적군만 예측 대상입니다.
- 구·기준월 단위로 `model_inputs`를 교체합니다.

### ②-3 예측 모델

- 서울 25개 구 통합 HGB 모델 하나(`backend/joint_model.joblib`)가 3·6·12개월을 하나의 성장 곡선으로 함께 계산합니다.
- 화면의 전망은 사용자가 볼 때마다 계산합니다. DB에 저장하는 것은 일간 작업이 남기는 실시간 추적 기록뿐입니다.
- `JIPFIT_INDEXED_REFERENCE=1`이면 구별 지수로 시점을 보정한 기준가를 씁니다.
- 학습은 운영 중에 일어나지 않습니다. 사람이 `model_lab`(패널 내보내기 → 후보 학습 → 회차 비교)으로 후보를 만들고 평가합니다. `train_seoul.py`는 DB에서 바로 학습하는 기존 도구로, 과거 검증 모델(2025-04) 재현에 씁니다.
- 차트의 오차 음영은 2025-04~09 과거 검증 결과입니다. MAE는 3개월 7.63%p, 6개월 10.83%p, 12개월 15.54%p입니다.

### ②-4 단지 생애주기 (멸실·재건축)

| 판정 | 뜻 | 반영 |
| :--- | :--- | :--- |
| 존치 | 현재 건물이 확인됨 | 변화 없음 |
| 멸실 확정 | 대장 근거로 철거 확인 | 지도 마커 숨김. 기존 ID와 거래는 남겨 조회 가능 |
| 보류 | 근거 부족·충돌 | 현재 상태 유지, 운영자 확인 |

- 매월 모든 단지를 지번 단위로 확인합니다. 지번별 근거 "지문"을 지난달과 비교합니다.
- 최근 거래가 없거나 K-apt 목록에서 빠졌다는 사실만으로는 멸실로 판정하지 않습니다.
- 재건축으로 생긴 새 단지는 별도 ID입니다. 일간 갱신이 등록하고, 월간 판정은 기존 ID끼리 연결만 합니다.
- 안전장치: 새 자동 멸실 확정이 한 달에 20건(`JIPFIT_LIFECYCLE_MAX_AUTO`)을 넘으면 전부 보류로 돌립니다. 멸실 시점 이후 정상 거래가 있으면 보류로 돌립니다.
- 판정 단계(`lifecycle_check/stage.py`의 `run_month`)가 결과 묶음을 `lifecycle-data/batches/`에 쓰고, 같은 작업에서 바로 `apply_inbox`로 DB에 반영합니다. 반영이 끝나지 않은 묶음은 다음 일간 작업이 이어서 반영합니다.
- 멸실 이후 거래가 학습 제외로 지정되고 현재 입력 창에 걸리면 다음 일간 작업이 모델 입력을 다시 게시합니다.

## ③ 보여준다: DB를 사용자에게

### 요청 경로

```text
브라우저
  ├─ 화면 파일(HTML·JS·CSS·오차 JSON) ─► Cloudflare Pages가 바로 응답
  ├─ 지도 타일 ─► 네이버 지도 서버에서 직접
  └─ /api/* ─► Pages Worker ─► Quick Tunnel ─► 운영 PC FastAPI ─► PostgreSQL
```

Pages Worker는 `frontend/_worker.js`의 `methods` 목록에 있는 경로·메서드만 통과시키고, POST는 집핏 화면에서 온 요청인지(`X-Jipfit-Action`, 출처) 확인하며, 집핏 세션 쿠키 하나만 전달합니다.

### 화면과 데이터 로딩

| 시점 | 요청 | 화면 |
| :--- | :--- | :--- |
| 처음 열 때 | `/api/districts` | 25개 구 목록·경계 |
| 구를 볼 때 | `/api/complexes`, `/api/facilities` | 지도 마커(최근 실거래가), 목록, 필터·정렬. 받은 구는 브라우저에 보관 |
| 단지를 고를 때 | `/api/complex`, `/api/trades`, `/api/predict` | 상세, 거래 내역(취소 포함), 차트(실거래·전망·오차 음영) |
| 로그인 후 | `/api/account/*` | 관심 단지, 비교 조합, 메모, 갱신 알림(화면 안 알림) |

- 지도는 보이는 영역의 마커만 그리고(20·100·전체), 많으면 묶어 보여 줍니다. 멸실 확정 단지와 좌표 없는 단지는 빠집니다.
- 비교는 최대 4개 단지까지 합니다.
- 모든 API 응답은 `no-store`라서 새벽에 갱신된 데이터가 바로 보입니다.
- 회원가입·비밀번호 재설정 메일은 `.env`의 `SMTP_*`로 보냅니다.

### 장애 시 사용자 화면

| 상황 | 표시 |
| :--- | :--- |
| 운영 PC 꺼짐, 터널 끊김 | "집핏 서버 연결을 확인해 주세요" (503) |
| 터널 주소가 바뀌었는데 Pages 설정은 그대로 | "예측 서버 대신 다른 응답을 받았습니다" (502) |
| Pages `API_ORIGIN` 누락 | "API_ORIGIN 설정을 확인해 주세요" (503) |
| 예측 입력이 없는 면적군 | 거래는 보이고 전망만 "예측 불가" |

## ④ 사람이 관리한다

자동은 확실한 것만 처리하고 애매한 것은 보류로 남깁니다. 운영자의 일은 대부분 이 보류를 정리하는 것입니다.

### 운영자 달력

```text
매일 06:00   [자동] 일간 갱신 ─► (선택) 로그 확인
매달 1일     [자동] 월간 판정 ─► 결과 확인 ─► 백업
매달 중      [사람] 보류 처리 (accept는 반드시 다음 달 1일 전)
수시         [사람] 코드 배포·재빌드 (05:30~07:30 KST 피함) · 터널 주소 확인
가끔         [사람] 모델 후보 학습·비교·승격 (모델 승격 안내)
```

### 보류 대기열

| 대기열 | 쌓이는 것 | 처리 |
| :--- | :--- | :--- |
| 생애주기 보류 | 멸실 여부가 애매한 단지 | `lifecycle_admin.py holds` → `resolve`·`accept`·`revert` ([월간 판정 운영 안내](lifecycle-monthly.md)) |
| 단지 식별 보류 | 기존 단지인지 새 단지인지 애매한 원천 ID | `refresh_identity_pending` 확인 → 결정 테이블에 기록 (README 5단계) |
| 거래 누락·정정 보류 | 국토부에서 사라지거나 바뀐 거래 | `refresh_missing_trades` 확인 → 실제 삭제일 때만 승인 |
| K-apt 기본정보 후보 | 이름·주소·준공연도 변경 후보 | `complex_metadata_candidates` 확인 → `verified-metadata/`에 JSON 작성 |

`accept`로 처리하지 않은 대량확정보류 단지는 다음 달에 다시 판정되고, 그달 확정 수가 한도 이하면 그대로 자동 반영됩니다.

### 배포와 재빌드

```text
코드 수정 → backend 브랜치 → PR → main 병합
                                   ├─► 프런트: Actions가 Pages에 자동 배포
                                   └─► 백엔드·모델: 운영 PC에서 api·updater 이미지 재빌드
```

- 운영 모델 파일은 api 이미지 안에 복사되므로 모델을 바꿔도 재빌드가 필요합니다.
- 재빌드는 05:30~07:30 KST와 매달 1일 월간 판정 중을 피하고, 그 전에 백업합니다.
- `.env`만 바꿨다면 해당 컨테이너만 다시 올립니다.

### 공개 연결 유지

터널 컨테이너를 다시 만들면 Quick Tunnel 주소가 바뀔 수 있습니다.

1. 터널 로그에서 새 `https://…trycloudflare.com` 주소를 확인합니다(`operations\check-pages.ps1`이 도와줌).
2. Cloudflare Pages → Settings → Variables and Secrets → Production `API_ORIGIN`을 바꿉니다.
3. `deploy-pages.yml`을 다시 실행하고 `python operations\verify_public.py`로 확인합니다.

고정 도메인 터널로 바꾸면 이 작업이 사라집니다(README 권고).

### 백업과 복원

`operations\backup.ps1`이 DB 전체 덤프(계정 포함), `lifecycle-data/`, `verified-metadata/`, `.env`를 날짜별 폴더 하나에 묶습니다. 월간 판정 중에는 시작하지 않고, 모든 단계가 성공해야 `.partial` 표시가 빠집니다. 복원할 때는 **같은 백업 폴더의 덤프와 `lifecycle-data/`를 함께** 씁니다. 자세한 순서는 [백업과 복원](backup.md)을 따릅니다.

### 모델 관리

- 후보는 `model_lab.export_panel`로 만든 패널에서 `model_lab.train_candidate`로 학습하고, `model_lab.compare_models`가 평가 회차(F2021~F2025) 합격 기준으로 판정합니다. 운영 파일 경로로는 출력하지 않습니다.
- 합격한 후보만 `model_lab.promote_model`이 운영 모델(`joint_model.joblib`, `model_manifest.json`)과 교체하고, 물러난 모델은 `backend/model_archive/`에 남깁니다. `--rollback`이 직전 모델로 되돌립니다. 커밋과 api·updater 재빌드는 사람이 합니다.
- 과거 검증(`evaluate_seoul_holdout.py`)과 예측 성능 화면 가져오기는 [예측 성능 화면 운영 안내](forecast-performance.md), 교체 절차는 [모델 승격 안내](model-promotion.md)를 따릅니다(README 28번).

## 데이터가 있는 곳

| 데이터 | 위치 | 비고 |
| :--- | :--- | :--- |
| 단지·거래·모델 입력·시설·계정·생애주기 | 운영 PC Docker 볼륨 `jipfit_pg` | API로 조회 |
| 생애주기 기준 자료·월별 캐시·결과 묶음·보고서 | 운영 PC `lifecycle-data/` (약 609MB) | Git 제외 |
| 검증 메타데이터 수신함 | 운영 PC `verified-metadata/` | Git 제외 |
| 운영 모델, 평가 감사 자료 | 저장소 `backend/` → api 이미지에 복사 | 바꾸면 재빌드 |
| 물러난 운영 모델 | 저장소 `backend/model_archive/` | 롤백 원천이므로 Git에 커밋 |
| 평가 개별 결과 | 운영 PC `backend/holdout-output/`, `backend/pilot_cache/` | Git 제외 |
| 백업 | 저장소 옆 `jipfit-backups\` | `.env`·계정 포함, 공유 금지 |
| 브라우저가 받는 파일 | Cloudflare Pages | 화면 파일과 오차 요약 JSON뿐 |

## 전체 구조도

```mermaid
flowchart TB
    user["사용자 브라우저"]

    subgraph cf["Cloudflare Pages"]
        worker["Pages Worker<br/>요청 경로·메서드 검사"]
        assets["정적 파일<br/>React 앱 · CSS · 서울 홀드아웃 오차 JSON"]
        worker -->|"화면·정적 JSON"| assets
    end

    subgraph pc["운영 PC · Docker Compose"]
        tunnel["cloudflared 터널 · -f compose.pages.yaml 필요<br/>Quick Tunnel(trycloudflare.com)<br/>재생성 시 주소가 바뀌면 → Pages의 API_ORIGIN 수정 후 재배포"]
        api["FastAPI · api:8000<br/>단지 · 시설 · 거래 · 예측 · 계정"]
        model["운영 모델 · 서울 통합 HGB<br/>backend/joint_model.joblib"]
        db[("PostgreSQL 18 · db:5432<br/>호스트 127.0.0.1:55432 → 컨테이너 5432<br/>단지 · 면적군 · 거래 · 모델 입력 · 시설 · 계정 · 생애주기")]
        web["로컬 Nginx · web:80<br/>127.0.0.1:5173"]
        caddy["Caddy gateway · 80/443<br/>Pages 대신 직접 공개하는 대안 · 현재 미가동"]:::alternative

        subgraph updater["updater · refresh.py · --profile updates 필요"]
            daily["일간 작업 · 매일 06:00 KST<br/>① 거래 대조·모델 입력 생성 (금리·지수·주담대 금리 수집 포함)<br/>② 좌표 보완<br/>③ 검증 메타데이터 new-*.json 반영<br/>④ 생애주기 배치 반영<br/>⑤ 공급면적·평형 수집<br/>⑥ 단지별 시설 재계산<br/>⑦ 그 달 예측 저장 (실시간 추적)<br/>⑧ 확정된 예측 결과 채점"]
            inbox["묶음 반영 · lifecycle_inbox.apply_inbox<br/>월간 판정 직후 + 일간 ④에서 남은 묶음 재시도"]

            monthly["월간 작업 · 매월 1일 06:00 KST<br/>① K-apt 기본정보 점검<br/>(이 단계의 생애주기 연결은 비어 있음)<br/>② 검증 메타데이터 반영<br/>③ 시설 공공자료 갱신<br/>④ 정비사업 스냅샷 (SEOUL_DATA_API_KEY 없으면 건너뜀)"]
            monthstep["월간 작업 ⑤ · run_lifecycle_month"]
            judge["월간 자동 판정<br/>lifecycle_check · stage.run_month → monthly.py 판정 규칙<br/>존치 · 멸실 확정 · 보류<br/>결과 묶음 생성 후 apply_inbox로 즉시 반영"]

            daily -->|"④ 미반영 묶음 재시도"| inbox
            monthly -->|"③·④ 시도 후"| monthstep
            monthstep -->|"JIPFIT_LIFECYCLE_AUTO=1일 때<br/>신규 자동 멸실 확정 한도 기본 20건 (MAX_AUTO)"| judge
            judge -->|"작성 직후 즉시 apply_inbox"| inbox
        end

        subgraph folders["운영 PC 로컬 폴더 · updater 마운트"]
            verified["verified-metadata/ → /metadata<br/>읽기 전용"]
            subgraph lifeData["lifecycle-data/ → /lifecycle-data"]
                batches["batches/ · 결과 묶음"]
                cache["monthly/ · 월별 수집 캐시"]
                reports["reports/ · 판정 보고서"]
                reference["reference/ · 판정용 원자료 캐시<br/>읽기 전용"]
            end
        end

        subgraph offline["오프라인 모델 학습·평가"]
            train["model_lab 패널·후보 학습·회차 비교<br/>(train_seoul.py · 과거 검증 모델 재현)"]
            candidate["새 후보 모델 · 지정한 .joblib 경로"]
            evaluate["evaluate_seoul_holdout.py"]
            aggregate["평가 출력 · 집계 JSON"]
            publicref["frontend/public/metadata/<br/>seoul-forecast-reference.json"]
            train -.-> candidate
            candidate -.->|"2025-04 기준 검증 모델"| evaluate
            evaluate -.-> aggregate
            aggregate -.->|"결과 검토 후 집계본 복사"| publicref
        end
    end

    subgraph sources["외부 원자료"]
        trade["국토부 실거래 · 한국은행 기준금리·ECOS 주담대 금리<br/>한국부동산원 지수 · 네이버 지오코딩<br/>건축HUB 전유공용면적(평형)"]
        facility["K-apt · 서울 열린데이터(공동주택)<br/>NEIS 학교 · T-data 지하철역"]
        registers["건축HUB 건축물대장 · 폐쇄말소대장<br/>해체·멸실 신고 · 거래 상세<br/>K-apt는 기준 자료 캐시에서 참조"]
    end

    verifier["단지 존치 검증기<br/>jipfit_lifecycle · 별도 저장소"]
    git["GitHub Actions<br/>deploy-pages.yml: main 푸시 또는 수동 배포<br/>feature19-checks.yml: PR 시 테스트(배포 무관)"]

    user -->|"공개 사이트 접속"| worker
    worker -->|"/api/* · HTTPS API_ORIGIN"| tunnel
    tunnel -->|"HTTP"| api
    user -.->|"운영 PC에서 로컬 접속"| web
    user -.->|"자체 도메인 배포 시"| caddy
    caddy -.->|"web:80"| web
    web -->|"/api/*"| api
    api -->|"조회 · 계정 변경"| db
    api -->|"시작 시 로드 · 요청 시 추론"| model

    trade --> daily
    facility --> monthly
    registers --> judge
    verified -->|"new-*.json만"| daily
    verified -->|"전체 반영: 해당 월까지의 월별 파일 + new-*.json"| monthly
    verifier -.->|"전환 시 1회 · lifecycle_admin.py import-reference"| reference
    reference --> judge
    cache <-->|"수집·재개"| judge
    judge -->|"결과 묶음 작성"| batches
    judge -->|"보고서 작성"| reports
    batches --> inbox

    daily -->|"거래 · 모델 입력 · 좌표 · 시설 결과 · 예측 기록"| db
    monthly -->|"검증 메타데이터 · 시설 원자료"| db
    db -.->|"단지·거래·지문 읽기 (읽기 전용 트랜잭션)"| judge
    judge -->|"월간 진행 기록 · 묶음 이름"| db
    inbox -->|"판정 이력 · 현재 상태 · 학습 제외"| db

    db -.->|"학습용 거래 조회"| train
    publicref -.->|"저장소 집계본 검증·복사"| git
    git -->|"deploy-pages.yml · 프런트 빌드 및 배포"| cf

    classDef alternative fill:#f3f4f6,stroke:#808080,color:#444444,stroke-dasharray:5 4;
```

이 구조도는 자동으로 도는 흐름만 그렸습니다. 운영자 명령, 모델 교체, 백업, DB 스키마 준비, 브라우저의 네이버 지도 직접 호출은 위 본문에 정리했습니다.

## 관련 문서

| 문서 | 내용 |
| :--- | :--- |
| [README.md](../README.md) | 기능 표, 설치·갱신·공개 배포 절차, 보류 조회·승인 방법 |
| [lifecycle-monthly.md](lifecycle-monthly.md) | 월간 멸실 판정 전환·매달 확인·보류 처리·되돌리기·문제 대응 |
| [nearby-refresh.md](nearby-refresh.md) | 주변 생활시설 출처표·수동 갱신·배포 영향·배포 직후 sync와 확인 명령 |
| [backup.md](backup.md) | 백업과 복원 |
| [forecast-performance.md](forecast-performance.md) | 예측 성능 화면, 과거 검증과 가져오기 |
| [model-promotion.md](model-promotion.md) | 새 데이터 최초 준비, 모델 후보 비교·승격·되돌리기 |
| [feature19-forecast-reference.md](../development/feature19-forecast-reference.md) | 서울 홀드아웃 오차 참고범위 |
| [backend/facilities_seed/README.md](../backend/facilities_seed/README.md) | 시설 자료 초기 적재와 갱신 |
