import test from "node:test";
import assert from "node:assert/strict";
import { highlightIndex, highlightPins } from "./mapHighlights.mjs";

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
