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
  entryPoints: ["ComplexDetail"].map(name => import.meta.dirname + "/" + name + ".jsx"),
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
});
const [{ForecastCard}] = outputFiles.map(file => {
  const component = {exports: {}};
  new Function("module", "require", file.text)(component, createRequire(import.meta.url));
  return component.exports;
});
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const count = (html, pattern) => (html.match(pattern) || []).length;

test("24-month sale card joins the one-year forecast to the interval even below 70% coverage", () => {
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
});
