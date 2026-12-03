# W7 중기(24개월) 예측 — 백엔드 설계명세

작성 2026-12-03 · 대상 브랜치 `backend`(`55a8008` 기준) · 상태: **설계. W7은 12-03에 채택됨(인수인계 기획안 6단계). 구현 대기.**

- 모델 쪽 기획: 팀 공유 폴더 `NEW-W7-중기예측-기획안.md`
- 배경 결정: `plan-model-improvement.md` §9 5번(장기 보류), `plan-model-support.md` 묶음 D(7기간 레시피 삭제)
- 7기간 설계의 근거 문서는 `plan-long-horizon.md`다. 이 명세는 그중 24개월만 다시 연다.

---

## 0. 목표와 원칙

- 산출물 하나가 **3·6·12·24개월**을 낸다. 3·6·12개월은 같은 spec의 `joint_curve`와 **비트 단위로 같아야 한다.** 24개월은 별도 직접 예측이다.
- 36·48·60개월은 열지 않는다. 계약 상수 `MID_HORIZONS`·`LONG_HORIZONS`·`ALL_HORIZONS`는 그대로 둔다(패널·DB가 전제).
- 판정(`compare_models.judge`)과 컨포멀(`conformal.py`)의 계산 로직은 바꾸지 않는다. 기간 목록을 산출물에서 읽으므로 그대로 동작해야 하고, 테스트로 확인만 한다. 바꾸는 것은 비교 기준을 고르는 인자뿐이다(B3).
- 시간 규칙은 같다. 학습은 `m + h + 2 ≤ cutoff`, 평가는 `m + h + 2 ≤ asof`다. 24개월 정답 `y24`는 패널에 이미 있다(6개월 지수정렬 창, `features.horizon_target_ppm`).

## 1. 확인한 현재 상태 (12-03)

| 위치 | 현재 | W7에 미치는 영향 |
|---|---|---|
| `model_contract.ALLOWED_HORIZON_SETS` | `(SHORT_HORIZONS, ALL_HORIZONS)` | `(3,6,12,24)` 산출물을 `artifact_horizons`가 거부 → **B1** |
| `models/registry.RECIPES` | `joint_curve`, `lstm` | 24개월 레시피 없음 → **B2** |
| `joint_model.JointCurve` | 기저 `basis(HORIZONS)` 고정, 곡률 `(h/12)(h−6)/6` | 12개월 넘으면 발산. 재사용은 단기 부분만 |
| `model_lab/train_candidate.build_artifact` | 기간을 `artifact_horizons(model)`에서 읽음. `keep = eligible & mature.any & ~rejected`, 성숙 전 정답은 NaN | 그대로 쓴다. 4열 `y`가 레시피로 들어간다 |
| `model_lab/experiment.run` | 기준 = `candidates/joint_curve`(없으면 기본 spec으로 학습). `--folds all` = 5회차 | 기간이 다르면 `compare`가 거부. 승격은 8회차 보고서 필요 → **B3** |
| `model_lab/compare_models` | `drift_monthly_rate`, 연환산 판정, `folds_for_horizons` | 변경 없음 |
| `model_lab/conformal.lab_setup` | `SHORT_FOLDS[0]`(F2021)로 기간을 읽고 `folds_for_horizons`로 8회차 | 변경 없음(F2021 산출물이 8회차 폴더에 있음). 테스트만 → **B5** |
| `model_lab/conformal.run` | 비교 기준이 `candidates/joint_curve`(`experiment.BASELINE`)로 고정(336행 부근). `--baseline` 인자 없음 | 4기간 후보를 감싸면 `compare`가 "Baseline horizons differ"로 거부 → **B3-5** (12-03 프롬프트 작성 중 발견, 추가) |
| `lab_fixtures.fold_frame` | 기준월 2019-01~2026-06, 정답 `y3`·`y6`·`y12`만 | F2018~F2020 회차 행이 없고 `y24`가 없음 → 4기간 테스트용 fixture를 따로 둔다 → **B2** |
| `model_lab/promote_model.check_artifacts` | `required_folds = folds_for_horizons(...)` | 8회차 폴더·보고서 필요. 변경 없음 |
| `explain.model_correction` | `isinstance(model, JointCurve)`일 때만 `bias_` 반영 | 감싼 모델의 단기 보정값을 놓침 → **B4** |
| `inference.py` | `artifact_horizons`, `horizon_group`, `_cagr`, 분위수 | 변경 없음 예상. 테스트만 → **B5** |
| `forecast_tracking.py` | 스냅샷 `forecast_snapshot_horizons`, 결과 채점 `ALL_HORIZONS` | 변경 없음 예상. 테스트만 → **B5** |
| DB `long_horizon.sql` | 기간 CHECK에 24 포함 | 변경 없음 |
| 프론트 | `months >= 24`면 "연평균 ○%" 표시 | 문구 요청만 → **B7** |

