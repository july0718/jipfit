import test from "node:test";
import assert from "node:assert/strict";
import { SEOUL_ALL, unionBounds } from "./regionBounds.mjs";

test("the all-Seoul entry keeps its approved label", () => {
  assert.equal(SEOUL_ALL, "서울시 전체");
});

test("district boxes merge into one bounding box covering all of them", () => {
  const districts = [
    {name: "광진구", bounds: [37.52, 127.06, 37.58, 127.1]},
    {name: "강서구", bounds: [37.5, 126.8, 37.59, 126.87]},
    {name: "종로구", bounds: [37.57, 126.94, 37.61, 127.01]}
  ];
  assert.deepEqual(unionBounds(districts), [37.5, 126.8, 37.61, 127.1]);
  assert.deepEqual(unionBounds(districts.slice(0, 1)), [37.52, 127.06, 37.58, 127.1]);
  // The boxes themselves are not changed.
  assert.deepEqual(districts[1].bounds, [37.5, 126.8, 37.59, 126.87]);
});

test("missing, malformed or reversed boxes do not widen the Seoul bounds", () => {
  assert.equal(unionBounds([]), null);
  assert.equal(unionBounds(null), null);
  assert.equal(unionBounds([{name: "좌표 없음"}, {name: "null", bounds: null}, {name: "bad", bounds: [1, 2, 3]}]), null);
  assert.equal(unionBounds([{bounds: [NaN, 126, 37, 127]}, {bounds: [38, 127, 37, 126]}]), null);
  assert.deepEqual(unionBounds([
    {bounds: [37.5, 126.8, 37.59, 126.87]},
    {name: "좌표 없음"},
    {bounds: ["37.52", "127.06", "37.58", "127.1"]},
    {bounds: [38, 127, 37, 126]}
  ]), [37.5, 126.8, 37.59, 127.1]);
});
