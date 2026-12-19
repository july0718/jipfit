import React from "react";
import { EMPTY_UNITS, unitRows } from "./basicInfo.mjs";

const number = value => value.toLocaleString("ko-KR");
const span = ([low, high]) => low === high ? low.toFixed(1) + "㎡" : low.toFixed(1) + "~" + high.toFixed(1) + "㎡";

// 단지 자체의 정보만 모은 탭. 값이 없는 항목은 칸을 비워 두지 않고 아래 한 줄로 알린다.
export default function BasicInfo({ complex, detail, error, areaGroup, year, today = new Date() }) {
  const {rows, total} = detail ? unitRows(detail.unit_types) : EMPTY_UNITS;
  const households = complex.facilities?.households, parking = complex.facilities?.parking;
  const age = year ? today.getFullYear() - year : null;
  const common = rows.reduce((top, row) => row.units > (top?.units || 0) ? row : top, null);
  const tiles = [
    year && ["준공", year + "년", age > 0 ? "올해로 " + age + "년" : null],
    households != null ? ["총세대수", number(households) + "세대", null]
      : total > 0 && ["확인된 세대수", number(total) + "세대", "건축물대장 주택형 합계"],
    parking != null && ["세대당 주차", parking.toFixed(2) + "대", households != null && parking > 0 ? "총 약 " + number(Math.round(parking * households)) + "대" : null],
    common && ["가장 많은 면적", common.label, number(common.units) + "세대" + (detail.supply_status === "partial" ? " · 확인분 기준" : "")]
  ].filter(Boolean);
  const missing = detail ? [households == null && !(total > 0) && "세대수", parking == null && "주차대수", !rows.length && "면적별 세대수"].filter(Boolean) : [];
  const widest = Math.max(1, ...rows.map(row => row.units));
  const address = detail?.address || complex.address;
  return <section className="basic-info" aria-label="단지 기본정보">
    {tiles.length > 0 && <dl className="basic-tiles">{tiles.map(([label, value, sub]) =>
      <div key={label}><dt>{label}</dt><dd>{value}{sub && <small>{sub}</small>}</dd></div>)}</dl>}
    {address && <p className="basic-address"><span>주소</span>{address}</p>}
    {error && <p role="alert">면적 구성을 불러오지 못했습니다 · {error}</p>}
    {!detail && !error && <p role="status">면적 구성을 불러오고 있습니다.</p>}
    {rows.length > 0 && <>
      <h3>면적별 세대수{total > 0 && <small> 확인된 {number(total)}세대</small>}</h3>
      <ul className="basic-units">{rows.map(row =>
        <li key={row.key} className={row.groups.has(areaGroup) ? "selected" : undefined}>
          <b>{row.label}</b>
          <span className="basic-bar" aria-hidden="true"><i style={{width: row.units / widest * 100 + "%"}}/></span>
          <strong>{row.units > 0 ? number(row.units) + "세대" : "미확인"}</strong>
          <small>전용 {span(row.exclusive)}{row.supply && " · 공급 " + span(row.supply)}</small>
        </li>)}</ul>
    </>}
    {missing.length > 0 && <p className="basic-note">{missing.join("·")} 자료는 아직 없습니다.</p>}
    <p className="basic-note">{rows.length > 0 && "면적·세대수: 건축물대장" + (detail.supply_status === "partial" ? "(일부 주택형 미확인)" : "") + " · "}
      준공연도: 국토교통부 실거래 자료</p>
  </section>;
}
