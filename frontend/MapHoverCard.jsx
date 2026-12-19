import React, { useLayoutEffect, useRef } from "react";
import { ONE_YEAR_FORECAST_CAUTION, TRADE_LABEL, changeTone, dongOf, forecastLabel, formatChange, formatEok,
  isOneYearHorizon, markerGroup, markerPyeongLabel, pickReturn } from "./display.mjs";
import { facilityMarker } from "./nearbyPlaces.mjs";

const GAP = 8;
const metres = value => Math.round(value).toLocaleString("ko-KR") + "m";

// What the card of a home pin says. `complex` is the list row of the same home: it holds the year and the station.
export function homeCard(pin, complex, {showBadges, horizon} = {}) {
  const group = pin.highlight ? pin.group : markerGroup(pin.groups);
  const facilities = complex?.facilities;
  const predicted = showBadges ? pickReturn(group?.returns, horizon) : null;
  const station = facilities?.station;
  return {
    name: pin.name,
    place: [dongOf(pin.complex_id), complex?.built > 0 && complex.built + "년",
      facilities?.households > 0 && facilities.households.toLocaleString("ko-KR") + "세대"].filter(Boolean).join(" · "),
    price: formatEok(group?.marker_price_manwon),
    basis: [markerPyeongLabel(group), group?.last_contract_date].filter(Boolean).join(" · "),
    station: station && Number.isFinite(station[2])
      ? [station[0].endsWith("역") ? station[0] : station[0] + "역", metres(station[2])] : null,
    forecast: predicted && {label: forecastLabel(predicted.months), value: formatChange(predicted.value),
      tone: changeTone(predicted.value) || "flat",
      caution: isOneYearHorizon(predicted.months) ? ONE_YEAR_FORECAST_CAUTION : null},
    jeonse: pin.jeonse && {grade: pin.jeonse.grade, area: pin.jeonse.exclusive_m2 + "㎡",
      caution: pin.jeonse.zero_active_notice ? pin.jeonse.zero_active_message : null}
  };
}

function HomeCard({ card }) {
  return <>
    <b className="hover-name">{card.name}</b>
    <span className="hover-sub">{card.place}</span>
    <p className="hover-price"><small>{TRADE_LABEL}</small><strong>{card.price}</strong><span>{card.basis}</span></p>
    {(card.station || card.forecast || card.jeonse) && <dl>
      {card.forecast && <div><dt>{card.forecast.label}</dt>
        <dd className={"tone-" + card.forecast.tone}>{card.forecast.value}</dd></div>}
      {card.jeonse && <div><dt>전세 거래 예측 · {card.jeonse.area}</dt><dd>{card.jeonse.grade}</dd></div>}
      {card.station && <div><dt>{card.station[0]}</dt><dd>{card.station[1]}</dd></div>}
    </dl>}
    {card.forecast?.caution && <p className="hover-caution">{card.forecast.caution}</p>}
    {card.jeonse?.caution && <p className="hover-caution">{card.jeonse.caution}</p>}
  </>;
}

function FacilityCard({ item, from }) {
  const marker = facilityMarker(item);
  return <div className="hover-facility">
    <img src={marker.src} alt=""/>
    <div><b className="hover-name">{marker.label}</b><span className="hover-sub">{marker.kind}</span>
      {marker.distance && <span className="hover-distance">{from ? from + "에서 " : ""}직선거리 <strong>{marker.distance}</strong></span>}</div>
  </div>;
}

// Where the card goes: above the marker and centred on it, below when there is no room, never outside the map.
export function cardPosition(anchor, [cardWidth, cardHeight], [width, height]) {
  const left = Math.max(GAP, Math.min(width - cardWidth - GAP, (anchor.left + anchor.right) / 2 - cardWidth / 2));
  const above = anchor.top - GAP - cardHeight;
  const top = above >= GAP ? above : Math.min(anchor.bottom + GAP, height - cardHeight - GAP);
  return {left: Math.round(left), top: Math.round(Math.max(GAP, top))};
}

// The card next to the marker under the mouse. It never takes the mouse itself, so the pins behind it stay pressable.
export default function MapHoverCard({ anchor, size, text, home, facility, from }) {
  const card = useRef(null);
  useLayoutEffect(() => {
    const {left, top} = cardPosition(anchor, [card.current.offsetWidth, card.current.offsetHeight], size);
    card.current.style.left = left + "px";
    card.current.style.top = top + "px";
  });
  return <div ref={card} className={"map-hover-card" + (text ? " plain" : "")} role="tooltip">
    {text || (home ? <HomeCard card={home}/> : <FacilityCard item={facility} from={from}/>)}
  </div>;
}
