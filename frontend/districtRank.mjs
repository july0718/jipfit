// Where one district stands among the districts of /api/districts for one `summary` field.
// Pure and past-only: it orders already published index changes and trade counts, nothing is forecast.

const isNumber = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));

function median(sorted) {
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

// `monthKey` (for example "index_month") limits the comparison to districts with the same base month as this one.
// Rank 1 is the largest value and equal values share a rank (1, 2, 2, 4).
// position / medianPosition run from 0 (lowest) to 100 (highest); all values equal gives 50.
// Returns null when this district has no number. With fewer than 2 districts to compare, rank is null.
export function rankOf(districts, name, key, monthKey) {
  const mine = (districts || []).find(d => d?.name === name);
  if (!mine || !isNumber(mine.summary?.[key])) return null;
  const month = monthKey ? mine.summary?.[monthKey] ?? null : null;
  const values = (districts || [])
    .filter(d => d?.summary && isNumber(d.summary[key]) && (!monthKey || (d.summary[monthKey] ?? null) === month))
    .map(d => Number(d.summary[key]));
  const value = Number(mine.summary[key]);
  const sorted = [...values].sort((a, b) => a - b);
  const min = sorted[0];
  const max = sorted[sorted.length - 1];
  const mid = median(sorted);
  const place = target => max === min ? 50 : (target - min) / (max - min) * 100;
  return {
    value, total: values.length, min, max, median: mid,
    rank: values.length < 2 ? null : 1 + values.filter(other => other > value).length,
    position: place(value), medianPosition: place(mid)
  };
}
