# A안 레시피 일반화 및 W5·중기 결합 학습 분리 — 구현 계획서 (`plan-a-recipe.md`)

> 작성 2026-12-17 · 브랜치 `model-a` (`jipfit-wt-model`, 기준 커밋 `b07ed4f`) · 담당: Antigravity
> 기준 기획: `jipfit-team-share/모델-개선-인수인계-기획안(final).md` §5-3, §7-2, §7-3, §7-8, §7-14
> 승인 계약: `development/plans/contract-mid-horizons.md` (`4b08082`, 사람 확인 ① 승인 반영 완료)

---

## 0. 승인된 계약(`contract-mid-horizons.md`) 반영 확정 사항 (B2 시작 시점 동기화)

B1 초안에서 열려 있던 선택지와 인터페이스를 승인된 계약에 맞춰 아래와 같이 확정한다.

1. **직접 12개월 정답 열 전달 규약 (계약 §2)**
   - 레시피는 입력 행의 `count12`를 읽지 않는다. 대신 `train_candidate.build_artifact`가 중기 대상 행(`mid_rows`, `count12 >= mid_min_count12`)이 아닌 행의 중기 직접 정답 열을 `NaN`으로 지운 뒤(`labels[~mid_rows, 직접 열] = np.nan`) `model.fit`에 넘긴다.
   - **`y`·`available` 열 순서 확정**:
     - `MidDirectRecipe.fit_target_horizons` 속성으로 학습 입력 열 구성을 선언한다.
     - 기본(`mid_horizons == [24]`, `mid_method == "hgb"`): `(3, 6, 12, 24)` **4열** — 앞 3열 `(0, 1, 2)`는 단기 대상 행(`short_rows`) 기준 `(y3, y6, y12)`(단기 곡선용), 4번째 열 `(3)`은 중기 대상 행(`mid_rows`) 기준 `y24`(직접 24개월 HGB용).
     - `12 in mid_horizons` 또는 `mid_method == "drift"`일 때: `(3, 6, 12, 24, 12)` **5열** — **5번째 열(`y[:, 4]`, `available[:, 4]`)을 중기 대상 행(`mid_rows`)만 남기고 나머지는 `NaN`으로 지운 `y12`**로 전달한다. 단기 곡선은 `y[:, :3]`(희소 행 포함 가능)으로 학습하고, 직접 12개월 HGB 및 `drift`(성숙 `y12` 평균)는 `y[:, 4]`(중기 대상 행 전용)로 학습하므로 `min_count12 = 1` 결합 학습에서도 두 12개월 타깃이 절대 섞이지 않는다.
     - *단위 테스트 직접 호출 호환*: `build_artifact`를 거치지 않고 `MidDirectRecipe.fit`에 4열 `(3, 6, 12, 24)`만 넘긴 경우(`y.shape[1] == 4`)에는 `y[:, 2]` / `available[:, 2]`를 12개월 열로 사용한다.
     - 산출물과 모델의 `horizons`는 항상 `(3, 6, 12, 24)`(`MID24_HORIZONS`) 그대로다.
2. **spec 검증 단일화 및 기본 spec 파일 보존 (계약 §1-1, §1-2)**
   - `MidDirectRecipe.__init__`와 `JointCurveRecipe.__init__` 모두 `model_contract.check_spec(recipe_name, self.spec)`을 호출하며, 기존 `mid_direct.py:42-45`의 `min_count12 != 3` 거부 코드는 제거한다.
   - `MidDirectRecipe`가 내부 `JointCurveRecipe`에 넘기는 `short_spec`에서는 `mid_direct` 전용 키 `("mid_method", "mid_horizons", "mid12_source")`를 모두 제외한다.
   - `models/mid_direct.spec.json`과 `models/joint_curve.spec.json`은 수정하지 않는다(`B24_drift` 및 `CURRENT_MID24_BASELINE_SPEC` 호환 보호).
3. **희소 행 중기 비움 계층 (계약 §3-1, §3-2)**
   - `model.predict(...)`는 모든 입력 행에 유한값을 그대로 반환한다.
   - 희소 행(`count12 < mid_min_count12`)의 중기 기간(`12·24`)을 `NaN`으로 덮는 마스킹은 `inference.predict_panel`·`forecast_many`·`predict_growth`에서 `model_contract.served_mask`로 일괄 처리한다(Claude 담당).
