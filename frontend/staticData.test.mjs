import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";
import {
  boundsOf,
  clusterMarkers,
  districtAt,
  groupDongs,
  mapPins,
  stabilizeList,
  districtNames,
  loadScope,
  districtCenter,
  eligibleForMap,
  fitView,
  groupComplexes,
  insideBounds,
  screenPoint,
  viewBounds,
  hasValidCoordinates,
  isDemolitionConfirmed,
  isMapPositioned,
  positionedComplexes,
} from "./mapData.js";

const districts = [
  {code: "11215", name: "광진구", bounds: [37.52, 127.06, 37.58, 127.12]},
  {code: "11500", name: "강서구", bounds: [37.5, 126.75, 37.6, 126.85]},
];
const row = name => ({ complex_id: "서울 " + name + " 테스트", area_group: 60 });
const fresh = name => import("./staticData.js?" + name);
const reflect = data => Response.json(data);
const noFacilities = {sources: [], items: {}};
const sources = ["공동주택 기준", "역 기준", "학교 기준"];
const isFacilities = url => url.startsWith("/api/facilities?");
const facilitiesFor = name => ({sources, items: {[row(name).complex_id]: {households: 100}}});

test("first view requests only the selected district and revisits reuse its response", async t => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async url => {
    seen.push(url);
    if (url === "/api/districts") return reflect(districts);
    const name = new URL(url, "http://localhost").searchParams.get("district");
    return reflect(isFacilities(url) ? facilitiesFor(name) : [row(name)]);
  });
  const {readDistricts, readHomes} = await fresh("scoped");
  const [catalog, initial] = await Promise.all([readDistricts(), readHomes(["광진구"])]);
  assert.deepEqual(catalog, districts);
  assert.deepEqual(initial, [{...row("광진구"), facilities: {households: 100}, facility_sources: sources}]);
  assert.equal(seen.length, 3);
  assert.deepEqual(await readHomes(["광진구"]), initial);
  assert.equal(seen.length, 3);
  assert.equal((await readHomes(["강서구"]))[0].facilities.households, 100);
  assert.equal(seen.length, 5);
  assert.ok(seen.every(url => url.startsWith("/api/") && !url.includes("live_only")));
});

test("a missing district endpoint raises the error as it is", async t => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async url => {
    seen.push(url);
    return new Response(null, {status: 404});
  });
  const {readDistricts, readHomes} = await fresh("compatibility");
  await assert.rejects(readDistricts(), {status: 404});
  await assert.rejects(readHomes(["광진구"]), {status: 404});
  assert.deepEqual(seen, ["/api/districts", "/api/districts"]);
});

test("an aborted request does not invalidate the shared district response", async t => {
  const controller = new AbortController();
  let resolveRows;
  const started = new Promise(resolve => { resolveRows = resolve; });
  t.mock.method(globalThis, "fetch", url => url === "/api/districts" ? reflect(districts) : isFacilities(url) ? reflect(noFacilities) : started);
  const {readDistricts, readHomes} = await fresh("abort");
  await readDistricts();
  const cancelled = readHomes(["광진구"], controller.signal);
  const other = readHomes(["광진구"]);
  await Promise.resolve();
  controller.abort();
  resolveRows(reflect([row("광진구")]));
  await assert.rejects(cancelled, {name: "AbortError"});
  assert.deepEqual(await other, [row("광진구")]);
});

test("whole trade history comes directly from the existing DB API", async t => {
  const trades = [{contract_date: "2026-10-01", is_cancelled: true}];
  const id = row("광진구").complex_id;
  t.mock.method(globalThis, "fetch", async raw => {
    const path = new URL(raw, "http://localhost");
    assert.equal(path.pathname, "/api/trades");
    assert.equal(path.searchParams.get("complex_id"), id);
    assert.equal(path.searchParams.get("area_group"), "60");
    return reflect(trades);
  });
  const {readTrades} = await fresh("trades");
  assert.deepEqual(await readTrades(id, 60), trades);
});

test("Pages forwards the district endpoint to the existing API origin", async t => {
  t.mock.method(globalThis, "fetch", async url => {
    assert.equal(url.toString(), "https://api.example.com/api/districts");
    return reflect(districts);
  });
  const response = await worker.fetch(new Request("https://jipfit.example/api/districts"), {
    API_ORIGIN: "https://api.example.com",
  });
  assert.deepEqual(await response.json(), districts);
});

