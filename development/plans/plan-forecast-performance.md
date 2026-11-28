# 예측 성능 화면 설계 (개선 과제 1)

> 작성 2026-11-28. 이 파일은 커밋하지 않는 작업 계획서다.
> 기준 코드: `backend` = `8847ec0` (main `2cdd5f5` + 백업 스크립트 1커밋).
> 구현: Sonnet. 작업 브랜치 `backend`, 커밋만 하고 푸시하지 않는다.

## 0. 한눈에 보기

웹사이트 머리글에 **"예측 성능"** 버튼을 두고, 누르면 예측이 얼마나 맞았는지를 두 가지로 보여 준다.

| 구분 | 무엇 | 언제부터 보이나 |
| :--- | :--- | :--- |
| **과거 검증(백테스트)** | 2025-04까지의 자료로만 학습한 모델이 2025-04~09(추세는 ~2026-06) 기준 예측을 얼마나 맞혔는지. 기간별·구별·기준월별 MAE, Bias, 방향 적중률, 커버리지와 "가격 그대로" 비교 기준 | 운영자가 한 번 평가·가져오기를 하면 바로 |
| **실시간 추적** | 운영 중인 모델이 매달 실제로 낸 예측을 저장해 두고, 결과가 나오면 실제 거래가와 비교 | 기록은 배포 다음 달(≈2026-12)부터, 첫 3개월 결과 ≈2027-05, 6개월 ≈2027-08, 12개월 ≈2028-02 |

```
updater (일간 06:00)
  refresh_many → … → sync_facilities → snapshot_forecasts → evaluate_forecast_outcomes   (신규 두 단계)
                                              │                        │
                                   forecast_snapshots          forecast_outcomes
운영자 (한 번)                                  │                        │
  train_seoul --cutoff 2025-04                 └──────────┬─────────────┘
  evaluate_seoul_holdout (+ --test-end)                   │
  import_backtest → forecast_backtest_runs/metrics ───────┤
                                                          ▼
api  GET /api/performance  (집계만)  →  _worker.js 허용  →  화면 "예측 성능" 대화상자
```

## 1. 확인한 사실 (설계 근거)

