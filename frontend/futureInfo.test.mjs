import assert from "node:assert/strict";
import test from "node:test";
import { FUTURE_INFO_NOTE, futureInfoRows, openingLabel } from "./futureInfo.mjs";

const base = { radius_m: 1000, note: FUTURE_INFO_NOTE,
  sources: { stations: "역 출처", projects: "정비사업 출처" }, as_of: { stations: "2026-11-30", projects: "2026-12-02" } };

test("the card is hidden without information or when every list is empty", () => {
  assert.equal(futureInfoRows(null), null);
  assert.equal(futureInfoRows(undefined), null);
  assert.equal(futureInfoRows({ ...base, stations: [], projects: [] }), null);
});

test("planned stations and approved projects read as facts with distance, schedule and source", () => {
  const rows = futureInfoRows({ ...base,
    stations: [{ line: "GTX-A", name: "삼성", status: "공사 중", opening: "2028-12", distance_m: 558 },
      { line: "GTX-C", name: "삼성", status: "실시계획 승인", opening: null, distance_m: 558 }],
    projects: [{ name: "대치우성1차(통합재건축)", stage: "사업시행인가 2022-09-08", households: 1332, distance_m: 539 }] });
  assert.equal(rows.radius, "1,000m");
  assert.deepEqual(rows.stations.map(s => [s.title, s.distance, s.detail]), [
    ["GTX-A 삼성역", "558m", "2028년 12월 개통 예정 · 공사 중"],
    ["GTX-C 삼성역", "558m", "개통 시기 미정 · 실시계획 승인"]]);
  assert.deepEqual(rows.projects.map(p => [p.title, p.distance, p.detail]),
    [["대치우성1차(통합재건축)", "539m", "1,332세대 · 사업시행인가 2022-09-08"]]);
  assert.equal(rows.note, "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다.");
  assert.deepEqual(rows.sources, ["역 출처", "정비사업 출처"]);
  assert.equal(rows.asOf, "역 2026-11-30 · 정비사업 2026-12-02");
});

test("only the sources of the lists shown are cited", () => {
  const rows = futureInfoRows({ ...base, stations: [],
    projects: [{ name: "역삼동(758,은하수,760)", stage: "관리처분인가 2022-10-31", households: 237, distance_m: 923 }] });
  assert.deepEqual(rows.stations, []);
  assert.deepEqual(rows.sources, ["정비사업 출처"]);
  assert.equal(rows.asOf, "정비사업 2026-12-02");
  assert.equal(openingLabel("2031-03"), "2031년 3월 개통 예정");
});
