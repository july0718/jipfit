# 중·장기(최대 5년) 가격 예측 확장 및 공공 API 일원화 상세 설계

> 상태(2026-12-03): 24~60개월 모델 학습·승격은 12-22 시연 범위에서 제외되어 보류. 이 문서는 유지 중인 수집기·피처·검증 회차·성능 기록의 설계 근거로 남긴다. 결정 경위는 plan-model-improvement.md §9, 정리 내역은 plan-model-support.md 묶음 D.

작성 2026-11-30 · 대상 브랜치 `backend` (`2882626` 기준) · 선행 문서 `development/plans/plan-model-lab.md`

---

## 0. 목적과 설계 원칙

기존 `plan-model-lab.md`(클로드 1차 백엔드 구현 완료분)를 바탕으로, ① **백엔드 내 잔존 웹 크롤러를 공식 Open API + API 정밀도로 일원화**하고, ② **단기(3·6·12개월) 모델을 중기(24·36개월, 2·3년) 및 장기(48·60개월, 4·5년)까지 총 7개 예측기간으로 확장**하며, ③ **중·장기 예측과 예측 가능 범위 확대(T3)·불확실성 구간(T6)에 필요한 데이터·검증·DB·화면 규격**을 확정한다.

### 핵심 원칙
1. **승격 전 무중단 호환 (Artifact-Driven Horizons)**: 현재 운영 중인 `joint_model.joblib`(형식 1, `horizons=(3, 6, 12)`)은 2차 다항식 기저(`h*(h-6)/72`) 특성상 12개월 초과 시 발산하므로 절대 장기 기간으로 호출하지 않는다. 추론(`inference.py`), 스냅샷(`forecast_tracking.py`), 화면(`app.jsx`)은 **로드된 산출물이 선언한 예측기간 목록**만 실행·표시하며, 7개 기간 모델이 `promote_model.py`로 승격되는 즉시 무중단으로 5년 예측이 활성화된다.
2. **패널 추출 전 API 정밀도 일원화**: 기준금리·자치구 매매지수 크롤러를 공식 API(ECOS·KOSIS)로 교체하고 과거 CSV·참조 스냅샷을 API 정밀도로 먼저 통일한 뒤 `export_panel.py`를 실행한다. 이로써 기준선 재현 허용오차를 이원화하지 않고 단일 정밀도(`1e-9` / `1e-3%p`)로 유지한다.
3. **시점 정합성($2h$ 성숙 규칙) 엄수**: 모든 학습·평가·보정은 기존과 동일하게 `m + h + 2 <= cutoff`(학습) 및 `m + h + 2 <= asof`(평가) 규칙을 따르며, 신규 피처 역시 공표일(`available_at <= anchor 1일`) 또는 법적 고시·착공일(`<= anchor 1일`)만 사용한다.
4. **`ShippedFilesTests` 및 컨테이너 환경 정합**: 새로 추가되는 `backend/*.py` 최상위 모듈과 디렉터리는 `backend/Dockerfile`의 `COPY` 목록과 `compose.yaml` 환경변수에 빠짐없이 반영해 `test_promote_model.py::ShippedFilesTests`를 항상 통과시킨다.

---

## 1. 트랙 A — 크롤러 제거 및 공식 Open API + 정밀도 일원화

### 1-1. 전환 대상 및 유지 대상

| 구분 | 대상 모듈 | 현행 방식 | 변경 설계 | 사용 환경변수 |
|---|---|---|---|---|
| **API 전환 1** | `backend/facilities.py` (`apartments`) | `data.seoul.go.kr` CSV 폼 POST 스크래핑 | 서울 열린데이터광장 `OpenAptInfo` JSON API (`1~1000`행 페이지네이션) | `SEOUL_DATA_API_KEY` |
| **API 전환 2** | `backend/fetch_macro.py` (한국은행 기준금리) | `bok.or.kr` HTML `<tr>/<td>` 정규식 파싱 | 한국은행 ECOS `StatisticSearch` 통계표 `722Y001`(주기 `D`, 항목 `0101000`, `19990501`~조회말일) | `ECOS_API_KEY` |
| **API 전환 3** | `backend/fetch_macro.py` (자치구 매매가격지수) | `reb.or.kr` 게시판 조회 + `.zip`/`.xlsx` 다운로드 파싱 | 통계청 KOSIS Open API (한국부동산원 전국주택가격동향조사 월간 아파트 매매가격지수, 서울 25개 구) | `KOSIS_API_KEY` |
| **현행 유지** | `jipfit_lifecycle/public_documents.py` | 서울시 정비사업 몽땅 / 토지이음 고시문 조회 | 지번 단위 멸실·준공 대조용 오프라인 수동 보조기로 공식 대체 API 없음 — 현행 유지 | — |

### 1-2. 세부 인터페이스 설계

#### (1) `backend/facilities.py` — 서울시 공동주택 정보 API화
- `KEYS` 사전을 `{"apartments": "SEOUL_DATA_API_KEY", "stations": "TDATA_SUBWAY_API_KEY", "schools": "NEIS_API_KEY"}`로 확장한다.
- 호출 URL: `http://openapi.seoul.go.kr:8088/{key}/json/OpenAptInfo/{start}/{end}/` (1회 최대 1,000건 반복 호출, `list_total_count`까지 수거).
- 필드 매핑(기존 `compute_facilities` 입력 튜플 `[gu, dong, name, latitude, longitude, households, parking]` 그대로 유지):
  - `APT_NM` → `name`, 자치구명(`GU_NM` 또는 주소 파싱) → `gu`, 법정동명(`DONG_NM`) → `dong`
  - `WGS84_Y` / `LAT` → `latitude`, `WGS84_X` / `LOT` → `longitude` (`valid(lat, lon)` 통과 행만 채택)
  - 전체 세대수(`DAESU` / `TOT_HSHLD_CNT`) → `households`, 총 주차대수(`PARK_CNT` / `TOT_PKNG_CNT`) → `parking`
