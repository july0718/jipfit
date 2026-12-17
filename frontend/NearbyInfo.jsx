import React from "react";
import { nearbyRows } from "./nearbyPlaces.mjs";

export function NearbyInfo({ info }) {
  if (!info) return null;
  return <section aria-label="주변 생활시설">
    <strong>주변 생활시설</strong>
    <dl className="facility-details">
      {nearbyRows(info).map(([label, value]) => <React.Fragment key={label}>
        <dt>{label}</dt><dd>{value}</dd>
      </React.Fragment>)}
    </dl>
    <small>{info.note} · 직선거리 기준<br/>출처 {info.source} · 기준일 {info.as_of}</small>
  </section>;
}
