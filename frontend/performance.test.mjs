import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";
import {
  DEFAULT_SORT, districtRows, formatCount, formatPercent, formatPp, hasLiveResults, liveStatus, monthNumber,
  nextSort, PERFORMANCE_SUMMARY_NOTE, pastError, readReport, readReportOnce, resetReportCache, sortRows, summaryRows,
  trendChart, trendTable, activeHorizons, priceRows, intervalValues, publicReport
} from "./performance.mjs";

const metric = (horizon, model, extra = {}) => ({
  horizon, model, eligible: 100, scored: 90, mae_pp: horizon + (model === "flat" ? 10 : 0), bias_pp: -1,
  direction_pct: 60, coverage_pct: 90, ...extra
});
const month = (value, horizon, mae_pp, model = "seoul") => ({month: value, horizon, model, mae_pp});

test("24-month range validation requires consistent pooled and individual fold coverage", () => {
  const folds = [{fold: "F2021", n: 100, coverage_pct: 70}, {fold: "F2022", n: 300, coverage_pct: 90}];
  const valid = {months: 24, status: "available", nominal_coverage_pct: 80, validation_n: 400,
    validation_coverage_pct: 85, folds};
  const report = changes => publicReport({range_24: {...valid, ...changes}}).range_24;
  assert.deepEqual(report({mae_pp: 42, folds: folds.map(row => ({...row, price_manwon: 1}))}), valid);
  for (const changes of [{status: "unavailable"}, {validation_coverage_pct: 83}, {validation_n: 399},
    {folds: []}, {folds: [folds[0], folds[0]]}, {folds: [null, folds[1]]},
    {folds: [{...folds[0], coverage_pct: 69}, folds[1]], validation_coverage_pct: 84.75}]) {
    assert.deepEqual(report(changes), {months: 24, status: "unavailable"});
  }
});

test("numbers use one decimal, grouped counts and a dash for missing values", () => {
  assert.equal(formatPp(7.633963915762447), "7.6%p");
  assert.equal(formatPp(-12.96), "-13.0%p");
  assert.equal(formatPp(-0.01), "0.0%p");
  assert.equal(formatPercent(61.25), "61.3%");
  assert.equal(formatCount(23255), "23,255");
  assert.equal(formatCount(0), "0");
  for (const empty of [null, undefined, NaN]) {
    assert.deepEqual([formatPp(empty), formatPercent(empty), formatCount(empty)], ["—", "—", "—"]);
  }
});

test("the summary puts the model beside the unchanged price for every horizon", () => {
  const rows = summaryRows([metric(3, "seoul"), metric(3, "flat"), metric(12, "seoul")]);
  assert.deepEqual(rows.map(r => [r.horizon, r.mae_pp, r.flat_mae_pp, r.scored]),
    [[3, 3, 13, 90], [6, null, null, null], [12, 12, null, 90]]);
});

test("district rows sort by any column, best MAE first by default, with missing values last", () => {
  const rows = districtRows([
    metric(3, "seoul", {district: "1", name: "중구", mae_pp: 5, scored: 10}),
    metric(3, "seoul", {district: "2", name: "강남구", mae_pp: 9, scored: 30}),
    metric(3, "seoul", {district: "3", name: "노원구", mae_pp: null, scored: 20}),
    metric(3, "seoul", {district: "4", name: "광진구", mae_pp: 5, scored: 40}),
    metric(3, "flat", {district: "1", name: "중구"}),
    metric(6, "seoul", {district: "1", name: "중구"})
  ], 3);
  const names = sort => sortRows(rows, sort).map(r => r.name);
  assert.deepEqual(names(DEFAULT_SORT), ["광진구", "중구", "강남구", "노원구"]);
  assert.deepEqual(names(nextSort(DEFAULT_SORT, "mae_pp")), ["강남구", "광진구", "중구", "노원구"]);
  assert.deepEqual(nextSort(DEFAULT_SORT, "scored"), {key: "scored", ascending: true});
  assert.deepEqual(names({key: "scored", ascending: false}), ["광진구", "강남구", "노원구", "중구"]);
  assert.deepEqual(names({key: "name", ascending: true}), ["강남구", "광진구", "노원구", "중구"]);
  assert.deepEqual(names({key: "name", ascending: false}), ["중구", "노원구", "광진구", "강남구"]);
  assert.equal(rows[0].name, "중구", "sorting leaves its input alone");
});

