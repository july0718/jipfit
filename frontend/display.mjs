import { isPublicMonth, publicReturns } from "./publicForecast.mjs";

// Pure display rules: pyeong labels, filter bands, horizons and money. No DOM, no requests.
export const PYEONG_M2 = 3.305785;
const EMPTY = "—";

const positive = value => value != null && Number.isFinite(Number(value)) && Number(value) > 0;
const grouped = (value, digits = 0) =>
  Number(value).toLocaleString("ko-KR", {maximumFractionDigits: digits});

export const formatArea = (area, digits = 2) => positive(area) ? grouped(area, digits) + "㎡" : EMPTY;

export function exclusivePyeong(area) {
  return positive(area) ? Math.round(Number(area) / PYEONG_M2 * 10) / 10 : null;
}

// A supply-based pyeong exists only when every unit type traded in the area group is confirmed.
export const pyeongBasis = group =>
  positive(group?.pyeong_min) && positive(group?.pyeong_max) ? "supply" : "exclusive";

// An unconfirmed size must always carry "전용", so it is never read as a supply pyeong.
function exclusiveLabel(area) {
  const pyeong = exclusivePyeong(area);
  return pyeong == null ? null : "전용 " + pyeong.toFixed(1) + "평";
}

export function groupPyeongLabel(group) {
  if (pyeongBasis(group) === "supply") {
    const low = Number(group.pyeong_min), high = Number(group.pyeong_max);
    if (low === high) return low + "평";
    return high - low === 1 ? low + "·" + high + "평" : low + "~" + high + "평";
  }
  return exclusiveLabel(group?.representative_area) ?? "평형 미상";
}

// The marker names the area group's representative 평형 (the largest supply area traded in it).
export function markerPyeongLabel(row) {
  if (positive(row?.last_pyeong)) return row.last_pyeong + "평";
  return exclusiveLabel(row?.last_area) ?? groupPyeongLabel(row);
}

export function tradePyeongLabel(trade) {
  const label = positive(trade?.pyeong) ? trade.pyeong + "평" : exclusiveLabel(trade?.area) ?? "평형 미상";
  return positive(trade?.area) ? label + " (" + formatArea(trade.area, 4) + ")" : label;
}

export function unitTypeLines(unitTypes, areaGroup, representativeArea) {
  const lines = (unitTypes || [])
    .filter(type => type.area_group === areaGroup && positive(type.supply_area))
    .map(type => [
      "공급 " + Number(type.supply_area).toFixed(1) + "㎡",
      "전용 " + formatArea(type.exclusive_area, 4),
      ...(positive(type.units) ? [grouped(type.units) + "세대"] : [])
    ].join(" · "));
  return lines.length ? lines : ["전용 " + formatArea(representativeArea) + " · 공급면적 미확인"];
}

export function perPyeong(trade, basis) {
  const area = basis === "supply" ? trade?.supply_area : trade?.area;
  return positive(area) && positive(trade?.price_manwon)
    ? Number(trade.price_manwon) / (Number(area) / PYEONG_M2) : null;
}

export const PYEONG_BANDS = [
  {key: "p10", label: "20평대 미만", min: 0, below: 20},
  {key: "p20", label: "20평대", min: 20, below: 30},
  {key: "p30", label: "30평대", min: 30, below: 40},
  {key: "p40", label: "40평대 이상", min: 40, below: Infinity}
];

// Supply pyeong bands apply to confirmed area groups only, and only when the whole range sits in one band.
export function inPyeongBand(group, keys) {
  if (!keys?.length) return true;
  if (pyeongBasis(group) !== "supply") return false;
  return PYEONG_BANDS.some(band => keys.includes(band.key) &&
    group.pyeong_min >= band.min && group.pyeong_max < band.below);
}

export const EXCLUSIVE_BANDS = [
  {key: "e60", label: "60㎡ 이하", over: 0, upTo: 60},
  {key: "e85", label: "60~85㎡", over: 60, upTo: 85},
  {key: "e135", label: "85~135㎡", over: 85, upTo: 135},
  {key: "e136", label: "135㎡ 초과", over: 135, upTo: Infinity}
];

