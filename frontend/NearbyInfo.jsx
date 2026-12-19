import React, { useId, useState } from "react";
import {
  FACILITY_BASIS,
  FACILITY_REFERENCE_NOTE,
  SCHOOL_ASSIGNMENT_NOTE,
  academyCountLabel,
  activeFacilityCategory,
  facilityCategories,
  facilitySourceText,
  nearbyFacilityRows,
  seoulDate
} from "./nearbyPlaces.mjs";

function FacilityRows({ rows }) {
  if (!rows?.length) return null;
  return <ul className="facility-rows">
    {rows.map(row => <li key={row.key} className="facility-row">
      <span className="facility-name">{row.name}</span>
      <span className="facility-meta">{row.meta}</span>
      {row.detail && <small className="facility-detail">{row.detail}</small>}
    </li>)}
  </ul>;
}

function FacilitySource({ sources, asOf }) {
  const text = facilitySourceText({ sources, asOf });
  return text ? <small className="facility-source">{text}</small> : null;
}

// Same {info} contract as before: the forecast explanation's nearby object. Rows now read
// 시설명 / 거리 · 종류, and only places the API actually returned are listed.
export function NearbyInfo({ info }) {
  if (!info) return null;
  const rows = nearbyFacilityRows(info);
  const academy = academyCountLabel(info);
  if (!rows.length && !academy) return null;
  return <section aria-label="주변 생활시설" className="nearby-info">
    <FacilityRows rows={rows}/>
    {academy && <p className="facility-academy">{academy}</p>}
    <p className="facility-basis">{FACILITY_BASIS}</p>
    <p className="facility-reference">{info.note || FACILITY_REFERENCE_NOTE}</p>
    <FacilitySource sources={info.source ? [info.source] : []} asOf={info.as_of || ""}/>
  </section>;
}

// B-5: the expanded facility area for the top of the 입지·학군 tab.
// props: complex (facilities, facility_sources), nearby (explanation.nearby),
// futureInfo (explanation.future_info), optional cutoff "YYYY-MM-DD" (defaults to today in Seoul).
// Only categories with data get a chip, and the first available chip is selected.
export function FacilityDirectory({ complex, nearby, futureInfo, cutoff }) {
  const id = useId();
  const [selected, setSelected] = useState(null);
  const categories = facilityCategories({
    facilities: complex?.facilities,
    sources: complex?.facility_sources,
    nearby, futureInfo, cutoff: cutoff || seoulDate()
  });
  const active = activeFacilityCategory(categories, selected);
  if (!active) return null;

  function navigate(event) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const index = categories.findIndex(category => category.key === active.key);
    const last = categories.length - 1;
    const next = event.key === "Home" ? 0 : event.key === "End" ? last
      : (index + (event.key === "ArrowLeft" ? last : 1)) % (last + 1);
    setSelected(categories[next].key);
    event.currentTarget.children[next]?.focus();
  }

  return <section className="facility-directory" aria-label="입지 · 주변 시설">
    <div className="facility-chips" role="tablist" aria-label="시설 종류" onKeyDown={navigate}>
      {categories.map(category => <button type="button" key={category.key} role="tab"
        id={id + "facility-tab-" + category.key} aria-controls={id + "facility-panel-" + category.key}
        aria-selected={category.key === active.key} tabIndex={category.key === active.key ? 0 : -1}
        onClick={() => setSelected(category.key)}>{category.label}</button>)}
    </div>
    <div className="facility-panel" role="tabpanel" id={id + "facility-panel-" + active.key}
      aria-labelledby={id + "facility-tab-" + active.key}>
      <FacilityRows rows={active.rows}/>
      {active.academy && <p className="facility-academy">{active.academy}</p>}
      {active.note && <p className="facility-note">{active.note}</p>}
      <p className="facility-basis">{FACILITY_BASIS}</p>
      <FacilitySource sources={active.sources} asOf={active.asOf}/>
    </div>
    <p className="facility-reference">{nearby?.note || FACILITY_REFERENCE_NOTE}</p>
    <p className="facility-school-note">{SCHOOL_ASSIGNMENT_NOTE}</p>
  </section>;
}
