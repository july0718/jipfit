# 모델 승격·롤백 운영 안내

모델 담당자의 후보를 운영 모델로 바꾸는 절차입니다. 도구는 `backend/model_lab/`에 있고 설계는 `development/plans/plan-model-lab.md`입니다. 승격 전까지 운영 동작은 바뀌지 않습니다.

| 파일 | 내용 |
| :--- | :--- |
| `backend/joint_model.joblib` | 운영 모델. api·updater 이미지에 들어감 |
| `backend/model_manifest.json` | 지금 모델(version, sha256, cutoff, 승격 시각, 보고서)과 이전 이력 |
| `backend/model_archive/<model_version>.joblib` | 교체되어 나간 모델. 롤백의 원천이므로 Git에 커밋 |
| `backend/model_lab/golden_cases.json` | 연동 검수 2건(정상, 예측 불가) |

아래 명령은 모두 저장소 루트에서 실행합니다. `docker compose run --no-deps`는 떠 있는 서비스를 다시 시작하지 않습니다.

```powershell
cd C:\Users\july0\Desktop\3-2\전전심설\jipfit-prototype\jipfit
```

## 최초 준비 (한 번)

05:30~07:30(KST)의 일간 갱신 시간은 피합니다. **기준월 2026-11 행에 시계열(`sequence`)을 남기려면 2026-11-30의 일간 갱신까지 새 updater가 돌아야 합니다.** 12월 1일부터 기준월이 바뀌고 지난달 입력은 다시 만들지 않습니다. 그 뒤에 시작하면 아래의 `2026-11`을 현재 서비스 기준월로 바꿉니다.

**1. 백업.**

```powershell
.\operations\backup.ps1
```

**2. 열 두 개 추가.** 추가만 하는 변경이며, 새 updater의 게시 작업도 없으면 스스로 만듭니다.

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS extra jsonb, ADD COLUMN IF NOT EXISTS sequence jsonb"
```

**3. 이미지 재빌드와 반영.** 아래 도구가 새 이미지(`pyarrow`, `model_lab`)를 쓰므로 먼저 합니다.

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

```powershell
docker compose exec api python verify_service.py http://web
```

다음 일간 갱신 뒤 시계열이 채워졌는지 확인합니다. 두 수가 같아야 합니다.

```powershell
docker compose exec -T db psql -U jipfit -d jipfit -c "SELECT count(*), count(sequence) FROM model_inputs WHERE month='2026-11'"
```

**4. 패널 내보내기와 기준 성능 측정.** 운영 DB를 읽기 전용으로 한 번 읽습니다. 결과 폴더는 저장소 밖에 둡니다. **걸리는 시간은 추정 2시간 이상**(`train_seoul.py`와 같은 입력 생성에 시계열과 기준 학습이 더해짐, 운영 DB로 재지 않음)이므로 07:30 이후에 시작합니다.

```powershell
$lab = (New-Item -ItemType Directory -Force ..\jipfit-model-lab).FullName
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" -e "JIPFIT_GIT_COMMIT=$(git rev-parse HEAD)" updater python -u -m model_lab.export_panel --asof 2026-11 --output /audit/panel-2026-11
```

기준 성능은 같은 명령이 `manifest.json`의 `baseline`에 기록합니다.

```powershell
(Get-Content "$lab\panel-2026-11\manifest.json" -Raw | ConvertFrom-Json).baseline.metrics | Format-Table
```

**5. 골든 기록.** 3단계 뒤의 일간 갱신이 끝난 다음에 기록해야 시계열 모델 검수에도 쓸 수 있습니다. updater의 `JIPFIT_INDEXED_REFERENCE` 값이 함께 기록됩니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.select_golden --as-of 2026-11
```

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend/model_lab:/app/model_lab" updater python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://api:8000
```

일간 갱신은 현재 기준월의 입력을 다시 만듭니다. 값이 달라졌다는 오류가 나면 다시 기록합니다. 통과한 `backend/model_lab/golden_cases.json`은 커밋합니다.

**6. 재현 확인.** 현행 방식으로 다시 학습해 기준 MAE가 manifest 값과 1e-3%p 안에서 같은지 봅니다(`기준선 재현 확인: 통과`).

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -u -m model_lab.train_candidate --panel /audit/panel-2026-11 --recipe joint_curve --spec models/joint_curve.spec.json --cutoff 2025-04 --output /audit/candidates/joint_curve-2025-04.joblib
```

