# 계약: 중기 기간 목록(`mid_horizons`)과 기간별 대상 행(`mid_min_count12`) — 1구간 B1

- 작성: 2026-12-17, 백엔드(Claude 작업 세션), 브랜치 `backend`(기준 `b07ed4f`).
- **상태: 승인됨(2026-12-17, 사람 확인 ①). 9장 선택지 1~6 모두 문서의 결정대로.**
- 근거: `jipfit-team-share/모델-개선-인수인계-기획안(final).md` 5-3, 7-3, 7-8, 7-13, 7-14.
- 범위: A안(12·24개월 직접 예측), W5·중기 결합(기간별 대상 행), 기간 묶음 경계. **이 문서는 약속만 정한다. 코드는 B2부터 고친다.**
- 지금 코드의 기준점(파일:줄은 `b07ed4f`):
  - `backend/models/mid_direct.py:42-45` — `eligibility.min_count12 != 3`이면 거부.
  - `backend/model_contract.py:93-99` — `horizon_group`: ≤12 단기, ≤36 중기.
  - `backend/model_contract.py:148-151` — `validate_artifact`는 `eligibility.min_count12 ∈ {1, 3}`만 본다.
  - `backend/inference.py:122-128` — `checked_growth`가 모든 행·모든 기간의 유한값을 요구.
  - `backend/model_lab/train_candidate.py:65-68` — 학습 행 = `min_count12` 하나로 정한 행 × 아무 기간이나 정답이 있는 행.
  - `backend/model_lab/compare_models.py:210-233` — `sparse_verdict`는 ≤12개월 전부를 본다.

---

## 0. 용어

| 말 | 뜻 |
|---|---|
| 곡선(curve) | `joint_curve`(속도·곡률 HGB 2개)가 내는 3·6·12개월 값 |
| 직접(direct) | `mid_direct`가 기간마다 따로 학습한 HGB 1개의 값 |
| 단기 묶음 / 중기 묶음 | `horizon_group`이 `"short"` / `"mid"`인 기간. 이 계약 뒤로 단기 = 3·6, 중기 = 12·24 |
| 단기 대상 행 | `count12 ≥ min_count12`(1 또는 3)인 행 |
| 중기 대상 행 | `count12 ≥ mid_min_count12`(3)인 행. 패널에서는 `eligible` 열 |
| 판정 기간 규칙 | 정답 성숙·회차·판정 규칙은 **기간 값**으로 나눈다(≤12개월: 2-3 규칙, >12개월: 7-3 규칙). 화면 묶음(`horizon_group`)과는 별개다 |

---

## 1. spec 키

### 1-1. 새 키와 기본값
| 키 | 쓰는 레시피 | 허용값 | 없을 때 |
|---|---|---|---|
| `mid_horizons` | `mid_direct` | `[24]`, `[12, 24]` | `[24]` |
| `mid12_source` | `mid_direct` | `"curve"`, `"direct"` | `"curve"` |
| `eligibility.min_count12` | 모두 | `1`, `3` | `3` (지금과 같음) |
| `eligibility.mid_min_count12` | 모두 | `3` | `3` |
| `mid_method` (기존) | `mid_direct` | `"hgb"`, `"drift"` | `"hgb"` |

- `mid12_source`는 "서비스와 판정의 `candidate` 12개월 값이 어느 쪽인가"다(4장). A안 실험(`A_12_24`)은 기본값 `"curve"`로 돌리고, A안 판정 결과에 따라 **다음 실험 이름**(결합 `A_12_24_sparse`)을 만들 때 실행 전에 정해 넣는다(8장 규칙 2·5와 맞음).
- `mid_min_count12`를 3으로만 여는 이유: 중기 판정은 3건 이상 행에서만 한다(7-14). 다른 값은 판정 근거가 없으므로 받지 않는다. 키를 두는 것은 산출물이 "중기는 3건 이상"을 스스로 말하게 하려는 것이다.
- **기본 spec 파일(`models/mid_direct.spec.json`)에는 새 키를 쓰지 않는다.** 이유: 지금 대기열의 `B24_drift`가 현행 코드로 학습되고, 승격 검사의 기준선 비교(`CURRENT_MID24_BASELINE_SPEC`, `compare_models.py:671-674`)는 spec 사전을 그대로 비교한다. 기본 파일에 키가 늘면 `B24_drift`가 "기준선 spec 아님"으로 막힌다.

