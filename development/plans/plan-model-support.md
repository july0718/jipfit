# 모델 담당자 자립을 위한 백엔드 지원 설계서 (4차, 백엔드)

작성 2026-12-03 · 대상 브랜치 `backend` · 입력: `plan-model-improvement.md` §6~§10, 12-03 전체 감사(`API-02①`)
목적: 모델 담당자가 W3(승격 직전까지)·W5·W6·W8을 **백엔드를 기다리지 않고** 진행하게 한다. 승격 이후의 반영(재빌드·골든·공개 기준 JSON·`main` 병합)은 백엔드 담당이 직접 한다.

## 0. 범위

| 묶음 | 내용 | 막고 있던 것 | 기한 |
|---|---|---|---|
| **A** | 모델 작업 환경 번들 | 모델 담당자가 실험을 시작할 수 없음 | 즉시 |
| **B** | API-02① 수정과 25개 구 확인 도구 | W3 승격 때 구 전체 500 위험 | W3 승격 전(12-08 주) |
| **C** | W6 컨포멀 구간 도구 | W6를 할 수 없음 | W6 시작 전(12-08~14) |
| **D** | 장기(24~60개월) 모델 관련 로컬 파일 정리 | 발표 전 범위에서 제외 결정(12-03) | 위 묶음과 독립 |

**이번에 하지 않는 것:** `gwangjin_*` → `district_*` 열 이름 변경(운영 DB·모델 산출물·패널에 걸쳐 위험이 크고 효과가 이름뿐), W4 스태킹 레시피, sentiment 운영 DB 반영(실험에서 효과가 확인된 뒤), 공시가격 수집. 이들은 각 필요가 생길 때 별도 설계한다.

### 공통 원칙
- 운영 컨테이너(db·api·updater·tunnel)는 재시작·재빌드하지 않는다. 테스트는 `docker compose run --rm --no-deps -v "<repo>/backend:/app" updater python -m unittest <모듈>`로 한다.
- 운영 DB는 읽기도 하지 않는다(묶음 A~D는 모두 오프라인 도구·파일 작업이다).
- 구현은 묶음 단위로 커밋한다. 소유 파일 밖은 고치지 않는다.
- **충돌 주의:** 12-03 03시 현재 작업 트리에 `inference.py`, `complex_list.py`, `main.py`, `district_summary.py`, `refresh.py` 등의 미커밋 수정(감사 후속 계획 `plan.md` Phase 1·2)이 있다. 묶음 B는 그 수정이 커밋된 **뒤에** 시작한다.

---

## 묶음 A. 모델 작업 환경 번들

### A-1. 배경과 사실
- 실험 도구는 오프라인이며 DB 없이 돈다(패널 디렉터리와 CSV만 읽음). 필요한 것은 저장소(`backend` 브랜치 + `lab` 이미지)와 저장소 밖 폴더 `jipfit-model-lab/`이다.
- `jipfit-model-lab/` 구성과 크기(12-03): `panel-2026-11` 229MB, `candidates` 68MB, `reports` 25MB, `extras` 1.2MB, `experiments` 188KB. 이 폴더는 Git에 없고 팀 공유 폴더에도, DB 백업에도 없다.
- 패널 `panel-2026-11`은 중복 단지 4쌍 병합(12-03) 전 상태다. 재내보내기는 3.5~4.5시간이므로 지금 하지 않고, W3 승격 때 서비스 기준월로 다시 낸다. 번들 README에 이 사실을 적는다.

### A-2. 산출물

1. **`operations/pack_model_lab.ps1`** (신규)
   - 입력: `-Lab`(기본 `..\jipfit-model-lab`), `-Output`(기본 `..\jipfit-team-share\모델작업환경`), `-AllCandidates`(스위치).
   - 동작: 임시 폴더에 아래를 모아 `jipfit-model-lab-YYYYMMDD.zip`으로 압축하고 SHA-256 목록 `jipfit-model-lab-YYYYMMDD.sha256`을 같이 쓴다.
     - 포함: `panel-*/`(manifest 포함 전부), `extras/`, `experiments/`(`ledger.csv`, `specs/`, `*.py`), `reports/`(전부).
     - `candidates/`는 기본으로 `W2_hl48`만 포함한다(W3 승격 후보이자 W8 앙상블 구성원). `-AllCandidates`면 전부.
     - 제외: `.env`, `*.key`, 이름에 `secret`·`token`이 든 파일. 포함 전에 파일 목록을 출력하고, 제외 규칙에 걸린 파일이 있으면 이름을 알려 준다(내용은 열지 않는다).
   - 실패 조건: `-Lab`에 `panel-*`가 없으면 중단한다. 같은 이름의 zip이 있으면 덮어쓰지 않고 중단한다.
   - `-WhatIf`(미리보기): 파일 수·총 크기만 출력하고 아무것도 쓰지 않는다.
