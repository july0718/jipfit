// "확정된 미래 정보(참고)": facts near a complex, not forecasts (2구간 기획). Null when there is nothing to show.
export const FUTURE_INFO_NOTE = "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다.";

const metres = value => value.toLocaleString("ko-KR") + "m";

export function openingLabel(month) {
  if (!month) return "개통 시기 미정";
  const [year, number] = month.split("-");
  return `${year}년 ${Number(number)}월 개통 예정`;
}

export function futureInfoRows(info) {
  if (!info) return null;
  const stations = (info.stations ?? []).map(({ line, name, status, opening, distance_m }) => ({
    key: `${line}|${name}`, title: `${line} ${name}역`, distance: metres(distance_m),
    detail: `${openingLabel(opening)} · ${status}`
  }));
  const projects = (info.projects ?? []).map(({ name, stage, households, distance_m }) => ({
    key: name, title: name, distance: metres(distance_m),
    detail: `${households.toLocaleString("ko-KR")}세대 · ${stage}`
  }));
  if (!stations.length && !projects.length) return null;
  const asOf = info.as_of ?? {};
  const sources = info.sources ?? {};
  return {
    radius: metres(info.radius_m ?? 1000), stations, projects,
    note: info.note ?? FUTURE_INFO_NOTE,
    sources: [stations.length && sources.stations, projects.length && sources.projects].filter(Boolean),
    asOf: [stations.length && asOf.stations && `역 ${asOf.stations}`,
      projects.length && asOf.projects && `정비사업 ${asOf.projects}`].filter(Boolean).join(" · ")
  };
}