### 1-2. 검증 규칙 (한 곳: `model_contract.check_spec(recipe, spec)`, Claude 작성)
레시피 생성자(`MidDirectRecipe.__init__`, `JointCurveRecipe.__init__`)와 `validate_artifact`가 이 함수를 부른다. 오류는 모두 `ValueError`, 메시지는 아래 문구로 고정한다(테스트가 문구 앞부분을 본다).

| 조건 | 메시지 |
|---|---|
| `mid_horizons`가 리스트가 아니거나 `[24]`·`[12, 24]`가 아님(순서 다름, 중복, 3·6·36 포함, bool·문자열 포함) | `mid_horizons must be [24] or [12, 24], got {value!r}` |
| `joint_curve` 등 `mid_direct`가 아닌 레시피에 `mid_horizons`·`mid12_source`·`mid_method` | `{key} is a mid_direct setting; recipe {recipe} does not take it` |
| `mid_method="drift"`인데 `mid_horizons != [24]` | `mid_method drift is the 24-month baseline only; use mid_horizons [24]` |
| `mid12_source` 값이 허용값 밖 | `mid12_source must be "curve" or "direct", got {value!r}` |
| `mid12_source="direct"`인데 12가 `mid_horizons`에 없음 | `mid12_source "direct" needs 12 in mid_horizons` |
| `eligibility`가 dict가 아님, 모르는 키 | `eligibility takes min_count12 and mid_min_count12 only, got {value!r}` |
| `min_count12 ∉ {1, 3}` (bool 거부) | `eligibility.min_count12 must be 1 or 3, got {value!r}` |
| `mid_min_count12 != 3` (bool 거부) | `eligibility.mid_min_count12 must be 3, got {value!r}` |

- `mid_direct.py:42-45`의 거부 조건("min_count12 3 고정")은 **없어진다**. 대신 `mid_min_count12 = 3` 고정이 같은 일을 한다.
- `validate_artifact`(`model_contract.py:148-151`)는 `eligibility`를 같은 표로 본다(지금은 `min_count12`만 봄).

### 1-3. spec 해시·장부 기록
- 새 별도 해시는 만들지 않는다. spec은 지금처럼 **적은 그대로** `experiments/specs/<이름>.json`, 산출물의 `artifact["spec"]`, `artifact["eligibility"]`(spec의 `eligibility` 사본, `train_candidate.py:96-97`)에 들어간다.
- 정규화(없는 키에 기본값 채우기)는 **하지 않는다.** `{"mid_horizons": [24]}`를 적은 spec과 적지 않은 spec은 예측값이 비트 단위로 같지만 spec 사전은 다르므로 **다른 실험**으로 기록된다(`experiment.py:159-162`의 재사용 판단, `SAME_MODEL_KEYS`의 승격 검사가 그대로 동작). 같은 모델을 두 표기로 만들 일이 없도록 실험 명령에는 기본값과 다른 키만 적는다.
- 장부(`experiments/ledger.csv`)의 열은 바꾸지 않는다. 결과 `pass/fail`은 지금처럼 전체 `verdict.passed`이고, 12개월 직접 판정은 보고서의 `mid12_verdict`(6장)에서 읽는다. `candidate_sha256`은 산출물 바이트에서 오므로 새 키가 있으면 자연히 달라진다.
- 산출물의 `training`은 지금 모양을 유지하고 한 칸을 더한다: `"direct_tasks": {"12": n, "24": n}`(직접 HGB가 쓴 행 수). `training.tasks["12"]`는 지금처럼 곡선의 12개월 정답 행 수다.

---

## 2. 학습 행 규칙 (Antigravity 구현, `train_candidate.build_artifact` + `mid_direct.fit`)