2. **`jipfit-team-share/모델작업환경/README.md`** (스크립트가 같이 복사, 원본은 `operations/model-lab-bundle.md`)
   - 받는 사람이 할 일을 순서대로: ① 저장소 `backend` 브랜치를 받는다(`model` 브랜치는 `main`을 합쳐 만든다). ② zip을 풀어 저장소 **옆** `..\jipfit-model-lab`에 둔다(폴더 구조 그림 포함). ③ SHA-256 확인 명령. ④ `docker compose --profile lab build lab`. ⑤ 동작 확인(아래 A-3). ⑥ 이후 명령은 `operations/model-promotion.md` §8(실험)·§9(알고리즘 비교).
   - 요구 사양: Docker 메모리 15.5GB 이상 권장, `compare` 1회 약 5GB라 동시 2개까지. LSTM만 NVIDIA GPU PC의 `backend\.venv-gpu`가 필요(§9).
   - 알려 둘 것: DB는 필요 없다(승격 직전까지). 승격 실행(`promote_model`)과 그 뒤는 백엔드 담당이 한다. 패널은 12-03 병합 전 상태이며 W3에서 다시 낸다. 실험은 `ledger.csv`에 누적된다.
3. **`model_lab/summarize`로 동작 확인**: 풀어 놓은 폴더에서 아래가 표를 출력하면 번들이 정상이다.
   ```powershell
   docker compose run --rm lab python -m model_lab.summarize --lab /audit W2_hl48 W8_lgbm
   ```

### A-3. 검증
- 스크립트 `-WhatIf`가 파일 수·크기를 출력하고 디스크를 바꾸지 않는다.
- 실제 실행 후 zip을 **빈 임시 폴더**에 풀고 SHA-256이 일치하며, 위 `summarize`가 W2_hl48 행을 출력한다.
- zip 안에 `.env` 등 제외 대상이 없다(`Expand-Archive` 후 파일 이름 검사).
- 백업 문서(`operations/backup.md`)에 "모델 작업 폴더는 DB 백업에 들어 있지 않다"는 한 줄을 더한다.

### A-4. 소유 파일
`operations/pack_model_lab.ps1`, `operations/model-lab-bundle.md`, `operations/backup.md`(한 줄).

---

## 묶음 B. API-02① 수정과 25개 구 확인 도구

> **범위 축소(12-03):** B-2의 1~4번(추론 관대 모드, `complex_list`·`/api/predict`·`forecast_tracking` 처리)은 감사 후속 계획(`jipfit-prototype/plan.md` Phase 2의 C1, `required_missing`·`servable`)이 같은 문제를 고치므로 **여기서 구현하지 않는다.** 감사 C1이 커밋된 뒤 남는 일만 **B'** 로 한다.
> - B'-1: B-2의 5번 `check_golden --all-districts`와 6번 `model-promotion.md` 한 줄(테스트는 B-3 마지막 항목).
> - B'-2: 감사 C1 결과 확인. 거부 행이 `/api/complexes`에서 `predictable: true`인데 `returns`가 비어 화면이 어색하면, B-2의 2번처럼 그 행의 `predictable`을 `false`, `confidence_tier`를 `null`로 덮어쓴다. `forecast_tracking`의 "이번 달 입력에서 빠진 면적군 삭제" 문장이 거부 행의 지난 스냅샷을 지우는지 확인한다(지우는 것이 맞다). **커밋 `f6c0c1d` 검토에서 확인한 것:** ① 이 삭제 문장은 `model_inputs`에 행이 남아 있으면 지우지 않으므로, 같은 달에 먼저 저장된 거부 행의 스냅샷(예: 승격 전 모델 값)이 남는다. 저장 뒤 거부 행의 같은 달 스냅샷도 지우게 한다. ② `servable`은 피처 열 자체가 없어도(공급자 누락 등 설정 오류) 모든 행을 조용히 빼므로, `complex_list`·`save_snapshots`에서 빠진 행 수와 첫 피처 이름을 `logging.warning`으로 남긴다(전부 빠지면 `error`).
> - 감사 C1과 이름이 다르다: `rejected_rows`·`predict_growth_lenient`·`forecast_many_lenient`는 만들지 않고 감사 C1의 `required_missing`·`servable`을 쓴다. 404 문구도 감사 C1의 것을 따른다.

### B-1. 문제 (감사 API-02①)
`inference.check_inputs`는 `reject_row`로 선언된 확장 피처 값이 **한 행이라도** 비면 `ValueError`를 낸다. 호출 경로별 결과:

| 경로 | 지금 동작 | 영향 |
|---|---|---|
| `complex_list.py`의 `predict_growth(active_model, inputs)` (구별 `/api/complexes`) | 예외 전파 → 500 | 그 구 전체 목록이 열리지 않음 |
| `main.py` `/api/predict` → `forecast` | 예외 → 500 | 그 단지만 |
| `forecast_tracking.save_snapshots` → `forecast_many` | 예외 → 월간 기록 실패 | 예측 성능 실시간 추적 중단 |
| `model_lab`·`evaluate_*`의 `predict_panel` | 해당 없음(패널 경로는 다른 함수) | — |

