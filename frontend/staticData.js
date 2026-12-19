import { publicReturns } from "./publicForecast.mjs";

// The name dates from the static-JSON era; every reader below calls the live /api/* routes.
const homesCache = new Map();
let catalogPromise;
const cacheLifetime = 5 * 60 * 1000;
let expiresAt = 0;

function expireCachedHomes() {
  if (Date.now() < expiresAt) return;
  homesCache.clear();
  catalogPromise = undefined;
  expiresAt = Date.now() + cacheLifetime;
}

export function invalidateHomesCache() {
  homesCache.clear();
  catalogPromise = undefined;
  expiresAt = 0;
}

async function readJSON(url, options) {
  const response = await fetch(url, {cache: "no-store", ...options});
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const error = new Error(typeof body?.detail === "string" ? body.detail
      : "데이터를 불러오지 못했습니다 (HTTP " + response.status + ")");
    error.status = response.status;
    error.url = url;
    throw error;
  }
  return response.json();
}

export const districtOf = value => value.split(/\s+/)[1];

function getCatalog() {
  if (!catalogPromise) {
    catalogPromise = readJSON("/api/districts").catch(error => {
      catalogPromise = null;
      throw error;
    });
  }
  return catalogPromise;
}

export async function readDistricts() {
  expireCachedHomes();
  return getCatalog();
}

// Facilities arrive separately, one record per complex; the list is still shown when that request fails.
async function districtFacilities(name) {
  const body = await readJSON("/api/facilities?" + new URLSearchParams({district: name})).catch(() => null);
  return body?.items && Array.isArray(body.sources) ? body : {sources: [], items: {}};
}

async function loadDistrict(name) {
  const query = new URLSearchParams({include_sort: "true", district: name});
  const [rows, {sources, items}] = await Promise.all([
    readJSON("/api/complexes?" + query), districtFacilities(name)
  ]);
  return rows.map(row => ({
    ...row,
    ...(row.returns && {returns: publicReturns(row.returns)}),
    ...(row.sort_returns && {sort_returns: publicReturns(row.sort_returns)}),
    ...(items[row.complex_id] && {facilities: items[row.complex_id]}),
    ...(sources.length && {facility_sources: sources})
  }));
}

function districtHomes(name) {
  if (!homesCache.has(name)) {
    homesCache.set(name, loadDistrict(name).catch(error => {
      homesCache.delete(name);
      throw error;
    }));
  }
  return homesCache.get(name);
}

export async function readHomes(names, signal) {
  signal?.throwIfAborted();
  if (!names.length) return [];
  expireCachedHomes();
  await getCatalog();
  signal?.throwIfAborted();
  const result = (await Promise.all([...new Set(names)].map(districtHomes))).flat();
  signal?.throwIfAborted();
  return result;
}

export async function readTrades(complexId, areaGroup, signal) {
  const query = new URLSearchParams({complex_id: complexId, area_group: areaGroup});
  return readJSON("/api/trades?" + query, {signal});
}

// Runs a few district requests at a time; one failure does not stop the others.
export async function inBatches(items, run, size = 4) {
  let failure;
  for (let start = 0; start < items.length; start += size) {
    const answers = await Promise.allSettled(items.slice(start, start + size).map(item => run(item)));
    failure ??= answers.find(answer => answer.status === "rejected");
  }
  if (failure) throw failure.reason;
}

