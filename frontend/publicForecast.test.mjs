import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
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

const range = {months: 24, as_of: data.as_of, low_price_manwon: 123000, high_price_manwon: 174000,
  low_return_percent: -10, high_return_percent: 20, coverage_pct: 63.8, validation_n: 1500};

test("range_24 accepts only matching, complete intervals and strips point fields", () => {
  const clean = fields => sanitizeForecast({...data, range_24: {...range, ...fields}});
  const valid = clean({price_manwon: 145000, return_percent: 10, model_version: "private"});
  assert.deepEqual(valid.range_24, range);
  assert.deepEqual(sanitizeForecast(valid), valid);
  assert.deepEqual(valid.forecasts.map(f => f.months), [3, 6, 12]);
  for (const fields of [{months: 12}, {as_of: "2025-01"}, {low_price_manwon: 0},
    {high_price_manwon: 110000}, {low_return_percent: NaN}, {high_return_percent: -11},
    {coverage_pct: 101}, {coverage_pct: -1}, {validation_n: 0}, {validation_n: 1.5},
    ...Object.keys(range).map(key => ({[key]: null}))]) {
    assert.deepEqual(clean(fields), sanitizeForecast(data));
  }
});

test("24-month sale card and chart show a standalone interval even below 70% coverage", () => {
  const {outputFiles} = buildSync({
    entryPoints: ["ComplexDetail", "PriceCharts"].map(name => import.meta.dirname + "/" + name + ".jsx"),
    bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
  });
  const [{ForecastCard}, {ForecastTimeline}] = outputFiles.map(file => {
    const component = {exports: {}};
    new Function("module", "require", file.text)(component, createRequire(import.meta.url));
    return component.exports;
  });
  const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
  const forecast = {...data, range_24: range, model_version: "W2"};
  const card = render(ForecastCard, {home: {}, data: forecast, months: 24});
  assert.match(card, /aria-pressed="true">24개월/);
  assert.match(card, /12\.3억 ~ 17\.4억/);
  assert.match(card, /-10\.0% ~ \+20\.0%/);
  assert.match(card, /참고용 · 실측 포함률 약 64%/);
  assert.match(card, /1,500건/);
  assert.doesNotMatch(card, /W2|80%|forecast-reasons|forecast-table|후 예상 가격/);
  const shortCard = render(ForecastCard, {home: {}, data: {...data, explanation: null}, months: 12});
  assert.doesNotMatch(shortCard, /24개월/);
  const chart = render(ForecastTimeline, {rows: [], forecast, months: 24});
  assert.match(chart, /<rect /);
  assert.match(chart, /2026-12/);
  assert.doesNotMatch(chart, /<circle|<polygon|stroke-dasharray|80%/);
  const short = render(ForecastTimeline, {rows: [], forecast, months: 12});
  assert.match(short, /forecast-dot/);
  assert.doesNotMatch(short, /<rect |24개월/);
});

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