현 운영 모델은 형식 1이라(`hasattr(model, "input_kind")` 거짓) `check_inputs`가 호출되지 않아 지금은 발생하지 않는다. 확장 피처를 쓰는 형식 2 모델을 승격할 때 드러난다.

### B-2. 설계

**원칙:** 데이터 값 부족은 "그 행 예측 불가"이고, 설정 오류(모델이 요구하는 피처 열이 입력에 없음)는 지금처럼 예외다.

1. `inference.py`
   - 신규 `rejected_rows(model, rows) -> list[str | None]`: 행마다 값이 비어 거부되는 피처 이름(없으면 `None`). 피처 **열 자체가 없는** 경우는 여기서 처리하지 않고 기존처럼 `ValueError`("Model input lacks features")를 낸다.
   - `check_inputs`는 `rejected_rows`를 쓰도록 바꾸고, **엄격 모드(기본)는 지금과 같은 메시지로 예외**를 유지한다(골든·검증 스크립트가 의존).
   - 신규 `predict_growth_lenient(model, rows) -> list[list[float] | None]`: 거부된 행은 `None`, 나머지는 한 번에 모델 호출해 `predict_growth`와 같은 값. 거부 행이 전부면 모델을 호출하지 않는다.
   - 신규 `forecast_many_lenient(model, rows) -> list[dict | None]`: 같은 규칙. 기존 `forecast_many`는 엄격 모드로 둔다.
2. `complex_list.py`: `predict_growth` → `predict_growth_lenient`. `None`인 행은 `returns`에 넣지 않는다(결과 `{}`). 해당 행의 `predictable`은 `false`, `confidence_tier`는 `null`로 내려가게 한다(`predictable`은 SQL에서 계산하므로, 거부 키 집합을 만들어 Python에서 덮어쓴다). 거부 행 수를 구별로 한 번만 `logging.warning`("input rejected: n rows, feature x")으로 남긴다.
3. `main.py` `/api/predict`: 거부되면 404 `"선택한 단지와 면적군의 예측 입력 값이 부족합니다."`(지금의 "모델 입력이 없습니다"와 구분). 프론트는 404를 "예측 없음"으로 처리하므로 화면 변경 없음.
4. `forecast_tracking.save_snapshots`: `forecast_many_lenient`를 쓰고 `None` 행은 건너뛴다. 끝의 "이번 달 입력에서 빠진 면적군 삭제" 문장이 건너뛴 행에도 맞게 동작하는지 구현자가 확인한다(거부 행은 제공되지 않는 것이므로 삭제되는 것이 맞다). 건너뛴 수를 로그에 남긴다.
5. 승격 점검 보강: `model_lab/check_golden.py`에 `--all-districts`(온라인 전용, `--base-url` 필요)를 더한다. `/api/districts`의 구 25개 각각에 `/api/complexes?district=구`를 호출해 ① 상태 200 ② 행 수 > 0을 확인하고, 실패한 구와 상태를 표로 낸다. 실패가 하나라도 있으면 종료 코드 1. 기존 골든 확인은 그대로다.
6. `operations/model-promotion.md`의 승격 뒤 2단계(골든 확인)에 `--all-districts` 명령을 한 줄 더한다.

### B-3. 테스트 (모두 DB 없이)
`test_inference_lenient.py`(신규) 또는 기존 `test_feature_registry.py`/`test_model_contract.py` 근처에 추가:
- `reject_row` 피처가 든 형식 2 모델과 5행 입력에서 2행의 값이 비면: `rejected_rows`가 2곳에 이름을, 나머지에 `None`을 낸다.
- `predict_growth_lenient`: 정상 3행의 값이 `predict_growth`(3행만 넣은 것)와 **정확히 같고**, 거부 2행은 `None`.
- 엄격 모드 `check_inputs`/`forecast`는 같은 입력에서 지금과 같은 예외 메시지.
- 거부 행이 전부면 모델 호출이 일어나지 않는다(가짜 모델의 호출 횟수 0).
- 피처 열이 입력에 없으면 lenient도 `ValueError`.
- `complex_list`: 거부 행의 `returns == {}`, `predictable == False`, 나머지 행은 정상(기존 테스트 파일에 이어서).
- 형식 1 모델(`input_kind` 없음)은 동작 변화 없음.
- `check_golden --all-districts`: 가짜 서버 응답(구 2개, 하나는 500)으로 종료 코드 1과 실패 구 이름 출력.

### B-4. 소유 파일
`inference.py`, `complex_list.py`, `main.py`(한 곳), `forecast_tracking.py`, `model_lab/check_golden.py`, `operations/model-promotion.md`(한 줄), 테스트 파일.

---

## 묶음 C. W6 분할 컨포멀 구간 도구