4. **12개월 선택 규칙과 두 12개월 예측 조회 메서드 확정 (계약 §4, §6-1)**
   - spec 키 `mid12_source`(`"curve"` 기본 | `"direct"`) → 모델 속성 `model.horizon_sources` 및 산출물 최상위 `artifact["horizon_sources"]`에 기록:
     - `joint_curve`: `{"3": "curve", "6": "curve", "12": "curve"}`
     - `mid_direct` (`[24]`): `{"3": "curve", "6": "curve", "12": "curve", "24": "direct" | "drift"}`
     - `mid_direct` (`[12, 24]`): `{"3": "curve", "6": "curve", "12": mid12_source, "24": "direct"}`
   - **메서드 이름 확정**: `MidDirectRecipe.predict_sources(self, table) -> dict[str, np.ndarray]`
     - `"curve"`: `self.short_.predict(table, list(SHORT_HORIZONS))` → shape `(n, 3)` (`3, 6, 12`개월)
     - `"direct"`: 직접 예측 배열 → shape `(n, len(self.mid_horizons))` (`self.mid_horizons` 순서, 예: `[12, 24]`면 `(n, 2)`)
5. **학습 작업 수 기록 (계약 §1-3)**
   - `training.tasks["12"]`는 지금처럼 단기 곡선의 12개월 정답 행 수를 유지한다.
   - `mid_direct`는 `self.direct_tasks_`(`{"24": n24}` 또는 `{"12": n12, "24": n24}`, `drift`일 때는 `{}`)를 따로 기록하고, `train_candidate.build_artifact`가 산출물의 `artifact["training"]["direct_tasks"]`에 저장한다.
6. **`compare_models`의 `mid12_verdict`·가상 모델·`sparse_verdict`·`summarize` (계약 §6-1, §6-2)**
   - `12 in mid_horizons`인 후보에서만 `predict_sources`로 `candidate_curve12`·`candidate_direct12` 두 가상 모델을 12개월 점수 표(`metrics` 및 CSV의 `horizon == 12` 행)에 추가하고, 보고서 최상위 **`mid12_verdict`**(§6-2 고정 키: `passed`, `served`, `rules`, `combined`, `folds`)를 기록한다(`12`가 없는 후보에는 키 생략).
   - `sparse_rows`와 `sparse_verdict`는 `horizon_group(h) == "short"`인 단기 묶음(`3, 6`개월)만 집계·판정한다.
   - `summarize`는 `mid12_verdict`가 있을 때 `12개월 직접 vs 곡선: 합격/불합격 (선정 합산 MAE 직접 x.xx / 곡선 y.yy)` 한 줄을 함께 출력한다.

---

## 1. 현행 코드 정밀 점검 (`b07ed4f` 기준)

### 1-1. 24개월 단일 중기로 고정된 지점 (`파일:줄` 전수 목록)

