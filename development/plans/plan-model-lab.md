# 모델 개선 사전 준비 설계 (model lab)

작성 2026-11-29 · 대상 브랜치 `backend` · 기획 확정본 기준(A→F→G→E→C→D→B)

## 0. 목적과 원칙

모델 담당자가 **DB와 운영 서버 없이** 자기 PC에서 재현 → 실험 → 평가 → 로컬 API 확인 → PR까지 진행하도록 백엔드가 규격과 도구를 먼저 만든다. 백엔드 담당자는 PR을 받아 정해진 절차로 승격한다.

- 승격 전까지 운영 동작은 바뀌지 않는다. 현재 `joint_model.joblib`(형식 1)은 그대로 로드된다.
- 새 도구는 모두 오프라인 도구다. 운영 DB에는 `model_inputs`의 추가 열 두 개(`extra`, `sequence`)만 더한다(additive).
- 학습과 추론은 같은 코드로 입력을 만든다. 새 경로도 `features.build_inputs`와 `evaluate_districts.audit_panel`을 재사용한다.
- 알고리즘·하이퍼파라미터·실험 설계는 범위 밖이다(모델 담당자 몫).

## 1. 현재 구조 요약 (설계 근거)

| 위치 | 현재 동작 |
|---|---|
| `features.build_inputs` | 기준월 m의 입력 = m−19 ~ m−2 거래. `count12 < 3`이거나 최근 6개월 가격이 없으면 행 없음 |
| `evaluate_districts.audit_panel` | 기준월마다 `build_inputs` + 정답 `y{h}` = log(m+h−2 ~ m+h 월별 중앙값의 중앙값) − log_current |
| `joint_model.JointCurve` | `predict(frame, months)` → (n, 3) 로그수익률. 정답 사용 가능월 = m+h+2 |
| `train_seoul.py` | DB에서 25개 구 패널 생성 → 운영 모델의 spec/features로 JointCurve만 학습 |
| `evaluate_seoul_holdout.py` | cutoff 2025-04 고정, 2025-04~09 평가, 공개 기준 JSON과 official import 원천 |
| `inference.py` | `model.predict` 결과를 가격·수익률로 환산(지역지수 기준가격 보정 포함) |
| 이미지 | `joint_model.joblib`을 git에 두고 Dockerfile `COPY`로 api·updater에 포함 |

빈 곳: 모델 버전·사양·라이브러리 정보 없음, JointCurve 외 학습 경로 없음, DB 없이 학습 불가, 후보 비교·합격 판정·승격·롤백 없음.

## 2. A. 모델 계약 (`backend/model_contract.py`)

### 2-1. 시간 규칙 (현행 그대로 문서화)

| 항목 | 규칙 |
|---|---|
| 기준월 m | `district_input_months`의 구별 최신 월. 공시 시차 2개월 |
| 입력 창 | m−19 ~ m−2 (18개월) |
| 예측 기간 | h ∈ {3, 6, 12}. 기준월 m에서 센다 |
| 정답 | m+h−2 ~ m+h 월별 ㎡당 중앙가의 중앙값 대비 log_current의 로그 차 |
| 정답 사용 가능월 | m+h+2 |
| 예측 불가 | `count12 < 3` 또는 최근 6개월 가격 없음 → `model_inputs` 행 없음 → `/api/predict` 404, 목록 `predictable=false` |

### 2-2. 예측기 규약

```python
class Predictor(Protocol):
    features: list[str]          # 표 입력 열 (등록부 이름)
    input_kind: str              # "tabular" | "sequence"
    def predict(self, table: pd.DataFrame, months, sequence: SequenceBatch | None = None) -> np.ndarray
        # (n, len(months)) 로그수익률, 전부 유한값. months는 항상 (3, 6, 12)
```

- 출력은 **로그수익률만**. 가격 환산·지역지수 기준가격 보정은 계속 `inference._served_forecast`가 한다.
- 비유한값이 나오면 `inference`가 예외를 던진다(조용히 0으로 바꾸지 않음).
- `JointCurve`는 수정하지 않고 `inference`의 어댑터가 `sequence` 인자를 빼고 호출한다.

### 2-3. 산출물 형식 2

