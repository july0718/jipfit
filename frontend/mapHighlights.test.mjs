import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import {
  PIN_Z_INDEX, markerClick, pinCompareSpec, highlightIndex, highlightPins, pinAriaLabel, pinForecastLabel, pinLayer, pinPyeongLine, pinZIndex
} from "./mapHighlights.mjs";

const row = (id, area, extra = {}) => ({
  complex_id: id, name: id + "단지", area_group: area,
  latitude: 37.54, longitude: 127.08, marker_price_manwon: 150000, last_pyeong: 34, ...extra
});

test("comparison order gives the badge number and favorites keep their own area group", () => {
  const index = highlightIndex(
    [{complex_id: "A", area_group: 85}],
    [{complex_id: "B", area_group: 60}, {complex_id: "C", area_group: 70}]
  );
  assert.deepEqual(index.get("A"), {favorite: true, number: null, area_group: 85});
  assert.deepEqual(index.get("B"), {favorite: false, number: 1, area_group: 60});
  assert.deepEqual(index.get("C"), {favorite: false, number: 2, area_group: 70});
  assert.equal(index.size, 3);
});

test("a favorite that is also compared shows the favorite mark with its number and compared group", () => {
  const index = highlightIndex([{complex_id: "A", area_group: 85}], [{complex_id: "A", area_group: 60}]);
  assert.deepEqual(index.get("A"), {favorite: true, number: 1, area_group: 60});
  const pins = highlightPins([row("A", 85, {marker_price_manwon: 130000}), row("A", 60, {marker_price_manwon: 110000})],
    [{complex_id: "A", area_group: 85}], [{complex_id: "A", area_group: 60}]);
  assert.equal(pins.length, 1);
  assert.equal(pins[0].area_group, 60);
  assert.equal(pins[0].group.marker_price_manwon, 110000);
  assert.deepEqual(pins[0].highlight, {favorite: true, number: 1});
  assert.equal(pins[0].marker.area_group, 60);
});

test("the first favorite of a complex is used when several area groups are saved", () => {
  const index = highlightIndex([{complex_id: "A", area_group: 85}, {complex_id: "A", area_group: 60}], []);
  assert.deepEqual(index.get("A"), {favorite: true, number: null, area_group: 85});
  const pins = highlightPins([row("A", 60), row("A", 85)], [{complex_id: "A", area_group: 85}, {complex_id: "A", area_group: 60}], []);
  assert.equal(pins.length, 1);
  assert.equal(pins[0].area_group, 85);
});

test("invalid or duplicate entries never make a marker or shift comparison numbers", () => {
  const index = highlightIndex([null, {}, {complex_id: "A"}, {complex_id: "B", area_group: 60}],
    [{complex_id: "C", area_group: 70}, null, {complex_id: "C", area_group: 70}, {area_group: 60}]);
  assert.deepEqual(index.get("B"), {favorite: true, number: null, area_group: 60});
  assert.deepEqual(index.get("C"), {favorite: false, number: 1, area_group: 70});
  assert.equal(index.size, 2);
  assert.equal(highlightIndex(null, null).size, 0);
});

test("highlight pins use the loaded row of the highlighted area group and skip missing or unpositioned rows", () => {
  const rows = [
    row("A", 60, {marker_price_manwon: 120000}),
    row("A", 85, {marker_price_manwon: 150000, last_pyeong: 34}),
    row("B", 70, {latitude: null}),
    row("D", 70)
  ];
  const pins = highlightPins(rows, [{complex_id: "A", area_group: 85}, {complex_id: "B", area_group: 70}, {complex_id: "E", area_group: 70}],
    [{complex_id: "D", area_group: 70}]);
  assert.deepEqual(pins.map(p => [p.complex_id, p.area_group]), [["A", 85], ["D", 70]]);
  const [favorite, compared] = pins;
  assert.equal(favorite.group, rows[1]);
  assert.equal(favorite.marker_price_manwon, 150000);
  assert.deepEqual(favorite.highlight, {favorite: true, number: null});
  assert.deepEqual(compared.highlight, {favorite: false, number: 1});
  assert.equal(compared.marker, rows[3]);
  assert.deepEqual(highlightPins(rows, [], []), []);
});

// ---- A-1: pin basis line ----

test("the small line of a price pin names the trade basis before the same pyeong label", () => {
  assert.equal(pinPyeongLine({marker_price_manwon: 150000, last_pyeong: 33, area_group: 33}), "실거래 · 33평");
  assert.equal(pinPyeongLine({last_pyeong: null, last_area: 84.32, representative_area: 84.43}), "실거래 · 전용 25.5평");
  assert.equal(pinPyeongLine({}), "실거래 · 평형 미상");
});