### C-1. 사실
- 모델 계약은 분위수 `(0.1, 0.5, 0.9)`를 지원한다(`model_contract.QUANTILES`). 산출물 모델이 `quantiles` 속성과 `predict_quantiles(table, months=…)`를 가지면 `inference.run_model_quantiles`가 `(n, 기간 수, 3)`을 받고, `compare_models`가 q10·q90 포함률(`coverage_80_pct`)을 계산하며 판정에 "포함률 70~90%" 규칙이 들어 있다.
- 평균 앙상블 도구(`model_lab/ensemble.py`)가 "이미 학습된 후보를 감싸 새 후보 산출물을 만들고 `compare`로 판정"하는 방식의 선례다. 컨포멀도 같은 틀을 쓴다.
- 기존 `reports/W2_hl48`에는 행별 예측(`predictions.parquet`)이 없다(`--save-predictions`는 기본 꺼짐). 그러므로 **도구가 스스로 잔차를 계산한다**(후보 폴드 모델로 각 폴드의 시험 행을 예측; 재학습 없음, 학습 후보 산출물은 `candidates/<이름>/`에 이미 있음).

### C-2. 방법 (시계열 분할 컨포멀)
폴드는 시간순(F2021~F2025)이고 정답은 미래 값이다. 같은 폴드 안 잔차로 구간을 만들면 시험 정보가 새므로, **폴드 k의 구간은 앞선 폴드(<k)의 시험 잔차만으로** 만든다.
- 잔차 `r = y − 예측`(로그 변화, 기간 h별). 기간별로 앞선 폴드 잔차 전체를 모아 하위 10%·상위 90% 분위수 `a_h`, `b_h`를 구한다.
- 폴드 k 모델의 구간: `q10 = 예측 + a_h`, `q50 = 예측`, `q90 = 예측 + b_h`.
- **F2021은 앞선 폴드가 없어** 구간을 만들 수 없다(해당 폴드는 구간 없음). 그래서 구간 판정은 F2022~F2025 4개 회차의 합산 포함률로 하고, 이 사실을 보고서에 적는다.
- 운영용(승격) 산출물에는 **5개 폴드 전체 잔차**로 만든 `a_h`, `b_h`를 쓴다(별도 `--final`).
- 잔차는 국면에 따라 부호가 바뀌고 공통 성분이 크다(M0 분해). 따라서 포함률이 회차마다 크게 다를 수 있다. 이것이 W6의 핵심 관찰이므로 회차별 포함률과 국면 전환기(예: F2022·F2023 12개월)의 포함률을 따로 보고한다.

### C-3. 설계
1. **`model_lab/conformal.py`** (신규)
   ```
   python -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 [--final] [--min-rows 200]
   ```
   - 입력: `candidates/<base>/<recipe>-<cutoff>.joblib`(폴드별) + 패널(`experiment`가 쓰는 것과 같은 경로·행 선정).
   - 단계: ① 각 폴드 시험 행을 `compare_models`가 쓰는 같은 규칙(`test_rows`, 성숙 정답이 있는 행)으로 골라 base 모델로 예측해 기간별 잔차를 저장(`reports/<name>/residuals.parquet`: fold, horizon, complex_id, area_group, month, district, y, prediction, residual). ② 위 방법으로 폴드별 `a_h`, `b_h`(`conformal.json`에 폴드·기간별 값과 표본 수 기록). ③ 폴드마다 `ConformalModel` 산출물 `candidates/<name>/conformal-<cutoff>.joblib`을 쓴다. ④ `experiment`와 같은 방식으로 `compare`를 돌려 판정 보고서(`reports/<name>/report.json`)를 쓰고 ledger에 기록한다.
   - `ConformalModel`: base 모델을 감싼다. `features`, `input_kind`, `horizons`, `sequence`는 base를 따르고 `quantiles = (0.1, 0.5, 0.9)`. `predict(table, months, sequence=None)`은 base 결과를 그대로 돌려준다(점 예측 불변). `predict_quantiles(table, months, sequence=None)`은 `(n, len(months), 3)`을 낸다. `months`에 `a_h`가 없는 기간이 있으면 예외.
   - 요구 패키지 버전은 base와 같다(`ensemble.merged_requires` 재사용 또는 base 값 복사).
   - 방어: 기간별 잔차 표본이 `--min-rows` 미만이면 그 기간 구간을 만들지 않고 중단한다. 폴드 0개 이전 잔차가 없는 F2021은 구간 없이 base만 감싼다(`quantiles`를 갖지 않는 산출물).