- **목표값 정의** (`evaluate_districts.audit_panel`): `ppm = price_manwon/area`, (단지, 면적군, 월)별 ppm 중앙값. 기준월 M, 기간 h의 실제값 `y_h = log(median(월 중앙값 for 월 in [M+h-2, M+h])) − log_current`. 입력 이력은 M−19~M−2.
- **결과 확정 규칙**: `M + h + 2 <= 판정 시점`(신고 지연 2개월). 홀드아웃은 판정 시점 2026-11.
- **거래 필터** (`train_seoul.read_trades`): `NOT is_cancelled`, `complex_training_exclusions`의 `exclude_from` 이후 제외, `built` 1~계약연도, `area>0`, `price_manwon>0`. `contract_date < (asof−1)의 1일`.
- **지표** (`evaluate_seoul_holdout.aggregate`): `error = 100·expm1(pred) − 100·expm1(y)`. `mae_pp`, `bias_pp`, `direction_pct = sign(pred)==sign(actual) 비율`, `coverage_pct = scored/eligible`. `eligible` = 그 기준월 패널 행 수, `scored` = 실제값이 있는 행 수.
- **홀드아웃 산출물** (`evaluate_seoul_holdout.py --model --output-prefix`): `<prefix>-summary.csv`(horizon, model), `-district.csv`(district, horizon, model), `-month.csv`(month, horizon, model), `-detail.csv`, `-seoul-residuals.csv`(**단지별, 공개 금지**), `-price-*.csv`, `-seoul-reference.json`. 모델 cutoff가 2025-04가 아니면 거부. 모델은 seoul, gwangjin_2025, flat.
- `seoul_reference.build_reference`는 시험월이 2025-04~09가 아니면 거부한다 → 시험 기간을 늘리면 이 단계는 건너뛰어야 한다.
- `backend/holdout-output/`은 비어 있다. 2025-04 모델 파일도 지금 없다 → 운영자가 다시 만들어야 한다.
- **운영 예측** (`inference.forecast`): `growth = model.predict(rows, months=(3,6,12))`. `JIPFIT_INDEXED_REFERENCE=1`이고 `indexed_log_current`가 유한하면 기준 로그가 지수 보정값으로 바뀐다. 강남구 12개월만 원래 로그를 쓴다(`uses_indexed_reference`). 반환 `price_manwon = exp(forecast_log + rate)·area`, `return_percent = 100·expm1(forecast_log − log_current + rate)`.
- `/api/predict`는 `model_inputs`에서 `district_input_months`의 그 구 월(=현재 기준월)을 읽는다. `refresh.publish`는 (기준월, 구) 단위로 지우고 다시 넣으므로 지난달 행은 남지만, 그 달 동안 매일 바뀐다.
- updater는 api와 같은 `backend/Dockerfile` 이미지이고 `joint_model.joblib`, `inference.py`가 들어 있다. 그러나 **updater 환경에는 `JIPFIT_INDEXED_REFERENCE`가 없다** (compose.yaml).
- Dockerfile은 `.py`와 `db/*.sql`을 **명시적으로 COPY**한다. 새 파일은 거기에 추가해야 한다.
- 스키마: api `lifespan`과 `refresh.ensure_schema()`가 advisory lock 1121506 아래에서 `db/*.sql`을 실행한다. db 컨테이너는 처음 볼륨을 만들 때 `backend/db/*.sql`을 이름 순으로 실행한다(→ 새 SQL은 서비스가 만드는 표에 의존하면 안 된다. 11-28 init 순서 버그 참고).
- 일간 작업(`refresh.main.daily_worker.job`)은 실패 라벨 목록을 돌려주고, 비어 있지 않으면 `run_slot`이 600초 뒤 최대 3번 다시 돈다. `sync_facilities()`가 같은 방식의 본보기다.
- 화면: React 18 + esbuild, 차트 라이브러리 없음(`PriceCharts.jsx`가 SVG를 직접 그림). 머리글에 "단지 비교" 버튼 → `Comparison` `<dialog>`. API 호출은 `fetch(url,{signal,cache:"no-store"})`.
- Cloudflare `_worker.js`의 `methods`에 없는 경로는 막힌다.

## 2. 과거 검증(백테스트)

### 2.1 평가 스크립트 보완 — `evaluate_seoul_holdout.py`

- `--test-end YYYY-MM` 추가(기본 `2025-09`). 시험월 = 2025-04 ~ test-end. 판정 시점 `ASOF=2026-11`은 그대로. 각 (월, h)는 기존처럼 `month + h + 2 > ASOF`면 건너뛴다 → 2026-06까지 넣으면 3개월만 2026-06까지, 6개월은 2026-03까지, 12개월은 2025-09까지 채점된다.
- test-end가 기본값이 아니면 `build_reference`·교차 검증·`-seoul-reference.json` 쓰기를 **건너뛴다**(공개 기준 자료는 2025-04~09 고정). 나머지 CSV는 그대로 쓴다.
- 시험 기간을 늘렸을 때 지수 파일(`load_monthly_macro`)이 그 달들을 다 덮는지 확인한다. 못 덮으면 오류로 멈추고, 덮는 마지막 달을 보고한다(조용히 줄이지 않는다).
- 기본값으로 돌렸을 때 결과가 지금과 **완전히 같아야** 한다(테스트로 확인).

### 2.2 DB 표 — 새 파일 `backend/db/forecast_performance.sql`

