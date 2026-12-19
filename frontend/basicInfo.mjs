export const EMPTY_UNITS = {rows: [], total: 0};

const positive = value => Number.isFinite(Number(value)) && Number(value) > 0;
const widen = (range, value) => range ? [Math.min(range[0], value), Math.max(range[1], value)] : [value, value];

// One row per supply pyeong, smallest first. A type without a supply area is named by its exclusive area.
export function unitRows(unitTypes) {
  const rows = new Map();
  let total = 0;
  for (const type of unitTypes || []) {
    if (!positive(type?.exclusive_area)) continue;
    const exclusive = Number(type.exclusive_area), supplied = positive(type.supply_area) && positive(type.pyeong);
    const key = supplied ? type.pyeong + "p" : exclusive.toFixed(1) + "m";
    if (!rows.has(key)) rows.set(key, {key, label: supplied ? type.pyeong + "평" : "전용 " + exclusive.toFixed(1) + "㎡",
      units: 0, exclusive: null, supply: null, groups: new Set()});
    const row = rows.get(key), units = positive(type.units) ? Number(type.units) : 0;
    row.units += units;
    total += units;
    row.exclusive = widen(row.exclusive, exclusive);
    if (supplied) row.supply = widen(row.supply, Number(type.supply_area));
    row.groups.add(type.area_group);
  }
  return {rows: [...rows.values()].sort((a, b) => a.exclusive[0] - b.exclusive[0]), total};
}
