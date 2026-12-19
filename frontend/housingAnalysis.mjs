import { formatWon, EXCLUSIVE_BANDS, PRICE_BANDS, PYEONG_BANDS, dongOf, inExclusiveBand, inPriceBand, inPyeongBand }
  from "./display.mjs";

export const SCHOOL_LEVELS = ["초등학교", "중학교", "고등학교"];

export const EMPTY_FILTERS = {
  pyeongBands: [], exclusiveBands: [], priceBands: [], yearMin: "", yearMax: "",
  households: "", parking: "", station: "", school: "", schoolLevel: SCHOOL_LEVELS[0], onlyReady: false,
  priceMin: "", priceMax: ""
};

export function inRange(value, min, max) {
  if (min === "" && max === "") return true;
  if (!(Number(value) > 0)) return false;
  return (min === "" || value >= Number(min)) && (max === "" || value <= Number(max));
}

const atLeast = (value, bound) => bound === "" || (value != null && value >= Number(bound));
const atMost = (value, bound) => bound === "" || (value != null && value <= Number(bound));
export const schoolAt = (facilities, level) => facilities?.schools?.find(row => row[1] === level);

function matchesComplexFacts(complex, filters) {
  const f = complex.facilities;
  return inRange(complex.built, filters.yearMin, filters.yearMax) &&
    atLeast(f?.households, filters.households) && atLeast(f?.parking, filters.parking) &&
    atMost(f?.station?.[2], filters.station) && atMost(schoolAt(f, filters.schoolLevel)?.[2], filters.school);
}

// Chips on one line are alternatives; the lines must all hold for the same area group.
const matchesGroup = (group, filters) => (!filters.onlyReady || group.predictable) &&
  inPyeongBand(group, filters.pyeongBands) && inExclusiveBand(group, filters.exclusiveBands) &&
  inPriceBand(group, filters.priceBands) && inRange(group.marker_price_manwon,
    filters.priceMin === "" || filters.priceMin == null ? "" : Number(filters.priceMin) * 10000,
    filters.priceMax === "" || filters.priceMax == null ? "" : Number(filters.priceMax) * 10000);

// The complex with only its passing area groups, or null when none passes.
export function matchingComplex(complex, filters) {
  if (!matchesComplexFacts(complex, filters)) return null;
  const groups = complex.groups.filter(group => matchesGroup(group, filters));
  if (!groups.length) return null;
  return groups.length === complex.groups.length ? complex : {...complex, groups};
}

export function changePercent(value, base) {
  return Number(base) > 0 && Number(value) > 0 ? (Number(value) / Number(base) - 1) * 100 : null;
}

const BAND_LINES = [
  ["size", "pyeongBands", PYEONG_BANDS, ""],
  ["size", "exclusiveBands", EXCLUSIVE_BANDS, "전용 "],
  ["complex", "priceBands", PRICE_BANDS, ""]
];

// The conditions in force, one removable chip each; `group` feeds the bar's "평형대" or "단지" count.
export function activeFilters(filters) {
  const chips = [];
  const add = (group, key, label, cleared) =>
    chips.push({group, key, label, clear: current => ({...current, ...cleared(current)})});
  for (const [group, line, bands, prefix] of BAND_LINES) {
    for (const band of bands) {
      if (filters[line].includes(band.key)) add(group, line + ":" + band.key, prefix + band.label,
        current => ({[line]: current[line].filter(key => key !== band.key)}));
    }
  }
  const {yearMin, yearMax} = filters;
  if (filters.priceMin || filters.priceMax) add("complex", "budget",
    `예산 ${filters.priceMin || "0"}~${filters.priceMax || "제한 없음"}억`, () => ({priceMin: "", priceMax: ""}));
  if (yearMin !== "" || yearMax !== "") {
    const label = yearMin === "" ? yearMax + "년 이전" : yearMax === "" ? yearMin + "년 이후" : yearMin + "~" + yearMax + "년";
    add("complex", "year", label + " 준공", () => ({yearMin: "", yearMax: ""}));
  }
  for (const [key, label] of [["households", value => value + "세대 이상"], ["parking", value => "주차 " + value + "대 이상"],
    ["station", value => "역 " + value + "m 이내"], ["school", value => filters.schoolLevel + " " + value + "m 이내"]]) {
    if (filters[key] !== "") add("complex", key, label(filters[key]), () => ({[key]: ""}));
  }
  if (filters.onlyReady) add("complex", "onlyReady", "예측 가능만", () => ({onlyReady: false}));
  return chips;
}

const normalized = text => String(text || "").replace(/\s+/g, "").toLowerCase();

