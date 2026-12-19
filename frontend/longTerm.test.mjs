import test from "node:test";
import assert from "node:assert/strict";
import { buildingAge, officialSchedules, scenario, verifiedDistance } from "./longTerm.mjs";

const cutoff = "2026-12-19";

test("연식은 단지와 출처, 기준일이 확인된 단일 준공 기록만 사용한다", () => {
  const row = { complex_id: "A", built: 2001, as_of: "2026-05-01", source: "합성" };
  assert.deepEqual(buildingAge([row], "A", cutoff), { ...row, current: 25, five: 30, ten: 35 });
  for (const rows of [[], [row, row], [{ ...row, source: "" }], [{ ...row, built: 2027 }],
    [{ ...row, complex_id: "B" }], [{ ...row, as_of: "2026-12-20" }]]) {
    assert.equal(buildingAge(rows, "A", cutoff), null);
  }
});

test("확인일 이후 변경은 제외하고 최신 일정의 취소와 상충은 이전 예정으로 복구하지 않는다", () => {
  const row = { project_id: "A", official: true, source: "합성", region: "광진구", published: "2026-01-01",
    checked: cutoff, status: "scheduled", month: "2028-03", units: 100 };
  const changed = { ...row, changed: "2026-10-01", month: "2028-06" };
  const cancelled = { ...changed, changed: "2026-12-01", status: "cancelled" };
  const current = rows => officialSchedules(rows, "광진구", cutoff);
  assert.deepEqual(current([changed, row, { ...cancelled, changed: "2026-12-20" }]), [changed]);
  assert.deepEqual(current([changed, row, cancelled]), [
    { project_id: "A", status: "cancelled", source: "합성", checked: cutoff }
  ]);
  for (const rows of [[], [row, changed, changed], [row, { ...changed, units: 0 }],
    [{ ...row, region: "다른 구" }], [{ ...row, official: false }], [{ ...row, checked: "2027-01-01" }]]) {
    assert.deepEqual(current(rows), []);
  }
});

test("직접 입력은 두 시점에만 복리 적용하고 계산 정밀도를 유지한다", () => {
  assert.deepEqual(scenario("10000", "0"), { principal: 10000, rate: 0, three: 10000, five: 10000 });
  const result = scenario(10000, -10);
  assert.ok(Math.abs(result.three - 7290) < 1e-9);
  assert.ok(Math.abs(result.five - 5904.9) < 1e-9);
  assert.equal(scenario(102.35, 2.75).five, 102.35 * 1.0275 ** 5);
  assert.deepEqual(scenario(10000, -100), { principal: 10000, rate: -100, three: 0, five: 0 });
});

test("결측과 범위 초과를 거부한다", () => {
  for (const invalid of [null, undefined, NaN, Infinity, -Infinity, "", " ", "0x11", "1e-999", false]) {
    assert.ok(scenario(invalid, 10).error);
    assert.ok(scenario(10000, invalid).error);
  }
  for (const args of [[0, 0], [-1, 0], [1, -100.01], [10000, 1e100], [1e308, 100]]) {
    assert.ok(scenario(...args).error);
  }
});

test("시설 종류와 자료 기준일이 확인된 거리만 제공한다", () => {
  const row = ["학교명", "초등학교", 120];
  const source = "서울 학교 좌표 · 2024-09 사본";
  assert.deepEqual(verifiedDistance(row, [source], "school"), { name: row[0], meters: 120, source });
  assert.equal(verifiedDistance(row, [source], "station"), null);
  assert.equal(verifiedDistance(["역명", "노선", 0], ["서울 교통빅데이터플랫폼 지하철역 좌표정보 · 조회 2024-02-29"], "station").meters, 0);
  for (const sources of [[], null, ["학교 좌표"], ["학교 명부 · 조회 2024-02-30"], ["학교 좌표 · 2099-05"]]) {
    assert.equal(verifiedDistance(row, sources, "school"), null);
  }
  for (const distance of [null, undefined, NaN, -1, Infinity]) {
    assert.equal(verifiedDistance(["학교명", "초등학교", distance], [source], "school"), null);
  }
});
