// Pure marker classification for the map: favorite area groups and the comparison tray.
// No DOM, no requests. A highlight is one pin per complex, drawn from that area group's latest trade.
import { hasValidCoordinates } from "./mapData.js";
import { formatChange, formatEok, forecastLabel, markerGroup, markerPyeongLabel, TRADE_LABEL } from "./display.mjs";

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
// Count circles always sit under every complex pin (their layer is below "ordinary").
export const PIN_Z_INDEX = Object.freeze({circle: 0, ordinary: 1, highlight: 110, selected: 120, hovered: 121});

// The layer of a pin. A cluster is hovered when one of its member complexes is hovered (`ids`),
// and a favorite/compare pin that is also selected (or hovered) takes the stronger layer.
export function pinLayer(pin, selectedId = null, hoveredId = null) {
  if (!pin) return "ordinary";
  if (pin.count) return "circle";
  if (hoveredId != null && (pin.complex_id === hoveredId || pin.ids?.includes(hoveredId))) return "hovered";
  if (selectedId != null && pin.complex_id === selectedId) return "selected";
  if (pin.highlight) return "highlight";
  return "ordinary";
}

export function pinZIndex(pin, selectedId = null, hoveredId = null) {
  return PIN_Z_INDEX[pinLayer(pin, selectedId, hoveredId)];
}

// A-1: the small line of a price pin names the basis of its price in as few letters as possible: "실 33평".
// An exclusive-area size drops its "전용" and decimals here ("전용 20.8평" -> "실 20평"); the tooltip and the
// accessible name keep the full label.
export const pinPyeongLine = group => "실 " + markerPyeongLabel(group).replace("전용 ", "").replace(/(\d+)\.\d+/g, "$1");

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

// H-1: the round compare control at the top-right corner of a price pin. Cluster and district pins have none.
// The area group is the one whose price the pin shows (markerGroup, or the highlight pin's own group).
// A complex that is already compared shows its number; pressing it takes the complex out, whatever its group.
export function pinCompareSpec(pin) {
  if (!pin || pin.district || pin.count) return null;
  const group = pin.highlight ? pin.group : markerGroup(pin.groups);
  if (!group) return null;
  const number = pin.highlight?.number ?? null;
  const compared = number != null;
  return {row: group, compared, number,
    label: compared ? pin.name + " 비교에서 빼기" : pin.name + " " + markerPyeongLabel(group) + " 비교에 담기"};
}

// H-1: a click on a Naver marker. A press on the compare control only changes the comparison; the detail opens
// (and the map moves) only for a click on the pin itself.
export function markerClick(event, pin, {onCompare, onOpen}) {
  const target = (event?.domEvent || event?.pointerEvent)?.target;
  if (target?.closest?.(".pin-compare")) {
    const spec = pinCompareSpec(pin);
    if (spec) onCompare(spec.row, spec.compared);
    return;
  }
  onOpen();
}

// ---- H: the house-shaped outline behind a price pin ----
// One soft outline (roof, walls and a small tail) drawn as a background picture, so the pin box and its
// anchor stay as they were: the roof peak stands 14px above the box and the tail is 6px below it.
export const PIN_ROOF_COLOR = "#047857";
export const PIN_SELECTED_COLOR = "#F97316";
export const PIN_ROOF_BAND = 32; // the green part reaches this far down from the peak (18px of it inside the box)
export const PIN_PEAK = 14;
export const PIN_TAIL = 6;

export const pinWidth = jeonse => jeonse ? 110 : 78;
export const pinHeight = ({badge = false, jeonse = false} = {}) => 52 + (badge ? 16 : 0) + (jeonse ? 18 : 0);

const num = value => String(Math.round(value * 100) / 100);

// The outline of a pin `width` wide with a box `height` tall; the corners keep the same radii at every size.
export function pinOutline(width, height) {
  const mid = width / 2, bottom = PIN_PEAK + height, tip = bottom + PIN_TAIL, elbow = bottom + PIN_TAIL * 0.75;
  return [
    `M${num(mid - 6.5)} 2.2Q${num(mid)} .2 ${num(mid + 6.5)} 2.2L${num(width - 6)} 14.6Q${width} 16.4 ${width} 22.5`,
    `V${num(bottom - 9)}Q${width} ${num(bottom)} ${num(width - 9)} ${num(bottom)}H${num(mid + 7)}`,
    `L${num(mid + 2)} ${num(elbow)}Q${num(mid)} ${num(tip)} ${num(mid - 2)} ${num(elbow)}L${num(mid - 7)} ${num(bottom)}`,
    `H9Q0 ${num(bottom)} 0 ${num(bottom - 9)}V22.5Q0 16.4 6 14.6Z`
  ].join("");
}

// The green roof: the outline down to PIN_ROOF_BAND, closed with a straight line.
export function pinRoof(width) {
  const mid = width / 2;
  return `M0 ${PIN_ROOF_BAND}V22.5Q0 16.4 6 14.6L${num(mid - 6.5)} 2.2Q${num(mid)} .2 ${num(mid + 6.5)} 2.2L${num(width - 6)} 14.6` +
    `Q${width} 16.4 ${width} 22.5V${PIN_ROOF_BAND}Z`;
}

// state: {selected, hovered}. Selected turns the roof and the outline orange and wins over every other state;
// hovered thickens the outline to 2px. The wall is white.
export function pinShape({jeonse = false, badge = false, selected = false, hovered = false} = {}) {
  const width = pinWidth(jeonse), height = pinHeight({badge, jeonse});
  const color = selected ? PIN_SELECTED_COLOR : PIN_ROOF_COLOR;
  const strokeWidth = hovered ? 2 : 1.2;
  const full = height + PIN_PEAK + PIN_TAIL;
  const outline = pinOutline(width, height);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${full}" viewBox="0 0 ${width} ${full}">` +
    `<path d="${outline}" fill="#fff"/><path d="${pinRoof(width)}" fill="${color}"/>` +
    `<path d="${outline}" fill="none" stroke="${color}" stroke-width="${strokeWidth}" stroke-linejoin="round"/></svg>`;
  return {width, height, full, src: "data:image/svg+xml," + encodeURIComponent(svg)};
}
