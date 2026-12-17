# 주변 생활시설

2026-12-17 기준 jipfit-model-lab/scripts/X8_amenity/data의 좌표 확보분에서 발췌했다.
backend에서 `python build_nearby_places.py`를 실행하면 future_info_sources/complexes.csv의 단지 좌표를 기준으로 직선거리를 다시 계산한다.

- marts.csv ← marts_geocoded.csv 91건. 서울 열린데이터광장 대규모점포 인허가 LOCALDATA_082501 중 대형마트·백화점
- hospitals.csv ← hospitals_geocoded.csv 59건. 서울 열린데이터광장 병원 인허가 LOCALDATA_010101 중 종합병원
- parks.csv ← parks_10k_coords.csv 413건. 공공데이터포털 전국도시공원정보표준데이터 15012890 중 park_id가 11로 시작하는 서울 공원과 서울시 주요 공원 SearchParkInfoService(seoul_major). 면적 1만㎡ 이상
- academies.csv ← academies_geocoded.csv 8,469건. 나이스 acaInsTiInfo 서울 개원 학원 중 입시·검정 및 보습 분야. 같은 좌표의 학원도 각각 집계한다.

공원은 원자료 좌표, 나머지는 기존 네이버 지오코딩 좌표다. 위도·경도 및 학원을 제외한 시설명만 보관한다.

공원 413행은 원본 그대로 보관하고 계산에는 412행을 쓴다. seoul_major 39 답십리근린공원(37.507396, 127.0626512)은 바로 앞 노량진공원과 위도가 일치하며 같은 파일의 std 11230-00018 답십리(37.57332011, 127.0638172)와 약 7km 떨어져 있어 제외했다. 좌표를 보정하지 않았다.
