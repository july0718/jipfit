# 2구간 반영 배포 절차 (2026-12-18 정리)

- 기준: `operations/release-period1.md`(1구간, PR #36 = main `cea0a91`). 운영 컨테이너 api·web·updater는 아직 이 시점 이미지다.
- **모델은 바꾸지 않는다.** W2_hl48 그대로(X8은 2-3 합격했으나 승격하지 않기로 결정, 12-18). `joint_model.joblib`·설명 기준값·골든 파일은 그대로다.
- **이 문서의 병합·push·PR·재빌드·확인은 모두 사용자가 직접 한다.** AI 세션은 각 브랜치에 커밋까지만 했다.
  - 05:30~07:30(KST) 일간 갱신 시간은 피한다.
  - 저장소 루트(`compose.yaml`이 있는 폴더, `jipfit`, 브랜치 `backend`)에서 실행한다.

## 0. 실을 것

| 내용 | 위치 | 상태 |
|---|---|---|
| D1 공급 공표일 기준 | `5028ba7` | main `3b24af2`(PR #37)에 들어감 |
| 학군 참고 정보 API·화면 | school-ref `d0d8d0d` | main `3b24af2`(PR #37)에 들어감 |
| 교수님 피드백 연결(`mid_top20`, 설명 끝 문장, 카드 아래 분석 한 줄) | **feedback-school `028bd55`** | 로컬 브랜치, 미병합 |
| 확정된 미래 정보(참고) 카드 | future-info `5a78da0` | amenity-map에 포함됨(따로 병합하지 않음) |
| 주변 생활시설 참고 정보 + 지도 표시(마트·백화점, 종합병원, 공원, 1km 안 학원 수, 개통 예정 역 마커) | amenity-map `beda30d`(future-info 위) | caution-1y에 포함됨(따로 병합하지 않음) |
| 1년 예측 주의 문구(단지 상세 카드·전체 기간 표·그래프·비교·목록·지도 툴팁) | caution-1y `006f537`(amenity-map 위) | w5d-h3에 포함됨(따로 병합하지 않음). 프론트 테스트 89건 통과, 빌드 성공 |
| W5d: 3개월 예측을 최근 1년 거래 2건 면적군까지 확대(6개월·1년은 그대로 3건 이상, 모델 파일 불변, 2건 행은 신뢰 중) | **w5d-h3 `e4c34d3`**(caution-1y 위) | 로컬 브랜치, 미병합. 백엔드 870건 중 실패 0(오류 21건은 backend만 연결한 컨테이너에서 compose.yaml·frontend 파일을 못 찾은 것, W5d 무관). 근거 model-lab reports/W5dg |

- feedback-school과 future-info는 `backend` `dbf8e16`에서, amenity-map은 future-info에서 시작했다. 백엔드 전체 테스트: feedback-school 865건, amenity-map 868건 실행 실패 0(건너뜀은 이 PC에 테스트용 PostgreSQL이 없어서인 47건 + 허용분). 프론트 테스트 82·88건 통과, 빌드 성공.
- main `3b24af2`의 Pages 배포는 이미 끝났다. 공개 사이트는 이 기능들을 표시하지 않는다(1절).

## 1. 공개 사이트(Pages)에 대해

- 공개 JSON(`export_public_json.py`)에는 `explanation`이 없다. 그래서 공개 사이트에서는 설명 문장, 학군 참고 정보, 분석 한 줄, 미래 정보 카드가 **나오지 않는다**(화면은 필드가 없으면 숨김).
- 이 기능들은 이 PC의 api를 거치는 화면(`http://127.0.0.1:5173`, 터널 주소)에만 나온다. 발표 시연은 이 화면으로 한다.

## 2. 병합 (사용자)

```powershell
git switch backend
git status
```

작업 트리가 깨끗한지 확인한 뒤:

```powershell
git merge --no-ff feedback-school -m "Merge feedback-school (학군 분석을 설명에 연결) into backend"
```

```powershell
git merge --no-ff w5d-h3 -m "Merge w5d-h3 (미래 정보 카드 + 주변 생활시설 + 1년 주의 문구 + W5d 3개월 확대) into backend"
```

두 번째 병합은 `backend/explain.py` **한 곳**에서 충돌한다(`git merge-tree feedback-school w5d-h3`로 확인, 프론트 파일과 W5d 파일은 자동 병합). 충돌 부분을 아래 세 줄로 바꾼다:

```python
        "school_reference": school,
        "future_info": future_info(row["complex_id"]),
        "nearby": nearby(row["complex_id"]),
```

- `school`은 feedback-school이 위에서 만든 변수다(`school_reference(row["complex_id"])` 결과). 다른 파일(`test_explain.py`, `ComplexDetail.jsx`, Dockerfile)은 자동 병합된다.

줄바꿈 설정 추가(이 PC는 `core.autocrlf=true`라 데이터 파일이 CRLF로 바뀌면 재생성 일치 테스트가 실패할 수 있다):

```powershell
Set-Content -Path .gitattributes -Value "backend/data/** text eol=lf"
```

```powershell
git add backend/explain.py .gitattributes
git commit --no-edit
```

병합 뒤 확인:

```powershell
git diff dbf8e16 --stat
python .github/scripts/backend_tests.py
```

- 기대: 실패 0. 이 PC에서는 DB 테스트 47건이 건너뛰어져 exit 1이 나는 것이 정상이며, CI 결과로 판단한다.

push와 PR:

```powershell
git push origin backend
gh pr create --base main --head backend --title "2구간: 학군 분석 연결 + 미래 정보 카드 + 주변 생활시설 + 1년 주의 문구 + W5d" --body "feedback-school 028bd55, future-info 5a78da0, amenity-map beda30d, caution-1y 006f537, w5d-h3 e4c34d3. 모델 파일 변경 없음(W2_hl48). W5d: 3개월 예측만 최근 1년 거래 2건 면적군까지 확대(model-lab reports/W5dg 6조건 통과)."
```

- CI `backend-tests`·`feature19-checks`가 통과하면 병합한다. 병합 뒤 `deploy-pages.yml`이 공개 사이트를 다시 만든다.

## 3. 무엇이 바뀌어 어떤 컨테이너가 필요한가

| 변경 | 쓰는 곳 | 재빌드 |
|---|---|---|
| `explanation.school_reference`(+ `mid_top20`), 설명 끝 학군 문장 | api | api |
| `explanation.future_info`(`future_info.py`, `data/future_info.json`) | api | api |
| `explanation.nearby`(`nearby_places.py`, `data/nearby_places.json`) | api | api |
| 학군 참고 정보 펼침, 분석 한 줄, 미래 정보 카드(`FutureInfo.jsx`), 주변 생활시설(`NearbyInfo.jsx`)과 지도 마커(`DistrictMap.jsx`) | web | web |
| 공급 지표 공표일 기준, 1구간 보류분(`forecast_tracking.py`) | updater | updater(사용자 결정: 함께 재빌드) |

- updater 재빌드는 예측값을 바꾸지 않는다(W2_hl48에는 공급 피처가 없다). 실험·승격 도구가 새 공표일 규칙을 쓰게 하려는 것이다. DB 행을 다시 모을 필요는 없다.

## 4. 재빌드 명령 (사용자)

```powershell
.\operations\backup.ps1
```

배포 전 예측값 저장(배포 뒤 5-5와 비교):

```powershell
$cases = @(@{c='서울특별시 광진구 구의동|587-6|강변스카이타워';a=20}, @{c='서울특별시 서대문구 영천동|100|독립문삼호';a=85}, @{c='서울특별시 강남구 대치동|1014-3|대치삼성';a=60}, @{c='서울특별시 강남구 대치동|1030|대치르엘';a=85})
$before = foreach ($x in $cases) { (Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($x.c))&area_group=$($x.a)").forecasts | ConvertTo-Json -Compress }
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --wait api web
```

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps updater
```

- db·tunnel은 건드리지 않는다(`--no-deps`, 대상 서비스만 지정).

## 5. 배포 뒤 확인 (사용자)

1. 서비스:
   ```powershell
   docker compose exec api python verify_service.py http://web
   ```
2. 예측값이 그대로인지(골든). 기준월 `as_of` 2026-12, 2027-01 월간 갱신 전에만 유효:
   ```powershell
   docker compose exec api python -m model_lab.check_golden --artifact joint_model.joblib --base-url http://127.0.0.1:8000
   ```
3. 새 필드 확인용 함수:
   ```powershell
   function Get-Explain($c, $a) { (Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($c))&area_group=$a").explanation }
   ```

   | 단지(면적군) | 확인할 것 |
   |---|---|
   | `서울특별시 강남구 대치동\|1014-3\|대치삼성` (60) | `school_reference.mid_top20 = True`. 각 기간 `sentences` 마지막 줄이 "이 단지 주변 학군은 서울 상위권입니다. …"(요인이 모두 작은 기간은 그 줄이 없다). `future_info.projects` 1건(역삼동(758,은하수,760), 923m), `stations` 0건. `nearby`에 마트·병원·공원과 1km 안 학원 수가 있음 |
   | `서울특별시 강남구 대치동\|1030\|대치르엘` (85) | `future_info.stations` 2건(GTX-A·GTX-C 삼성, 814m), `projects` 3건, `note` "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다." `nearby`: 현대백화점 무역센터점 876m, 강남세브란스병원 1,845m, 한티근린공원 723m, 학원 795곳 |
   | `서울특별시 강동구 강일동\|114\|강동리버스트4단지` (50) | `mid_top20 = False`, 학군 문장 없음. `future_info`의 두 목록이 비어 있음 → 화면에서 카드 숨김 |
   | `서울특별시 동작구 사당동\|1008-1\|스타팰리스이수` (20) | `school_reference = $null`, 예측·설명은 정상 |

   ```powershell
   $e = Get-Explain '서울특별시 강남구 대치동|1014-3|대치삼성' 60; $e.school_reference.mid_top20; $e.horizons | % { $_.sentences[-1] }; $e.future_info | ConvertTo-Json -Depth 4
   ```
4. 화면(`http://127.0.0.1:5173`, 대치삼성 → 상세 예측 카드):
   - "학군 참고 정보" 펼침 아래에 분석 한 줄("같은 구 안에서 학군 상위 단지는 가격이 27~37% 높았지만, …").
   - "확정된 미래 정보(참고)" 카드. 강동리버스트4단지에서는 카드가 없음.
   - 주변 생활시설 행(대치삼성: 롯데백화점 강남점 451m, 강남세브란스병원 1,138m, 한티근린공원 359m, 1km 안 학원 947곳)과 "예측에 쓰지 않은 참고 정보" 문구.
   - 지도: 단지를 고르면 기존 역·학교 마커에 더해 마트·병원·공원 마커가 나오고, 대치르엘에서는 개통 예정 역이 "예정"으로 구분돼 보인다.
5. 배포 전 예측값과 비교(출력이 없으면 같다):
   ```powershell
   $after = foreach ($x in $cases) { (Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($x.c))&area_group=$($x.a)").forecasts | ConvertTo-Json -Compress }
   Compare-Object $before $after
   ```
6. W5d(거래 2건 면적군 3개월 예측). 거래 2건 행은 **배포 뒤 첫 일간 갱신(06:00)이 입력을 다시 만든 뒤**에 생긴다. 그 뒤 DB 읽기 전용으로:
   ```powershell
   docker compose exec db psql -U postgres -d jipfit -c "SELECT count(*) AS rows2, count(DISTINCT complex_id) AS complexes FROM model_inputs WHERE month=(SELECT max(month) FROM model_inputs) AND count12=2"
   ```
   - 기대: 수백~천여 행(2026-11 패널 기준 W5d 대상 1,322행). 사용자·DB 이름이 다르면 `.env`의 값으로 바꾼다.
   - 그중 한 행을 골라 API 확인: `forecasts`에 `months` 3만 있고 6·12가 없으며 `confidence_tier`가 `medium`.
   ```powershell
   $r = docker compose exec db psql -U postgres -d jipfit -At -F '|' -c "SELECT complex_id, area_group FROM model_inputs WHERE month=(SELECT max(month) FROM model_inputs) AND count12=2 LIMIT 1"
   $c = ($r -split '\|')[0..2] -join '|'; $a = ($r -split '\|')[3]
   $p = Invoke-RestMethod "http://127.0.0.1:8000/api/predict?complex_id=$([uri]::EscapeDataString($c))&area_group=$a"; $p.confidence_tier; $p.forecasts | Select-Object months, return_percent
   ```
7. 공개 사이트(main 병합 뒤 `deploy-pages.yml` 완료 후):
   ```powershell
   python operations\verify_public.py
   ```

## 6. 되돌리기

- api·web·updater 이미지를 이전 커밋으로 다시 빌드한다. `git checkout cea0a91`(현재 운영 이미지 기준) 뒤 4절의 재빌드 명령을 쓰고, 끝나면 `git switch backend`.
- DB 스키마·운영 DB 변경은 없다. W5d만 되돌리려면 `backend/inference.py`의 `SERVING_H3_MIN_COUNT12`를 3으로 바꿔 api·updater를 다시 빌드한다(다음 갱신에서 거래 2건 행이 빠진다).
