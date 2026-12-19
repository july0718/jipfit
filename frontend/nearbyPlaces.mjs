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
