# B안 서비스 뼈대 — 설계 초안 (1구간에 앞당김, 2구간 마무리)

- 작성: 2026-12-17, 백엔드(Claude 작업 세션), 브랜치 `backend`(A안 병합 `0bb00a4` 위).
- 근거: 기획안 (final) 7-9(B안 구조), 7-10(1단계 확인), 6-3·6-7(설명 합 일치·API), 계약 `contract-mid-horizons.md`.
- 상태: **뼈대 구현 중(12-17, 사용자 시작 승인).** 레시피 이름·spec 키는 2구간 모델 담당이 레시피를 쓸 때 확정한다. 이 문서는 서비스가 레시피에 요구하는 것(인터페이스)과 서비스 쪽 변경 범위만 정한다.

## 1. 핵심 결정: 서비스에 새 입력 경로를 만들지 않는다

B안 = 1단계 구 전망(구 × 월) + 2단계 단지 상대(단지 × 면적군 × 월).

- 1단계의 입력(금리·거시, 구 지수 변화, 구 거래량, 국면 나이 등)은 **구·월마다 한 값**이고, 이미 `model_inputs`의 모든 행에 같은 값으로 들어 있다(`regime_panel.district_columns`가 패널에서 뽑는 열과 같은 종류).
- 그래서 레시피의 `predict(table, months)`가 **행마다 1단계(그 행의 구 열) + 2단계(단지 열)를 더한 로그 변화**를 내면, 서비스는 지금 그대로 돈다. `inference`, 스냅샷, 홈 목록, 승격·골든 경로에 **구 입력 표를 따로 만들지 않는다.**
  - 전제: 1단계 피처는 모두 산출물 `features`에 들어 있다(1단계 ∪ 2단계 ∪ 단기 곡선).
  - 같은 구·월의 행은 1단계 값이 같아야 한다. 레시피 테스트로 고정한다(2구간, 모델).
- 정답의 연결: 1단계 정답 `ry_h = ln(I[m+h] / I[m−2])`, 2단계 정답 `y_h − ry_h`. 둘의 합이 서비스가 내는 `y_h`(단지 로그 변화)다. 서비스의 지수 기준가 보정(`forecast_log_offset`)은 지금처럼 그 위에 얹힌다.

## 2. 레시피가 서비스에 약속할 것 (인터페이스)

| 항목 | 내용 |
|---|---|
| `horizons` | `(3, 6, 12, 24)` 그대로(`ALLOWED_HORIZON_SETS` 변경 없음) |
| `horizon_sources` | 3·6 `"curve"`, 12 `"curve"` 또는 `"two_stage"`, 24 `"two_stage"`. **새 값 `"two_stage"`** |
| `short_model` | 단기 곡선(설명의 모델 보정에 씀, A안과 같음) |
| `predict(table, months)` | 서비스 값. `two_stage` 기간 = 1단계 + 2단계 |
| `predict_stages(table)` | `{"district": (n, H), "relative": (n, H)}`. `two_stage` 기간에서 `district + relative == predict`(1e-12), 그 밖의 기간은 NaN |
| `stage_features` | `{"district": [...], "relative": [...]}`. 설명이 단계별 요인 분해에 씀 |
| 학습 행 | 계약 2장 그대로(중기는 중기 대상 행). 희소 행 중기 생략도 그대로(`served_mask`) |

## 3. 서비스 쪽 변경 (Claude, 계약 7-1 파일)

| 파일 | 변경 |
|---|---|
| `model_contract.py` | `HORIZON_SOURCES`에 `"two_stage"`. `validate_artifact`: `two_stage` 기간이 있으면 모델에 `predict_stages`·`stage_features`가 있어야 함 |
| `explain.py` | `two_stage` 기간의 설명에 `stages` 두 줄을 더함(4장). 모델 보정 0(직접 예측과 같은 규칙) |
| `inference.py` | 변경 없음(1장). 응답 `forecasts`는 지금 모양 |
| `model_lab/promote_model.py` | `two_stage` 기간을 서비스하면 보고서의 1단계 단독 판정 `stage1_verdict.passed`가 `true`여야 함(7-9 "1단계가 지면 B안은 멈춘다") |
| `model_lab/explain_baseline.py` | 1단계 피처의 기준값도 같은 학습 행 중앙값(지금 그대로면 됨, 확인만) |
| 테스트 | 가짜 2단계 모델로: 합 일치, `stages` 응답 모양, 승격 차단 |