| 모델 | 행 조건 | 정답 | 가중 |
|---|---|---|---|
| 단기 곡선(3·6·12) | 단기 대상 행(`min_count12=3` → `eligible`, `=1` → `count12 ≥ 1`, 지금과 같음) 중 3·6·12 정답이 하나라도 `m + h + 2 ≤ cutoff` | `y3`, `y6`, `y12` | 지금 `JointCurve.fit` 그대로 |
| 직접 12개월 HGB | **중기 대상 행**(`eligible`) 중 `m + 14 ≤ cutoff` | `y12` (곡선의 12개월과 같은 3개월 창 정답) | 24개월 HGB와 같음(`make_head(spec)`, `half_life` 감쇠, 기준월마다 같은 총가중). 보정 항 없음 |
| 직접 24개월 HGB | **중기 대상 행**(`eligible`) 중 `m + 26 ≤ cutoff` | `y24` (지금 W7 그대로, 6개월 창·구 지수 보정) | 지금 `mid_direct.fit` 그대로 |
| `drift` 24개월 | 중기 대상 행의 성숙 `y12` 평균 ÷ 12 × 24 | — | 지금 그대로 |

- **구현 방법(정함):** `build_artifact`가 중기 직접 기간의 정답 열을 **중기 대상 행이 아니면 NaN으로 지운 뒤** 레시피에 넘긴다(`labels[~mid_rows, 직접 열] = NaN`). 레시피는 행의 `count12`를 몰라도 되고(피처 목록에 없을 수 있음), `available_mask`가 그 행을 자동으로 뺀다.
  - 학습에 넘기는 행 = 단기 대상 행 ∪ 중기 대상 행 중 정답이 하나라도 성숙한 행. `min_count12=3`이면 지금과 같은 행이다.
  - 레시피 `fit`이 받는 `y`의 열 순서: `(3, 6, 12, 24)` 정답, 그리고 `mid_horizons`에 12가 있으면 직접 12용 열 하나를 더 받는다. 이 열의 이름·전달 방식(예: `y`의 5번째 열)은 Antigravity가 정하고 `plan-a-recipe.md`에 적는다. **산출물의 `horizons`는 `(3, 6, 12, 24)` 그대로**다(`ALLOWED_HORIZON_SETS` 변경 없음).
- `drift`의 12개월 평균은 중기 대상 행만 쓴다(`min_count12=1`이어도 기준선 값이 변하지 않게).
- 비트 일치의 전제: 직접 HGB가 받는 행 집합·행 순서가 `min_count12`와 무관해야 한다. 마스크로 빼면 남은 행의 순서는 패널 순서 그대로이므로 HGB의 구간 경계 표본추출(`subsample`)과 조기 종료 분할(`random_state`)까지 같다.

---

## 3. 산출물 출력 모양

### 3-1. 결정: 배열 안에서는 **NaN**, API 응답에서는 **생략**
| 층 | 희소 행(`count12 < mid_min_count12`)의 중기 기간(12·24) |
|---|---|
| `model.predict(...)` | 모델은 모든 행에 값을 낸다(모델은 `count12`를 모를 수 있음) |
| `inference.predict_panel` / `forecast_many` / `predict_growth` | **NaN으로 덮는다**. 배열 모양은 `(행 수, len(horizons))` 그대로 |
| `/api/predict`의 `forecasts` | 그 기간 항목을 **넣지 않는다**(`null` 아님) |
| 예측 스냅샷 | 그 기간의 `forecast_snapshot_horizons` 행을 만들지 않는다 |
| 설명(`explanation.horizons`) | 그 기간을 넣지 않는다 |
| `confidence_tier` | `count12 < 3`인 행은 `"medium"`(W5 작업과 함께, 3장 3-3) |

**이유**
- NaN: 오프라인 도구(`compare_models.score_rows`의 `answered`, `conformal`, `predictions.parquet`)가 이미 NaN을 "값 없음"으로 다루고, 기간 수가 행마다 다른 구조(가변 길이)를 새로 만들 필요가 없다. 모양이 고정이라 `checked_growth`의 모양 검사도 그대로 쓴다.
- 생략: 화면은 이미 응답에 있는 기간만 그린다(7-14 "화면은 응답의 기간을 읽음"). `null`을 넣으면 화면·CAGR·스냅샷이 모두 `null` 처리를 새로 해야 하고, 생략하면 "중기 묶음 비어 있음 → 탭 숨김"이 자연히 된다. 스냅샷 저장(`forecast_tracking.py:73-76`)은 이미 응답에 있는 기간만 돈다.

