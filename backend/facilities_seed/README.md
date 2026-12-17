# 시설 자료와 갱신

updater가 공공자료를 DB에 갱신하고, 화면은 `/api/facilities`로 읽는다. 화면의 "자료 기준" 문구는 DB의 `facility_sources`다. 이 폴더의 JSON은 DB 표가 비어 있을 때 updater가 처음 적재하는 초기 사본(시드)이다.

| 항목 | 원자료 및 초기 좌표 사본 |
|---|---|
| 총세대수·총주차대수 | [서울시 공동주택 아파트 정보](https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do), [초기 CSV 사본](https://github.com/impelfin/python/blob/b25864db858bd824885bae025cbbd6fc08399ed2/dash/data/seoul_house.csv) |
| 역명·노선·좌표 | [서울 교통빅데이터플랫폼](https://t-data.seoul.go.kr/category/dataviewopenapi.do?data_id=1036), [초기 좌표 및 가공 방법](https://github.com/daehyub71/seoul-subway-insight/blob/main/docs/STATION_COORDS.md). 초기 자료는 2026년 6월 말까지 관측된 역 중 좌표가 있는 역을 포함한다. |
| 학교명·학교급·좌표 | [나이스 학교기본정보](https://open.neis.go.kr/), [서울 학교 좌표 사본](https://github.com/khuda-data/6th-ML-team4/blob/ffe02075089f3799c4ad1e29a002ffc051d47fa4/데이터/school.csv). 서울 소재 초·중·고만 포함한다. |
| 대형마트·백화점 | `marts.json` 91건. 서울 열린데이터광장 대규모점포 인허가 `LOCALDATA_082501` 중 영업/정상인 대형마트·백화점을 X8 `prepare_marts` 규칙으로 고른 뒤 네이버 지오코딩한 주소·좌표다. `kind`는 대형마트 또는 백화점이다. |
| 종합병원 | `hospitals.json` 59건. 서울 열린데이터광장 병원 인허가 `LOCALDATA_010101` 중 영업/정상 종합병원을 X8 `prepare_hospitals` 규칙으로 고른 뒤 지오코딩한 주소·좌표다. |
| 공원(1만㎡ 이상) | `parks.json` 413건. 공공데이터포털 전국도시공원정보표준데이터(15012890, 서울)와 서울시 주요 공원 `SearchParkInfoService`를 X8 `prepare_parks` 규칙으로 고른 원자료 좌표·면적이다. |
| 학원 | `academies.json` 8,469건. 나이스 학원교습소정보 중 서울·개원·입시·검정 및 보습을 X8 `prepare_academies` 규칙으로 골라 지오코딩한 주소·좌표다. 학원명은 저장하지 않는다. |
| 지오코딩 캐시 | `geocode.json` 5,241건(X8 2026-12-17 캐시, 성공 5,171·실패 70). `facility_geocode`가 비었을 때 적재한다. |

세대당 주차대수는 총주차대수 ÷ 세대수다. 법정동과 정규화한 단지명이 같고 좌표 차이가 350 m 이내인 일대일 후보만 연결한다. 거리 지표는 자료에 포함된 시설과 단지 좌표 사이의 직선거리다. 거리가 같으면 원자료에서 먼저 나온 시설을 고른다.

주변 생활시설은 `complex_facilities.nearby`에 단지마다 가장 가까운 마트·병원·공원의 이름·거리(m)·좌표와 1km 안 학원 수를 저장한다. 거리는 반지름 6,371,008.8 m의 하버사인 직선거리이고 단지 좌표는 `complexes` 표를 쓴다. 순서가 있는 카탈로그는 `seq`로 원자료 순서를 지키고, 거리가 같으면 먼저 나온 행을 고른다. 시드만 있는 자료의 기준일은 2026-12-17이다.

공원 413행은 원본 그대로 보관하고 계산에는 412행을 쓴다. `park_exclusions.json`의 답십리근린공원(37.507396, 127.0626512)은 서울 주요 공원 39번 좌표가 바로 앞 노량진공원과 위도가 일치하며 같은 파일의 표준데이터 답십리(37.57332011, 127.0638172)와 약 7km 떨어져 있어 사람이 확인해 제외했다. 좌표를 보정하지 않았다.

## 갱신

| 시점 | 하는 일 |
| :--- | :--- |
| updater 시작 | 비어 있는 표를 이 폴더의 사본으로 채우고, `complex_facilities`가 비었으면 한 번 계산한다 |
| 월간(1일, 검증 메타데이터 뒤·멸실 판정 앞) | 출처별 공공자료를 받아 통째로 교체한다. 그 달에 성공한 출처는 다시 받지 않는다 |
| 일간(마지막 단계) | 새 단지·좌표·주소 변경을 반영해 `complex_facilities`를 다시 계산한다 |

- 키는 `.env`의 `SEOUL_DATA_API_KEY`(공동주택 세대수·주차), `TDATA_SUBWAY_API_KEY`(역), `NEIS_API_KEY`(학교)다.
- 키가 없으면 그 출처는 저장된 자료를 유지한다. 요청이 실패하거나 받은 행이 저장된 행의 70% 미만이어도 유지하고, 월간 재시도에서 다시 받는다.
- 마트·병원·공원·학원은 `facility_marts`·`facility_hospitals`·`facility_parks`·`facility_academies`에 매달 갱신한다. 키는 `SEOUL_DATA_API_KEY`(마트·병원·공원)와 `NEIS_API_KEY`(학원), 주소 지오코딩은 `NAVER_MAPS_API_KEY_ID`·`NAVER_MAPS_API_KEY`다.
- 마트·병원·학원 주소는 `facility_geocode` 캐시를 먼저 보고 새 주소만 네이버 지오코딩으로 조회한다. 실패한 주소는 그 달에는 그 시설을 빼고 다음 달에 다시 시도한다.
- 공원은 서울시 주요 공원(`SearchParkInfoService`)만 매달 받는다. `parks.json`의 앞 `fixed_rows` 293행(전국도시공원 표준데이터 서울·1만㎡ 이상)은 씨앗 그대로 두고, 뒤 120행(서울 주요 공원)만 갱신해 합친다. 1만㎡ 미만과 좌표를 얻지 못한 공원은 제외한다.

바로 갱신할 때는 먼저 반영 없이 받은 행 수만 확인한다.

```powershell
docker compose -f compose.yaml -f compose.pages.yaml --profile updates exec updater python facilities.py refresh --dry-run
```

`--dry-run`을 빼면 반영한다. 원자료는 그대로 두고 다시 계산만 하려면 `refresh` 대신 `sync`를 쓴다.

## 역 개통일 (모델 실험용)

`station_openings.json`은 역별·노선별 개통일이며 역세권 피처(`feature_providers/stations.py`)가 씁니다. 전국도시철도역사정보 표준데이터에는 개통일 항목이 없어, 운영기관의 공식 개통 연혁으로 채우고 행마다 출처를 적습니다(`[역명, 노선, "YYYY-MM-DD", 출처]`, 이름은 `facility_stations`의 표기). 2026-11-29에 Gemini 조사 초안으로 `stations.json`의 610개 역·노선을 모두 채웠습니다. 2004년 이전 개통은 `1900-01-01`(24개월 신규 개통 피처에 걸리지 않는 대체값), 개통일을 찾지 못한 3개 노선(검암·계양·김포공항 경의선)은 같은 역 다른 노선의 최초 개통일로 대체했고 출처 칸에 그렇게 적었습니다. 서동탄(경부선) 2010-02-26은 자료마다 달라 확인이 더 필요합니다. 자동 적재는 없으며 표를 만들기 전에는 피처가 비어 있습니다.

```powershell
docker compose run --rm --no-deps updater python station_openings.py load
```

```powershell
docker compose run --rm --no-deps updater python station_openings.py report
```

`report`는 개통일이 없는 역·노선(피처에서 제외)과 역 목록에 없는 개통일 행을 보여 줍니다. 일부만 채우면 가장 가까운 역 거리가 실제보다 멀게 계산되므로, 대상 지역의 역을 모두 채운 뒤 실험에 씁니다.

## 신설·이전 학교

학교는 `facility_school_anchors`의 이름·학교급·도로명주소가 일치해야 갱신 대상이다. 학교가 새로 생기거나 옮기면 검증한 좌표를 넣은 뒤 반영한다.

```powershell
docker compose -f compose.yaml -f compose.pages.yaml exec db psql -U jipfit -d jipfit -c "INSERT INTO facility_school_anchors VALUES ('<학교명>', '초등학교', '<NEIS 도로명주소>', 37.5, 127.0);"
```

반영은 다음 월간 갱신 때 한다. 이번 달에 이미 학교를 갱신했다면 `facility_sources`의 `schools` 행에서 `refreshed_month`를 비운 뒤 `facilities.py refresh`를 실행한다.

```powershell
docker compose -f compose.yaml -f compose.pages.yaml exec db psql -U jipfit -d jipfit -c "UPDATE facility_sources SET refreshed_month = NULL WHERE source = 'schools';"
```