2. **점 예측 불변 확인**: 래핑 전후 `predict` 결과가 같음을 도구가 스스로 확인하고(무작위 100행), 다르면 중단한다. 이로써 W6가 W3 승격 후보의 점 예측을 바꾸지 않음이 보장된다.
3. **`summarize` 표시**: `model_lab/summarize.py`가 포함률 열(`coverage_80_pct`)을 이미 보여 주는지 확인하고, 없으면 한 열을 더한다. 회차별 포함률 표는 `reports/<name>/coverage_by_fold.csv`로 도구가 쓴다.
4. **승격 연결**: `promote_model`이 `quantiles`를 가진 산출물을 받는지(`artifact_quantiles` 검증, 응답의 `low_/high_` 필드)는 기존 계약을 따른다. 승격 시 `--final` 산출물을 쓰며, 승격 절차 문서(`model-promotion.md`)에 한 단락을 더한다. 승격 후 프론트는 80% 범위를 값이 올 때만 보이므로 화면 변경은 없다.

### C-4. 테스트 (DB·실제 패널 없이 합성 데이터)
`test_conformal.py`(신규):
- 합성: 5개 폴드, 기간 3개, 폴드마다 잔차를 알려진 분포로 만든 가짜 base 모델·가짜 시험 행. 폴드 k의 `a_h`, `b_h`가 **폴드 <k 잔차만으로** 계산됨(폴드 k 자신의 잔차를 바꿔도 구간이 안 바뀜)을 검증.
- F2021은 구간 없음, F2022는 F2021 잔차만 사용.
- `ConformalModel.predict`가 base와 정확히 같고, `predict_quantiles`가 `q10 ≤ q50 ≤ q90`이며 모양이 `(n, H, 3)`.
- 직렬화·`load_artifact`·`validate_artifact` 통과(`quantiles` 계약).
- 표본 부족이면 중단.
- `compare_models`가 `coverage_80_pct`를 계산하는 경로를 합성 산출물로 통과(기존 `test_compare_models.py` 패턴 재사용).

### C-5. 소유 파일
`model_lab/conformal.py`, `model_lab/summarize.py`(필요 시 한 열), `operations/model-promotion.md`(한 단락), `test_conformal.py`.

### C-6. 잔차 시점 차단(엠바고) — 12-03 C 검토 후 추가 (구현 6f3f33d 위에)

**문제.** C-2의 "앞선 폴드의 잔차"는 폴드 이름으로만 거른다. 그런데 앞선 폴드 시험 행의 정답이 실현되는 기간이
뒤 폴드의 시험 기간과 겹친다. F2021 시험 행(2021-04~09)의 12개월 정답은 2022-04~09에 실현되는데(알려지는 때는
+2개월인 2022-06~11), F2022의 학습 시점은 2022-04이고 시험 기간도 2022-04~09다. 그래서 F2022의 12개월 구간에
2022년 하락기의 오차가 미리 들어간다. 오차의 큰 부분이 국면 공통 성분이므로(M0 분해) 12개월 포함률이 실제보다
좋게 나올 수 있다. 시험 행 정보를 직접 쓰는 누출은 아니지만, 폴드 k 시점에 알 수 없는 정보를 쓴다.

**규칙.** 학습 데이터와 같은 성숙 규칙을 잔차에도 적용한다(`model_lab/folds.py` 머리말: 학습은 `m + h + 2 <= cutoff`인 목표만 쓴다).
- 폴드 k의 구간: 앞선 폴드(<k)의 잔차 행 중 `month + h + 2 <= cutoff_k`(월 단위 Period 서수)인 행만 쓴다
- `--final`: 모든 폴드의 잔차 행 중 `month + h + 2 <= 서비스 산출물의 cutoff`인 행만 쓴다
- 폴드 일정으로 계산한 결과(참고, 구현은 일정을 하드코딩하지 않고 위 식으로 계산한다):

  | 폴드(cutoff) | 3개월 | 6개월 | 12개월 | 구간 |
  |---|---|---|---|---|
  | F2021(2021-04) | 앞선 폴드 없음 | | | 없음 |
  | F2022(2022-04) | F2021 6개월 전부 | F2021 5개월분(2021-04~08) | **0행** | 없음 |
  | F2023(2023-04) | F2021·F2022 | F2021·F2022(일부) | F2021 | 있음 |
  | F2024·F2025 | 앞선 폴드 대부분 | | | 있음 |

  즉 구간 판정은 **F2023~F2025 3개 회차**의 합산 포함률로 한다(기존 F2022~F2025에서 줄어듦)

**설계(`model_lab/conformal.py`).**
1. `known_residuals(residuals, cutoff)`(신규): `pd.PeriodIndex(residuals.month, freq="M").asi8 + residuals.horizon + 2 <= pd.Period(cutoff, freq="M").ordinal`인 행만 돌려준다
2. `fold_offsets(residuals, folds, horizons, min_rows)`: 둘째 인자를 폴드 이름 목록에서 `Fold` 객체 목록으로 바꾼다
   (이름과 `cutoff`가 필요). 폴드 k의 표본 = `known_residuals(앞선 폴드 행, fold_k.cutoff)`.
   - 어느 기간이든 표본이 `min_rows` 미만이면 **중단하지 않고** 그 폴드를 구간 없음(`None`)으로 둔다.
     사유를 `{fold: {horizon: 쓴 행 수}}`로 따로 돌려주거나 기록할 수 있게 한다(아래 3번)
   - 기간 일부만 구간을 두는 방식은 쓰지 않는다: `compare_models`의 포함률 계산이 한 폴드의 모든 기간에 분위수가 있어야 하므로,
     한 기간이라도 모자라면 그 폴드 전체를 구간 없음으로 둔다(F2022는 3·6개월 표본이 있어도 구간 없음)