test("the readable forecast phrase uses the shared forecastLabel and the months actually shown", () => {
  assert.equal(pinForecastLabel(6, 1.234), "6개월 예측 +1.23%");
  assert.equal(pinForecastLabel(3, -2.5), "3개월 예측 -2.50%");
  assert.equal(pinForecastLabel(12, 0.5), "12개월 예측 +0.50%");
  assert.equal(pinForecastLabel("6", 0), "6개월 예측 0.00%");
  assert.notEqual(pinForecastLabel(3, 1), pinForecastLabel(6, 1));
});

// ---- A-2: accessible name ----

test("a price pin's accessible name follows the shared order and adds only the states that apply", () => {
  const park = row("A", 60, {name: "파크리오", marker_price_manwon: 275000, last_pyeong: 33});
  assert.equal(pinAriaLabel({name: park.name, group: park, favorite: true, number: 1}),
    "파크리오, 최근 실거래 27.5억, 33평, 관심 단지, 비교 1");
  assert.equal(pinAriaLabel({name: park.name, group: park}), "파크리오, 최근 실거래 27.5억, 33평");
  assert.equal(pinAriaLabel({name: park.name, group: park, selected: true}),
    "파크리오, 최근 실거래 27.5억, 33평, 선택됨");
  assert.equal(pinAriaLabel({name: park.name, group: park, favorite: true}), "파크리오, 최근 실거래 27.5억, 33평, 관심 단지");
  assert.equal(pinAriaLabel({name: park.name, group: park, number: 2}), "파크리오, 최근 실거래 27.5억, 33평, 비교 2");
  assert.equal(pinAriaLabel({name: park.name, group: park, forecast: pinForecastLabel(6, 1.234), selected: true,
    favorite: true, number: 2}),
    "파크리오, 최근 실거래 27.5억, 33평, 6개월 예측 +1.23%, 선택됨, 관심 단지, 비교 2");
});

test("a pin that is both favorite and compared keeps both state labels in its accessible name", () => {
  const pins = highlightPins([row("A", 60, {name: "파크리오", marker_price_manwon: 275000, last_pyeong: 33})],
    [{complex_id: "A", area_group: 60}], [{complex_id: "A", area_group: 60}]);
  assert.equal(pins.length, 1);
  const pin = pins[0];
  assert.deepEqual(pin.highlight, {favorite: true, number: 1});
  assert.equal(pinAriaLabel({name: pin.name, group: pin.group, selected: true,
    favorite: pin.highlight.favorite, number: pin.highlight.number}),
    "파크리오, 최근 실거래 27.5억, 33평, 선택됨, 관심 단지, 비교 1");
});

// ---- A-2: overlap order shared by both maps ----

test("overlap order is hovered > selected > favorite/compare > ordinary", () => {
  assert.ok(PIN_Z_INDEX.hovered > PIN_Z_INDEX.selected);
  assert.ok(PIN_Z_INDEX.selected > PIN_Z_INDEX.highlight);
  assert.ok(PIN_Z_INDEX.highlight > PIN_Z_INDEX.ordinary);

  const ordinary = {complex_id: "O", name: "일반"};
  const highlight = {complex_id: "H", name: "관심", highlight: {favorite: true, number: 1}};
  assert.equal(pinLayer(ordinary), "ordinary");
  assert.equal(pinLayer(ordinary, "O", null), "selected");
  assert.equal(pinLayer(ordinary, null, "O"), "hovered");
  assert.equal(pinLayer(ordinary, "O", "O"), "hovered");
  assert.equal(pinLayer(highlight), "highlight");
  assert.equal(pinLayer(highlight, "OTHER", null), "highlight");
  assert.equal(pinLayer(highlight, "H", null), "selected", "a selected favorite/compare pin outranks highlights");
  assert.equal(pinLayer(highlight, null, "H"), "hovered");
  assert.equal(pinLayer(highlight, "H", "H"), "hovered");
  assert.equal(pinLayer(highlight, "OTHER", "H"), "hovered");
  assert.equal(pinLayer(null, "O", "H"), "ordinary");
});

