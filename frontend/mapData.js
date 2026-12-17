import { dongOf, markerGroup } from "./display.mjs";

// Bounds order: south, west, north, east.

export const isDemolitionConfirmed = complex =>
  Boolean(complex?.demolition_confirmed === true ||
    complex?.groups?.some(group => group?.demolition_confirmed === true));

export function hasValidCoordinates(complex) {
  if (complex?.latitude == null || complex?.longitude == null) return false;
  const lat = Number(complex.latitude);
  const lng = Number(complex.longitude);
  return Number.isFinite(lat) && Number.isFinite(lng) &&
    lat >= 33 && lat <= 39 && lng >= 124 && lng <= 132;
}

export const eligibleForMap = complex =>
  !isDemolitionConfirmed(complex) &&
  (complex?.trade_count == null || Number(complex.trade_count) > 0) &&
  Boolean(markerGroup(complex?.groups));

export const isMapPositioned = complex =>
  eligibleForMap(complex) && hasValidCoordinates(complex);

export const positionedComplexes = complexes =>
  (complexes || []).filter(isMapPositioned);

export function districtNames(districts, bounds) {
  if (!bounds) return districts.filter(d => d.name === "광진구").map(d => d.name);
  const [south, west, north, east] = bounds;
  return districts.filter(({bounds: box}) => !box ||
    (box[0] <= north && box[2] >= south && box[1] <= east && box[3] >= west)).map(d => d.name);
}

// The districts whose complexes load. On the first view and right after a district or dong is picked only that
// district loads (`pinned`); once the user moves the map, every district whose box touches the view loads.
export function loadScope(districts, bounds, pinned) {
  if (pinned) return districts.filter(d => d.name === pinned).map(d => d.name);
  return districtNames(districts, bounds);
}

// At this zoom and below, districts are shown by name instead of loading their complexes.
export const DISTRICT_ZOOM = 11;

