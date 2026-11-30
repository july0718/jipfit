# 모델 개선 환경 설계명세서 (3차, 백엔드)

작성 2026-12-01 · 대상 브랜치 `backend` · 입력: `plan-model-improvement.md` §8의 요청 B1~B7(B8 공시가격은 발표 이후)
목적: 모델 담당자가 W1~W8을 **백엔드를 기다리지 않고** 패널만으로 실행할 수 있게 한다.

## 0. 원칙

- 운영 동작은 바꾸지 않는다. 운영 DB에는 기존 테이블 `district_monthly_indicators`에 행만 더한다. 스키마 변경은 없다.
- **패널 재내보내기(3.5~4.5시간)를 피한다.** 새 피처는 "구 × 월" 단위 extra CSV로 기존 패널에 붙여 실험한다. 운영 공급자는 같은 계산 함수를 쓴다.
- 실험 도구는 모두 오프라인이고 DB 없이 돈다(패널 디렉터리와 CSV만 읽음).
- 테스트는 컨테이너에서 실행한다: `docker compose run --rm --no-deps -v "<repo>/backend:/app" updater python -m unittest <모듈>`. 이미지 빌드와 운영 컨테이너 재기동은 하지 않는다.

## 1. 구현 묶음과 파일 소유

| 묶음 | 요청 | 소유 파일(이 묶음만 수정) |
|---|---|---|
| **A 비교** | B1 판정 변경, B3 행별 예측·분해 | `model_lab/compare_models.py`, `test_compare_models.py` |
| **B 실험** | B2 실행기·요약·피처 그룹, 구 단위 extra 조인, B4 국면 패널 | `feature_registry.py`, `model_lab/panel.py`, 신규 `model_lab/experiment.py`, `model_lab/summarize.py`, `model_lab/regime_panel.py`, `test_feature_registry.py`, 신규 `test_experiment.py`, `test_regime_panel.py` |
| **C 데이터** | B5 R-ONE·청약통장, B6 국면 나이 | 신규 `reb_stats.py`, `feature_providers/district_indicators.py`, `feature_providers/regime_age.py`, `Dockerfile`, `compose.yaml`, 신규 `test_reb_stats.py`, `test_regime_age.py` |
| 문서(백엔드 담당 직접) | B7 | `operations/model-promotion.md`, README |

묶음 사이 계약은 §2(피처 이름)와 §3(구 단위 extra CSV 형식)뿐이다.

## 2. 피처 이름과 그룹 (계약)

`feature_registry.FEATURE_GROUPS: dict[str, tuple[str, ...]]`(묶음 B가 정의):

| 그룹 | 피처 |
|---|---|
| `activity` | `act_seoul_count3`, `act_seoul_count_change`, `act_seoul_count_yoy`, `act_seoul_trend6`, `act_district_count3`, `act_district_count_change`, `act_district_count_yoy`, `act_district_trend6`, `act_dong_count_change`, `act_dong_trend6`, `peer_trend6`, `peer_n` |
| `macro` | `mortgage_rate`, `mortgage_rate_change_3m`, `mortgage_spread`, `real_mortgage_rate`, `term_spread`, `m2_yoy`, `housing_csi`, `cpi_yoy` |
| `jeonse` | `jeonse_ratio`, `jeonse_n`, `jeonse_ratio_dong`, `district_jeonse_index_change_12m`, `district_sale_to_jeonse_gap` |
| `supply` | `seoul_starts_12m_ratio`, `seoul_starts_36m_ratio`, `metro_starts_24m_ratio`, `metro_permits_36m_ratio`, `seoul_unsold_log`, `metro_unsold_change_6m`, `district_hh_growth_12m` |
| `complex` | `vl_rat`, `recon_headroom`, `log_households`, `station_dist_m`, `lines_1km`, `uc_station_dist_m`, `elem_school_dist_m` |
| `regime_age` (신규, 묶음 C) | `district_index_change_24m`, `index_drawdown_60m`, `months_since_index_peak`, `months_since_index_trough`, `index_accel_12m` |
| `sentiment` (신규, 묶음 C) | `sale_supply_demand`, `sale_supply_demand_change_3m`, `jeonse_supply_demand`, `jeonse_supply_demand_change_3m`, `district_rent_index_change_12m`, `outsider_buy_share_6m`, `subscription_accounts_yoy` |