test("pinZIndex gives both map paths the same number for every state", () => {
  const ordinary = {complex_id: "O"};
  const favorite = {complex_id: "F", highlight: {favorite: true, number: null}};
  const compared = {complex_id: "C", highlight: {favorite: false, number: 2}};
  const both = {complex_id: "B", highlight: {favorite: true, number: 1}};
  assert.equal(pinZIndex(ordinary), PIN_Z_INDEX.ordinary);
  for (const pin of [favorite, compared, both]) {
    assert.equal(pinZIndex(pin), PIN_Z_INDEX.highlight);
    assert.equal(pinZIndex(pin, pin.complex_id, null), PIN_Z_INDEX.selected);
    assert.equal(pinZIndex(pin, pin.complex_id, pin.complex_id), PIN_Z_INDEX.hovered);
    assert.equal(pinZIndex(pin, "OTHER", null), PIN_Z_INDEX.highlight);
  }
  // Hovering any pin lifts it above a selected pin, and a selected pin lifts above other highlights.
  assert.ok(pinZIndex(ordinary, null, "O") > pinZIndex(both, "B", null));
  assert.ok(pinZIndex(compared, null, "C") > pinZIndex(both, "B", null));
  assert.ok(pinZIndex(both, "B", null) > pinZIndex(favorite, null, null),
    "a selected pin outranks another highlight that is not selected");
  // Layering never touches the badges the pin still draws.
  assert.deepEqual(both.highlight, {favorite: true, number: 1});
});

test("a cluster is hovered when any member is hovered and otherwise stays ordinary", () => {
  const cluster = {complex_id: "cluster:1:2", count: 2, ids: ["A", "B"]};
  assert.equal(pinLayer(cluster), "ordinary");
  assert.equal(pinLayer(cluster, "A", null), "ordinary", "mapPins pulls the selected complex out of its cluster");
  assert.equal(pinLayer(cluster, null, "B"), "hovered");
  assert.equal(pinZIndex(cluster, null, "B"), PIN_Z_INDEX.hovered);
  assert.equal(pinZIndex(cluster, null, "C"), PIN_Z_INDEX.ordinary);
  assert.equal(pinZIndex({complex_id: "district:광진구", district: {name: "광진구"}}), PIN_Z_INDEX.ordinary);
});

// ---- wiring: the Naver markers and the coordinate map read the same helpers ----

const componentSource = readFileSync(new URL("./DistrictMap.jsx", import.meta.url), "utf8");

test("both map paths take their stacking order from pinZIndex", () => {
  assert.ok((componentSource.match(/pinZIndex\(/g) || []).length >= 2, "Naver marker and coordinate map call pinZIndex");
  assert.match(componentSource, /zIndex:\s*pinZIndex\(pin, selectedId, hoveredId\)/);
  assert.match(componentSource, /\bzIndex,\s*\n\s*icon:/);
  assert.doesNotMatch(componentSource, /zIndex:\s*description\.className\.includes/);
});

test("both map paths render the shared pin aria-label and the shared basis line", () => {
  assert.match(componentSource, /function markerContent\(\{[^}]*ariaLabel[^}]*\}\)/);
  assert.match(componentSource, /card\.setAttribute\("aria-label", ariaLabel\)/);
  assert.match(componentSource, /aria-label=\{ariaLabel\}/);
  assert.doesNotMatch(componentSource, /aria-label=\{pin\.jeonse \? title : undefined\}/);
  assert.equal((componentSource.match(/pinPyeongLine\(group\)/g) || []).length, 2,
    "ordinary and favorite/compare pins share the small line");
  assert.equal((componentSource.match(/pinAriaLabel\(/g) || []).length, 2,
    "ordinary and favorite/compare pins both build their name with pinAriaLabel");
});

test("the pin keeps its original change badge wording, anchors and badges", () => {
  assert.match(componentSource, /`\$\{horizonLabel\(shownReturn\.months\)\} \$\{arrow\}\$\{formatChange\(change\)\}`/);
  assert.match(componentSource, /anchor: \[58, change != null \? 84 : 66\]/);
  assert.match(componentSource, /anchor: \[58, 66\], highlight: true/);
  assert.match(componentSource, /lines\.push\(\["em", "♥", "pin-mark favorite"\]\)/);
  // H-1: the number circle is now the compare control (a button), no longer a plain mark.
  assert.doesNotMatch(componentSource, /"pin-mark compare"/);
  assert.match(componentSource, /compare: pinCompareSpec\(pin\)/);
});

// ---- H-1: the compare control on a price pin ----

function loadModule(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file],
    bundle: true, write: false, platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
// markerContent builds the Naver marker html with the DOM; a tiny stand-in is enough to read it back.
globalThis.document = {createElement: tag => ({tag, className: "", textContent: "", attrs: {}, children: [],
  setAttribute(name, value) { this.attrs[name] = value; }, appendChild(child) { this.children.push(child); },
  get outerHTML() {
    const attrs = (this.className ? ` class="${this.className}"` : "") +
      Object.entries(this.attrs).map(([name, value]) => ` ${name}="${value}"`).join("");
    return `<${this.tag}${attrs}>${this.textContent}${this.children.map(child => child.outerHTML).join("")}</${this.tag}>`;
  }})};
