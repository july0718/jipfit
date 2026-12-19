export const rentalPeriods = [6, 12];

export function rentalUrl(complexId, areaGroup, months) {
  if (!complexId || areaGroup == null || !rentalPeriods.includes(months)) return null;
  return "/api/rentals?" + new URLSearchParams({
    complex_id: complexId, area_group: areaGroup, months
  });
}

const validCount = n => Number.isInteger(n) && n >= 0;

export const areaKey = type => type.exclusive_m2 ?? "legacy:" + type.area;

function validType(type) {
  return Number.isFinite(type?.area) && type.area > 0 &&
    (type.area_group == null || Number.isFinite(type.area_group)) &&
    (type.exclusive_m2 == null || (typeof type.exclusive_m2 === "string" &&
      /^\d{1,6}(?:\.\d{1,18})?$/.test(type.exclusive_m2) && Number(type.exclusive_m2) > 0)) &&
    [type.jeonse?.n, type.monthly?.n, type.sale?.n,
      type.conversion?.jeonse_n, type.conversion?.monthly_n].every(validCount) &&
    type.comparison && Array.isArray(type.monthly.bands) &&
    type.monthly.bands.every(band => validCount(band?.n)) &&
    typeof type.conversion.formula === "string" &&
    [type.jeonse.recent, type.monthly.recent].every(rows =>
      Array.isArray(rows) && rows.every(row => row?.area === type.area && typeof row.month === "string"));
}

export async function readRentals(url, signal, exact = false) {
  const response = await fetch(exact ? url + "&exact=true" : url, {cache: "no-store", signal});
  if (!response.ok) throw new Error("전월세 조회 실패");
  const data = await response.json();
  if (!url || rentalUrl(data.complex_id, data.area_group, data.months) !== url ||
      typeof data.start_date !== "string" || typeof data.end_date !== "string" ||
      !Array.isArray(data.types) || !data.types.every(validType) ||
      new Set(data.types.map(areaKey)).size !== data.types.length) {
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

export const smallSampleLabel = "소표본 주의(N=1)";

export function jeonseIndicators({ jeonse, sale, comparison, jeonse_change: change }) {
  const legacyLabel = "소표본 참고 (거래 1건)";
  const comparable = comparison.status === "ok" && sale.n > 0 && jeonse.n > 0 &&
    Number.isFinite(comparison.ratio_pct);
  const ratio = comparable ? comparison.ratio_pct : null;
  // Older responses have the ratio only. Apply the cutoffs before formatting.
  const ratioLabel = !comparable ? null
    : jeonse.n === 1 || sale.n === 1 ? legacyLabel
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
      : change.current_n === 1 || change.previous_n === 1 ? legacyLabel
      : ["역전세 압력 높음", "하락 주의"].includes(change.label) ? change.label : null,
    changeText: validChange
      ? indicatorPercent(change.change_pct) + " · " + rentalValue(change.absolute_difference_manwon) + " " + direction
      : "자료 부족"
  };
}

export function dashboardIndicators(type) {
  const stats = jeonseIndicators(type);
  if (type.jeonse.n === 1 || type.sale.n === 1) stats.ratioLabel = smallSampleLabel;
  if (type.jeonse.n === 1 || type.jeonse_change?.previous_n === 1) stats.changeLabel = smallSampleLabel;
  return stats;
}

export function contracts(type, rental, kind) {
  if (!["jeonse", "monthly"].includes(rental) || !["new", "renewal"].includes(kind)) return [];
  return type[rental].recent.filter(row => row.rental_type === rental && row.contract_kind === kind &&
    row.area === type.area && Number.isFinite(row.monthly_rent_manwon) &&
    (rental === "jeonse" ? row.monthly_rent_manwon === 0 : row.monthly_rent_manwon > 0));
}

export function pickType(types, area, group) {
  if (area == null) return types.find(t => t.area_group === Number(group)) ?? types[0];
  if (typeof area === "string" && area.startsWith("legacy:")) return types.find(t => areaKey(t) === area);
  if (typeof area !== "string" || !/^\d{1,6}(?:\.\d{1,18})?$/.test(area)) return undefined;
  const normalize = value => value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
  return types.find(t => t.exclusive_m2 != null && normalize(t.exclusive_m2) === normalize(area))
    ?? types.find(t => t.exclusive_m2 == null && normalize(String(t.area)) === normalize(area));
}

export function kstMonth(now = Date.now()) {
  return new Date(now + 9 * 3600000).toISOString().slice(0, 7);
}

export function activityResult(data, area, origin) {
  if (["insufficient", "updating"].includes(data?.status)) return {status: data.status};
  const month = offset => {
    const date = new Date(origin + "-01T00:00:00Z");
    date.setUTCMonth(date.getUTCMonth() + offset);
    return date.toISOString().slice(0, 7);
  };
  if (data?.status !== "ok" || data.exclusive_m2 !== area || data.origin_month !== origin ||
      data.data_through !== month(-2) || data.target_start !== month(1) || data.target_end !== month(3) ||
      !["활발", "보통", "희소"].includes(data.grade) || typeof data.zero_active_notice !== "boolean" ||
      (data.zero_active_notice && (data.grade !== "활발" || !data.zero_active_message))) {
    return {status: "unavailable"};
  }
  return {status: "ok", grade: data.grade, origin, through: data.data_through,
    start: data.target_start, end: data.target_end,
    warning: data.zero_active_notice ? data.zero_active_message : null};
}

export async function loadActivities(id, areas, selected, signal, publish) {
  const pending = new Set(areas.filter(Boolean));
  const origin = kstMonth();
  async function request(keys, batch) {
    const params = new URLSearchParams({complex_id: id});
    keys.forEach(key => params.append("exclusive_m2", key));
    const endpoint = "/api/rentals/activity" + (batch ? "/batch" : "");
    let rows = [];
    try {
      const response = await fetch(endpoint + "?" + params, {signal, cache: "no-store"});
      if (response.ok) {
        const data = await response.json();
        if (!batch) rows = [data];
        else if (Array.isArray(data) && data.length === keys.length) rows = data;
      }
    } catch {
      // A failed request does not affect the statistics or other batches.
    }
    if (signal.aborted || kstMonth() !== origin) return;
    keys.forEach((key, i) => publish(key, activityResult(rows[i], key, origin)));
  }
  if (signal.aborted) return;
  if (pending.delete(selected)) await request([selected], false);
  const rest = [...pending];
  for (let i = 0; i < rest.length && !signal.aborted; i += 64) {
    await request(rest.slice(i, i + 64), true);
  }
}
