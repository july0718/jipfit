import test from "node:test";
import assert from "node:assert/strict";
import { EMPTY_FILTERS, matchingComplex, changePercent } from "./housingAnalysis.mjs";

const small = {area_group: 60, representative_area: 59.98, marker_price_manwon: 152500, predictable: true,
  pyeong_min: 22, pyeong_max: 23};
const large = {area_group: 85, representative_area: 84.96, marker_price_manwon: 210000, predictable: false,
  pyeong_min: 30, pyeong_max: 30};
const old = {area_group: 75, representative_area: 76.79, marker_price_manwon: 312000, predictable: true,
  pyeong_min: null, pyeong_max: null};
const facilities = {households: 1000, parking: 1.2, station: ["역", "2호선", 300],
  schools: [["가초", "초등학교", 200], ["나중", "중학교", 900]]};
const complex = {built: 1999, groups: [small, large], facilities};
const match = (filters, target = complex) => matchingComplex(target, {...EMPTY_FILTERS, ...filters});

test("no condition keeps the same complex object", () => {
  assert.equal(match({}), complex);
});

test("chips on one line are alternatives and different lines must hold for the same area group", () => {
  assert.deepEqual(match({priceBands: ["from20"]}).groups, [large]);
  assert.equal(match({priceBands: ["from15", "from20"]}), complex);
  assert.equal(match({priceBands: ["under5"]}), null);
  assert.deepEqual(match({pyeongBands: ["p20"], priceBands: ["from15", "from20"]}).groups, [small]);
  assert.equal(match({pyeongBands: ["p30"], priceBands: ["from15"]}), null);
  assert.deepEqual(match({exclusiveBands: ["e85"]}).groups, [large]);
  assert.equal(match({exclusiveBands: ["e60"], pyeongBands: ["p30"]}), null);
  assert.deepEqual(match({onlyReady: true}).groups, [small]);
});

test("a supply pyeong chip drops unconfirmed groups that an exclusive area chip keeps", () => {
  const eunma = {built: 1979, groups: [old]};
  assert.equal(match({pyeongBands: ["p20"]}, eunma), null);
  assert.equal(match({exclusiveBands: ["e85"]}, eunma), eunma);
});

test("complex conditions use construction year and facilities", () => {
  assert.equal(match({yearMin: "2000"}), null);
  assert.equal(match({yearMax: "1999", households: "1000", parking: "1.2", station: "300"}), complex);
  assert.equal(match({households: "1001"}), null);
  assert.equal(match({parking: "1.3"}), null);
  assert.equal(match({station: "299"}), null);
  assert.equal(match({school: "200"}), complex);
  assert.equal(match({school: "200", schoolLevel: "중학교"}), null);
});

test("unknown facts remain visible only while the corresponding condition is open", () => {
  const unknown = {built: null, groups: [{...small, marker_price_manwon: null}]};
  assert.equal(match({}, unknown), unknown);
  for (const filters of [{yearMax: "2026"}, {households: "0"}, {station: "500"}, {priceBands: ["under5"]}]) {
    assert.equal(match(filters, unknown), null);
  }
});

test("percentage uses actual values", () => {
  assert.equal(changePercent(75000, 100000), -25);
  assert.equal(changePercent(100000, 0), null);
});
