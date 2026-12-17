# 2구간 반영 배포 절차 (초안, 2026-12-17)

- 기준: `operations/release-period1.md`(1구간, PR #36 = main `cea0a91`).
- 실을 것:
  - D1 공급 공표일 기준 `5028ba7`.
  - school-ref 학군 참고 정보 API·화면 `d0d8d0d`.
- 모델은 바꾸지 않는다. W2_hl48을 그대로 쓰고 승격하지 않는다. `joint_model.joblib`·설명 기준값·골든 파일은 그대로다.
- **push·PR·병합·재빌드는 사용자 확인 뒤에만.**
  - 05:30~07:30(KST) 일간 갱신 시간은 피한다.
  - 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행한다.

## 0. 병합 순서와 결과

1. school-ref → backend. 병합 커밋 **`35b90cb`**(2026-12-17).
   - `backend/Dockerfile`은 두 쪽이 모두 고쳤지만 자동 병합됐다. 두 파일이 모두 이미지에 들어간다.
     - `COPY … macro_series.py supply_release_dates.csv …`(D1)
     - `COPY data/school_reference.json data/`(school-ref)
   - 다른 충돌은 없었다.
2. backend → main. PR을 만들고 CI가 통과하면 사용자 지시로 병합한다.

| 확인 | 시점 | 결과 |
|---|---|---|
| 백엔드 전체 테스트(`.github/scripts/backend_tests.py`) | `5028ba7`(병합 전) | 857개 실행, 실패 0, 건너뜀 49 |
| 백엔드 전체 테스트 | `35b90cb`(병합 뒤) | 858개 실행, 실패 0, 건너뜀 49(같은 47개 DB 테스트 + 허용 2) |
| 프론트 테스트 `node --test *.test.mjs` | `35b90cb` | 82개 통과, 실패 0 |
| 프론트 빌드 `npm run build` | `35b90cb` | 성공(`dist/app.js` 290.2kb) |

- 백엔드 건너뜀 49개:
  - 47개는 시험용 PostgreSQL(`JIPFIT_TEST_DSN`)이 이 PC에 없어서 건너뛴 DB 테스트다. CI가 PostgreSQL 18로 돌린다.
  - 2개는 허용 목록(검증기 저장소·torch)이다.
  - 그래서 이 PC에서는 `backend_tests.py`가 exit 1을 낸다. CI 결과로 판단한다.
- 이 PC에는 Node가 없어서 프론트는 이미 받아 둔 `node:22-alpine` 이미지의 임시 컨테이너로 돌렸다.
  - 저장소를 읽기 전용으로 붙이고 컨테이너 안 복사본에서 실행했다.
  - 서비스 컨테이너는 건드리지 않았다.

## 1. CI와 공개 사이트(Pages)

- PR(backend → main): `backend-tests`(DB 테스트 포함)와 `feature19-checks`(프론트 테스트·빌드)가 통과해야 병합한다.
- main 병합 뒤 GitHub Actions `deploy-pages.yml`이 공개 사이트를 다시 만든다.
- 공개 JSON(`export_public_json.py`)에는 `explanation`이 없다(X5 설명과 같음). 그래서 공개 사이트에서는 학군 참고 정보 펼침이 나오지 않는다(`schoolReferenceRows(undefined)` → 표시 없음).
- 학군 정보는 이 PC의 api를 거치는 화면에만 나온다. 공개 사이트에도 넣으려면 공개 JSON에 `school_reference`를 추가하는 별도 작업이 필요하다.

## 2. 무엇이 바뀌어 어떤 컨테이너가 필요한가

| 변경 | 쓰는 곳 | 재빌드 |
|---|---|---|
| `explanation.school_reference`(`explain.py`, `data/school_reference.json`) | api(`/api/predict`) | api |
| 학군 참고 정보 펼침(`ComplexDetail.jsx`, `display.mjs`, `style.css`) | web, 공개 사이트(Pages) | web |
| 공급 지표 공표일 기준(`macro_series.py`, `feature_providers/supply_pipeline.py`, `supply_release_dates.csv`) | updater(`refresh.py` → `compute_extra`), 수동 도구(`macro_series.py refresh`, `model_lab.export_panel`) | updater — **권장**(아래) |

### updater 재빌드 판단: 이번에 함께 재빌드를 권한다(필수는 아님)

- **예측에는 영향이 없다.**
  - `refresh.py publish`는 모든 제공자 값(`compute_extra`)을 `model_inputs.extra`에 저장한다. 공급 그룹도 포함된다.
  - api는 운영 모델의 피처만 읽는다(`inference.py`, `model.features`).
  - W2_hl48에는 공급 피처가 없다. `test_supply_release.ServedModelUnchanged`가 산출물로 확인한다.
  - 그래서 재빌드를 하든 안 하든 예측값은 같다.
- **재빌드하지 않으면 남는 문제.**
  - 옛 updater 이미지는 공급 값을 2개월 고정 규칙으로 계산해 `model_inputs.extra`에 계속 저장한다.
  - 2구간 실험·승격 절차는 updater 이미지에서 돈다. `operations/model-promotion.md`의 `docker compose run --rm --no-deps updater python …`(`export_panel`, `reb_stats.py`, `macro_series.py refresh`)가 그렇다.
  - 그 결과 새로 뽑는 패널이나 다시 모으는 공급 행이 옛 규칙을 쓴다.
  - D1의 목적은 공표 전 값이 새는 것을 막는 것이므로, M2_24_supply_rel 같은 공급 실험이 운영 이미지로 이어질 때 어긋난다.
- **함께 들어가는 1구간 보류분.**
  - updater는 1구간에도 재빌드하지 않았다. 그래서 이번 재빌드에 1구간의 `forecast_tracking.py` 면적군별 스냅샷 삭제도 같이 들어간다.
  - 이 규칙은 희소 행에 예측을 내는 모델에서만 결과가 달라진다. W2_hl48(`min_count12 = 3`)은 희소 행에 예측을 내지 않으므로 지금 결과는 같다.
- **DB 행을 다시 모을 필요는 없다.**
  - DB에는 옛 규칙의 `available_at`(자료월+2개월 1일)으로 저장된 공급 행이 있다.
  - `supply_pipeline`이 저장 날짜와 표의 공표일 중 늦은 쪽을 쓰므로 그대로 둬도 안전하다.
  - 행을 다시 쓰고 싶으면 `macro_series.py refresh` 뒤 `load`를 한다. 운영 DB 쓰기이므로 사용자 지시 때만.

## 3. 명령 (사용자 지시 뒤)

```powershell
.\operations\backup.ps1
```

배포 전 예측값 저장(비교용, 배포 뒤 4-4와 비교):

```powershell
$cases = @(@{c='서울특별시 광진구 구의동|587-6|강변스카이타워';a=20}, @{c='서울특별시 서대문구 영천동|100|독립문삼호';a=85}, @{c='서울특별시 동작구 사당동|1008-1|스타팰리스이수';a=20})
$before = foreach ($x in $cases) { (Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($x.c))&area_group=$($x.a)").forecasts | ConvertTo-Json -Compress }
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

updater도 반영하기로 하면(권장, 일간 갱신 시간 밖에서):

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

## 4. 배포 뒤 확인

1. 서비스 확인(이 PC):
   ```powershell
   docker compose exec api python verify_service.py http://web
   ```
2. 예측값이 PR #36 배포 때와 같은지(골든, 온라인):
   ```powershell
   docker compose exec api python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://127.0.0.1:8000
   ```
   - 골든 사례는 12-03에 기록됐고, PR #36 배포 때 같은 값으로 통과했다.
   - 기준월 `as_of`는 2026-12다. 2027-01 월간 갱신 뒤에는 다시 기록해야 하므로 이번 배포는 그 전에 한다.
3. `/api/predict` 학군 참고 정보:
   - 있는 단지(`서울특별시 서대문구 영천동|100|독립문삼호`, 85)는 `explanation.school_reference`에 다음이 있다.
     - `school_group`: 서대문구가 속한 학교군.
     - `middle_schools`: 3개, `name`·`distance_m`·`elite_rate`.
     - `retake_rate`·`elite_share`·`univ4_rate`, `ranks`, `group_count` 11, `source`.
   - 학군 정보가 없는 단지는 `school_reference`가 `null`이고 나머지 응답(예측·설명)은 그대로다.
     - 예: `서울특별시 동작구 사당동|1008-1|스타팰리스이수`, 20.
     - 지금 예측 대상 3,057개 단지 중 23개가 학군 스냅샷 이후 등록돼 여기에 해당한다(12-17 읽기 전용 조회).
   - 서대문구의 좌표 없는 단지 2곳(`…서대문구 길동|103-5|청원파크빌3`, `…서대문구 홍은동|13-25|북한산두산위브2차`)은 스냅샷 값이 `null`이다.
     - 지금은 `model_inputs`에 행이 없어 `/api/predict`가 예측 자체를 내지 않는다.
     - 예측 대상이 되면 위 규칙대로 `school_reference: null`이 된다. `test_explain.test_school_context_is_optional_and_does_not_change_the_forecast`가 이 경로를 확인한다.
4. 배포 전 저장한 예측값과 비교(같아야 함):
   ```powershell
   $after = foreach ($x in $cases) { (Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($x.c))&area_group=$($x.a)").forecasts | ConvertTo-Json -Compress }
   Compare-Object $before $after
   ```
   (출력이 없으면 같다.)
5. 공개 사이트: main 병합 뒤 `deploy-pages.yml`이 끝나면
   ```powershell
   python operations\verify_public.py
   ```
6. 화면(`http://127.0.0.1:5173`):
   - 상세 예측 카드에 "학군 참고 정보" 펼침이 있다.
   - 펼치면 가까운 중학교 3곳(거리·특목고·자사고 진학률)과 학교군 비율·순위가 나온다.
   - 정보가 없는 단지는 펼침 자체가 없다.

## 5. 되돌리기

- api·web(그리고 재빌드했다면 updater) 이미지를 이전 커밋으로 다시 빌드한다. `git checkout cea0a91` 뒤 3절의 명령을 쓴다.
- DB 스키마 변경은 없다.
- updater를 되돌리면 공급 값이 다시 2개월 규칙으로 저장되지만, 예측에는 영향이 없다.