test("zoom steps decide between circles, representative pins and every pin (session I)", () => {
  // Changed from the old rule (90px cells below zoom 15, nothing grouped from 15): 12-13 circles only,
  // 14-16 representative pins + circles, 17 and up every pin. The selected complex is always a pin.
  const points = [0, 1, 2].map(i => ({complex_id: String(i), latitude: 37.55, longitude: 127.1}));
  const at12 = clusterMarkers(points, 12, "0");
  assert.deepEqual(at12.map(p => p.count || 1), [1, 2]);
  assert.equal(at12[0].complex_id, "0");
  assert.deepEqual(at12[1].ids, ["1", "2"]);
  assert.deepEqual(clusterMarkers(points, 17), points);
  assert.deepEqual(clusterMarkers(points, 18), points);
  assert.deepEqual(districtNames(districts, [37.52, 127.06, 37.56, 127.09]), ["광진구"]);
});

test("a picked district loads alone until the map moves, then the districts in view load", () => {
  const wide = [37.4, 126.7, 37.7, 127.2];
  assert.deepEqual(districtNames(districts, wide), ["광진구", "강서구"]);
  assert.deepEqual(loadScope(districts, wide, "광진구"), ["광진구"]);
  assert.deepEqual(loadScope(districts, wide, "강서구"), ["강서구"]);
  assert.deepEqual(loadScope(districts, wide, null), ["광진구", "강서구"]);
  assert.deepEqual(loadScope(districts, null, null), ["광진구"]);
  assert.deepEqual(loadScope([], wide, "광진구"), []);
});

test("district navigation never falls back to City Hall while another ward is loading", () => {
  const gwangjin = {complex_id: "서울특별시 광진구 화양동|1|단지", latitude: 37.55, longitude: 127.07};
  const gangnam = {complex_id: "서울특별시 강남구 역삼동|1|단지", latitude: 37.50, longitude: 127.04};
  const bounds = [37.46, 127.02, 37.54, 127.12];

  // The old ward's homes can remain on screen while readHomes resolves.
  assert.equal(districtCenter("강남구", [gwangjin], null), null);
  const fallback = districtCenter("강남구", [gwangjin], bounds);
  assert.ok(Math.abs(fallback[0] - 37.5) < 1e-9);
  assert.ok(Math.abs(fallback[1] - 127.07) < 1e-9);
  assert.deepEqual(districtCenter("강남구", [gwangjin, gangnam], bounds), [gangnam.latitude, gangnam.longitude]);

  // The whole-Seoul view alone is allowed to use the City Hall center.
  assert.deepEqual(districtCenter("", [], null), [37.5665, 126.978]);
});

test("facilities join their complex and every other row keeps only the data basis", async t => {
  const first = row("광진구");
  const second = {...first, area_group: 85};
  const unmatched = {...first, complex_id: first.complex_id + " 신규"};
  const item = {households: 206, parking: 1.08, station: ["역", "9호선", 412, 37.5, 126.96], schools: []};
  const seen = [];
  t.mock.method(globalThis, "fetch", async url => {
    seen.push(url);
    if (url === "/api/districts") return reflect(districts);
    if (isFacilities(url)) return reflect({sources, items: {[first.complex_id]: item}});
    return reflect([first, second, unmatched]);
  });
  const {readHomes} = await fresh("merge");
  assert.deepEqual(await readHomes(["광진구"]), [
    {...first, facilities: item, facility_sources: sources},
    {...second, facilities: item, facility_sources: sources},
    {...unmatched, facility_sources: sources},
  ]);
  assert.deepEqual(seen.slice(1).map(decodeURIComponent).sort(), [
    "/api/complexes?include_sort=true&district=광진구",
    "/api/facilities?district=광진구",
  ]);
});

test("a failed or unexpected facility answer keeps the list", async t => {
  const answers = {
    "http-error": () => new Response(null, {status: 500}),
    "network-error": () => Promise.reject(new TypeError("fetch failed")),
    "not-json": () => new Response("<!doctype html>"),
    "old-server": () => reflect({detail: "Not Found"}),
    "empty-tables": () => reflect(noFacilities),
  };
  for (const [name, answer] of Object.entries(answers)) {
    const mock = t.mock.method(globalThis, "fetch", async url => {
      if (url === "/api/districts") return reflect(districts);
      return isFacilities(url) ? answer() : reflect([row("광진구")]);
    });
    const {readHomes} = await fresh("facility-" + name);
    assert.deepEqual(await readHomes(["광진구"]), [row("광진구")], name);
    mock.mock.restore();
  }
});

test("invalidateHomesCache forces a fresh fetch even before the 5-minute TTL expires", async t => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async url => {
    if (url === "/api/districts") return reflect(districts);
    if (isFacilities(url)) return reflect(noFacilities);
    calls += 1;
    return reflect([{...row("광진구"), marker_price_manwon: 100000 + calls}]);
  });
  const {readHomes, invalidateHomesCache} = await fresh("invalidate");
  const first = await readHomes(["광진구"]);
  const cached = await readHomes(["광진구"]);
  assert.equal(calls, 1);
  assert.deepEqual(cached, first);
  invalidateHomesCache();
  const refreshed = await readHomes(["광진구"]);
  assert.equal(calls, 2);
  assert.equal(refreshed[0].marker_price_manwon, 100002);
});