test("the trend chart places months and values and breaks lines at gaps", () => {
  const data = [
    month("2025-11", 3, 10), month("2025-12", 3, 0), month("2026-02", 3, 20), month("2025-11", 6, 15),
    month("2025-12", 6, 5), month("2025-11", 3, 99, "flat")
  ];
  assert.equal(monthNumber("2026-01") - monthNumber("2025-12"), 1);
  const size = {width: 100, height: 100, left: 10, right: 10, top: 10, bottom: 10};
  const chart = trendChart(data, size);
  assert.deepEqual(chart.yTicks.map(t => t.value), [0, 5, 10, 15, 20]);
  assert.deepEqual([chart.yTicks[0].y, chart.yTicks.at(-1).y], [90, 10]);
  const [three, six, twelve] = chart.series;
  // x follows the calendar: December is one of the three month steps from November to February.
  assert.deepEqual(three.points.map(p => [p.x, p.y]), [[10, 50], [10 + 1 / 3 * 80, 90], [90, 10]]);
  assert.deepEqual(three.segments.map(([a, b]) => [a.month, b.month]), [["2025-11", "2025-12"]]);
  assert.equal(six.segments.length, 1);
  assert.deepEqual(twelve.points, []);
  assert.deepEqual(chart.xTicks.map(t => t.month), ["2025-11", "2025-12", "2026-02"]);
  assert.equal(trendChart([month("2025-04", 3, 1)], size).series[0].points[0].x, 50);
  assert.equal(trendChart([], size), null);
});

test("a long trend names at most five months including the latest", () => {
  const months = Array.from({length: 15}, (_, i) => {
    const n = monthNumber("2025-04") + i;
    return Math.floor(n / 12) + "-" + String(n % 12 + 1).padStart(2, "0");
  });
  const chart = trendChart(months.map(m => month(m, 3, 7.5)));
  assert.equal(chart.xTicks.length, 5);
  assert.equal(chart.xTicks.at(-1).month, "2026-06");
  assert.ok(chart.series[0].points.every(p => p.x >= chart.left && p.x <= chart.width - chart.right));
});

test("the trend table lists each month with its three horizons", () => {
  assert.deepEqual(trendTable([month("2025-05", 3, 2), month("2025-04", 12, 4), month("2025-04", 3, 1),
    month("2025-04", 3, 50, "flat")]),
    [{month: "2025-04", values: [1, null, 4]}, {month: "2025-05", values: [2, null, null]}]);
});

test("the live section says whether recording, waiting or scored", () => {
  const empty = {first_month: null, by_horizon: [], next_result: {}};
  assert.equal(liveStatus(empty), "다음 일간 갱신(매일 06:00)부터 예측을 기록합니다.");
  assert.equal(hasLiveResults(empty), false);
  const waiting = {first_month: "2026-12", next_result: {3: "2027-05"}, by_horizon: [{horizon: 3, eligible: 0}]};
  assert.equal(liveStatus(waiting), "2026-12부터 기록 중 · 첫 3개월 결과 2027-05");
  assert.equal(hasLiveResults(waiting), false);
  const scored = {first_month: "2026-12", next_result: {6: "2027-08"}, by_horizon: [{horizon: 3, eligible: 4}]};
  assert.equal(liveStatus(scored), "2026-12부터 기록 중");
  assert.equal(hasLiveResults(scored), true);
});

test("the report is read without caching and failures carry the server's message", async t => {
  const seen = [];
  const replies = [Response.json({live: {first_month: "2026-12"}}), Response.json({detail: "점검 중입니다."}, {status: 503}),
    new Response("<html>", {status: 502})];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    seen.push([url, options.cache]);
    return replies.shift();
  });
  assert.equal((await readReport()).live.first_month, "2026-12");
  await assert.rejects(readReport(), /점검 중입니다\./);
  await assert.rejects(readReport(), /서버에 연결할 수 없습니다\./);
  assert.deepEqual(seen, Array(3).fill(["/api/performance", "no-store"]));
});

test("the public worker forwards only reads of the performance report", async t => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async url => {
    seen.push(String(url));
    return Response.json({ok: true});
  });
  const env = {API_ORIGIN: "https://api.example.test"};
  const ask = method => worker.fetch(new Request("https://site.example.test/api/performance", {method}), env);
  assert.equal((await ask("GET")).status, 200);
  assert.equal((await ask("POST")).status, 405);
  assert.deepEqual(seen, ["https://api.example.test/api/performance"]);
});

