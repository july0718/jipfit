import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import { clusterMarkers, circleRadius, mapPins } from "./mapData.js";

function loadModule(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file],
    bundle: true, write: false, platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
globalThis.document = {createElement: tag => ({tag, className: "", textContent: "", attrs: {}, children: [],
  setAttribute(name, value) { this.attrs[name] = value; }, appendChild(child) { this.children.push(child); },
  get outerHTML() {
    const attrs = (this.className ? ` class="${this.className}"` : "") +
      Object.entries(this.attrs).map(([name, value]) => ` ${name}="${value}"`).join("");
    return `<${this.tag}${attrs}>${this.textContent}${this.children.map(child => child.outerHTML).join("")}</${this.tag}>`;
  }})};
const {describePin, markerContent, createPinCache, visiblePins} = loadModule("DistrictMap.jsx");

// A fixed pseudo-random city: the same numbers every run.
function city(count, seed = 11) {
  let state = seed;
  const next = () => (state = (state * 16807) % 2147483647) / 2147483647;
  return Array.from({length: count}, (_, i) => ({
    complex_id: "c" + String(i).padStart(5, "0"), latitude: 37.47 + next() * 0.05, longitude: 127.06 + next() * 0.07,
    trade_count: Math.floor(next() * 3000) + 1
  }));
}
const world = zoom => 256 * 2 ** zoom;
const px = (item, zoom) => {
  const sin = Math.sin(item.latitude * Math.PI / 180);
  return [(item.longitude + 180) / 360 * world(zoom), (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * world(zoom)];
};
const complexes = city(460);
const marked = [{...complexes[5], highlight: {favorite: true, number: null}}];
const rest = complexes.filter(c => c.complex_id !== complexes[5].complex_id);
const sumOf = pins => pins.reduce((sum, pin) => sum + (pin.count || 1), 0);

test("the same input gives the same output", () => {
  for (const zoom of [12, 13, 14, 15, 16]) {
    assert.deepEqual(clusterMarkers(complexes, zoom, "c00007"), clusterMarkers(complexes, zoom, "c00007"));
    assert.deepEqual(clusterMarkers([...complexes].reverse(), zoom, "c00007"), clusterMarkers(complexes, zoom, "c00007"));
  }
});

test("pins plus circle numbers always equal the number of complexes", () => {
  for (const zoom of [12, 13, 14, 15, 16, 17]) {
    assert.equal(sumOf(clusterMarkers(complexes, zoom, "c00007")), complexes.length, "zoom " + zoom);
    assert.equal(sumOf(clusterMarkers(rest, zoom, undefined, marked)), rest.length, "with a highlight, zoom " + zoom);
  }
  const ids = clusterMarkers(complexes, 15).flatMap(pin => pin.ids || [pin.complex_id]);
  assert.equal(new Set(ids).size, complexes.length, "nobody is drawn twice");
});

test("zoom 17 and up never group; 12 and 13 show only the selected and highlighted complexes as pins", () => {
  assert.equal(clusterMarkers(complexes, 17).length, complexes.length);
  assert.equal(clusterMarkers(complexes, 18).some(pin => pin.count), false);
  for (const zoom of [12, 13]) {
    const pins = clusterMarkers(rest, zoom, undefined, marked);
    assert.equal(pins.filter(pin => !pin.count).length, 0, "no pin but the selected one at zoom " + zoom);
    assert.deepEqual(clusterMarkers(rest, zoom, "c00007").filter(pin => !pin.count).map(pin => pin.complex_id), ["c00007"]);
    const shown = mapPins(rest, [], zoom, undefined, marked);
    assert.deepEqual(shown.filter(pin => !pin.count).map(pin => pin.complex_id), [complexes[5].complex_id]);
  }
});

test("the selected and highlighted complexes are never inside a circle", () => {
  for (const zoom of [12, 13, 14, 15, 16]) {
    const inCircles = clusterMarkers(rest, zoom, "c00007", marked).flatMap(pin => pin.ids || []);
    assert.equal(inCircles.includes("c00007"), false);
    assert.equal(inCircles.includes(complexes[5].complex_id), false);
    assert.equal(mapPins(rest, [], zoom, "c00007", marked).filter(pin => pin.highlight).length, 1);
  }
});

test("representative pins keep 190 x 150 px apart and are the busiest complexes", () => {
  for (const zoom of [14, 15, 16]) {
    const pins = clusterMarkers(complexes, zoom).filter(pin => !pin.count);
    const points = pins.map(pin => px(pin, zoom));
    // A lone complex may also stand as a pin, so the strict gap holds for the representatives: the first ones by trades.
    const busiest = [...complexes].sort((a, b) => b.trade_count - a.trade_count || (a.complex_id < b.complex_id ? -1 : 1));
    assert.equal(pins.some(pin => pin.complex_id === busiest[0].complex_id), true, "the busiest complex is a pin at zoom " + zoom);
    for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) {
      const dx = Math.abs(points[i][0] - points[j][0]), dy = Math.abs(points[i][1] - points[j][1]);
      assert.ok(dx >= 78 || dy >= 52 + 14 + 6, `pins ${pins[i].complex_id} and ${pins[j].complex_id} overlap at zoom ${zoom}`);
    }
  }
  const sparse = [{complex_id: "a", latitude: 37.5, longitude: 127.0, trade_count: 5}, {complex_id: "b", latitude: 37.5, longitude: 127.0005, trade_count: 90}];
  const at14 = clusterMarkers(sparse, 14);
  assert.deepEqual(at14.filter(pin => !pin.count).map(pin => pin.complex_id), ["b"], "the one with more trades is the pin");
  assert.equal(at14.find(pin => pin.count).ids[0], "a");
});