- 기존 보호 로직 유지: 키 미설정·네트워크 오류·수신 행 수가 기존 저장본의 70% 미만일 때는 기존 카탈로그를 유지하고 월간 재시도로 넘긴다.

#### (2) `backend/fetch_macro.py` — ECOS 기준금리 + KOSIS 매매가격지수 일원화
- **기준금리 (`ECOS_API_KEY`, `722Y001`, 일별 `D`)**:
  - 왜 월별(`M`)이 아닌 일별(`D`)인가: 기존 `macro_raw.csv`의 `policy_rate`는 **월말일 기준 유효 금리**이고 `policy_rate_last_effective_at`은 **해당 월말 이전 마지막 금리 변경 발효일**이다. 일별 시계열에서 값이 직전 거래일과 달라진 날짜를 추출하면 기존 `extract_rates()`의 `(effective_date, rate)` 이벤트 목록과 100% 동일한 데이터 구조가 만들어진다.
  - 일별 공백일(주말·공휴일)은 직전 유효값으로 forward-fill하며, 공표 가능일(`policy_rate_available_at`)은 기존과 동일하게 익월 1일(`next_month(y, m, 1)`)을 기록한다.
- **서울 25개 구 아파트 매매가격지수 (`KOSIS_API_KEY`)**:
  - KOSIS `statisticsParameterData.do` JSON 엔드포인트로 서울 25개 시군구(`DISTRICTS` 이름·분류코드 매핑 검증 포함) 월간 아파트 매매가격지수(`2003-11` ~ 조회월)를 수신한다.
  - 기존 `.xlsx` 배율과 API 소수점 자릿수 차이(기준연도 지수 반올림 자리 차이)를 없애기 위해 과거 전체 구간을 KOSIS API 응답값으로 일괄 생성한다.
  - 기존 `fetch_macro.py --source ecos`의 주담대 금리(`121Y006` / `BECBLA0302`) 병합 기능은 기본 실행(`python fetch_macro.py --refresh`)에 통합하되 `--source` 인자 하위 호환을 유지한다.
- **컨테이너 환경변수 (`compose.yaml`)**:
  - `updater.environment`에 아래 2줄을 추가한다(누락 시 컨테이너 내부에서 키 미설정으로 간주되는 문제 방지).
    ```yaml
    KOSIS_API_KEY: ${KOSIS_API_KEY:-}
    SEOUL_DATA_API_KEY: ${SEOUL_DATA_API_KEY:-}
    ```

#### (3) API 정밀도 일괄 재정렬 범위 (`export_panel.py` 실행 전 1회 수행)
크롤러 제거 직후 아래 5개 산출물을 공식 API 출력으로 한 번에 동기화해 테스트·기준선 불일치를 원천 제거한다.
1. `backend/macro_raw.csv` (광진구 기준금리·주담대금리·매매지수)
2. `backend/seoul_audit_indexes.csv` (서울 25개 구 매매지수)
3. `backend/db/gwangjin/macro_raw.csv` 및 `backend/db/sample/macro_raw.csv` (시드·단위테스트 픽스처)
4. 공개 기준 파일 `seoul-forecast-reference.json` (`evaluate_seoul_holdout.py` 재실행본)

---

## 2. 트랙 B — 철도 시드 완결 및 중·장기 신규 데이터·피처 설계

### 2-1. 철도 시드 3종 정합화 (`planned_stations.py` 및 기존 시드 결손 보완)

1단계 검수에서 확인된 네온 시드(`c:\Users\july0\Desktop\3-2\backend\facilities_seed\planned_stations.json`)의 보완점과 기존 기개통 시드(`stations.json`, `station_openings.json`)의 민자·광역노선 누락을 함께 해결한다.

#### (1) `backend/facilities_seed/planned_stations.json` 보완 및 정식 배치
1. **경로 이동**: 상위 폴더의 임시 시드를 `backend/facilities_seed/planned_stations.json`으로 이동하고 상위 임시 디렉터리(`c:\Users\july0\Desktop\3-2\backend`)를 정리한다.
2. **`needs_review` 공사 중 12개 정거장 좌표 확정**:
   - 대상: 동북선 `대진고`(노원구 하계동 266), 9호선 4단계 `고덕강일1지구`(강동구 고덕동 샘터공원), 대장홍대선 `상암·덕은·고강·오정·부천대장`, 위례선 `북위례·위례솔·위례별·위례스마트시티·위례트램스퀘어`.
   - 방법: 고시문 지번·교차로·정거장 주소를 네이버 지도 Geocoding API(`NAVER_MAPS_API_KEY_ID` / `NAVER_MAPS_API_KEY`)로 지오코딩하고 인접 정거장 간 노선 거리 순서를 검증한 뒤, 서울 경계 2km 이내 정거장을 전량 `rows`로 승격한다(`부천대장·오정` 등 실측 거리가 서울 경계 2km를 초과하는 역은 `excluded_lines` 또는 경계 외 사유로 명확히 분리).
3. **과거 학습 표본(`opened`) 서울 내 4개 연장 구간 보강**:
   - `station_openings.json`에 이미 개통일·좌표가 존재하는 서울 내 핵심 신설 구간인 **① 분당선 왕십리~선릉(2012-10 개통), ② 경의선 용산선 지하 구간(2009~2014 개통), ③ 공항철도 2단계 서울역 연장 및 마곡나루(2010/2018 개통), ④ 3호선 수서~오금 연장(2010-02 개통) 및 6호선 신내(2019-12 개통)**의 실시계획 승인일(`approved_on`)·착공일(`started_on`)·초기 목표연월(`initial_target_ym`)을 추가해 `F2018~F2025` 백테스트의 과거 학습 양성 표본을 확대한다.

