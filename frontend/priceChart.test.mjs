import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
const months = [3, 6, 12, 24, 36, 48, 60];
const data = {
  as_of: "2024-12", reference_price_manwon: 10000,
  forecasts: months.map(months => ({months, price_manwon: 10000 + months, return_percent: months / 100})),
  explanation: {school_reference: {count: 24},
    horizons: months.map(months => ({months, factors: [], sentences: [String(months)]}))}
};

const range = {months: 24, as_of: data.as_of, low_price_manwon: 123000, high_price_manwon: 174000,
  low_return_percent: -10, high_return_percent: 20, coverage_pct: 63.8, validation_n: 1500};

const {outputFiles} = buildSync({
  entryPoints: ["PriceCharts"].map(name => import.meta.dirname + "/" + name + ".jsx"),
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
});
const [{ForecastTimeline, spreadLabels}] = outputFiles.map(file => {
  const component = {exports: {}};
  new Function("module", "require", file.text)(component, createRequire(import.meta.url));
  return component.exports;
});
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const count = (html, pattern) => (html.match(pattern) || []).length;

test("24-month chart joins the one-year forecast to the interval even below 70% coverage", () => {
  const forecast = {...data, range_24: range, model_version: "W2"};
  const chart = render(ForecastTimeline, {rows: [], forecast, months: 24});
  assert.equal(count(chart, /class="forecast-dot"/g), 3);
  assert.equal(count(chart, /class="range-funnel"/g), 1);
  assert.match(chart, /2026-12/);
  assert.match(chart, /상단 17\.4억/);
  assert.match(chart, /하단 12\.3억/);
  assert.match(chart, /중간 달의 범위를 계산한 값은 아닙니다/);
  assert.doesNotMatch(chart, /<rect |80%|14\.85|내 보증금|하락 가정/);
  const short = render(ForecastTimeline, {rows: [], forecast, months: 12});
  assert.match(short, /forecast-dot/);
  assert.doesNotMatch(short, /<rect |24개월|range-funnel|chart-legend|labelled-chart/);
});

test("the funnel starts at the one-year point or its valid interval", () => {
  const start = fields => {
    const forecast = {...data, range_24: range, forecasts: data.forecasts.map(f => f.months === 12 ? {...f, ...fields} : f)};
    const html = render(ForecastTimeline, {rows: [], forecast, months: 24});
    const points = html.match(/class="range-funnel" points="([^"]+)"/)[1].split(" ").map(p => p.split(",").map(Number));
    assert.equal(points.length, 4);
    assert.equal(points[0][0], points[3][0]);
    assert.ok(points[1][0] > points[0][0] && points[1][1] < points[2][1]);
    return points[3][1] - points[0][1];
  };
  assert.equal(start({}), 0);
  assert.ok(start({low_price_manwon: 9000, high_price_manwon: 12000}) > 0);
  assert.equal(start({low_price_manwon: 12000, high_price_manwon: 9000}), 0);
});

test("without a one-year forecast the standalone bar remains", () => {
  const forecast = {...data, range_24: range, forecasts: data.forecasts.filter(f => f.months !== 12)};
  const html = render(ForecastTimeline, {rows: [], forecast, months: 24});
  assert.equal(count(html, /<rect /g), 1);
  assert.match(html, /파란 막대는 24개월 후/);
  assert.doesNotMatch(html, /range-funnel|이어 그린|forecast-caution/);
});

test("the deposit overlay starts at zero and survives a missing forecast or range", () => {
  const props = {rows: [], months: 24, saleBase: 100000, dropPrice: 80000, deposit: 80000, startMonth: "2026-12"};
  for (const forecast of [null, undefined]) {
    const html = render(ForecastTimeline, {...props, forecast});
    assert.match(html, />0\.00<\/text>/);
    assert.match(html, />2028-12<\/text>/);
    assert.match(html, /보증금 8억/);
    assert.match(html, /가정 8억/);
    assert.match(html, /내가 정한 하락 가정<\/li>/);
    assert.doesNotMatch(html, /range-funnel|24개월 참고 범위|forecast-dot/);
  }
  const noRange = render(ForecastTimeline, {...props, forecast: data});
  assert.equal(count(noRange, /class="forecast-dot"/g), 3);
  assert.doesNotMatch(noRange, /range-funnel|<rect |NaN/);
  const invalid = render(ForecastTimeline, {...props, deposit: null, forecast: {...data, range_24: range}});
  assert.match(invalid, /range-funnel/);
  assert.doesNotMatch(invalid, /보증금 |내 보증금<\/li>|NaN/);
});

test("end labels keep their order and never overlap", () => {
  for (const ats of [[50, 50, 50, 50], [20, 21, 150, 152], [152, 152], [100, 30, 31, 99]]) {
    const placed = spreadLabels(ats.map(at => ({at})), 16, 20, 152);
    assert.deepEqual(placed.map(l => l.at), [...ats].sort((a, b) => a - b));
    placed.forEach((l, i) => {
      assert.ok(l.y >= 20 && l.y <= 152);
      if (i) assert.ok(l.y - placed[i - 1].y >= 16);
    });
  }
  assert.equal(spreadLabels([{at: 60}], 16, 20, 152)[0].y, 60);
});
