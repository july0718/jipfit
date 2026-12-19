import assert from "node:assert/strict";
import { test } from "node:test";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { buildSync } from "esbuild";
import { ONE_YEAR_FORECAST_CAUTION } from "./display.mjs";

const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/MapHoverCard.jsx"],
  bundle: true, write: false, platform: "node", external: ["react"]});
const loaded = {exports: {}};
new Function("module", "require", outputFiles[0].text)(loaded, createRequire(import.meta.url));
const {homeCard, cardPosition} = loaded.exports;

const group = {area_group: 85, marker_price_manwon: 155500, last_pyeong: 23, last_contract_date: "2026-12-12",
  returns: {6: 9.86, 12: 12.5}};
const pin = {complex_id: "서울특별시 강동구 암사동|509|선사현대", name: "선사현대", groups: [group]};
const complex = {built: 2000, facilities: {households: 2938, station: ["암사", "8호선", 287, 37.5, 127.1]}};

test("a home card names the place, the trade and its basis; predictions follow their switches", () => {
  const card = homeCard(pin, complex, {showBadges: false, horizon: 6});
  assert.equal(card.place, "암사동 · 2000년 · 2,938세대");
  assert.equal(card.price, "15.55억");
  assert.equal(card.basis, "23평 · 2026-12-12");
  assert.deepEqual(card.station, ["암사역", "287m"]);
  assert.equal(card.forecast, null);
  const shown = homeCard({...pin, jeonse: {grade: "활발", exclusive_m2: 59}}, complex, {showBadges: true, horizon: 6});
  assert.deepEqual([shown.forecast.value, shown.forecast.tone, shown.forecast.caution], ["+9.86%", "up", null]);
  assert.deepEqual(shown.jeonse, {grade: "활발", area: "59㎡", caution: null});
});

test("a one-year forecast keeps its caution and a home without details still has a card", () => {
  assert.equal(homeCard(pin, complex, {showBadges: true, horizon: 12}).forecast.caution, ONE_YEAR_FORECAST_CAUTION);
  const bare = homeCard(pin, undefined, {showBadges: true, horizon: 6});
  assert.equal(bare.place, "암사동");
  assert.equal(bare.station, null);
});

test("the card stays inside the map and goes below a marker at the top", () => {
  const at = (left, top) => ({left, right: left + 78, top, bottom: top + 72});
  assert.deepEqual(cardPosition(at(400, 400), [200, 120], [800, 600]), {left: 339, top: 272});
  assert.deepEqual(cardPosition(at(0, 20), [200, 120], [800, 600]), {left: 8, top: 100});
  assert.deepEqual(cardPosition(at(760, 400), [200, 120], [800, 600]), {left: 592, top: 272});
});

test("no map marker uses the browser's own tooltip any more", () => {
  const source = readFileSync(new URL("./DistrictMap.jsx", import.meta.url), "utf8");
  assert.doesNotMatch(source, /\btitle[:=]/);
});
