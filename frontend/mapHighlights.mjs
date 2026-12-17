// Pure marker classification for the map: favorite area groups and the comparison tray.
// No DOM, no requests. A highlight is one pin per complex, drawn from that area group's latest trade.
import { hasValidCoordinates } from "./mapData.js";

const validItem = item => typeof item?.complex_id === "string" && item.complex_id &&
  item.area_group != null && String(item.area_group) !== "";

// → Map<complex_id, {favorite, number, area_group}>
// The comparison order (1, 2, 3 ...) is the number badge. A complex that is both a favorite and a
// comparison candidate keeps the favorite mark and its number; its marker uses the compared area group.
export function highlightIndex(favorites, compared) {
  const index = new Map();
  let number = 0;
  for (const item of compared || []) {
    if (!validItem(item) || index.has(item.complex_id)) continue;
    number += 1;
    index.set(item.complex_id, {favorite: false, number, area_group: item.area_group});
  }
  for (const item of favorites || []) {
    if (!validItem(item)) continue;
    const current = index.get(item.complex_id);
    if (current) current.favorite = true;
    else index.set(item.complex_id, {favorite: true, number: null, area_group: item.area_group});
  }
  return index;
}

// One marker per highlighted complex whose area-group row is loaded, with a position inside Seoul.
export function highlightPins(rows, favorites, compared) {
  const index = highlightIndex(favorites, compared);
  if (!index.size) return [];
  const pins = [];
  const used = new Set();
  for (const row of rows || []) {
    if (!row || typeof row.complex_id !== "string") continue;
    const mark = index.get(row.complex_id);
    if (!mark || used.has(row.complex_id)) continue;
    if (String(row.area_group) !== String(mark.area_group)) continue;
    if (!hasValidCoordinates(row)) continue;
    used.add(row.complex_id);
    pins.push({
      ...row,
      latitude: Number(row.latitude),
      longitude: Number(row.longitude),
      group: row,
      marker: row,
      groups: [row],
      highlight: {favorite: mark.favorite, number: mark.number}
    });
  }
  return pins;
}