test("readReportOnce caches one session request and pastError reads official seoul mae_pp", async t => {
  resetReportCache();
  let calls = 0;
  const payload = {
    backtest: {
      official: {
        by_horizon: [
          metric(3, "seoul", {mae_pp: 4.2}),
          metric(6, "flat", {mae_pp: 12.1}),
          metric(6, "seoul", {mae_pp: 5.8})
        ]
      }
    }
  };
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return Response.json(payload);
  });
  const first = await readReportOnce();
  const second = await readReportOnce();
  assert.equal(calls, 1);
  assert.equal(first, second);
  assert.equal(pastError(first, 6), 5.8);
  assert.equal(pastError(first, 12), null);
  assert.equal(pastError({backtest: {official: null}}, 6), null);
  resetReportCache();
});

test("the performance screen carries the approved interpretation word for word", () => {
  assert.equal(PERFORMANCE_SUMMARY_NOTE,
    "3·6개월 예측은 과거 검증의 모든 기간에서 '가격 그대로'와 '최근 추세 연장'보다 오차가 작았습니다. " +
    "1년 예측은 2016~2020 같은 꾸준한 시기에는 더 정확했지만, 시장 방향이 바뀐 2021~2025에는 단순 추세 연장보다 오차가 컸습니다.");
});

test("old reports cannot expose extra horizons through cache, tables, trend axes or live status", async t => {
  const rows = [24, 36, 48, 60, 9].map(h => month("2024-02", h, 500));
  const report = {backtest: {official: {by_horizon: rows, by_district: rows}, trend: {by_month: rows}},
    live: {by_horizon: [metric(24, "seoul")], next_result: {3: "2024-03", 24: "2026-12"}}};
  assert.deepEqual(activeHorizons(rows), [3, 6, 12]);
  assert.equal(pastError(report, 24), null);
  assert.equal(hasLiveResults(report.live), false);
  assert.deepEqual(districtRows(rows, 24), []);
  assert.equal(trendChart(rows), null);
  assert.deepEqual(trendTable(rows), []);
  resetReportCache();
  t.after(resetReportCache);
  t.mock.method(globalThis, "fetch", async () => Response.json(report));
  const {backtest, live} = await readReportOnce();
  assert.deepEqual(backtest.official.by_horizon, []);
  assert.deepEqual(backtest.official.by_district, []);
  assert.deepEqual(backtest.trend.by_month, []);
  assert.deepEqual(live.by_horizon, []);
  assert.deepEqual(live.next_result, {3: "2024-03"});
});

test("price rows preserve source, horizon, model, dates and sample size without averaging", () => {
  const values = {price_status: "ok", price_n: 4, price_mape_pct: 20, price_medape_pct: 15};
  const official = {test_start: "2024-01", test_end: "2024-03", as_of: "2025-05", model_sha256: "past",
    by_horizon: [metric(3, "flat"), metric(3, "seoul", values), metric(24, "seoul", values)]};
  assert.deepEqual(priceRows(official, true)[0], {horizon: 3, model: "past", start: "2024-01",
    end: "2024-03", asOf: "2025-05", mean: "20.0%", median: "15.0%", count: "4"});
  const live = priceRows({by_horizon: [
    {horizon: 3, ...values, model_sha256: "a", price_start: "2025-01", price_end: "2025-02", price_as_of: "2025-07"},
    {horizon: 3, ...values, model_sha256: "b", price_n: 24, price_mape_pct: 0},
    {horizon: 6, ...values, price_status: "pending", price_n: 0}, {horizon: 12, ...values, price_n: 0}
  ]});
  assert.deepEqual(live.map(r => [r.horizon, r.model, r.mean, r.count]), [
    [3, "a", "20.0%", "4"], [3, "b", "0.0%", "24"], [6, undefined, "집계 대기", "0"], [12, undefined, "자료 부족", "0"]
  ]);
  assert.equal(live[0].asOf, "2025-07");
  assert.ok(priceRows(null).every(r => r.median === "자료 부족" && r.count === "—"));
});

test("interval coverage requires a valid denominator independent of scored coverage", () => {
  const [row] = summaryRows([metric(3, "seoul", {eligible: 10, scored: 8, coverage_pct: 80,
    interval80_n: 5, interval80_coverage_pct: 60})]);
  assert.deepEqual([row.coverage_pct, row.interval80_n, row.interval80_coverage_pct], [80, 5, 60]);
  for (const invalid of [{coverage_pct: 80}, {interval80_n: 0, interval80_coverage_pct: 80},
    {interval80_n: 5, interval80_coverage_pct: 110}]) {
    assert.equal(intervalValues(invalid).interval80_coverage_pct, null);
  }
});