```sql
CREATE TABLE IF NOT EXISTS forecast_backtest_runs (
  role text PRIMARY KEY CHECK (role IN ('official','trend')),   -- official: 2025-04~09, trend: 확장 기간
  model_sha256 text NOT NULL CHECK (model_sha256 ~ '^[0-9a-f]{64}$'),
  model_cutoff text NOT NULL,         -- '2025-04'
  test_start text NOT NULL, test_end text NOT NULL, as_of text NOT NULL,
  imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS forecast_backtest_metrics (
  role text NOT NULL REFERENCES forecast_backtest_runs(role) ON DELETE CASCADE,
  scope text NOT NULL CHECK (scope IN ('horizon','district','month')),
  horizon smallint NOT NULL CHECK (horizon IN (3,6,12)),
  district text NOT NULL DEFAULT '',  -- 구 코드(5자리), scope='district'만
  month text NOT NULL DEFAULT '',     -- 'YYYY-MM', scope='month'만
  model text NOT NULL CHECK (model IN ('seoul','flat')),
  eligible integer NOT NULL, scored integer NOT NULL,
  mae_pp double precision, bias_pp double precision,
  direction_pct double precision, coverage_pct double precision,
  PRIMARY KEY (role, scope, horizon, district, month, model)
);
```

실시간 추적 표(3.1)도 같은 파일에 둔다. **다른 표에 대한 FK는 두지 않는다**(단지 삭제 `delete_complexes.py`를 막지 않게, init 순서에도 안전하게). 이 파일을 api `lifespan`과 `refresh.ensure_schema()`의 실행 목록에 추가하고 Dockerfile `COPY db/...` 줄에 넣는다.

### 2.3 가져오기 명령 — 새 파일 `backend/import_backtest.py`

```
python import_backtest.py --prefix /audit/holdout-2025-04 --model /audit/seoul-2025-04.joblib --role official
python import_backtest.py --prefix /audit/holdout-2025-04-trend --model /audit/seoul-2025-04.joblib --role trend
```

- `--model` 파일의 SHA-256을 계산하고 artifact `cutoff`가 `2025-04`인지 확인한다.
- `-summary.csv`, `-district.csv`, `-month.csv`만 읽는다. `model`이 `seoul`, `flat`인 행만 넣는다(`gwangjin_2025` 제외). **`-detail.csv`, `-seoul-residuals.csv`는 읽지 않는다.**
- 검사: 25개 구가 모두 있는지, 기간이 3/6/12뿐인지, 값이 유한한지, `scored <= eligible`인지. official 역할은 시험월이 정확히 2025-04~09인지, summary의 seoul MAE·Bias가 `frontend/public/metadata/seoul-forecast-reference.json`의 값과 1e-6 안에서 같은지 확인한다(같은 모델을 다시 학습했는지 확인하는 장치. 다르면 멈추고 두 값을 출력).

  > 다시 학습한 모델이 공개 자료를 만든 모델과 SHA가 다를 수 있다(학습 후 거래가 정정·추가됐으므로). 그래서 SHA가 아니라 지표 값을 비교한다. 값이 다르면 **구현자가 임의로 허용폭을 넓히지 말고** 차이를 보고한다.
- 한 트랜잭션에서 그 역할의 run 행을 지우고(CASCADE) 다시 넣는다. 끝나면 역할, 행 수, 기간별 MAE를 출력한다.

### 2.4 운영자 한 번 실행 (문서 `docs/forecast-performance.md`에 적는다)