#### (2) 기존 기개통 시드(`stations.json`, `station_openings.json`) 누락 노선 보강
- 현재 `stations.json`(서울시 역사마스터 사본) 및 `station_openings.json`에 빠져 있는 **신분당선 7개역(강남·양재·양재시민의숲·청계산입구·신사·논현·신논현)**, **GTX-A 기개통 3개역(수서·연신내·서울역)**, **8호선 별내선 구리 구간(장자호수공원·구리)**을 양쪽 시드에도 반영해 현행 기개통 역세권 피처(`feature_providers/stations.py`)의 최단거리·환승노선 수(`lines_1km`)·신규개통(`new_station_1km_24m`) 누락을 해소한다.
- 주의: `facilities.py` 월간 `stations` 갱신이 `TDATA_SUBWAY_API_KEY` 응답으로 `facility_stations`를 통째 교체할 때 T-Data에 없는 타 기관 민자·광역역(신분당선·GTX-A 등)이 유실되지 않도록, `facilities_seed/supplemental_stations.json`(또는 `planned_stations.json` 내 `status="opened"` 행 병합 규칙)을 `facilities.py` 역 카탈로그 적재 시 항상 합집합(역명·600m 환승 병합 규칙 동일 적용)으로 유지한다.

#### (3) `backend/planned_stations.py` 적재·점검 및 월간 고시 후보 모니터
- 명령:
  ```text
  python planned_stations.py load            # facility_planned_stations 테이블 생성 및 시드 적재
  python planned_stations.py report          # 상태별 정거장 수, 미확정 항목, 기개통 시드 대조 보고
  python planned_stations.py check-notices   # 서울시 고시·공고 Open API(tvvWcmBoardB0277New) 신규 철도 실시계획 후보 조회
  ```
- 테이블 `facility_planned_stations`:
  - 열: `(name, line, legacy_line_alias, is_provisional_name, status, district_or_city, latitude, longitude, approved_on, started_on, initial_target_ym, current_target_ym, opened_on, approval_notice, coord_source, source, PRIMARY KEY (name, line))`
- `check-notices`는 `SEOUL_DATA_API_KEY`로 도시철도 실시계획 변경·승인 키워드 고시가 새로 올라오면 관리자 후보 로그로만 알리고 시드를 자동 덮어쓰지 않는다(좌표·개통목표 검증 후 반영).

---

### 2-2. 신규 중·장기 데이터 수집기 3종 (추가 API 신청 불필요)

보유 중인 4개 키(`ECOS_API_KEY`, `KOSIS_API_KEY`, `SEOUL_DATA_API_KEY`, `MOLIT_SERVICE_KEY`)만으로 아래 3개 수집 모듈을 추가한다.

| 모듈 | 원천 API | 저장소 | 수집 범위 및 공표 시차(`asof`) 규칙 |
|---|---|---|---|
| `backend/macro_series.py` | **ECOS** + **KOSIS** | `backend/macro_extra.csv` + DB `district_monthly_indicators(district, month, metric, value, available_at)` | - **ECOS 전국 월별(`2004-01~`)**: 소비자물가지수(CPI `901Y009`), 국고채 3년/10년(`817Y002`), M2 평잔(`101Y003` 계열), 예금은행 가계·주택담보대출 잔액, 소비자동향조사 주택가격전망CSI(`511Y002`)<br>- **KOSIS 시·도/자치구 월별**: ① 한국부동산원 자치구별 **아파트 전세가격지수**(`2003-11~`, 익월 중순 공표 → 보수적 기본값 익월 말일 `available_at`), ② 국토부 서울·경기·인천 월별 주택 **인허가·착공·분양·준공 호수** 및 **미분양·준공후미분양**(`2006-01~`, 익익월 1일 `available_at`), ③ 행안부 자치구별 **주민등록 세대수**(`2008-01~`, 익월 15일 `available_at`) |
| `backend/redevelopment.py` | **서울 열린데이터광장** 정비사업 추진현황 API (`SEOUL_DATA_API_KEY`) | DB `redevelopment_projects(project_id, district, dong, name, project_type, latitude, longitude, planned_households, zone_designated_on, association_approved_on, project_approved_on, management_disposal_on, started_on, completed_on, updated_at)` | - 주소는 네이버 Geocoding 캐시로 좌표화(최초 1회 약 700~900건)<br>- **누출 차단**: 각 인가일 열이 `anchor` 1일 이하인 사업만 집계에 포함하며, **대상 단지 본인의 멸실·이주 상태를 암시하는 직접 매칭은 금지**(`feature_registry.FORBIDDEN` 준수)하고 반경 500m~1km 외부 정비·신규공급 압력 집계에만 사용 |
| `backend/building_ledger.py` | **국토부 건축물대장 표제부/총괄표제부 API** (`BldRgstHubService`, `MOLIT_SERVICE_KEY` 일일 100만 회) | DB `complex_building_info(complex_id PRIMARY KEY, plat_area_sqm, tot_area_sqm, bc_rat, vl_rat, hhld_cnt, main_bld_cnt, fetched_at)` | - `complex_id`의 법정동코드(`bjdongCd`·`sigunguCd`)와 지번(`bun`·`ji`)으로 총괄표제부 우선 조회(없으면 표제부 합산/대표값)<br>- 건폐율(`bcRat`), 용적률(`vlRat`), 대지면적(`platArea`)은 준공 시 확정된 건물 물리 속성(`asof="static"`) |

---

### 2-3. 신규 피처 공급자 (`backend/feature_providers/`)

모든 공급자는 `compute(db, keys, anchor) -> DataFrame` 계약을 따르며 `export_panel.py`와 `refresh.publish`가 동일한 함수를 호출한다.