// Every complex whose name contains the query, busiest first.
export function searchComplexes(complexes, query) {
  const wanted = normalized(query);
  if (!wanted) return [];
  return complexes.filter(c => normalized(c.name).includes(wanted))
    .sort((a, b) => (b.trade_count || 0) - (a.trade_count || 0) || a.complex_id.localeCompare(b.complex_id, "ko"));
}

// Matching district names first, then dongs among the complexes loaded so far.
export function searchRegions(districtNames, complexes, query, limit = 5) {
  const wanted = normalized(query);
  if (!wanted) return [];
  const districts = districtNames.filter(name => normalized(name).includes(wanted))
    .map(district => ({district, dong: ""}));
  const dongs = new Map();
  for (const complex of complexes) {
    const district = complex.complex_id.split(/\s+/)[1], dong = dongOf(complex.complex_id);
    if (normalized(dong).includes(wanted)) dongs.set(district + " " + dong, {district, dong});
  }
  const sorted = [...dongs.keys()].sort((a, b) => a.localeCompare(b, "ko")).map(key => dongs.get(key));
  return [...districts, ...sorted].slice(0, limit);
}

// Compare only complete, observed candidate facts; never turn forecasts into a buy ranking.
export function comparisonHighlights(rows) {
  if (rows.length < 2 || rows.some(row => !row || row.error)) return [];
  const result = [];
  for (const [read, choose, describe] of [
    [row => row.latest?.price_manwon, Math.min, (names, value) => `${names}의 최근 실거래가가 비교 후보 중 가장 낮아요 (${formatWon(value)}).`],
    [row => row.item?.representative_area, Math.max, (names, value) => `${names}의 선택한 전용면적이 가장 넓어요 (${Number(value).toLocaleString("ko-KR")}㎡).`]
  ]) {
    const values = rows.map(read);
    if (values.some(value => value == null || !Number.isFinite(Number(value)) || Number(value) <= 0)) continue;
    const numbers = values.map(Number);
    if (new Set(numbers).size === 1) continue;
    const selected = choose(...numbers);
    const names = rows.filter((_, i) => numbers[i] === selected).map(row => row.item.name).join(" · ");
    result.push(describe(names, selected));
  }
  return result;
}

// ---- Comparison radar: a fixed 0~10 scale, never relative to the other compared complexes ----
// `ten` is the value that scores 10, `zero` the value that scores 0; in between the score is linear,
// except the trade volume, which follows log(1+n)/log(25).
export const RADAR_AXES = [
  {key: "age", label: "신축", ten: "0년", zero: "40년 이상", rule: "직선"},
  {key: "station", label: "지하철", ten: "200m 이하", zero: "1,000m 이상", rule: "직선"},
  {key: "elementary", label: "초등학교", ten: "100m 이하", zero: "700m 이상", rule: "직선"},
  {key: "middle", label: "중학교", ten: "200m 이하", zero: "1,200m 이상", rule: "직선"},
  {key: "volume", label: "거래량", ten: "24건 이상", zero: "0건", rule: "log(1+n)/log(25)"}
];
export const RADAR_MIN_AXES = 3;

const clampScore = score => Math.max(0, Math.min(10, score));
// 10 at or below `best`, 0 at or above `worst`, straight in between. Unknown or non-positive values have no score.
export function distanceScore(value, best, worst) {
  const number = Number(value);
  if (value == null || value === "" || !Number.isFinite(number) || number < 0) return null;
  return clampScore(10 * (worst - number) / (worst - best));
}
export const ageScore = years => distanceScore(years, 0, 40);
export const stationScore = meters => distanceScore(meters, 200, 1000);
export const elementaryScore = meters => distanceScore(meters, 100, 700);
export const middleScore = meters => distanceScore(meters, 200, 1200);
export function volumeScore(count) {
  const number = Number(count);
  if (count == null || count === "" || !Number.isFinite(number) || number < 0) return null;
  return clampScore(10 * Math.log(1 + number) / Math.log(25));
}

// Valid (not cancelled) trades dated within the 12 months up to and including `today`.
export function recentTradeCount(trades, today = new Date()) {
  const end = new Date(today), start = new Date(today);
  start.setFullYear(start.getFullYear() - 1);
  const iso = date => date.toISOString().slice(0, 10);
  const [from, to] = [iso(start), iso(end)];
  return (trades || []).filter(row => !row.is_cancelled && Number(row.price_manwon) > 0 &&
    typeof row.contract_date === "string" && row.contract_date.slice(0, 10) > from && row.contract_date.slice(0, 10) <= to).length;
}