## 2. 작업 묶음

### B1. 기간 세트 추가 (`model_contract.py`, 0.5시간)

```python
MID24_HORIZONS = (3, 6, 12, 24)
ALLOWED_HORIZON_SETS = (SHORT_HORIZONS, MID24_HORIZONS, ALL_HORIZONS)
```

- `horizon_group`은 그대로다(24는 `mid`).
- **테스트**(`test_horizon_contract.py`에 추가)
  - `artifact_horizons({"format": 2, "horizons": [3, 6, 12, 24], ...})` → `(3, 6, 12, 24)`
  - `(3, 6, 12, 24, 36)`과 `(24,)`는 여전히 `ValueError`
  - 형식 1 산출물은 여전히 `(3, 6, 12)`(기존 `test_shipped_format1_model_stays_3_horizons` 유지)

### B2. 레시피 `mid_direct` (`models/mid_direct.py`, `models/mid_direct.spec.json`, `models/registry.py`, 3시간)

**클래스 계약**(`registry.py` 머리말의 레시피 계약을 따른다)

```python
class MidDirectRecipe:
    input_kind = "tabular"
    horizons = MID24_HORIZONS
    quantiles = None
    default_features = JointCurveRecipe.default_features
    # packages: JointCurveRecipe와 같게(engine이 lightgbm 등이면 그 패키지 추가)

    def __init__(self, spec, features): ...
    def fit(self, table, y, available, cutoff, sequence=None): ...
    def predict(self, table, months=MID24_HORIZONS, sequence=None): ...
```

**spec**(`mid_direct.spec.json` 기본값)

```json
{"id": "mid_direct", "gap": 4.0, "curvature_penalty": 0.25, "half_life": 0, "mid_method": "hgb"}
```

- `mid_method`는 `"hgb"`(후보) 또는 `"drift"`(기준)다. 다른 값은 `ValueError`.
- 나머지 키(`gap`, `curvature_penalty`, `half_life`, `iterations`, `leaves`, `seed`, `engine`, `year_weight`, `recent_short_calibration`, `eligibility`)는 단기 `JointCurveRecipe`에 **그대로** 넘긴다. `mid_method`만 빼고 넘긴다.
- 24개월 HGB도 `joint_model.make_head(spec)`로 만든다. 그래서 `engine`·`iterations`·`leaves`·`seed`가 단기와 같다.

**fit**

1. `self.short_ = JointCurveRecipe(short_spec, features).fit(table, y[:, :3], available[:, :3], cutoff)`
   - `build_artifact`의 `keep`에는 "단기 정답은 모두 NaN이고 `y24`만 있는 행"이 더해질 수 있다. 하지만 `JointCurve.fit`이 자기 마스크로 그런 행을 다시 거르므로 학습 행·순서는 `joint_curve` 단독과 같다. 이것을 테스트로 고정한다.
2. 24개월 마스크: `mask24 = joint_model.available_mask(table, y[:, 3:4], available[:, 3:4], cutoff)[:, 0]`
   - (구현 12-03) `eligibility.min_count12 != 3`인 spec은 생성자에서 거부한다. 아래 predict의 "희소" 문단 참조.
3. `mid_method == "hgb"`
   - 정답 `y[mask24, 3]`
   - 가중치 = 기준월별 동일 가중 `1 / (그 기준월 행 수)` × 시간 감쇠 `2 ** (−(cutoff − available) / half_life)`(`half_life`가 0이면 감쇠 없음). `JointCurve.fit`과 같은 식이며, 평균 1로 정규화한다.
   - 행이 200 미만이면 `ValueError("Insufficient 24-month training rows")`.
   - `self.mid_ = make_head(spec).fit(table.loc[mask24, features], target, sample_weight=w)`
