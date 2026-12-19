import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  FACILITY_BASIS,
  FACILITY_CATEGORIES,
  SCHOOL_ASSIGNMENT_NOTE,
  academyCountLabel,
  activeFacilityCategory,
  facilityCategories,
  facilityMarker,
  facilityPlaces,
  facilitySourceText,
  nearbyFacilityRows,
  nearbyRows,
  seoulDate
} from "./nearbyPlaces.mjs";

const point = { latitude: 37.5, longitude: 127, distance_m: 1234 };
const station = { ...point, name: "삼성", line: "GTX-A" };

test("nearby rows and markers preserve existing places and count academies only", () => {
  const nearby = { mart: { ...point, name: "마트" }, hospital: { ...point, name: "병원" },
    park: { ...point, name: "공원" }, academy_count_1km: 12 };
  assert.deepEqual(nearbyRows(nearby), [
    ["가까운 대형마트·백화점", "마트 · 1,234 m"], ["가까운 종합병원", "병원 · 1,234 m"],
    ["가까운 공원", "공원 · 1,234 m"], ["1km 안 학원", "12곳"]
  ]);
  const existing = { station: ["한티", "수인분당선", 50, 37.5, 127], schools: [["초교", "초", 100, 37.5, 127]] };
  const future_info = { stations: [station, { ...station, line: "GTX-C" }] };
  assert.deepEqual(facilityPlaces(existing, { nearby, future_info }), [
    [...existing.station, "station"], [...existing.schools[0], "school"],
    ["마트", "대형마트·백화점", 1234, 37.5, 127, "mart"],
    ["병원", "종합병원", 1234, 37.5, 127, "hospital"], ["공원", "공원", 1234, 37.5, 127, "park"],
    ["삼성역", "개통 예정 GTX-A GTX-C", 1234, 37.5, 127, "planned"]
  ]);
  const markers = facilityPlaces(existing, { nearby, future_info }).map(facilityMarker);
  assert.deepEqual(markers.map(m => [m.label, m.distance]).slice(0, 3),
    [["한티역", "50m"], ["초교", "100m"], ["마트", "1,234m"]]);
  assert.equal(markers[0].title, "한티역 · 수인분당선 · 50m");
  assert.equal(new Set(markers.map(m => m.src)).size, 6, "every kind has its own picture");
  const shape = m => decodeURIComponent(m.src).match(/<(circle|path|rect)/)[1];
  assert.deepEqual(markers.map(shape), ["circle", "path", "rect", "rect", "rect", "circle"]);
});

test("zero academies and absent facilities", () => {
  const nearby = { mart: null, hospital: null, park: null, academy_count_1km: 0 };
  assert.deepEqual(nearbyRows(nearby).map(row => row[1]), ["정보 없음", "정보 없음", "정보 없음", "0곳"]);
  assert.deepEqual(facilityPlaces(null, { nearby }), []);
});

test("null snapshot and older station data without coordinates", () => {
  assert.deepEqual(nearbyRows(null), []);
  assert.deepEqual(facilityPlaces(null, null), []);
  assert.deepEqual(facilityPlaces(null, { nearby: null, future_info: { stations: [{ name: "삼성" }, station] } }),
    [["삼성역", "개통 예정 GTX-A", 1234, 37.5, 127, "planned"]]);
});

// B-5: 입지·학군 탭 시설 영역
const CUTOFF = "2026-12-19";
const STATION_SOURCE = "서울 교통빅데이터플랫폼 지하철역 좌표정보 · 조회 2026-12-17";
const SCHOOL_SOURCE = "나이스 서울 학교 명부 · 기존 도로명주소 일치 좌표 · 조회 2026-12-17";
const NEARBY_SOURCE = "서울 열린데이터광장 대규모점포·병원 인허가 및 주요 공원, 공공데이터포털 전국도시공원정보표준데이터(서울 1만㎡ 이상), 나이스 학원교습소정보(입시·검정 및 보습 학원)";
const facilityFixture = {
  station: ["한티", "수인분당선", 124, 37.5, 127],
  schools: [
    ["서울한티초등학교", "초등학교", 242, 37.5, 127],
    ["한티중학교", "중학교", 410, 37.5, 127],
    ["한티고등학교", "고등학교", 620, 37.5, 127]
  ]
};
const sourceFixture = [STATION_SOURCE, SCHOOL_SOURCE, NEARBY_SOURCE];
const nearbyFixture = {
  mart: { ...point, name: "이마트" }, hospital: { ...point, name: "삼성서울병원" },
  park: { ...point, name: "매봉산공원" }, academy_count_1km: 1024,
  source: NEARBY_SOURCE, as_of: "2026-12-17", note: "예측에 쓰지 않은 참고 정보"
};
const futureFixture = {
  radius_m: 1000,
  note: "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다.",
  sources: {
    stations: "국토교통부·국가철도공단·서울시 실시계획 승인 고시 등(개통 예정 역 자료 기준일 2026-11-30)",
    projects: "정비사업 출처"
  },
  as_of: { stations: "2026-11-30", projects: "2026-12-02" },
  stations: [{ line: "GTX-A", name: "삼성", status: "공사 중", opening: "2028-12", distance_m: 558 }],
  projects: [{ name: "대치우성1차(통합재건축)", stage: "사업시행인가 2022-09-08", households: 1332, distance_m: 539 }]
};
const fixtureCategories = () => facilityCategories({
  facilities: facilityFixture, sources: sourceFixture, nearby: nearbyFixture,
  futureInfo: futureFixture, cutoff: CUTOFF
});