| 공급자 모듈 | 주요 피처 | `asof` / `missing` | 겨냥 예측기간 |
|---|---|---|---|
| `planned_stations.py` | - `uc_station_dist_m`: `started_on <= anchor`이고 미개통(`opened_on IS NULL OR opened_on > anchor`)인 실착공 예정역 최단거리(m)<br>- `uc_stations_1km`: 1km 내 실착공 예정역 수<br>- `uc_months_to_open`: 1km 내 실착공 예정역의 당시 목표 개통월까지 최소 잔여 개월(없으면 `NaN`)<br>- `approved_station_dist_m`: `approved_on <= anchor` 미착공(예: GTX-C) 최단거리(m) | `release` / `nan` | 24~60m (중·장기 교통 호재) |
| `supply_pipeline.py` | - `seoul_starts_12m_ratio`, `seoul_starts_36m_ratio`: 서울 최근 12·36개월 누적 착공 호수 ÷ 서울 총세대수 (착공 후 30~42개월 뒤 입주 물량 직결)<br>- `metro_starts_24m_ratio`, `metro_permits_36m_ratio`: 수도권(서울·경기·인천) 착공·인허가 누적 비율<br>- `seoul_unsold_log`, `metro_unsold_change_6m`: 미분양 수준 및 6개월 증감<br>- `redev_approved_1km_hh`: 반경 1km 내 사업시행인가·관리처분 완료(착공·입주 예정, 자기 단지 제외) 세대수 합 | `release` / `nan` | 24~60m (입주 공급 사이클) |
| `long_macro.py` | - `cpi_yoy`, `cpi_change_36m`: 명목 물가 상승률(장기 명목 추세 앵커)<br>- `real_mortgage_rate`: `mortgage_rate - cpi_yoy` (실질 차입 비용)<br>- `term_spread`: 국고채 10년 − 3년 금리차<br>- `m2_yoy`, `housing_csi`: 유동성 및 주택가격전망 심리<br>- `district_jeonse_index_change_12m`, `district_sale_to_jeonse_gap`: KOSIS 자치구 매매지수 대비 전세지수 상대 괴리율(`2007-08~` 전 구간 결측 없음)<br>- `district_hh_growth_12m`: 자치구 세대수 연간 증감률 | `release` / `nan` | 12~60m (거시·밸류에이션 회귀) |
| `complex_fundamentals.py` | - `vl_rat`(용적률), `bc_rat`(건폐율), `recon_headroom`: `max(0, age - 25) * max(0, 250 - vl_rat) / 100` (노후 재건축 잠재력 물리 지표)<br>- `exclusive_ratio`: `supply_areas` 전용률<br>- `log_households`, `parking_per_hh`: 단지 규모·주차 여건(`facility_apartments` / 건축물대장 보완)<br>- `elem_school_dist_m`: 초등학교 직선거리(`static_assumed` 경고 표시 대상) | `static` / `nan` | 24~60m (단지 간 장기 초과수익률 차별화) |

---

## 3. 트랙 C — 7개 예측기간 모델 계약·타깃·폴드·레시피 설계

### 3-1. 예측기간 체계 및 모델 계약 확장 (`backend/model_contract.py`)

| 구분 | 예측기간 $h$ (개월) | 서비스 표기 | 주요 결정 요인 |
|---|---|---|---|
| **단기 (Short)** | `3, 6, 12` | 3개월 · 6개월 · 1년 | 최근 실거래 모멘텀, 단기 거래량·심리(CSI), 전세가율, 금리 변화 |
| **중기 (Mid)** | `24, 36` | 2년 · 3년 | 주담대 실질금리, 서울·수도권 착공 파이프라인, 전세 대비 매매 밸류에이션 |
| **장기 (Long)** | `48, 60` | 4년 · 5년 | 명목 물가·통화 추세, 수도권 인허가·착공 누적, 착공 확정 광역철도 개통, 단지 물리 속성(용적률·노후도·규모) |

#### `model_contract.py` 변경 사항
```python
SHORT_HORIZONS = (3, 6, 12)
MID_HORIZONS = (24, 36)
LONG_HORIZONS = (48, 60)
ALL_HORIZONS = (3, 6, 12, 24, 36, 48, 60)
HORIZONS = SHORT_HORIZONS  # 형식 1 및 기존 3기간 레시피 기본값 유지
```
- **형식 2 산출물 메타데이터 확장**:
  - `"horizons"`: `[3, 6, 12]` 또는 `[3, 6, 12, 24, 36, 48, 60]`. 생략된 기존 형식 2 산출물은 `[3, 6, 12]`로 간주해 역호환을 유지한다.
  - `"quantiles"` (선택): `None` 또는 `[0.1, 0.5, 0.9]`. 선언된 경우 모델 객체는 `predict_quantiles(table, months, sequence=None) -> ndarray(n, len(months), 3)`을 구현해야 하며 `p10 <= p50 <= p90` 단조성을 `validate_artifact` 및 `inference`에서 검사한다.
  - `"eligibility"` (선택): `{"min_count12": 3}` (기본) 또는 `{"min_count12": 1, "allow_indexed_18m": false}`.
- `artifact_horizons(artifact_or_model)` 헬퍼를 두어 `inference.py`, `forecast_tracking.py`, `check_golden.py`, `promote_model.py`가 하드코딩 `HORIZONS` 대신 산출물 자신의 기간 목록을 읽게 한다.

---

### 3-2. 중·장기 정답(`y24, y36, y48, y60`) 정의 (희소 거래 탈락 완화 + 무누출 성숙 유지)