4. `mid_method == "drift"`
   - `self.mid_rate_ = mean(y12) / 12`다. 대상은 `available[:, 2] ≤ cutoff`이고 `month < cutoff`이며 `y[:, 2]`가 유한한 행이다.
   - 행이 없으면 0.0이다.
   - `compare_models.drift_monthly_rate`와 같은 정의다. 다만 `build_artifact`가 `reject_row` 결측 행을 뺀 뒤의 행이므로, 비교표의 `drift`와 소수점 아래에서 다를 수 있다(문서화만 한다).
5. 기록: `self.training_tasks_ = {**self.short_.training_tasks_, "24": int(mask24.sum())}`, `self.cutoff_`.

**predict**

- `months`는 `(3, 6, 12, 24)`의 부분열만 받는다. 그 밖의 값(예: 36)은 `ValueError`.
- 단기 열은 `self.short_.predict(table, short_months)`로 낸다.
- 24 열은 다음과 같다.
  - `hgb`: `self.mid_.predict(table[features])`
  - `drift`: `self.mid_rate_ * 24`(행마다 같은 값)
- 요청 순서대로 `(n, len(months))`를 돌려준다.
- (구현 12-03, 변경) 희소 행의 24 열을 NaN으로 두는 안은 버렸다. `inference.checked_growth`가 모든 기간의 유한값을 요구하므로 NaN 열은 서비스에서 오류가 된다. 대신 **`eligibility.min_count12 != 3`인 spec을 생성자에서 `ValueError`로 거부**한다. W5와 W7은 같은 후보로 묶지 않으며, W5 채택 뒤 묶어야 하면 이 문단을 다시 설계한다.
- (구현 12-03) 부분 요청도 항상 단기 3열 전체를 계산한 뒤 고른다. 일부 기간만 계산하면 기저 행렬 곱의 부동소수점 차이로 전체 요청과 값이 달라졌다.

**속성 위임**(설명 기능·감사용)

- `self.short_model` → `self.short_`(B4가 쓴다)
- `bias_`는 두지 않는다. 설명 쪽에서 `short_model`로 찾는다.

**테스트용 fixture**(`lab_fixtures.py`에 추가. 기존 `fold_frame`·`fold_panel_directory`·`panel_directory`는 **바꾸지 않는다**. 다른 테스트 7개 파일이 그 값에 기대고 있다)

- `MID_FOLD_ORIGINS = pd.period_range("2012-01", "2026-06", freq="M")`: F2018 회차의 24개월 학습 행(기준월 ≤ 2016-02)이 `JointCurve`의 최소 200행을 넘도록 앞당긴다.
- `mid_fold_frame()`: `fold_frame`과 같은 방식(같은 시드 규칙, 같은 희소 행 규칙)이다. 기준월만 `MID_FOLD_ORIGINS`이고, 정답은 `(3, 6, 12, 24)`다. `y24`도 같은 식(`0.05 × h × momentum6 + 잡음`)이고 `anchors + 24 <= ASOF − 2`일 때만 둔다.
  - 구현은 `fold_frame`을 인자(기준월 범위, 기간)로 일반화하고 기존 호출은 기본값으로 같은 결과를 내게 해도 된다. 그 경우 기존 `fold_frame()` 출력이 바뀌지 않았음을 테스트로 확인한다(예: 고정 행 몇 개의 값 비교).
- `mid_fold_panel_directory()`: `fold_panel_directory`처럼 프로세스당 한 번 만들고 `lru_cache`로 재사용한다.
- 실행 시간이 길면(전체 스위트 +3분 초과) 홈 수를 구당 4에서 2로 줄인다. 다만 F2018 24개월 학습 행이 200을 넘어야 한다.

**테스트**(`test_mid_direct.py`, 위 fixture)

