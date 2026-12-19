import { test } from "node:test";
import assert from "node:assert/strict";
import { adjacentForecastMonths, hasContinuousBand, publicComparisonProfile, sanitizeForecast } from "./publicForecast.mjs";
import { horizonExplanation, pickReturn } from "./display.mjs";
import { readHomes } from "./staticData.js";

const months = [3, 6, 12, 24, 36, 48, 60];
const data = {
  as_of: "2024-12", reference_price_manwon: 10000,
  forecasts: months.map(months => ({months, price_manwon: 10000 + months, return_percent: months / 100})),
  explanation: {school_reference: {count: 24},
    horizons: months.map(months => ({months, factors: [], sentences: [String(months)]}))}
};

test("only served public forecasts and explanations survive a mixed cached response", () => {
  const result = sanitizeForecast(data);
  assert.deepEqual(result.forecasts, data.forecasts.slice(0, 3));
  assert.deepEqual(result.explanation.horizons, data.explanation.horizons.slice(0, 3));
  assert.equal(result.explanation.school_reference.count, 24);
  assert.equal(result.as_of, "2024-12");
  assert.equal(horizonExplanation(data.explanation, 24), null);
  assert.deepEqual(sanitizeForecast(result), result);
  assert.equal(sanitizeForecast({...data, forecasts: data.forecasts.slice(3)}), null);
  assert.equal(sanitizeForecast(undefined), undefined);
  assert.equal(sanitizeForecast(null), null);
  assert.equal(sanitizeForecast({...data, reference_price_manwon: Infinity}), null);
  assert.equal(sanitizeForecast({...data, forecasts: [null, {...data.forecasts[0], price_manwon: NaN}]}), null);
});

test("detail and comparison charts never bridge a missing forecast or interval", () => {
  const points = months => months.map(months => ({months, lowPrice: 10, highPrice: 20}));
  for (const [from, to] of [[0, 3], [3, 6], [6, 12]]) assert.ok(adjacentForecastMonths(from, to));
  for (const [from, to] of [[0, 6], [0, 12], [3, 12], [12, 24]]) assert.ok(!adjacentForecastMonths(from, to));
  for (const valid of [[3], [3, 6], [3, 6, 12]]) assert.ok(hasContinuousBand(points(valid)));
  for (const invalid of [[], [3, 12], [6, 12], [12]]) assert.ok(!hasContinuousBand(points(invalid)));
  const partial = points([3, 6, 12]);
  delete partial[1].lowPrice;
  assert.ok(!hasContinuousBand(partial));
});

test("invalid interval endpoints never replace the valid point forecast", () => {
  const point = data.forecasts[0];
  const result = (low, high) => sanitizeForecast({...data, forecasts: [{...point,
    low_price_manwon: low, high_price_manwon: high, low_return_percent: low, high_return_percent: high
  }]}).forecasts[0];
  for (const pair of [[1, null], [undefined, 2], [2, 1], [NaN, 1], [1, Infinity], ["1", 2]]) {
    assert.deepEqual(result(...pair), point);
  }
  assert.equal(result(1, 1).low_price_manwon, 1);
  assert.equal(result(1, 2).high_price_manwon, 2);
});

test("cached sort values and marker fallback ignore research horizons", async t => {
  const returns = {3: 0, 6: null, 24: 98, 60: 99};
  t.mock.method(globalThis, "fetch", async url => Response.json(url.startsWith("/api/complexes?")
    ? [{complex_id: "test", returns, sort_returns: returns}] : []));
  for (let i = 0; i < 2; i++) {
    const [row] = await readHomes(["test"]);
    assert.deepEqual(row.returns, {3: 0});
    assert.deepEqual(row.sort_returns, {3: 0});
  }
  assert.deepEqual(pickReturn(returns, 60), {months: 3, value: 0});
  assert.equal(pickReturn({24: 98}, 6), null);
});

test("saved comparisons retain compatibility with both account formats", () => {
  const comparisons = months.map(months => ({months}));
  const allowed = comparisons.slice(0, 3);
  assert.deepEqual(publicComparisonProfile({comparisons}), {comparisons: allowed});
  assert.deepEqual(publicComparisonProfile({comparison_lists: comparisons}), {comparison_lists: allowed});
});
