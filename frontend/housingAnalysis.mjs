import { inExclusiveBand, inPriceBand, inPyeongBand } from "./display.mjs";

export const SCHOOL_LEVELS = ["초등학교", "중학교", "고등학교"];

export const EMPTY_FILTERS = {
  pyeongBands: [], exclusiveBands: [], priceBands: [], yearMin: "", yearMax: "",
  households: "", parking: "", station: "", school: "", schoolLevel: SCHOOL_LEVELS[0], onlyReady: false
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
  inPriceBand(group, filters.priceBands);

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
