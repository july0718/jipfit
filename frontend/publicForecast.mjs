export const PUBLIC_MONTHS = Object.freeze([3, 6, 12]);
export const isPublicMonth = months => PUBLIC_MONTHS.includes(months);

// Month zero is the observed reference price. Never interpolate across a missing horizon.
const chartMonths = [0, ...PUBLIC_MONTHS];
export function adjacentForecastMonths(from, to) {
  return isPublicMonth(to) && chartMonths.indexOf(to) === chartMonths.indexOf(from) + 1;
}

export function hasContinuousBand(points) {
  return points.length > 0 && points.every((p, i) =>
    adjacentForecastMonths(i ? points[i - 1].months : 0, p.months) &&
    Number.isFinite(p.lowPrice) && Number.isFinite(p.highPrice) && p.lowPrice <= p.highPrice);
}

export function publicReturns(values) {
  return Object.fromEntries(PUBLIC_MONTHS.filter(m => Number.isFinite(values?.[m]))
    .map(m => [m, values[m]]));
}

export function publicComparisonProfile(profile) {
  const result = {...profile};
  for (const key of ["comparisons", "comparison_lists"]) {
    if (Array.isArray(profile[key])) result[key] = profile[key].filter(item => isPublicMonth(item?.months));
  }
  return result;
}

function cleanInterval(row) {
  const result = {...row};
  for (const field of ["price_manwon", "return_percent"]) {
    const low = "low_" + field, high = "high_" + field;
    if (!Number.isFinite(row[low]) || !Number.isFinite(row[high]) || row[low] > row[high] ||
        (field === "price_manwon" && row[low] < 0)) {
      delete result[low];
      delete result[high];
    }
  }
  return result;
}

export function sanitizeForecast(data) {
  if (data === undefined) return undefined; // Loading
  if (!Array.isArray(data?.forecasts) || !Number.isFinite(data.reference_price_manwon) ||
      data.reference_price_manwon <= 0 || !/^\d{4}-(0[1-9]|1[0-2])$/.test(data.as_of)) return null;
  const forecasts = PUBLIC_MONTHS.flatMap(months => {
    const row = data.forecasts.find(f => f?.months === months && Number.isFinite(f.price_manwon) &&
      f.price_manwon > 0 && Number.isFinite(f.return_percent));
    return row ? [cleanInterval(row)] : [];
  });
  if (!forecasts.length) return null;
  const result = {...data, forecasts};
  if (data.explanation) {
    const rows = data.explanation.horizons;
    result.explanation = {...data.explanation, horizons: Array.isArray(rows) ? rows.filter(row =>
      forecasts.some(f => f.months === row?.months) && Array.isArray(row.factors) &&
      row.factors.every(f => f && Number.isFinite(f.percent_points)) &&
      Array.isArray(row.sentences) && row.sentences.every(line => typeof line === "string")) : []};
  }
  return result;
}
