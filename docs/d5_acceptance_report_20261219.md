# 전세 AI 2차 PR · D5 인수 시험

2026-12-19 · 로컬 `feat/jeonse-ai-pr2` · **격리 기능 시험 PASS · 운영 승인 보류**

전수 시험 도중 다른 작업으로 커밋 aeb9156·037a38a, 원격 추적 브랜치 동기화, PR #39 병합 및 main 전환이 기록됐다. 이 세션은 커밋·푸시·병합을 실행하지 않았다. 037a38a와 main의 e9ca8cb는 동일한 Git 트리다. 기존 main을 그대로 두고 별도 작업 트리 `jipfit-wt-d5-review`에서 SQL 보완과 이 최종 보고서만 미커밋 상태로 남겼다. 병합본에는 이 두 보완이 없다. 외부 CI·배포 상태는 확인하지 않았다.

## 2026-12-19 운영 범위 정정

JP6-B4만 이번 운영 AI로 확정한다. 아래 D5 시험·파일 목록은 범위 정정 전의 역사적 기록이다. JP8-R4는 2028년 전향 검증 전 고객 공개가 불가하며 내부 Shadow 앱·사전 발행·SQL·운영 의존성·고객 슬롯을 모두 운영 범위에서 제외한다. 동결 연구 자산은 `jipfit-model-lab/scripts/jeonse_JP8R/r4/`에 보존한다. 기존 운영 반영 상태를 이 정정으로 변경하지 않는다. 사용자 수동 승인 전 운영 재빌드·DB 반영·배포·푸시 금지.

범위 정정 후 격리 호스트 회귀에서는 전월세 원장·JP6·현황판·개인화 관련 Python 테스트 55건, 전체 Node 테스트 149건, 프론트 정적 빌드와 JP6 고정 파일 6개 SHA-256, 직접 FastAPI의 제외 경로 4개 응답 404가 통과했다. 연구실 JP8-R4 고정 모델·런타임·manifest의 정정 전후 지문은 동일하다. 독립 리뷰의 계획서 지적을 수정했고 최종 PASS를 받았다. 추가 전체 Python 회귀는 이전 D5에서 약 35분이 소요된 광범위한 모델·생애주기 시험을 포함해 실행 중 중단했으며, 이번에는 전체 통과를 판정하지 않는다. 이번 검증에서 운영 이미지 빌드 및 실제 DB·공개 서비스 검증은 수행하지 않았다.

## 검증 결과

| 항목 | 확인 내용 | 판정 |
|---|---|---|
| 백엔드 | 고유 980건 통과. 최초 976건 중 971건 통과, 선택 의존성으로 빠진 LSTM 5건을 로컬 torch 2.15.0 환경에서 통과. 실행 중 추가한 4건도 통과 | PASS |
| 개발 도구 | 23건 통과. 기본 실행 20건, 별도 설정 3건은 격리 DSN·번들로 실행. 처음 발견한 원장 스키마 불일치를 수정한 후 3건 모두 통과 | PASS |
| 매매 기준선 | short_baseline.py의 predict 6건과 performance 2건 일치 | PASS |
| 최종 보완분 재검증 | 신규 PG18에 SQL 2회 적용. 수집·기존 전월세 43건과 전세 서비스 40건 모두 통과. 전체 건수와 중복 합산하지 않음 | PASS |
| 프론트 | 기존 121건과 신규 16건 전부 통과. esbuild 0.25.12로 제품 진입점 번들·압축 성공 | PASS |
| 지도 | 마커 병합·선택·확대, 구 중심, 로드 범위, 단지 그룹 6개 검사 | PASS |
| 상세 | 3탭, 전망·부담·내역 3블록, 활발·보통·희소, 0건 주의, 자료 부족, N=1, 4필터, 정확 면적 4개 대조 | PASS |
| 매매·장기 | 잠실엘스 59.96㎡ 매매 3·6·12개월, 1만에 연 10% 가정 시 5년 후 16,105.1. 매매 표본이 부족한 별도 조회 5회는 예상한 404 | PASS |
| 개인화 | A·B 기본 OFF에서 개인화 추론 요청 0회. 격리 ON에서 기본 목록 순서 유지, 양쪽 503 주입 시 비AI 결과 유지, OFF 복귀 320 ms | PASS |
| 고객 노출 | 전세 응답·DOM의 JP8 및 AI 확률·점수·순위·컷오프 검출 0건. 공개 앱 차단 경로 4개 404, 별도 내부 앱 외부 요청 403 | PASS |
| 내부 발행 | 2026-12 모의 발행 5,790행, 재발행 추가 0행, 기준월 지정 422. 다섯 분위수 확인. 보정 근거가 없어 raw_only 유지 | PASS |