- **단기(`3, 6, 12`m)**: 기존과 동일하게 3개월 창 $[m+h-2,\; m+h]$ 내 월별 중앙 ㎡당 가격의 중앙값 로그 차이를 사용한다(기존 기준선과 100% 수치 호환).
- **중·장기(`24, 36, 48, 60`m)**: 거래 빈도가 낮은 단지의 중·장기 정답 결측 편향을 줄이기 위해 **6개월 자치구지수 정렬 창 $[m+h-5,\; m+h]$**을 사용한다.
  1. 창 내 거래가 있는 각 달 $t \in [m+h-5,\; m+h]$의 월별 중앙 ㎡당 가격 $P_{i,t}$를 자치구 매매가격지수 $I_{d}$로 목표월 $m+h$ 시점에 맞춘다:
     $$\tilde{P}_{i, t \to m+h} = P_{i,t} \cdot \frac{I_{d, m+h}}{I_{d, t}}$$
  2. 거래가 존재하는 달들의 $\tilde{P}_{i, t \to m+h}$ 중앙값에 로그를 취해 `log_current`를 뺀 값을 정답 $y_{h}$로 정의한다:
     $$y_{i,m,h} = \ln\left(\operatorname{median}_{t \in [m+h-5,\, m+h]} \tilde{P}_{i, t \to m+h}\right) - \text{log\_current}_{i,m}$$
  3. **성숙 시점 불변**: 창의 끝 달이 여전히 $m+h$이고 $I_{d, m+h}$ 역시 $m+h+2$ 이전에 공표되므로, 정답 사용 가능월은 단기와 똑같이 **`m + h + 2`**로 유지된다.
- 이 함수 `horizon_target_ppm(monthly, origin, horizon, index_series)`를 `features.py`에 정의해 `evaluate_districts.audit_panel`(`export_panel.py`)과 `forecast_tracking.actual_log_prices`가 완전히 동일한 정답 계산식을 공유한다.
- `export_panel.py`는 항상 7개 정답 열(`y3, y6, y12, y24, y36, y48, y60`)을 모두 내보낸다. 최소 기간 $\min(h)=3$이므로 패널 시작·종료 기준월(`2007-08` ~ `asof - 5`)은 줄어들지 않으며, `district_panel`의 성숙 검사는 각 기간별로 `asof` 이전에 성숙 가능한 기준월이 존재하는 범위 안에서 확인한다.

---

### 3-3. 다중 시점 검증 폴드 확장 (`backend/model_lab/folds.py`) 및 합격 판정

`2026-11` 시점 패널에서 5년(`60`개월) 예측을 단일 시점이 아닌 **상승·고점·하락·회복 전 국면**에서 검증하기 위해 `F2018~F2020` 3개 선정 회차를 추가한다.

| 회차 | `cutoff` | 평가 기준월 (`first ~ last`) | 역할 | `2026-11` 기준 성숙 평가 가능 기간 | 국면 성격 |
|---|---|---|---|---|---|
| **F2018** | `2018-04` | `2018-04 ~ 2018-09` | 선정 (`long`) | **3, 6, 12, 24, 36, 48, 60m** (전 기간) | 중기 상승 초입 → 고점 → 금리인상기 하락 관통 |
| **F2019** | `2019-04` | `2019-04 ~ 2019-09` | 선정 (`long`) | **3, 6, 12, 24, 36, 48, 60m** (전 기간) | 저금리 상승 → 2022 하락 → 2024 회복 관통 |
| **F2020** | `2020-04` | `2020-04 ~ 2020-09` | 선정 (`long`) | **3, 6, 12, 24, 36, 48, 60m** (전 기간) | 유동성 급등 → 급락 → 반등 관통 |
| **F2021** | `2021-04` | `2021-04 ~ 2021-09` | 선정 (`core`) | **3, 6, 12, 24, 36, 48, 60m** (`2021-09+62 = 2026-11` 완숙) | 고점 직전 → 급락 → 회복·재상승 관통 |
| **F2022** | `2022-04` | `2022-04 ~ 2022-09` | 선정 (`core`) | **3, 6, 12, 24, 36, 48m** (4년까지 완숙) | 금리 급등 하락기 시작 |
| **F2023** | `2023-04` | `2023-04 ~ 2023-09` | 선정 (`core`) | **3, 6, 12, 24, 36m** (3년까지 완숙) | 저점 회복기 |
| **F2024** | `2024-04` | `2024-04 ~ 2024-09` | 선정 (`core`) | **3, 6, 12, 24m** (2년까지 완숙) | 상승 전환기 |
| **F2025** | `2025-04` | `2025-04 ~ 2025-09` | 회귀 (`regression`) | **3, 6, 12m** (1년까지 완숙) | 강한 상승기(기존 홀드아웃 회귀 감시) |

- **학습 표본 충분성 확인**: 가장 이른 회차인 `F2018`(`cutoff = 2018-04`)에서도 60개월 학습 정답이 성숙한 기준월은 `2007-08` ~ `2013-02`(총 **67개 기준월, 약 5.6년치 실거래 패널**)이며, 1단계 자치구 지수 모델은 `2003-11` ~ `2013-02`(약 **9.3년치 월별 시계열**)를 학습한다.
- **회차별 평가 성숙 마스크**: `Fold`에 고정 단일 `asof` 대신 기간별 성숙 규칙 `m + h + 2 <= panel.asof` (단, 단기 재현 비교 시 기존 `fold.short_asof = last + 14` 옵션 유지 가능; `m + h + 2 <= panel.asof`와 $h \le 12$에서는 결과 동일, 왜냐하면 $m \le \text{last}$이면 $m + h + 2 \le \text{last} + 14 \le \text{panel.asof}$이기 때문!)를 적용한다.
- **명목 추세 기준선(`drift`) 추가**:
  - 4~5년 누적 구간에서는 명목 물가·통화 팽창 때문에 `flat(0%)`이 비현실적으로 약한 비교 대상이 된다.
  - 각 `cutoff` 시점에 성숙 완료된 과거 학습 구간의 평균 월간 명목 로그성장률 $\bar{g}_{\text{cutoff}}$를 계산해 $\hat{y}_{\text{drift}}(h) = \bar{g}_{\text{cutoff}} \cdot h$로 예측하는 **`drift` 기준선**과, 중·장기 비교용 **조각선형 기준 레시피(`spline_curve` 기본 피처)**를 `compare_models.py`에 함께 둔다.