기준 피처 세트: `core`(현행 18개), `core-time`(`time_index` 제외 17개).

### 2-1. regime_age 정의 (기준월 m, 자치구 아파트 매매지수 I, `available_at ≤ m 1일`인 값만)

t = 공표된 마지막 지수월.
- `district_index_change_24m` = ln(I_t / I_{t−24})
- `index_drawdown_60m` = ln(I_t / max(I_{t−59..t}))  (≤ 0)
- `months_since_index_peak` = t − argmax(I_{t−59..t}) (개월)
- `months_since_index_trough` = t − argmin(I_{t−59..t})
- `index_accel_12m` = ln(I_t/I_{t−12}) − ln(I_{t−12}/I_{t−24})
값이 부족하면 NaN.

### 2-2. sentiment 정의

| 피처 | 원천 | 단위 | 공표 규칙(보수적) |
|---|---|---|---|
| `sale_supply_demand` | R-ONE `A_2024_00076`(월) 매매수급동향 지수, 자치구가 속한 권역 값 | 지수(100 = 균형) | 관측월 M → 익월 말일 |
| `sale_supply_demand_change_3m` | 위 값 − 3개월 전 값 | pt | 같음 |
| `jeonse_supply_demand` (+ `_change_3m`) | `A_2024_00077`(월), 권역 | 지수 | 같음 |
| `district_rent_index_change_12m` | `A_2024_00055` 월세가격지수(구) ln 12개월 변화 | log | 같음, 2015-06 이전 NaN |
| `outsider_buy_share_6m` | `A_2024_00609` 매입자거주지별 아파트매매거래(구): 최근 6개월 합에서 **서울 이외 거주자 매입 비중** | 비율 | 같음 |
| `subscription_accounts_yoy` | 청약홈 `ApplyhomeBnkbStatSvc/v1/getBnkbAcnutDpstStat` 서울(`SUBSCRPT_AREA_CODE=100`) 전체 통장 수(1순위+2순위, 모든 통장 종류 합)의 전년동월비 | % | 관측월 M → 익월 말일 |

권역 매핑(R-ONE 분류): 도심권 = 종로·중구·용산, 동북권 = 성동·광진·동대문·중랑·성북·강북·도봉·노원, 서북권 = 은평·서대문·마포, 서남권 = 양천·강서·구로·금천·영등포·동작·관악, 동남권 = 서초·강남·송파·강동. R-ONE 응답의 `CLS_FULLNM`(예 `서울>강북지역>동북권`)으로 매칭하고, 매칭되지 않는 권역이 있으면 수집을 실패시킨다.

## 3. 구 단위 extra CSV (실험 경로, 묶음 B가 읽고 묶음 C가 만든다)

- 파일 `x.csv` + `x.features.json`(기존과 같은 선언: unit, asof, missing, source, description).
- 열: `district`(5자리 코드), `month`(YYYY-MM, 관측월), `available_at`(YYYY-MM-DD), 피처 열들.
- `asof`는 `release`만 허용. 조인은 기존 `join_extra`의 merge_asof 규칙(`available_at ≤ 기준월 1일`인 최신 값)을 **district 단위로** 적용한다. 패널 행의 `district`로 붙인다.
- 기존 `complex_id` 키 CSV는 그대로 지원한다. 둘을 판별하는 기준은 `complex_id` 열이 있는지 여부다.
- 금지 목록·누출 경고 검사는 기존과 같다.

## 4. 묶음 A — 비교 도구 (B1, B3)

