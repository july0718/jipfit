-- Opening dates under the spellings of the operating facility_stations catalog.
-- The seed (station_openings.json) follows the bundled stations.json names. Each row below copies the date and
-- source of the same station already in facility_station_openings; no new date is introduced.
-- Run after every "station_openings.py load", which replaces the whole table. Safe to run repeatedly.

INSERT INTO facility_station_openings (name, line, opened_on, source)
SELECT name, '경의중앙선', opened_on, source || ' (표기 별칭: 경의선)'
FROM facility_station_openings WHERE line = '경의선'
ON CONFLICT (name, line) DO NOTHING;

INSERT INTO facility_station_openings (name, line, opened_on, source)
SELECT name, '9호선', opened_on, source || ' (표기 별칭: 9호선2~3단계)'
FROM facility_station_openings WHERE line = '9호선2~3단계'
ON CONFLICT (name, line) DO NOTHING;

-- Renamed stations, GTX-A under its catalog line name, and the 별내선 stations (opened together on one day).
INSERT INTO facility_station_openings (name, line, opened_on, source)
SELECT a.new_name, a.new_line, o.opened_on, o.source || ' (표기 별칭: ' || o.name || ' ' || o.line || ')'
FROM (VALUES
    ('뚝섬유원지', '7호선', '자양', '7호선'),
    ('지제', '경부선', '평택지제', '경부선'),
    ('화전', '경의중앙선', '한국항공대', '경의선'),
    ('수서', '수도권광역급행철도', '수서', 'GTX-A'),
    ('연신내', '수도권광역급행철도', '연신내', 'GTX-A'),
    ('서울', '수도권광역급행철도', '서울역', 'GTX-A'),
    ('장자호수공원', '별내선', '장자호수공원', '8호선'),
    ('구리', '별내선', '구리', '8호선'),
    ('별내', '별내선', '별내', '8호선'),
    ('다산', '별내선', '별내', '8호선'),
    ('동구릉', '별내선', '별내', '8호선')
) AS a(new_name, new_line, old_name, old_line)
JOIN facility_station_openings o ON o.name = a.old_name AND o.line = a.old_line
ON CONFLICT (name, line) DO NOTHING;
