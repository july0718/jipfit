// Pure trade summary for the detail view: recent median, 1-year change, drop from peak, trade counts.
// Works on the /api/trades rows only. No DOM, no requests. Percent values are in percent (4.2 = +4.2%).
const MIN_PERIOD_TRADES = 3;
const MIN_PEAK_MONTH_TRADES = 2;

const pad = value => String(value).padStart(2, "0");
const isoDay = (year, month, day) => year + "-" + pad(month) + "-" + pad(day);

// Today minus a number of months as YYYY-MM-DD; a day past the target month's end is clamped to its last day.
function monthsBefore(today, months) {
  const total = today.getUTCFullYear() * 12 + today.getUTCMonth() - months;
  const year = Math.floor(total / 12), month = total % 12;
  const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return isoDay(year, month + 1, Math.min(today.getUTCDate(), lastDay));
}

export function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

// Same rule as the chart's monthly median: cancelled and non-positive trades never count.
// index is the row's position in the input, so the paged table can place a one-trade badge.
function validTrades(rows) {
  const trades = [];
  let index = 0;
  for (const row of rows || []) {
    const position = index++;
    const price = Number(row?.price_manwon);
    if (row?.is_cancelled || !(price > 0) || typeof row?.contract_date !== "string") continue;
    trades.push({date: row.contract_date.slice(0, 10), price, index: position});
  }
  return trades;
}

function peakMonth(trades) {
  const months = new Map();
  for (const trade of trades) {
    const month = trade.date.slice(0, 7);
    if (!months.has(month)) months.set(month, []);
    months.get(month).push(trade.price);
  }
  let best = null;
  for (const [month, prices] of months) {
    if (prices.length < MIN_PEAK_MONTH_TRADES) continue;
    const price = median(prices);
    if (!best || price > best.price || (price === best.price && month > best.month)) best = {month, price};
  }
  return best;
}

// → { recentMedian, change1y, peak: {month, price, change} | null, count1y, count3y }
export function tradeSummary(rows, today = new Date()) {
  const trades = validTrades(rows);
  const recentStart = monthsBefore(today, 3);
  const yearAgoStart = monthsBefore(today, 15), yearAgoEnd = monthsBefore(today, 12);

  const recent = trades.filter(t => t.date >= recentStart).map(t => t.price);
  const yearAgo = trades.filter(t => t.date >= yearAgoStart && t.date < yearAgoEnd).map(t => t.price);

  const recentMedian = recent.length >= MIN_PERIOD_TRADES ? median(recent) : null;
  const yearAgoMedian = yearAgo.length >= MIN_PERIOD_TRADES ? median(yearAgo) : null;
  const change1y = recentMedian != null && yearAgoMedian != null
    ? (recentMedian / yearAgoMedian - 1) * 100 : null;

  const top = recentMedian != null ? peakMonth(trades) : null;
  const peak = top ? {...top, change: (recentMedian / top.price - 1) * 100} : null;

  const yearStart = monthsBefore(today, 12), threeYearStart = monthsBefore(today, 36);
  return {
    recentMedian,
    change1y,
    peak,
    count1y: trades.filter(t => t.date >= yearStart).length,
    count3y: trades.filter(t => t.date >= threeYearStart).length
  };
}

// Highest and lowest single trades in the rows given (the detail view passes the selected period).
// Cancelled and non-positive trades never count. A price that repeats is marked only on its most
// recent trade; on the same contract date the first row wins, because /api/trades lists newer trade
// ids first. Returns null when fewer than two valid trades remain or the highest and lowest prices
// are equal, so callers can hide both the summary and the badges.
// → { high: {price, date, index}, low: {price, date, index} } | null
export function tradeExtremes(rows) {
  const trades = validTrades(rows);
  if (trades.length < 2) return null;
  let high = trades[0], low = trades[0];
  for (let i = 1; i < trades.length; i++) {
    const trade = trades[i];
    if (trade.price > high.price || (trade.price === high.price && trade.date > high.date)) high = trade;
    if (trade.price < low.price || (trade.price === low.price && trade.date > low.date)) low = trade;
  }
  if (high.price === low.price) return null;
  return {high: {...high}, low: {...low}};
}
