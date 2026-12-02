import { test } from "node:test";
import assert from "node:assert/strict";
import { median, tradeSummary } from "./tradeSummary.mjs";

const TODAY = new Date(Date.UTC(2026, 11, 3)); // 2026-12-03
const trade = (contract_date, price_manwon, extra = {}) => ({contract_date, price_manwon, ...extra});
const many = (date, price, count) => Array.from({length: count}, () => trade(date, price));

test("median averages the middle pair of an even count", () => {
  assert.equal(median([]), null);
  assert.equal(median([3, 1, 2]), 2);
  assert.equal(median([4, 1, 3, 2]), 2.5);
});

test("empty rows give null values and zero counts", () => {
  assert.deepEqual(tradeSummary([], TODAY), {recentMedian: null, change1y: null, peak: null, count1y: 0, count3y: 0});
  assert.deepEqual(tradeSummary(null, TODAY), {recentMedian: null, change1y: null, peak: null, count1y: 0, count3y: 0});
});

test("cancelled and zero-price trades are ignored everywhere", () => {
  const rows = [
    ...many("2026-11-10", 100000, 3),
    trade("2026-11-11", 999999, {is_cancelled: true}),
    trade("2026-11-12", 0),
    trade("2026-11-13", null)
  ];
  const summary = tradeSummary(rows, TODAY);
  assert.equal(summary.recentMedian, 100000);
  assert.equal(summary.count1y, 3);
});

test("recent median needs three trades in the last three months", () => {
  assert.equal(tradeSummary(many("2026-11-10", 100000, 2), TODAY).recentMedian, null);
  assert.equal(tradeSummary(many("2026-11-10", 100000, 3), TODAY).recentMedian, 100000);
  // exactly three months before today still counts; one day earlier does not
  assert.equal(tradeSummary(many("2026-09-03", 100000, 3), TODAY).recentMedian, 100000);
  assert.equal(tradeSummary(many("2026-09-02", 100000, 3), TODAY).recentMedian, null);
});

test("change1y compares with the 3 months ending 12 months ago", () => {
  const rows = [...many("2026-11-10", 104000, 3), ...many("2025-10-20", 100000, 3)];
  const summary = tradeSummary(rows, TODAY);
  assert.ok(Math.abs(summary.change1y - 4) < 1e-9);
});

test("change1y is null when either period has fewer than three trades", () => {
  assert.equal(tradeSummary([...many("2026-11-10", 104000, 2), ...many("2025-10-20", 100000, 3)], TODAY).change1y, null);
  assert.equal(tradeSummary([...many("2026-11-10", 104000, 3), ...many("2025-10-20", 100000, 2)], TODAY).change1y, null);
});

test("year-ago window is 15 months back (inclusive) to 12 months back (exclusive)", () => {
  const recent = many("2026-11-10", 110000, 3);
  assert.notEqual(tradeSummary([...recent, ...many("2025-09-03", 100000, 3)], TODAY).change1y, null);
  assert.equal(tradeSummary([...recent, ...many("2025-09-02", 100000, 3)], TODAY).change1y, null);
  assert.notEqual(tradeSummary([...recent, ...many("2025-12-02", 100000, 3)], TODAY).change1y, null);
  assert.equal(tradeSummary([...recent, ...many("2025-12-03", 100000, 3)], TODAY).change1y, null);
});

test("peak ignores months with a single trade and reports the drop", () => {
  const rows = [
    trade("2021-10-05", 300000),                 // lone spike: ignored
    ...many("2022-03-10", 200000, 2),            // highest month with two trades
    ...many("2026-11-10", 180000, 3)
  ];
  const {peak} = tradeSummary(rows, TODAY);
  assert.equal(peak.month, "2022-03");
  assert.equal(peak.price, 200000);
  assert.ok(Math.abs(peak.change - -10) < 1e-9);
});

test("peak is null without a recent median or without a two-trade month", () => {
  assert.equal(tradeSummary(many("2022-03-10", 200000, 2), TODAY).peak, null);
  const lone = ["2026-10-01", "2026-11-02", "2026-12-01"].map(date => trade(date, 100000));
  const summary = tradeSummary(lone, TODAY);
  assert.equal(summary.recentMedian, 100000);
  assert.equal(summary.peak, null);
});

test("peak ties go to the later month", () => {
  const rows = [...many("2022-03-10", 200000, 2), ...many("2023-05-10", 200000, 2), ...many("2026-11-10", 150000, 3)];
  assert.equal(tradeSummary(rows, TODAY).peak.month, "2023-05");
});

test("count1y and count3y include the exact boundary day only", () => {
  const rows = [
    trade("2025-12-03", 100000), trade("2025-12-02", 100000),
    trade("2023-12-03", 100000), trade("2023-12-02", 100000)
  ];
  const summary = tradeSummary(rows, TODAY);
  assert.equal(summary.count1y, 1);  // only 2025-12-03
  assert.equal(summary.count3y, 3);  // all but 2023-12-02
});

test("month shifts clamp to the end of shorter months", () => {
  const march31 = new Date(Date.UTC(2026, 2, 31));
  // 3 months before 2026-03-31 is 2025-12-31; 1 month would clamp, so check a month-end today via 12-month rule
  assert.equal(tradeSummary(many("2025-12-31", 100000, 3), march31).recentMedian, 100000);
  assert.equal(tradeSummary(many("2025-12-30", 100000, 3), march31).recentMedian, null);
  const may31 = new Date(Date.UTC(2026, 4, 31));
  // 3 months before 05-31 is 02-28 (clamped), not 03-03
  assert.equal(tradeSummary(many("2026-02-28", 100000, 3), may31).recentMedian, 100000);
});
