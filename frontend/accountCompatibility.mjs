// Older operating servers support two-home comparisons; newer servers also expose named sets.
export const supportsComparisonLists = profile => Array.isArray(profile?.comparison_lists);

export function comparisonRequest(items, months, name, profile) {
  if (items.length < 2 || items.length > 4) return null;
  if (supportsComparisonLists(profile)) return {path: "/comparison-list", body: {name, months,
    items: items.map(({complex_id, area_group}) => ({complex_id, area_group}))}};
  if (items.length !== 2) return null;
  return {path: "/comparison", body: {left_id: items[0].complex_id, left_area: items[0].area_group,
    right_id: items[1].complex_id, right_area: items[1].area_group, months, note: name}};
}
