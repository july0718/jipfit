# 주변 생활시설 갱신 운영 안내

단지 상세의 **주변 생활시설**(가까운 대형마트·백화점, 종합병원, 공원과 1km 안 학원 수)은
`facilities.py`가 DB(`facility_marts`·`facility_hospitals`·`facility_parks`·`facility_academies`)에서
계산해 `complex_facilities.nearby`에 저장하고, API가 그 값을 읽어 보여 줍니다. 고정 `nearby_places.json`은
없습니다.

- **매월 1일 06:00 KST**: 생활시설 4개 출처를 갱신합니다. 기존 월간 시설 갱신과 같은 단계에서 돕니다.
- **매일 06:00 KST**: `complexes`의 좌표로 단지별 `complex_facilities.nearby`를 다시 계산합니다.
- **배포 직후**: 기존 단지의 `nearby`는 아직 NULL이므로 updater에서 `python facilities.py sync`를 **한 번** 실행합니다.

## 출처표

| 출처 (`facility_sources.source`) | 원자료 | 키 | 좌표와 정제 규칙 |
| :--- | :--- | :--- | :--- |
| `marts` | 서울 열린데이터광장 대규모점포 인허가 `LOCALDATA_082501` | `SEOUL_DATA_API_KEY` | `SALS_STTS_CD=01`(영업/정상)이고 `DTL_SALS_STTS_NM`이 영업개시전이 아닌 행. 준대규모점포·SSM/비마트 브랜드 제외, 저장업종이 대형마트·백화점이거나 대형마트·백화점 브랜드인 대규모점포만. 주소는 도로명→지번 순으로 네이버 지오코딩. 저장 열: 이름·`kind`(대형마트/백화점)·주소·위도·경도 |
| `hospitals` | 서울 열린데이터광장 병원 인허가 `LOCALDATA_010101` | `SEOUL_DATA_API_KEY` | `TRDSTATEGBN=01`(영업/정상)이고 `UPTAENM=종합병원`인 행만. 주소는 도로명→지번(사업장) 순으로 지오코딩. 저장 열: 이름·주소·위도·경도 |
| `parks` | 서울시 주요 공원 `SearchParkInfoService` | `SEOUL_DATA_API_KEY` | 면적 1만㎡ 이상, 원자료 좌표 우선(없으면 주소 지오코딩). 저장 열: 이름·면적·위도·경도. **전국도시공원 표준데이터(15012890)는 매달 받지 않습니다.** 씨앗 `parks.json`의 앞 293행(서울 표준데이터)은 그대로 두고, 뒤 120행(서울 주요 공원)만 받은 행으로 바꿔 합칩니다 |
| `academies` | 나이스 학원교습소정보 `acaInsTiInfo` (서울 `B10`) | `NEIS_API_KEY` | `ACA_INSTI_SC_NM=학원`, `REG_STTUS_NM=개원`, `REALM_SC_NM=입시.검정 및 보습`만. 원주소→괄호 제거 주소 순으로 지오코딩. **학원명은 저장하지 않고** 주소·좌표만 저장하며 1km 안 개수만 셉니다 |

- 정제 규칙은 `jipfit-model-lab/scripts/X8_amenity/build_x8_amenity.py`의 `prepare_*`와 같습니다.
- 사람이 확인한 공원 원자료 오류는 `backend/facilities_seed/park_exclusions.json`에 있습니다
  (답십리근린공원 `37.507396`, `127.0626512`는 계산에서 제외). 공원 씨앗 413행은 원본 그대로 보관하고 계산에는 412행을 씁니다.
- 주소 지오코딩 캐시는 `facility_geocode(address PK, latitude, longitude, status, checked_at)`입니다.
  X8 때 쌓은 5,241건(성공 5,171·실패 70)은 `backend/facilities_seed/geocode.json`에서 표가 비었을 때 한 번 적재합니다.
  - 성공한 주소는 다음 달에도 캐시를 재사용하고 네이버를 다시 호출하지 않습니다.
  - 새 주소만 네이버 지오코딩(`NAVER_MAPS_API_KEY_ID`·`NAVER_MAPS_API_KEY`)을 호출해 캐시에 기록합니다.
  - 실패한 주소는 **그 달에는 그 시설을 빼고, 다음 달에 다시 시도**합니다. 실패가 많아 받은 행이 저장된 행의 70% 미만이면 출처 전체를 거부하고 이전 자료를 유지합니다.
- 보호 규칙은 기존 시설 갱신과 같습니다. 이번 달에 이미 성공한 출처는 다시 받지 않고, 키가 없으면 건너뜁니다.
  요청이 실패하거나 받은 행이 저장된 행의 70% 미만이면 이전 자료를 유지하며 출처가 월간 재시도에 들어갑니다.
  요청 URL에는 키가 들어가므로 로그에는 출처명과 예외 종류만 남습니다.

## 수동 실행

저장소 루트(`compose.yaml`이 있는 곳)에서 실행합니다.

```powershell
# 1) 받은 행 수만 확인 (DB에 쓰지 않음). 공공 API와, 캐시에 없는 주소의 네이버 조회는 일어납니다.
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py refresh --dry-run

# 2) 실제로 받아서 교체하고, 바뀐 출처가 있으면 complex_facilities를 다시 계산
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py refresh

# 3) 저장된 원자료로 complex_facilities.nearby만 다시 계산 (네트워크·키 불필요)
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py sync
```

