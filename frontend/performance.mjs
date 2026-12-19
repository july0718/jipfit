import { validRangeValidation } from "./publicForecast.mjs";

// Pure calculations of the "예측 성능" dialog: formatting, table rows, sorting and chart coordinates.
export const HORIZONS = Object.freeze([3, 6, 12]);
export const DEFAULT_SORT = {key: "mae_pp", ascending: true};
const EMPTY = "—";

// Fixed interpretation shown above the summary table (approved wording).
export const PERFORMANCE_SUMMARY_NOTE =
  "3·6개월 예측은 과거 검증의 모든 기간에서 '가격 그대로'와 '최근 추세 연장'보다 오차가 작았습니다. " +
  "1년 예측은 2016~2020 같은 꾸준한 시기에는 더 정확했지만, 시장 방향이 바뀐 2021~2025에는 단순 추세 연장보다 오차가 컸습니다.";

export const activeHorizons = () => HORIZONS;
const publicRows = rows => Array.isArray(rows) ? rows.filter(row => HORIZONS.includes(row?.horizon)) : [];

function rangeReport(row) {
  const unavailable = {months: 24, status: "unavailable"};
  if (row?.status !== "available" || !validRangeValidation(row) ||
      !Array.isArray(row.folds) || row.folds.length < 2) return unavailable;
  const folds = [], seen = new Set();
  let total = 0, covered = 0;
  for (const item of row.folds) {
    const {fold, n, coverage_pct: pct} = item ?? {};
    if (typeof fold !== "string" || !/^F\d{4}$/.test(fold) || seen.has(fold) ||
        !validN(n) || !Number.isFinite(pct) || pct < 70 || pct > 90) return unavailable;
    seen.add(fold);
    folds.push({fold, n, coverage_pct: pct});
    total += n;
    covered += pct * n;
  }
  if (total !== row.validation_n || Math.abs(covered / total - row.validation_coverage_pct) > 1e-6) return unavailable;
  return {months: 24, status: "available", nominal_coverage_pct: 80, validation_n: total,
    validation_coverage_pct: row.validation_coverage_pct, folds};
}

// Filter before caching, including fields that can affect chart axes and live status.
export function publicReport(report) {
  const {official, trend} = report?.backtest ?? {};
  const live = report?.live ?? {};
  return {
    current_model: report?.current_model ?? {},
    range_24: rangeReport(report?.range_24),
    backtest: {
      official: official && {...official, by_horizon: publicRows(official.by_horizon),
        by_district: publicRows(official.by_district)},
      trend: trend && {...trend, by_month: publicRows(trend.by_month)}
    },
    live: {...live, by_horizon: publicRows(live.by_horizon),
      next_result: Object.fromEntries(HORIZONS.filter(h => live.next_result?.[h] != null)
        .map(h => [h, live.next_result[h]]))}
  };
}

export async function readReport(signal) {
  const response = await fetch("/api/performance", {signal, cache: "no-store"});
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "서버에 연결할 수 없습니다.");
  }
  return publicReport(await response.json());
}

let cachedReport;
export function readReportOnce() {
  if (!cachedReport) {
    cachedReport = readReport().catch(err => {
      cachedReport = null;
      throw err;
    });
  }
  return cachedReport;
}
export function resetReportCache() {
  cachedReport = null;
}

export function pastError(report, months) {
  const rows = report?.backtest?.official?.by_horizon;
  if (!HORIZONS.includes(Number(months)) || !Array.isArray(rows)) return null;
  const hit = rows.find(row => Number(row.horizon) === Number(months) && row.model === "seoul");
  return hit && !missing(hit.mae_pp) ? Number(hit.mae_pp) : null;
}

const missing = value => value === null || value === undefined || !Number.isFinite(Number(value));

function oneDecimal(value) {
  const text = Number(value).toFixed(1);
  return text === "-0.0" ? "0.0" : text;
}

export const formatPp = value => missing(value) ? EMPTY : oneDecimal(value) + "%p";
export const formatPercent = value => missing(value) ? EMPTY : oneDecimal(value) + "%";
export const formatCount = value => missing(value) ? EMPTY : Number(value).toLocaleString("ko-KR");

const insufficient = "자료 부족";
const validN = n => Number.isSafeInteger(n) && n > 0;

export function intervalValues(row) {
  const {interval80_n: n, interval80_coverage_pct: pct} = row ?? {};
  return validN(n) && Number.isFinite(pct) && pct >= 0 && pct <= 100
    ? {interval80_n: n, interval80_coverage_pct: pct}
    : {interval80_n: null, interval80_coverage_pct: null};
}

