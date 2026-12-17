# 모델 승격·롤백 운영 안내

모델 담당자의 후보를 운영 모델로 바꾸는 절차와, 그 전에 한 번 해 둘 준비입니다. 도구는 `backend/model_lab/`에 있고 설계는 `development/plans/plan-model-lab.md`입니다. 승격 전까지 운영 예측은 바뀌지 않습니다.

| 파일 | 내용 |
| :--- | :--- |
| `backend/joint_model.joblib` | 운영 모델. api·updater 이미지에 들어감 |
| `backend/model_manifest.json` | 지금 모델(version, sha256, cutoff, 승격 시각, 보고서)과 이전 이력 |
| `backend/model_archive/<model_version>-<sha 앞 12자>.joblib` | 교체되어 나간 모델. 롤백의 원천이므로 Git에 커밋 |
| `backend/model_lab/golden_cases.json` | 연동 검수 2건(정상, 예측 불가) |
| `backend/model_explain_baseline.json` | 운영 모델의 설명 기준값(학습 기간 피처 중앙값 + 모델 SHA). `/api/predict`의 `explanation`이 씀. 없거나 SHA가 다르면 `explanation: null` |
| `backend/model_lab/holdout-ledger.csv` | `compare_models` 실행 장부(모든 실행, 첫 `compare_models` 실행 때 생김) |

평가 회차는 `backend/model_lab/folds.py`의 표 하나입니다. F2021~F2024는 후보 선정, F2025는 퇴보 확인용입니다.

아래 명령은 모두 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행합니다. `docker compose run --no-deps`는 떠 있는 서비스를 다시 시작하지 않습니다.

## 최초 준비 (한 번)

05:30~07:30(KST)의 일간 갱신 시간은 피합니다. **기준월 2026-11 행에 시계열(`sequence`)과 추가 피처(`extra`)를 남기려면 2026-11-30의 일간 갱신까지 새 updater가 돌아야 합니다.** 12월 1일부터 기준월이 바뀌고 지난달 입력은 다시 만들지 않습니다. 그 뒤에 시작하면 아래의 `2026-11`을 현재 서비스 기준월로 바꿉니다.

### 1. 백업

```powershell
.\operations\backup.ps1
```

### 2. 열 두 개 추가

추가만 하는 변경이며, 새 updater의 게시 작업도 없으면 스스로 만듭니다.

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS extra jsonb, ADD COLUMN IF NOT EXISTS sequence jsonb"
```

새 표 `rent_trades`·`rent_collections`(전월세)와 `facility_station_openings`(역 개통일)는 아래 4단계의 명령이 만듭니다. 서비스는 이 표를 만들지 않으며, 없으면 해당 피처만 비어 있습니다.

### 3. 이미지 재빌드와 반영

아래 도구가 새 이미지(`pyarrow`, `model_lab`)를 쓰므로 먼저 합니다.

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

```powershell
docker compose exec api python verify_service.py http://web
```

다음 일간 갱신 뒤 두 열이 채워졌는지 확인합니다. 세 수가 같아야 합니다. 게시 로그에 `Feature provider ... failed`가 있으면 원인을 확인합니다(운영 모델이 쓰지 않는 피처라서 게시는 계속됩니다).

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "SELECT count(*), count(sequence), count(extra) FROM model_inputs WHERE month='2026-11'"
```

```powershell
docker compose --profile updates logs --since 24h updater | Select-String "Feature provider"
```

게시마다 행당 시계열과 추가 피처가 함께 저장됩니다(행당 약 2~3KB로 추정, 측정하지 않음). 첫 주에 `model_inputs` 크기를 확인합니다.

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "SELECT pg_size_pretty(pg_total_relation_size('model_inputs'))"
```

### 4. 새 데이터 (실험용, 필요한 것만)

현행 모델은 아래 자료를 쓰지 않습니다. 과거 이력은 수동으로 받으며, 5단계의 패널 내보내기 전에 해야 패널에 담깁니다.

**주담대 금리 (한국은행 ECOS).** `.env`에 `ECOS_API_KEY`를 넣습니다. `backend/macro_raw.csv`의 기존 월에 `mortgage_rate`, `mortgage_rate_available_at` 열을 더합니다. 파일에 없는 월은 출력의 `months_without_a_macro_row`에 나옵니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend:/app" updater python fetch_macro.py --source ecos --end-month 2026-10
```

