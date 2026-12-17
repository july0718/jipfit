const kinds = [
  ["mart", "대형마트·백화점"],
  ["hospital", "종합병원"],
  ["park", "공원"]
];

export function nearbyRows(info) {
  if (!info) return [];
  const rows = kinds.map(([key, label]) => {
    const place = info[key];
    return ["가까운 " + label, place ? place.name + " · " + place.distance_m.toLocaleString("ko-KR") + " m" : "정보 없음"];
  });
  const count = info.academy_count_1km;
  rows.push(["1km 안 학원", count == null ? "정보 없음" : count.toLocaleString("ko-KR") + "곳"]);
  return rows;
}

const located = place => Number.isFinite(place?.latitude) && Number.isFinite(place?.longitude);

export function facilityPlaces(facilities, explanation) {
  const places = [facilities?.station, ...(facilities?.schools || [])].filter(Boolean);
  for (const [key, label] of kinds) {
    const place = explanation?.nearby?.[key];
    if (located(place)) places.push([place.name, label, place.distance_m, place.latitude, place.longitude]);
  }
  // Planned lines can share one station and marker position (e.g. GTX-A and GTX-C).
  const stations = new Map();
  for (const station of explanation?.future_info?.stations ?? []) {
    if (!located(station)) continue;
    const { line, name, distance_m, latitude, longitude } = station;
    const key = [name, latitude, longitude].join("|");
    if (!stations.has(key)) stations.set(key, [name + "역", "개통 예정", distance_m, latitude, longitude]);
    stations.get(key)[1] += " " + line;
  }
  return [...places, ...stations.values()];
}
