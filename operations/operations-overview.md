# 집핏 운영·작동 흐름 안내

> 기준: 2026-12-18, `backend`의 Named Tunnel 운영 정리 반영. 이 문서는 전체 흐름을 한눈에 보는 안내서입니다. 세부 절차는 끝의 [관련 문서](#관련-문서)를 따릅니다.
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
| | `tunnel-named` (cloudflared) | Pages Worker → `https://api.jipfit.dev` → `api:8000` 연결. `-f compose.named-tunnel.yaml`로 띄움 |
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
  └─ /api/* ─► Pages Worker ─► https://api.jipfit.dev
                                   ─► Cloudflare Named Tunnel ─► api:8000 ─► PostgreSQL
```

Pages Worker는 `frontend/_worker.js`의 `methods` 목록에 있는 경로·메서드만 통과시키고, POST는 집핏 화면에서 온 요청인지(`X-Jipfit-Action`, 출처) 확인하며, 집핏 세션 쿠키 하나만 전달합니다. 이 검사는 **Pages Worker를 경유한 요청에만** 적용됩니다. `https://api.jipfit.dev`로 직접 보낸 요청은 Worker를 지나지 않으므로 이 허용 목록과 출처 검사를 우회합니다. FastAPI 자체의 세션 인증과 `X-Jipfit-Action` 요구는 직접 요청에도 별도로 적용됩니다. Worker를 보안 경계로 간주하지 않으며, Cloudflare Access나 서비스 토큰은 아직 적용하지 않은 별도 개선안입니다.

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
| 운영 PC 꺼짐, Named Tunnel 끊김 | "집핏 서버 연결을 확인해 주세요" (503) |
| 잘못된 고정 API 경로·DNS 또는 API가 아닌 응답 | "예측 서버 대신 다른 응답을 받았습니다" (502) |
| Pages `API_ORIGIN` 누락·잘못된 값 | "API_ORIGIN 설정을 확인해 주세요" (503) |
| Pages Worker 허용 목록에 없는 경로·메서드 | "지원하지 않는 요청입니다." (404) / "지원하지 않는 메서드입니다." (405) |
| 예측 입력이 없는 면적군 | 거래는 보이고 전망만 "예측 불가" |

## ④ 사람이 관리한다

자동은 확실한 것만 처리하고 애매한 것은 보류로 남깁니다. 운영자의 일은 대부분 이 보류를 정리하는 것입니다.

### 운영자 달력

```text
매일 06:00   [자동] 일간 갱신 ─► (선택) 로그 확인
매달 1일     [자동] 월간 판정 ─► 결과 확인 ─► 백업
매달 중      [사람] 보류 처리 (accept는 반드시 다음 달 1일 전)
수시         [사람] 코드 배포·재빌드 (05:30~07:30 KST 피함) · Named Tunnel Healthy 확인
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

현재 공개 운영은 **Cloudflare Pages 유지 + Cloudflare Named Tunnel**입니다. 공개 프런트엔드는 `https://jipfit-48v.pages.dev`, 고정 API 주소는 `https://api.jipfit.dev`이며, Pages Production의 `API_ORIGIN`도 `https://api.jipfit.dev`입니다.

**PC 재부팅이나 Named Tunnel 재시작만으로는 `API_ORIGIN`을 바꾸거나 Pages를 다시 배포하지 않습니다.** Pages 배포는 화면·Worker 코드를 바꿨을 때만 `main` 푸시 또는 `deploy-pages.yml`로 합니다. 고정 호스트의 Cloudflare DNS·터널 공개 호스트 이름·`.env`의 터널 토큰은 그대로 두면 됩니다.

> **직접 API 접근 주의:** `https://api.jipfit.dev/api/account`에 Worker를 거치지 않고 접근하면 게스트 JSON이 200으로 응답합니다. Pages Worker의 경로·메서드 허용 목록과 출처 검사는 `jipfit-48v.pages.dev`를 거칠 때만 적용됩니다. 이는 알려진 현재 상태이며, 이 문서의 Named Tunnel 전환 작업에서 Access·서비스 토큰·백엔드 인증 구조를 바꾸지 않았습니다. `check-pages.ps1`도 직접 접근 가능할 때 경고합니다.

#### 확정 구조와 서비스

```text
사용자 → https://jipfit-48v.pages.dev
       → Cloudflare Pages(정적 파일) + Pages Worker(/api/* 허용 목록)
       → https://api.jipfit.dev
       → Cloudflare Named Tunnel
       → Docker Compose의 api:8000
       → PostgreSQL(db:5432)
```

운영 서비스는 `db`, `api`, `web`, `updater`, `tunnel-named`의 다섯 개입니다. `web`은 운영 PC에서만 `http://127.0.0.1:5173`으로 보는 로컬 화면이고, 공개 사용자 요청은 `api.jipfit.dev`를 거칩니다. `updater`는 `--profile updates`에서만 기동합니다. `tunnel-named`는 `compose.named-tunnel.yaml`을 함께 지정할 때만 Compose에 포함됩니다.

- 기본 `compose.yaml`만 쓰는 내부 DB·updater·시설 갱신 작업에는 터널 파일을 붙이지 않습니다.
- 공개 운영 명령은 저장소 루트에서 `docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ...`로 실행합니다.
- `.env`의 `CLOUDFLARE_TUNNEL_TOKEN`은 운영 PC의 `tunnel-named`에만 필요합니다. Pages 배포용 Cloudflare API 토큰과 다른 자격 증명이며 서로 바꿔 쓰지 않습니다.
- `docker compose config` 전체 출력과 `docker inspect` 환경 변수는 토큰·키를 포함하므로 공유하거나 붙여 넣지 않습니다. 아래에서는 값을 출력하지 않는 `config --quiet`만 씁니다.

#### Named Tunnel 최초 설정(재구축할 때)

현재 운영 설정은 이미 완료된 상태입니다. 새 Cloudflare 계정·새 터널로 다시 구축하거나 새 PC에서 경로를 재현할 때만 다음 순서를 따릅니다. Cloudflare DNS·Pages·터널 설정을 이 저장소의 코드가 바꾸지는 않습니다.

1. Cloudflare에 `jipfit.dev` 도메인을 두고, 해당 계정에서 원격 관리형 Named Tunnel을 만듭니다. 이 Compose는 토큰 기반 `cloudflared tunnel ... run`을 쓰므로 로컬 인증서 파일이나 `cloudflared tunnel login`이 필요하지 않습니다. 이 터널 전용 토큰을 발급합니다. Pages 배포 토큰을 재사용하지 않습니다.
2. 터널의 공개 호스트 이름(Public Hostname)을 `api.jipfit.dev`로 추가하고 서비스 대상을 **`http://api:8000`**으로 둡니다. Cloudflare가 만드는 `api` DNS 레코드는 프록시 ON인 `<터널 ID>.cfargotunnel.com` CNAME이어야 합니다. 컨테이너 안에서 호스트의 `localhost:8000`은 API 컨테이너를 가리키지 않으므로 쓰지 않습니다.
3. 운영 PC의 `.env`에 `CLOUDFLARE_TUNNEL_TOKEN=<이 터널의 토큰>`을 넣습니다. 값은 `.env`에만 두고 Git·문서·채팅·스크린샷에 남기지 않습니다. `.env.example`에는 빈 값만 있습니다. 설정을 읽을 수 있는지 확인할 때는 값을 출력하지 않는 명령만 씁니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates config --quiet
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates config --services
   ```

   기대 서비스는 `db`, `api`, `web`, `updater`, `tunnel-named`입니다.
4. Cloudflare Pages 프로젝트의 **Production** 환경 변수 `API_ORIGIN`을 `https://api.jipfit.dev`로 둡니다. Worker는 HTTPS이면서 Pages 자신과 다른 host인 주소만 받습니다. Preview 환경은 별도로 확인합니다. 환경 변수 저장·변경은 다음 Pages 배포부터 적용되므로, 처음 값을 넣거나 값을 바꿀 때만 `deploy-pages.yml`로 Pages를 배포합니다. 이미 이 값으로 운영 중인 경우 재부팅·터널 기동 때문에 다시 배포하지 않습니다.
5. 이미지가 없는 첫 기동에만 한 번 빌드해 기동하고, 아래 점검을 통과한 뒤 공개합니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --build --wait
   pwsh -NoProfile -File .\operations\check-pages.ps1
   python operations\verify_public.py
   ```

#### PC 재부팅 후 Docker Desktop과 서비스 기동

1. Windows 로그인 후 **Docker Desktop을 실행**하고 엔진이 준비될 때까지 기다립니다. 창만 열린 상태가 아니라 `docker version --format "{{.Server.Version}}"`이 서버 버전을 출력해야 합니다.
2. PowerShell 7에서 저장소 루트(`compose.yaml`이 있는 `jipfit`)로 이동합니다. 평상시 재기동은 재빌드·재생성이 아니라 기존 컨테이너 기동입니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --no-recreate --wait
   ```

3. 전체 상태를 확인합니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ps -a --orphans --format "{{.Service}} {{.State}} {{.Health}}"
   ```

   활성 운영 서비스는 `db`·`api`·`web`·`updater`는 `running`이고 `db`·`api`·`web`은 `healthy`입니다. `tunnel-named`은 `running`입니다(별도 healthcheck 없음). 예전 Quick Tunnel의 `tunnel` 컨테이너가 `exited`로 남아 있으면 `--orphans`에 함께 보입니다. 중지된 구형 컨테이너는 서비스 경로가 아니지만, 새 `check-pages.ps1`은 이를 경고로 알립니다.
4. 공개 연결과 데이터 일치를 확인합니다.

   ```powershell
   pwsh -NoProfile -File .\operations\check-pages.ps1
   python operations\verify_public.py
   ```

   `check-pages.ps1`의 직접 API 공개 경고와 중지된 옛 `tunnel` 잔존 경고는 현재 알려진 상태입니다. 둘 다 오류가 아니라 운영자가 알아야 할 경고이며, 최종 `PASS`와 `verify_public.py` 성공까지 확인합니다.

기동 중 `--wait`가 실패하면 상태와 `db`·`api` 로그부터 봅니다. 재부팅만으로 터널 주소가 바뀌지 않으므로 `API_ORIGIN`을 고치거나 Pages를 다시 배포하지 않습니다.

#### 전체 서비스 상태와 로그 확인

```powershell
# 서비스 상태(중지·재시작·orphan까지). 환경 변수는 출력하지 않습니다.
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ps -a --orphans --format "{{.Service}} {{.State}} {{.Health}}"

# 로컬 API·고정 API·Pages·광진구 목록을 순서대로 읽기 전용 점검
pwsh -NoProfile -File .\operations\check-pages.ps1

# 공개 Pages와 로컬 web의 페이지·JSON 데이터 비교
python operations\verify_public.py

# 필요한 경우에만 원인별로 제한해 확인
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates logs --tail 100 api db
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates logs --tail 100 updater
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates logs --tail 100 --no-color tunnel-named
```

`check-pages.ps1`는 기본적으로 읽기 전용입니다. 로컬 FastAPI → Compose 상태·구형 `tunnel` 잔존 → 고정 API → updater 파일 해시 → Pages → 광진구 단지 목록 순서로 확인합니다. 로컬·중간 단계가 실패하면 그 뒤의 `PASS`는 출력하지 않으며, 예외 메시지에 토큰이나 응답 본문을 넣지 않습니다. updater 파일 해시는 줄바꿈을 포함한 작업 트리 파일과 컨테이너 파일을 비교해 일치 여부만 출력합니다.

#### Named Tunnel 단독 점검과 복구

`tunnel-named`가 중지된 경우에도 먼저 로컬 API와 상태를 읽기 전용으로 확인합니다. 원인이 터널만의 정지라면 **명시적으로** `-StartTunnel`을 붙입니다. 이 옵션은 중지된 기존 `tunnel-named`를 `--no-recreate --no-deps`로 기동하고, 실행 중이면 재생성하지 않습니다. 실제로 `-StartTunnel`을 자동으로 붙이는 일상 점검이나 예약 작업은 두지 않습니다.

```powershell
pwsh -NoProfile -File .\operations\check-pages.ps1
pwsh -NoProfile -File .\operations\check-pages.ps1 -StartTunnel
```

- `tunnel-named is not running (state: exited)` 또는 `(state: missing)`이고 로컬 API·Pages가 정상이면 위 `-StartTunnel`로 기동을 시도합니다.
- `restarting`·`paused` 등 다른 상태가 보이면 먼저 로그를 봅니다. `restarting`이 반복되면 토큰·네트워크·Cloudflare 터널 상태 문제일 수 있으므로 검사를 통과할 때까지 Pages 설정을 건드리지 않습니다.
- `docker compose ... restart tunnel-named` 또는 `-StartTunnel`은 컨테이너를 새로 만들지 않습니다. **토큰을 바꾼 경우에는 재시작만으로 새 환경이 들어가지 않으므로** 아래 토큰 항목의 `--force-recreate`를 씁니다. `--force-recreate`는 다른 서비스를 건드리지 않도록 `--no-deps tunnel-named`만 지정하고, 짧은 공개 중단이 생기므로 05:30~07:30 KST와 월간 판정 중은 피합니다.
- 구형 Quick Tunnel 컨테이너가 `running`·`restarting`·`paused`이면 스크립트는 `Legacy tunnel is still active`로 멈춥니다. 아래 명령으로 그 컨테이너의 이름을 확인해 **그 이름 하나만** `docker stop <옛 컨테이너 이름>`으로 중지한 뒤 다시 점검합니다. `tunnel-named`는 중지하지 않습니다. 스크립트는 구형 컨테이너를 자동으로 중지·삭제하지 않습니다.

  ```powershell
  docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ps -a --orphans --format "{{.Name}} {{.Service}} {{.State}}"
  ```

- 구형 `tunnel`이 `exited`·`created`·`dead`로만 남아 있으면 서비스 경로가 아니므로 경고만 하고 계속합니다. 컨테이너·볼륨 삭제(`down -v`, `rm -v`)는 이 점검의 범위가 아니며 별도 승인된 정리 작업에서만 합니다.

#### API는 정상인데 Pages만 비정상일 때

`check-pages.ps1`가 `Origin works. Check Pages Worker and Production API_ORIGIN=https://api.jipfit.dev.`로 실패하면 로컬 API와 고정 API는 응답하지만 Pages 경로가 실패한 것입니다.

1. Cloudflare Pages 프로젝트 `jipfit-48v`의 **Production** 환경 변수 `API_ORIGIN`이 정확히 `https://api.jipfit.dev`인지 확인합니다. 빠졌거나 `http://`이거나 이전 주소면 Worker가 503 또는 502를 냅니다.
2. 현재 Production 배포가 이 저장소의 최신 `main`과 Worker 허용 목록을 포함하는지 확인합니다. `/api/*`의 경로·메서드가 `frontend/_worker.js`에 없으면 Pages가 404/405를 냅니다.
3. 응답 상태만 읽기 전용으로 구분합니다. 본문·쿠키·토큰은 출력하지 않습니다.

   ```powershell
   curl.exe -sS -o NUL -w "Pages /api/account: %{http_code}\n" --max-time 20 https://jipfit-48v.pages.dev/api/account
   curl.exe -sS -o NUL -w "Origin /api/account: %{http_code}\n" --max-time 20 https://api.jipfit.dev/api/account
   ```

4. `API_ORIGIN`을 고치거나 Worker 코드를 반영할 때는 Pages 재배포가 필요합니다. GitHub Actions `deploy-pages.yml` 또는 `main` 푸시로 배포한 뒤 `check-pages.ps1`과 `verify_public.py`를 다시 실행합니다. **단순 PC 재부팅·Named Tunnel 재시작 때문이라면 이 재배포를 하지 않습니다.** 현재 정상 운영 중인 Pages 설정은 바꾸지 않습니다.
5. 브라우저에서 페이지만 열리고 API가 실패하면 `check-pages.ps1`의 Pages `/api/account` 결과를 우선 확인합니다. 정적 페이지 성공만으로 API 경로가 정상이라고 판단하지 않습니다.

#### 로컬 API는 정상인데 고정 API만 비정상일 때

`check-pages.ps1`가 로컬 API HTTP 200 뒤 `https://api.jipfit.dev/api/account`에서 실패하면 로컬 컨테이너보다 Pages Worker → Cloudflare → Tunnel → `api:8000` 구간을 먼저 봅니다. Pages까지 함께 실패한다면 아래 Cloudflare 확인을 먼저 하고, 로컬 API를 재시작하기 전에 로그를 읽습니다.

```powershell
# 1) 터널 컨테이너 상태와 로그
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ps -a --format "{{.Service}} {{.State}} {{.Health}}"
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates logs --tail 100 --no-color tunnel-named

# 2) 로컬 DNS가 Cloudflare 주소를 가리키는지 확인
Resolve-DnsName api.jipfit.dev -Type A

# 3) 정상이라면 로컬 API만 따로 읽기 전용 확인
Invoke-WebRequest http://127.0.0.1:8000/api/health -TimeoutSec 15 -SkipHttpErrorCheck
```

`api.jipfit.dev`가 Cloudflare 프록시 주소(예: `104.21.x.x`, `172.67.x.x`)로 풀려도 이것만으로 터널 연결이 정상이라는 증거는 아닙니다. Cloudflare 대시보드에서 해당 존의 `api` 프록시 DNS 레코드, 터널의 연결 상태, 터널의 공개 호스트 이름 `api.jipfit.dev` → `http://api:8000` 경로를 함께 확인합니다. `Resolve-DnsName`에서는 프록시 때문에 CNAME 원본이 보이지 않을 수 있습니다.

- Cloudflare 화면에서 터널이 정상/연결됨이 아니거나 로컬 `tunnel-named` 로그에 자격 증명·연결 오류가 있으면 토큰 항목을 따릅니다. 공개 호스트 이름이나 서비스 포트가 바뀌었으면 Cloudflare에서 `http://api:8000`으로 되돌립니다.
- `tunnel-named`가 `running`인데도 고정 API만 실패하면 로컬 API를 재생성하지 말고 터널 로그, Cloudflare DNS·라우팅, 서버 시각·네트워크를 순서대로 봅니다. 필요할 때만 `restart tunnel-named` 또는 명시적 `-StartTunnel`을 사용합니다.
- Pages는 정상인데 직접 API 점검만 실패하는 경우가 있습니다. 향후 Cloudflare Access/WAF를 도입하면 직접 요청이 302/403으로 막히는 것이 정상일 수 있습니다. **현재는 Access를 적용하지 않았으므로** 직접 접근이 200이어야 하며, 아니라면 DNS·Cloudflare 라우팅과 Pages가 실제로 같은 고정 주소를 쓰는지 먼저 확인합니다. 이때도 근거 없이 터널이나 API를 재시작하지 않습니다.

#### 토큰 변경·만료·유출 대응

`CLOUDFLARE_TUNNEL_TOKEN`은 이 터널에 연결할 수 있는 자격 증명입니다. `.env`와 `.env`가 들어 있는 백업은 공개 저장소·팀공유·채팅·스크린샷에 올리지 않습니다. 토큰이 노출됐거나 Cloudflare에서 회수·무효화됐거나 만료되어 연결이 거부되면 다음 순서로 교체합니다.

1. Cloudflare 대시보드에서 해당 Named Tunnel의 **Rotate token**으로 토큰을 회전하거나 터널 자체를 교체합니다. Cloudflare 문서에 따르면 회전 후 옛 토큰으로는 새 연결을 만들 수 없지만, 이미 연결된 커넥터는 재시작·연결 해제 전까지 살아 있습니다. 따라서 회전만 하고 끝내지 말고 아래에서 로컬 커넥터를 새 토큰으로 재생성한 뒤 Cloudflare의 연결된 커넥터 목록에 모르는 커넥터가 남아 있지 않은지 확인합니다. 남아 있으면 그 터널을 삭제하고 새 터널로 교체합니다(공개 호스트 이름은 `api.jipfit.dev` 그대로). 노출된 옛 토큰은 사용하지 않습니다. Pages 배포 토큰도 함께 노출됐다면 Pages 쪽 자격 증명은 별도로 회전합니다. 참고: [Cloudflare Tunnel tokens](https://developers.cloudflare.com/tunnel/reference/tunnel-tokens/).
2. 운영 PC의 `.env`에서 `CLOUDFLARE_TUNNEL_TOKEN`만 새 값으로 바꿉니다. 값을 명령행 인자·로그·문서에 적지 않고, `.env.example`이나 Git에는 넣지 않습니다. 필요하면 `docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates config --quiet`로 문법만 확인합니다(전체 config를 출력하지 않음).
3. 기존 `tunnel-named` 컨테이너는 시작할 때 받은 옛 환경을 유지합니다. `restart`가 아니라 **터널 컨테이너만** 재생성해 새 토큰을 적용합니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --force-recreate --no-deps tunnel-named
   ```

4. `docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates logs --tail 100 --no-color tunnel-named`로 인증 성공을 확인하고, `check-pages.ps1`와 `verify_public.py`를 다시 실행합니다. Cloudflare 공개 호스트 이름이 그대로 `api.jipfit.dev`이면 Pages `API_ORIGIN` 변경·재배포는 필요 없습니다. DNS 레코드를 새 터널로 바꿨더라도 호스트 이름이 같으면 Pages 쪽은 그대로입니다.
5. 토큰이 포함된 백업을 폐기해야 할 때는 개인 저장소에서 안전하게 삭제하고 새 백업을 만듭니다. 이 저장소의 작업은 실제 토큰·Cloudflare 설정을 변경하지 않습니다.

#### 백업, 새 PC 이전, 중복 연결 방지

**백업:** 월간 판정이 끝나고 05:30~07:30 KST가 아닐 때 저장소 루트에서 실행합니다. `operations\backup.ps1`은 DB 전체 덤프, `lifecycle-data/`, `verified-metadata/`, `.env`를 날짜 폴더 하나에 묶고 모든 단계가 성공해야 `.partial`을 뗍니다. 이 폴더에는 계정과 **터널 토큰이 든 `.env`**가 있으므로 개인 저장소에서만 보관합니다.

```powershell
pwsh -NoProfile -File .\operations\backup.ps1
```

**새 PC 준비:** 새 PC에 Git, Docker Desktop, PowerShell 7, `verify_public.py` 실행용 Python과 `curl.exe`를 준비합니다. 백업의 `MANIFEST.json`에 적힌 커밋(또는 검증된 운영 커밋)으로 저장소를 받고, [백업과 복원](backup.md)의 순서대로 `.env`·폴더를 복사하고 DB를 복원합니다. 복원 중에는 기존 `tunnel-named`가 있으면 먼저 중지합니다. 로컬 검증은 `docker compose exec api python verify_service.py http://web`로 하고, 이 단계에서는 **updater와 `tunnel-named`를 기동하지 않습니다**. 예비 PC의 `.env`는 전환 전까지 `CLOUDFLARE_TUNNEL_TOKEN=`을 비워 두면 실수로 같은 터널에 붙는 일을 줄일 수 있습니다.

**중복 연결 방지:** 같은 Named Tunnel 토큰을 쓰는 PC 두 대에서 `tunnel-named`가 동시에 실행되면 Cloudflare가 두 커넥터로 요청을 나눠 보낼 수 있습니다. 각 PC의 DB 내용이 다르면 같은 공개 API가 요청마다 다른 데이터를 보여 줄 수 있으므로, 운영 PC와 예비 PC가 같은 터널·DB를 동시에 서비스하게 두지 않습니다.

1. 이전 PC에서 공개 제공과 DB 쓰기를 먼저 멈춥니다. 이 명시적 중지는 Docker가 다시 켜져도 `unless-stopped` 정책으로 되살리지 않으며, 이후 이전 PC에서 시작 명령을 다시 실행하지 않습니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates stop tunnel-named updater
   ```

2. 새 PC에서 로컬 DB·API·web 검증이 끝난 뒤, 최신이고 유효한 터널 토큰을 `.env`에 넣고 updater와 터널만 순서대로 기동합니다. DB·API·web은 이미 복원 단계에서 올라와 있어야 합니다.

   ```powershell
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --no-deps updater
   docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --no-deps tunnel-named
   pwsh -NoProfile -File .\operations\check-pages.ps1
   python operations\verify_public.py
   ```

3. 두 PC 모두에서 `tunnel-named`가 실행 중이 아닌지 확인한 뒤에만 이전을 마칩니다. Cloudflare 공개 호스트 이름이 그대로이므로 `API_ORIGIN`을 바꾸거나 Pages를 다시 배포하지 않습니다. 구체적인 DB 복원·검증 명령은 [백업과 복원](backup.md)에 있습니다.

#### 운영 서버 종료와 재기동

계획 정지·재기동은 컨테이너와 `jipfit_pg` 볼륨을 삭제하지 않습니다.

```powershell
# 전체 공개 서비스 정지(컨테이너·볼륨 보존)
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates stop

# 다시 기동(재빌드·재생성 없음)
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --no-recreate --wait
```

`docker compose down -v`나 볼륨 삭제는 운영 데이터를 지우므로 이 절차에서 쓰지 않습니다. Docker Desktop을 종료하거나 PC를 끄면 같은 효과가 나며, 다시 켠 뒤에는 위 재기동 명령과 상태·공개 점검을 실행합니다. 이미지·코드를 바꾸는 재빌드는 별도 배포 절차이며 일상 재기동과 섞지 않습니다.

#### 최종 공개 서비스 검증

운영 변경·재기동 뒤에는 다음 순서로 확인합니다. 모의 테스트와 실제 공개 검증은 구분합니다.

```powershell
# 1) 값이 출력되지 않는 Compose 검증과 서비스 목록
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates config --quiet
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates config --services

# 2) 컨테이너 상태(중지된 orphan 포함)
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates ps -a --orphans --format "{{.Service}} {{.State}} {{.Health}}"

# 3) 로컬 API → Named Tunnel → 고정 API → Pages 게스트·광진구 목록
pwsh -NoProfile -File .\operations\check-pages.ps1

# 4) 공개 페이지·정적 자산·서울 25개 구·단지/면적군·시설·성능·거래·예측을 로컬과 비교
python operations\verify_public.py
```

마지막으로 공개 주소 `https://jipfit-48v.pages.dev`를 브라우저에서 열어 화면·정적 자산·지도·상세 예측을 사람이 확인합니다. 공격성 테스트, 인증 우회 시도, 계정 생성·변경, 부하 테스트는 이 점검에 포함하지 않습니다. `verify_public.py`는 로컬 `http://127.0.0.1:5173`의 `web`도 필요하므로 먼저 `web`이 정상인지 확인합니다.

#### 장애 원인별 점검 순서

| 첫 증상·스크립트 결과 | 먼저 볼 곳 | 다음 조치 |
| :--- | :--- | :--- |
| `Cannot read Compose status` | Docker Desktop 엔진, 저장소 루트의 두 compose 파일 | Docker Desktop 준비 후 `ps -a --orphans`; 터널·Pages를 먼저 바꾸지 않음 |
| `Local FastAPI failed` | `api`·`db` 상태와 로그, `http://127.0.0.1:8000/api/health` | DB·API부터 복구. 이 상태에서 `-StartTunnel`이나 Pages 재배포를 해도 원인은 해결되지 않음 |
| `Legacy tunnel is still active` | `ps -a --orphans`의 옛 `tunnel` 상태 | 해당 옛 컨테이너만 중지한 뒤 다시 점검. `tunnel-named`와 혼동하지 않음 |
| `tunnel-named is not running` | 괄호 안 상태, `tunnel-named` 로그, Cloudflare 터널 상태 | exited/missing이면 명시적 `-StartTunnel`; restarting·paused·인증 오류면 원인 확인 뒤 복구 |
| `Cannot start tunnel-named` | 토큰 존재·무효화, Docker Desktop, 로그 | 잘못된 토큰은 회전·재생성. 비밀값을 명령 출력으로 확인하지 않음 |
| `tunnel-named did not stay running` | 같은 시간대 로그의 인증·연결 오류, Cloudflare 터널 상태 | 토큰·네트워크·터널 경로를 고친 뒤 명시적으로 다시 기동 |
| `Origin works. Check Pages Worker...` | Pages Production `API_ORIGIN`, 최신 Pages 배포와 Worker 경로 | 값·배포가 틀리면 고치고 그때만 Pages 재배포; 재부팅 때문이면 재배포하지 않음 |
| `Pages works but the direct API check failed` | 직접 접근 차단 정책(있다면 Access/WAF), DNS, Pages가 실제로 쓰는 고정 주소 | 현재 Access 미적용이면 DNS·Cloudflare 경로·Pages 설정 확인. 근거 없이 재시작하지 않음 |
| `Origin and Pages failed` | 로컬 API 다음 `tunnel-named` 상태·로그, Cloudflare 터널 Healthy·`http://api:8000` 경로·DNS | 터널·DNS 원인을 먼저 해결하고, Pages 설정은 그 뒤에 확인 |
| `Pages apartment list failed` / JSON 아님·빈 목록 | Pages Worker 경로, 고정 API의 같은 경로, DB·API 로그 | 경로·배포·데이터 원인을 구분하고, 수정 뒤 `verify_public.py`까지 재실행 |
| `verify_public.py`만 불일치 | 로컬 `web` 주소·상태, Pages 최신 배포, API 응답 차이 | 로컬 web이 같은 DB를 보는지와 Worker의 고정 주소를 확인. 터널 재시작만을 반복하지 않음 |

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
        tunnel["cloudflared Named Tunnel · -f compose.named-tunnel.yaml 필요<br/>https://api.jipfit.dev → http://api:8000<br/>고정 호스트 · 터널 재기동만으로 Pages 재배포 없음"]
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
    worker -->|"/api/* → https://api.jipfit.dev"| tunnel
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
