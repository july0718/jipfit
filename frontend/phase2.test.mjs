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
  assert.match(source, /anchor: \[39, change != null \? 74 : 58\]/);
  assert.doesNotMatch(source + readFileSync(import.meta.dirname + "/style.css", "utf8"), /PIN_DETAIL_ZOOM|price-pin\.compact/);
});

test("map layer bar shows the in-view count and disables facilities without a selection", () => {
  const MapLayers = load("MapLayers.jsx").default;
  const props = {count: 1234, zoomedOut: false, loading: false, showBadges: false, setShowBadges: noop,
    jeonseEnabled: false, setJeonseEnabled: noop, facilitiesAvailable: false, showFacilities: false, setShowFacilities: noop};
  const html = render(MapLayers, props);
  assert.match(html, /단지 1,234개/);
  for (const label of ["매매가 예측 표시", "전세 거래 예측 표시", "주변 시설(역·학교·편의)"]) assert.ok(html.includes(label), label);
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
  assert.match(app, /import FilterPanel, \{ AppliedFilters, FilterBar \} from "\.\/FilterPanel"/);
  // F-4: the chip row sits on the map (inside <main>), the applied conditions on top of the list; never two copies.
  assert.match(app, /<FilterBar filters=\{filters\} setFilters=\{setFilters\} onOpen=\{openFilters\} compact=\{narrow\}\/>/);
  assert.match(app, /<AppliedFilters filters=\{filters\} setFilters=\{setFilters\}\/>/);
  assert.equal((app.match(/<FilterBar /g) || []).length, 1);
  const mapStart = app.indexOf('<main className="map-area"');
  assert.ok(mapStart >= 0 && app.indexOf("<FilterBar ") > mapStart);
  assert.doesNotMatch(app, /conditionsOpen|ConditionsDialog|filtersToPreferences/);
  assert.match(panel, /export function FilterBar\(/);
  assert.match(panel, /export default function FilterPanel\(/);
});

test("the filter stays inside the panel and becomes full-screen below 960px", () => {
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  assert.match(app, /panel\.view === "filter" \? " filter-view"/);
  assert.match(css, /@media \(max-width:959px\) \{[\s\S]*?\.app \.side-panel\.filter-view \{[^}]*position:fixed;[^}]*inset:0;[^}]*height:100dvh/s);
  assert.match(css, /@media \(min-width:960px\) \{[\s\S]*?\.top-bar \{[^}]*height:48px;[^}]*min-height:48px/s);
  // F-2: the menu entries left the top bar and the panel head; the left rail carries them.
  assert.doesNotMatch(css, /\.top-bar-button|\.panel-menu|\.mode-toggle/);
  assert.doesNotMatch(app, /className="top-bar-button"|className="panel-menu|className="mode-toggle"/);
});

test("the compare tray is one numbered line and no longer loads or prints a comparison table", () => {
  const {CompareTray} = load("Experience.jsx");
  const source = readFileSync(import.meta.dirname + "/Experience.jsx", "utf8");
  const items = [
    {complex_id: "A", name: "파크리오", area_group: 60, pyeong_min: 33, pyeong_max: 33, representative_area: 84.3},
    {complex_id: "B", name: "헬리오시티", area_group: 85, pyeong_min: 33, pyeong_max: 33, representative_area: 84.9}
  ];
  const html = render(CompareTray, {items, remove: noop, clear: noop, open: noop, months: 6}).replace(/<!-- -->/g, "");
  for (const label of ["비교 2/4", "파크리오", "헬리오시티", "33평", "비교하기", "비우기",
    'aria-label="파크리오 비교에서 빼기"', 'aria-label="헬리오시티 비교에서 빼기"'])
    assert.ok(html.includes(label), label);
  assert.doesNotMatch(source, /useTrayForecasts|TraySummary|tray-summary|<table/);
});

test("the obsolete conditions dialog and preference converter are removed while entry preferences stay", () => {
  const source = readFileSync(import.meta.dirname + "/Experience.jsx", "utf8");
  assert.doesNotMatch(source, /ConditionsDialog|filtersToPreferences/);
  assert.match(source, /export function preferenceFilters/);
  assert.match(source, /export function Entry/);
});

test("pin selection raises shown, reveals the row through list scrollTop, and collapses a narrow sheet to summary", () => {
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  assert.match(app, /const selectFromPin = useCallback/);
  assert.match(app, /if \(index >= 0\) setShown\(previous => Math\.max\(previous, index \+ 1\)\)/);
  assert.match(app, /const rowTop = pane\.scrollTop \+ rowRect\.top - paneRect\.top/);
  assert.match(app, /pane\.scrollTop = /);
  assert.match(app, /if \(narrow\) setPanel\(previous => \(\{\.\.\.previous, view: "detail", open: false\}\)\)/);
  assert.match(app, /onSelect=\{selectFromPin\}/);
  assert.match(app, /ref=\{listPaneRef\} className=\{paneClass\("list"\)\}/);
  assert.doesNotMatch(app, /scrollIntoView/);
  assert.match(app, /open: !isNarrowNow\(\)/);
  assert.match(app, /data-sheet=\{narrow && !panel\.open \? "summary" : "full"\}/);
});

test("the mobile summary sheet starts collapsed, shows one live line and a toggle handle, and avoids tray and zoom", () => {
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  assert.match(app, /className="sheet-handle" aria-label=\{panel\.open \? "하단 시트 요약으로 접기" : "하단 시트 전체 펼치기"\}/);
  assert.match(app, /className="sheet-summary" aria-live="polite">\{sheetSummary\}/);
  assert.match(app, /`\$\{dongLock\?\.dong \|\| "지도 범위"\} \$\{visibleList\.length\.toLocaleString\("ko-KR"\)\}개 단지`/);
  assert.match(app, /<ComplexList dongName=\{dongLock\?\.dong\}/);
  assert.match(app, /\$\{selectedComplex\.name\} · \$\{TRADE_LABEL\} \$\{formatEok\(sheetGroup\.marker_price_manwon\)\} · \$\{groupPyeongLabel\(sheetGroup\)\}/);
  assert.match(css, /\.sheet-handle, \.sheet-summary \{ display:none; \}/);
  assert.match(css, /\.side-panel\.closed \{ visibility:visible; transform:none; height:auto;/);
  assert.match(css, /\.compare-tray \{[^}]*height:64px; max-height:64px;/s);
  assert.match(css, /\.app\[data-tray="true"\]\[data-sheet="summary"\] \.compare-tray \{ bottom:calc\(/);
  assert.match(css, /\.app\[data-tray="true"\]\[data-sheet="summary"\] \.coordinate-map \.map-zoom \{ bottom:calc\(/);
  assert.match(css, /env\(safe-area-inset-bottom/);
});

test("H-2 the compare bar folds into a pill, shows free slots when open and opens once by itself", () => {
  const {CompareTray} = load("Experience.jsx");
  const row = (id, name) => ({complex_id: id, name, area_group: 60, pyeong_min: 33, pyeong_max: 33, representative_area: 84.3});
  const base = {remove: noop, clear: noop, open: noop, onToggle: noop};
  const clean = html => html.replace(/<!-- -->/g, "");
  const zero = clean(render(CompareTray, {...base, items: [], expanded: false}));
  assert.match(zero, /data-empty="true"[\s\S]*aria-expanded="false"[^>]*>비교 0\/4<\/button>/);
  assert.doesNotMatch(zero, /비교하기/);
  const one = clean(render(CompareTray, {...base, items: [row("A", "가")], expanded: false}));
  assert.match(one, />비교 1\/4<\/button>/);
  assert.doesNotMatch(one, /비교하기/);
  const two = clean(render(CompareTray, {...base, items: [row("A", "가"), row("B", "나")], expanded: false}));
  assert.match(two, />비교 2\/4<\/button>[\s\S]*>비교하기<\/button>/);
  const open0 = clean(render(CompareTray, {...base, items: [], expanded: true}));
  assert.match(open0, /지도 가격표의 \+ 를 눌러 담아 보세요/);
  assert.match(open0, />접기<\/button>/);
  assert.doesNotMatch(open0, /compare-slot|비우기/);
  const open2 = clean(render(CompareTray, {...base, items: [row("A", "가"), row("B", "나")], expanded: true}));
  assert.equal((open2.match(/class="compare-slot"/g) || []).length, 2);
  assert.match(open2, />접기<\/button>/);
  const full = clean(render(CompareTray, {...base, items: [row("A", "가"), row("B", "나"), row("C", "다"), row("D", "라")], expanded: true}));
  assert.doesNotMatch(full, /compare-slot/);
  const app = readFileSync(import.meta.dirname + "/app.jsx", "utf8");
  assert.match(app, /trayAutoOpened/);
  assert.match(app, /if \(compared\.length < 1 \|\| trayAutoOpened\.current\) return;/);
  assert.match(app, /data-tray=\{trayOpen \? "true" : "false"\}/);
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  assert.match(css, /\.app\[data-sheet="full"\] \.compare-pill/);
});