### 4-1. 판정 (B1)
- `judge()`의 단기 Bias 조건을 바꾼다: **선정 회차별 |Bias| 평균(후보) ≤ 같은 값(기준)**, 기간별로. 선정 합산 \|Bias\|는 보고만 하고 판정에서 뺀다.
- 회귀 회차: MAE 악화 ≤ 0.5%p는 유지한다. `regression_bias`(F2025 기간별 Bias 변화)를 보고에 더한다. 판정에는 넣지 않는다.
- `headline`: `"12개월 회차별 |Bias| 평균: 기준 a → 후보 b · 선정 합산 MAE 3/6/12: Δ… · F2025 MAE Δ…"`.
- 상수와 규칙 문구는 docstring과 `report["verdict"]["rules"]`에 반영한다. 중·장기 판정은 그대로 둔다.

### 4-2. 행별 예측과 분해 (B3)
- `--save-predictions`: `predictions.parquet`(fold, horizon, model, complex_id, area_group, month, district, dong, count12, y, prediction; 로그수익률 단위)를 저장한다. 기본값은 끔.
- 항상 `decomposition.csv`를 쓴다: fold × horizon × model마다 n, MAE, Bias, (구 × 월)·(서울 × 월) 공통 성분 제곱 비중, 공통 성분을 뺀 MAE. 정의는 `jipfit-model-lab/experiments/m0_decompose.py`와 같다(오차 = 100·expm1(pred) − 100·expm1(y)).
- `report.json`에 기간별 선정 회차 (구 × 월) 공통 비중 평균을 넣는다.

## 5. 묶음 B — 실험 실행기, 구 단위 조인, 국면 패널 (B2, B4)

### 5-1. `python -m model_lab.experiment`
```text
python -m model_lab.experiment --lab /audit --name E10 --recipe joint_curve \
    --base core-time --groups activity,macro [--extra /audit/extra/sentiment.csv ...] \
    [--spec-set half_life=36] [--folds all]
```
- `--lab` 아래 `panel-2026-11`(또는 `--panel`), `candidates/<name>`, `reports/<name>`, `experiments/ledger.csv`, `experiments/specs/<name>.json`을 쓴다.
- spec = 레시피 기본 spec(`models/<recipe>.spec.json`) + `--spec-set` 덮어쓰기(JSON 값 파싱) + `features` = base + groups + extra 선언 피처.
- 이미 학습된 `candidates/<name>`이 있고 spec이 같으면 학습을 건너뛴다. spec이 다르면 거부한다.
- 기준선은 `candidates/joint_curve`(없으면 먼저 학습)다.
- 여러 `--extra`를 허용한다(조인 순서대로).
- 실행 시간과 판정을 출력한다.

### 5-2. `python -m model_lab.summarize --lab /audit E1 E10 ...`
실험마다 한 줄: 선정 합산 MAE Δ(3/6/12), 회차별 최대 악화(회차·기간), 회차별 |Bias| 평균(기간별), F2025 MAE Δ, 판정. `--detail`을 주면 회차 × 기간 표를 함께 낸다.

### 5-3. 구 단위 extra 조인
`feature_registry.read_extra/check_extra/join_extra`와 `model_lab/panel.with_extra`가 §3 형식을 받게 한다. `with_extra`는 경로 목록을 받는다(하위 호환: 단일 경로).

### 5-4. 국면 패널 `python -m model_lab.regime_panel --panel DIR --output FILE [--extra ...]`
- 행: (district, month). month는 패널 기준월 범위와 같다.
- 정답: `ry{h}` = ln(I_{m+h} / I_{m−2}), h ∈ (3, 6, 12, 24, 36, 48, 60). I는 패널 `macro/<district>.csv`의 `gwangjin_apt_index`(구별 지수), 사용 가능월은 m+h+2.
- 피처: 패널에서 구 × 월로 같은 값을 갖는 열(거시·구 지수 변화·`act_seoul_*`·`act_district_*`·구 단위 extra)을 그대로, 단지 단위 열은 `log_current` 중앙값·행 수만 둔다.
- 테스트: 합성 macro와 패널로 정답과 사용 가능월을 확인하고, 단지 단위 열이 섞이지 않는지 확인한다.

## 6. 묶음 C — 데이터 (B5, B6)

