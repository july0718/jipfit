import assert from "node:assert/strict";
import test from "node:test";
import { facilityPlaces, nearbyRows } from "./nearbyPlaces.mjs";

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
    existing.station, ...existing.schools, ["마트", "대형마트·백화점", 1234, 37.5, 127],
    ["병원", "종합병원", 1234, 37.5, 127], ["공원", "공원", 1234, 37.5, 127],
    ["삼성역", "개통 예정 GTX-A GTX-C", 1234, 37.5, 127]
  ]);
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
    [["삼성역", "개통 예정 GTX-A", 1234, 37.5, 127]]);
});
