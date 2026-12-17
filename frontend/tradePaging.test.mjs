import test from "node:test";
import assert from "node:assert/strict";
import { TRADE_PAGE_SIZE, tradePage, tradePageCount } from "./tradePaging.mjs";

const rows = Array.from({length: 21}, (_, i) => i + 1);

test("trade history shows ten rows per page", () => {
  assert.equal(TRADE_PAGE_SIZE, 10);
  assert.deepEqual(tradePage(rows, 0), rows.slice(0, 10));
  assert.deepEqual(tradePage(rows, 1), rows.slice(10, 20));
  assert.deepEqual(tradePage(rows, 2), [21]);
});

test("pages count the remainder and a single page covers an empty or short history", () => {
  assert.equal(tradePageCount(rows), 3);
  assert.equal(tradePageCount(rows.slice(0, 20)), 2);
  assert.equal(tradePageCount(rows.slice(0, 11)), 2);
  assert.equal(tradePageCount(rows.slice(0, 10)), 1);
  assert.equal(tradePageCount([]), 1);
  assert.equal(tradePageCount(null), 1);
  assert.deepEqual(tradePage([], 0), []);
  assert.deepEqual(tradePage(rows.slice(0, 3), 0), [1, 2, 3]);
});

test("a page outside the history is clamped and a custom width works", () => {
  assert.deepEqual(tradePage(rows, 99), [21]);
  assert.deepEqual(tradePage(rows, -3), rows.slice(0, 10));
  assert.deepEqual(tradePage(rows, 0, 5), [1, 2, 3, 4, 5]);
  assert.equal(tradePageCount(rows, 5), 5);
  // The reader never changes the rows it pages through.
  assert.equal(rows.length, 21);
  assert.equal(rows[0], 1);
});