3. `run`: 구간 있는 폴드가 `MIN_JUDGED_FOLDS = 2`개 미만이면 아무 파일도 쓰기 전에 `ValueError`로 중단한다
   (`--min-rows`를 크게 잡은 경우 등). 로그의 폴드별 줄에 구간 없음 사유를 적는다
   (예: `F2022: 구간 없음(학습 시점까지 알려진 12개월 잔차 0행 < 200)`)
4. `conformal.json`: 다음을 더한다
   - `"embargo": "a residual row counts for fold k only when month + h + 2 <= cutoff of k (the training maturity rule)"`
   - 폴드별·기간별로 앞선 폴드 행 수와 그중 차단된 행 수(`"available"`, `"embargoed"`), 구간 없음 사유
   - `note` 문구를 실제 `judged_folds`에 맞게(첫 폴드만이 아니라 구간 없는 폴드 전부를 적는다)
   - 로그 마지막 줄 "회차 …만 구간이 있습니다 (F2021는 구간 없음)"도 구간 없는 폴드 전부를 적게 고친다
5. `run_final`: `pooled_offsets(known_residuals(residuals, service["cutoff"]), …)`. 여기서는 기간별 표본이 `min_rows` 미만이면
   지금처럼 중단한다(승격 산출물은 모든 기간에 구간이 있어야 한다). `conformal.json`의 `final`에 차단된 행 수를 더한다
6. 모듈 docstring과 `operations/model-promotion.md`의 컨포멀 단락을 새 규칙에 맞게 고친다: "회차 k의 구간은 앞선 회차의 잔차 중
   회차 k 학습 시점에 정답이 알려진 행만으로 만든다. 그래서 F2021·F2022는 구간이 없고(F2022는 12개월 정답이 아직 없음),
   구간 판정과 `coverage_by_fold.csv`의 합산 행은 F2023~F2025 기준이다."
7. `coverage_table`은 이미 구간 있는 폴드만 합산하므로 바꾸지 않는다(합산 행 이름이 `F2023-F2025`가 되는지만 확인)

**바꾸지 않는 것.** `ConformalModel`, `build_artifact`, 점 예측 확인, 잔차 계산(`fold_residuals`)과 `residuals.parquet` 내용
(차단은 잔차를 쓸 때만 적용하므로 저장 내용은 전 행 그대로), `summarize.py`.

**테스트(`test_conformal.py`, 합성 데이터).** 기존 `residual_table`에 `month` 열을 더하고(폴드마다 실제 일정처럼 시험 월 6개),
폴드는 `model_lab.folds.SHORT_FOLDS`를 그대로 쓴다.
- 폴드 k 구간은 `month + h + 2 > cutoff_k`인 앞선 폴드 행을 바꿔도 안 바뀌고, `<= cutoff_k`인 행을 바꾸면 바뀐다
- 실제 일정에서 F2021·F2022는 구간 없음, F2023~F2025는 구간 있음. F2022의 사유에 12개월 0행이 적힌다
- F2023의 12개월 표본 수 = F2021 12개월 행 수(F2022 12개월 행은 전부 차단)
- `--min-rows`를 크게 해 구간 있는 폴드가 2개 미만이면 아무 파일도 쓰지 않고 중단
- `--final`: 서비스 cutoff 뒤에야 알려지는 행을 바꿔도 최종 구간이 안 바뀐다
- 기존 테스트 중 "앞선 폴드 잔차만 쓴다", "표본 부족이면 중단", 통합 실행(포함률 = 잔차로 센 값)은 새 규칙에 맞게 기대값을 고친다.
  "폴드 자신·뒤 폴드 잔차를 바꿔도 안 바뀐다"는 그대로 통과해야 한다

**소유 파일.** `model_lab/conformal.py`, `test_conformal.py`, `operations/model-promotion.md`(컨포멀 단락만), 이 설계서.

---

## 묶음 D. 장기(24~60개월) 모델 관련 로컬 파일 정리

결정(12-03): 장기 모델은 발표 시연에서 제외한다. 정리는 **다른 기능이 의존하지 않는 것만 삭제**하고, 삭제하면 운영·실험·DB가 깨지는 공유 자산은 유지한다. 근거는 `git grep`으로 확인한 import 관계다.

### D-1. 삭제 (코드)