### 3-2. 마스크는 한 함수에서 (Claude 작성)
- `model_contract.served_mask(horizons, count12, *, min_count12, mid_min_count12) -> bool (n, H)`: 행·기간마다 값을 내는지.
  - 단기 묶음 기간: `count12 ≥ min_count12`.
  - 중기 묶음 기간: `count12 ≥ mid_min_count12`.
- `model_contract.eligibility_of(artifact_or_model) -> (min_count12, mid_min_count12)`: 산출물의 `eligibility` → 없으면 모델의 `spec["eligibility"]` → 없으면 `(3, 3)`. format 1은 `(3, 3)`. 오프라인 도구는 산출물 dict 대신 `artifact["model"]`만 넘기는 곳이 있어(`compare_models.predictions_for`) 모델에서도 읽는다.
- `inference.predict_panel`·`forecast_many`·`predict_growth`가 `run_model` 직후 마스크로 NaN을 채운다. 그래서 `compare_models.predictions_for`는 고치지 않아도 희소 행 중기 값이 NaN이 된다.

### 3-3. `checked_growth`·`validate_artifact`가 바뀌는 지점
- `inference.checked_growth(growth, rows, require_finite=True, horizons=..., served=None)`: `served`(3-2 마스크)가 있으면 **마스크가 참인 칸만 유한값을 요구**하고, 거짓인 칸은 NaN이어야 한다(값이 남아 있으면 오류 — 마스크가 빠진 경로를 잡기 위해). `served=None`이면 지금과 같다.
- `validate_artifact`: 1-2의 `eligibility` 검사, `horizon_sources`(4장) 검사, 그리고 `eligibility.min_count12 = 1`이면서 `mid_direct`인 산출물도 받는다(지금은 레시피가 막음).
- `inference.unservable`/`servable`(`inference.py:158-175`)은 바뀌지 않는다: 행 자체를 받는지는 여전히 `min_count12`로 정한다. 중기만 빠지는 것은 마스크의 일이다.
- `confidence_tier`: 지금 응답은 `row.get("confidence_tier") or "high"`(`inference.py:334`)이고 DB 기본값은 `'high'`다. `count12 < 3` → `"medium"`을 `model_inputs` 쓰기(refresh) 또는 응답 단계 중 어디서 매길지는 B3에서 Claude가 정한다(계약 밖, 응답 값만 약속).

---

## 4. 12개월 선택 규칙 — 산출물에 기록, 서비스는 그 값만 본다

- 산출물에 **`"horizon_sources"`** 키를 둔다: 기간 문자열 → `"curve" | "direct" | "drift"`.
  - `joint_curve`: `{"3": "curve", "6": "curve", "12": "curve"}`
  - `mid_direct`, `mid_horizons=[24]`: `{"3": "curve", "6": "curve", "12": "curve", "24": "direct"}` (`mid_method=drift`면 `"24": "drift"`)
  - `mid_direct`, `mid_horizons=[12, 24]`: `"12"`는 spec의 `mid12_source` 값.
- 모델 객체도 같은 값을 `model.horizon_sources`로 갖고, `predict`는 그 값대로 12개월 열을 채운다. `validate_artifact`는 산출물 키와 모델 속성이 같은지 본다(`features`·`horizons`를 보는 방식과 같음). 키가 없는 기존 산출물은 위 기본값으로 읽는다(`model_contract.artifact_horizon_sources`).
- 서비스(추론·설명·스냅샷)는 **이 값만** 본다. 서비스 쪽에 "판정을 읽어 고르는" 코드는 없다.
- **판정과 묶는 곳은 승격 검사 하나**(Claude, `promote_model.check_artifacts`):
  - 서비스 산출물의 `horizon_sources["12"] == "direct"`이면 보고서의 `mid12_verdict.passed is True`여야 한다. 아니면 `Refused("12개월 직접 예측은 mid12_verdict 합격이 필요합니다")`.
  - `"curve"`면 `mid12_verdict`는 보고만 한다(떨어져도 곡선을 쓰므로 막지 않음).