`git diff --stat backend/macro_raw.csv`로 확인해 커밋합니다. 이 파일은 **패널(학습) 이력**에 쓰입니다.

서비스 쪽은 자동입니다. `ECOS_API_KEY`가 있으면 일간 갱신이 하루 한 번 ECOS를 호출해 그날 구별 게시에 쓰는 거시 파일에 금리를 더하고, 주담대 피처는 그 파일을 읽습니다(25개 구가 한 번의 응답을 나눠 씀, 월 약 30회). ECOS가 실패하거나 키가 없으면 그날 주담대 피처만 비고 예측 게시는 계속됩니다. 로그의 `ECOS mortgage rates unavailable` 줄로 확인합니다. 공표일은 패널과 같은 기본값(다음 달 말일)을 씁니다.

**아파트 전월세 실거래.** 공공데이터포털에서 "국토교통부_아파트 전월세 실거래가 자료" 활용신청이 승인된 뒤, 하루 한도를 확인하고 `--limit`을 정합니다(`MOLIT_SERVICE_KEY` 사용, 일간 갱신과 한도를 나눠 쓸 수 있음). 2011-01부터 두 달 전까지 25개 구는 최소 약 4,700회 호출이고, 한 달 1,000건이 넘는 구·월은 더 듭니다. 한도에서 멈추며 다시 실행하면 이어 받습니다. 매월 1일에는 실행되지 않습니다.

```powershell
docker compose run --rm --no-deps updater python -u rent_trades.py collect --limit 900
```

첫 실행에서 `Unreadable rent row` 또는 `response error`가 나오면 중단하고 개발 담당에게 알립니다(응답 항목 이름은 실제 호출로 확인하지 못했습니다). 다 받은 뒤 단지를 연결하고 연결률을 확인합니다.

```powershell
docker compose run --rm --no-deps updater python -u rent_trades.py sync
```

```powershell
docker compose run --rm --no-deps updater python rent_trades.py report
```

**역 개통일.** `backend/facilities_seed/station_openings.json`은 610개 역·노선이 모두 채워져 있습니다(대체값 규칙은 [시설 자료 안내](../backend/facilities_seed/README.md)). 재빌드한 이미지로 적재합니다.

```powershell
docker compose run --rm --no-deps updater python station_openings.py load
```

```powershell
docker compose run --rm --no-deps updater python station_openings.py report
```

### 5. 패널 내보내기와 회차별 기준 성능

운영 DB를 읽기 전용으로 한 번 읽습니다. 결과 폴더는 저장소 밖에 둡니다. **걸리는 시간은 추정 3시간 이상**(운영 DB로 재지 않음: `train_seoul.py`와 같은 입력 생성에 희소 행, 시계열, 추가 피처, 회차 5개의 기준 학습이 더해짐)이므로 07:30 이후에 시작합니다.

```powershell
$lab = (New-Item -ItemType Directory -Force ..\jipfit-model-lab).FullName
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" -e "JIPFIT_GIT_COMMIT=$(git rev-parse HEAD)" updater python -u -m model_lab.export_panel --asof 2026-11 --output /audit/panel-2026-11
```

회차별 기준 성능은 같은 명령이 `manifest.json`의 `baseline.folds`에 기록합니다. 다섯 회차가 모두 있어야 합니다.

```powershell
(Get-Content "$lab\panel-2026-11\manifest.json" -Raw | ConvertFrom-Json).baseline.folds.PSObject.Properties | ForEach-Object { $fold = $_.Name; $_.Value.metrics | Select-Object @{n='fold';e={$fold}}, horizon, n, mae_pp, bias_pp } | Format-Table
```

자치구별 제공률은 `coverage.csv`입니다.

```powershell
Import-Csv "$lab\panel-2026-11\coverage.csv" | Format-Table
```

