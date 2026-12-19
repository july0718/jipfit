export const rentalPeriods = [6, 12];

export function rentalUrl(complexId, areaGroup, months) {
  if (!complexId || areaGroup == null || !rentalPeriods.includes(months)) return null;
  return "/api/rentals?" + new URLSearchParams({
    complex_id: complexId, area_group: areaGroup, months
  });
}

const validCount = n => Number.isInteger(n) && n >= 0;

function validType(type) {
  return Number.isFinite(type?.area) && type.area > 0 &&
    [type.jeonse?.n, type.monthly?.n, type.sale?.n,
      type.conversion?.jeonse_n, type.conversion?.monthly_n].every(validCount) &&
    type.comparison && Array.isArray(type.monthly.bands) &&
    type.monthly.bands.every(band => validCount(band?.n)) &&
    typeof type.conversion.formula === "string" &&
    [type.jeonse.recent, type.monthly.recent].every(rows =>
      Array.isArray(rows) && rows.every(row => row?.area === type.area && typeof row.month === "string"));
}

export async function readRentals(url, signal) {
  const response = await fetch(url, {cache: "no-store", signal});
  if (!response.ok) throw new Error("전월세 조회 실패");
  const data = await response.json();
  if (!url || rentalUrl(data.complex_id, data.area_group, data.months) !== url ||
      typeof data.start_date !== "string" || typeof data.end_date !== "string" ||
      !Array.isArray(data.types) || !data.types.every(validType)) {
    throw new Error("전월세 응답 불일치");
  }
  return data;
}

const formatter = new Intl.NumberFormat("ko-KR", {maximumFractionDigits: 2});
export function rentalValue(value, unit = "만원") {
  return Number.isFinite(value) ? formatter.format(value) + unit : "자료 부족";
}

export function rentalRange(stats) {
  const values = [stats.min, stats.median, stats.max];
  return stats.n && values.every(Number.isFinite)
    ? values.map(value => rentalValue(value, "")).join(" / ") + "만원"
    : "자료 부족";
}

export function indicatorPercent(value) {
  if (!Number.isFinite(value)) return "자료 부족";
  const rounded = Number(formatter.format(value).replaceAll(",", ""));
  if (value !== rounded && [-10, -5, 0, 70, 80].includes(rounded)) {
    return rounded + "%" + (value < rounded ? " 미만" : " 초과");
  }
  return rentalValue(value, "%");
}

export const smallSampleLabel = "소표본 참고 (거래 1건)";

export function jeonseIndicators({ jeonse, sale, comparison, jeonse_change: change }) {
  const comparable = comparison.status === "ok" && sale.n > 0 && jeonse.n > 0 &&
    Number.isFinite(comparison.ratio_pct);
  const ratio = comparable ? comparison.ratio_pct : null;
  // Older responses have the ratio only. Apply the cutoffs before formatting.
  const ratioLabel = !comparable ? null
    : jeonse.n === 1 || sale.n === 1 ? smallSampleLabel
    : ["일반 구간", "고전세가율 주의", "고전세가율 높음"].includes(comparison.ratio_label) ? comparison.ratio_label
    : ratio >= 80 ? "고전세가율 높음"
    : ratio >= 70 ? "고전세가율 주의" : "일반 구간";
  const validChange = change?.status === "ok" && change.current_n === jeonse.n && jeonse.n > 0 &&
    validCount(change.previous_n) && change.previous_n > 0 && change.previous_median_manwon > 0 &&
    [jeonse.median, change.previous_median_manwon, change.change_pct, change.difference_manwon,
      change.absolute_difference_manwon].every(Number.isFinite);
  const direction = !validChange ? null : change.difference_manwon < 0 ? "하락"
    : change.difference_manwon > 0 ? "상승" : "변동 없음";
  return {
    ratio, ratioLabel,
    gap: comparable ? comparison.gap_manwon : null,
    changeLabel: !validChange ? null
      : change.current_n === 1 || change.previous_n === 1 ? smallSampleLabel
      : ["역전세 압력 높음", "하락 주의"].includes(change.label) ? change.label : null,
    changeText: validChange
      ? indicatorPercent(change.change_pct) + " · " + rentalValue(change.absolute_difference_manwon) + " " + direction
      : "자료 부족"
  };
}