Windows Python 3.14.11, 격리 PG18 복제본(서울 25구 × 19개월), 통합 FastAPI와 제품 번들, Chrome 159.0.8154.59로 시험했다. 1280px·375px에서 문서 가로 넘침과 페이지 오류는 0건이다. 개인화 12건씩 30회 로컬 HTTP 응답 시간은 p50 245.51 ms, p95 274.12 ms였다. 전수 시험을 병행한 단일 PC 측정이며 운영 성능 기준으로 사용하지 않는다.

Chrome은 로컬 테스트 서버에서 번들을 제공받았다. 외부 지도 SDK와 키 로딩을 차단해 실제 타일은 확인하지 않았다. Worker는 모의 원본으로 검사했고 nginx와 Dockerfile은 설정 검토만 했다. 플래그 전환은 시험 프로세스에서만 수행했다. Shadow 발행분은 전향 검증 실적에서 제외한다.

## 갱신과 고정 모델

일간 작업 말미와 `refresh.py --rentals-only`가 같은 함수를 사용한다. 한국 시각 매월 1일은 건너뛰고 t~t−2는 매일, t−13~t−3과 t−25~t−21은 누락분만 수집한다. 구월 단위로 원문과 정제본을 함께 반영한다. 빈 응답은 기존 게시를 유지하며 월세 누락은 원문에만 보존한다. 취소·정정 의심 판본은 추론에서 차단한다.

| 모의 입력과 실제 PG18 적재 | 결과 |
|---|---|
| 정상·중복 재처리 | 원문 2행 → 정제 1행, 재처리 중복 0행. 59.960123㎡, apt_seq, 원문 use_rr_right, collection_id 보존 |
| HTTP 429 | 요청 1회, 재시도 0회, 종료 2 |
| 포털 코드 22 | 요청 1회, 재시도 0회, 종료 2 |
| 갱신 전후 | 매매·전세 모델 3개 해시 동일. 갱신 모듈의 학습·모델 저장 호출 금지 검사 및 동결 파일 9개 SHA-256 검증 통과 |

단독 명령은 성공 0, 오류·보류 1, 한도 소진 2로 종료한다. 상시 스케줄러는 전월세 결과 코드를 기록하고 해당 일자 한도 소진을 DB에서 확인해 추가 요청을 막는다. 매매 갱신 재시도와 분리했다.

## 제품 경로와 변경 파일

- `GET /api/rentals?exact=true`와 `GET /api/rentals/activity`, `/batch`를 사용한다. 단지 한 곳에 정확 면적 1개 또는 1~64개를 받고 허용 명부 밖은 자료 부족으로 처리한다. 서울 경계값을 판본별로 계산하고 요청 시 고정 모델로 추론한다.
- `/api/personal/` 아래 GET config·districts·homes, POST search·renewal·activity를 둔다. A는 신규 중앙값이 예산의 90% 이하면 여유, 예산 이하면 적정, 초과 시 도전이다. B는 보증금 × 1.05 가정과 3km 이내 대안을 제공한다. 검색 기본 정렬은 변경하지 않았다.
- 별도 `jeonse.internal:app`만 `/internal/jeonse/` 아래 raw·range·publish를 제공한다. 루프백과 프록시 헤더 차단이 필요하다. 원천 재수집 후에도 확정된 실적 판본을 재사용한다.

### 파일 목록

제품 저장소 55개 경로(보고서 포함). 외부 작업에서 추가로 변경된 `.github/scripts/backend_tests.py`와 `.github/workflows/feature19-checks.yml`은 이 목록에서 제외했다. 루트 계획·아키텍처 문서와 D5-PR2 시험 자료는 저장소 밖에 둔다. `jeonse-stage*`, 테스트 DB, 로그, 스크린샷은 제품 변경에 포함하지 않았다.