#### A. 레시피 (`backend/models/mid_direct.py`, `backend/models/mid_direct.spec.json`)
| 파일:줄 | 현재 코드·동작 | 계약 반영 구현 방향 |
|---|---|---|
| `backend/models/mid_direct.py:21` | `from model_contract import MID24_HORIZONS, SHORT_HORIZONS` | `check_spec` 함께 import, 산출물 `horizons`는 `MID24_HORIZONS` `(3, 6, 12, 24)` 유지 |
| `backend/models/mid_direct.py:25` | `MID_HORIZON = 24` | `DEFAULT_MID_HORIZONS = (24,)` 및 인스턴스 `self.mid_horizons`(`(24,)` 또는 `(12, 24)`)로 일반화 |
| `backend/models/mid_direct.py:31` | `horizons = MID24_HORIZONS` | 클래스·인스턴스 모두 `MID24_HORIZONS` 유지, 학습 타깃 열 선언용 `fit_target_horizons` 추가 |
| `backend/models/mid_direct.py:42-45` | `eligibility.min_count12 != 3`이면 `ValueError` | 제거하고 `check_spec("mid_direct", self.spec)` 호출로 대체 |
| `backend/models/mid_direct.py:46` | `{k: v for k, v in self.spec.items() if k != "mid_method"}` | `("mid_method", "mid_horizons", "mid12_source")` 3개 키 모두 제외 후 `JointCurveRecipe`에 전달 |
| `backend/models/mid_direct.py:48-49` | `self.mid_ = None`, `self.mid_rate_ = None` | `self.mid_models_ = {}` (`{h: head}`) + 하위 호환 `self.mid_ = self.mid_models_.get(24)` + `self.direct_tasks_ = {}` |
| `backend/models/mid_direct.py:59-60` | `if y.shape[1] != len(MID24_HORIZONS) ...` | `len(self.fit_target_horizons)`(4열 또는 5열, 직접 호출 4열 호환) 검증 |
| `backend/models/mid_direct.py:61-62` | `short = len(SHORT_HORIZONS)` (`3`), `y[:, :short]` | 단기 곡선은 기존과 동일하게 `y[:, :3]`, `available[:, :3]`으로 학습 |
| `backend/models/mid_direct.py:64` | `mask = available_mask(table, y[:, short:], available[:, short:], cutoff)[:, 0]` | `self.mid_horizons`의 각 `h`에 대응하는 직접 정답 열(`24` → col 3, `12` → 5열일 때 col 4 / 4열일 때 col 2)에 대해 `available_mask` 개별 계산 |
| `backend/models/mid_direct.py:66` | `self.training_tasks_ = {**self.short_.training_tasks_, str(MID_HORIZON): int(mask.sum())}` | `self.training_tasks_`는 기존처럼 곡선 `3·6·12` + `"24"`를 유지해 `"12"` 키 충돌을 막고, 직접 HGB 학습 행 수는 `self.direct_tasks_`(`{"12": ..., "24": ...}`)에 분리 기록 |
| `backend/models/mid_direct.py:67-71` | `drift` 분기: `known12 = available_mask(table, y[:, 2:3], ...)` | 5열 입력 시 중기 대상 행만 남긴 `y[:, 4:5]`(`available[:, 4:5]`)로 평균을 구해 `min_count12=1`에서도 `drift` 값이 불변 |
| `backend/models/mid_direct.py:72-82` | `mask.sum() < MIN_MID_ROWS` 및 단일 `self.mid_` 학습 | `for h in self.mid_horizons:` 루프로 기간별 최소 200행 검사(`f"Insufficient {h}-month training rows"`), 시간 감쇠·월별 균등 총가중, `make_head(self.spec).fit(...)` 수행 |
| `backend/models/mid_direct.py:86-104` | `predict`: `3·6·12`는 무조건 곡선, `24`만 직접 | `self.horizon_sources`에 따라 `12`개월 소스를 `"curve"` 또는 `"direct"`로 선택해 반환하고, `predict_sources(table)`로 양쪽 값을 모두 제공 |
| `backend/models/mid_direct.spec.json:1` | `{"id": "mid_direct", ..., "mid_method": "hgb"}` | 계약 §1-1에 따라 **수정하지 않음** |