## 4. 설명 API (`/api/predict`의 `explanation`, 프론트 2구간)

`two_stage` 기간 항목에만 `stages`가 붙는다. 다른 기간은 지금과 같다.
```json
{"months": 24, "reference_percent": 18.0, "return_percent": 21.3,
 "factors": ["… 지금과 같은 요인 분해(두 단계를 합친 모델 기준) …"],
 "sentences": ["…"],
 "stages": [
   {"key": "district", "label": "구 전망", "percent": 19.0,
    "sentence": "광진구는 2년 뒤 +19.0%로 봅니다(금리·거시 −2.1%p, 지역 시장 흐름 +3.0%p)."},
   {"key": "relative", "label": "단지 상대", "percent_points": 2.3,
    "sentence": "이 단지는 구 평균보다 +2.3%p로 봅니다(단지 특성 +1.8%p)."}]}
```
- 합: `stages[0].percent` = 1단계 로그 변화의 퍼센트, `stages[1].percent_points` = `return_percent − stages[0].percent`. 그래서 **두 값의 합이 `return_percent`와 정확히 같다**("구 평균보다 +y%p"를 그대로 읽게 함). 서비스의 지수 기준가 보정은 단지 쪽(2단계)에 들어간다.
- 단계별 요인: 각 단계의 예측에 묶음 섀플리를 따로 적용한다(단계마다 `reference_percent + Σ factors = 그 단계 값`, 기획 7-9). 2단계는 보정을 `correction`으로 가진다. 문장 틀은 `explain.py`의 `STAGE_SENTENCES` 표.

## 5. 승격·판정 (2구간, 모델과 함께 확정)

- 보고서 키 `stage1_verdict`: `{"passed": bool, "horizons": {"12": {...}, "24": {...}}}` — 구 지수 정답에서 1단계 MAE가 drift와 A안 구 평균보다 낮은지(7-9). 계산은 `compare_models`(모델 담당), 차단은 `promote_model`(백엔드).
- 일반 `verdict`·`mid12_verdict`는 A안과 같은 규칙. 12개월 출처가 `"two_stage"`면 `mid12_verdict`의 직접 쪽이 2단계 값이다(키 이름 그대로, `served` 값만 `"two_stage"`).

## 6. 1구간에서 할 것 / 하지 않을 것

| 1구간(지금, 빈 시간) | 2구간 |
|---|---|
| 이 문서 승인 | 레시피 이름·spec 키 확정(모델) |
| 3장의 `model_contract`·`explain`·`promote_model` 뼈대와 가짜 모델 테스트(약 3~4시간) | 레시피와 `predict_stages` 구현, `stage1_verdict` 계산(모델) |
| — | 화면의 두 줄 표시(프론트), 통합 확인·운영 문서(백엔드) |

## 7. 승인할 선택지

| # | 선택지 | 초안의 결정 | 다른 길 |
|---|---|---|---|
| 1 | 1단계 입력 | 단지 행에 이미 있는 구 열을 그대로 씀(새 입력 경로 없음) | 구 × 월 입력 표를 DB·refresh에 새로 만듦 — 서비스 경로 전체를 다시 검증해야 함 |
| 2 | 출처 이름 | `horizon_sources`에 `"two_stage"` 추가 | 레시피 이름을 그대로 출처로 씀 |
| 3 | `stages`의 합 | 단지 상대 = 예상 변화율 − 구 전망(퍼센트 합이 정확히 맞음, 12-17 구현) | 각 단계를 따로 퍼센트로 바꾸고 합은 읽기용 |
| 4 | 1단계 단독 판정 | 승격 차단 조건(`stage1_verdict.passed`) | 보고만 함 |