```python
{
  "format": 2,
  "model": <Predictor>,
  "model_version": "joint_curve@2026-11-20261201",   # <recipe>@<cutoff>-<학습일>
  "recipe": "joint_curve",                            # backend/models 레지스트리 키
  "spec": {...},                                      # 레시피 하이퍼파라미터(JSON 직렬화 가능)
  "features": [...], "input_kind": "tabular",
  "sequence": {"months": 18, "channels": [...]} | None,
  "scope": [25개 구 코드], "cutoff": "2026-11",
  "panel": {"asof": "2026-11", "sha256": "..."},     # 학습에 쓴 패널
  "requires": {"scikit-learn": "1.9.1", ...},        # 정확한 버전
  "training": {"rows": ..., "tasks": {...}},
}
```

- `inference.load_model()`은 형식 1(키 `format` 없음)도 계속 받는다. 이 경우 `model_version = "joint_curve_allhistory@" + cutoff`, `input_kind = "tabular"`로 간주한다.
- 형식 2는 `requires`의 각 패키지 버전이 설치본과 정확히 같아야 로드한다. 다르면 시작을 거부한다.
- 레시피 클래스는 `backend/models/` 패키지에 둔다(joblib 역직렬화를 위해 API 이미지에 있어야 함). `models/registry.py`의 `RECIPES = {"joint_curve": ..., ...}`. 기존 `joint_model.py`는 피클 경로 호환을 위해 그대로 둔다.
- `model_fingerprint()`에 `model_version`을 추가한다. `/api/predict` 응답과 예측 성능 화면 payload에 `model_version`을 노출한다.

## 3. F. 피처 등록부 (`backend/feature_registry.py`)

### 3-1. 정의

```python
FeatureDef(name, legacy_name=None, kind="core"|"macro"|"extra",
           unit, description, asof="window"|"release"|"static", missing="nan"|"reject_row")
```

- 현행 18개를 등록한다. 지역지수 2개는 `name="district_apt_index_change_3m"`, `legacy_name="gwangjin_apt_index_change_3m"` 식으로 둔다.
- DB 열 이름은 이번에는 바꾸지 않는다. `inference`와 패널 생성기가 등록부의 별칭으로 양쪽 이름을 모두 제공해, 새 모델은 `district_*`, 현행 모델은 `gwangjin_*`로 읽는다. 실제 열 이름 변경은 첫 신규 모델의 승격 PR에서 한다.

### 3-2. 새 데이터 두 경로

| 경로 | 방법 | 운영 영향 |
|---|---|---|
| 실험 | `--extra-features 파일.csv` + 같은 이름의 `파일.features.json`(각 열의 단위·asof·missing·출처) | 없음 |
| 운영 | `backend/feature_providers/<이름>.py`의 `compute(db, keys, anchor) -> DataFrame`. 패널 생성과 `refresh.publish`가 같은 함수를 호출 | `model_inputs.extra jsonb` 열 1개 추가(최초 1회) |

- CSV 키: `complex_id, area_group, month` / 정적 값은 `complex_id` 또는 `complex_id, area_group`만으로 허용.
- `predict_growth`는 `extra`를 펼쳐 표 입력에 합친다.

### 3-3. 시점 누출 검사 (`feature_registry.check_extra`)

1. **금지 목록**: `existence_status`, `complex_lifecycle_*`, `demolition_confirmed`, 멸실·재건축 판정에서 파생된 값. 이름이나 출처 선언이 걸리면 거부한다.
2. `asof="release"`: CSV에 `available_at` 열이 있어야 하고, 모든 행이 `available_at ≤ month 1일`이어야 한다. 거시지표와 같은 방식(merge_asof)으로 붙인다.
3. `asof="static"`: 건물 속성(준공연도, 공급면적·평형, 면적 유형 수, 좌표)만 허용한다. 생활시설처럼 현재 스냅샷인 값은 `static_assumed` 경고를 붙여 보고서에 표시한다.
4. 경고 검사: 학습 구간에서 |corr(피처, y12)| > 0.5이면 "누출 의심"으로 보고서에 표시한다(거부하지 않음).

결측: 기본은 NaN 허용(HGB 계열은 그대로 처리). NaN을 못 다루는 레시피는 레시피 안에서 대치한다. 백엔드는 선언된 곳에만 NaN이 있음을 보장한다.

