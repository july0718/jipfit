# 예측 성능 화면 운영 안내

웹 머리글의 **예측 성능** 버튼은 두 가지를 보여 줍니다. API는 `GET /api/performance`이며 집계만 내보내고 단지별 값은 내보내지 않습니다.

| 구분 | 내용 | 자료가 생기는 때 |
| :--- | :--- | :--- |
| 과거 검증 | 2025-04까지의 자료로 학습한 모델의 기간별·구별·기준월별 MAE, Bias, 방향 적중률, 커버리지와 "가격 그대로" 비교 | 아래 [과거 검증](#과거-검증-한-번-실행)을 한 번 실행하면 바로 |
| 실시간 추적 | 운영 모델이 실제로 낸 예측을 매일 저장하고 결과가 확정되면 채점 | updater 재빌드 뒤 첫 일간 갱신부터 기록. 첫 결과는 첫 기록 월 + 3개월 + 2개월 |

| DB 표 (`backend/db/forecast_performance.sql`) | 내용 |
| :--- | :--- |
| `forecast_backtest_runs`, `forecast_backtest_metrics` | 가져온 과거 검증 집계. 역할은 `official`(2025-04~09), `trend`(확장 기간) |
| `forecast_snapshots` | 사이트에 보인 단지·면적군별 예측. 현재 기준월 행만 갱신하고 지난달 행은 그대로 둠 |
| `forecast_outcomes` | 확정된 결과의 채점. 한 번만 기록. 결과 기간에 거래가 없으면 `actual_pct`가 NULL |

단지를 `delete_complexes.py`로 삭제해도 `forecast_snapshots`와 `forecast_outcomes`의 기록은 남습니다.

## 배포

05:30~07:30(KST)은 일간 갱신 시간이므로 피합니다. 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행합니다.

```powershell
.\operations\backup.ps1
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

- api와 updater가 새 표를 만듭니다. updater는 api와 같은 `JIPFIT_INDEXED_REFERENCE` 값을 받아야 하며 `compose.yaml`에 들어 있습니다.
- `web`은 이 PC의 화면(`http://127.0.0.1:5173`)입니다. 공개 사이트의 버튼과 `_worker.js`는 `main` 병합 뒤 GitHub Actions가 배포합니다.
- 공개 사이트까지 배포한 뒤 확인합니다.

```powershell
docker compose exec api python verify_service.py http://web
```

## 과거 검증 한 번 실행

api 재빌드를 마친 뒤 실행합니다. 운영 DB를 읽기 전용으로 읽어 학습·평가하고, 마지막 두 명령만 위의 두 `forecast_backtest_*` 표에 씁니다. 운영 모델 파일은 바꾸지 않습니다.

**걸리는 시간(추정, 운영 DB로 측정하지 않음):** 학습 약 1.5~2시간, 평가 약 10분, 확장 평가 약 15분, 가져오기 1분 이내. 포함된 광진구 표본 자료로 이 PC(CPU 2스레드)에서 잰 입력 생성 속도(약 5ms/행)를 약 100만 행에 적용한 값입니다. 다음 06:00 일간 갱신 전에 끝나도록 07:30 이후에 시작합니다.

결과 폴더는 저장소 밖에 둡니다. `*-seoul-residuals.csv`와 `*-detail.csv`가 함께 생기며, 특히 잔차 파일은 **단지별 값**이므로 Git·팀공유 폴더에 넣지 않습니다. 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행합니다.

```powershell
$audit = (New-Item -ItemType Directory -Force ..\jipfit-audit).FullName
```

**1. 2025-04 모델 학습.** 같은 이름의 파일이 있으면 시작하지 않습니다.

```powershell
docker compose run --rm --no-deps -v "${audit}:/audit" api python -u train_seoul.py --cutoff 2025-04 --output /audit/seoul-2025-04.joblib
```

**2. 공식 홀드아웃 평가 (2025-04~09).**

```powershell
docker compose run --rm --no-deps -v "${audit}:/audit" api python -u evaluate_seoul_holdout.py --model /audit/seoul-2025-04.joblib --output-prefix /audit/holdout-2025-04
```

**2-1. 공개 기준 자료 교체.** 공개 기준 자료(`seoul-forecast-reference.json`, 예상가 그래프의 오차 참고범위)를 방금 계산한 결과로 바꿉니다. 지금 DB(거래 정정·학습 제외 반영)로 다시 잰 값이므로 공개 자료도 이 값을 따릅니다. 이렇게 하면 4단계 `official` 가져오기의 비교도 통과하고, 성능 화면과 오차 참고범위가 같은 평가를 가리킵니다.

먼저 바뀌는 값을 확인합니다(기간별 표본·MAE·Bias, 기존 → 새 값).

```powershell
$old = Get-Content frontend\public\metadata\seoul-forecast-reference.json -Raw | ConvertFrom-Json
$new = Get-Content "$audit\holdout-2025-04-seoul-reference.json" -Raw | ConvertFrom-Json
0..2 | ForEach-Object { $o = $old.horizons[$_]; $n = $new.horizons[$_]; "{0}m  n {1} -> {2}  MAE {3:N3} -> {4:N3}  Bias {5:N3} -> {6:N3}" -f $n.months, $o.sample_count, $n.sample_count, $o.mae_pp, $n.mae_pp, $o.bias_pp, $n.bias_pp }
```

값이 크게 달라졌으면(예: MAE가 1%p 넘게 차이) 바꾸기 전에 개발 담당과 원인을 확인합니다. 문제가 없으면 교체하고 검사합니다.

```powershell
Copy-Item "$audit\holdout-2025-04-seoul-reference.json" frontend\public\metadata\seoul-forecast-reference.json
docker compose run --rm --no-deps -v "${PWD}/frontend/public/metadata:/check:ro" api python seoul_reference.py /check/seoul-forecast-reference.json
```

교체한 파일은 `backend`에 커밋합니다. 공개 사이트에는 `main` 병합 뒤 GitHub Actions가 배포하고, 이 PC의 화면(`web`)에는 `web`을 다시 빌드하면 반영됩니다.

```powershell
git add frontend/public/metadata/seoul-forecast-reference.json
git commit -m "공개 기준 자료를 현재 DB로 다시 잰 2025-04 홀드아웃 결과로 교체"
```

**3. 확장 기간 평가 (추세 그래프).** 3개월은 2026-06, 6개월은 2026-03, 12개월은 2025-09 기준월까지 채점됩니다. 기본값이 아니므로 공개 참고범위 JSON은 만들지 않습니다.

```powershell
docker compose run --rm --no-deps -v "${audit}:/audit" api python -u evaluate_seoul_holdout.py --model /audit/seoul-2025-04.joblib --output-prefix /audit/holdout-2025-04-trend --test-end 2026-06
```

**4. 가져오기.** 공식 결과는 공개 JSON(2-1단계에서 교체한 파일)과 비교하므로 그 폴더를 읽기 전용으로 연결합니다.

```powershell
docker compose run --rm --no-deps -v "${audit}:/audit" -v "${PWD}/frontend/public/metadata:/frontend/public/metadata:ro" api python import_backtest.py --prefix /audit/holdout-2025-04 --model /audit/seoul-2025-04.joblib --role official
```

```powershell
docker compose run --rm --no-deps -v "${audit}:/audit" api python import_backtest.py --prefix /audit/holdout-2025-04-trend --model /audit/seoul-2025-04.joblib --role trend
```

가져오기는 `-summary.csv`, `-district.csv`, `-month.csv`만 읽습니다. 같은 역할을 다시 가져오면 교체합니다. 끝나면 사이트의 **예측 성능**에서 확인합니다.

### 공식 결과가 거부될 때

`official`은 이번에 계산한 3·6·12개월 서울 모델의 MAE·Bias가 `frontend/public/metadata/seoul-forecast-reference.json`과 1e-6 안에서 같아야 가져옵니다. 다르면 두 값을 출력하고 아무것도 쓰지 않습니다. 성능 화면과 공개 오차 참고범위가 서로 다른 평가를 가리키지 않게 하는 장치입니다. `--model` 파일의 SHA-256이 공개 JSON의 `model_sha256`과 같은지, 요약·구별·월별 세 CSV의 표본 수(`eligible`·`scored`)가 서로 맞아떨어지는지도 대조합니다(`trend`도 표본 수는 대조).

- 2-1단계(공개 기준 자료 교체)를 건너뛰었으면 거부됩니다. 공개 JSON은 2026-11-21 DB로 만들었고, 그 뒤 거래 정정·해제·추가와 학습 제외 지정이 있었기 때문입니다. 2-1단계를 하고 다시 가져옵니다.
- 2-1단계를 했는데도 거부되면, 교체한 파일이 `holdout-2025-04`가 아닌 다른 평가에서 나온 것입니다. 허용폭을 넓히지 말고 파일을 확인합니다.
- `trend` 가져오기는 이 비교를 하지 않습니다. `official`이 없으면 요약·구별 표는 비어 있고 추세 그래프와 실시간 추적만 보입니다.

### 지수 자료가 부족할 때

`--test-end`의 달까지 `macro_raw.csv`·`seoul_audit_indexes.csv`가 덮지 못하면 학습 전에 멈추고 `covered through YYYY-MM`을 출력합니다. 기간을 줄일지, 지수 자료를 갱신할지 정한 뒤 다시 실행합니다.

## 평가의 한계

과거 기준월의 입력은 **지금 DB의 거래 상태**(그 뒤의 해제·정정·학습 제외까지 반영)로 다시 만듭니다. 거래마다 수집·해제 시각을 보관하지 않아 그 시점에 알려진 상태를 복원할 수 없고, 단지 특성(학교 거리·주차 등)도 현재 값입니다. 그래서 같은 모델을 다시 평가하면 공개 수치가 조금 달라질 수 있습니다.

## 실시간 추적 확인

updater의 일간 작업이 시설 재계산 다음에 기록(`forecast:snapshot`)과 채점(`forecast:outcomes`)을 실행합니다. 실패하면 이 이름이 로그에 남고 일간 재시도(10분 간격, 최대 3번)에 들어갑니다.

```powershell
docker compose --profile updates logs --since 24h updater | Select-String "Forecast"
```

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "SELECT month, count(*), bool_and(indexed_reference) AS indexed, max(updated_at) FROM forecast_snapshots GROUP BY month ORDER BY month"
```

- `indexed`가 사이트 설정(`.env`의 `JIPFIT_INDEXED_REFERENCE`)과 같아야 합니다.
- 지난달 행은 그 달의 마지막 일간 갱신 값으로 남습니다.
- 채점은 `기준월 + 예측 기간 + 2개월 <= 그 구의 현재 기준월`일 때 한 번 합니다. 그 뒤의 거래 정정은 반영하지 않습니다.
- 모델을 교체하면 화면의 실시간 추적이 모델(SHA-256)별로 나뉩니다.
- 지수 보정이 켜진 기간의 `predicted_pct`는 공개한 예상가를 보정 전 거래 기준가격과 비교한 값입니다. 사이트의 "기준가 대비" 상승률과 다를 수 있습니다.
