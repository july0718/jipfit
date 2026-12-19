import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const noop = () => {};

test("start bar offers the five representative complexes and a close button", () => {
  const {StartBar, QUICK_PICKS} = load("Experience.jsx");
  assert.equal(QUICK_PICKS.length, 5);
  const html = render(StartBar, {onPick: noop, onConditions: noop, onClose: noop});
  for (const {name} of QUICK_PICKS) assert.ok(html.includes(name), name);
  assert.match(html, /aria-label="시작 안내 닫기"/);
});

test("current filters round-trip into the conditions dialog fields", () => {
  const {filtersToPreferences} = load("Experience.jsx");
  const value = filtersToPreferences({...EMPTY_FILTERS, exclusiveBands: ["e85"], priceMin: "5", priceMax: "12.5"}, "송파구");
  assert.deepEqual([value.district, value.size, value.price_min, value.price_max], ["송파구", "medium", 5, 12.5]);
  assert.deepEqual(filtersToPreferences(EMPTY_FILTERS).size, "");
  assert.equal(filtersToPreferences({...EMPTY_FILTERS, exclusiveBands: ["e135", "e136"]}).size, "large");
});

test("map layer bar shows the in-view count and disables facilities without a selection", () => {
  const MapLayers = load("MapLayers.jsx").default;
  const props = {count: 1234, zoomedOut: false, loading: false, showBadges: false, setShowBadges: noop,
    jeonseEnabled: false, setJeonseEnabled: noop, facilitiesAvailable: false, showFacilities: false, setShowFacilities: noop};
  const html = render(MapLayers, props);
  assert.match(html, /단지 1,234개/);
  for (const label of ["변화율 표시", "전세 AI 거래 전망 표시", "생활시설"]) assert.ok(html.includes(label), label);
  assert.match(html, /disabled/);
  assert.match(render(MapLayers, {...props, zoomedOut: true}), /확대하면 단지 표시/);
  assert.doesNotMatch(render(MapLayers, {...props, facilitiesAvailable: true}), /disabled/);
});

test("detail tabs are the four fixed sections", () => {
  const {DetailTabs, DETAIL_TABS} = load("LongTerm.jsx");
  assert.deepEqual(DETAIL_TABS, ["가격·예측", "실거래", "전월세", "입지·학군"]);
  const html = render(DetailTabs, {tab: 2, onChange: noop, id: "x"});
  assert.equal((html.match(/role="tab"/g) || []).length, 4);
  assert.match(html, /aria-selected="true"[^>]*>전월세/);
});
