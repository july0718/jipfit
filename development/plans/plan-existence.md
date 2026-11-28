# 집핏 존치 여부 기준선 반영 설계서

작성일: 2026-11-26
대상 저장소: `C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit`
입력: 존치 여부 검증기(`jipfit_lifecycle`)의 최종 기준선 `results/baseline_*/baseline.csv`
목적: 집핏 9,286개 단지의 존치 판정을 DB에 반영해, 멸실·전면갱신 단지(225곳)의 가격 마커를 지도에서 내리고, 빌라로 판정된 2곳을 목록에서 삭제한다. 이후 월간 갱신(B 트랙)이 같은 구조로 판정을 이어서 반영할 수 있게 한다.

> 이 문서는 설계만 담는다. 갱신 파이프라인 6차 수정 설계서(`plan.md`)와 별개이며, `plan.md`는 건드리지 않는다.
>
> **`plan_refresh.md`와의 관계:** 판정을 받는 쪽(3값 결과 계약, 기본 빈 제공자, `apply_lifecycle_results`, 판정 이력·현재 상태 표, 확정 멸실의 마커 제외, ID·좌표·거래·관심단지 보존, 후속 단지명만으로 새 ID를 만들지 않는 원칙)은 `plan_refresh.md` 3절 "검증기 연결 경계"와 4절에서 이미 설계·구현됐다. 이 문서는 그 구조를 바꾸지 않고, `plan_refresh.md`에 없는 다음 네 가지만 더한다: (1) 기준선 최초 일괄 반영, (2) 빌라 2곳 삭제와 재등록 방지(`plan_refresh.md`의 "단지 ID는 영구 키" 원칙에 대한 사용자 결정 예외), (3) 말소 후 거래의 학습 제외, (4) `complexes.existence_status` 열의 처리. `plan_refresh.md`와 이 문서가 어긋나면 `plan_refresh.md`의 수신 규칙을 우선한다.

---

## 0. 사용자 결정 사항 (2026-11-26)

1. **첫 반영은 개발 DB**(또는 운영 백업 복사본)에 한다. 지도·거래 화면을 확인한 뒤 같은 스크립트를 운영 DB에 실행한다.
2. **빌라 2곳은 목록에서 삭제**한다: `서울특별시 구로구 구로동|745-70|(745-70)`, `서울특별시 구로구 구로동|806-33|구로아트빌라4동(806-33)`. 딸린 행을 먼저 보관해 복구할 수 있게 한다.
3. **대장 말소일 이후 계약**(26곳)은 DB에 보존하되 **예측 모델 학습·예측 입력에서 뺀다.**
4. **상태 저장은 "현재 상태 + 판정 이력"** 구조로 한다.

## 1. 이미 구현돼 있는 것 (재사용)

검토 결과, 집핏 백엔드에 존치 판정을 받는 구조가 이미 있다. 새 표를 만들지 않고 이것을 쓴다.

| 구성 | 위치 | 역할 |
| :--- | :--- | :--- |
| 결과 계약 `LifecycleResult` | `backend/lifecycle_results.py` | `result_key`, `complex_id`, `existence`(`present`·`demolished`·`pending`), `evidence`, `as_of`, `verifier_version`, `hold_code`, `correction_of`, `successor_id`, `successor_status`, `effective_date`, `effective_precision` |
| 반영 함수 `apply_lifecycle_results` | 같은 파일 | 행 단위 트랜잭션, 같은 `result_key` 재실행은 무시(`noop`), 어긋나면 격리(`complex_lifecycle_quarantine`). 멸실을 현존으로 되돌리려면 `correction_of` 필요 |
| 판정 이력 표 `complex_lifecycle_results` | `backend/db/metadata_refresh.sql` | 모든 판정을 쌓는다(사용자 결정 4의 "이력 표") |
| 현재 상태 표 `complex_lifecycle_state` | 같은 파일 | 단지별 최신 확정 판정과 보류 정보 |
| 지도 마커 숨김 | `backend/complex_list.py`(`demolition_confirmed`), `frontend/mapData.js` | `existence='demolished'`인 단지는 이미 마커를 숨긴다 |
| 멸실 후 거래 차단 | `backend/refresh.py` `_conflicts_with_demolition` | 멸실 `effective_date` 이후 계약을 그 단지 거래로 붙이지 않는다 |
| 월간 연결점 | `backend/automatic_metadata.py` `refresh_lifecycle_district`, `lifecycle_provider` | 지금은 빈 제공자(`empty_lifecycle_provider`). B 트랙 검증기가 여기에 연결된다 |