#### B. 비교·판정·요약·학습·컨포멀 도구
| 파일:줄 | 현재 코드·동작 | 계약 반영 구현 방향 |
|---|---|---|
| `backend/models/joint_curve.py:12-19` | 엔진 이름만 검사, `horizon_sources` 없음 | `check_spec("joint_curve", self.spec)` 호출 및 `horizon_sources` 속성(`{"3": "curve", "6": "curve", "12": "curve"}`) 추가 |
| `backend/model_lab/train_candidate.py:62-98` | 단일 `min_count12` 마스크, 4열 `labels`, `horizon_sources`·`direct_tasks` 없음 | 단기/중기 대상 행 마스크 분리, 중기 직접 열(및 5번째 직접 12열)에서 `~mid_rows`를 `NaN` 처리, `artifact["horizon_sources"]` 및 `training["direct_tasks"]` 기록 |
| `backend/model_lab/compare_models.py:95-162` | `score_rows`: `baseline`·`candidate`·`flat`·`drift`만 채점 | `12 in mid_horizons` 후보일 때 12개월 성숙·채점 행(`scored`)에 `candidate_curve12`·`candidate_direct12` 두 가상 모델 행을 12개월에만 추가(`price_table`·`decomposition`·24개월 `answered` 마스크에 영향 없음) |
| `backend/model_lab/compare_models.py:175-233` | `sparse_rows`는 `HORIZONS`(`3,6,12`) 고정, `sparse_verdict`는 `int(h) <= 12` 고정 | `horizon_group(h) == "short"`(단기 묶음 `3, 6`개월)만 집계·판정 |
| `backend/model_lab/compare_models.py:357-450, 684-697` | `judge`에 12m 직접 vs 곡선 판정 없음 | `judge_mid12`(§6-2 `mid12_verdict` 스키마) 함수로 `candidate_direct12` vs `candidate_curve12`를 2-3 규칙(선정 합산 MAE, 선정 회차별 `|Bias|` 평균, 선정 회차별 악화 `<= 0.5%p`, F2025 악화 `<= 0.5%p`)으로 판정해 `12 in mid_horizons`일 때만 `report["mid12_verdict"]`에 기록 |
| `backend/model_lab/summarize.py:76-124` | `mid12_verdict` 출력 없음 | `report.get("mid12_verdict")`가 있으면 `12개월 직접 vs 곡선: 합격/불합격 (선정 합산 MAE 직접 x.xx / 곡선 y.yy)` 출력 |
| `backend/model_lab/conformal.py:61-74, 158-179, 214, 392` | `ConformalModel`에 `horizon_sources` 없음, `answered`가 전 기간 유한값 `.all(axis=1)` 가정 | `ConformalModel.horizon_sources` 및 래퍼 `artifact["horizon_sources"]` 위임, 잔차·점검 대상 행에서 기간별 유한값(`np.isfinite(prediction).any(axis=1)`) 안전 처리 |

---

### 1-2. `eligibility.min_count12 = 1` 거부 지점과 해제 경로
- **기존 거부 지점**: `backend/models/mid_direct.py:42-45` (`int(eligibility.get("min_count12", 3)) != 3` → `ValueError`) 및 `backend/test_mid_direct.py:96-98`.
- **해제 방식**: `MidDirectRecipe.__init__`에서 해당 검사를 제거하고 `model_contract.check_spec("mid_direct", self.spec)`으로 대체한다(`min_count12 in {1, 3}`, `mid_min_count12 == 3` 허용).
- **하류 정합**: `train_candidate.build_artifact`는 중기 비대상 행의 직접 타깃을 `NaN`으로 마스킹하고, `inference.predict_panel`은 `served_mask`로 희소 행 중기 예측을 `NaN` 처리하며, `compare_models.sparse_verdict`는 단기 묶음(`3·6`개월)만 판정한다.

### 1-3. 12개월 직접 vs 곡선 비교(`mid12_verdict`) 삽입 구조
- `compare_models.compare()`에서 후보의 `spec.get("mid_horizons")`에 `12`가 포함되어 있으면(`callable(getattr(cand_model, "predict_sources", None))`), 각 회차 시험 행(`eligible=True`)에 대해 `sources = cand_model.predict_sources(test)`를 호출해 곡선 12개월(`sources["curve"][:, 2]`)과 직접 12개월(`sources["direct"][:, mid_horizons.index(12)]`)을 얻는다.
- `score_rows`가 기존 `{"baseline", "candidate"}`(+ `flat`, `drift`)로 12개월 `scored` 마스크를 확정한 뒤, 정확히 동일한 `scored` 행에 대해 `candidate_curve12`와 `candidate_direct12`의 12개월 오차 행을 추가한다.
- 이로써:
  1. `24`개월의 `answered` 교집합 마스크(`compare_models.py:125`)가 전혀 영향을 받지 않고,
  2. `metrics`(`summary.csv`) 및 세부 CSV의 `horizon == 12` 행에만 두 가상 모델이 나타나며(`price_table`은 `baseline`/`candidate`만 필터링하므로 불변),
  3. `mid12_verdict`가 동일 회차(12개월 성숙 회차 F2018~F2025 중 선정 회차 및 F2025)·동일 행·동일 정답에서 계약 §6-2 JSON 구조 그대로 산출된다.
  - *회차 범위 주의 (계약 §6-1 161줄)*: 8회차(`ALL_FOLDS`) 실행 시 F2018~F2020 역시 `y12` 정답이 모두 성숙해 `summary`에 들어오나, 계약 §6-1 161줄("같은 8회차 중 12개월 정답이 있는 회차(F2021~F2025, 지금 2-3과 같은 회차)" vs `selection_names(summary, folds)` 전체 선정 회차)의 해석을 확인하자: `compare_models.judge()`의 기존 `short_h`(3·6·12개월) 판정(`377-397줄`)은 `folds`로 넘어온 모든 선정 회차(`names = selection_names(summary, folds)`, 8회차 실행 시 F2018~F2024 합산 `COMBINED` 및 각 회차)와 `REGRESSION`(F2025)에 대해 `summary.loc[(COMBINED, 12, ...)]`와 `fold_bias_mean(summary, ..., 12, names)`를 그대로 쓴다! `mid12_verdict`도 `judge()`의 12개월 `short_h` 판정과 **완전히 같은 `summary`(`COMBINED` + `names` + `REGRESSION` 회차 집합)** 위에서 계산하여 일반 `verdict`의 12개월 규칙과 100% 일관되게 맞춘다.