export function inExclusiveBand(group, keys) {
  if (!keys?.length) return true;
  const area = Number(group?.representative_area);
  return positive(area) && EXCLUSIVE_BANDS.some(band => keys.includes(band.key) && area > band.over && area <= band.upTo);
}

export const PRICE_BANDS = [
  {key: "under5", label: "5억 미만", min: 0, below: 50000},
  {key: "from5", label: "5~10억", min: 50000, below: 100000},
  {key: "from10", label: "10~15억", min: 100000, below: 150000},
  {key: "from15", label: "15~20억", min: 150000, below: 200000},
  {key: "from20", label: "20억 이상", min: 200000, below: Infinity}
];

export function inPriceBand(group, keys) {
  if (!keys?.length) return true;
  const price = Number(group?.marker_price_manwon);
  return positive(price) && PRICE_BANDS.some(band => keys.includes(band.key) && price >= band.min && price < band.below);
}

// The area group of the complex's latest valid trade; a tie goes to the smaller group.
export function markerGroup(groups) {
  let best = null;
  for (const group of groups || []) {
    if (!positive(group?.marker_price_manwon)) continue;
    if (!best) {
      best = group;
      continue;
    }
    const order = (group.last_contract_date || "").localeCompare(best.last_contract_date || "");
    if (order > 0 || (order === 0 && group.area_group < best.area_group)) best = group;
  }
  return best;
}

export const dongOf = complexId => complexId?.trim().split(/\s+/)[2]?.split("|")[0] || "";

export const ONE_YEAR_FORECAST_CAUTION =
  "1년 예측은 시장 방향이 바뀐 최근(2021~2025) 검증에서 단순 추세 예측보다 오차가 컸습니다. 방향을 가늠하는 참고로만 보세요.";

// A medium-confidence row is an area group with two trades in the last year and only a 3-month forecast.
export const MEDIUM_CONFIDENCE_BADGE = "최근 1년 거래 2건 · 3개월 예측만 제공";
export const MEDIUM_CONFIDENCE_NOTE = "거래가 적어 6개월·1년 예측은 제공하지 않습니다.";
export const isMediumConfidence = forecast => forecast?.confidence_tier === "medium";

export const isOneYearHorizon = months => Number(months) === 12;

export const hasOneYearForecast = forecasts =>
  Boolean(forecasts?.some(f => f != null && isOneYearHorizon(f.months)));

export const oneYearCautionFor = forecast =>
  forecast != null && isOneYearHorizon(forecast.months) ? ONE_YEAR_FORECAST_CAUTION : null;

// The return shown for a row: the selected horizon when it has one, otherwise the longest period that does
// (an area group may only have a 3-month forecast). Sorting still uses the selected horizon alone.
export function pickReturn(returns, horizon) {
  const values = publicReturns(returns);
  const months = Object.hasOwn(values, horizon) ? Number(horizon) : Number(Object.keys(values).at(-1));
  return isPublicMonth(months) ? {months, value: values[months]} : null;
}

export const horizonLabel = months =>
  months >= 12 && months % 12 === 0 ? months / 12 + "년" : months + "개월";

function shiftMonth(month, offset) {
  const [year, value] = month.split("-").map(Number);
  const total = year * 12 + value - 1 + offset;
  return Math.floor(total / 12) + "-" + String(total % 12 + 1).padStart(2, "0");
}

export const targetMonth = (asOf, months) => shiftMonth(asOf, months);

// The outcome is the median of the target month and the two months before it.
export function targetWindow(asOf, months) {
  const first = shiftMonth(asOf, months - 2), last = shiftMonth(asOf, months);
  return first + "~" + (first.slice(0, 4) === last.slice(0, 4) ? last.slice(5) : last);
}

const GROUP_LABELS = [["short", "단기"], ["mid", "중기"]];
export const groupOf = forecast => !isPublicMonth(forecast?.months) ? null :
  forecast.months === 3 ? "short" : "mid";