- **7기간 모델 합격 판정 (`compare_models.py` & `promote_model.py`)**:
  1. **단기(`3, 6, 12`m)**: 기존 판정 유지 — 선정 회차(`F2021~F2024` 및 `F2018~F2024`) 합산 `MAE_후보 <= MAE_기준`, `|Bias_후보| <= |Bias_기준|`, 개별 회차 MAE 악화 `<= 0.5%p`, `F2025` 회귀 악화 `<= 0.5%p`.
  2. **중·장기(`24, 36, 48, 60`m)**: 각 기간의 성숙 선정 회차 합산에서 `flat` 및 `drift` 기준선과 기본 스플라인 기준선 모두 대비 `MAE` 우위, **연환산 수익률(CAGR) 기준 `|Bias| <= 2.5%p/년`**, 개별 성숙 회차에서 기준선 대비 연환산 MAE 악화 `<= 0.75%p/년`.
  3. **구간 예측(`quantiles=[0.1, 0.5, 0.9]`) 검증**: 전 기간 `p10 <= p50 <= p90` 위반 0건, 성숙 평가 표본에서 80% 구간 경험적 포함률(Coverage)이 `70% ~ 90%` 범위 내 위치.

---

### 3-4. 중·장기 표준 레시피 설계 (`backend/models/`)

기존 `JointCurve.basis()`(`curvature = h*(h-6)/72`)는 형식 1/기존 3기간 재현용으로 그대로 보존하고, 7기간 학습용으로 아래 두 레시피 틀을 `backend/models/`에 추가한다.

#### (1) `spline_curve` (7기간 기준선 레시피)
- 매듭(knot) $K = (0, 6, 12, 24, 36, 60)$ 위의 조각선형(piecewise-linear) 기저 함수를 사용해 $h=60$에서도 곡률 발산이 전혀 일어나지 않게 한다.
- 인접 구간 연간 기울기 차이에 $L_2$ 거칠기 패널티를 부여하고 `half_life`(시간 감쇠 가중치, `m + h + 2` 성숙월 기준 지수 감쇠)를 지원한다.

#### (2) `hierarchical_gbm` (중·장기 주력 2단계 계층 분해 + 분위수 레시피)
단일 트리가 희소한 개별 단지 패널만으로 5년 거시 사이클을 동시에 외삽하면 과적합·편향이 커지므로, 예측값을 **자치구 지수 경로**와 **단지·평형 초과수익률**로 분해한다:
$$\hat{y}_{i,d,m,h} = \hat{R}_{d,m,h}^{\text{district}} + \hat{\alpha}_{i,m,h}^{\text{excess}}$$
1. **1단계 — 자치구 지수 경로 모델 ($\hat{R}_{d,m,h}^{\text{district}}$)**:
   - 대상 정답: $\ln(I_{d, m+h} / I_{d, m-2})$ (`2004-01` ~ `cutoff - h - 2`, 25개 구 × 월별 밀집 시계열).
   - 입력: 기준금리·주담대 실질금리·장단기 금리차·CPI·M2·CSI·전세지수 괴리율·서울/수도권 착공·인허가·미분양·세대수 증감률.
2. **2단계 — 단지·평형 초과수익률 모델 ($\hat{\alpha}_{i,m,h}^{\text{excess}}$)**:
   - 대상 정답: $y_{i,m,h} - \ln(I_{d, m+h} / I_{d, m-2})$.
   - 입력: 평형·연식·용적률(`recon_headroom`)·세대수·주차·역세권·착공 확정 예정역(`uc_station_dist_m`, `uc_months_to_open`)·주변 정비사업 물량·단지 상대 모멘텀(`peer_trend6`, 동 대비 상대 가격).
   - 기간 그룹별(단기 `3,6,12` / 중기 `24,36` / 장기 `48,60`) GBDT(LightGBM/CatBoost/HGB) + Pinball Loss(`alpha = 0.1, 0.5, 0.9`) 및 최근 성숙 잔차 기반 Conformal 보정(Split Conformal Quantile Regression)으로 보정된 80% 예측 구간을 함께 산출한다.

---

### 3-5. 예측 가능 범위 확대(T3) 및 신뢰 등급 규격

1단계 광진구 실측 결과(전체 734개 면적군 중 현행 `ok` 15.0%, `count12 >= 1` 완화 시 30.4%, 18개월 창 지수보정 시 52.5%)를 바탕으로 3단계 신뢰 등급을 정의한다.

| 등급 (`confidence_tier`) | 조건 | 기준가격(`log_current`) 산출 | UI 표시 방식 |
|---|---|---|---|
| **`high` (표준)** | `count12 >= 3` & 최근 6개월 거래 존재 (현행과 동일) | 최근 6개월 거래 중앙가 (+ 현행 지역지수 보정) | 기본 표시 |
| **`medium` (거래 희소)** | `count12 in {1, 2}` & 최근 6개월 거래 존재 (`panel.parquet`의 `eligible=False` 행) | 최근 6개월 거래 중앙가 (+ 지역지수 보정), `peer_trend6`·동 추세로 모멘텀 보완 | `"최근 거래 적음 (참고용)"` 배지 + 넓은 예측구간 |
| **`low` (장기 미거래 보정)** *(2차 개방)* | 최근 6개월 거래 없음 & `m-19 ~ m-8`(7~18개월 전) 거래 1건 이상 | 마지막 거래월 $t_{\text{last}}$ 가격을 $I_{d, m-2}/I_{d, t_{\text{last}}}$로 시점 보정 | 별도 검증 통과 후 개방 (`allow_indexed_18m=true`) |

- `model_inputs` 테이블에 `confidence_tier text NOT NULL DEFAULT 'high'` 열을 추가한다. `promote_model.py`는 산출물의 `eligibility.min_count12` 설정에 맞춰 운영 `refresh.publish`가 생성하는 대상 행 범위와 일치하는지 검증한다.

---

## 4. 트랙 D — DB 스키마·백엔드 API·프론트엔드 UI 설계

### 4-1. DB 스키마 변경 (`backend/db/long_horizon.sql` 신규 추가 및 초기 SQL 동기화)

