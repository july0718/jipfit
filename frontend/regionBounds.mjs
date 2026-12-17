// Pure region helpers: the all-Seoul picker entry and the union of district bounds [south, west, north, east].
export const SEOUL_ALL = "서울시 전체";

// Merges every valid district box; missing or malformed boxes are ignored and the inputs are left untouched.
export function unionBounds(districts) {
  let merged = null;
  for (const district of districts || []) {
    const box = district?.bounds;
    if (!Array.isArray(box) || box.length !== 4) continue;
    const [south, west, north, east] = box.map(Number);
    if (![south, west, north, east].every(Number.isFinite) || south > north || west > east) continue;
    merged = merged
      ? [Math.min(merged[0], south), Math.min(merged[1], west), Math.max(merged[2], north), Math.max(merged[3], east)]
      : [south, west, north, east];
  }
  return merged;
}
