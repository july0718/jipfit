import { futureInfoRows } from "./futureInfo.mjs";
import { SCHOOL_LEVELS, schoolAt } from "./housingAnalysis.mjs";
import { verifiedDistance } from "./longTerm.mjs";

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

// Each place is [name, kind, metres, latitude, longitude, type]; the type picks its marker shape.
export function facilityPlaces(facilities, explanation) {
  const places = [];
  if (facilities?.station) places.push([...facilities.station.slice(0, 5), "station"]);
  for (const school of facilities?.schools || []) if (school) places.push([...school.slice(0, 5), "school"]);
  for (const [key, label] of kinds) {
    const place = explanation?.nearby?.[key];
    if (located(place)) places.push([place.name, label, place.distance_m, place.latitude, place.longitude, key]);
  }
  // Planned lines can share one station and marker position (e.g. GTX-A and GTX-C).
  const stations = new Map();
  for (const station of explanation?.future_info?.stations ?? []) {
    if (!located(station)) continue;
    const { line, name, distance_m, latitude, longitude } = station;
    const key = [name, latitude, longitude].join("|");
    if (!stations.has(key)) stations.set(key, [name + "역", "개통 예정", distance_m, latitude, longitude, "planned"]);
    stations.get(key)[1] += " " + line;
  }
  return [...places, ...stations.values()];
}

// Stations are blue circles, schools violet hexagons and living facilities grey squares, so the kind is clear from
// the shape and not only from the colour. None of them looks like a home pin (green, orange or red house).
const CIRCLE = '<circle cx="14" cy="14" r="12.5" ', HEXAGON = '<path d="M14 1L25.5 7.5V20.5L14 27L2.5 20.5V7.5Z" ',
  SQUARE = '<rect x="2" y="2" width="24" height="24" rx="6" ';
const solid = color => `fill="${color}" stroke="#fff" stroke-width="1.5"/>`;
const TRAIN = color => `<g fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">` +
  '<rect x="9" y="7" width="10" height="11" rx="2.5"/><path d="M9 13H19M11 21L12.5 18M17 21L15.5 18"/></g>';
const MARKERS = {
  station: CIRCLE + solid("#2563EB") + TRAIN("#fff"),
  planned: CIRCLE + 'fill="#fff" stroke="#2563EB" stroke-width="1.8" stroke-dasharray="3.5 2.5"/>' + TRAIN("#2563EB"),
  school: HEXAGON + solid("#7C3AED") + '<path d="M14 8.5L22 12L14 15.5L6 12Z" fill="#fff"/>' +
    '<path d="M9.5 14V17.5C11.5 19.8 16.5 19.8 18.5 17.5V14M21 12.6V17" fill="none" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>',
  mart: SQUARE + solid("#475569") + '<g fill="none" stroke="#fff" stroke-width="1.8" stroke-linejoin="round">' +
    '<path d="M8 11H20L19 20.5H9Z"/><path d="M11 13V10A3 3 0 0 1 17 10V13" stroke-linecap="round"/></g>',
  hospital: SQUARE + solid("#475569") + '<path d="M14 8V20M8 14H20" stroke="#fff" stroke-width="3.6" stroke-linecap="round"/>',
  park: SQUARE + solid("#475569") + '<path d="M14 6L19.5 13H17L20.5 18H7.5L11 13H8.5Z" fill="#fff"/>' +
    '<path d="M14 18V22" stroke="#fff" stroke-width="2" stroke-linecap="round"/>'
};