- 왜 spec 키(`mid12_source`)로 고르나(산출물 메타를 나중에 덧쓰는 방식 대신): 회차 산출물·서비스 산출물·컨포멀(W6)·설명 기준값이 모두 같은 spec에서 나와야 승격 검사의 `SAME_MODEL_KEYS` 비교와 W6 잔차가 서비스 값과 맞는다. 학습 뒤 메타를 덧쓰면 W6 구간이 곡선 12개월 잔차로 계산된 채 직접 12개월에 씌워지는 어긋남이 생긴다.
- 설명: `horizon_sources`가 `"direct"`·`"drift"`인 기간은 `explain.model_correction`의 보정이 0이다(지금 24개월과 같은 규칙, `explain.py:84-91`).

---

## 5. `horizon_group` 경계

```python
def horizon_group(months):
    months = int(months)
    if months <= 6:
        return "short"
    if months <= 24:
        return "mid"
    return "long"      # 코드만 남김. 36·48·60개월 산출물은 만들지 않는다.
```
- 응답의 `horizon_group` 값: 3·6 → `"short"`, 12·24 → `"mid"`.
- 프론트(`display.mjs`의 `GROUP_LABELS`, `groupOf` 대체 경계 `<=12`/`<=36`, `dev-server.mjs`)는 같은 경계로 바꾼다(Antigravity, 프론트 브랜치, B4). 탭 이름 "단기 3·6개월" / "중기 1·2년".
- 상수 `MID_HORIZONS = (24, 36)`·`LONG_HORIZONS`(`model_contract.py:21-22`)는 이름과 경계가 어긋나지만 `ALL_HORIZONS`·테스트 외에 쓰는 곳이 없다. 이번에는 두고 주석만 고친다.
- **판정은 이 경계를 쓰지 않는다**(0장 "판정 기간 규칙"). 12개월은 화면에서 중기지만 판정·회차·성숙은 지금처럼 ≤12 규칙이다. 예외는 희소 판정 하나(6장).

---

## 6. `compare_models` 판정 (Antigravity 구현)

### 6-1. 무엇을 비교하나
| 판정 | 후보 | 상대 | 규칙 | 보고서 키 |
|---|---|---|---|---|
| 일반(지금) | `candidate`(서비스 값: 12개월은 `horizon_sources["12"]`) | `baseline`(`B24_drift`) | 3·6·12: 2-3, 24: 7-3 | `verdict` (지금 그대로) |
| **12개월 직접 vs 곡선** | 같은 후보 산출물의 **직접 12개월** | 같은 후보 산출물의 **곡선 12개월** | 2-3 규칙(선정 합산 MAE, 회차별 \|Bias\| 평균, 선정 회차별 악화 ≤ 0.5%p, F2025 악화 ≤ 0.5%p) | **`mid12_verdict`** |
| 희소 | `candidate` 희소 행 | `candidate` 서비스 행 | 지금 `sparse_verdict` 규칙 | `sparse_verdict`, **단기 묶음(3·6)만** |

- 12개월 비교는 같은 8회차 중 12개월 정답이 있는 회차(F2021~F2025, 지금 2-3과 같은 회차)·같은 행·같은 정답으로 한다. 직접 12개월은 중기 대상 행에서만 값이 있으므로 비교 행 = 서비스 행(`eligible`)이다.
- 산출물이 두 12개월 값을 모두 내도록 레시피에 메서드 하나를 둔다: `predict_sources(table) -> {"curve": (n, 3), "direct": (n, len(mid_horizons))}`(이름은 Antigravity가 확정해 `plan-a-recipe.md`에 적음). `compare_models`는 `mid_horizons`에 12가 있는 후보에서만 이것을 불러 `candidate_curve12`·`candidate_direct12` 두 가상 모델을 12개월 점수 표에 더한다. `metrics`·CSV에는 이 두 이름이 12개월 행에만 나타난다.
- `sparse_verdict`의 대상 기간: `horizon_group(h) == "short"`인 기간(3·6). 12개월은 희소 행에 내지 않으므로 판정하지 않는다. `sparse.csv`는 지금처럼 단기 기간을 보고한다.
  - **현재 대기열의 `W5_hl48_sparse`는 현행 코드라 `sparse_verdict`에 12개월이 들어 있다.** 기록할 때 3·6개월 항목의 `ok`로 판정하고, 12개월 항목은 참고로 적는다(사람 확인 ②에서 이 해석으로 승인 필요, 7장 선택지 4).