1. **단기 불변:** 같은 패널·spec·cutoff로 `build_artifact(..., "joint_curve", spec)`와 `build_artifact(..., "mid_direct", spec)`를 만든다. 시험 행에서 3·6·12 예측이 `np.array_equal`이다. `recent_short_calibration`을 켠 spec과 끈 spec 둘 다 확인한다.
2. **성숙 규칙:** `m + 26 > cutoff`인 행의 `y24`를 큰 값으로 바꿔도 24 예측이 그대로다.
3. **drift:** 24 열이 상수이고 `mean(성숙 y12) / 12 × 24`와 같다.
4. **부분 요청:** `predict(table, (3, 6, 12))`가 3열이고 단기 결과와 같다. `predict(table, (36,))`는 `ValueError`.
5. **유한값:** 정상 행에서 NaN·inf가 없다.
6. **희소:** (구현 12-03) `eligibility={"min_count12": 1}` spec은 `ValueError`, `{"min_count12": 3}`은 허용.
7. `registry.RECIPES` 키가 `{"joint_curve", "lstm", "mid_direct"}`다(`test_horizon_contract.py` 51행 부근의 묶음 D-5 고정 테스트를 갱신).

### B3. 실험·컨포멀 도구 (`model_lab/experiment.py`, `model_lab/conformal.py`, 2시간)

1. **`--baseline NAME`**(기본 `joint_curve`)
   - `joint_curve`이고 폴더가 없으면 지금처럼 기본 spec으로 학습한다.
   - 그 밖의 이름은 `candidates/<NAME>`이 있어야 한다. 없으면 만드는 명령을 메시지에 넣어 `ValueError`를 낸다.
   - 기준 폴더에 필요한 회차가 모두 있는지는 `compare`의 `load_folds`가 확인한다.
2. **`--train-only`:** 학습과 spec·run 기록만 하고 비교하지 않는다. 기준 모델을 만들 때 쓴다. ledger에는 쓰지 않는다.
3. **회차 자동 확장**
   - `--folds all`(기본)일 때 레시피 인스턴스의 기간이 12개월을 넘으면 `folds_for_horizons`(8회차)로 바꾸고 로그로 알린다.
   - 사용자가 회차를 직접 적었는데 8회차가 아니면 경고만 낸다. 승격하려면 8회차 보고서가 필요하기 때문이다.
4. `BASELINE` 상수는 기본값으로 남긴다.
5. **`conformal --baseline NAME`**(기본 `joint_curve`): `run`이 `compare`에 넘기는 기준 폴더를 `candidates/<NAME>`으로 한다.
   - 폴더가 없으면 `ValueError`를 낸다. 컨포멀은 기준을 새로 학습하지 않는다.
   - spec·run 기록(`experiments/specs/<name>.json`, `.run.json`)에 `baseline`을 남긴다. 기본값이면 지금 기록과 같은 모양이 되도록, 키를 넣지 않거나 값만 더한다. 기존 테스트가 기록 내용을 비교하면 그 테스트가 통과하는 쪽을 고른다.
   - `run_final`은 비교를 하지 않으므로 바꾸지 않는다.

- **테스트:** fixture lab(`mid_fold_panel_directory`)에서 다음을 확인한다.
  - `--train-only`로 `B_drift` 생성 → `--baseline B_drift`로 후보 비교 → `report.json`의 `folds`가 8개, 판정에 `long_selection_combined` 키가 있음
  - `--baseline 없는이름`은 오류
  - `conformal --base <후보> --baseline B_drift`가 끝까지 돌고, 보고서가 8회차, `coverage_by_fold.csv`에 24개월 행이 있음
  - `conformal`을 `--baseline` 없이 3기간 후보에 쓰면 지금과 같은 결과(기존 `test_conformal` 통과)

### B4. 설명 기능 (`explain.py`, 1시간)

- `model_correction(model, months)`: 모델에 `short_model`이 있으면 단기 기간은 `short_model`로 재귀 호출하고, 24는 0으로 채운다.
- `explain_baseline`·`explain_panel`이 4기간 산출물에서 `y24`까지 처리하는지 확인한다(현재 `horizons`를 산출물에서 읽음).
- **테스트:** `mid_direct`(단기 `recent_short_calibration` 켬)로 설명을 계산해 4기간 모두 `기준 예측 + 요인 합 + 모델 보정 = 예측`이 `SUM_TOLERANCE` 안에 든다.

### B5. 서비스 경로 점검 테스트 (2시간, 코드 수정은 실패할 때만)

fixture로 만든 `(3,6,12,24)` 형식 2 산출물로 다음을 확인한다.