- `--dry-run`은 키가 없으면 그 출처를 건너뛴 것으로, 이미 이번 달에 받은 출처는 `already refreshed`로 보여 줍니다.
- 이번 달에 이미 성공한 출처를 일부러 다시 받으려면 `facility_sources.refreshed_month`를 비운 뒤 `refresh`를 실행합니다.
  ```sql
  UPDATE facility_sources SET refreshed_month = NULL WHERE source = 'marts';
  ```
- 새 주소 지오코딩은 실패해도 그 주소를 쓴 시설만 그 달에서 빠집니다. 일시적인 네트워크 오류로 출처 자체가 실패하면 이전 자료를 유지하고 월간 재시도에서 다시 받습니다.

## 배포 영향과 절차

**updater와 api만 다시 빌드합니다.** DB는 기존 자료를 바꾸지 않고 표·열만 추가하며, `ensure_schema()`가 api·updater 시작 때
`backend/db/metadata_refresh.sql`을 적용합니다. 별도 SQL을 손으로 실행할 필요는 없습니다.

- 추가 표: `facility_marts`, `facility_hospitals`, `facility_parks`, `facility_academies`, `facility_geocode`
- 추가 열·제약: `complex_facilities.nearby jsonb`, `facility_sources.source` CHECK에 생활시설 4개 출처
- 추가 씨앗: `backend/facilities_seed/{marts,hospitals,parks,academies,geocode}.json`, `park_exclusions.json`
- 삭제된 고정 파일: `backend/data/nearby_places.json`, `backend/build_nearby_places.py`, `backend/data/nearby_sources/`

```powershell
# 1) (평소처럼) 백업 후 api·updater 재빌드. web·tunnel·db는 건드리지 않습니다.
docker compose -f compose.yaml -f compose.pages.yaml --profile updates up -d --build --no-deps api updater

# 2) 배포 직후 한 번: 기존 단지의 nearby를 채웁니다. 하지 않으면 다음 일간 sync 전까지 nearby가 비어 보입니다.
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py sync
```

`sync`는 `complexes` 좌표와 저장된 시설 표만 읽어 `complex_facilities`를 다시 씁니다. 새 단지도 좌표가 생기면
그날 일간 `sync`에서 자동으로 `nearby`가 붙습니다. `refresh`는 매월 1일 자동으로 돌며, `updater` 재시작 시 빈
시설 표와 `facility_geocode`가 비어 있으면 씨앗을 먼저 적재합니다.

## 배포 뒤 확인 (읽기 전용)

```powershell
# 표·열이 추가됐는지
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name IN ('facility_marts','facility_hospitals','facility_parks','facility_academies','facility_geocode') ORDER BY 1;"
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT column_name, data_type FROM information_schema.columns WHERE table_name='complex_facilities' AND column_name='nearby';"

# 출처별 행 수·기준월 (씨앗만 있으면 refreshed_month가 NULL)
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT source, row_count, refreshed_month FROM facility_sources WHERE source IN ('marts','hospitals','parks','academies') ORDER BY source;"

# nearby가 채워진 단지 수 (배포 후 sync를 했으면 9,292개 안팎이어야 함)
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT count(*) AS total, count(*) FILTER (WHERE nearby IS NOT NULL) AS with_nearby FROM complex_facilities;"

# 한 단지의 값
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT complex_id, nearby->'mart'->>'name' AS mart, nearby->'hospital'->>'name' AS hospital, nearby->'park'->>'name' AS park, nearby->>'academy_count_1km' AS academies FROM complex_facilities WHERE complex_id = '서울특별시 강남구 대치동|1014-3|대치삼성';"

# 지오코딩 캐시 상태
docker compose -f compose.yaml -f compose.pages.yaml exec -T db psql -U jipfit -d jipfit -c "SELECT status, count(*) FROM facility_geocode GROUP BY status ORDER BY status;"
```

```powershell
# 예측 설명의 nearby 확인. area_group은 UI 또는 아래 읽기 전용 조회로 고릅니다.
# SELECT m.complex_id, m.area_group FROM model_inputs m
# WHERE m.month = (SELECT max(month) FROM model_inputs) ORDER BY m.count12 DESC NULLS LAST LIMIT 1;
$cid = '서울특별시 강남구 대치동|1014-3|대치삼성'
$group = 1
$r = Invoke-RestMethod ('http://127.0.0.1:8000/api/predict?complex_id=' + [uri]::EscapeDataString($cid) + '&area_group=' + $group)
$r.explanation.nearby | ConvertTo-Json -Depth 5
```

`explanation.nearby`에는 `mart`·`hospital`·`park`(각 `name`·`distance_m`·`latitude`·`longitude`), `academy_count_1km`,
`source`, `as_of`, `note`가 있어야 합니다. `as_of`는 생활시설 출처의 `refreshed_month` 중 가장 오래된 달이고,
씨앗만 있으면 `2026-12-17`입니다. 조회가 실패하거나 그 단지의 `nearby`가 NULL이면 `nearby`만 null이고 예측·설명은 계속 나옵니다.

## 관련 문서

- [operations-overview.md](operations-overview.md): 전체 일간·월간 흐름과 배포
- [backend/facilities_seed/README.md](../backend/facilities_seed/README.md): 시설 씨앗과 갱신 규칙
- 저장소 밖 `jipfit-prototype/주변시설-갱신-기획.md` (1~6절 고정본)