### 6-2. `mid12_verdict` JSON 키 (고정)
```json
"mid12_verdict": {
  "passed": true,
  "served": "curve",
  "rules": {"selection_combined": true, "selection_folds": true, "regression_fold": true},
  "combined": {"mae_ok": true, "bias_ok": true,
               "mae_pp_direct": 0.0, "mae_pp_curve": 0.0,
               "fold_mean_abs_bias_direct": 0.0, "fold_mean_abs_bias_curve": 0.0},
  "folds": [{"fold": "F2021", "role": "selection", "mae_change_pp": 0.0, "ok": true}]
}
```
- `passed` = `rules`가 모두 참. `served` = 후보 산출물의 `horizon_sources["12"]`(어느 쪽이 서비스 값인지 보고만).
- `mae_change_pp` = 직접 − 곡선(양수면 직접이 나쁨). 한도 0.5%p는 `MAE_LIMIT_PP` 그대로.
- `mid_horizons`에 12가 없는 후보의 보고서에는 이 키가 **없다**(`null`이 아님).
- `summarize`가 이 키를 한 줄로 보여 준다: `12개월 직접 vs 곡선: 합격/불합격 (선정 합산 MAE 직접 x.xx / 곡선 y.yy)`.

### 6-3. 결과로 정해지는 것 (실행 전에 확정)
| `A_12_24` 보고서 | 결합 실험 `A_12_24_sparse`의 spec |
|---|---|
| `mid12_verdict.passed` true | `mid12_source: "direct"` |
| false | `mid12_source: "curve"`(기본, 적지 않음) |
| 일반 `verdict`의 24개월 판정이 떨어짐 | 24개월은 열지 않음 → 결합은 기획 5-3 "틀어질 때"를 따름(24개월 없이 12개월만 중기 묶음) |

- 24개월 판정이 떨어졌을 때 24개월을 산출물에서 빼는 방식(`mid_horizons=[12]` 같은 값)은 **이번 계약에 넣지 않는다**(허용값 밖). 그 경우의 산출물 모양은 ④ 판정 뒤 다시 정한다(7장 선택지 5).

---

## 7. 파일 주인 표

원칙: **한 파일은 한 도구만 고친다.** 저장소에서 확인한 사용처(`grep`) 기준.

### 7-1. Claude (`backend` 브랜치, 폴더 `jipfit`)
| 파일 | 고칠 것 |
|---|---|
| `backend/model_contract.py` | `check_spec`, `eligibility_of`, `served_mask`, `artifact_horizon_sources`, `horizon_group` 경계, `validate_artifact` |
| `backend/inference.py` | 마스크 적용(`predict_panel`·`forecast_many`·`predict_growth`), `checked_growth(served=)`, 응답에서 기간 생략, `confidence_tier` |
| `backend/explain.py` | `model_correction`을 `horizon_sources` 기준으로, 희소 행 중기 생략 |
| `backend/forecast_tracking.py`, `backend/performance_report.py` | 행마다 기간 수가 다른 스냅샷·집계 확인(필요한 곳만) |
| `backend/refresh.py`, `backend/features.py` | (필요하면) `confidence_tier = medium` |
| `backend/model_lab/promote_model.py` | `horizon_sources`·`mid12_verdict` 검사, `eligibility` 비교 |
| `backend/model_lab/explain_baseline.py`, `backend/model_lab/explain_panel.py` | 설명 기준값의 기간별 대상 행 |
| `backend/model_lab/golden.py`, `check_golden.py`, `golden_cases.json` | 희소 행 골든 1건, 재기록 |
| `backend/model_lab/export_panel.py` | (이번에는 고칠 것 없음, 패널 내보내기 담당) |
| 테스트: `test_model_contract.py`, `test_horizon_contract.py`, `test_eligibility.py`, `test_unserved_rows.py`, `test_explain.py`, `test_golden.py`, `test_promote_model.py`, `test_forecast_performance.py`(공용 고정물 포함) | |
| 문서: `operations/model-promotion.md`, `development/plans/plan-w7-mid24.md`, `ARCHITECTURE.md`, 이 문서 | |