- `./` · `.gitattributes`, `compose.yaml`
- `backend/` · `Dockerfile`, `main.py`, `refresh.py`, `rent_trades.py`, `rental_api.py`, `rental_ingest.py`, `rental_update.py`, `test_rental_update.py`
- `backend/db/` · `jeonse_shadow.sql`, `zz_rental_activity.sql`
- `backend/jeonse/` · `__init__.py`, `activity.py`, `activity_api.py`, `activity_features.py`, `dashboard.py`, `internal.py`, `personal.py`, `personal_api.py`, `range_features.py`, `shadow.py`, `test_activity.py`, `test_activity_api.py`, `test_dashboard.py`, `test_features.py`, `test_internal.py`, `test_personal.py`, `test_personal_api.py`, `test_range_features.py`, `test_shadow.py`, `verify.py`
- `backend/jeonse/artifacts/` · `jp1_activity_model.joblib`, `jp6b4_area_allowlist.csv`, `jp6b4_final_complex_map.csv`, `jp6b4_manifest.json`, `jp6b_spec.json`, `jp8r4_manifest.json`, `jp8r4_quantile_model.joblib`, `jp8r4_runtime.py`, `model_manifest.json`
- `docs/` · `d5_acceptance_report_20261219.md`
- `frontend/` · `ComplexDetail.jsx`, `Dockerfile`, `LongTerm.jsx`, `Personal.jsx`, `Rentals.jsx`, `_worker.js`, `app.jsx`, `nginx.conf`, `personal.test.mjs`, `rentalActivity.test.mjs`, `rentals.mjs`, `style.css`, `worker.test.mjs`

## 최종 변경과 재검증 범위

기본 테이블과 원장이 같은 스키마에 생성되도록 `zz_rental_activity.sql`에서 public 고정을 제거했다. 기본 public 환경에서 Chrome을 실행했고, 마지막 SQL 변경 후 빈 PG18과 임시 스키마로 관련 시험을 재실행했다. 전체 시험과 Chrome을 마지막 변경 후 다시 전부 실행하지는 않았다. 운영 적용 시 쓰기 권한이 통제된 public을 대상으로 지정한다.

검토 트리의 미커밋 차이는 공백 검사에 통과했다. 기존 병합 차이에서 동결 JSON 두 파일의 CRLF가 공백으로 표시된다. 해시 유지를 위해 그대로 두었고 CR을 줄 끝으로 처리한 검사와 체크아웃 후 SHA-256 검증에 통과했다.

로컬 증빙은 `D5-PR2/`의 backend.log, scope_ai.log, scope_db.log, torch.log, tools.log, tools_extra.log, baseline.log, front.log, refresh.json, internal.json, results/e2e.json 및 화면 18장이다.

검증 종료 후 격리 포트 5개의 리스너와 D5 Chrome 잔여 프로세스는 각각 0건이었다. 격리 PG 데이터 경로의 postmaster.pid도 남지 않았다. 이 세션에서 운영 DB 접근, 운영 Docker 빌드·재시작, 배포, 환경 파일·키 출력은 수행하지 않았다. `ENABLE_JP8_PUBLIC=false`, `JIPFIT_JEONSE_PERSONAL_ACTIVITY=false`를 유지했다.

## 정정된 운영 전 수동 승인

- [ ] PR #39와 외부 CI·배포 이력을 확인하고 남은 SQL·보고서 변경의 커밋·푸시 승인을 받는다.
- [ ] 운영 DB 백업과 복구 절차를 확인하고 별도 승인 후 JP6 및 비AI 현황용 기본 테이블과 zz_rental_activity.sql을 적용한다. 원문 판본 완전성·정밀 면적·중복과 첫 수집 한도를 점검한다.
- [ ] Docker 빌드·재시작과 배포를 별도 승인받고 Linux Python 3.14, JP6 동결 파일 6개 해시, 단건·배치 응답, 실제 프록시 차단과 지도 표시를 재확인한다.
- [ ] JP6 개인화 활동 배지는 별도 승인까지 false로 유지한다. JP8 내부 발행·공개 API·가격대 슬롯·운영 이미지 의존성을 포함하지 않는다. 기존 DB 잔여 표 조치는 별도 승인으로 결정한다.
- [ ] 문제 발생 시 갱신 중단·기존 이미지 복귀·DB 복구 여부를 승인받는다. 모델 자동 재학습·교체·승격과 J2 자동화는 도입하지 않았다.