### 6-1. `reb_stats.py`
```text
python reb_stats.py collect [--start 2012-01] [--end 2026-10]   # R-ONE 4표 + 청약통장 → backend/reb_extra.csv(+ DB 저장 옵션 --db)
python reb_stats.py extra --output DIR                           # §3 형식 sentiment.csv + features.json (25개 구 × 월)
```
- 키: `.env`의 `REB_API_KEY`, `MOLIT_SERVICE_KEY`(odcloud). `compose.yaml`의 updater 환경변수에 `REB_API_KEY`를 추가한다.
- 저장 형식은 `macro_series`와 같다: (district, month, metric, value, available_at). 권역 값은 소속 25개 구 코드로 펼쳐 저장한다. 청약통장은 `SEOUL`.
- R-ONE 호출: `SttsApiTblData.do?KEY&Type=json&pIndex&pSize=1000&STATBL_ID&DTACYCLE_CD=MM&WRTTIME_IDTFR_ID=YYYYMM`. 월별 호출이고 빈 응답은 그 달 미공표로 처리한다. 첫 호출 전에 `SttsApiTblItm.do`로 항목 구조를 확인하고 코드에 기록한다(매입자거주지 항목 이름은 실제 응답에서 확인).
- odcloud 필터는 `cond[...]`를 URL 인코딩하고, 개수는 `matchCount`로 판단한다.
- 키는 출력·로그에 남기지 않는다(오류 메시지에서 가림).
- DB 저장(`--db`)은 `district_monthly_indicators`에 upsert한다(`macro_series.save_db` 재사용).

### 6-2. 공급자
- `feature_providers/district_indicators.py`: §2-2의 7개 피처. `compute(db, keys, anchor)`는 `district_monthly_indicators`를 읽고 없으면 `backend/reb_extra.csv`를 읽는다. 계산은 `reb_stats.features_frame(rows, districts, anchors)` 하나를 공유한다(실험 CSV와 같은 함수).
- `feature_providers/regime_age.py`: §2-1의 5개 피처. 운영에서는 publish가 넘기는 구별 macro 경로(기존 공급자와 같은 방법, `long_macro.py` 참고)를 읽는다. 실험용 CLI `python -m feature_providers.regime_age --panel DIR --output DIR`은 패널 `macro/`에서 §3 형식 CSV를 만든다. 계산 함수 하나를 공유한다.
- 두 공급자 모두 현행 모델이 쓰지 않으므로 운영 예측은 바뀌지 않는다. 실패하면 NaN을 쓰고 진단 열을 남긴다(기존 공급자 규약).

### 6-3. Dockerfile
`reb_stats.py`를 COPY에 추가한다(`ShippedFilesTests` 통과).

### 6-4. 테스트
- 공표 규칙: 관측월 M 값은 M+1 말일 이후 기준월에서만 보인다.
- 권역 매핑: 25개 구 모두 매핑되고, 응답에 권역이 빠지면 실패한다.
- regime_age: 합성 지수로 각 정의 값, 60개월 미만 NaN.
- HTTP는 가짜 응답(fixture)으로 시험한다. 실제 호출 시험은 수동으로 1회만 한다.

## 7. 백엔드 직접 (B7)

- `operations/model-promotion.md`에 "실험 실행" 절을 추가한다: experiment·summarize·regime_panel·extra CSV 만들기 명령.
- 운영 이미지 재빌드는 06:00 갱신 시간을 피해 사용자가 실행한다: `up -d --build --no-deps updater` 후 `api`. 재빌드 전에는 실험 명령에 `-v "${PWD}/backend:/app"`을 붙인다.

## 8. 완료 기준

1. 세 묶음의 테스트와 전체 스위트가 통과한다(컨테이너, pg_dump 테스트 제외).
2. `model_lab.experiment --name E10r --base core-time --groups activity,macro`가 기존 E10 산출물과 같은 예측을 낸다(동등성 확인).
3. `reb_stats.py collect`가 실제 R-ONE·odcloud에서 2012-07 ~ 2026-10을 받는다. `extra`가 만든 CSV로 `experiment --extra`가 학습까지 끝난다.
4. `summarize`가 E1~E10을 한 표로 낸다.