06:00 전후(05:30~07:30 KST)를 피한다. api 이미지로 일회성 컨테이너를 띄우고, 결과 폴더는 저장소 밖(`..\jipfit-audit\`)에 둔다. 단지별 잔차 CSV가 생기므로 Git·팀공유 폴더에 넣지 않는다.

1. `train_seoul.py --cutoff 2025-04 --output /audit/seoul-2025-04.joblib`
2. `evaluate_seoul_holdout.py --model /audit/seoul-2025-04.joblib --output-prefix /audit/holdout-2025-04`
3. `evaluate_seoul_holdout.py ... --output-prefix /audit/holdout-2025-04-trend --test-end 2026-06`
4. `import_backtest.py` 두 번(official, trend)

정확한 `docker compose run` 명령(볼륨, 환경 변수)은 구현자가 compose.yaml을 보고 확정해 문서에 적는다. 걸린 시간도 적는다.

## 3. 실시간 추적

### 3.1 DB 표 (같은 SQL 파일)

```sql
CREATE TABLE IF NOT EXISTS forecast_snapshots (
  month text NOT NULL,                    -- 예측 기준월 = 그 구의 model_inputs 기준월
  complex_id text NOT NULL, area_group integer NOT NULL,
  district text NOT NULL,                 -- 구 코드
  representative_area double precision NOT NULL,
  log_current double precision NOT NULL,  -- 원래(거래 기준) 로그 ㎡당 가격
  served_log_3 double precision NOT NULL, -- log(공개한 3개월 예상가 / 대표면적)
  served_log_6 double precision NOT NULL,
  served_log_12 double precision NOT NULL,
  return_3 double precision NOT NULL,     -- 사용자에게 보인 상승률(%)
  return_6 double precision NOT NULL,
  return_12 double precision NOT NULL,
  indexed_reference boolean NOT NULL,     -- 그때 JIPFIT_INDEXED_REFERENCE=1이었나
  model_sha256 text NOT NULL, model_cutoff text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (month, complex_id, area_group)
);
CREATE TABLE IF NOT EXISTS forecast_outcomes (
  month text NOT NULL, complex_id text NOT NULL, area_group integer NOT NULL,
  horizon smallint NOT NULL CHECK (horizon IN (3,6,12)),
  district text NOT NULL, model_sha256 text NOT NULL,
  predicted_pct double precision NOT NULL,
  actual_pct double precision,            -- 결과 기간에 거래가 없으면 NULL (채점 제외)
  evaluated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (month, complex_id, area_group, horizon)
);
```

### 3.2 스냅샷 — `snapshot_forecasts()` (새 모듈 `backend/forecast_tracking.py`)

- 일간 작업에서 `sync_facilities()` 다음에 호출. 실패하면 `["forecast:snapshot"]`을 돌려주고 일간 재시도에 합류(본보기: `sync_facilities`).
- 각 구에 대해 `district_input_months`의 현재 월 M의 `model_inputs` + `area_groups.representative_area`를 읽어 **api와 같은 계산**으로 예측한다. 이를 위해 `inference.py`에 `forecast_many(model, rows)`를 만들고 `forecast(model, row)`는 그것을 한 행으로 부르게 바꾼다(모델 예측을 한 번에 돌려 25개 구 5,600여 행을 빠르게). `forecast()`의 반환값은 바뀌면 안 된다.
- `served_log_h = log(price_manwon_h / representative_area)`, `return_h = return_percent_h`.
- **그 달(M) 행만 upsert**한다. 다른 달의 행은 건드리지 않는다. 그 결과 달이 바뀌면 지난달 스냅샷은 그 달 마지막 일간 갱신 값으로 굳는다.
- 모델 SHA-256과 cutoff: `inference.py`에 `model_fingerprint()`(파일 해시 + artifact `cutoff`)를 만들어 한 번만 계산한다. updater는 모델을 처음 쓸 때 한 번 읽는다(`load_model()`).
- **compose.yaml의 updater 환경에 `JIPFIT_INDEXED_REFERENCE: ${JIPFIT_INDEXED_REFERENCE:-0}`를 추가**한다(api와 같은 기본값을 쓰는지 compose.yaml에서 확인하고 맞춘다). 이것이 없으면 스냅샷이 사이트에 보인 값과 다르다.

### 3.3 결과 채점 — `evaluate_forecast_outcomes()`

- 스냅샷 다음에 호출. 실패 라벨 `"forecast:outcomes"`.
- 판정 시점 A = 그 구의 현재 기준월(`district_input_months`). 스냅샷 (M, h) 중 `M + h + 2 <= A`이고 아직 `forecast_outcomes`에 없는 것만 채점한다(**한 번만**, `ON CONFLICT DO NOTHING`).
- 실제값: 그 단지·면적군의 거래 중 1절의 필터를 통과한 것으로 [M+h−2, M+h] 각 달의 ppm 중앙값 → 그 중앙값 → `actual_log`. 거래가 하나도 없으면 `actual_pct = NULL`.
- `predicted_pct = 100·expm1(served_log_h − log_current)`, `actual_pct = 100·expm1(actual_log − log_current)`. 지수 보정이 꺼져 있으면 이 값은 백테스트의 `100·expm1(growth)`와 같다. 켜져 있으면 "공개한 예상가가 실제 가격에서 얼마나 벗어났나"를 잰다. 화면 정의란에 이 차이를 적는다.
- 실제값 계산은 `audit_panel`과 **같은 결과**여야 한다. 공통 함수를 만들거나, 같은 거래 자료로 두 방식이 일치함을 테스트로 고정한다.

### 3.4 집계 (API가 계산)

`forecast_outcomes`에서 기간별(필요하면 기준월별·구별): `eligible = count(*)`, `scored = count(actual_pct)`, `mae_pp`, `bias_pp`(= predicted − actual 평균), `direction_pct`, `coverage_pct`. 정의는 백테스트와 같다. 모델 SHA가 둘 이상이면 SHA별로도 나눈다(모델 교체 전후가 섞이지 않게).

## 4. API — `GET /api/performance`

`main.py`에 추가(또는 작은 라우터 모듈). DB만 읽고 모델을 다시 돌리지 않는다. 응답 예:

```json
{
  "backtest": {
    "official": {"model_sha256": "…", "model_cutoff": "2025-04", "test_start": "2025-04", "test_end": "2025-09", "as_of": "2026-11", "imported_at": "…",
                 "by_horizon": [{"horizon": 3, "model": "seoul", "eligible": 0, "scored": 0, "mae_pp": 0, "bias_pp": 0, "direction_pct": 0, "coverage_pct": 0}, …],
                 "by_district": [{"district": "11215", "name": "광진구", "horizon": 3, "model": "seoul", …}, …]},
    "trend":    {"…": "…", "by_month": [{"month": "2025-04", "horizon": 3, "model": "seoul", …}, …]}
  },
  "live": {
    "first_month": "2026-12", "latest_month": "2026-12", "snapshot_rows": 5629,
    "by_horizon": [{"horizon": 3, "model_sha256": "…", "months": 0, "eligible": 0, "scored": 0, "mae_pp": null, …}],
    "next_result": {"3": "2027-05", "6": "2027-08", "12": "2028-02"}
  },
  "current_model": {"sha256": "…", "cutoff": "2026-11", "indexed_reference": true}
}
```

- 아직 가져오지 않은 역할은 `null`, 스냅샷이 없으면 `live.first_month = null`. 표가 비어도 200으로 답한다(화면이 안내문을 보여 줌).
- `next_result`: 첫 스냅샷 월 F에 대해 h별 `F + h + 2`(결과가 이미 있으면 생략). 
- 단지별 값은 절대 내보내지 않는다(집계만). 구 이름은 `districts.DISTRICTS`로 붙인다.
- `current_model`은 api가 띄운 모델의 `model_fingerprint()`와 api 환경의 플래그.
- `frontend/_worker.js` `methods`에 `"/api/performance": "GET"` 추가. `verify_service.py`가 이 경로도 확인하게 한다(200, 최상위 키 존재).

## 5. 화면 — `frontend/Performance.jsx` (새 파일)

- 머리글에 `단지 비교` 옆 `예측 성능` 버튼. 누르면 `Comparison`처럼 `<dialog>`가 열리고, **열 때 한 번** `/api/performance`를 부른다(실패 시 오류문 + 다시 시도 버튼).
- 순서:
  1. **안내 한 단락**: "이 수치는 2025-04까지의 자료로만 학습한 과거 시점 모델로 잰 결과입니다. 지금 사이트의 모델(학습 기준 {current_model.cutoff})의 성능은 아래 '실시간 추적'에 쌓입니다."
  2. **기간별 요약 표**: 기간 | 채점 표본 | MAE | Bias | 방향 적중률 | 커버리지 | 비교: 가격 그대로 MAE. (official, seoul + flat)
  3. **기준월별 추세 차트**: SVG 직접 그리기(`PriceCharts.jsx` 방식). x = 기준월, y = MAE(%p), 3/6/12개월 세 선. trend가 없으면 official의 by_month가 없으므로 이 블록을 숨기고 한 줄 안내. 차트 아래 같은 값을 담은 접힌 표(`<details>`)로 접근성 확보.
  4. **구별 표**: 기간 선택(3/6/12), 구 | 표본 | MAE | Bias | 방향 적중률. 열 머리 클릭으로 정렬(기본 MAE 오름차순).
  5. **실시간 추적**: 기록 전이면 "다음 달부터 예측을 기록합니다", 기록 중이고 결과 전이면 "{first_month}부터 기록 중 · 첫 3개월 결과 {next_result.3}", 결과가 있으면 2번과 같은 표.
  6. **정의**(`<details>`): MAE, Bias(음수 = 실제보다 낮게 예측), 방향 적중률, 커버리지, 결과 확정 규칙(+2개월), 지수 보정 시 실시간 추적이 재는 것.
- 숫자 형식: 소수 1자리 + `%p`, 표본은 천 단위 쉼표. 빈 값은 `—`.
- 모바일(375px): 표는 가로 스크롤 상자 안, 차트는 너비 100%·viewBox로 축소.
- 순수 계산(정렬, 차트 좌표, 형식)은 `performance.mjs`로 빼서 `performance.test.mjs`로 시험(기존 `*.test.mjs`와 같은 방식).
- 스타일은 `style.css`에 기존 `compare-dialog` 규칙을 참고해 추가.

## 6. 테스트

백엔드(새 `test_forecast_performance.py`, 기존 실행 방식 그대로):

- `forecast_many` 각 행 == `forecast` (플래그 0/1, 강남 12개월 포함).
- 평가 스크립트 기본값 결과 불변(작은 합성 자료로), `--test-end` 확장 시 reference 단계 건너뜀.
- `import_backtest`: 정상 가져오기, gwangjin_2025·잔차 파일 무시, 역할 다시 가져오면 교체, 공개 JSON과 값이 다르면 거부, 구 누락·비유한 값 거부.
- 스냅샷: 현재 월만 upsert, 지난달 행 불변, 플래그 기록, SHA 기록.
- 채점: 성숙 전에는 채점 안 함, 성숙 시 한 번만, 거래 없으면 NULL, 취소·제외 거래 무시, **`audit_panel`과 실제값 일치**.
- API: 빈 DB에서 200 + null 구조, 자료가 있을 때 집계 정확, 단지 ID가 응답에 없음.
- 새 SQL을 init 순서(`db/*.sql` 이름 순) + `ensure_schema()`로 두 번 실행해도 오류 없음(`FreshVolumeTests` 확장).
- 일간 작업: 스냅샷 실패가 `forecast:snapshot` 라벨로 돌아옴.

프런트엔드: `performance.test.mjs` + 빌드 성공.

## 7. 하지 않는 것

- 운영 컨테이너(api, web, updater, tunnel) 재빌드·재시작, 운영 DB 쓰기. 평가·가져오기 실행은 운영자 몫.
- `frontend/public/metadata/seoul-forecast-reference.json` 변경.
- 모델 재학습·교체(기능 28은 별도 과제).
- 단지별 잔차 공개.

## 8. 배포 순서 (사용자가 할 일, 구현 후)

1. 리뷰 → `backend` 푸시 → main 병합(Pages에 버튼과 `_worker.js` 반영).
2. 05:30~07:30을 피해 api·updater 재빌드(새 표 생성, updater에 플래그 전달).
3. 2.4절 운영자 실행 → 화면에서 과거 검증 확인.
4. 다음 날 06:00 이후 `forecast_snapshots` 행 수 확인.
