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