새 볼륨 초기화(`db/*.sql` 알파벳순 실행)와 기존 운영 볼륨 온라인 반영(`psql -f backend/db/long_horizon.sql`) 양쪽에서 멱등(idempotent)하게 동작하도록 작성한다.

1. **기간 `CHECK` 제약 확장**:
   - `saved_comparisons`: `months IN (3, 6, 12)` → `months IN (3, 6, 12, 24, 36, 48, 60)`
   - `forecast_backtest_metrics`: `horizon IN (3, 6, 12)` → `horizon IN (3, 6, 12, 24, 36, 48, 60)`, `model IN ('seoul', 'flat')` → `model IN ('seoul', 'flat', 'drift')`
   - `forecast_outcomes`: `horizon IN (3, 6, 12)` → `horizon IN (3, 6, 12, 24, 36, 48, 60)`
2. **예측 스냅샷 정규화 (`forecast_snapshot_horizons`)**:
   - 기존 `forecast_snapshots`는 메타 헤더(`month, complex_id, area_group, district, representative_area, log_current, indexed_reference, confidence_tier, model_sha256, model_cutoff, updated_at`)를 유지하고(기존 `served_log_3/6/12`, `return_3/6/12`는 `NULL` 허용으로 완화해 하위 호환 유지), 기간별 예측치와 구간은 정규화 자식 테이블에 기록한다:
     ```sql
     CREATE TABLE IF NOT EXISTS forecast_snapshot_horizons (
         month text NOT NULL,
         complex_id text NOT NULL,
         area_group integer NOT NULL,
         horizon smallint NOT NULL CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60)),
         served_log double precision NOT NULL,
         return_pct double precision NOT NULL,
         low_pct double precision,
         high_pct double precision,
         PRIMARY KEY (month, complex_id, area_group, horizon),
         FOREIGN KEY (month, complex_id, area_group)
             REFERENCES forecast_snapshots(month, complex_id, area_group) ON DELETE CASCADE
     );
     ```
   - 마이그레이션 시 기존 `forecast_snapshots`에 저장된 `3, 6, 12`개월 값을 `forecast_snapshot_horizons`로 자동 백필(`INSERT ... ON CONFLICT DO NOTHING`)한다.
   - `forecast_tracking.save_outcomes()`는 `forecast_snapshot_horizons`를 조회해 성숙한 모든 `horizon`을 동일 로직으로 채점한다.
3. **신규 원천 데이터 테이블 4종**:
   - `facility_planned_stations`, `district_monthly_indicators`, `redevelopment_projects`, `complex_building_info`
4. **`model_inputs` 확장 열**:
   - `ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS confidence_tier text NOT NULL DEFAULT 'high';`

---

### 4-2. 백엔드 API 응답 규격 (`backend/inference.py`, `backend/main.py`)

기존 클라이언트가 읽는 모든 필드는 이름·타입 변경 없이 그대로 유지하고, 중·장기·구간·신뢰등급 필드를 추가한다.

```json
{
  "complex_id": "서울특별시 광진구 광장동|...|...",
  "area_group": 84,
  "representative_area": 84.82,
  "as_of": "2026-11",
  "model_version": "hierarchical_gbm@2026-11-20261205",
  "confidence_tier": "high",
  "reference_price_manwon": 168500.0,
  "forecasts": [
    {
      "months": 3,
      "horizon_group": "short",
      "price_manwon": 170200.0,
      "return_percent": 1.01,
      "cagr_percent": null,
      "low_price_manwon": 164100.0,
      "high_price_manwon": 176500.0,
      "low_return_percent": -2.61,
      "high_return_percent": 4.75
    },
    {
      "months": 60,
      "horizon_group": "long",
      "price_manwon": 198400.0,
      "return_percent": 17.74,
      "cagr_percent": 3.32,
      "low_price_manwon": 169000.0,
      "high_price_manwon": 232800.0,
      "low_return_percent": 0.30,
      "high_return_percent": 38.16
    }
  ]
}
```
- **연환산 수익률(`cagr_percent`) 공식**: $h \ge 12$일 때 $100 \times \left((1 + r/100)^{12/h} - 1\right)$로 계산해 3개월·5년 수익률을 사용자가 직관적으로 비교할 수 있게 한다($h < 12$에서는 `null`).
- **지역지수 기준가격 예외(`indexed_reference.py`)**: 강남구(`11680`)의 12개월 예외 규칙은 기존 단기(`12`m)에만 한정하거나 `uses_indexed_reference(district, months)`에서 $h \ge 24$에 대한 검증 결과를 반영하도록 명시적으로 관리한다.
- **`/api/complexes` 및 구별 단지 목록**: `predictable` 불리언 옆에 `confidence_tier`(`"high" | "medium" | null`)를 함께 내려주어 목록에서도 예측 가능 등급을 구분 표시한다.

---

### 4-3. 프론트엔드 UI 확장 (`frontend/src/app.jsx`)

1. **산출물 적응형 기간 탭**:
   - 응답 `forecasts` 배열에 포함된 `months` 목록에 따라 자동으로 탭을 구성한다.
   - 현행 모델(`3, 6, 12`개월) 서빙 중에는 기존 `3개월 / 6개월 / 12개월` 탭만 보이며, 7기간 모델 승격 즉시 **단기(`3개월 · 6개월 · 1년`) · 중기(`2년 · 3년`) · 장기(`4년 · 5년`)** 2단 또는 그룹형 선택기로 전환된다.
2. **중·장기 전용 정보 표시**:
   - $h \ge 24$ 선택 시 **누적 예상 변동률(`+17.7%`)과 연평균 변동률(`연평균 +3.3%`)**을 함께 표시한다.
   - `low_price_manwon` / `high_price_manwon`이 존재하면 예상 가격 카드와 경로 차트에 **80% 예측 범위(`16.9억 ~ 23.3억`) 음영 밴드**를 렌더링하고, 장기일수록 거시·공급 변수에 따른 불확실성 폭이 넓어짐을 한눈에 보여준다.
   - `confidence_tier === "medium"`인 단지는 가격 옆에 `"최근 거래 적음 · 단지/동 추세 보완"` 안내 배지를 표시한다.