test("Pages worker forwards /api/facilities and no longer the metadata revision", async t => {
  const seen = [];
  t.mock.method(globalThis, "fetch", async url => {
    seen.push(url.toString());
    return reflect(noFacilities);
  });
  const env = {API_ORIGIN: "https://api.example.com"};
  const response = await worker.fetch(
    new Request("https://jipfit.example/api/facilities?district=%EA%B4%91%EC%A7%84%EA%B5%AC"), env);
  assert.deepEqual(await response.json(), noFacilities);
  assert.deepEqual(seen, ["https://api.example.com/api/facilities?district=%EA%B4%91%EC%A7%84%EA%B5%AC"]);
  const removed = await worker.fetch(new Request("https://jipfit.example/api/metadata-revision"), env);
  assert.equal(removed.status, 404);
  const post = await worker.fetch(new Request("https://jipfit.example/api/facilities", {method: "POST"}), env);
  assert.equal(post.status, 405);
  assert.equal(seen.length, 1);
});

test("common map positioning excludes confirmed demolished or unpositioned complexes across markers and clusters", () => {
  const presentComplex = {
    complex_id: "서울특별시 광진구 구의동|631-1|현대프라임",
    name: "현대프라임",
    latitude: 37.5374,
    longitude: 127.0976,
    trade_count: 15,
    demolition_confirmed: false,
    groups: [{area_group: 85, predictable: true, marker_price_manwon: 169000, demolition_confirmed: false}],
  };
  const demolishedComplex = {
    ...presentComplex,
    complex_id: "서울특별시 광진구 구의동|100|멸실확정단지",
    name: "멸실확정단지",
    demolition_confirmed: true,
    groups: [{area_group: 85, predictable: true, marker_price_manwon: 150000, demolition_confirmed: true}],
  };
  const pendingComplex = {
    ...presentComplex,
    complex_id: "서울특별시 광진구 구의동|200|판정보류단지",
    name: "판정보류단지",
    demolition_confirmed: false,
    groups: [{area_group: 85, predictable: false, marker_price_manwon: 130000, demolition_confirmed: false}],
  };
  const nullCoordComplex = {
    ...presentComplex,
    complex_id: "서울특별시 광진구 구의동|300|주소정정대기단지",
    name: "주소정정대기단지",
    latitude: null,
    longitude: null,
  };

  assert.equal(isDemolitionConfirmed(presentComplex), false);
  assert.equal(isDemolitionConfirmed(demolishedComplex), true);
  assert.equal(hasValidCoordinates(presentComplex), true);
  assert.equal(hasValidCoordinates(nullCoordComplex), false);
  assert.equal(eligibleForMap(presentComplex), true);
  assert.equal(eligibleForMap(pendingComplex), true);
  assert.equal(eligibleForMap(demolishedComplex), false);
  assert.equal(isMapPositioned(demolishedComplex), false);
  assert.equal(isMapPositioned(nullCoordComplex), false);

  const positioned = positionedComplexes([
    presentComplex,
    demolishedComplex,
    pendingComplex,
    nullCoordComplex,
  ]);
  assert.deepEqual(
    positioned.map(c => c.complex_id),
    [presentComplex.complex_id, pendingComplex.complex_id]
  );

  // Even when the demolished complex is selectedId, clusterMarkers(positioned, ...) never includes it.
  const clustered = clusterMarkers(positioned, 11, demolishedComplex.complex_id);
  assert.equal(clustered.some(pin => pin.complex_id === demolishedComplex.complex_id), false);
});

test("NULL coordinates and confirmed demolitions from the API stay off the map", async t => {
  const addrCleared = {complex_id: "서울특별시 광진구 구의동|631-1|주소변경", area_group: 85,
    latitude: null, longitude: null, demolition_confirmed: false};
  const demolished = {complex_id: "서울특별시 광진구 구의동|100|멸실단지", area_group: 85,
    latitude: 37.54, longitude: 127.08, demolition_confirmed: true};
  t.mock.method(globalThis, "fetch", async url => {
    if (url === "/api/districts") return reflect(districts);
    return reflect(isFacilities(url) ? noFacilities : [addrCleared, demolished]);
  });
  const {readHomes} = await fresh("live-values");
  const rows = await readHomes(["광진구"]);
  assert.deepEqual(rows, [addrCleared, demolished]);
  assert.deepEqual(positionedComplexes(rows.map(r => ({...r, groups: [r]}))), []);
});