| 파일 | 근거 |
|---|---|
| `backend/models/spline_curve.py`, `spline_curve.spec.json` | 호출처는 `models/registry.py`뿐 |
| `backend/models/hierarchical_gbm.py`, `hierarchical_gbm.spec.json` | 호출처는 `models/registry.py`뿐. 실험 H1·H2(불안정으로 탈락)에서만 쓰임 |
| `backend/models/registry.py` | 두 레시피의 import와 `RECIPES` 항목 삭제(`joint_curve`, `lstm` 유지) |
| `backend/inspect_horizons.py` | 운영 곡선을 12~36개월로 외삽해 보는 일회성 도구. 호출처 없음(README·`model-promotion.md`에 언급만) |
| `backend/test_long_horizon_models.py`의 `test_spline_curve_and_hierarchical_gbm_fit_predict_and_quantiles` | 삭제되는 레시피만 검사 |

`test_long_horizon_models.py`의 나머지 3개 테스트(`test_horizon_target_ppm…`, `test_folds_and_drift_baseline`, `test_shipped_format1_model_stays_3_horizons`)는 **공유 코드(타깃 계산, 폴드, 운영 모델이 3기간임을 지키는 가드)를 검사하므로 유지**한다. 파일 이름을 `test_horizon_contract.py`로 바꾸고 클래스 이름을 맞춘다.

주의: 실험 `H1_hier_core`, `H2_hier_all` 후보 산출물(`jipfit-model-lab/candidates/`)은 삭제되는 클래스를 pickle로 참조하므로 **삭제 후에는 열 수 없다.** 두 실험은 탈락했고 결과는 기획안 §4와 ledger에 남아 있다. 번들(묶음 A)에는 이 두 후보를 넣지 않는다(기본 포함 대상이 `W2_hl48`뿐이라 자동으로 빠진다).

### D-2. 삭제·수정 (문서)

| 대상 | 작업 |
|---|---|
| `development/plans/plan-long-horizon.md` | **삭제하지 않는다**(12-03 수정). 유지하는 코드 9곳(`building_ledger.py`, `macro_series.py`, `planned_stations.py`, `feature_providers/complex_fundamentals.py`·`long_macro.py`·`planned_stations.py`·`supply_pipeline.py`, `model_lab/folds.py`, `model_lab/compare_models.py`, `db/forecast_performance.sql`)이 docstring에서 이 문서의 절을 설계 근거로 가리킨다. 문서 맨 위 제목 아래에 상태 한 줄만 넣는다: `> 상태(2026-12-03): 24~60개월 모델 학습·승격은 12-22 시연 범위에서 제외되어 보류. 이 문서는 유지 중인 수집기·피처·검증 회차·성능 기록의 설계 근거로 남긴다. 결정 경위는 plan-model-improvement.md §9, 정리 내역은 plan-model-support.md 묶음 D.` 코드 docstring은 고치지 않는다 |
| `development/plans/plan-model-improvement.md` | W7 행·일정의 W7 언급·B8(공시가격) 행·§10 재개발 행을 장기 제외 결정으로 정리. 머리말의 "2차 `plan-long-horizon.md`" 언급은 남기되 "(장기 모델은 보류)"를 붙인다. §9에 결정 한 줄 추가 |
| `operations/model-promotion.md` | 319·322행(`inspect_horizons.py`, `spline_curve`·`hierarchical_gbm` 언급) 삭제, 끝의 "중·장기 확장 Step 6 수동 일괄 적재" 절 삭제(1회성 절차였고 완료됨. 안의 시설·매크로 갱신 명령은 일간·월간 갱신이 대신함) |
| `README.md` | 131·321행의 `inspect_horizons`·7개 예측기간 문구 정리 |
| `development/plans/plan-model-improvement.md`의 공유 사본(`jipfit-team-share/모델-개선-기획안.md`)과 `모델-개선-프롬프트.md` | 같은 내용으로 다시 만든다(머리말 한 줄 유지) |

### D-3. 유지 (공유 의존, 삭제 금지)

| 대상 | 유지 이유 |
|---|---|
| `backend/db/long_horizon.sql` | 운영 DB 스키마의 일부. `forecast_snapshots` 제약·`confidence_tier`·`forecast_snapshot_horizons`를 다루며 초기화 순서(`upgrade.sql`)와 얽힘. 삭제하면 새 DB 복원이 깨진다 |
| `model_contract.py`의 `ALL_HORIZONS` 등 7기간 상수, `model_lab/export_panel.py`의 `y24~y60` 타깃 | 패널 형식(`panel-2026-11`)과 보고서가 7개 정답 열을 전제. 지우면 패널·실험 재현이 깨진다 |
| `inference.py`·`main.py`의 `horizon_group`·`cagr_percent`·분위수 필드, 프론트의 기간 탭·`MOCK=long` | 값이 올 때만 보이는 구조라 해가 없고, 컨포멀(묶음 C)이 분위수 경로를 쓴다 |
| `feature_providers/long_macro.py`, `supply_pipeline.py`(재개발 피처 포함) | `export_panel` 공급자 목록에 등록돼 있고, 공급 그룹 실험이 쓴다 |
| `planned_stations.py`, `station_openings.py`, `feature_providers/stations.py`, `building_ledger.py`, `rent_trades.py`, `sequence_inputs.py`, `supply_areas.py` | 현재 모델 피처(역 거리, 건축 속성, 전세 비율)·LSTM 입력·평형 표시가 사용 |

