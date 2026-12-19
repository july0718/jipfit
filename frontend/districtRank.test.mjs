import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { rankOf } from "./districtRank.mjs";

const gu = (name, summary) => ({name, summary});
const sample = [
  gu("가", {apt_index_change_12m: 10, index_month: "2026-10"}),
  gu("나", {apt_index_change_12m: 20, index_month: "2026-10"}),
  gu("다", {apt_index_change_12m: 20, index_month: "2026-10"}),
  gu("라", {apt_index_change_12m: -5, index_month: "2026-10"}),
  gu("마", {apt_index_change_12m: null, index_month: "2026-10"}),
  gu("바", {apt_index_change_12m: 99, index_month: "2026-09"}),
  gu("사", undefined)
];

test("rank: largest is 1st, ties share a rank, missing values and other base months are left out", () => {
  const a = rankOf(sample, "가", "apt_index_change_12m", "index_month");
  assert.equal(a.rank, 3);
  assert.equal(a.total, 4);
  assert.equal(rankOf(sample, "나", "apt_index_change_12m", "index_month").rank, 1);
  assert.equal(rankOf(sample, "다", "apt_index_change_12m", "index_month").rank, 1);
  assert.equal(rankOf(sample, "라", "apt_index_change_12m", "index_month").rank, 4);
  assert.equal(a.min, -5);
  assert.equal(a.max, 20);
  assert.equal(a.median, 15);
  // without monthKey the 2026-09 district counts too
  assert.equal(rankOf(sample, "가", "apt_index_change_12m").rank, 4);
  assert.equal(rankOf(sample, "가", "apt_index_change_12m").total, 5);
});

test("ties after the top share a rank and skip the next one (1, 2, 2, 4)", () => {
  const rows = [30, 20, 20, 10].map((v, i) => gu("g" + i, {trades_1y: v}));
  assert.deepEqual(rows.map(d => rankOf(rows, d.name, "trades_1y").rank), [1, 2, 2, 4]);
});

test("rank is null for a district without a value or a summary", () => {
  assert.equal(rankOf(sample, "마", "apt_index_change_12m", "index_month"), null);
  assert.equal(rankOf(sample, "사", "apt_index_change_12m", "index_month"), null);
  assert.equal(rankOf(sample, "없음", "apt_index_change_12m"), null);
  assert.equal(rankOf(undefined, "가", "x"), null);
});

test("position is 0 at the lowest, 100 at the highest and 50 when all values are equal", () => {
  const low = rankOf(sample, "라", "apt_index_change_12m", "index_month");
  const high = rankOf(sample, "나", "apt_index_change_12m", "index_month");
  assert.equal(low.position, 0);
  assert.equal(high.position, 100);
  assert.equal(rankOf(sample, "가", "apt_index_change_12m", "index_month").position, 60);
  assert.equal(low.medianPosition, 80);
  const same = [gu("a", {trades_1y: 7}), gu("b", {trades_1y: 7})];
  const stat = rankOf(same, "a", "trades_1y");
  assert.equal(stat.position, 50);
  assert.equal(stat.medianPosition, 50);
  assert.equal(stat.rank, 1);
});

test("a single district has a value but no rank", () => {
  const stat = rankOf([gu("a", {trades_1y: 7})], "a", "trades_1y");
  assert.equal(stat.value, 7);
  assert.equal(stat.rank, null);
  assert.equal(stat.total, 1);
});

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const {DistrictSummary} = load("ComplexList.jsx");
const render = props => renderToStaticMarkup(React.createElement(DistrictSummary, props));

const full = {apt_index_change_3m: 4.59, apt_index_change_12m: 14.59, index_month: "2026-10",
  jeonse_index_change_12m: 3.2, jeonse_month: "2026-10", trades_1y: 1234, trades_3y: 9010};
const seoul = [
  gu("동대문구", full),
  gu("송파구", {...full, apt_index_change_3m: -1.2, apt_index_change_12m: 2, jeonse_index_change_12m: 8, trades_1y: 5000}),
  gu("도봉구", {...full, apt_index_change_12m: -3, jeonse_index_change_12m: null, trades_1y: 300})
];

test("expanded card shows head, rows, rank badge, range and the basis text", () => {
  const html = render({district: seoul[0], districts: seoul, narrow: false});
  assert.match(html, /동대문구 시장 요약/);
  assert.match(html, /서울 3개 구 비교/);
  assert.match(html, /매매지수 1년/);
  assert.match(html, /3개월 \+4\.59%/);
  assert.match(html, /aria-label="서울 3개 구 중 1위"/);
  assert.match(html, /전세지수 1년/);
  assert.match(html, /2026-10 기준/);
  assert.match(html, /거래 1년/);
  assert.match(html, /1,234건/);
  assert.match(html, /aria-expanded="true"/);
  assert.match(html, /기준 보기/);
  assert.match(html, /세로선은 비교한 구의 중앙값입니다\./);
  assert.match(html, /3년 거래 9,010건/);
  assert.match(html, /한국부동산원 지수\(예측 입력 2026-10 기준\)와\s*취소를 뺀 실거래 건수입니다\./);
  assert.match(html, /class="district-bar" aria-hidden="true"/);
  assert.doesNotMatch(html, /추천|강세|좋음|전망/);
});

test("the 1-year forecast average has the same bar but never a rank", () => {
  const withForecast = seoul.map((item, i) => ({...item, summary: {...item.summary, forecast_return_12m: [8.41, 12.6, 11][i]}}));
  const html = render({district: withForecast[0], districts: withForecast, narrow: false});
  const row = html.split('<div class="district-row">').at(-1).split("<details")[0];
  assert.match(row, /1년 예측/);
  assert.match(row, /단지 예측 평균/);
  assert.match(row, /\+8\.41%/);
  assert.match(row, /class="district-bar"/);
  assert.match(row, /\+12\.60%/);
  assert.doesNotMatch(row, /\d위/);
  assert.match(html, /순위를 붙이지 않았습니다/);
  assert.match(html, /방향을 가늠하는 참고로만 보세요/);
  assert.equal((html.match(/class="district-bar"/g)).length, 4);
  assert.doesNotMatch(render({district: seoul[0], districts: seoul}), /1년 예측/, "an older API has no such row");
});

test("narrow card starts as one line with aria-expanded false", () => {
  const html = render({district: seoul[0], districts: seoul, narrow: true});
  assert.match(html, /동대문구 · 매매 1년 \+14\.59% · 서울 1위/);
  assert.match(html, /aria-expanded="false"/);
  assert.doesNotMatch(html, /기준 보기/);
});

test("with one district only values show, no rank or bar; no summary renders nothing", () => {
  const html = render({district: seoul[0], districts: [seoul[0]], narrow: false});
  assert.match(html, /\+14\.59%/);
  assert.doesNotMatch(html, /위"|district-bar"|비교</);
  assert.equal(render({district: gu("x", undefined), districts: seoul}), "");
  assert.equal(render({district: null, districts: seoul}), "");
});

test("a falling district keeps the negative class", () => {
  const html = render({district: seoul[1], districts: seoul, narrow: false});
  assert.match(html, /<small class="negative">3개월 -1\.20%<\/small>/);
});

test("the rank badge never forces itself visible over a hidden pane", () => {
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  assert.doesNotMatch(css, /\.district-rank[^{}]*\{[^}]*visibility:visible/);
  assert.match(css, /\.district-rank:not\(\.shown\) \{ visibility:hidden; \}/);
});
