import test from "node:test";
import assert from "node:assert/strict";
import { JEONSE_GRADES, jeonseScope, loadJeonse, jeonseMatches, withJeonse,
  jeonseMonth, untilNextJeonseMonth } from "./jeonseMap.mjs";

const home = id => ({complex_id: String(id), marker: {area_group: 85}, groups: [{area_group: 60}, {area_group: 85}]});
const area = (exclusive_m2, grade = "활발") => ({exclusive_m2, grade, zero_active_notice: false});
const scopeOf = n => jeonseScope(Array.from({length: n}, (_, i) => ({...home(i), groups: [{area_group: 60}]})));
const response = (items, edition = "A", origin_month = "2026-12", areas = []) =>
  Response.json({origin_month, items: items.map(item => ({...item, areas}))}, {headers: {"X-Jipfit-Edition": edition}});
const read = (scope, fn, signal = new AbortController().signal, progress, month = () => "2026-12") =>
  loadJeonse(scope, signal, (url, options) => {
  assert.equal(url, "/api/rentals/activity/map");
  assert.equal(options.method, "POST");
  assert.equal(options.cache, "no-store");
  assert.equal(options.headers["X-Jipfit-Action"], "1");
  return fn(JSON.parse(options.body).items, options.signal);
}, progress, month);

test("KST month rolls at 15:00 UTC including year change and leap day", () => {
  const boundary = Date.parse("2026-12-31T15:00:00Z");
  assert.equal(jeonseMonth(boundary - 1), "2026-12");
  assert.equal(untilNextJeonseMonth(boundary - 1), 1);
  assert.equal(jeonseMonth(boundary), "2027-01");
  assert.equal(untilNextJeonseMonth(boundary), 31 * 86400000);
  assert.equal(untilNextJeonseMonth(Date.parse("2028-02-28T15:00:00Z")), 86400000);
});

test("a late old month cannot publish even for a single batch", async () => {
  let month = "2026-12";
  let calls = 0;
  await assert.rejects(read(scopeOf(1), items => {
    calls++;
    month = "2027-01";
    return response(items);
  }, undefined, undefined, () => month));
  assert.equal(calls, 2);
});

test("progress counts complete groups only and resets on full edition retry", async () => {
  const progress = [];
  let calls = 0;
  await read(scopeOf(65), items => response(items, ++calls === 1 ? "A" : "B"),
    undefined, value => progress.push(value));
  assert.ok(progress.every(p => p.total === 65));
  assert.deepEqual(progress.map(p => p.done), [0, 64, 0, 64, 65]);
});

test("scope deduplicates passing groups regardless of order, empty scope skips fetch", async () => {
  const a = home("a|b"), b = home("b");
  assert.equal(jeonseScope([a, b, a]), jeonseScope([b, a]));
  assert.equal(JSON.parse(jeonseScope([a, b])).length, 4);
  assert.equal((await read(jeonseScope([]), assert.fail)).size, 0);
});

test("all grade subsets preserve list order, marker, highlights and matching groups", () => {
  const listed = [home("c"), home("a"), home("b"), home("d")];
  const pins = [home("z"), listed[1], listed[0]];
  const results = new Map(listed.map((c, i) => [c.complex_id, [
    {...area("59.99", JEONSE_GRADES[i % 3]), area_group: i === 3 ? 40 : 60}
  ]]));
  assert.equal(withJeonse(listed, null), listed);
  for (let mask = 0; mask < 8; mask++) {
    const grades = JEONSE_GRADES.filter((_, i) => mask & (1 << i));
    const matches = jeonseMatches(listed, results, grades);
    const filtered = withJeonse(listed, matches);
    const ids = ["c", "a", "b"].filter((_, i) => mask & (1 << i));
    assert.deepEqual(filtered.map(c => c.complex_id), ids);
    assert.deepEqual(withJeonse(pins, matches).map(c => c.complex_id), ["a", "c"].filter(id => ids.includes(id)));
    for (const c of filtered) assert.equal(c.marker, listed.find(x => x.complex_id === c.complex_id).marker);
  }
  assert.ok(listed.every(c => !c.jeonse));
});

test("marker group takes priority, then ascending group and exact decimal independent of grade", () => {
  const c = home("a");
  c.groups.push({area_group: 40});
  const notice = {...area("84.900000000000000001"), area_group: 85, zero_active_notice: true, zero_active_message: "주의"};
  const results = new Map([["a", [
    {...area("59.9", "보통"), area_group: 60}, {...area("39.2", "희소"), area_group: 40},
    {...area("84.900000000000000002", "보통"), area_group: 85}, notice
  ]]]);
  assert.deepEqual(jeonseMatches([c], results, JEONSE_GRADES).get("a"), {...notice, extraCount: 3});
  assert.equal(jeonseMatches([c], results, ["보통"]).get("a").exclusive_m2, "84.900000000000000002");
  c.marker = {area_group: 95};
  assert.equal(jeonseMatches([c], results, JEONSE_GRADES).get("a").area_group, 40);
});