## 4. G. 시계열 입력 (`backend/sequence_inputs.py`)

- 창: 입력 창과 같은 18개월(m−19 ~ m−2). 길이 변경은 이후 계약 변경으로 다룬다(운영 `publish`의 거래 조회 범위와 엮여 있음).
- 채널(월 단위, float32):

| 채널 | 값 |
|---|---|
| `rel_log_ppm` | log(그 달 ㎡당 중앙가) − log_current. 거래 없는 달 NaN |
| `trade_count` | 그 달 거래 건수 |
| `has_trade` | 거래 유무 0/1 (마스크) |
| `policy_rate` | 그 달 기준금리. 기준월 시점에 공표된 값만, 아니면 NaN |
| `district_index_change_1m` | 자치구 지수 전월 대비 로그 변화. 공표 규칙은 `macro_features`와 동일 |

- `build_sequences(trades, anchors, macro_path, keys)`는 `build_inputs`와 같은 거래 필터·창을 쓰고 행 순서를 표 입력과 맞춘다.
- `SequenceBatch(values: (n, 18, C), mask: (n, 18), channels: list[str])`.
- 운영: `refresh.publish`가 매월 시퀀스도 계산해 `model_inputs.sequence jsonb`에 저장한다(항상 계산). 비용은 행당 90개 값 수준.
- `inference`는 산출물 `input_kind == "sequence"`일 때만 시퀀스를 읽어 넘기고, 채널 목록이 산출물과 다르면 예외를 던진다.

## 5. 패널 내보내기 (`backend/model_lab/export_panel.py`) — B·C·F·G의 바탕

```text
python -m model_lab.export_panel --asof 2026-11 --output /audit/panel-2026-11
```

- DB를 한 번 읽어 25개 구 패널을 만든다(기준월 2007-08 ~ asof−5, `train_seoul.read_trades`와 같은 필터, `complex_training_exclusions` 반영).
- 출력:
  - `panel.parquet`: 키, district, month, 18개 피처(두 이름 모두), `representative_area`, `indexed_log_current`, `y3/y6/y12`, 운영 공급자 extra 열
  - `sequences.npz`: `values`, `mask`, `channels`, `row_id`(panel 행 순서)
  - `macro/` 구별 거시 CSV
  - `manifest.json`: asof, git 커밋, 각 파일 sha256, 행 수, 기준 성능(§7-3)
- 정답이 asof 시점까지 포함돼도 학습·평가가 `month+h+2 ≤ 기준` 마스크로 자르므로 패널 하나로 튜닝·홀드아웃·서비스 학습을 모두 처리한다. 입력은 m−2까지의 거래만 쓰므로 asof와 무관하게 같다.
- 의존성: `pyarrow`를 `requirements.txt`에 추가(운영 이미지에서 내보내기 실행).

## 6. 학습 (`backend/model_lab/train_candidate.py`)

```text
python -m model_lab.train_candidate --panel DIR --recipe joint_curve --spec spec.json \
       --cutoff 2025-04 [--extra-features x.csv] --output candidates/x-2025-04.joblib
```

- DB 없이 패널로 학습해 형식 2 산출물을 쓴다. 레시피는 `models.registry.RECIPES[recipe](spec, features).fit(table, y, available, cutoff, sequence=None)`.
- 기존 운영 파일 경로 출력 금지(현행 `train_seoul`과 동일).
- **동등성 확인**: `joint_curve` 레시피 + 현행 spec으로 패널에서 학습한 결과가 같은 DB 상태의 `train_seoul.py` 결과와 예측값 1e-9 이내로 같아야 한다(구현 검수 항목).
- `train_seoul.py`는 그대로 두고, 이후 정리 대상으로 README에 표시한다.

## 7. C. 후보 비교 (`backend/model_lab/compare_models.py`)

### 7-1. 단계

| 단계 | cutoff | 평가 기준월 | 정답 기준 asof | 용도 |
|---|---|---|---|---|
| `tune` | 2023-09 | 2023-09 ~ 2024-02 | 2025-04 | 튜닝·반복 실험. 홀드아웃 기간 정답을 보지 않음 |
| `holdout` | 2025-04 | 2025-04 ~ 2025-09 | 2026-11 | 최종 판정. 현행 공개 수치와 같은 구간 |

