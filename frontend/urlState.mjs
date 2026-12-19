import { EXCLUSIVE_BANDS, PRICE_BANDS } from "./display.mjs";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";

// 새로고침·링크 공유로 복원할 지도 상태. 알 수 없는 쿼리(map, personal 등)는 건드리지 않는다.
export const URL_HORIZONS = [3, 6, 12];
export const URL_MODES = ["sale", "renewal"];
const MANAGED = ["gu", "horizon", "complex_id", "area_group", "exclusive_m2", "mode", "price_min", "price_max", "price_bands",
  "size", "station", "year_min", "households"];

const number = value => /^\d{1,7}(?:\.\d{1,2})?$/.test(value ?? "") ? value : "";
const keys = (value, bands) => (value || "").split(",").filter(key => bands.some(band => band.key === key));

export function parseUrlState(search) {
  const query = new URLSearchParams(search);
  const horizon = Number(query.get("horizon"));
  const area = Number(query.get("area_group"));
  const gu = (query.get("gu") || "").trim();
  return {
    gu: gu && gu.length <= 20 ? gu : "",
    horizon: URL_HORIZONS.includes(horizon) ? horizon : null,
    complexId: query.get("complex_id") || "",
    areaGroup: Number.isInteger(area) && area > 0 && area < 1000 ? area : null,
    mode: URL_MODES.includes(query.get("mode")) ? query.get("mode") : "sale",
    filters: {...EMPTY_FILTERS,
      priceMin: number(query.get("price_min")), priceMax: number(query.get("price_max")),
      priceBands: keys(query.get("price_bands"), PRICE_BANDS), exclusiveBands: keys(query.get("size"), EXCLUSIVE_BANDS),
      station: number(query.get("station")), yearMin: number(query.get("year_min")), households: number(query.get("households"))}
  };
}

// `state`의 값으로 관리 대상 쿼리만 다시 쓴다. 기본값이면 쿼리를 남기지 않는다.
export function buildSearch(current, {gu, horizon, complexId, areaGroup, exclusiveM2, mode, filters}) {
  const query = new URLSearchParams(current);
  for (const key of MANAGED) query.delete(key);
  const put = (key, value) => { if (value !== "" && value != null) query.set(key, String(value)); };
  put("gu", gu);
  put("horizon", horizon);
  if (complexId) { put("complex_id", complexId); put("area_group", areaGroup); put("exclusive_m2", exclusiveM2); }
  if (mode && mode !== "sale") put("mode", mode);
  if (filters) {
    put("price_min", filters.priceMin); put("price_max", filters.priceMax);
    put("price_bands", filters.priceBands?.join(","));
    put("size", filters.exclusiveBands?.join(","));
    put("station", filters.station); put("year_min", filters.yearMin); put("households", filters.households);
  }
  const text = query.toString();
  return text ? "?" + text : "";
}