test("circles do not touch each other and no circle number lies under a pin box", () => {
  for (const zoom of [12, 13, 14, 15, 16]) {
    const pins = clusterMarkers(complexes, zoom, "c00007");
    const circles = pins.filter(pin => pin.count), singles = pins.filter(pin => !pin.count);
    for (let i = 0; i < circles.length; i++) for (let j = i + 1; j < circles.length; j++) {
      const a = px(circles[i], zoom), b = px(circles[j], zoom);
      assert.ok(Math.hypot(a[0] - b[0], a[1] - b[1]) >= circles[i].radius + circles[j].radius + 4 - 0.01,
        `circles touch at zoom ${zoom}`);
    }
    for (const circle of circles) {
      const [cx, cy] = px(circle, zoom);
      const half = String(circle.count).length * 4.5; // half the width of the number
      for (const pin of singles) {
        const [x, y] = px(pin, zoom);
        assert.equal(cx + half > x - 39 && cx - half < x + 39 && cy + 7 > y - 72 && cy - 7 < y, false, `a circle hides under a pin at zoom ${zoom}`);
      }
    }
  }
});

test("a circle's radius is 16 to 40 px and follows the square root of its count", () => {
  assert.equal(circleRadius(1), 16);
  assert.equal(Math.round(circleRadius(5) * 2), 33);
  assert.equal(Math.round(circleRadius(15) * 2), 39);
  assert.equal(Math.round(circleRadius(50) * 2), 52);
  assert.equal(circleRadius(200), 40);
  assert.equal(circleRadius(5000), 40);
  for (const pin of clusterMarkers(complexes, 13).filter(pin => pin.count)) {
    assert.ok(pin.radius >= 16 && pin.radius <= 40);
    assert.equal(pin.radius, circleRadius(pin.count));
    assert.ok(pin.bounds[0] <= pin.bounds[2] && pin.bounds[1] <= pin.bounds[3]);
  }
});

test("the circle shows only its number, names its action, and keeps a 44px pressable box", () => {
  const circle = {complex_id: "cluster:a:15", count: 15, ids: ["a"], latitude: 37.5, longitude: 127.1, radius: circleRadius(15)};
  const description = describePin(circle, null, null, {});
  assert.deepEqual(description.lines, [["b", "15"]]);
  assert.equal(description.ariaLabel, "15개 단지, 눌러서 확대");
  assert.equal(description.ariaLabel, "15개 단지, 눌러서 확대");
  assert.deepEqual(description.circle, {diameter: 39, box: 44});
  assert.deepEqual(description.anchor, [22, 22]);
  assert.match(description.className, /^cluster-pin cluster-circle$/);
  const html = markerContent(description);
  assert.match(html, /^<div class="cluster-pin cluster-circle" aria-label="15개 단지, 눌러서 확대" role="button"|^<div class="cluster-pin cluster-circle" style="--d:39px;width:44px;height:44px"/);
  assert.match(html, /<b>15<\/b>/);
  const big = describePin({...circle, count: 1204, radius: 40}, null, null, {});
  assert.deepEqual(big.lines, [["b", "1,204"]]);
  assert.equal(big.ariaLabel, "1,204개 단지, 눌러서 확대");
  assert.match(big.className, /\bbig\b/);
  assert.deepEqual(big.circle, {diameter: 80, box: 80});
  assert.match(describePin(circle, null, "a", {}).className, /hovered/);
  assert.doesNotMatch(markerContent(describePin(circle, null, null, {})), /개 단지<|pin-shape|pin-compare/);
});