// Keep each server aggregate intact. Never combine models or derive price errors from MAE.
export function priceRows(source, official = false) {
  const rows = publicRows(source?.by_horizon).filter(row => !official || row.model === "seoul");
  return HORIZONS.flatMap(horizon => {
    const matches = rows.filter(row => row.horizon === horizon);
    return (matches.length ? matches : [{}]).map(row => {
      const {price_n: n, price_mape_pct: mean, price_medape_pct: median} = row;
      const ok = row.price_status === "ok" && validN(n) &&
        [mean, median].every(value => Number.isFinite(value) && value >= 0);
      const status = row.price_status === "pending" ? "집계 대기" : insufficient;
      return {
        horizon, model: row.model_sha256 ?? source?.model_sha256,
        start: row.price_start ?? source?.test_start, end: row.price_end ?? source?.test_end,
        asOf: row.price_as_of ?? source?.as_of,
        mean: ok ? formatPercent(mean) : status, median: ok ? formatPercent(median) : status,
        count: formatCount(validN(n) || n === 0 ? n : null)
      };
    });
  });
}

// One row per horizon: the model's figures beside the MAE of leaving the price unchanged (and drift when present).
export function summaryRows(byHorizon) {
  return activeHorizons(byHorizon).map(horizon => {
    const find = model => byHorizon.find(row => row.horizon === horizon && row.model === model);
    const seoul = find("seoul");
    const drift = find("drift");
    return {
      horizon,
      scored: seoul?.scored ?? null,
      mae_pp: seoul?.mae_pp ?? null,
      bias_pp: seoul?.bias_pp ?? null,
      direction_pct: seoul?.direction_pct ?? null,
      coverage_pct: seoul?.coverage_pct ?? null,
      ...intervalValues(seoul),
      flat_mae_pp: find("flat")?.mae_pp ?? null,
      ...(drift ? {drift_mae_pp: drift.mae_pp ?? null} : {})
    };
  });
}

export const districtRows = (byDistrict, horizon) =>
  publicRows(byDistrict).filter(row => row.horizon === horizon && row.model === "seoul");

export const nextSort = (current, key) =>
  current.key === key ? {key, ascending: !current.ascending} : {key, ascending: true};

// Missing values stay at the bottom in both directions; equal values keep the district name order.
export function sortRows(rows, {key, ascending}) {
  const byName = (a, b) => a.name.localeCompare(b.name, "ko");
  return [...rows].sort((a, b) => {
    if (key === "name") return ascending ? byName(a, b) : byName(b, a);
    const left = missing(a[key]), right = missing(b[key]);
    if (left || right) return left - right || byName(a, b);
    return (ascending ? a[key] - b[key] : b[key] - a[key]) || byName(a, b);
  });
}

export function monthNumber(month) {
  const [year, value] = month.split("-").map(Number);
  return year * 12 + value - 1;
}

const seoulMonths = byMonth => publicRows(byMonth).filter(row => row.model === "seoul" && !missing(row.mae_pp));

export function trendTable(byMonth) {
  const rows = seoulMonths(byMonth);
  return [...new Set(rows.map(row => row.month))].sort().map(month => ({
    month,
    values: HORIZONS.map(h => rows.find(row => row.month === month && row.horizon === h)?.mae_pp ?? null)
  }));
}

// Coordinates of the monthly MAE lines. The x axis is proportional to calendar months and the y axis
// starts at zero; a line breaks where a month has no value.
export function trendChart(byMonth, {width = 480, height = 220, left = 44, right = 30, top = 12, bottom = 28} = {}) {
  const rows = seoulMonths(byMonth);
  if (!rows.length) return null;
  const numbers = rows.map(row => monthNumber(row.month));
  const first = Math.min(...numbers), last = Math.max(...numbers);
  const largest = Math.max(...rows.map(row => row.mae_pp));
  const step = [0.5, 1, 2, 5, 10, 20, 50, 100].find(size => size * 4 >= largest) ?? Math.ceil(largest / 4);
  const high = Math.max(step, Math.ceil(largest / step) * step);
  const x = number => first === last ? (left + width - right) / 2
    : left + (number - first) / (last - first) * (width - left - right);
  const y = value => height - bottom - value / high * (height - top - bottom);
  const months = trendTable(byMonth).map(row => row.month);
  const every = Math.ceil(months.length / 5);
  return {
    width, height, left, right,
    yTicks: Array.from({length: Math.round(high / step) + 1}, (_, i) => ({value: i * step, y: y(i * step)})),
    // Labels count back from the latest month, so it is always named.
    xTicks: months.filter((_, i) => (months.length - 1 - i) % every === 0)
      .map(month => ({month, x: x(monthNumber(month))})),
    series: HORIZONS.map(horizon => {
      const points = rows.filter(row => row.horizon === horizon)
        .sort((a, b) => a.month.localeCompare(b.month))
        .map(row => ({month: row.month, value: row.mae_pp, x: x(monthNumber(row.month)), y: y(row.mae_pp)}));
      const segments = points.slice(1).map((point, i) => [points[i], point])
        .filter(([from, to]) => monthNumber(to.month) - monthNumber(from.month) === 1);
      return {horizon, points, segments};
    })
  };
}

export const hasLiveResults = live => publicRows(live.by_horizon).some(row => row.eligible > 0);

export function liveStatus(live) {
  if (!live.first_month) return "다음 일간 갱신(매일 06:00)부터 예측을 기록합니다.";
  const next = live.next_result?.["3"];
  return live.first_month + "부터 기록 중" + (next ? " · 첫 3개월 결과 " + next : "");
}