**학습 제외 민감도(선택).** `complex_training_exclusions`를 적용하지 않은 비교용 패널을 만들고 차이를 기록합니다. 이 패널의 산출물은 승격이 거부됩니다. 적용 여부를 바꿀지는 결과를 보고 정합니다.

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" -e "JIPFIT_GIT_COMMIT=$(git rev-parse HEAD)" updater python -u -m model_lab.export_panel --asof 2026-11 --without-training-exclusions --output /audit/panel-2026-11-no-exclusions
```

```powershell
(Get-Content "$lab\panel-2026-11-no-exclusions\manifest.json" -Raw | ConvertFrom-Json).exclusion_effect | ConvertTo-Json -Depth 6
```

### 6. 골든 기록

3단계 뒤의 일간 갱신이 끝난 다음에 기록해야 시계열·추가 피처 모델 검수에도 쓸 수 있습니다. updater의 `JIPFIT_INDEXED_REFERENCE` 값이 함께 기록됩니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.select_golden --as-of 2026-11
```

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://api:8000
```

일간 갱신은 현재 기준월의 입력을 다시 만듭니다. 값이 달라졌다는 오류가 나면 다시 기록합니다. 통과한 `backend/model_lab/golden_cases.json`은 커밋합니다.

### 7. 재현 확인

현행 방식으로 회차별로 다시 학습해, 기준 MAE가 manifest 값과 1e-3%p 안에서 같은지 봅니다(`기준선 재현 확인: 통과`, `판정: 합격`).

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -u -m model_lab.train_candidate --panel /audit/panel-2026-11 --recipe joint_curve --spec models/joint_curve.spec.json --folds all --output /audit/candidates/joint_curve
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -u -m model_lab.compare_models --panel /audit/panel-2026-11 --folds all --baseline-dir /audit/candidates/joint_curve --candidate-dir /audit/candidates/joint_curve --output /audit/reports/reproduction
```

이 실행의 장부 줄은 일회용 컨테이너와 함께 사라집니다. 후보가 아니므로 남기지 않습니다. 설계의 재현 확인 3단계(복원한 DB + 로컬 API에서 `check_golden --base-url`)는 골든을 기록한 시점의 덤프로 모델 담당자 PC에서 합니다.

### 8. 실험 실행 (모델 개선 3차, `development/plans/plan-model-env.md`)

이미지를 다시 빌드하기 전에는 아래 명령마다 `-v "${PWD}/backend:/app"`을 붙입니다. 실험 기록은 `${lab}/experiments/ledger.csv`에 쌓입니다.

구 단위 피처 파일을 만듭니다. 심리 지표는 R-ONE·청약통장 수집(`reb_stats.py collect`, 키 `REB_API_KEY`·`MOLIT_SERVICE_KEY`)이 먼저 필요하고, 국면 나이는 패널의 구별 지수로 만듭니다.

```powershell
docker compose run --rm --no-deps updater python reb_stats.py collect --start 2012-01 --end 2026-10
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python reb_stats.py extra --output /audit/extras
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -m feature_providers.regime_age --panel /audit/panel-2026-11 --output /audit/extras
```

실험 하나를 학습하고 비교합니다. `--base`는 `core`·`core-time`, `--groups`는 `feature_registry.FEATURE_GROUPS`의 이름(activity, macro, jeonse, supply, complex, regime_age, sentiment)입니다. 같은 이름을 다른 설정으로 다시 쓰면 거부합니다.

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -u -m model_lab.experiment --lab /audit --name W2_regime --recipe joint_curve --base core-time --groups activity,macro,regime_age --extra /audit/extras/regime_age.csv
```

여러 실험을 한 표로 봅니다(선정 합산 MAE 변화, 최악 회차, 회차별 |Bias| 평균, F2025 변화, 판정).

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -m model_lab.summarize --lab /audit E10 W2_regime
```

판정 규칙(단기): 선정 합산 MAE가 기준 이하, **선정 회차별 |Bias| 평균**이 기준 이하, 회차별 MAE 악화 0.5%p 이내, F2025 MAE 악화 0.5%p 이내. 합산 |Bias|와 F2025 Bias 변화(`regression_bias`)는 보고만 합니다. 각 보고서 폴더의 `decomposition.csv`는 오차 중 구×월 공통 성분 비중을 보여 주고, `--save-predictions`를 붙이면 행별 예측 `predictions.parquet`을 남깁니다(`compare_models`에서만).