- 각 산출물의 cutoff가 단계 cutoff와 같아야 한다.
- `holdout` 실행은 `model_lab/holdout-ledger.csv`에 한 줄씩 남긴다(일시, 후보 sha, 레시피, 결과). PR에 함께 커밋해 반복 확인을 드러낸다.

### 7-2. 계산

```text
python -m model_lab.compare_models --panel DIR --stage holdout \
       --baseline candidates/joint_curve-2025-04.joblib --candidate candidates/x-2025-04.joblib \
       [--extra-features x.csv] --output reports/x-holdout
```

- **같은 표본**: 모든 모델이 유한값을 내고 정답이 성숙(`month+h+2 ≤ asof`)한 행만 비교한다. 가격 유지(0%)는 항상 포함한다.
- 지표: MAE, Bias(예측−실제), RMSE, 방향 정확도(%p 단위, 기존 정의와 동일).
- 집계: 기간별, 자치구별, 기준월별, count12 구간별(3–5, 6–12, 13+).
- 출력: CSV 4종 + `report.json`(단계, 패널 sha, 각 산출물 sha·version, 지표, 판정, 경고).

### 7-3. 합격 기준 (holdout만)

- 3·6·12개월 모두 `MAE_후보 ≤ MAE_기준` 그리고 `|Bias_후보| ≤ |Bias_기준|`.
- 자치구 중 MAE가 1%p 넘게 나빠진 곳은 목록으로 보고한다(판정에는 미반영).
- 기준선 수치는 문서 속 이전 값(7.634 / 10.832 / 15.538)이 아니라 **내보낸 패널로 다시 잰 현행 레시피 결과**를 쓰고 `manifest.json`에 기록한다(라이프사이클 반영 등으로 DB가 바뀌었음).

### 7-4. 공식 도구와의 관계

`evaluate_seoul_holdout.py`는 계속 공개 기준 JSON과 official import의 원천이다. 다음만 고친다.
- 예측을 `inference`의 어댑터로 호출해 형식 2와 시퀀스 모델을 받는다.
- 광진 비교 모델은 후보의 spec이 아니라 현행 JointCurve spec으로 고정한다.

## 8. E. 연동 검수 샘플 (`backend/model_lab/golden_cases.json`, `check_golden.py`)

- `select_golden.py`가 기준월 2026-11에서 2건을 고른다(결정적 규칙).
  - 정상: 광진구에서 count12가 가장 큰 단지·면적군
  - 예측 불가: 같은 기준월 입력 창에 거래가 있으나 count12 < 3인 단지·면적군(`model_inputs` 행 없음)
- 기록: 키, as_of, 입력 행 전체(extra, sequence 포함), 현행 산출물 sha, 원출력(로그수익률 3개), 기대 API 값(기준가격, 기간별 가격·수익률).
- `check_golden.py --artifact PATH [--base-url URL]`
  1. 오프라인: 기록된 입력으로 `inference.forecast`. 산출물 sha가 기록과 같으면 기록값과 rel 1e-10으로 일치해야 한다. 다르면 새 기대값을 출력한다.
  2. 온라인: 그 산출물로 띄운 API의 `/api/predict?as_of=2026-11` 결과가 1번과 rel 1e-10으로 일치해야 한다. 예측 불가 건은 404이고 목록 API에서 `predictable=false`여야 한다.

## 9. D. 승격·롤백 (`backend/model_lab/promote_model.py`)

```text
python -m model_lab.promote_model --service candidates/x-2026-11.joblib \
       --holdout candidates/x-2025-04.joblib --report reports/x-holdout/report.json
python -m model_lab.promote_model --rollback
```

검사(하나라도 실패하면 아무것도 바꾸지 않음):
1. 두 산출물이 형식 2이고 recipe·spec·features·input_kind·sequence가 같다.
2. holdout 산출물 cutoff 2025-04, report의 단계 holdout, report 속 후보 sha = holdout 산출물 sha, 판정 합격.
3. service 산출물 cutoff = 현재 서비스 기준월, scope 25개 구, `requires` = 설치본.
4. extra 피처가 있으면 같은 이름의 운영 공급자(`feature_providers`)가 있고 최신 `model_inputs.extra`에 값이 있다. 없으면 "공급자 먼저 운영 반영"으로 거부.
5. `check_golden` 오프라인 통과(정상 건 유한값).