**사용자 결정 4와의 관계:** `complexes.existence_status` 열(운영 백업에 있으며 모두 빈 값)은 위 구조와 겹친다. 현재 상태의 기준은 `complex_lifecycle_state`로 두고, `existence_status`는 다음 중 하나로 정한다(구현자 확인 후 결정).
- (권장) 읽기 편의용 사본으로 반영 스크립트가 함께 채운다: `present` → `현존`, `demolished` → `멸실`(전면갱신 포함), 보류는 NULL.
- 쓰는 곳이 없으면 그대로 두고 문서에 "미사용"으로 적는다.

## 2. 기준선 → 결과 계약 변환 (검증기 저장소에서 수행)

`jipfit_lifecycle`에 `export_results.py`를 두어 `baseline.csv`를 `LifecycleResult` JSON Lines로 바꾼다. 집핏 쪽은 이 파일만 읽는다.

| 기준선 `existence` | 계약 `existence` | 추가 값 |
| :--- | :--- | :--- |
| 현존 (9,059) | `present` | `evidence` = 판정 근거(`basis`: 자동 현존 확인·전수 조사 검토·수동 확인표) + 메모 |
| 멸실 (62) | `demolished` | `effective_date` = 종전 주거동의 첫 대장 말소일(`precision=day`). 알 수 없거나, 그날 이후 계약이 있으면 비움(아래 효력일 규칙) |
| 전면갱신 (163) | `demolished` | 위와 같고, `successor_id` = 후속 집핏 단지 ID(127곳), `successor_status` = `linked`(ID 있음) 또는 `name_only`(36곳, 이름만 `evidence`에 기록) |
| 제외 (2) | 내보내지 않음 | 4절의 삭제 절차로 처리 |
| 보류 (0) | `pending` | 해당 없음(현재 0곳) |

- `result_key` = `baseline-20261126:{complex_id}`. 같은 파일을 다시 반영해도 `noop`이 된다.
- `verifier_version` = `jipfit_lifecycle@{커밋 해시}`.
- `as_of` = `2026-11-26`.
- 말소일 이후 계약 26곳은 `evidence`에 `trade_caution_from=YYYY-MM-DD`를 함께 남긴다(3-3절에서 사용).

**효력일 규칙.** `plan_refresh.md`는 효력일을 "사건의 효력일과 날짜 정밀도까지 확인된 경우에만" 넣도록 한다. 효력일 이후 계약은 일일 갱신(`refresh.py::_conflicts_with_demolition`)이 그 단지의 거래로 붙이지 않으며, 기존 거래의 재점검에도 쓰인다. 따라서:

| 대상 | 효력일 | 이유 |
| :--- | :--- | :--- |
| 멸실·전면갱신 중 마지막 계약이 첫 말소일보다 앞선 단지 (199곳) | 첫 대장 말소일, `precision=day` | 공식 대장의 말소일이고, 이미 들어온 거래와 충돌하지 않는다 |
| 마지막 계약이 첫 말소일 이후인 단지 (26곳) | **비움** | 넣으면 이미 들어온 말소 후 거래가 재점검에서 정정 대기로 옮겨질 수 있다. 학습 제외는 3-3절의 `trade_caution_from`으로 처리한다 |
| 말소일을 알 수 없는 단지 | 비움 | 확인되지 않은 날짜를 넣지 않는다 |

## 3. 집핏 쪽 구현 범위

### 3-1. 반영 스크립트 `backend/apply_lifecycle_baseline.py` (신규)

```
python apply_lifecycle_baseline.py --results <results.jsonl> [--dry-run]
```

1. 실행 전에 대상 표를 백업한다: `complex_lifecycle_results`, `complex_lifecycle_state`, `complex_lifecycle_quarantine`, `complexes`(전체 `pg_dump` 권장).
2. `--dry-run`: 트랜잭션 안에서 `apply_lifecycle_results`를 실행하고 집계만 출력한 뒤 롤백한다.
3. 실제 실행: `apply_lifecycle_results(db, results, allowed_ids=None, cutoff=오늘)`. 집계(`applied`·`noop`·`pending`·`quarantined`)를 출력하고, 격리가 1건이라도 있으면 사유별로 출력한다.
4. 1절 결정에 따라 `complexes.existence_status`를 채운다.
5. 공개 정적 데이터(`export_public_json.py`, `metadata-revision`)가 새 상태를 반영하는지 확인하는 점검 출력을 남긴다.

### 3-2. 되돌리기

- **단지 하나:** 같은 단지에 `correction_of`=이전 `result_key`를 단 새 결과(예: `present`)를 반영한다. 이력은 남고 현재 상태만 바뀐다. `apply_lifecycle_baseline.py --correct <complex_id> --existence present --evidence "..."` 같은 보조 명령을 둔다.
- **전체:** 1번 단계의 백업에서 `complex_lifecycle_*` 표를 복원한다.

### 3-3. 말소일 이후 거래를 학습·예측 입력에서 제외