3. **비교함(`saved_comparisons`) 및 예측 성능 화면(`/api/performance`)**:
   - 비교 저장 기간 선택기를 가용 예측기간 전체(`3, 6, 12, 24, 36, 48, 60`개월)로 확장한다.
   - 예측 성능 탭에서 단기(3·6·12개월)와 중·장기(2·3·4·5년) 백테스트 지표(`seoul` vs `flat` vs `drift`) 및 장기 회차(`F2018~F2024`) 요약을 조회할 수 있게 한다.

---

## 5. 3단계(구현) 작업 순서 및 검증 계획

구현 단계에서는 아래 순서대로 모듈 단위 커밋·테스트를 진행하며, 모든 단계에서 기존 운영 서비스(`joint_model.joblib` 형식 1) 회귀가 없음을 확인한다.

| 단계 | 작업 내용 | 주요 대상 파일 | 검증 테스트 |
|---|---|---|---|
| **Step 1** | 크롤러 3종 공식 Open API 전환 + `compose.yaml` 키 연결 + 참조 거시 파일 5종 API 정밀도 재정렬 | `facilities.py`, `fetch_macro.py`, `compose.yaml`, `macro_raw.csv`, `seoul_audit_indexes.csv` | `test_facilities.py`, `test_mortgage.py`, `test_seoul_reference.py` |
| **Step 2** | 예정역 시드(`planned_stations.json`) 12개 미확보 좌표 지오코딩 완결·과거 4개 연장선 보강·기개통 민자노선(`신분당선·GTX-A·별내선`) 시드 보완 + `planned_stations.py` 구현 | `facilities_seed/planned_stations.json`, `stations.json`, `station_openings.json`, `planned_stations.py`, `facilities.py` | `test_stations.py`, `test_planned_stations.py`(신규) |
| **Step 3** | 신규 수집기 3종(`macro_series.py`, `redevelopment.py`, `building_ledger.py`) 및 공급자 4종(`planned_stations`, `supply_pipeline`, `long_macro`, `complex_fundamentals`) 구현 | `macro_series.py`, `redevelopment.py`, `building_ledger.py`, `feature_providers/*.py`, `feature_registry.py` | 공표일(`available_at`) 누출 차단 테스트, 자기 단지 정비사업 제외 테스트, 합성 입력 단위 테스트 |
| **Step 4** | 7기간 모델 계약(`ALL_HORIZONS`, `quantiles`, `eligibility`), 중·장기 6개월 지수보정 타깃(`y24~y60`), `F2018~F2025` 폴드, `drift` 기준선, `spline_curve` & `hierarchical_gbm` 레시피 틀 구현 | `model_contract.py`, `features.py`, `model_lab/folds.py`, `model_lab/export_panel.py`, `model_lab/compare_models.py`, `models/*.py` | `test_model_contract.py`, `test_export_panel.py`, `test_compare_models.py`, 형식 1 `3,6,12`m 예측 불변 테스트 |
| **Step 5** | DB 스키마 확장(`db/long_horizon.sql`), `forecast_tracking.py` 정규화 스냅샷, `/api/predict`·`/api/complexes`·`/api/performance` 응답 확장, 프론트엔드 단기/중기/장기 탭·구간 차트·신뢰배지 구현, `Dockerfile` 동기화 | `db/long_horizon.sql`, `forecast_tracking.py`, `inference.py`, `main.py`, `frontend/src/app.jsx`, `Dockerfile` | `test_forecast_performance.py`, `test_promote_model.py`(`ShippedFilesTests`), 프론트엔드 빌드 검증 |
| **Step 6** | 수동 일괄 데이터 적재 실행 → `export_panel.py --asof 2026-11` 추출 → 골든 케이스(`golden_cases.json`) 생성 → 모델 담당자 재현 키트(`requirements-model.txt`, 인수인계 문서) 완성 | 운영 DB 및 `/audit/panel-2026-11`, `model_lab/golden_cases.json` | 25개 구 전 기간 패널 무결성·해시 검증, `check_golden.py` 오프라인·온라인 일치 확인 |

### 수동 데이터 적재 실행 순서 (Step 6 실행 시 1회 수행)
> ※ 월 1일 `05:30 ~ 07:30 KST` 정기 월간 갱신 시간대만 피해 실행한다(국토부 API 일일 한도는 운영계정 100만 회로 여유 충분).

1. `psql`로 `backend/db/long_horizon.sql` 적용 및 컨테이너 재빌드(`api`, `updater`, `web`)
2. `facilities.py refresh` (`SEOUL_DATA_API_KEY` 공동주택 + 보강 역 카탈로그 적재)
3. `station_openings.py load` 및 `planned_stations.py load` (`report`로 미매칭 0건 확인)
4. `supply_areas.py` (미수집 단지 공급면적·전용률 완료 후 `.env`의 임시 `JIPFIT_SUPPLY_MINUTES=150` 제거)
5. `building_ledger.py collect` (단지별 용적률·건폐율·대지면적 적재)
6. `redevelopment.py snapshot` (사업별 인가 이력·계획 세대수·좌표가 검증된 공표본을 사용하며, 적재는 별도 승인 후 실행)
7. `macro_series.py refresh` 및 `fetch_macro.py --refresh` (ECOS·KOSIS 거시·전세지수·착공·미분양·세대수 적재)
8. `rent_trades.py collect && rent_trades.py sync && rent_trades.py report` (2011-01~ 전월세 실거래 일괄 적재 및 단지 매칭 확인)
9. `python -m model_lab.export_panel --asof 2026-11 --output /audit/panel-2026-11` 및 `select_golden.py` 실행