| 대상 | 확인할 것 |
|---|---|
| `inference.forecast_many`/`servable` | 응답 `forecasts`에 4개 기간, 24개월에 `horizon_group == "mid"`, `cagr_percent`가 있음. 분위수 산출물(컨포멀 래퍼)이면 `low/high`도 있음. (희소 NaN 열은 B2 변경으로 생기지 않음) |
| `forecast_tracking.save_snapshots`/`save_outcomes` | `forecast_snapshot_horizons`에 24행이 저장되고, `m + 26 ≤ 기준월`이 되기 전에는 채점하지 않음 |
| `model_lab.select_golden`/`check_golden` | 새 산출물로 골든을 다시 기록하면 `horizons` 불일치 없이 통과 |
| `model_lab.conformal` | 8회차 래퍼 생성. 구간이 F2021~F2025에 생기고 F2018~F2020에는 사유가 기록됨. 점 예측 불변 확인 통과 |
| `model_lab.promote_model.check_artifacts` | 8회차 폴더와 8회차 보고서로 통과, 5회차 보고서로는 "does not judge every fold" |
| `refresh`(일간 게시) | 운영 모델이 4기간일 때 공개 JSON·API가 깨지지 않음(기존 7기간 테스트가 있으면 그 경로 재사용) |

### B6. 승격 절차 문서 (`operations/model-promotion.md`, 0.5시간)

W7 절을 새로 둔다.

1. 서비스 기준월 패널 재내보내기(W3와 같음. 패널에 `y24`가 이미 있음)
2. 서비스 산출물 학습
   ```powershell
   python -m model_lab.train_candidate --panel <서비스 패널> --recipe mid_direct --spec <선택 후보 spec> --cutoff <서비스 기준월> --output candidates/<후보>-<기준월>.joblib
   ```
3. 컨포멀을 쓰면 판정용 실행은 `model_lab.conformal --base <후보> --baseline B24_drift`이고, 서비스 산출물은 `--final`로 감싼다(`--final`은 비교하지 않으므로 `--baseline`이 필요 없다).
4. `compare_models`는 **8회차, 새 출력 폴더**로 실행한다(`blockers` 포함 보고서). 기준은 `B24_drift`다.
5. `promote_model` → 재빌드 → 골든 재기록(`select_golden --as-of <기준월>`) → 25개 구 `/api/complexes` 확인 → `main` PR
6. 롤백: 기존 절차와 같다. 이전 3기간 산출물로 돌아가면 화면의 2년 표시는 자동으로 사라진다.

### B7. 프론트 요청 (프론트 담당, 반나절 이하)

- `ComplexDetail.jsx`·`PriceCharts.jsx`·`Comparison.jsx`에서 `horizon_group === "mid"`인 기간에 "참고용" 표기를 붙인다.
  - 문구 제안: "2년 전망(참고용) · 연 ○% · 80% 범위 ○~○%"
  - 지금은 `months >= 24`일 때 "연평균 ○%"만 붙는다.
- 차트에서 2년 점이 단기 곡선과 이어져 보이면 점선 등으로 구분할지 결정한다.
- 백엔드는 응답 형식을 바꾸지 않는다. 12-03 기준 프론트 소스에는 장기 모의 응답(옛 `MOCK=long`)이 없으므로, 확인은 B5의 fixture 응답이나 W7 후보를 올린 로컬 API로 한다.

## 3. 순서와 소유 파일

| 순서 | 묶음 | 선행 | 소유 파일 |
|---|---|---|---|
| 1 | B1 | — | `model_contract.py`, `test_horizon_contract.py` |
| 2 | B2 | B1 | `models/mid_direct.py`, `models/mid_direct.spec.json`, `models/registry.py`, `lab_fixtures.py`, `test_mid_direct.py`, `test_horizon_contract.py`(RECIPES 고정 테스트) |
| 3 | B3 | B2 | `model_lab/experiment.py`, `model_lab/conformal.py`, `test_experiment.py`, `test_conformal.py` |
| 4 | B4 | B2 | `explain.py`, `test_explain.py` |
| 5 | B5 | B2 | 테스트 파일(수정이 필요하면 해당 모듈) |
| 6 | B6 | B3·B5 | `operations/model-promotion.md` |
| — | B7 | — | 프론트(별도 담당) |