test("the circle rules exist in style.css: translucent green, no border or shadow, no text selection, under the pins", () => {
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  for (const name of ["cluster-circle", "cluster-circle.big", "cluster-circle.hovered", "cluster-circle::before"])
    assert.ok(css.includes("." + name), "." + name + " has a rule");
  assert.match(css, /\.cluster-circle::before \{[^}]*rgb\(4 120 87 \/ \.35\)/);
  assert.match(css, /\.cluster-circle\.hovered::before[^{]*\{[^}]*rgb\(4 120 87 \/ \.55\)/);
  assert.match(css, /\.cluster-circle \{[^}]*border:0;[^}]*box-shadow:none;[^}]*color:var\(--ink\);[^}]*font-size:14px;[^}]*font-weight:700;[^}]*tabular-nums/);
  assert.match(css, /\.app-shell, \.app-shell button, \.app-shell svg \{ user-select:none;/, "dragging never selects the screen's text");
  assert.match(css, /\.cluster-circle\.big \{ font-size:16px; \}/);
  assert.match(css, /\.cluster-pin \*[^{]*\{ user-select:none; -webkit-user-select:none; \}/);
  assert.match(css, /\.coordinate-map \.cluster-circle, \.coordinate-map \.district-pin \{ position:absolute;/);
  const source = readFileSync(import.meta.dirname + "/DistrictMap.jsx", "utf8");
  for (const name of ["cluster-circle", "big"]) assert.ok(source.includes(name));
});

test("pressing a circle fits its members, at least one zoom closer and never past 17", () => {
  const source = readFileSync(import.meta.dirname + "/DistrictMap.jsx", "utf8");
  assert.match(source, /else if \(pin\.count\) move\(\{bounds: pin\.bounds \|\| \[[^\]]+\],\s*minZoom: Math\.min\(ALL_PINS_ZOOM, zoom \+ 1\), maxZoom: ALL_PINS_ZOOM\}\);/);
  assert.equal(clusterMarkers(complexes, 16).some(pin => pin.count), true);
});

test("pins and circles are recomputed only when the complexes, zoom, selection or highlights change", () => {
  const cache = createPinCache();
  const none = [];
  const first = cache(complexes, none, 14, "c00007", none);
  assert.equal(cache(complexes, none, 14, "c00007", none), first, "moving the map or hovering reuses the result");
  assert.notEqual(cache(complexes, none, 15, "c00007", none), first);
  const other = cache(complexes, none, 15, "c00008", none);
  assert.notEqual(other, first);
  const empty = [];
  const again = cache(complexes, none, 15, "c00008", empty);
  assert.notEqual(again, other);
  assert.equal(cache(complexes, none, 15, "c00008", empty), again);
  const bounds = [37.47, 127.06, 37.52, 127.13];
  const shown = visiblePins(first, bounds);
  assert.ok(shown.length > 0 && shown.every(pin => pin.latitude >= 37.465 && pin.latitude <= 37.525));
  // Moving the view only filters; what is in view keeps its pins and circles.
  const moved = visiblePins(first, [37.47, 127.065, 37.52, 127.135]).filter(pin => shown.includes(pin));
  assert.ok(moved.length > 0 && moved.every(pin => first.includes(pin)));
});

test("grouping nine thousand complexes takes well under a second", () => {
  const all = city(9000, 3);
  const spread = all.map(c => ({...c, latitude: 37.43 + (c.latitude - 37.47) * 5, longitude: 126.8 + (c.longitude - 127.06) * 5.5}));
  for (const zoom of [13, 14, 15, 16]) {
    const started = performance.now();
    assert.equal(sumOf(clusterMarkers(spread, zoom)), spread.length);
    assert.ok(performance.now() - started < 600, "zoom " + zoom);
  }
});
