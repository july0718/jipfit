export const JEONSE_GRADES = ["활발", "보통", "희소"];
const LIMIT = 64;
const SUMMARY_THRESHOLD = 256;
const MAP_PATH = "/api/rentals/activity/map";
const KST_OFFSET = 9 * 60 * 60 * 1000;

export function jeonseMonth(now = Date.now()) {
  return new Date(now + KST_OFFSET).toISOString().slice(0, 7);
}

export function untilNextJeonseMonth(now = Date.now()) {
  const local = new Date(now + KST_OFFSET);
  return Date.UTC(local.getUTCFullYear(), local.getUTCMonth() + 1, 1) - KST_OFFSET - now;
}

// A stable scope across changes in list order, horizon and selected grades.
export function jeonseScope(listed) {
  const keys = new Set();
  for (const {complex_id, groups} of listed) {
    for (const {area_group} of groups) keys.add(JSON.stringify({complex_id, area_group}));
  }
  if (!keys.size) return "";
  // Spread adjacent addresses across requests to avoid bursts of expanded areas.
  // Only the transport order changes. Rendering always follows the sorted list.
  const sorted = [...keys].sort();
  if (sorted.length > SUMMARY_THRESHOLD) return "[" + sorted.join(",") + "]";
  const stride = Math.ceil(sorted.length / LIMIT);
  const order = [];
  for (let offset = 0; offset < stride; offset++) {
    for (let i = offset; i < sorted.length; i += stride) order.push(sorted[i]);
  }
  return "[" + order.join(",") + "]";
}

function check(valid) {
  if (!valid) throw new Error("Invalid jeonse map response");
}

function exactKey(value) {
  check(typeof value === "string" && /^\d{1,6}(?:\.\d{1,18})?$/.test(value) && Number(value) > 0);
  const [whole, fraction = ""] = value.split(".");
  return whole.padStart(6, "0") + fraction.padEnd(18, "0");
}

function pairKey({complex_id, area_group}) {
  check(typeof complex_id === "string" && complex_id.trim() && !complex_id.includes("\0") && [...complex_id].length <= 256 &&
    Number.isSafeInteger(area_group) && area_group > 0);
  return complex_id + "\0" + area_group;
}

function validatedRows(body, items, summary) {
  check(typeof body?.origin_month === "string" && /^\d{4}-(0[1-9]|1[012])$/.test(body.origin_month) &&
    Array.isArray(body.items) && (summary || body.items.length === items.length) && Object.keys(body).length === 2);
  const byPair = new Map();
  let count = 0;
  body.items.forEach((row, i) => {
    check(Array.isArray(row?.areas) && Object.keys(row).length === 3);
    if (summary) {
      const key = pairKey(row);
      check(row.areas.length > 0 && !byPair.has(key));
      byPair.set(key, row);
    } else {
      check(row.complex_id === items[i].complex_id && row.area_group === items[i].area_group);
    }
    const seen = new Set();
    for (const area of row.areas) {
      const key = exactKey(area?.exclusive_m2);
      check((summary || ++count <= LIMIT) && !seen.has(key) && JEONSE_GRADES.includes(area.grade) &&
        typeof area.zero_active_notice === "boolean" && (area.zero_active_notice
          ? Object.keys(area).length === 4 && typeof area.zero_active_message === "string" && area.zero_active_message.trim()
          : Object.keys(area).length === 3));
      seen.add(key);
    }
  });
  // A summary omits groups without predictions and may include other districts.
  return summary ? items.map(item => byPair.get(pairKey(item))).filter(Boolean) : body.items;
}

class EditionChanged extends Error {}

async function readScope(items, parent, fetcher, progress, currentMonth) {
  const controller = new AbortController();
  const signal = AbortSignal.any([parent, controller.signal]);
  const results = new Map();
  let edition, month, cursor = 0, done = 0;
  const total = items.length;
  const summary = total > SUMMARY_THRESHOLD;
  progress({done, total});
  async function batch(items) {
    signal.throwIfAborted();
    const response = await fetcher(summary ? MAP_PATH + "/summary" : MAP_PATH, {
      method: "POST", cache: "no-store", signal,
      headers: {"Content-Type": "application/json", "X-Jipfit-Action": "1"},
      body: summary ? "{}" : JSON.stringify({items})
    });
    signal.throwIfAborted();
    if (!summary && response.status === 413 && items.length > 1) {
      const mid = Math.floor(items.length / 2);
      await batch(items.slice(0, mid));
      return batch(items.slice(mid));
    }
    check(response.status === 200);
    const id = response.headers.get("X-Jipfit-Edition");
    check(id?.trim());
    const body = await response.json();
    signal.throwIfAborted();
    const rows = validatedRows(body, items, summary);
    if (body.origin_month !== currentMonth() ||
        (edition && (edition !== id || month !== body.origin_month))) throw new EditionChanged();
    edition = id;
    month = body.origin_month;
    for (const {complex_id, area_group, areas} of rows) {
      if (!results.has(complex_id)) results.set(complex_id, []);
      for (const area of areas) results.get(complex_id).push({...area, area_group});
    }
    done += items.length;
    progress({done, total});
  }
  async function worker() {
    while (cursor < items.length) {
      const start = cursor;
      cursor += LIMIT;
      await batch(items.slice(start, cursor));
    }
  }
  try {
    if (summary) await batch(items);
    else await Promise.all([worker(), worker()]);
    parent.throwIfAborted();
    if (month !== currentMonth()) throw new EditionChanged();
    return results;
  } finally {
    controller.abort();
  }
}

export async function loadJeonse(scope, signal, fetcher = fetch, progress = () => {}, currentMonth = jeonseMonth) {
  if (!scope) return new Map();
  const items = JSON.parse(scope);
  items.forEach(pairKey);
  try {
    return await readScope(items, signal, fetcher, progress, currentMonth);
  } catch (error) {
    if (!(error instanceof EditionChanged)) throw error;
    return readScope(items, signal, fetcher, progress, currentMonth);
  }
}

export function jeonseMatches(listed, results, grades) {
  const matches = new Map();
  if (!results || !grades.length) return matches;
  for (const {complex_id, groups, marker} of listed) {
    const areas = results.get(complex_id)?.filter(a =>
      grades.includes(a.grade) && groups.some(g => g.area_group === a.area_group));
    if (!areas?.length) continue;
    areas.sort((a, b) => Number(b.area_group === marker.area_group) - Number(a.area_group === marker.area_group) ||
      a.area_group - b.area_group || exactKey(a.exclusive_m2).localeCompare(exactKey(b.exclusive_m2)));
    matches.set(complex_id, {...areas[0], extraCount: areas.length - 1});
  }
  return matches;
}

// null means OFF. An empty map (pending, error, no grades or no matches) hides all pins.
export function withJeonse(items, matches) {
  if (!matches) return items;
  return items.filter(c => matches.has(c.complex_id)).map(c => ({...c, jeonse: matches.get(c.complex_id)}));
}
