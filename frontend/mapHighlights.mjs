// Pure marker classification for the map: favorite area groups and the comparison tray.
// No DOM, no requests. A highlight is one pin per complex, drawn from that area group's latest trade.
import { hasValidCoordinates } from "./mapData.js";
import { formatChange, formatEok, forecastLabel, markerPyeongLabel, TRADE_LABEL } from "./display.mjs";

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

// ---- Map pin labels and stacking, shared by the Naver markers and the coordinate map ----

// One layer name and one z-index table for every pin, so both maps overlap pins in the same order:
// hovered > selected > favorite/compare highlight > ordinary.
export const PIN_Z_INDEX = Object.freeze({ordinary: 1, highlight: 110, selected: 120, hovered: 121});

// The layer of a pin. A cluster is hovered when one of its member complexes is hovered (`ids`),
// and a favorite/compare pin that is also selected (or hovered) takes the stronger layer.
export function pinLayer(pin, selectedId = null, hoveredId = null) {
  if (!pin) return "ordinary";
  if (hoveredId != null && (pin.complex_id === hoveredId || pin.ids?.includes(hoveredId))) return "hovered";
  if (selectedId != null && pin.complex_id === selectedId) return "selected";
  if (pin.highlight) return "highlight";
  return "ordinary";
}

export function pinZIndex(pin, selectedId = null, hoveredId = null) {
  return PIN_Z_INDEX[pinLayer(pin, selectedId, hoveredId)];
}

// A-1: the small line of a price pin names the basis of its price, e.g. "실거래 · 33평".
export const pinPyeongLine = group => "실거래 · " + markerPyeongLabel(group);

// Readable forecast phrase for the pin's accessible name, e.g. "6개월 예측 +1.23%".
// The visible badge keeps its shorter wording (horizonLabel + arrow + formatChange).
// The caller passes the months of the return it displays (pickReturn's months), never the requested horizon.
export function pinForecastLabel(months, change) {
  return forecastLabel(Number(months)) + " " + formatChange(change);
}

// A-2: the accessible name of one price pin, e.g.
// "파크리오, 최근 실거래 27.5억, 33평, 관심 단지, 비교 1". Only the states that apply are added.
export function pinAriaLabel({name, group, forecast, selected, favorite, number} = {}) {
  const parts = [name, TRADE_LABEL + " " + formatEok(group?.marker_price_manwon), markerPyeongLabel(group)];
  if (forecast) parts.push(forecast);
  if (selected) parts.push("선택됨");
  if (favorite) parts.push("관심 단지");
  if (number != null) parts.push("비교 " + number);
  return parts.join(", ");
}
