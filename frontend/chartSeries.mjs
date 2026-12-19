// Pure chart helpers for the monthly comparison view. No DOM, no requests.
// Input rows are /api/trades rows: {contract_date: "YYYY-MM-DD...", price_manwon, is_cancelled}.
export function monthNum(ym) {
  const [year, month] = ym.split("-").map(Number);
  return year * 12 + month;
}

export const monthLabel = t => Math.floor((t - 1) / 12) + "-" + String((t - 1) % 12 + 1).padStart(2, "0");

const MONTH_KEY = /^\d{4}-(0[1-9]|1[0-2])$/;

// Median of non-empty numbers: middle value for odd counts, mean of the middle pair for even counts.
function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

// "YYYY-MM" (also tolerates "YYYY-MM-DD" or a monthNum time) → "YYYY-MM"; anything else → null.
function toMonthKey(value) {
  const key = typeof value === "number" && Number.isFinite(value) ? monthLabel(value)
    : typeof value === "string" ? value.slice(0, 7) : null;
  return key && MONTH_KEY.test(key) ? key : null;
}

// → [{time, label, price, count}] from the first valid trade month through endMonth ("YYYY-MM")
// inclusive, or through the last valid trade month when endMonth is missing/unusable.
// Cancelled rows and non-positive/non-finite prices are ignored; months without valid trades are
// filled with {price: null, count: 0}. Trades after an explicit endMonth are not included.
// No valid trades, or endMonth before the first valid trade month → [].
export function monthlySeries(rows, endMonth) {
  const buckets = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    if (!row || row.is_cancelled) continue;
    const price = Number(row.price_manwon);
    if (!Number.isFinite(price) || price <= 0) continue;
    const key = toMonthKey(row.contract_date);
    if (!key) continue;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(price);
  }
  if (!buckets.size) return [];

  const months = [...buckets.keys()].sort();
  const first = monthNum(months[0]);
  const explicitEnd = toMonthKey(endMonth);
  const last = explicitEnd ? monthNum(explicitEnd) : monthNum(months[months.length - 1]);
  if (last < first) return [];

  const series = [];
  for (let time = first; time <= last; time += 1) {
    const label = monthLabel(time);
    const prices = buckets.get(label);
    series.push(prices
      ? {time, label, price: median(prices), count: prices.length}
      : {time, label, price: null, count: 0});
  }
  return series;
}

// Highest/lowest point among months that actually traded (count > 0 and non-null price).
// Ties go to the most recent month. Fewer than two traded months, or all medians equal → null.
// → {high: {time, label, price, count}, low: {time, label, price, count}} | null
export function seriesExtremes(series) {
  const points = [];
  for (const point of Array.isArray(series) ? series : []) {
    if (!point || !(Number(point.count) > 0) || point.price == null) continue;
    const price = Number(point.price);
    if (!Number.isFinite(price) || !Number.isFinite(point.time)) continue;
    points.push({...point, price, count: Number(point.count)});
  }
  if (points.length < 2) return null;

  let high = points[0];
  let low = points[0];
  for (const point of points.slice(1)) {
    if (point.price > high.price || (point.price === high.price && point.time > high.time)) high = point;
    if (point.price < low.price || (point.price === low.price && point.time > low.time)) low = point;
  }
  if (high.price === low.price) return null;
  return {high, low};
}

// First month in which every series has a traded point (count > 0 and non-null price), plus each
// series' median price at that month, in the same order as seriesList.
// → {time, label, values: [price, ...]} | null when the list is empty, any series never traded,
//   or no traded month is shared by all series.
export function commonBase(seriesList) {
  if (!Array.isArray(seriesList) || !seriesList.length) return null;
  const traded = seriesList.map(series => {
    const byTime = new Map();
    for (const point of Array.isArray(series) ? series : []) {
      if (!point || !(Number(point.count) > 0) || point.price == null) continue;
      const price = Number(point.price);
      if (!Number.isFinite(price) || !Number.isFinite(point.time)) continue;
      if (byTime.has(point.time)) continue;
      byTime.set(point.time, {
        time: point.time,
        label: typeof point.label === "string" ? point.label : monthLabel(point.time),
        price,
        count: Number(point.count)
      });
    }
    return byTime;
  });
  if (traded.some(byTime => byTime.size === 0)) return null;

  const candidates = [...traded[0].keys()].sort((a, b) => a - b);
  for (const time of candidates) {
    if (!traded.every(byTime => byTime.has(time))) continue;
    const points = traded.map(byTime => byTime.get(time));
    return {time, label: points[0].label, values: points.map(point => point.price)};
  }
  return null;
}
