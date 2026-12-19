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

// ---- Clusters as count circles (session I) ----
// Zoom levels: <=11 district names (mapPins), 12-13 circles only, 14-16 representative pins + circles, >=17 every pin.
export const CIRCLE_ZOOM = 12;
export const REPRESENTATIVE_ZOOM = 14;
export const ALL_PINS_ZOOM = 17;
// A representative pin keeps this much room (screen px) from the pins already placed.
const PIN_GAP_X = 190, PIN_GAP_Y = 150;
// The box a single price pin covers (78px wide, 52 + 14 roof + 6 tail tall), its anchor at the bottom middle.
const PIN_HALF_WIDTH = 39, PIN_HEIGHT = 72;
const CELL = 120; // world-pixel cell used to gather the first circles and to find neighbours
const TOUCH_GAP = 4;
// Half the space a circle's number takes (14px digits, 16px from 100), so a pin never covers any part of it.
const numberHalfWidth = count => String(count).length * (count >= 100 ? 5 : 4.5) + 3;
const NUMBER_HALF_HEIGHT = 10;

export const circleRadius = count => Math.min(40, Math.max(16, 12 + 2 * Math.sqrt(count)));

const byTradesThenId = (a, b) =>
  (Number(b.item.trade_count) || 0) - (Number(a.item.trade_count) || 0) ||
  (a.item.complex_id < b.item.complex_id ? -1 : a.item.complex_id > b.item.complex_id ? 1 : 0);

// Neighbour lookup by cell index, so nothing compares every pair.
function cellIndex(entries, size, point) {
  const cells = new Map();
  const add = entry => {
    const [x, y] = point(entry);
    const key = Math.floor(x / size) + ":" + Math.floor(y / size);
    if (!cells.has(key)) cells.set(key, []);
    cells.get(key).push(entry);
  };
  entries.forEach(add);
  return {
    add,
    near(x, y, reach, visit) {
      const cx = Math.floor(x / size), cy = Math.floor(y / size), span = Math.ceil(reach / size);
      for (let i = cx - span; i <= cx + span; i++) for (let j = cy - span; j <= cy + span; j++)
        for (const entry of cells.get(i + ":" + j) || []) if (visit(entry) === false) return;
    }
  };
}

const boxOf = ([x, y]) => ({left: x - PIN_HALF_WIDTH, right: x + PIN_HALF_WIDTH, top: y - PIN_HEIGHT, bottom: y});
const boxesTouch = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

