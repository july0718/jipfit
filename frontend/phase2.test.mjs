import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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

test("entry screen offers the headline, the three steps and its two choices", () => {
  const {Entry} = load("Experience.jsx");
  const html = render(Entry, {districts: [], onExplore: noop, onAccount: noop, onLogout: noop,
    account: {profile: {username: null}, busy: false}});
  assert.match(html, /<h1>지금 가격부터 미래 전망까지,<br\/>나에게 맞는 집을 비교하세요\.<\/h1>/);
  for (const step of ["01", "02", "03"]) assert.ok(html.includes("<b>" + step + "</b>"), step);
  const choices = html.slice(html.indexOf('class="entry-choices"'), html.indexOf('class="entry-guest"'));
  assert.equal((choices.match(/<button/g) || []).length, 2);
  assert.match(choices, /조건 고르기 →/);
  assert.match(choices, /바로 지도 보기 →/);
});

test("only plain addresses open the entry screen, and it hides the map behind it", () => {
  const source = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  const isEntryUrl = new Function(source.match(/const isEntryUrl = [\s\S]*?\r?\n};/)[0] + "return isEntryUrl;")();
  for (const search of ["", "?utm_source=x"]) assert.equal(isEntryUrl(search), true, search);
  for (const search of ["?map=1", "?gu=송파구", "?complex_id=1", "?mode=renewal", "?horizon=6"])
    assert.equal(isEntryUrl(search), false, search);
  assert.match(source, /className="top-bar" hidden=\{entryScreen\}/);
  assert.match(source, /className="app" hidden=\{entryScreen\}/);
});

test("single complex pins keep name, price and pyeong with their anchors at every zoom", () => {
  const source = readFileSync(import.meta.dirname + "/DistrictMap.jsx", "utf8");
  assert.match(source, /anchor: \[58, change != null \? 84 : 66\]/);
  assert.doesNotMatch(source + readFileSync(import.meta.dirname + "/style.css", "utf8"), /PIN_DETAIL_ZOOM|price-pin\.compact/);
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