test("64 pairs per batch, at most two active, 413 splits without truncating", async () => {
  let active = 0, peak = 0;
  const sizes = [];
  const results = await read(scopeOf(129), async items => {
    sizes.push(items.length);
    peak = Math.max(peak, ++active);
    await new Promise(resolve => setImmediate(resolve));
    active--;
    return items.length > 32 ? new Response(null, {status: 413}) : response(items);
  });
  assert.equal(results.size, 129);
  assert.deepEqual(sizes.sort((a, b) => a - b), [1, 32, 32, 32, 32, 64, 64]);
  assert.equal(peak, 2);
  assert.deepEqual(results.get("0"), []);
});

test("mixed month or edition discards all batches and retries once", async () => {
  for (const field of ["month", "edition"]) {
    let calls = 0;
    const data = await read(scopeOf(65), items => {
      const old = ++calls === 1;
      return response(items, old && field === "edition" ? "A" : "B", old && field === "month" ? "2026-11" : "2026-12",
        [area(old ? "59.1" : "59.2")]);
    });
    assert.equal(calls, 4);
    assert.ok([...data.values()].every(([a]) => a.exclusive_m2 === "59.2"));
  }
  let calls = 0;
  await assert.rejects(read(scopeOf(65), items => response(items, String(++calls))));
  assert.equal(calls, 4);
});

const summaryRow = {complex_id:"0", area_group:60, areas:[area("59.900000000000000001")]};
const summaryResponse = (items, month = "2026-12") =>
  Response.json({origin_month:month, items}, {headers:{"X-Jipfit-Edition":"A"}});

test("256 pairs use batches, larger scopes read one sparse summary and keep only requested pairs", async () => {
  let calls = 0;
  await read(scopeOf(256), items => { calls++; return response(items); });
  assert.equal(calls, 4);
  calls = 0;
  const progress = [];
  const data = await loadJeonse(scopeOf(257), new AbortController().signal, (url, options) => {
    calls++;
    assert.equal(url, "/api/rentals/activity/map/summary");
    assert.equal(options.method, "POST");
    assert.equal(options.cache, "no-store");
    assert.deepEqual(options.headers, {"Content-Type":"application/json", "X-Jipfit-Action":"1"});
    assert.equal(options.body, "{}");
    return summaryResponse([{...summaryRow, area_group:85}, {...summaryRow, complex_id:"outside"},
      ...Array.from({length:70}, (_, i) => ({...summaryRow, complex_id:String(i)}))]);
  }, p => progress.push(p.done), () => "2026-12");
  assert.equal(calls, 1);
  assert.deepEqual(progress, [0, 257]);
  assert.equal(data.size, 70);
  assert.deepEqual(data.get("0"), [{...summaryRow.areas[0], area_group:60}]);
  assert.equal(data.has("outside"), false);
});

test("summary fails closed on overflow, missing edition, duplicate or non-public data even outside scope", async () => {
  for (const invalid of [
    new Response(null, {status:413}), Response.json({origin_month:"2026-12", items:[]}),
    summaryResponse([summaryRow, summaryRow]), summaryResponse([{...summaryRow, area_group:"60"}]),
    summaryResponse([{...summaryRow, areas:[]}]), summaryResponse([{...summaryRow, score:1}]),
    summaryResponse([{...summaryRow, areas:[area("59.9"), area("59.90")]}]),
    summaryResponse([{...summaryRow, complex_id:"outside", areas:[{...area("59.9"), score:1}]}])
  ]) {
    let calls = 0;
    await assert.rejects(loadJeonse(scopeOf(257), new AbortController().signal,
      () => { calls++; return invalid; }, undefined, () => "2026-12"));
    assert.equal(calls, 1);
  }
});

test("summary retries a stale month once and ignores aborted responses", async () => {
  const controller = new AbortController();
  let calls = 0;
  const data = await loadJeonse(scopeOf(257), controller.signal,
    () => ++calls === 1 ? summaryResponse([summaryRow], "2026-11") : summaryResponse([]),
    undefined, () => "2026-12");
  assert.equal(calls, 2);
  assert.equal(data.size, 0);
  await assert.rejects(loadJeonse(scopeOf(257), controller.signal, () => {
    controller.abort();
    return summaryResponse([summaryRow]);
  }, undefined, () => "2026-12"), {name:"AbortError"});
});

test("single pair overflow, unavailable server, invalid or incomplete responses fail closed", async () => {
  for (const fn of [
    () => new Response(null, {status: 413}), () => new Response(null, {status: 503}),
    () => { throw new TypeError("offline"); }, () => response([]), items => response(items, ""),
    items => response(items, "A", "2026-12", [{...area("59.9"), score: 1}]),
    items => response(items, "A", "2026-12", [{...area("59.9"), zero_active_notice: true}])
  ]) await assert.rejects(read(scopeOf(1), fn));
});

test("late response after abort cannot replace a newer successful range", async () => {
  const controller = new AbortController();
  let finish;
  const old = read(scopeOf(1), items => new Promise(resolve => { finish = () => resolve(response(items)); }), controller.signal);
  controller.abort();
  const fresh = await read(scopeOf(2), items => response(items));
  finish();
  await assert.rejects(old, {name: "AbortError"});
  assert.equal(fresh.size, 2);
});