// What the map draws for the loaded complexes: pins for the selected and highlighted complexes and (from zoom 14)
// for representative complexes with many trades, and numbered circles for everybody else. The same input always
// gives the same output, and pins plus circle numbers always add up to the number of items.
// `items` are all loaded complexes, never only the ones in view; `marked` are highlight pins drawn separately.
export function clusterMarkers(items, zoom, selectedId, marked = []) {
  if (zoom >= ALL_PINS_ZOOM) return items;
  const at = (latitude, longitude) => project(latitude, longitude, zoom);
  const entries = items.map(item => ({item, point: at(item.latitude, item.longitude)}))
    .sort(byTradesThenId);
  const placed = []; // screen anchors of every pin: marked, selected, representative, lone
  for (const pin of marked) placed.push(at(pin.latitude, pin.longitude));
  const pins = [];
  const rest = [];
  const crowded = (point, gapX, gapY, list) => list.some(other =>
    Math.abs(other[0] - point[0]) < gapX && Math.abs(other[1] - point[1]) < gapY);
  for (const entry of entries) if (entry.item.complex_id === selectedId) {
    pins.push(entry.item);
    placed.push(entry.point);
  }
  const representative = zoom >= REPRESENTATIVE_ZOOM;
  if (representative) {
    const grid = new Map();
    const keyOf = point => Math.floor(point[0] / PIN_GAP_X) + ":" + Math.floor(point[1] / PIN_GAP_Y);
    const add = point => { const key = keyOf(point); (grid.get(key) || grid.set(key, []).get(key)).push(point); };
    const free = point => {
      const cx = Math.floor(point[0] / PIN_GAP_X), cy = Math.floor(point[1] / PIN_GAP_Y);
      for (let i = cx - 1; i <= cx + 1; i++) for (let j = cy - 1; j <= cy + 1; j++)
        if (crowded(point, PIN_GAP_X, PIN_GAP_Y, grid.get(i + ":" + j) || [])) return false;
      return true;
    };
    placed.forEach(add);
    for (const entry of entries) {
      if (entry.item.complex_id === selectedId) continue;
      if (free(entry.point)) {
        pins.push(entry.item);
        placed.push(entry.point);
        add(entry.point);
      } else rest.push(entry);
    }
  } else for (const entry of entries) if (entry.item.complex_id !== selectedId) rest.push(entry);

  // First circles: world cells of CELL px, centre = mean of the members.
  const cells = new Map();
  for (const entry of rest) {
    const key = Math.floor(entry.point[0] / CELL) + ":" + Math.floor(entry.point[1] / CELL);
    if (!cells.has(key)) cells.set(key, []);
    cells.get(key).push(entry);
  }
  let circles = Array.from(cells.values(), members => ({members, x: 0, y: 0, r: 0}));
  const refresh = circle => {
    circle.x = circle.members.reduce((sum, m) => sum + m.point[0], 0) / circle.members.length;
    circle.y = circle.members.reduce((sum, m) => sum + m.point[1], 0) / circle.members.length;
    circle.r = circleRadius(circle.members.length);
  };
  circles.forEach(refresh);
  const order = list => list.sort((a, b) => a.x - b.x || a.y - b.y || a.members[0].item.complex_id.localeCompare(b.members[0].item.complex_id));
  const join = (a, b) => { a.members.push(...b.members); refresh(a); };

  // One pass: circles that touch merge; a circle of one or two complexes joins the nearest circle within CELL px.
  function mergePass() {
    order(circles);
    const index = cellIndex(circles, CELL, c => [c.x, c.y]);
    const gone = new Set();
    let changed = false;
    for (const circle of circles) {
      if (gone.has(circle)) continue;
      let best = null, bestDistance = Infinity;
      const small = circle.members.length <= 2;
      index.near(circle.x, circle.y, CELL + 80, other => {
        if (other === circle || gone.has(other)) return;
        const distance = Math.hypot(other.x - circle.x, other.y - circle.y);
        const touching = distance < circle.r + other.r + TOUCH_GAP;
        const absorbs = distance <= CELL && (small || other.members.length <= 2);
        if ((touching || absorbs) && distance < bestDistance) { best = other; bestDistance = distance; }
      });
      if (best) { join(circle, best); gone.add(best); changed = true; }
    }
    if (changed) circles = circles.filter(c => !gone.has(c));
    return changed;
  }
  while (mergePass());

  // A circle left with one complex is drawn as that complex's pin unless the pin would sit on another pin.
  const pinBoxes = placed.map(boxOf);
  const boxIndex = () => cellIndex(pinBoxes.map((box, i) => ({box, point: placed[i]})), 200, e => e.point);
  const overlaps = (box, index) => {
    let hit = false;
    index.near((box.left + box.right) / 2, box.bottom, PIN_HEIGHT + 80, other => {
      if (boxesTouch(box, other.box)) { hit = true; return false; }
    });
    return hit;
  };
  let index = boxIndex();
  const lone = [], kept = [];
  for (const circle of order(circles)) (circle.members.length === 1 ? lone : kept).push(circle);
  const circlesLeft = kept;
  for (const circle of lone) {
    const box = boxOf([circle.x, circle.y]);
    if (overlaps(box, index)) circlesLeft.push(circle);
    else {
      const member = circle.members[0];
      pins.push(member.item);
      placed.push(member.point);
      pinBoxes.push(box);
      index.add({box, point: [circle.x, circle.y]});
    }
  }
  circles = circlesLeft;

  // A circle whose number would lie under a pin box moves beside or below the box so the number stays visible;
  // circles that touch afterwards merge, then everything is checked again.
  for (let round = 0; round < 8; round++) {
    index = boxIndex();
    for (const circle of order(circles)) for (let tries = 0; tries < 3; tries++) {
      const halfWidth = numberHalfWidth(circle.members.length);
      let inside = null;
      index.near(circle.x, circle.y, PIN_HEIGHT + 80, other => {
        const b = other.box;
        if (circle.x > b.left - halfWidth && circle.x < b.right + halfWidth &&
          circle.y > b.top - NUMBER_HALF_HEIGHT && circle.y < b.bottom + NUMBER_HALF_HEIGHT) { inside = b; return false; }
      });
      if (!inside) break;
      const options = [[inside.left - halfWidth, circle.y], [inside.right + halfWidth, circle.y],
        [circle.x, inside.bottom + NUMBER_HALF_HEIGHT]];
      options.sort((p, q) => Math.hypot(p[0] - circle.x, p[1] - circle.y) - Math.hypot(q[0] - circle.x, q[1] - circle.y));
      [circle.x, circle.y] = options[0];
    }
    if (!mergePass()) break;
  }

  const result = [...pins];
  for (const circle of order(circles)) {
    const ids = circle.members.map(m => m.item.complex_id).sort();
    const [latitude, longitude] = unproject(circle.x, circle.y, zoom);
    result.push({
      complex_id: "cluster:" + ids[0] + ":" + ids.length,
      count: ids.length,
      ids,
      latitude,
      longitude,
      radius: circle.r,
      bounds: boundsOf(circle.members.map(m => m.item))
    });
  }
  return result;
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
    return [...clusterMarkers(ordinary, zoom, selectedId, marked), ...marked];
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
