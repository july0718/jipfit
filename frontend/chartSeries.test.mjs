import { test } from "node:test";
import assert from "node:assert/strict";
import { monthNum, monthLabel, monthlySeries, seriesExtremes, commonBase } from "./chartSeries.mjs";

const trade = (contract_date, price_manwon, extra = {}) => ({contract_date, price_manwon, ...extra});
const point = (label, price, count) => ({time: monthNum(label), label, price, count});
const missing = label => ({time: monthNum(label), label, price: null, count: 0});

test("monthNum and monthLabel round-trip across a year boundary", () => {
  assert.equal(monthNum("2024-12"), 2024 * 12 + 12);
  assert.equal(monthNum("2025-01"), monthNum("2024-12") + 1);
  for (const label of ["2024-01", "2024-12", "2025-01", "2026-07"]) {
    assert.equal(monthLabel(monthNum(label)), label);
  }
  assert.equal(monthLabel(2024 * 12 + 12), "2024-12");
  assert.equal(monthLabel(2025 * 12 + 1), "2025-01");
});

test("monthlySeries fills every month from the first trade to the last trade with exact shape", () => {
  const rows = [
    trade("2024-03-15", 120000),
    trade("2024-01-05", 90000),
    trade("2024-03-02", 100000),
    trade("2024-01-20", 110000),
    trade("2024-03-09", 110000)
  ];
  assert.deepEqual(monthlySeries(rows), [
    point("2024-01", 100000, 2), // even count: (90000 + 110000) / 2
    missing("2024-02"),
    point("2024-03", 110000, 3)  // odd count: middle of 100000, 110000, 120000
  ]);
  assert.deepEqual(Object.keys(monthlySeries(rows)[1]), ["time", "label", "price", "count"]);
});

test("monthlySeries ignores cancelled trades, non-positive prices and unusable rows", () => {
  const rows = [
    trade("2024-01-05", 100000),
    trade("2024-01-06", 120000),
    trade("2024-01-07", 999999, {is_cancelled: true}),
    trade("2024-01-08", 888888, {is_cancelled: 1}),
    trade("2024-01-09", 0),
    trade("2024-01-10", -5000),
    trade("2024-01-11", null),
    trade("2024-01-12", "not-a-number"),
    trade("2024-01-13", Infinity),
    trade("2024-01-14", NaN),
    // February has only invalid trades: it must remain a gap month.
    trade("2024-02-01", 500000, {is_cancelled: true}),
    trade("2024-02-02", 0),
    trade("2024-02-03", -1),
    // March has one valid trade plus a later cancelled one.
    trade("2024-03-01", 130000),
    trade("2024-03-02", 1, {is_cancelled: true}),
    null,
    {price_manwon: 100000},
    {contract_date: "2024-03-05"}
  ];
  assert.deepEqual(monthlySeries(rows), [
    point("2024-01", 110000, 2),
    missing("2024-02"),
    point("2024-03", 130000, 1)
  ]);
});

test("monthlySeries returns an empty list when no trade is valid", () => {
  assert.deepEqual(monthlySeries([]), []);
  assert.deepEqual(monthlySeries(null), []);
  assert.deepEqual(monthlySeries(undefined), []);
  assert.deepEqual(monthlySeries([
    trade("2024-02-01", 100000, {is_cancelled: true}),
    trade("2024-03-01", 0),
    trade("2024-03-02", -10)
  ]), []);
});

test("monthlySeries spans year boundaries without dropping months", () => {
  const rows = [trade("2024-11-10", 100000), trade("2025-02-10", 120000)];
  assert.deepEqual(monthlySeries(rows), [
    point("2024-11", 100000, 1),
    missing("2024-12"),
    missing("2025-01"),
    point("2025-02", 120000, 1)
  ]);
});

test("monthlySeries extends gaps through an explicit endMonth", () => {
  const rows = [trade("2024-01-10", 100000), trade("2024-03-10", 120000)];
  assert.deepEqual(monthlySeries(rows, "2024-05"), [
    point("2024-01", 100000, 1),
    missing("2024-02"),
    point("2024-03", 120000, 1),
    missing("2024-04"),
    missing("2024-05")
  ]);
  // A cancelled trade in a later month does not extend the default range.
  assert.deepEqual(monthlySeries([...rows, trade("2024-06-01", 999999, {is_cancelled: true})]).at(-1), point("2024-03", 120000, 1));
});

test("monthlySeries stops at an explicit endMonth and excludes later trades", () => {
  const rows = [trade("2024-01-10", 100000), trade("2024-03-10", 120000), trade("2024-06-10", 150000)];
  assert.deepEqual(monthlySeries(rows, "2024-04"), [
    point("2024-01", 100000, 1),
    missing("2024-02"),
    point("2024-03", 120000, 1),
    missing("2024-04")
  ]);
  // endMonth before the first valid trade month leaves no month to show.
  assert.deepEqual(monthlySeries(rows, "2023-12"), []);
  assert.deepEqual(monthlySeries(rows, "2024-01"), [point("2024-01", 100000, 1)]);
  // Tolerates a full date and a monthNum time for endMonth.
  assert.deepEqual(monthlySeries(rows, "2024-02-15"), [point("2024-01", 100000, 1), missing("2024-02")]);
  assert.deepEqual(monthlySeries(rows, monthNum("2024-02")), [point("2024-01", 100000, 1), missing("2024-02")]);
});

test("monthlySeries uses the median of unsorted prices for even and odd counts", () => {
  const even = monthlySeries([
    trade("2024-01-01", 400), trade("2024-01-02", 100),
    trade("2024-01-03", 300), trade("2024-01-04", 200)
  ]);
  assert.deepEqual(even, [point("2024-01", 250, 4)]);

  const odd = monthlySeries([
    trade("2024-01-01", 500), trade("2024-01-02", 100),
    trade("2024-01-03", 300)
  ]);
  assert.deepEqual(odd, [point("2024-01", 300, 3)]);
});