// One entry per axis in RADAR_AXES order: {key, label, raw, score, text}. A missing raw value has score null
// and text "자료 없음"; it is never drawn as 0. `tradeCount` is null while the trades are unknown.
export function radarValues({built, facilities, tradeCount}, today = new Date()) {
  const year = Number(built) > 0 ? Number(today.getFullYear()) - Number(built) : null;
  const meters = value => Number.isFinite(Number(value)) && value != null ? Number(value) : null;
  const station = meters(facilities?.station?.[2]);
  const elementary = meters(schoolAt(facilities, "초등학교")?.[2]);
  const middle = meters(schoolAt(facilities, "중학교")?.[2]);
  const count = tradeCount == null ? null : Number(tradeCount);
  const fmt = value => Math.round(value).toLocaleString("ko-KR") + "m";
  const raws = [
    [year == null ? null : Math.max(0, year), ageScore, () => Number(built) + "년"],
    [station, stationScore, () => "역 " + fmt(station)],
    [elementary, elementaryScore, () => "학교 " + fmt(elementary)],
    [middle, middleScore, () => "학교 " + fmt(middle)],
    [count, volumeScore, () => "거래 " + count.toLocaleString("ko-KR") + "건"]
  ];
  return RADAR_AXES.map(({key, label}, i) => {
    const [raw, score, text] = raws[i];
    const value = raw == null ? null : score(raw);
    return {key, label, raw, score: value, text: value == null ? "자료 없음" : text()};
  });
}

// A shape is drawn only from at least three scored axes.
export const radarDrawable = values => values.filter(value => value.score != null).length >= RADAR_MIN_AXES;

// Vertex of axis `index` of `count` at `score` (0~10); axis 0 points up and the rest follow clockwise.
export function radarPoint(index, count, score, cx, cy, radius) {
  const angle = -Math.PI / 2 + index * 2 * Math.PI / count;
  const length = radius * clampScore(score) / 10;
  return [cx + length * Math.cos(angle), cy + length * Math.sin(angle)];
}

// ---- Comparison price distribution: the same price bins for every complex ----
const BIN_WIDTHS = [5000, 10000, 20000, 50000]; // 0.5, 1, 2 and 5 eok in manwon
export const DISTRIBUTION_MAX_BINS = 8;
export const DISTRIBUTION_FEW = 5;

// Valid trades from the three years up to and including `today`.
export function tradesWithinYears(trades, years, today = new Date()) {
  const start = new Date(today);
  start.setFullYear(start.getFullYear() - years);
  const from = start.toISOString().slice(0, 10), to = new Date(today).toISOString().slice(0, 10);
  return (trades || []).filter(row => !row.is_cancelled && Number(row.price_manwon) > 0 &&
    typeof row.contract_date === "string" && row.contract_date.slice(0, 10) > from && row.contract_date.slice(0, 10) <= to);
}

// `lists` holds the compared complexes' recent trades (null while unknown). The bin width is the smallest of
// 0.5·1·2·5 eok that keeps the whole range at 8 bins or fewer. Returns null without any trade at all.
export function priceDistribution(lists) {
  const prices = lists.flatMap(rows => (rows || []).map(row => Number(row.price_manwon)));
  if (!prices.length) return null;
  const low = Math.min(...prices), high = Math.max(...prices);
  const width = BIN_WIDTHS.find(w => Math.floor(high / w) - Math.floor(low / w) + 1 <= DISTRIBUTION_MAX_BINS) ??
    BIN_WIDTHS[BIN_WIDTHS.length - 1];
  const first = Math.floor(low / width), total = Math.floor(high / width) - first + 1;
  const bins = Array.from({length: total}, (_, i) => ({from: (first + i) * width, to: (first + i + 1) * width}));
  const series = lists.map(rows => {
    if (rows == null) return null;
    const counts = bins.map(() => 0);
    for (const row of rows) counts[Math.floor(Number(row.price_manwon) / width) - first]++;
    const peak = Math.max(0, ...counts);
    return {counts, total: rows.length, peak, few: rows.length < DISTRIBUTION_FEW};
  });
  return {width, bins, series};
}

// Which entries hold the best value. Fewer than two known values, or all the same, mark nothing.
// `better` is "high" (newer, larger) or "low" (closer).
export function bestIndexes(values, better) {
  const known = values.map(Number).map((value, i) => values[i] == null || !Number.isFinite(value) ? null : value);
  const present = known.filter(value => value != null);
  if (present.length < 2 || new Set(present).size === 1) return [];
  const target = better === "low" ? Math.min(...present) : Math.max(...present);
  return known.flatMap((value, i) => value === target ? [i] : []);
}