국면 모델(W4)용 구×월 표:

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -m model_lab.regime_panel --panel /audit/panel-2026-11 --output /audit/regime-2026-11.parquet --extra /audit/extras/regime_age.csv /audit/extras/sentiment.csv
```

### 9. 알고리즘 비교 (W8, `plan-model-improvement.md` §6-1)

**GBDT 엔진(LightGBM·CatBoost·XGBoost)** 은 실험 전용 `lab` 이미지에서 돌립니다. 운영 이미지에는 이 라이브러리들이 없습니다. `lab` 서비스는 `../jipfit-model-lab`을 `/audit`에 자동으로 붙이므로 `-v`가 필요 없습니다(다른 폴더면 `.env`에 `JIPFIT_MODEL_LAB`). 처음 한 번 빌드합니다.

```powershell
docker compose --profile lab build lab
```

`--spec-set engine=...`로 `joint_curve`의 회귀기만 바꿉니다. 나머지(피처·`half_life`·`iterations`·`leaves`)는 W2_hl48과 같게 둡니다. CatBoost는 대칭 트리라 `leaves` 대신 `depth`(기본: leaves 7 → depth 3)를 씁니다.

```powershell
docker compose run --rm lab python -u -m model_lab.experiment --lab /audit --name W8_lgbm --recipe joint_curve --base core-time --groups activity,macro --spec-set half_life=48 --spec-set engine=lightgbm
```

```powershell
docker compose run --rm lab python -u -m model_lab.experiment --lab /audit --name W8_cat --recipe joint_curve --base core-time --groups activity,macro --spec-set half_life=48 --spec-set engine=catboost
```

**평균 앙상블** 은 이미 학습된 후보들을 다시 학습하지 않고 묶어서 비교합니다. 예측은 후보 예측의 (가중)평균이고, 비교 행은 모든 후보가 값을 낸 행입니다. `summarize`에 다른 실험과 함께 나옵니다.

```powershell
docker compose run --rm lab python -u -m model_lab.ensemble --lab /audit --name W8_avg_gbdt --members W2_hl48 W8_lgbm W8_cat
```

**컨포멀 구간(W6)** 은 학습된 후보의 점 예측은 그대로 두고 80% 구간(`q10`·`q90`)만 얹습니다. 회차 k의 구간은 앞선 회차의 잔차 중 회차 k 학습 시점에 정답이 알려진 행(`month + h + 2 <= 회차 k의 cutoff`, 학습 데이터와 같은 성숙 규칙)만으로 만듭니다. 그래서 F2021·F2022는 구간이 없고(F2022는 12개월 정답이 아직 없음), 구간 판정과 `reports/<이름>/coverage_by_fold.csv`의 합산 행은 F2023~F2025 기준입니다. 구간이 있는 회차가 2개 미만이면 도구가 아무것도 쓰지 않고 멈춥니다. `--final`도 서비스 산출물의 기준월까지 알려진 잔차만 씁니다. 래핑 전후 점 예측이 같은지 도구가 회차마다 100행으로 확인합니다. 승격에는 `--final` 산출물을 씁니다: 같은 이름으로 한 번 더 실행하면 기준 후보의 서비스 산출물(`candidates/<기준>-<기준월>.joblib` 한 개)을 전체 회차 잔차로 감싸 `candidates/<이름>-<기준월>.joblib`을 만들고, 이 파일을 `--service`로, `candidates/<이름>`을 `--fold-dir`로 승격합니다. 승격 뒤 화면은 바뀌지 않습니다(80% 범위는 값이 올 때만 보임).

```powershell
docker compose run --rm lab python -u -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48
```

```powershell
docker compose run --rm lab python -u -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 --final
```

**LSTM** 은 GPU가 있는 PC의 가상환경에서 돌립니다(이미지에는 torch가 없음). 처음 한 번 `backend` 폴더에서 만듭니다(Python 3.14, CUDA 13.2를 지원하는 NVIDIA 드라이버).

```powershell
py -3.14 -m venv .venv-gpu
```

```powershell
.venv-gpu\Scripts\pip install -r requirements-gpu.txt
```

```powershell
.venv-gpu\Scripts\python -c "import torch; print(torch.cuda.is_available())"
```

실험은 `backend` 폴더에서 `--lab`에 실제 경로를 줍니다(`$lab = (Resolve-Path ..\..\jipfit-model-lab).Path`). 기준선·다른 후보 산출물은 같은 라이브러리 버전이 고정돼 있어 그대로 읽힙니다. 시드를 바꿔 세 번 돌립니다(`seed` 1·2·3). spec 키와 기본값은 `models/lstm.spec.json`에 있습니다.

```powershell
.venv-gpu\Scripts\python -u -m model_lab.experiment --lab $lab --name W8_lstm_s1 --recipe lstm --base core-time --groups activity,macro --spec-set seed=1
```

LSTM 산출물은 `torch 2.15.0+cu132`를 요구하므로 비교·요약·LSTM이 들어간 앙상블도 이 가상환경에서 실행합니다. 메모리 규칙(비교 동시 2개)은 같습니다.

## 승격

모델 담당자의 PR에는 레시피 코드(`backend/models/`), spec, 회차별 산출물 5개와 service 산출물, `report.json`, `model_lab/holdout-ledger.csv`의 새 줄이 있어야 합니다. 경로는 `backend/` 기준입니다.

판정(결과를 보기 전에 고정): ① 선정 4회차 합산 MAE가 3·6·12개월 모두 기준 이하이고, 선정 회차별 |Bias| 평균이 기준 이하이며(합산 |Bias|는 보고만), ② 어느 선정 회차·기간에서도 MAE 악화가 0.5%p 이하이며, ③ F2025도 MAE 악화가 0.5%p 이하여야 합니다. 보고서 첫 줄은 12개월 |Bias| 변화입니다.

먼저 필요한 것:

- 새 라이브러리를 쓰는 모델은 `backend/requirements.txt`에 같은 버전을 추가하고 이미지를 다시 빌드합니다. 설치본과 버전이 다르면 승격과 서비스 시작이 모두 거부됩니다.
- 추가 피처를 쓰는 모델은 `backend/feature_providers/`의 공급자와 그 자료(4단계)를 먼저 운영에 반영하고, 일간 갱신으로 `model_inputs.extra`가 채워진 뒤에 승격합니다. `reject_row` 피처는 최신 입력의 모든 행에 값이 있어야 합니다.
- 골든 케이스의 입력에 새 모델이 읽는 값(`extra`, `sequence`)이 있어야 합니다. 없으면 6단계로 다시 기록합니다.
- 받은 `.joblib` 파일은 승격 검사가 열기만 해도 그 안의 코드가 `updater` 권한(DB·API 키)으로 실행될 수 있습니다. 승격 명령 전에 PR에 올라온 파일의 sha256(`Get-FileHash -Algorithm SHA256 <파일>`)을 모델 담당자에게 메신저 등 PR과 다른 경로로 받은 값과 맞춰 보고, 다르면 승격하지 않습니다.

- 보고서(`report.json`)에 `blockers` 항목이 없거나 비어 있지 않으면 승격이 거부됩니다. `blockers`는 `compare_models`가 만드는 승격 차단 사유(기준선이 현행 JointCurve spec이 아님, 기준선 MAE가 패널 기록과 다름, 패널에 기준 성능 기록이 없음, 다른 패널로 학습, 학습 제외 미적용)입니다. 이 변경 전에 만든 보고서(`W2_hl48` 등)에는 항목이 없으므로, **`compare_models`를 새 `--output` 폴더로 다시 실행해 그 `report.json`으로 승격**합니다(`experiment`는 기존 보고서가 있으면 재사용하므로 쓰지 않습니다).
- 80% 구간을 내는 산출물은 3·6·12개월 구간 포함률도 판정합니다(합산과 구간이 있는 각 회차가 70~90%).
- 희소 면적군을 여는 산출물(`eligibility.min_count12 = 1`)은 `compare_models --include-sparse` 보고서의 `sparse_verdict`가 합격이어야 합니다(기간별로 타깃이 있는 희소 행 100개 이상, 희소 MAE가 정상 행 MAE의 1.5배 이하, Bias 부호가 같음). 서비스 산출물과 회차 산출물의 `eligibility`도 같아야 합니다. 승격하면 다음 일간 갱신(또는 수동 발행)부터 거래 1~2건 면적군이 열립니다.
- W3 이후 후보는 기준선(JointCurve) 비교와 별도로 운영 후보(`candidates/W2_hl48`)를 `--baseline-dir`로 한 번 더 비교해 운영 모델 대비 개선을 확인합니다(보고만 하며 도구가 강제하지는 않습니다).

검사가 하나라도 실패하면 아무 파일도 바뀌지 않습니다. 코드와 산출물을 저장소 그대로 쓰도록 `backend`를 연결합니다.

설명 기준값(`/api/predict`의 `explanation`, 기획 X4)을 먼저 서비스 산출물로 만듭니다. 기준값은 그 산출물 파일의 SHA-256에 묶이므로, 승격할 바로 그 파일과 서비스 패널로 만듭니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend:/app" -v "${lab}:/audit" updater python -u -m model_lab.explain_baseline --model /audit/candidates/x-2026-12.joblib --panel /audit/<서비스 패널> --output /audit/reports/x/model_explain_baseline.json
```

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend:/app" updater python -m model_lab.promote_model --service candidates/x-2026-11.joblib --fold-dir candidates/x --report reports/x/report.json --explain-baseline reports/x/model_explain_baseline.json
```

- `--explain-baseline`은 다른 산출물용이거나 피처 목록이 다르면 거부되고, 통과하면 `backend/model_explain_baseline.json`으로 설치됩니다(모델 파일과 함께 커밋). 빼면 승격은 되지만 새 모델의 `explanation`은 `null`입니다.
- 롤백하면 기준값 파일은 바뀐 모델의 것으로 남아 설명이 꺼집니다(`null`). 되살린 모델로 `explain_baseline`을 다시 돌려 그 파일을 `backend/model_explain_baseline.json`에 두고 커밋·재빌드합니다.

### W7: 24개월 모델(`mid_direct`) 승격

3·6·12개월은 `joint_curve`과 같은 값이고 24개월 열이 하나 더 있는 산출물입니다(`development/plans/plan-w7-mid24.md`). 위 절차와 다른 점만 적습니다.

1. **패널:** 서비스 기준월 패널을 다시 내보냅니다(W3와 같은 명령, 패널에 `y24`가 이미 있습니다).
2. **기준선 `B24_drift`:** 현행 JointCurve와 24개월 drift입니다. 기본 spec, `--base core`로 만들어야 승격 차단에 걸리지 않습니다.

   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend:/app" -v "${lab}:/audit" updater python -u -m model_lab.experiment --lab /audit --name B24_drift --recipe mid_direct --base core --spec-set mid_method=drift --train-only
   ```