### 7-2. Antigravity (`model-a` 브랜치, 폴더 `jipfit-wt-model`)
| 파일 | 고칠 것 |
|---|---|
| `backend/models/mid_direct.py` | `mid_horizons` 일반화, 직접 12 HGB, `mid12_source`, `horizon_sources` 속성, `predict_sources`, 거부 조건 제거(`check_spec` 호출로 대체) |
| `backend/models/joint_curve.py` | 생성자에서 `check_spec` 호출, `horizon_sources` 속성 |
| `backend/models/mid_direct.spec.json`, `joint_curve.spec.json` | **고치지 않음**(1-1) |
| `backend/model_lab/train_candidate.py` | 학습 행 분리(2장 마스크), `artifact["horizon_sources"]`, `training.direct_tasks` |
| `backend/model_lab/compare_models.py` | `mid12_verdict`, 가상 모델 2개, `sparse_verdict` 단기 묶음만 |
| `backend/model_lab/conformal.py` | 기간별 대상 행(희소 행 중기 잔차 제외), `horizon_sources` 따라감 |
| `backend/model_lab/experiment.py`, `summarize.py`, `folds.py` | 필요한 곳만(`summarize`의 `mid12_verdict` 한 줄) |
| 비트 일치 확인 도구(새 파일, 예: `backend/model_lab/same_values.py`) | 8장 (c)를 산출물 단위로 확인 |
| 테스트: `test_mid_direct.py`, `test_compare_models.py`, `test_train_candidate.py`, `test_conformal.py`, `test_experiment.py`, `test_w7_tools.py` | |
| 프론트(B4, 별도 브랜치): `frontend/display.mjs`, `display.test.mjs`, `dev-server.mjs` | 5장 경계, 희소 면적군 중기 칸 없음 문구 |

### 7-3. 겹치는 곳과 순서
| 겹침 | 먼저 | 받는 쪽 |
|---|---|---|
| `model_contract.py`의 새 함수(`check_spec`, `served_mask`, `eligibility_of`, `artifact_horizon_sources`)를 레시피·`train_candidate`·`compare_models`가 부름 | **Claude가 B2 시작 30분 안에** 이 함수들과 그 테스트만 담은 커밋을 `backend`에 올림 | Antigravity가 `git merge backend`로 `model-a`에 받고 그 위에서 작업. 그 전에는 이 문서의 이름·시그니처로 코딩 |
| `test_forecast_performance.py`의 공용 고정물(여러 테스트가 import) | Claude만 고침 | Antigravity는 필요한 고정물을 자기 테스트 파일 안에 둔다. 공용으로 올려야 하면 Claude에게 요청 |
| `inference.predict_panel`(Claude) ↔ `compare_models.predictions_for`(Antigravity) | 마스크는 `predict_panel`에서만 건다 | `predictions_for`는 고치지 않는다 |
| `explain.py`(Claude)가 `model.horizon_sources`·`short_model`을 읽음 | Antigravity가 속성 이름을 이 문서대로 둠 | 이름을 바꾸려면 이 문서를 먼저 고친다 |
| `promote_model.py`(Claude)가 `mid12_verdict` 키를 읽음 | 키 이름은 6-2로 고정 | Antigravity는 키를 바꾸지 않는다 |

- 병합: `model-a` → `backend`는 사람 확인 ③(B2 끝)에서 사람이 검토한 뒤 Claude 세션이 병합한다. Antigravity는 `backend`를 직접 고치지 않는다.

---

## 8. 비트 일치 확인