- 대상: 2절 효력일 규칙에서 효력일을 비운 26곳의 `trade_caution_from` 이후 계약. 기준일은 결과의 `evidence`에서 읽어 별도 표 `complex_training_exclusions(complex_id, exclude_from, reason)`에 저장한다(효력일 필드는 쓰지 않는다).
- 학습(`train_seoul.py`)과 예측 입력 생성(`refresh.py`의 `build_inputs` 호출부)에서 위 거래를 뺀다. 거래 표에서는 지우지 않으며, 거래 목록·차트에는 그대로 보인다.
- 효력일이 있는 199곳은 효력일 이후 계약이 원래 없으므로 별도 처리가 필요 없다. 반영 후 개발 DB에서 이 199곳의 기존 거래가 정정 대기(`refresh_revision_pending`)로 옮겨지지 않았는지 확인한다.

### 3-4. 빌라 2곳 삭제 `backend/delete_complexes.py` (신규)

1. 대상 단지의 모든 관련 행을 JSON으로 보관한다: `complexes`, `area_groups`, `trades`, `model_inputs`, `favorites`, `saved_comparisons`, `complex_notes`, `trade_revisions`, `complex_metadata_*`, `complex_geocode_*`, `complex_registrations`, `kapt_*`, `refresh_*`의 해당 단지 행, `complex_lifecycle_*`.
2. 외래 키 순서대로 한 트랜잭션에서 지운다(사용자 데이터 → 거래·면적군 → 메타데이터 → 단지).
3. **재등록 방지:** 일일 신규 단지 등록은 새 거래가 들어오면 같은 단지를 다시 만든다. 지운 단지 ID를 막는 표 `complex_exclusions(complex_id, reason, excluded_on)`를 새로 두고, 신규 등록 경로(`refresh.py`)가 이 표의 ID를 등록하지 않고 해당 거래를 버리도록 한다. 표가 없으면 삭제만으로 끝나지 않는다.
4. 복구: 보관한 JSON을 같은 순서의 역순으로 넣는 `--restore` 옵션.

### 3-5. 전면갱신의 새 단지

- `successor_id`가 있는 127곳: 새 단지가 지도에 마커를 갖고 있는지(좌표·유효 거래) 반영 후 집계한다. 없는 곳은 목록으로 출력한다.
- 이름만 있는 36곳: 집핏에 아직 없는 단지이거나 이름이 다르다. 반영은 그대로 하되(옛 마커는 내린다), 목록을 출력해 일일 신규 등록이 나중에 연결하도록 둔다. 자동 연결은 B 트랙에서 다룬다.

## 4. 반영 순서

1. 검증기 저장소에서 `export_results.py`로 `results.jsonl` 생성(2절).
2. 개발 DB(운영 백업 복원본)에 3-1 `--dry-run` → 격리 0건 확인.
3. 개발 DB에 실제 반영 → 3-4 빌라 삭제 → 3-3 학습 입력 제외 적용.
4. 개발 화면 확인: 225곳 마커가 사라졌는지, 현존 단지 마커 수가 그대로인지, 관심 단지·비교가 깨지지 않는지, 공개 정적 데이터 갱신.
5. 운영 DB 전체 백업 → 같은 순서로 운영 반영 → 같은 확인.

## 5. 검수 항목

| 항목 | 기대값 |
| :--- | :--- |
| 반영 집계 | `applied` 9,284 (현존 9,059 + 멸실·전면갱신 225), `quarantined` 0 |
| 재실행 | 같은 파일 두 번째 실행은 모두 `noop` |
| 지도 | `demolition_confirmed=true` 단지 225곳, 마커 표시 단지 수는 반영 전보다 225곳(+삭제 2곳) 줄어듦 |
| 빌라 삭제 | 2곳과 딸린 행 0건, 보관 JSON으로 복구 시험 통과, 재등록 시도 시 차단 |
| 학습 입력 | 26곳의 말소일 이후 거래가 학습·예측 입력에서 빠지고 거래 목록에는 남음 |
| 효력일 | 효력일이 있는 결과는 199곳 이하, 26곳은 효력일 없음. 반영 전후 `refresh_revision_pending` 행 수 변화 0 |
| 되돌리기 | 단지 하나 `correction_of` 반영으로 현존 복귀, 이력 표에 두 행 |
| 기존 테스트 | 갱신 파이프라인·백엔드·프런트엔드 테스트 회귀 없음 |

## 6. 범위 밖

- B 트랙(월간 갱신용 검증기)과 `lifecycle_provider` 연결: 별도 설계.
- 구가 잘못 등록된 7곳의 주소 수정: 월간 기본정보 갱신에서 처리.
- 지번 형식이 특이한 2곳(`BL-3-1`, `가-238`): 기준선은 `현존`이며 주소 정리는 별도.