동작:
- 현재 `joint_model.joblib` → `backend/model_archive/<model_version>.joblib` 복사, 새 파일로 원자적 교체.
- `backend/model_manifest.json` 갱신: current(version, sha, cutoff, promoted_at, report 경로), history 목록.
- `--rollback`: history의 직전 항목을 archive에서 복원하고 manifest를 되돌린다.

승격 후 운영 절차(문서화, 수동):
1. `backend`에 커밋 → api·updater 재빌드 → `check_golden --base-url` 통과 확인
2. `operations/forecast-performance.md` 절차를 새 holdout 산출물로 실행 → 공개 기준 JSON 교체 → `--role official` import
3. main 병합 후 배포. 문제 시 `--rollback` → 커밋 → 재빌드

Dockerfile에 `models/`, `feature_registry.py`, `feature_providers/`, `sequence_inputs.py`, `model_contract.py`, `model_manifest.json`을 추가한다. `model_lab/`은 이미지에 넣어 운영자가 `docker compose run`으로 실행한다.

## 10. B. 재현 키트 (팀 공유 폴더)

| 항목 | 내용 |
|---|---|
| 데이터 | `panel-2026-11/` 전체(§5). 개인정보 없음(공개 실거래 집계) |
| 환경 | `backend/requirements-model.txt`: 운영 requirements + lightgbm, xgboost, catboost, torch(CPU), pyarrow, 정확한 버전 고정. 운영 이미지에는 넣지 않음 |
| 문서 | `모델-개선-인수인계.md`(계약·명령·합격 기준·PR 체크리스트), `모델-개선-프롬프트.md` |
| 재현 확인 | ① `train_candidate` joint_curve 2025-04 → ② `compare_models --stage holdout`에서 기준 MAE가 manifest 값과 1e-3%p 이내 → ③ 로컬 DB 복원 + `joint_model.joblib` 교체 후 `check_golden --base-url` 통과 |
| PR에 담을 것 | 레시피 코드(`backend/models/`), spec.json, holdout·service 산출물 2개, report.json, ledger 행, (필요 시) 피처 요청서 |

Python 3.14용 torch CPU 휠 존재 여부는 구현 시 먼저 확인한다. 없으면 `requirements-model.txt`만 3.13 가상환경 기준으로 안내하고, 시퀀스 모델 승격 시 이미지 Python 버전을 따로 결정한다.

## 11. 구현 순서와 테스트

| 순서 | 작업 | 테스트 |
|---|---|---|
| 1 | `model_contract`, `models/registry`, `inference` 어댑터·형식 2 로드·`model_version` 노출 | 형식 1 로드 회귀, 형식 2 requires 불일치 거부, 비유한값 예외 |
| 2 | `feature_registry`(18개 + 별칭), `check_extra` | 별칭 양방향, 금지 목록, release 누출 거부, static 경고 |
| 3 | `sequence_inputs`, `model_inputs.extra/sequence` 열, `refresh.publish` 저장 | 작은 합성 거래로 채널 값·마스크·공표 규칙, 행 순서 일치 |
| 4 | `export_panel` | 합성 DB 패널이 `audit_panel` 결과와 같음 |
| 5 | `train_candidate` | joint_curve 패널 학습 = `train_seoul` 예측 일치(합성) |
| 6 | `compare_models` | 같은 표본 규칙, 단계 cutoff 검사, 합격 판정, ledger 기록 |
| 7 | `evaluate_seoul_holdout` 어댑터화 | 기존 결과 재현(형식 1) |
| 8 | `select_golden`, `check_golden` | 오프라인 일치, 404 건 |
| 9 | `promote_model` + rollback, Dockerfile | 각 거부 조건, 원자적 교체, 롤백 복원 |
| 10 | 운영자 실행: 패널 내보내기 → 기준 성능 측정 → 골든 기록 → 공유 폴더 키트 | 재현 확인 3단계 |

## 12. 범위 밖

- 실제 모델 실험과 선택
- DB 열 이름 변경(`gwangjin_*` → `district_*`): 첫 신규 모델 승격 PR에서
- 자동 재학습, 자동 승격
- 신규 외부 데이터 수집(피처 요청서 접수 후 별도 설계)
