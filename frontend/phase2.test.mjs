import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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

test("the list names the trade basis, cumulative trades and the forecast period it actually shows", () => {
  const ComplexList = load("ComplexList.jsx").default;
  const marker = {area_group: 60, marker_price_manwon: 275000, last_pyeong: 33, pyeong_min: 33, pyeong_max: 33,
    representative_area: 84.3, returns: {6: 1.234}, predictable: true, last_contract_date: "2026-12-14"};
  const item = {complex_id: "11710 2026 가락동|파크리오", name: "파크리오", built: 2008, trade_count: 88,
    marker, groups: [marker], facilities: {}};
  const props = {items: [item], shown: 100, onMore: noop, zoomedOut: false, loading: false, error: "", retry: noop,
    sort: "return", setSort: noop, horizon: 6, horizons: [6], setHorizon: noop, showBadges: false, setShowBadges: noop,
    selectedId: null, onSelect: noop, onHover: noop, jeonseEnabled: false, setJeonseEnabled: noop,
    jeonseGrades: [], setJeonseGrades: noop, jeonseLoading: false, jeonseProgress: null, jeonseError: "",
    retryJeonse: noop, compared: [], onToggleCompare: noop, favoriteOf: () => false, onToggleFavorite: noop};
  const html = render(ComplexList, props);
  assert.match(html, /home-price-label">최근 실거래<\/small>/);
  assert.ok(html.includes("27.5억"));
  assert.ok(html.includes("누적 거래 88건"));
  assert.ok(html.includes("6개월 예측"));
  assert.ok(html.includes("+1.23%"));
  assert.doesNotMatch(html, /누적 거래 88건[^<]*거래 88건/);
});

test("list guidance disappears while loading or broken and offers reset only for zero results with active conditions", () => {
  const ComplexList = load("ComplexList.jsx").default;
  const props = {items: [], shown: 100, onMore: noop, zoomedOut: false, loading: false, error: "", retry: noop,
    sort: "count", setSort: noop, horizon: 6, horizons: [6], setHorizon: noop, showBadges: false, setShowBadges: noop,
    selectedId: null, onSelect: noop, onHover: noop, jeonseEnabled: false, setJeonseEnabled: noop,
    jeonseGrades: [], setJeonseGrades: noop, jeonseLoading: false, jeonseProgress: null, jeonseError: "",
    retryJeonse: noop, compared: [], onToggleCompare: noop, favoriteOf: () => false, onToggleFavorite: noop,
    onSearch: noop, onOpenFilters: noop, onOpenDistrictPicker: noop, onResetConditions: noop,
    hasActiveConditions: true};
  const zero = render(ComplexList, props);
  for (const label of ["어떤 집이 궁금하세요?", "단지 검색", "조건으로 찾기", "지도에서 고르기", "조건 초기화"])
    assert.ok(zero.includes(label), label);
  assert.doesNotMatch(render(ComplexList, {...props, loading: true}), /어떤 집이 궁금하세요\?/);
  assert.doesNotMatch(render(ComplexList, {...props, error: "불러오지 못했습니다"}), /어떤 집이 궁금하세요\?/);
  const zoomedOut = render(ComplexList, {...props, zoomedOut: true});
  assert.ok(zoomedOut.includes("어떤 집이 궁금하세요?"));
  assert.doesNotMatch(zoomedOut, /조건 초기화/);
});

test("filters live in the side panel: the search bar keeps only region and complex search", () => {
  const search = readFileSync(import.meta.dirname + "/SearchBar.jsx", "utf8");
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  const panel = readFileSync(import.meta.dirname + "/FilterPanel.jsx", "utf8");
  for (const legacy of ["QuickChips", "FilterMenu", "BudgetMenu", "SizeMenu", "quick-chips", "applied-chips"])
    assert.doesNotMatch(search, new RegExp(legacy));
  assert.match(search, /onPickDistrict/);
  assert.match(app, /import FilterPanel, \{ FilterBar \} from "\.\/FilterPanel"/);
  assert.match(app, /<FilterBar filters=\{filters\} setFilters=\{setFilters\} onOpen=\{openFilters\}\/>/);
  assert.doesNotMatch(app, /conditionsOpen|ConditionsDialog|filtersToPreferences/);
  assert.match(panel, /export function FilterBar\(/);
  assert.match(panel, /export default function FilterPanel\(/);
});

test("the filter stays inside the panel and becomes full-screen below 960px", () => {
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  assert.match(app, /panel\.view === "filter" \? " filter-view"/);
  assert.match(css, /@media \(max-width:959px\) \{[\s\S]*?\.side-panel\.filter-view \{[^}]*position:fixed;[^}]*inset:0;[^}]*height:100dvh/s);
  assert.match(css, /@media \(min-width:960px\) \{[\s\S]*?\.top-bar \{[^}]*height:56px;[^}]*min-height:56px/s);
  assert.match(css, /@media \(min-width:960px\) and \(max-width:1279px\) \{[\s\S]*?\.top-bar-actions > \.top-bar-button \{ display:none; \}[\s\S]*?\.panel-menu\.list-menu \{ display:flex;/s);
});