3. **비교:** 후보는 `experiment --recipe mid_direct ... --baseline B24_drift`로 학습·비교합니다. `--folds all`이면 8회차(F2018~F2025)로 자동 확장됩니다. 승격용 보고서는 `compare_models`를 **8회차, 새 `--output` 폴더, 기준 `candidates/B24_drift`**로 다시 실행해 만듭니다. 5회차 보고서는 "does not judge every fold"로 거부됩니다.
   - 차단 검사: 기준선 spec은 `CURRENT_MID24_BASELINE_SPEC`(현행 JointCurve spec + `mid_method: drift`)이어야 합니다. 기준 성능 재현은 패널에 기록된 F2021~F2025의 3·6·12개월만 확인하고, F2018~F2020은 기록이 없어도 차단하지 않습니다.
   - 추가 판정(24개월): 합산 MAE가 기준·flat·drift 이하, CAGR |Bias| 2.5%p/년 이하, 선정 회차별 CAGR MAE 악화 0.75%p/년 이하, 구간이 있으면 포함률 70~90%.
4. **컨포멀(쓸 때):** 판정용은 `python -m model_lab.conformal --base <후보> --baseline B24_drift`입니다. 서비스 산출물은 `--final`로 감쌉니다(`--final`은 비교하지 않으므로 `--baseline`이 필요 없습니다). 구간은 앞 회차 잔차가 있는 회차에만 생기고, F2018~F2020에는 사유가 기록됩니다.
5. **서비스 산출물:**

   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend:/app" -v "${lab}:/audit" updater python -u -m model_lab.train_candidate --panel /audit/<서비스 패널> --recipe mid_direct --spec <선택 후보 spec> --cutoff <서비스 기준월> --output /audit/candidates/<후보>-<기준월>.joblib
   ```
6. `promote_model` → 재빌드 → 골든 재기록(`select_golden --as-of <기준월>`) → 25개 구 `/api/complexes` 확인 → `main` PR. API 응답의 `forecasts`는 3·6·12·24 네 개이고, 24개월 항목은 `horizon_group: "mid"`, `cagr_percent`를 가집니다. `validate_api.py`는 앞의 3·6·12개월만 기준 가격과 맞춥니다.
7. **제한:** `mid_direct`의 중기(24개월) 값은 거래 3건 이상 면적군에만 나옵니다. A안 레시피(`model-a`)가 병합되기 전에는 희소 면적군을 여는 spec(`eligibility.min_count12 = 1`, W5)을 학습 단계에서 거부하고, 병합 뒤에는 아래 "A안·결합" 절을 따릅니다.
8. **롤백:** 위 롤백 절차와 같습니다. 이전 3기간 산출물로 돌아가면 화면의 2년 표시는 자동으로 사라집니다.

### A안(12·24개월 직접)·W5 결합 승격 — 초안 (계약 `development/plans/contract-mid-horizons.md`)

W7 절과 다른 점만 적습니다. A안 레시피(`model-a` 브랜치)가 `backend`에 병합된 뒤에 씁니다. 명령의 옵션 이름은 레시피 병합 때 다시 확인합니다.

1. **기간 묶음:** 응답의 `horizon_group`은 3·6개월 `"short"`, 12·24개월 `"mid"`입니다(예전에는 12개월도 `"short"`). 판정 규칙은 그대로 기간 값으로 나눕니다(12개월 이하는 2-3 규칙).
2. **A안 실험:** 기준선은 W7과 같은 `B24_drift`. `mid12_source`는 적지 않습니다(기본 `"curve"`).

   ```powershell
   docker compose run --rm lab python -u -m model_lab.experiment --lab /audit --name A_12_24 --recipe mid_direct --base core-time --groups activity,macro --spec-set half_life=48 --spec-set 'mid_horizons=[12,24]' --baseline B24_drift
   ```
   - 보고서의 `mid12_verdict.passed`가 12개월 직접 vs 곡선 판정입니다. 합격이면 다음 실험(결합)의 spec에 `mid12_source: "direct"`를 **실행 전에** 넣고, 불합격이면 적지 않습니다.
   - 먼저 확인: 3·6·12개월 F2021~F2025 MAE = `reports/W2_hl48`, 24개월 MAE = `reports/M1_24`(소수점까지).
3. **결합 실험(W5와 A안이 모두 합격한 뒤):**

   ```powershell
   docker compose run --rm lab python -u -m model_lab.experiment --lab /audit --name A_12_24_sparse --recipe mid_direct --base core-time --groups activity,macro --spec-set half_life=48 --spec-set 'mid_horizons=[12,24]' --spec-set 'eligibility={"min_count12":1,"mid_min_count12":3}' --baseline B24_drift
   ```
   (A안 12개월 직접이 합격했으면 `--spec-set mid12_source=direct`를 더합니다.)
   - 확인: 3·6개월 = `W5_hl48_sparse`, 24개월(과 직접일 때 12개월) = `A_12_24`, 곡선일 때 12개월 = `W5_hl48_sparse`. 산출물 배열 비교로 봅니다(계약 8장 (c)).
4. **서비스 산출물:** W7 절 5번과 같되, 결합 후보의 spec 파일(`experiments/specs/A_12_24_sparse.json`)을 씁니다. 산출물에 `horizon_sources`(`"12": "curve"` 또는 `"direct"`)와 `eligibility`가 기록됩니다.
5. **승격 검사가 더 보는 것:**
   - 서비스 산출물과 회차 산출물의 `eligibility`, `horizon_sources`가 같아야 합니다.
   - `horizon_sources["12"]`가 `"direct"`이면 보고서의 `mid12_verdict.passed`가 `true`여야 합니다("12개월 직접 예측은 mid12_verdict 합격이 필요합니다").
   - 보고서 `mid12_verdict.served`가 서비스 산출물의 12개월 출처와 다르면 다른 설정의 보고서로 보고 거부합니다.
   - `min_count12 = 1`이면 지금처럼 `sparse_verdict` 합격이 필요합니다(희소 판정은 3·6개월만).
6. **응답 모양:** 거래 3건 이상 면적군은 `forecasts`가 3·6·12·24 네 개. 1~2건 면적군은 3·6개월 두 개만 있고 12·24개월 항목이 **없습니다**(`null`이 아님). 설명(`explanation.horizons`)과 예측 스냅샷도 같은 기간만 가집니다. 직접 예측 기간(24개월, 직접일 때 12개월)의 설명에는 모델 보정이 0입니다.
7. **골든:** 승격 뒤 `select_golden --as-of <기준월>`로 다시 기록합니다. 산출물이 희소 면적군을 열면(`min_count12 = 1`) 광진구의 거래 1~2건 면적군 하나가 `sparse` 사례로 자동으로 들어가고, `check_golden`은 그 사례가 3·6개월만·`confidence_tier: "medium"`으로 나오는지 오프라인과 API 양쪽에서 봅니다. 승격 검사는 예전 골든(사례 2개)으로도 통과합니다.
8. **`confidence_tier`:** 거래 3건 미만 행은 응답·홈 목록·스냅샷에서 `"medium"`입니다. 저장값이 아니라 행의 `count12`로 매번 매기므로(`inference.confidence_tier`) 승격·롤백 때 다시 게시할 필요가 없습니다.

### 승격 뒤 (수동)

1. `backend`에 커밋하고 api·updater를 다시 빌드합니다.

   ```powershell
   git add backend/joint_model.joblib backend/model_manifest.json backend/model_archive backend/model_explain_baseline.json
   ```

   ```powershell
   git commit -m "운영 모델 교체"
   ```

   ```powershell
   docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
   ```

   ```powershell
   docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
   ```

2. 골든 확인. 오프라인은 새 기대값을 출력하고, 온라인은 API가 같은 값을 내야 합니다. 서비스 기준월이 골든과 다르면 `select_golden --as-of <현재 기준월>`로 먼저 다시 기록합니다.

   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://api:8000
   ```

   이어서 25개 구의 목록이 모두 열리는지(상태 200, 행 1개 이상) 확인합니다. 실패한 구와 상태가 표로 나오고, 하나라도 실패하면 종료 코드가 1입니다.

   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.check_golden --all-districts --base-url http://api:8000
   ```

3. [예측 성능 화면 운영 안내](forecast-performance.md)의 "과거 검증"을 **F2025 회차 산출물**(`candidates/x/*-2025-04.joblib`)로 실행합니다(1단계 학습은 생략). 평가 → 공개 기준 JSON 교체 → `--role official` 가져오기 순서입니다.
4. `main`에 병합해 배포합니다.

## 롤백

직전 모델을 `model_archive`에서 되돌리고 manifest를 되돌립니다. DB는 필요 없습니다. 물러난 모델도 `model_archive`에 남습니다. 순서대로 합니다.

1. 롤백합니다.

   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend:/app" updater python -m model_lab.promote_model --rollback
   ```

2. `backend`에 커밋합니다(`joint_model.joblib`, `model_manifest.json`, `model_archive`).
3. api·updater를 다시 빌드합니다(승격 뒤 1단계의 두 명령. updater는 `--no-deps`).
4. 공개 기준 JSON(`seoul-forecast-reference.json`)을 이전 모델의 평가본으로 되돌립니다.
5. `official` **그리고 `trend`**를 같은 평가본으로 다시 가져옵니다([예측 성능 화면 운영 안내](forecast-performance.md)).
6. 확인합니다.
   - `/api/performance`의 운영 모델 SHA-256·cutoff가 `model_manifest.json`의 `current`와 같습니다.
   - official의 `model_sha256`이 4단계 JSON의 값과 같고, trend도 같은 평가 실행에서 가져온 것입니다.
   - `operations/verify_public.py`가 전부 PASS입니다.

실시간 추적 스냅샷은 저장 당시의 모델 SHA-256을 그대로 두며 되돌리지 않습니다.

## 알아 둘 것

- 모델을 파일 복사로 직접 바꾸면 `model_manifest.json`과 어긋나 승격·롤백과 테스트가 거부합니다.
- `train_seoul.py`, `evaluate_districts*.py`는 운영 모델 파일을 읽지 않고 고정 레시피 `evaluate_districts.CURRENT_RECIPE`(이전 운영 모델 A0의 spec·피처, W3 뒤 12-03)로 학습·비교합니다. `verify_southern.py`와 함께 열 이름이 `gwangjin_*`라고 가정하므로, `district_*` 이름의 모델을 처음 승격하는 PR에서 함께 정리합니다.
- 서비스에서 `reject_row`인 추가 피처 등 필수 입력이 빠진 행은 그 행만 예측에서 빠지고(목록은 `predictable = false`, 상세는 404), 빠진 행 수와 첫 이유가 로그에 남습니다. 모든 행이 빠지면 오류로 기록됩니다. 승격 검사는 승격 시점의 값만 확인하므로, 승격 뒤에는 `check_golden --all-districts`로 25개 구를 확인합니다.
- 운영 모델이 추가 피처를 쓰기 시작하면, 그 공급자가 실패한 날의 게시는 중단되고 이전 입력이 유지됩니다.