| | 무엇이 같아야 하나 | 테스트(작은 고정물, CI) | 실험 단위 확인(Codex) |
|---|---|---|---|
| (a) | `mid_horizons=[24]`를 적은 spec과 적지 않은 spec(지금 W7)의 예측값·`training`(`direct_tasks` 제외) | `test_mid_direct.py`: 같은 고정물·cutoff로 둘을 학습해 `np.array_equal` (Antigravity). `eligibility={"min_count12": 3, "mid_min_count12": 3}`을 적은 경우도 같은 테스트에 포함 | 필요 없음(같은 코드 경로) |
| (b) | A안(`mid_horizons=[12, 24]`, `mid12_source` 기본)의 3·6·12개월 = `W2_hl48`의 3·6·12개월, 24개월 = 같은 설정의 `M1_24` 24개월 | `test_mid_direct.py`: `joint_curve` 단독과 `mid_direct [12,24]`의 3·6·12 `array_equal`, `[24]`와 `[12,24]`의 24 `array_equal` (Antigravity) | `reports/A_12_24`의 3·6·12개월 F2021~F2025 MAE = `reports/W2_hl48`(소수점까지), 24개월 MAE = `reports/M1_24`. 다르면 멈춤 |
| (c) | 결합 후보 `A_12_24_sparse`: 3·6개월 = `W5_hl48_sparse`(모든 행), 12개월 = `W5_hl48_sparse`(곡선일 때) 또는 `A_12_24`의 직접 12개월(직접일 때), 24개월 = `A_12_24` — 모두 중기 대상 행에서 | `test_train_candidate.py`: 고정물에 희소 행을 섞어 `min_count12=1`/`3`로 학습한 직접 HGB의 예측 `array_equal`, 희소 행 중기 출력 NaN (Antigravity). `test_model_contract.py`: `served_mask`·`checked_growth(served=)` (Claude) | 8회차 산출물마다 같은 행에서 예측 배열 비교(7-2의 확인 도구). 보고서 MAE 비교만으로는 (c)의 12개월 곡선 경우를 확인할 수 없어(같은 회차 행이 달라짐) 배열 비교를 쓴다 |

- (c)의 12개월 주의: 12개월이 곡선이면 결합 후보의 12개월은 `A_12_24`가 아니라 **`W5_hl48_sparse`와 같다**(곡선이 희소 행까지 넣어 학습되므로). 기획 7-14의 "중기 값 = A안 후보"는 직접 HGB 기간(24, 그리고 직접일 때 12)에만 성립한다.

---

## 9. 승인할 선택지 (사람 확인 ①)

| # | 선택지 | 이 문서의 결정(권장) | 다른 길 |
|---|---|---|---|
| 1 | 12개월 선택을 어디에 기록하나 | spec 키 `mid12_source` → 산출물 `horizon_sources`, 승격 검사가 `mid12_verdict`와 대조(4장) | 서비스 산출물 학습 때 보고서를 읽어 메타만 덧쓰기 — W6 잔차와 어긋날 수 있어 권하지 않음 |
| 2 | 희소 행 중기 값 | 배열 NaN, API 생략(3-1) | API에 `null` — 화면·스냅샷 수정이 늘어남 |
| 3 | `mid_min_count12` 허용값 | 3만 | 1~3 허용 — 판정 근거 없음 |
| 4 | W5 단독(곡선, `min_count12=1`) 산출물의 희소 행 12개월 | **내지 않음**(12개월은 중기 묶음, 판정은 3건 이상 행에서 함). 따라서 `sparse_verdict`는 3·6만, 대기열의 `W5_hl48_sparse` 판정도 3·6 항목으로 읽음 | 12개월도 희소 행에 냄 — 7-14 표와 어긋남 |
| 5 | 24개월이 떨어지고 12개월만 중기로 열 때의 산출물 | 이번 계약 밖, ④ 판정 뒤 정함 | 지금 `mid_horizons=[12]` 허용까지 정하기 — 산출물 기간 세트 `(3,6,12)`에 직접 12가 들어가 계약이 커짐 |
| 6 | 기본 spec 파일에 새 키 | 쓰지 않음(대기열의 `B24_drift`와 승격 기준선 spec 보호) | 쓰고 `CURRENT_MID24_BASELINE_SPEC`도 바꿈 — 이미 학습한 기준선과 어긋남 |

- "없을 때 지금과 비트 단위로 같음"의 범위: **학습과 3건 이상 행의 출력은 비트 단위로 같다.** 달라지는 것은 희소 행을 여는 산출물(`min_count12=1`)의 12개월 응답 하나뿐이며(선택지 4), 지금 운영 산출물(`W2_hl48`, `min_count12=3`)에는 해당 행이 없다. `horizon_group` 값(12개월이 `"short"` → `"mid"`)은 7-13에 따른 의도된 변경이다.
