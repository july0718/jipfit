import assert from "node:assert/strict";
import { test } from "node:test";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { unitRows } from "./basicInfo.mjs";

const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/BasicInfo.jsx"],
  bundle: true, write: false, platform: "node", external: ["react"]});
const loaded = {exports: {}};
new Function("module", "require", outputFiles[0].text)(loaded, createRequire(import.meta.url));
const render = props => renderToStaticMarkup(React.createElement(loaded.exports.default, {today: new Date("2026-12-20"), ...props}));

const types = [
  {exclusive_area: 82.94, supply_area: 105.34, units: 434, pyeong: 32, area_group: 85},
  {exclusive_area: 83.79, supply_area: 106.42, units: 75, pyeong: 32, area_group: 85},
  {exclusive_area: 58.68, supply_area: 74.52, units: 264, pyeong: 23, area_group: 60}];

test("types of one pyeong are added together, smallest first", () => {
  const {rows, total} = unitRows(types);
  assert.deepEqual(rows.map(row => [row.label, row.units]), [["23평", 264], ["32평", 509]]);
  assert.deepEqual(rows[1].exclusive, [82.94, 83.79]);
  assert.equal(total, 773);
  assert.deepEqual(unitRows(null), {rows: [], total: 0});
});

test("known values are shown and the selected area is marked", () => {
  const html = render({year: 2000, areaGroup: 60, detail: {address: "서울 강동구", unit_types: types, supply_status: "partial"},
    complex: {facilities: {households: 2938, parking: 1.03}}});
  assert.match(html, /2000년<small>올해로 26년/);
  assert.match(html, /총세대수<\/dt><dd>2,938세대/);
  assert.match(html, /1\.03대/);
  assert.match(html, /가장 많은 면적<\/dt><dd>32평<small>509세대 · 확인분 기준/);
  assert.match(html, /class="selected"><b>23평/);
  assert.match(html, /일부 주택형 미확인/);
  assert.doesNotMatch(html, /아직 없습니다/);
});

test("a missing value is named, not invented", () => {
  const html = render({year: 2012, areaGroup: 60, detail: {address: "서울", unit_types: types}, complex: {facilities: null}});
  assert.match(html, /확인된 세대수<\/dt><dd>773세대/);
  assert.match(html, /주차대수 자료는 아직 없습니다/);
  const none = render({year: 2012, areaGroup: 60, detail: {address: "서울", unit_types: []}, complex: {}});
  assert.match(none, /세대수·주차대수·면적별 세대수 자료는 아직 없습니다/);
  assert.doesNotMatch(none, /NaN|undefined|건축물대장/);
});