function load(file) {
  const { outputFiles } = buildSync({ entryPoints: [import.meta.dirname + "/" + file], bundle: true,
    write: false, platform: "node", external: ["react"] });
  const module = { exports: {} };
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const tabLabels = html => [...html.matchAll(/role="tab"[^>]*>([^<]+)<\/button>/g)].map(match => match[1]);

test("facility chips keep the fixed order and each row reads facility name then distance and kind", () => {
  assert.deepEqual(FACILITY_CATEGORIES, [
    { key: "subway", label: "지하철" }, { key: "school", label: "학교" },
    { key: "living", label: "편의·의료" }, { key: "planned", label: "개통 예정" }
  ]);
  assert.equal(FACILITY_BASIS, "종류별 가장 가까운 곳 · 직선거리 기준");
  assert.equal(SCHOOL_ASSIGNMENT_NOTE, "배정 학교는 별도로 확인하세요.");

  const categories = fixtureCategories();
  assert.deepEqual(categories.map(category => [category.key, category.label]),
    [["subway", "지하철"], ["school", "학교"], ["living", "편의·의료"], ["planned", "개통 예정"]]);
  const byKey = Object.fromEntries(categories.map(category => [category.key, category]));

  assert.deepEqual(byKey.subway.rows, [
    { key: "station", name: "한티역", kind: "수인분당선", distance: "124m", meta: "124m · 수인분당선" }]);
  assert.deepEqual(byKey.subway.sources, [STATION_SOURCE]);
  assert.deepEqual(byKey.school.rows, [
    { key: "school:초등학교", name: "서울한티초등학교", kind: "초등학교", distance: "242m", meta: "242m · 초등학교" },
    { key: "school:중학교", name: "한티중학교", kind: "중학교", distance: "410m", meta: "410m · 중학교" },
    { key: "school:고등학교", name: "한티고등학교", kind: "고등학교", distance: "620m", meta: "620m · 고등학교" }]);
  assert.deepEqual(byKey.school.sources, [SCHOOL_SOURCE]);
  assert.deepEqual(byKey.living.rows, [
    { key: "mart", name: "이마트", kind: "대형마트·백화점", distance: "1,234m", meta: "1,234m · 대형마트·백화점" },
    { key: "hospital", name: "삼성서울병원", kind: "종합병원", distance: "1,234m", meta: "1,234m · 종합병원" },
    { key: "park", name: "매봉산공원", kind: "공원", distance: "1,234m", meta: "1,234m · 공원" }]);
  assert.equal(byKey.living.academy, "1km 안 학원 1,024곳");
  assert.deepEqual(byKey.living.sources, [NEARBY_SOURCE]);
  assert.equal(byKey.living.asOf, "2026-12-17");
  assert.deepEqual(byKey.planned.rows, [{
    key: "planned:0:GTX-A|삼성", name: "GTX-A 삼성역", kind: "개통 예정", distance: "558m",
    meta: "558m · 개통 예정", detail: "2028년 12월 개통 예정 · 공사 중" }]);
  assert.equal(byKey.planned.note, futureFixture.note);
  assert.deepEqual(byKey.planned.sources, [futureFixture.sources.stations]);
  assert.equal(byKey.planned.asOf, "2026-11-30");
});

test("1km is used only for the academy count and sources and dates are kept", () => {
  const categories = fixtureCategories();
  const serialized = JSON.stringify(categories.map(({ key, label, rows, academy, note }) =>
    ({ key, label, rows, academy, note })));
  assert.equal((serialized.match(/1km/g) || []).length, 1);
  assert.doesNotMatch(serialized, /1,000m|반경/);
  assert.equal(categories.find(category => category.key === "living").academy, "1km 안 학원 1,024곳");
  assert.equal(academyCountLabel({ academy_count_1km: 0 }), "1km 안 학원 0곳");
  assert.equal(academyCountLabel({ academy_count_1km: null }), null);
  assert.equal(academyCountLabel({}), null);
  assert.equal(facilitySourceText(categories.find(category => category.key === "living")),
    "출처 " + NEARBY_SOURCE + " · 기준일 2026-12-17");
  assert.equal(facilitySourceText(categories.find(category => category.key === "subway")),
    "출처 " + STATION_SOURCE);
  assert.equal(facilitySourceText(categories.find(category => category.key === "planned")),
    "출처 " + futureFixture.sources.stations + " · 기준일 2026-11-30");
});

test("only categories with data exist and the first available category is active by default", () => {
  assert.deepEqual(facilityCategories({ cutoff: CUTOFF }), []);
  assert.equal(activeFacilityCategory([], null), null);
  assert.deepEqual(nearbyFacilityRows(null), []);
  assert.equal(facilitySourceText({}), "");

  const onlySchool = facilityCategories({
    facilities: { schools: facilityFixture.schools }, sources: [SCHOOL_SOURCE], cutoff: CUTOFF
  });
  assert.deepEqual(onlySchool.map(category => category.key), ["school"]);
  assert.equal(activeFacilityCategory(onlySchool, null).key, "school");
  assert.equal(activeFacilityCategory(onlySchool, "subway").key, "school");
  assert.equal(activeFacilityCategory(onlySchool, "school").key, "school");

  const onlyAcademy = facilityCategories({
    nearby: { mart: null, hospital: null, park: null, academy_count_1km: 0 }, cutoff: CUTOFF
  });
  assert.deepEqual(onlyAcademy.map(category => category.key), ["living"]);
  assert.deepEqual(onlyAcademy[0].rows, []);
  assert.equal(onlyAcademy[0].academy, "1km 안 학원 0곳");

  const partial = facilityCategories({
    nearby: { mart: null, hospital: { name: "병원" }, park: { ...point, name: "공원" }, academy_count_1km: null },
    cutoff: CUTOFF
  });
  assert.deepEqual(partial.map(category => category.key), ["living"]);
  assert.deepEqual(partial[0].rows.map(row => row.name), ["공원"]);
  assert.equal(partial[0].academy, undefined);

  // Approved reconstruction projects are not a facility chip; only planned stations are.
  const projectsOnly = facilityCategories({
    futureInfo: { ...futureFixture, stations: [] }, cutoff: CUTOFF
  });
  assert.deepEqual(projectsOnly, []);

  // A source after the reference date, or no matching source at all, does not make a chip.
  assert.deepEqual(facilityCategories({
    facilities: facilityFixture, sources: ["지하철역 좌표정보 2027-01-01"], cutoff: CUTOFF
  }), []);
  assert.deepEqual(facilityCategories({
    facilities: facilityFixture, sources: [SCHOOL_SOURCE], cutoff: CUTOFF
  }).map(category => category.key), ["school"]);
  assert.deepEqual(facilityCategories({
    facilities: { station: facilityFixture.station, schools: [{ name: "미확인중학교", level: "중학교", distance: 10 }] },
    sources: [STATION_SOURCE], cutoff: CUTOFF
  }).map(category => category.key), ["subway"]);
});

test("reference date follows the Seoul calendar day", () => {
  assert.equal(seoulDate(new Date("2026-12-19T14:59:00Z")), "2026-12-19");
  assert.equal(seoulDate(new Date("2026-12-19T15:00:00Z")), "2026-12-20");
});

test("NearbyInfo keeps its info prop and lists facility name on the left, distance and kind on the right", () => {
  const { NearbyInfo } = load("NearbyInfo.jsx");
  const html = render(NearbyInfo, { info: nearbyFixture });
  assert.equal((html.match(/class="facility-row"/g) || []).length, 3);
  assert.match(html, /<span class="facility-name">이마트<\/span>/);
  assert.match(html, /<span class="facility-meta">1,234m · 대형마트·백화점<\/span>/);
  assert.ok(html.indexOf('facility-name">이마트') < html.indexOf('facility-meta">1,234m · 대형마트·백화점'));
  assert.match(html, /facility-academy">1km 안 학원 1,024곳</);
  assert.match(html, /종류별 가장 가까운 곳 · 직선거리 기준/);
  assert.match(html, /예측에 쓰지 않은 참고 정보/);
  assert.match(html, /출처 서울 열린데이터광장/);
  assert.match(html, /기준일 2026-12-17/);
  assert.doesNotMatch(html, /가까운 대형마트|정보 없음/);
  assert.equal(render(NearbyInfo, { info: null }), "");
  assert.equal(render(NearbyInfo, { info: { mart: null, hospital: null, park: null, academy_count_1km: null } }), "");
});

test("FacilityDirectory opens on the first available chip with only that category's rows", () => {
  const { FacilityDirectory } = load("NearbyInfo.jsx");
  const html = render(FacilityDirectory, {
    complex: { facilities: facilityFixture, facility_sources: sourceFixture },
    nearby: nearbyFixture, futureInfo: futureFixture, cutoff: CUTOFF
  });
  assert.deepEqual(tabLabels(html), ["지하철", "학교", "편의·의료", "개통 예정"]);
  assert.equal((html.match(/aria-selected="true"/g) || []).length, 1);
  assert.match(html, /aria-selected="true"[^>]*>지하철<\/button>/);
  assert.match(html, /<span class="facility-name">한티역<\/span>/);
  assert.match(html, /<span class="facility-meta">124m · 수인분당선<\/span>/);
  assert.doesNotMatch(html, /서울한티초등학교|이마트|GTX-A 삼성역/);
  assert.equal((html.match(/종류별 가장 가까운 곳 · 직선거리 기준/g) || []).length, 1);
  assert.match(html, /예측에 쓰지 않은 참고 정보/);
  assert.match(html, /배정 학교는 별도로 확인하세요\./);
  assert.match(html, /출처 서울 교통빅데이터플랫폼 지하철역 좌표정보/);
  assert.doesNotMatch(html, /1km|1,000m|반경/);
});

test("FacilityDirectory hides empty chips and keeps 1km only on the living panel", () => {
  const { FacilityDirectory } = load("NearbyInfo.jsx");
  const living = render(FacilityDirectory, { complex: {}, nearby: nearbyFixture, cutoff: CUTOFF });
  assert.deepEqual(tabLabels(living), ["편의·의료"]);
  assert.match(living, /aria-selected="true"[^>]*>편의·의료<\/button>/);
  assert.match(living, /<span class="facility-name">이마트<\/span>/);
  assert.match(living, /<span class="facility-meta">1,234m · 대형마트·백화점<\/span>/);
  assert.match(living, /1km 안 학원 1,024곳/);
  assert.equal((living.match(/종류별 가장 가까운 곳 · 직선거리 기준/g) || []).length, 1);
  assert.match(living, /기준일 2026-12-17/);
  assert.doesNotMatch(living, /서울한티초등학교|한티역|GTX-A 삼성역/);

  const planned = render(FacilityDirectory, { complex: {}, futureInfo: futureFixture, cutoff: CUTOFF });
  assert.deepEqual(tabLabels(planned), ["개통 예정"]);
  assert.match(planned, /aria-selected="true"[^>]*>개통 예정<\/button>/);
  assert.match(planned, /<span class="facility-name">GTX-A 삼성역<\/span>/);
  assert.match(planned, /<span class="facility-meta">558m · 개통 예정<\/span>/);
  assert.match(planned, /2028년 12월 개통 예정 · 공사 중/);
  assert.match(planned, /예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다\./);
  assert.match(planned, /기준일 2026-11-30/);
  assert.doesNotMatch(planned, /1,000m|1km|반경|대치우성/);

  const school = render(FacilityDirectory, {
    complex: { facilities: { schools: facilityFixture.schools }, facility_sources: [SCHOOL_SOURCE] }, cutoff: CUTOFF
  });
  assert.deepEqual(tabLabels(school), ["학교"]);
  assert.match(school, /aria-selected="true"[^>]*>학교<\/button>/);
  assert.match(school, /<span class="facility-name">서울한티초등학교<\/span>/);
  assert.match(school, /<span class="facility-meta">242m · 초등학교<\/span>/);
  assert.match(school, /배정 학교는 별도로 확인하세요\./);

  assert.equal(render(FacilityDirectory, { complex: {}, cutoff: CUTOFF }), "");
  assert.equal(render(FacilityDirectory, {
    complex: { facilities: { station: ["한티", "수인분당선", 124] }, facility_sources: [] }, cutoff: CUTOFF
  }), "");
});

test("FutureInfo keeps its notes and does not claim a 1km radius for planned stations or projects", () => {
  const { FutureInfo } = load("FutureInfo.jsx");
  const html = render(FutureInfo, { info: futureFixture });
  assert.match(html, /<strong>개통 예정 역<\/strong>/);
  assert.match(html, /<strong>승인된 재건축·재개발 사업<\/strong>/);
  assert.match(html, /GTX-A 삼성역 · 558m/);
  assert.match(html, /2028년 12월 개통 예정 · 공사 중/);
  assert.match(html, /대치우성1차\(통합재건축\) · 539m/);
  assert.match(html, /예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다\./);
  assert.ok(html.includes(futureFixture.sources.stations));
  assert.match(html, /정비사업 출처/);
  assert.doesNotMatch(html, /1,000m|1km|반경/);
  assert.equal(render(FutureInfo, { info: null }), "");
});
