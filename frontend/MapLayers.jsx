import React from "react";
import { hint } from "./HoverHint";

// 지도 우측 수직 플로팅 도구: 배지·전세·주변 시설 토글과 현재 지도 범위의 단지 수.
export default function MapLayers({ count, zoomedOut, loading, showBadges, setShowBadges, jeonseEnabled, setJeonseEnabled,
  facilitiesAvailable, showFacilities, setShowFacilities }) {
  const toggle = (label, checked, onChange, extra = {}) => <label className="layer-toggle" data-on={checked}>
    <input type="checkbox" checked={checked} disabled={extra.disabled} onChange={e => onChange(e.target.checked)}/>
    <span {...hint(extra.hint)}>{label}</span>
  </label>;
  return <div className="map-layers" role="group" aria-label="지도 표시">
    <p className="layer-count" role="status">{zoomedOut ? "확대하면 단지 표시" : loading ? "단지 불러오는 중…" : "단지 " + count.toLocaleString("ko-KR") + "개"}</p>
    {toggle("매매가 예측 표시", Boolean(showBadges), setShowBadges)}
    {toggle("전세 거래 예측 표시", jeonseEnabled, setJeonseEnabled)}
    {toggle("주변 시설(역·학교·편의)", Boolean(showFacilities) && facilitiesAvailable, setShowFacilities, {
      disabled: !facilitiesAvailable, hint: facilitiesAvailable ? undefined : "단지를 선택하면 가까운 역·학교·마트·병원·공원을 지도에 표시할 수 있어요."})}
  </div>;
}

// F-5: 전체 지도 | ○○동. The dong is chosen by app.jsx; this only draws the two-cell switch.
export function DongSwitch({ dong, locked, onAll, onDong }) {
  if (!dong) return null;
  return <div className="dong-switch" role="group" aria-label="지도에 표시할 범위">
    <button type="button" aria-pressed={!locked} onClick={onAll}>전체 지도</button>
    <button type="button" aria-pressed={Boolean(locked)} onClick={onDong}>{dong}</button>
  </div>;
}
