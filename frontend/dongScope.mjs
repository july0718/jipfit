import { dongOf } from "./display.mjs";
import { districtOf } from "./staticData";

// F-5: the dong switch. The name comes from the complex nearest to the map center among the complexes
// BEFORE any condition filter, so it does not change when a price or area chip is turned on.
// Longitude is scaled by cos(latitude): a degree of longitude is shorter than a degree of latitude in Seoul.
export function nearestDong(complexes, center) {
  if (!Array.isArray(center) || !Number.isFinite(Number(center[0])) || !Number.isFinite(Number(center[1]))) return null;
  const lat = Number(center[0]), lng = Number(center[1]);
  const scale = Math.cos(lat * Math.PI / 180);
  let best = null, bestDistance = Infinity;
  for (const complex of complexes || []) {
    const dong = dongOf(complex?.complex_id);
    const north = Number(complex?.latitude), east = Number(complex?.longitude);
    if (!dong || complex?.latitude == null || complex?.longitude == null || !Number.isFinite(north) || !Number.isFinite(east)) continue;
    const dy = north - lat, dx = (east - lng) * scale;
    const distance = dx * dx + dy * dy;
    if (distance < bestDistance) { best = complex; bestDistance = distance; }
  }
  return best ? {district: districtOf(best.complex_id), dong: dongOf(best.complex_id)} : null;
}

// A locked dong is the pair: another district can have a dong with the same name.
export const inDong = (complexId, lock) => !lock ||
  (districtOf(complexId || "") === lock.district && dongOf(complexId) === lock.dong);