---

## 2. 비트 단위 일치(Bit-Identity) 보장 요약 (계약 §8)

1. **(a) 기본 `mid_horizons=[24]` == 현행 W7**: `mid_direct.spec.json` 무수정, `[24]`일 때 4열 `(y3, y6, y12, y24)` 입력·`short_spec`·`mask_24`·가중치·`make_head(seed=42)` 호출 순서가 현행과 완전히 동일하다.
2. **(b) A안(`mid_horizons=[12, 24]`, `mid12_source="curve"` 기본)의 3·6·12m == `W2_hl48`, 24m == `M1_24`**:
   - 단기 곡선 `self.short_`는 `y[:, :3]`에서 `JointCurve.fit` 자체 `available_mask`로 `y24` 전용 과거 행을 걸러내므로 `joint_curve` 단독 학습과 행·순서·가중치가 일치하고, `mid12_source="curve"`일 때 `predict`의 `3·6·12`열은 `self.short_.predict(table, [3, 6, 12])` 그대로다(`mid12_source="direct"`일 때도 `3·6`열은 전체 3열 기저 행렬 곱 후 `0, 1`열 슬라이싱이므로 `W2_hl48`의 `3·6`열과 비트 일치).
   - 각 직접 HGB는 `make_head(self.spec)`이 독립 `random_state=seed` 인스턴스를 생성하므로 12개월 직접 HGB 학습 여부가 24개월 직접 HGB에 전혀 영향을 주지 않는다.
3. **(c) 결합 후보(`min_count12=1, mid_min_count12=3`)**:
   - 단기 곡선은 `y[:, :3]`에 희소 행 정답이 그대로 유지되어 `W5_hl48_sparse`와 비트 일치한다.
   - 직접 12개월(`y[:, 4]`)과 직접 24개월(`y[:, 3]`)은 `build_artifact`에서 `~mid_rows`가 `NaN`으로 지워져 `available_mask` 단계에서 희소 행이 완전히 빠지므로, 남은 행 집합·순서·월별 밀도 가중치가 `A_12_24`(`min_count12=3`)와 100% 일치한다.

---

## 3. 파일별 수정 범위 점검 (계약 §7-2 준수)

- **수정 파일**: `backend/models/mid_direct.py`, `backend/models/joint_curve.py`, `backend/model_lab/train_candidate.py`, `backend/model_lab/compare_models.py`, `backend/model_lab/conformal.py`, `backend/model_lab/summarize.py`, 테스트(`test_mid_direct.py`, `test_compare_models.py`, `test_train_candidate.py`, `test_conformal.py`, `test_experiment.py`, `test_w7_tools.py`, `test_a_recipe.py`).
- **수정 금지 확인**: `backend/models/*.spec.json`, 계약 §7-1의 Claude 소유 파일(`model_contract.py`, `inference.py`, `explain.py`, `promote_model.py` 등).
