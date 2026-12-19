import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const {nearestDong, inDong} = load("dongScope.mjs");
const {DongSwitch} = load("MapLayers.jsx");
const noop = () => {};
const c = (id, latitude, longitude) => ({complex_id: id, latitude, longitude});

test("the dong is the one of the complex nearest to the map center", () => {
  const list = [c("서울특별시 송파구 잠실동|1|가", 37.5133, 127.1), c("서울특별시 송파구 신천동|2|나", 37.5200, 127.1),
    c("서울특별시 강동구 천호동|3|다", 37.5400, 127.12)];
  assert.deepEqual(nearestDong(list, [37.5135, 127.101]), {district: "송파구", dong: "잠실동"});
  assert.deepEqual(nearestDong(list, [37.521, 127.1]), {district: "송파구", dong: "신천동"});
  assert.deepEqual(nearestDong(list, [37.539, 127.121]), {district: "강동구", dong: "천호동"});
});

test("longitude is scaled by cos(latitude): a degree east is shorter than a degree north", () => {
  // Plain degree distance would pick the north complex (0.0100 vs 0.0120); the metric one picks the east one.
  const list = [c("서울특별시 송파구 북동|1|a", 37.5100, 127.0), c("서울특별시 송파구 동동|2|b", 37.5, 127.0120)];
  assert.equal(nearestDong(list, [37.5, 127.0]).dong, "동동");
  assert.equal(nearestDong(list, [37.5, 127.0]).district, "송파구");
});

test("nearestDong ignores complexes without a dong or position and an unknown center gives null", () => {
  const list = [c("서울특별시 송파구", 37.5, 127.0), c("서울특별시 송파구 가락동|1|a", null, 127.0),
    c("서울특별시 송파구 문정동|2|b", 37.6, 127.1)];
  assert.equal(nearestDong(list, [37.5, 127.0]).dong, "문정동");
  assert.equal(nearestDong([], [37.5, 127.0]), null);
  assert.equal(nearestDong(list, null), null);
  assert.equal(nearestDong(list, [Number.NaN, 127]), null);
});

test("a lock is the district and dong pair: the same dong name in another district is outside", () => {
  const lock = {district: "송파구", dong: "신천동"};
  assert.equal(inDong("서울특별시 송파구 신천동|17|파크리오", lock), true);
  assert.equal(inDong("서울특별시 강동구 신천동|1|가상", lock), false);
  assert.equal(inDong("서울특별시 송파구 잠실동|1|엘스", lock), false);
  assert.equal(inDong("서울특별시 강동구 신천동|1|가상", null), true);
});

test("the switch has two pressed-state cells and hides when no dong is known", () => {
  const html = renderToStaticMarkup(React.createElement(DongSwitch, {dong: "신천동", locked: false, onAll: noop, onDong: noop}));
  assert.match(html, /role="group" aria-label="지도에 표시할 범위"/);
  assert.match(html, /aria-pressed="true">전체 지도<\/button>/);
  assert.match(html, /aria-pressed="false">신천동<\/button>/);
  const locked = renderToStaticMarkup(React.createElement(DongSwitch, {dong: "신천동", locked: true, onAll: noop, onDong: noop}));
  assert.match(locked, /aria-pressed="false">전체 지도<\/button>/);
  assert.match(locked, /aria-pressed="true">신천동<\/button>/);
  assert.equal(renderToStaticMarkup(React.createElement(DongSwitch, {dong: undefined, locked: false, onAll: noop, onDong: noop})), "");
});