```powershell
docker compose run --rm --no-deps -v "${lab}:/audit" updater python -u -m model_lab.compare_models --panel /audit/panel-2026-11 --stage holdout --baseline /audit/candidates/joint_curve-2025-04.joblib --candidate /audit/candidates/joint_curve-2025-04.joblib --output /audit/reports/reproduction
```

이 실행의 장부(`holdout-ledger.csv`) 줄은 일회용 컨테이너와 함께 사라집니다. 후보가 아니므로 남기지 않습니다. 설계의 재현 확인 3단계(복원한 DB + 로컬 API에서 `check_golden --base-url`)는 골든을 기록한 시점의 덤프로 모델 담당자 PC에서 합니다.

## 승격

모델 담당자의 PR에는 레시피 코드(`backend/models/`), spec, holdout·service 산출물, `report.json`, `model_lab/holdout-ledger.csv`의 새 줄이 있어야 합니다. 경로는 `backend/` 기준입니다.

먼저 필요한 것:

- 새 라이브러리를 쓰는 모델은 `backend/requirements.txt`에 같은 버전을 추가하고 이미지를 다시 빌드합니다. 설치본과 버전이 다르면 승격과 서비스 시작이 모두 거부됩니다.
- 추가 피처를 쓰는 모델은 `backend/feature_providers/`의 공급자를 먼저 운영에 반영하고, 일간 갱신으로 `model_inputs.extra`가 채워진 뒤에 승격합니다.
- 골든 케이스의 입력에 새 모델이 읽는 값(`extra`, `sequence`)이 있어야 합니다. 없으면 5단계로 다시 기록합니다.

검사가 하나라도 실패하면 아무 파일도 바뀌지 않습니다. 코드와 산출물을 저장소 그대로 쓰도록 `backend`를 연결합니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend:/app" updater python -m model_lab.promote_model --service candidates/x-2026-11.joblib --holdout candidates/x-2025-04.joblib --report reports/x-holdout/report.json
```

### 승격 뒤 (수동)

1. `backend`에 커밋하고 api·updater를 다시 빌드합니다.

   ```powershell
   git add backend/joint_model.joblib backend/model_manifest.json backend/model_archive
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

3. [예측 성능 화면 운영 안내](forecast-performance.md)의 "과거 검증"을 **새 holdout 산출물**로 실행합니다(1단계 학습은 생략). 평가 → 공개 기준 JSON 교체 → `--role official` 가져오기 순서입니다.
4. `main`에 병합해 배포합니다.

## 롤백

직전 모델을 `model_archive`에서 되돌리고 manifest를 되돌립니다. DB는 필요 없습니다. 물러난 모델도 `model_archive`에 남습니다.

```powershell
docker compose run --rm --no-deps -v "${PWD}/backend:/app" updater python -m model_lab.promote_model --rollback
```

이어서 커밋하고 api·updater를 다시 빌드합니다. 공개 기준 JSON과 official 가져오기도 이전 모델의 평가로 되돌립니다.

## 알아 둘 것

- 모델을 파일 복사로 직접 바꾸면 `model_manifest.json`과 어긋나 승격·롤백과 테스트가 거부합니다.
- `train_seoul.py`, `evaluate_districts*.py`, `inspect_horizons.py`, `verify_southern.py`는 운영 모델이 JointCurve이고 열 이름이 `gwangjin_*`라고 가정합니다. 다른 방식이나 `district_*` 이름의 모델을 처음 승격하는 PR에서 함께 정리합니다.
- 서비스에서 `reject_row`인 추가 피처의 값이 없는 행이 생기면 그 요청(구 전체 목록 포함)이 실패합니다. 승격 검사는 승격 시점의 값만 확인합니다.