test("seriesExtremes returns the highest and lowest traded month points", () => {
  const series = monthlySeries([
    trade("2024-01-10", 100000),
    trade("2024-03-10", 120000),
    trade("2024-03-20", 130000), // March median 125000
    trade("2024-05-10", 90000)
  ]);
  const extremes = seriesExtremes(series);
  assert.deepEqual(extremes, {
    high: point("2024-03", 125000, 2),
    low: point("2024-05", 90000, 1)
  });
  // Gap months (price null, count 0) never become extremes.
  assert.equal(extremes.high.time, monthNum("2024-03"));
});

test("seriesExtremes ties go to the most recent month", () => {
  const series = monthlySeries([
    trade("2024-01-10", 100000), // low tie (older)
    trade("2024-02-10", 120000), // high tie (older)
    trade("2024-04-10", 100000), // low tie (newer)
    trade("2024-06-10", 120000)  // high tie (newer)
  ]);
  assert.deepEqual(seriesExtremes(series), {
    high: point("2024-06", 120000, 1),
    low: point("2024-04", 100000, 1)
  });
  // Same result when the series is handed over in reverse order.
  assert.deepEqual(seriesExtremes([...series].reverse()), {
    high: point("2024-06", 120000, 1),
    low: point("2024-04", 100000, 1)
  });
});

test("seriesExtremes returns null with fewer than two traded months or equal values", () => {
  assert.equal(seriesExtremes([]), null);
  assert.equal(seriesExtremes(null), null);
  // One traded month plus filled gap months is still fewer than two traded months.
  assert.equal(seriesExtremes(monthlySeries([trade("2024-01-10", 100000)], "2024-04")), null);
  // Two months with the same median are not an extreme pair.
  assert.equal(seriesExtremes(monthlySeries([trade("2024-01-10", 100000), trade("2024-03-10", 100000)])), null);
  // count 0 with a non-null price is not a traded month.
  assert.equal(seriesExtremes([point("2024-01", 100, 1), {time: monthNum("2024-02"), label: "2024-02", price: 999, count: 0}]), null);
});

test("commonBase returns the first month every series traded and each series' value then", () => {
  const a = monthlySeries([
    trade("2024-01-10", 100000),
    trade("2024-02-10", 190000), trade("2024-02-20", 210000), // February median 200000
    trade("2024-03-10", 300000)
  ]);
  const b = monthlySeries([
    trade("2024-02-10", 10000),
    trade("2024-03-10", 20000)
  ]);
  const c = monthlySeries([
    trade("2024-02-10", 1000000),
    trade("2024-04-10", 5000000)
  ]);
  const base = commonBase([a, b, c]);
  assert.deepEqual(base, {
    time: monthNum("2024-02"),
    label: "2024-02",
    values: [200000, 10000, 1000000]
  });
  assert.deepEqual(Object.keys(base), ["time", "label", "values"]);
  // values follow the order of the given series list.
  assert.deepEqual(commonBase([c, a, b]), {
    time: monthNum("2024-02"),
    label: "2024-02",
    values: [1000000, 200000, 10000]
  });
});

test("commonBase skips leading months that not every series traded", () => {
  const a = monthlySeries([
    trade("2024-01-10", 100000),
    trade("2024-02-10", 110000),
    trade("2024-03-10", 120000)
  ]);
  // b starts in February, c has a gap in February: only March is shared by all three.
  const b = monthlySeries([trade("2024-02-10", 50000), trade("2024-03-10", 60000)]);
  const c = monthlySeries([trade("2024-01-10", 900000), trade("2024-03-10", 990000)]);
  assert.deepEqual(commonBase([a, b, c]), {
    time: monthNum("2024-03"),
    label: "2024-03",
    values: [120000, 60000, 990000]
  });
  // With only a and c, January is shared.
  assert.deepEqual(commonBase([a, c]), {
    time: monthNum("2024-01"),
    label: "2024-01",
    values: [100000, 900000]
  });
  // A single series is its own baseline at its first traded month.
  assert.deepEqual(commonBase([b]), {
    time: monthNum("2024-02"),
    label: "2024-02",
    values: [50000]
  });
});

test("commonBase ignores months without trades even if a price is present", () => {
  const gapMonth = label => ({time: monthNum(label), label, price: 999999, count: 0});
  const a = [gapMonth("2024-01"), point("2024-02", 100000, 1)];
  const b = [gapMonth("2024-01"), point("2024-02", 200000, 2)];
  assert.deepEqual(commonBase([a, b]), {
    time: monthNum("2024-02"),
    label: "2024-02",
    values: [100000, 200000]
  });
});

test("commonBase returns null when there is no shared traded month", () => {
  const a = monthlySeries([trade("2024-01-10", 100000), trade("2024-02-10", 110000)]);
  const b = monthlySeries([trade("2024-03-10", 200000), trade("2024-04-10", 210000)]);
  assert.equal(commonBase([a, b]), null);
  // Overlapping ranges are not enough: only one series traded in each candidate month.
  const c = monthlySeries([trade("2024-02-10", 1), trade("2024-03-10", 2)]);
  const d = monthlySeries([trade("2024-01-10", 3), trade("2024-03-10", 4)]);
  assert.equal(commonBase([a, c, d]), null);
  assert.equal(commonBase([]), null);
  assert.equal(commonBase(null), null);
  assert.equal(commonBase([a, []]), null);
  assert.equal(commonBase([monthlySeries([]), monthlySeries([trade("2024-01-01", 100000)])]), null);
});