export function forecastPeriodLabel(forecast) {
  const group = GROUP_LABELS.find(([key]) => key === groupOf(forecast));
  return group ? groupLabel(group[1], [forecast]) : "";
}

function groupLabel(label, forecasts) {
  const months = [...new Set(forecasts.map(f => f.months))].sort((a, b) => a - b);
  return label + " " + months.join("·") + "개월";
}

export function horizonGroups(forecasts) {
  if (!forecasts?.some(f => groupOf(f) === "mid")) return null;
  return GROUP_LABELS.flatMap(([key, label]) => {
    const rows = forecasts.filter(f => groupOf(f) === key);
    return rows.length ? [{key, label: groupLabel(label, rows), forecasts: rows}] : [];
  });
}

// Compact amount for markers and lists.
export function formatEok(manwon) {
  if (!positive(manwon)) return EMPTY;
  const value = Math.round(Number(manwon));
  return value < 10000 ? grouped(value) + "만" : grouped(value / 10000, 2) + "억";
}

// Full amount for the detail view.
export function formatWon(manwon) {
  if (manwon == null || !Number.isFinite(Number(manwon))) return EMPTY;
  const value = Math.round(Number(manwon));
  const size = Math.abs(value), eok = Math.floor(size / 10000), man = size % 10000;
  const parts = [...(eok ? [grouped(eok) + "억"] : []), ...(man || !eok ? [grouped(man) + "만"] : [])];
  return (value < 0 ? "-" : "") + parts.join(" ") + " 원";
}

const change = new Intl.NumberFormat("ko-KR", {
  signDisplay: "exceptZero", minimumFractionDigits: 2, maximumFractionDigits: 2
});
const missingNumber = value => value == null || !Number.isFinite(Number(value));

export const formatChange = percent => missingNumber(percent) ? EMPTY : change.format(Number(percent)) + "%";

// CSS class of a change in a text panel (the map pins use changeTone). Values that read as 0.00% have none.
export function changeClass(percent) {
  if (missingNumber(percent) || Math.abs(Number(percent)) < 0.005) return "";
  return Number(percent) > 0 ? "positive" : "negative";
}

export function changeTone(percent) {
  if (missingNumber(percent)) return null;
  return Math.abs(percent) < 0.5 ? "flat" : percent > 0 ? "up" : "down";
}

export function schoolReferenceRows(info) {
  if (!info) return null;
  const percent = value => (value * 100).toFixed(1) + "%";
  return {
    schools: info.middle_schools.map(school => ({
      name: school.name, distance: school.distance_m.toLocaleString("ko-KR") + "m", rate: percent(school.elite_rate)
    })),
    group: [
      ["retake_rate", "재수 추정 비율"],
      ["elite_share", "특목·자율고 졸업생 비율"],
      ["univ4_rate", "4년제 진학률"]
    ].map(([key, label]) => ({ label, rate: percent(info[key]), rank: info.ranks[key] }))
  };
}

export function horizonExplanation(explanation, months) {
  if (!isPublicMonth(months)) return null;
  const horizon = explanation?.horizons?.find(item => item.months === months);
  if (!horizon) return null;
  const factors = horizon.factors.filter(f => f.key !== "correction")
    .sort((a, b) => Math.abs(b.percent_points) - Math.abs(a.percent_points));
  return {...horizon, factors, correction: horizon.factors.find(f => f.key === "correction")};
}

// Shared labels for the UI work (list, pin, detail and comparison use the same words).
export const TRADE_LABEL = "최근 실거래";
export const BASE_LABEL = "예측 기준가";
export const RANGE24_LABEL = "24개월 참고 범위";
export const forecastLabel = months => months + "개월 예측";
export const recentTradesLabel = count => "최근 1년 거래 " + Number(count || 0).toLocaleString("ko-KR") + "건";
export const rangeCoverageLabel = range => "과거 검증 포함률 약 " + Math.round(range.coverage_pct) + "%";
// unit: "pyeong" | "m2"
export const unitAreaLabel = (group, unit) => unit === "m2"
  ? "전용 " + formatArea(group?.representative_area) : groupPyeongLabel(group);