export function facilityMarker([name, kind, metresAway, , , type]) {
  const label = type === "station" && !name.endsWith("역") ? name + "역" : name;
  const distance = Number.isFinite(metresAway) ? Math.round(metresAway).toLocaleString("ko-KR") + "m" : "";
  return {type, label, distance, title: [label, kind, distance].filter(Boolean).join(" · "),
    src: "data:image/svg+xml," + encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">${MARKERS[type]}</svg>`)};
}

// B-5: 입지·학군 탭 맨 위의 시설 영역. 칩은 이 순서를 따르고, 자료가 있는 것만 화면에 나온다.
export const FACILITY_CATEGORIES = [
  { key: "subway", label: "지하철" },
  { key: "school", label: "학교" },
  { key: "living", label: "편의·의료" },
  { key: "planned", label: "개통 예정" }
];

export const FACILITY_BASIS = "종류별 가장 가까운 곳 · 직선거리 기준";
export const FACILITY_REFERENCE_NOTE = "예측에 쓰지 않은 참고 정보";
export const SCHOOL_ASSIGNMENT_NOTE = "배정 학교는 별도로 확인하세요.";

const livingKinds = [["mart", "대형마트·백화점"], ["hospital", "종합병원"], ["park", "공원"]];

// The same Seoul calendar day the detail panel uses as its reference date.
export function seoulDate(now = new Date()) {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(now);
}

const metres = value => value.toLocaleString("ko-KR") + "m";

function measuredRow(key, name, distanceMetres, kind) {
  const distance = metres(distanceMetres);
  return { key, name, kind, distance, meta: distance + " · " + kind };
}

// The living facilities API gives only the nearest place of each kind. Rows without a usable distance
// are left out instead of being shown as "정보 없음".
export function nearbyFacilityRows(info) {
  if (!info || typeof info !== "object") return [];
  const rows = [];
  for (const [key, label] of livingKinds) {
    const place = info[key];
    if (!place || typeof place.name !== "string" || !place.name.trim() || !Number.isFinite(place.distance_m)) continue;
    rows.push(measuredRow(key, place.name, place.distance_m, label));
  }
  return rows;
}

// 1km is used only for the academy count; every other place is the nearest one of its kind.
export function academyCountLabel(info) {
  const count = info?.academy_count_1km;
  if (count == null || typeof count === "boolean") return null;
  const number = Number(count);
  return Number.isFinite(number) ? "1km 안 학원 " + number.toLocaleString("ko-KR") + "곳" : null;
}

export function facilitySourceText({ sources = [], asOf = "" } = {}) {
  const labels = Array.isArray(sources) ? sources.filter(label => typeof label === "string" && label.trim()) : [];
  const parts = [];
  if (labels.length) parts.push("출처 " + labels.join(" / "));
  if (typeof asOf === "string" && asOf.trim()) parts.push("기준일 " + asOf);
  return parts.join(" · ");
}

const categoryLabel = key => FACILITY_CATEGORIES.find(category => category.key === key).label;

// Categories in chip order, each with the rows to show. A category exists only when it has data.
// facilities.station / schools are shown only when facility_sources confirms them on or before cutoff,
// exactly as the previous holding-conditions distances did.
export function facilityCategories({ facilities, sources, nearby, futureInfo, cutoff } = {}) {
  const day = cutoff || seoulDate();
  const categories = [];

  const station = verifiedDistance(facilities?.station, sources, "station", day);
  if (station) {
    const line = typeof facilities.station[1] === "string" ? facilities.station[1].trim() : "";
    const name = station.name.endsWith("역") ? station.name : station.name + "역";
    categories.push({
      key: "subway", label: categoryLabel("subway"),
      rows: [measuredRow("station", name, station.meters, line || "지하철")],
      sources: [station.source], asOf: ""
    });
  }

  const schoolRows = [];
  const schoolSources = new Set();
  for (const level of SCHOOL_LEVELS) {
    const school = verifiedDistance(schoolAt(facilities, level), sources, "school", day);
    if (!school) continue;
    schoolRows.push(measuredRow("school:" + level, school.name, school.meters, level));
    schoolSources.add(school.source);
  }
  if (schoolRows.length) {
    categories.push({
      key: "school", label: categoryLabel("school"), rows: schoolRows,
      sources: [...schoolSources], asOf: ""
    });
  }

  if (nearby && typeof nearby === "object") {
    const rows = nearbyFacilityRows(nearby);
    const academy = academyCountLabel(nearby);
    if (rows.length || academy) {
      categories.push({
        key: "living", label: categoryLabel("living"), rows, ...(academy && { academy }),
        sources: typeof nearby.source === "string" && nearby.source.trim() ? [nearby.source] : [],
        asOf: typeof nearby.as_of === "string" ? nearby.as_of : ""
      });
    }
  }

  // Only planned stations become rows here; approved reconstruction projects stay in the forecast drawer.
  const planned = futureInfoRows(futureInfo);
  if (planned?.stations.length) {
    const rows = planned.stations.map((station, index) => ({
      key: "planned:" + index + ":" + station.key, name: station.title, kind: "개통 예정",
      distance: station.distance, meta: station.distance + " · 개통 예정", detail: station.detail
    }));
    const stationSource = futureInfo?.sources?.stations;
    categories.push({
      key: "planned", label: categoryLabel("planned"), rows, note: planned.note,
      sources: typeof stationSource === "string" && stationSource.trim() ? [stationSource] : [],
      asOf: typeof futureInfo?.as_of?.stations === "string" ? futureInfo.as_of.stations : ""
    });
  }

  return categories;
}

// The selected chip stays active while it exists; otherwise the first available chip is on.
export function activeFacilityCategory(categories, selected) {
  if (!Array.isArray(categories) || !categories.length) return null;
  return categories.find(category => category.key === selected) || categories[0];
}