- B3·B4·B5는 파일이 겹치지 않아 병행할 수 있다.
- `operations/model-promotion.md`는 다른 작업도 고치는 파일이므로 B6을 마지막에 한 번에 한다.

## 4. 완료 기준

1. 전체 백엔드 테스트 실패 0
   ```powershell
   docker compose run --rm --no-deps -v "${PWD}/backend:/app" api python -m unittest discover -s . -p "test_*.py"
   ```
2. 실제 패널(`panel-2026-11`)로 아래가 끝까지 돈다. 학습 시간을 함께 기록한다.
   - `B24_drift --train-only`
   - `M1_24`
3. `M1_24` 보고서의 3·6·12개월 F2021~F2025 MAE가 `reports/W2_hl48`과 같다(단기 불변의 실데이터 확인).
4. 운영 모델(현행 형식 1)은 그대로 적재되고 응답이 바뀌지 않는다. W7 채택·판정 합격 전에는 승격하지 않는다.

## 5. 알려진 한계와 위험

- **회귀 감시 회차가 없다.** F2025에는 24개월 정답이 없다. 최근 국면 성능은 F2023·F2024 회차별 수치로만 본다.
- **이른 회차의 거시 결측:** 2016-03 이전 학습 행은 `housing_csi`가 약 57% 비어 있다(12-03 패널 확인). HGB가 결측을 그대로 다루지만, F2018~F2020의 24개월 모델은 거시 신호가 약하다.
- **학습 시간:** 회차가 5개에서 8개로, 회차당 모델이 HGB 2개에서 3개로 늘어난다. 실험 1회 시간이 `W2_hl48`의 약 2배가 될 것으로 본다(추정, 완료 기준 2에서 실측).
- **단기 구간 판정 회차가 늘어난다:** 8회차 산출물에 컨포멀을 씌우면 단기 구간도 F2021부터 생긴다(단기만인 W6는 F2023부터). W6를 W7 후보와 묶으면 단기 포함률 판정 회차가 늘어난다.
- **예측 성능 화면:** 공식 과거 검증(`evaluate_seoul_holdout`)은 3·6·12개월만 계산한다. 2년은 운영 스냅샷이 성숙한 뒤(`m + 26`) 채점된다. 과거 검증표에 2년을 넣을지는 기획안 10장 결정 사항이다.

## 구현 기록 (12-03, `backend`)

- B1~B6 구현. 테스트: `test_mid_direct.py`(B2), `test_w7_tools.py`(B3·B4·B5), `test_horizon_contract.py` 갱신.
- 설계 대비 변경
  - 희소: NaN 열 대신 `min_count12 != 3` spec 거부(위 B2).
  - **승격 차단 검사(`compare_models`)**: 기존 검사는 기준선 spec이 `CURRENT_JOINT_CURVE_SPEC`이 아니면, 그리고 패널에 기준 성능 기록이 없는 회차(F2018~F2020)가 있으면 차단했다. 그대로면 24개월 후보는 승격할 수 없다. `model_contract.CURRENT_MID24_BASELINE_SPEC`(현행 JointCurve spec + `id: mid_direct`, `mid_method: drift`)을 두고 (3,6,12,24) 비교의 기준선은 이 spec이어야 하게 했다. 재현 기록 요구에서는 `long` 회차를 뺐다(핵심 회차 F2021~F2025의 3·6·12개월 재현으로 기준선이 현행인지 확인). 따라서 `B24_drift`는 `--base core`와 기본 spec으로 만들어야 한다.
  - `validate_api.py`: 응답 기간이 정확히 `[3, 6, 12]`인지 보던 검사를 앞 3개만 보도록 바꿨다(24개월이 뒤에 붙음).
- 자동 테스트로 확인하지 못한 것: `forecast_tracking.save_snapshots`/`save_outcomes`(DB 테스트는 `JIPFIT_TEST_DSN`이 있어야 돌고 로컬에서는 건너뜀. 코드는 기간을 응답에서 읽고 `ALL_HORIZONS`(24 포함)로 채점해 그대로 동작할 것으로 봄), 일간 게시(`refresh`) 공개 JSON, `benchmark_web.py`(개발용, `[3,6,12]` 고정 그대로).