export function clusterMarkers(items, zoom, selectedId) {
  if (zoom >= 15) return items;
  const scale = 256 * 2 ** zoom / 90;
  const groups = new Map();
  for (const item of items) {
    const {latitude, longitude, complex_id: id} = item;
    const sin = Math.sin(latitude * Math.PI / 180);
    const x = Math.floor((longitude + 180) / 360 * scale);
    const y = Math.floor((0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * scale);
    const key = id === selectedId ? "selected:" + id : x + ":" + y;
    const group = groups.get(key) || [];
    group.push(item);
    groups.set(key, group);
  }
  return Array.from(groups, ([key, group]) => group.length === 1 ? group[0] : ({
    complex_id: "cluster:" + key,
    count: group.length,
    ids: group.map(item => item.complex_id),
    latitude: group.reduce((sum, item) => sum + Number(item.latitude), 0) / group.length,
    longitude: group.reduce((sum, item) => sum + Number(item.longitude), 0) / group.length
  }));
}


/**
 * Resolve the selected ward's map center without mistaking stale homes from the
 * previously selected ward for an empty result. A null center means "wait for
 * district metadata or homes", never "navigate to Seoul City Hall".
 */
export function districtCenter(district, complexes, bounds) {
  if (!district) return [37.5665, 126.978];
  const points = (complexes || []).filter(c => {
    const ward = c.complex_id?.trim().split(/\s+/)[1] || c.address?.trim().split(/\s+/)[1];
    const lat = Number(c.latitude), lng = Number(c.longitude);
    return ward === district && c.latitude != null && c.longitude != null &&
      Number.isFinite(lat) && Number.isFinite(lng) &&
      lat >= 37 && lat <= 38 && lng >= 126 && lng <= 128;
  });
  if (points.length) {
    return [
      points.reduce((sum, c) => sum + Number(c.latitude), 0) / points.length,
      points.reduce((sum, c) => sum + Number(c.longitude), 0) / points.length
    ];
  }
  // The district catalog is available before its on-demand apartment data.
  // Use its geographic bounds while the next district's homes are loading.
  if (Array.isArray(bounds) && bounds.length === 4) {
    const [south, west, north, east] = bounds.map(Number);
    if ([south, west, north, east].every(Number.isFinite) &&
        south <= north && west <= east &&
        south >= 37 && north <= 38 && west >= 126 && east <= 128) {
      return [(south + north) / 2, (west + east) / 2];
    }
  }
  return null;
}

// One entry per complex with its area-group rows; complex-level fields come from the first row.
export function groupComplexes(rows) {
  const index = new Map();
  for (const row of rows || []) {
    if (!index.has(row.complex_id)) index.set(row.complex_id, {...row, groups: []});
    index.get(row.complex_id).groups.push(row);
  }
  return Array.from(index.values());
}

export function insideBounds({latitude, longitude}, [south, west, north, east]) {
  return latitude >= south && latitude <= north && longitude >= west && longitude <= east;
}

// Web Mercator in screen pixels, used by the coordinate map that replaces an unavailable Naver map.
const worldSize = zoom => 256 * 2 ** zoom;

function project(latitude, longitude, zoom) {
  const sin = Math.sin(latitude * Math.PI / 180);
  return [(longitude + 180) / 360 * worldSize(zoom),
    (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * worldSize(zoom)];
}

function unproject(x, y, zoom) {
  return [Math.atan(Math.sinh(Math.PI * (1 - 2 * y / worldSize(zoom)))) * 180 / Math.PI,
    x / worldSize(zoom) * 360 - 180];
}

export function screenPoint(latitude, longitude, {center, zoom}, width, height) {
  const [x, y] = project(latitude, longitude, zoom);
  const [cx, cy] = project(center[0], center[1], zoom);
  return [x - cx + width / 2, y - cy + height / 2];
}

export function viewBounds({center, zoom}, width, height) {
  const [x, y] = project(center[0], center[1], zoom);
  const [north, west] = unproject(x - width / 2, y - height / 2, zoom);
  const [south, east] = unproject(x + width / 2, y + height / 2, zoom);
  return [south, west, north, east];
}

// The closest whole zoom level at which the bounds fit into the box.
export function fitView([south, west, north, east], width, height) {
  const [left, top] = project(north, west, 0);
  const [right, bottom] = project(south, east, 0);
  const scale = Math.min(width / Math.max(right - left, 1e-9), height / Math.max(bottom - top, 1e-9));
  const zoom = Math.max(6, Math.min(18, Math.floor(Math.log2(scale))));
  return {center: unproject((left + right) / 2, (top + bottom) / 2, 0), zoom};
}

// [south, west, north, east] of the positioned items, or null without any.
export function boundsOf(items) {
  if (!items?.length) return null;
  const lat = items.map(item => Number(item.latitude)), lng = items.map(item => Number(item.longitude));
  return [Math.min(...lat), Math.min(...lng), Math.max(...lat), Math.max(...lng)];
}

export const boundsCenter = ([south, west, north, east]) => [(south + north) / 2, (west + east) / 2];

// While additional districts are still loading, keep already shown rows in place and append new rows behind them.
export function stabilizeList(items, prevIds, sortFn, loading) {
  if (!loading || !prevIds?.length) return sortFn(items);
  const rank = new Map(prevIds.map((id, index) => [id, index]));
  const existing = [];
  const added = [];
  for (const item of items) {
    if (rank.has(item.complex_id)) existing.push(item);
    else added.push(item);
  }
  existing.sort((a, b) => rank.get(a.complex_id) - rank.get(b.complex_id));
  return [...existing, ...sortFn(added)];
}

// What the map shows at a zoom level: district names from afar, otherwise clusters and complexes.
// Highlighted complexes (favorites, the comparison tray) are never clustered and are drawn last, on top.
export function mapPins(complexes, districts, zoom, selectedId, highlights = []) {
  if (zoom > DISTRICT_ZOOM) {
    const marked = highlights || [];
    if (!marked.length) return clusterMarkers(complexes, zoom, selectedId);
    const pinned = new Set(marked.map(pin => pin.complex_id));
    const ordinary = (complexes || []).filter(complex => !pinned.has(complex.complex_id));
    return [...clusterMarkers(ordinary, zoom, selectedId), ...marked];
  }
  return districts.filter(d => d.bounds).map(d => {
    const [latitude, longitude] = boundsCenter(d.bounds);
    return {complex_id: "district:" + d.name, district: d, latitude, longitude};
  });
}

// The district holding the point; where boxes overlap, the one whose middle is nearest.
export function districtAt(districts, latitude, longitude) {
  const distance = box => {
    const [lat, lng] = boundsCenter(box);
    return (lat - latitude) ** 2 + ((lng - longitude) * Math.cos(latitude * Math.PI / 180)) ** 2;
  };
  return districts.filter(d => d.bounds && insideBounds({latitude, longitude}, d.bounds))
    .sort((a, b) => distance(a.bounds) - distance(b.bounds))[0]?.name || null;
}

// Legal dongs of the complexes in a district, in Korean order.
export function groupDongs(complexes) {
  const dongs = new Map();
  for (const complex of complexes || []) {
    const dong = dongOf(complex.complex_id);
    if (!dongs.has(dong)) dongs.set(dong, []);
    dongs.get(dong).push(complex);
  }
  return Array.from(dongs, ([dong, list]) => ({dong, complexes: list}))
    .sort((a, b) => a.dong.localeCompare(b.dong, "ko"));
}
