import React, { useEffect, useRef } from "react";

// F-1: the left menu. Four fixed entries; the ☰ button in the top bar folds it (72px) or unfolds it (168px).
// Below 960px the same entries come out of a drawer. `overlay` means the unfolded menu sits over the panel
// (960~1279px and the drawer), so it also closes on an outside click, Esc, or a picked entry.
export const RAIL_ITEMS = [
  {key: "home", label: "홈"},
  {key: "filters", label: "조건으로 찾기"},
  {key: "renewal", label: "전세 만기 진단"},
  {key: "performance", label: "예측 성능"}
];

// The entry that matches the screen now. A detail view keeps 홈 lit; the performance window beats the rest.
export function railCurrent({mode, performanceOpen, view} = {}) {
  if (performanceOpen) return "performance";
  if (mode === "renewal") return "renewal";
  if (view === "filter") return "filters";
  return "home";
}

const ICONS = {
  home: <><path d="M3.5 11 12 4l8.5 7"/><path d="M6 10v9.5h4.5V14h3v5.5H18V10"/></>,
  filters: <><path d="M4 6h16M7 12h10M10 18h4"/></>,
  renewal: <><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16M9 15l2 2 4-4"/></>,
  performance: <><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></>
};

export default function SideRail({ expanded, overlay, current, onSelect, onClose }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!expanded || !overlay) return;
    const outside = event => {
      if (ref.current?.contains(event.target) || event.target.closest?.(".menu-button")) return;
      onClose();
    };
    const escape = event => { if (event.key === "Escape") onClose(); };
    // Capture phase: the Naver map stops mouse events from reaching the document in the bubbling phase.
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", escape);
    };
  }, [expanded, overlay, onClose]);
  return <>
    {expanded && overlay && <div className="rail-backdrop" aria-hidden="true"/>}
    <nav ref={ref} id="side-rail" className={"side-rail" + (expanded ? " expanded" : "")} aria-label="주 메뉴">
      <ul className="side-rail-list">
        {RAIL_ITEMS.map(item => <li key={item.key}>
          <button type="button" className="rail-item" data-key={item.key}
            aria-current={current === item.key ? "page" : undefined}
            onClick={() => onSelect(item.key)}>
            <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">{ICONS[item.key]}</svg>
            <span className="rail-label">{item.label}</span>
          </button>
        </li>)}
      </ul>
    </nav>
  </>;
}