test("area-group rows become one entry per complex", () => {
  const first = {...row("광진구"), name: "가"}, second = {...first, area_group: 85};
  const other = {...first, complex_id: first.complex_id + " 신규"};
  const grouped = groupComplexes([first, second, other]);
  assert.deepEqual(grouped.map(c => [c.complex_id, c.groups.length]), [[first.complex_id, 2], [other.complex_id, 1]]);
  assert.equal(grouped[0].groups[1], second);
});

test("the coordinate map fits bounds into the box and places points inside it", () => {
  const bounds = [37.528, 127.062, 37.571, 127.11];
  const view = fitView(bounds, 880, 800);
  assert.equal(view.zoom, 14);
  const shown = viewBounds(view, 880, 800);
  assert.ok(shown[0] <= bounds[0] && shown[1] <= bounds[1] && shown[2] >= bounds[2] && shown[3] >= bounds[3]);
  assert.equal(insideBounds({latitude: 37.55, longitude: 127.08}, shown), true);
  assert.equal(insideBounds({latitude: 37.4, longitude: 127.08}, shown), false);
  const [x, y] = screenPoint(view.center[0], view.center[1], view, 880, 800);
  assert.ok(Math.abs(x - 440) < 1e-6 && Math.abs(y - 400) < 1e-6);
  const [west, north] = screenPoint(shown[2], shown[1], view, 880, 800);
  assert.ok(Math.abs(west) < 1e-6 && Math.abs(north) < 1e-6);
});

test("the map center names the nearest district box that holds it", () => {
  const boxes = [{name: "광진구", bounds: [37.52, 127.06, 37.58, 127.12]},
    {name: "넓은구", bounds: [37.5, 126.9, 37.6, 127.15]}];
  assert.equal(districtAt(boxes, 37.55, 127.09), "광진구");
  assert.equal(districtAt(boxes, 37.55, 126.95), "넓은구");
  assert.equal(districtAt(boxes, 37.2, 127.0), null);
});

test("dongs group the complexes of a district and span their coordinates", () => {
  const at = (dong, latitude, longitude) =>
    ({complex_id: "서울특별시 중구 " + dong + "|1|단지", latitude, longitude});
  const dongs = groupDongs([at("황학동", 37.57, 127.02), at("신당동", 37.55, 127.01), at("신당동", 37.56, 127.0)]);
  assert.deepEqual(dongs.map(d => [d.dong, d.complexes.length]), [["신당동", 2], ["황학동", 1]]);
  assert.deepEqual(boundsOf(dongs[0].complexes), [37.55, 127.0, 37.56, 127.01]);
  assert.equal(boundsOf([]), null);
});

test("from afar the map shows districts by name instead of complexes", () => {
  const points = [{complex_id: "a", latitude: 37.55, longitude: 127.1}];
  const far = mapPins(points, [...districts, {name: "좌표 없음"}], 11);
  assert.deepEqual(far.map(p => p.district.name), ["광진구", "강서구"]);
  assert.ok(Math.abs(far[0].latitude - 37.55) < 1e-9 && Math.abs(far[0].longitude - 127.09) < 1e-9);
  assert.deepEqual(mapPins(points, districts, 17), points);
});

test("highlighted complexes stay out of clusters and are drawn as their own pins on top", () => {
  const points = [0, 1, 2].map(i => ({complex_id: String(i), latitude: 37.55, longitude: 127.1}));
  const mark = {...points[1], highlight: {favorite: true, number: null}};
  const pins = mapPins(points, districts, 13, undefined, [mark]);
  assert.deepEqual(pins.map(p => p.highlight ? "mark:" + p.complex_id : "cluster:" + p.count), ["cluster:2", "mark:1"]);
  assert.equal(mapPins(points, districts, 13)[0].count, 3);
  // A highlighted pin also shows when its complex is not in the filtered complexes list, and is never clustered.
  const extra = {...points[0], complex_id: "9", highlight: {favorite: false, number: 1}};
  assert.deepEqual(mapPins([], districts, 13, undefined, [extra]), [extra]);
  // Far away the map still shows district bubbles, not individual highlights.
  assert.deepEqual(mapPins(points, districts, 11, undefined, [mark]).map(p => p.district.name), ["광진구", "강서구"]);
});

test("while districts are still loading, existing rows keep their order and new rows append behind", () => {
  const byCount = list => [...list].sort((a, b) => b.count - a.count);
  const items = [{complex_id: "prime", count: 50}, {complex_id: "eunma", count: 500}, {complex_id: "new2", count: 100}];
  const loading = stabilizeList(items, ["prime"], byCount, true);
  assert.deepEqual(loading.map(i => i.complex_id), ["prime", "eunma", "new2"]);
  const done = stabilizeList(items, ["prime"], byCount, false);
  assert.deepEqual(done.map(i => i.complex_id), ["eunma", "new2", "prime"]);
});
