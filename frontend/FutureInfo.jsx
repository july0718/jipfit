import React from "react";
import { futureInfoRows } from "./futureInfo.mjs";

// The school reference card's pattern: a closed <details> in the explanation's context layer, hidden when empty.
export function FutureInfo({ info }) {
  const rows = futureInfoRows(info);
  if (!rows) return null;
  return <details className="forecast-explanation forecast-reasons school-reference future-info">
    <summary>확정된 미래 정보(참고)</summary>
    <p>{rows.note}</p>
    {rows.stations.length > 0 && <>
      <strong>{rows.radius} 안 개통 예정 역</strong>
      <dl>{rows.stations.map(({ key, title, distance, detail }) =>
        <div key={key}><dt>{title} · {distance}</dt><dd>{detail}</dd></div>)}</dl>
    </>}
    {rows.projects.length > 0 && <>
      <strong>{rows.radius} 안 승인된 재건축·재개발 사업</strong>
      <dl>{rows.projects.map(({ key, title, distance, detail }) =>
        <div key={key}><dt>{title} · {distance}</dt><dd>{detail}</dd></div>)}</dl>
    </>}
    <p>단지에서 직선거리입니다. 기준일 {rows.asOf}</p>
    {rows.sources.map(source => <small key={source}>{source}</small>)}
  </details>;
}