### D-4. 재개발 수집 — **결정됨(12-03): (가) 유지**

`backend/redevelopment.py`, 월간 갱신의 `refresh_redevelopment_snapshot`(`refresh.py`), 테이블 `redevelopment_project_snapshots`·`redevelopment_geocode_cache`(스냅샷 170건)가 대상이다. 장기 모델용으로 만들었지만:
- 서울시 API가 현재 진행 중 사업만 주므로 **지난 월의 스냅샷은 다시 만들 수 없다**(삭제하면 되돌릴 수 없음).
- 월 1회 호출 비용은 작다.
- 이 피처는 현 단기 모델에는 쓰이지 않는다(2027-01 이전은 결측).

| 안 | 내용 | 권장 |
|---|---|---|
| (가) 유지 | 수집은 계속하고 모델 실험에서만 쓰지 않는다 | **권장**(비용 작고 되돌릴 수 없는 자산) |
| (나) 삭제 | 수집기·월간 작업·테이블·피처를 모두 삭제 | 장기를 완전히 접기로 확정했다면 |

(나)를 고르면 별도 설계가 필요하다(월간 작업 목록, `supply_pipeline` 피처 목록, 등록부 금지 목록, DB 테이블 삭제의 백업 선행). **사용자가 (가) 유지로 결정했다(12-03).** 코드·테이블·월간 작업은 건드리지 않고, 모델 실험에서는 재개발 피처를 쓰지 않는다(2027-01 이전 결측).

### D-5. 실행 절차와 검증
1. 위 D-1·D-2를 **한 커밋**으로 한다(`git rm`).
2. `git grep -n "spline_curve\|hierarchical_gbm\|inspect_horizons"`이 코드·문서에서 0건(Git 이력, 이 설계서, 보류 문서 `plan-long-horizon.md` 본문 제외). `plan-long-horizon` 참조는 위 D-2의 9곳과 기획안 머리말만 남는지 따로 확인해 보고한다.
3. 전체 백엔드 테스트: `docker compose run --rm --no-deps -v "${PWD}/backend:/app" api python -m unittest discover -s . -p "test_*.py"` — 실패 0.
4. 운영 모델 적재 확인: `python -c "from inference import load_model; print(load_model())"`(컨테이너, 읽기 전용)가 형식 1 모델을 정상 로드.
5. `RECIPES`에 `joint_curve`, `lstm`만 남았는지 테스트로 고정한다(`test_registry`가 없으면 한 줄짜리 테스트 추가).
6. 이미지 재빌드는 하지 않는다. 반영은 다음 정기 재빌드(W3 승격 때)에 함께 한다.

### D-6. 소유 파일
`backend/models/*`(위 4개와 registry), `backend/inspect_horizons.py`, `backend/test_long_horizon_models.py`(→ 이름 변경), 문서(D-2).

---

## 순서와 의존

| 순서 | 일 | 선행 |
|---|---|---|
| 1 | 묶음 A (환경 번들) | 없음. **가장 먼저, 오늘** |
| 2 | 묶음 D (정리) | 없음. 다른 묶음과 파일이 겹치지 않아 병행 가능. 단 D-2의 기획안 수정은 묶음 A 이후에 한 번에 |
| 3 | 묶음 B' (25개 구 확인 도구, 감사 C1 결과 확인) | 감사 후속 `plan.md`(C·D) 커밋. B 본체는 감사 C1이 대신함 |
| 4 | 묶음 C (컨포멀) | 없음(`ensemble.py` 패턴 재사용). W6가 W3 뒤라 12-08 전에만 끝나면 됨 |

구현은 묶음 단위로 따로 맡길 수 있다. 같은 파일을 두 묶음이 건드리는 곳은 `operations/model-promotion.md`(B, C, D)뿐이므로 이 파일의 수정은 마지막에 한 사람이 합친다.

## 구현자가 먼저 확인할 것 (설계에서 확인하지 못한 부분)
- `forecast_tracking`의 삭제 문장 의미(B-2의 4번).
- `model_lab/summarize.py`가 `coverage_80_pct` 열을 보여 주는지(C-3의 3번).
- W2_hl48 산출물이 형식 2인지(B 묶음의 필요성은 이 값과 무관하게 유지되지만, 승격 때의 실제 위험도가 달라진다).
- `compare_models`의 시험 행 선정 함수 이름과 시그니처(C-3의 1번, `test_rows`는 설계 중 임시 이름).
- 패널 재내보내기 시간(3.5~4.5시간)은 `plan-model-env.md`의 값을 옮긴 것이다.
