# 1구간 반영 배포 절차 (초안, 2026-12-17)

- 대상: PR "1구간: 기간 묶음(단기 3·6 / 중기 1년), 예측 설명 화면(X5), X3 문장, 기간별 대상 행·A안 도구"가 `main`에 병합된 뒤.
- 모델은 바꾸지 않는다(W2_hl48 그대로, 승격 없음). 그래서 `joint_model.joblib`·설명 기준값·골든 파일을 다시 만들 필요가 없다.
- **실행은 사용자가 지시할 때만.** 05:30~07:30(KST)은 일간 갱신 시간이므로 피한다. 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행한다.

## 1. 무엇이 바뀌어 어떤 컨테이너가 필요한가

| 변경 | 쓰는 곳 | 재빌드 |
|---|---|---|
| `horizon_group` 경계(12개월 = 중기), 희소 행 `medium` 등급, X3 문장, 응답 `reference_help` | api(`main.py`·`inference.py`·`explain.py`·`complex_list.py`) | api |
| 기간 탭(단기 3·6개월 / 중기 1년), X5 "왜 이렇게 예상했나요?" | web(이 PC 화면), 공개 사이트(main 병합 뒤 GitHub Actions `deploy-pages.yml`) | web |
| 스냅샷의 묵은 기간 삭제를 면적군별로(`forecast_tracking.py`) | updater(`refresh.py`) | updater — **결정 필요**(아래) |

- updater: 새 규칙은 희소 면적군의 12·24개월 스냅샷 행을 지운다. 지금 운영 모델(W2_hl48, `min_count12 = 3`)은 희소 행에 예측을 내지 않으므로, 재빌드하지 않아도 결과가 달라지지 않는다. 그래서 **다음 모델 승격 때 함께 재빌드**하는 것을 권한다(이번에는 api·web만).

## 2. 명령

```powershell
.\operations\backup.ps1
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

(updater도 이번에 반영하기로 하면)

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

## 3. 배포 뒤 확인

1. 서비스 확인(이 PC):
   ```powershell
   docker compose exec api python verify_service.py http://web
   ```
2. 골든(오프라인은 12-17 확인 완료: 같은 산출물, 값 일치). 온라인:
   ```powershell
   docker compose exec api python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://127.0.0.1:8000
   ```
   (골든 검사는 `horizon_group`을 비교하지 않으므로 12개월이 `short`→`mid`로 바뀌어도 통과한다. 기준월 `as_of`가 2026-12라서 2027-01 월간 갱신 뒤에는 다시 기록해야 한다.)
3. `/api/predict` 응답(골든 정상 사례 단지 하나):
   - `forecasts[].horizon_group`: 3·6개월 `short`, 12개월 `mid`.
   - `confidence_tier`: 거래가 충분한 단지는 `high`.
   - `explanation.horizons[].sentences[0]`이 "1년 뒤 예상 변화율은 …%입니다."(12개월), 둘째 줄 "모델의 기준 예측은 …%입니다.", `explanation.note`가 X3 공통 주석, `explanation.reference_help`가 있음.
4. 공개 사이트: `main` 병합 뒤 GitHub Actions `deploy-pages.yml`이 끝나면
   ```powershell
   python operations\verify_public.py
   ```
5. 화면(공개 사이트와 `http://127.0.0.1:5173`): 상세 예측 카드에 "단기 3·6개월 / 중기 1년" 탭, "왜 이렇게 예상했나요?" 펼침에 X3 문장, 역·학교 거리는 "참고 정보"로 구분.

## 4. 되돌리기

api·web 이미지를 이전 커밋으로 다시 빌드한다(`git checkout <이전 main>` 뒤 2절의 api·web 명령). DB 스키마 변경은 없다.