const {describePin, markerContent, compareControl} = loadModule("DistrictMap.jsx");
const plainPin = (id, groups) => ({complex_id: id, name: id + "단지", latitude: 37.54, longitude: 127.08, groups});
const shown = {complex_id: "A", name: "파크리오", area_group: 85, marker_price_manwon: 275000, last_pyeong: 34,
  last_contract_date: "2026-12-14", latitude: 37.5, longitude: 127.1};

test("an ordinary pin gets a + control named after the pin's own group; before and after content differ", () => {
  const pin = plainPin("A", [shown, {...shown, area_group: 60, last_pyeong: 25, marker_price_manwon: 200000, last_contract_date: "2026-01-02"}]);
  const spec = pinCompareSpec(pin);
  assert.equal(spec.row, shown);
  assert.equal(spec.compared, false);
  assert.equal(spec.label, "A단지 34평 비교에 담기");
  const before = describePin(pin, null, null, {});
  assert.deepEqual(compareControl(before.compare), {className: "pin-compare add", text: "+", label: "A단지 34평 비교에 담기"});
  const html = markerContent(before);
  assert.match(html, /<button[^>]*class="pin-compare add"[^>]*aria-label="A단지 34평 비교에 담기"[^>]*>\+<\/button>/);
  // After it is compared the pin is the highlight pin: the number circle takes its place and removes.
  const compared = {...pin, highlight: {favorite: false, number: 2}, group: shown};
  const after = describePin(compared, null, null, {});
  assert.deepEqual(compareControl(after.compare), {className: "pin-compare compared", text: "2", label: "A단지 비교에서 빼기"});
  assert.notEqual(markerContent(after), html);
  assert.match(markerContent(after), /class="pin-compare compared"[^>]*aria-label="A단지 비교에서 빼기"[^>]*>2<\/button>/);
  assert.doesNotMatch(markerContent(after), /pin-mark compare/);
});

test("a favorite-only highlight pin offers + for its own group and keeps the favorite mark", () => {
  const pin = {...plainPin("A", [shown]), group: shown, highlight: {favorite: true, number: null}};
  assert.equal(pinCompareSpec(pin).compared, false);
  assert.equal(pinCompareSpec(pin).row, shown);
  assert.match(markerContent(describePin(pin, null, null, {})), /pin-mark favorite[^>]*>♥<\/em>[\s\S]*pin-compare add/);
});

test("cluster and district pins have no compare control and the pin size and anchors stay", () => {
  assert.equal(pinCompareSpec({complex_id: "cluster:1", count: 3, ids: ["A", "B", "C"]}), null);
  assert.equal(pinCompareSpec({complex_id: "district:광진구", district: {name: "광진구"}}), null);
  assert.equal(pinCompareSpec(plainPin("Z", [{...shown, marker_price_manwon: null}])), null);
  assert.doesNotMatch(markerContent(describePin({complex_id: "cluster:1", count: 3, ids: []}, null, null, {})), /pin-compare/);
  assert.deepEqual(describePin(plainPin("A", [shown]), null, null, {}).anchor, [58, 66]);
  assert.deepEqual(describePin({...plainPin("A", [shown]), group: shown, highlight: {favorite: false, number: 1}}, null, null, {}).anchor, [58, 66]);
});

test("pressing the compare control only changes the comparison; the pin itself still opens", () => {
  const pin = {...plainPin("A", [shown])};
  const calls = [];
  const handlers = {onCompare: (row, remove) => calls.push(["compare", row.area_group, remove]), onOpen: () => calls.push(["open"])};
  const onControl = {domEvent: {target: {closest: selector => selector === ".pin-compare" ? {} : null}}};
  const onPin = {domEvent: {target: {closest: () => null}}};
  markerClick(onControl, pin, handlers);
  markerClick(onPin, pin, handlers);
  markerClick(undefined, pin, handlers);
  const comparedPin = {...pin, highlight: {favorite: false, number: 1}, group: shown};
  markerClick(onControl, comparedPin, handlers);
  assert.deepEqual(calls, [["compare", 85, false], ["open"], ["open"], ["compare", 85, true]]);
});

test("both maps wire the control: Naver checks the pressed element, the coordinate map draws two sibling buttons", () => {
  assert.match(componentSource, /markerClick\(event, entry\.pin,/);
  assert.match(componentSource, /className="pin-slot"/);
  assert.match(componentSource, /props\.current\.onCompare\?\.\(compare\.row, compare\.compared\)/);
  const app = readFileSync(new URL("./app.jsx", import.meta.url), "utf8");
  assert.match(app, /onCompare=\{\(row, remove\) => remove \? removeCompared\(row\) : toggleCompared\(row\)\}/);
  // The marker signature is built from the rendered content, so a state change redraws the marker.
  assert.match(componentSource, /JSON\.stringify\(\[pin\.latitude, pin\.longitude, content, description\.title, zIndex\]\)/);
});
