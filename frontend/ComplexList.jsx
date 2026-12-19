import React from "react";
import {
  ONE_YEAR_FORECAST_CAUTION, MEDIUM_CONFIDENCE_BADGE, changeClass, dongOf, formatChange, formatEok,
  horizonLabel, isMediumConfidence, isOneYearHorizon, markerPyeongLabel, pickReturn
} from "./display.mjs";

const SORTS = [["count", "거래 많은 순"], ["recent", "최근 거래순"], ["return", "예상 변화율순"]];

// `items` are complexes on the map that pass the conditions, each with the area group its marker shows.
export function sortComplexes(items, sort, horizon) {
  return [...items].sort((a, b) => {
    if (sort === "recent") {
      const order = (b.marker.last_contract_date || "").localeCompare(a.marker.last_contract_date || "");
      if (order) return order;
    }
    if (sort === "return") {
      const left = a.marker.returns?.[horizon] ?? -Infinity;
      const right = b.marker.returns?.[horizon] ?? -Infinity;
      if (left !== right) return right > left ? 1 : -1;
    }
    return (b.trade_count || 0) - (a.trade_count || 0) || a.complex_id.localeCompare(b.complex_id, "ko");
  });
}

function ComplexList({ items, shown, onMore, zoomedOut, loading, error, retry, sort, setSort, horizon, horizons,
  setHorizon, showBadges, setShowBadges, selectedId, onSelect, onHover,
  compared, onToggleCompare, favoriteOf, onToggleFavorite }) {
  return <section className="complex-list" aria-label="단지 목록">
    <div className="list-head">
      <div className="list-head-row">
        <h2>{zoomedOut ? "단지 목록" : "지도 범위 " + items.length.toLocaleString("ko-KR") + "개 단지"}</h2>
        {!zoomedOut && loading && items.length > 0 &&
          <span className="list-progress" role="status">불러오는 중…</span>}
      </div>
      <div className="list-controls">
        <div className="list-controls-row">
          <label>정렬<select value={sort} onChange={e => setSort(e.target.value)}>
            {SORTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          {(sort === "return" || showBadges) && horizons.length > 0 &&
            <label>기간<select value={horizon} onChange={e => setHorizon(Number(e.target.value))}>
              {horizons.map(m => <option key={m} value={m}>{horizonLabel(m)}</option>)}</select></label>}
        </div>
        <label className="badge-toggle"><input type="checkbox" checked={Boolean(showBadges)}
          onChange={e => setShowBadges(e.target.checked)}/> 변화율 표시</label>
      </div>
      {!zoomedOut && isOneYearHorizon(horizon) && (sort === "return" || showBadges) &&
        items.some(c => c.marker.returns?.[horizon] != null) &&
        <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    </div>
    {error && <p className="list-note" role="alert">{error} <button type="button" onClick={retry}>다시 불러오기</button></p>}
    {zoomedOut ? <p className="list-note">확대하면 단지 목록이 보입니다.</p> : <>
      {loading && !items.length && !error && <p className="list-note" role="status">단지를 불러오는 중입니다.</p>}
      {!loading && !error && !items.length &&
        <p className="list-note">지도 범위에 조건에 맞는 단지가 없습니다. 지도를 옮기거나 조건을 바꿔 보세요.</p>}
      <ul>{items.slice(0, shown).map(c => {
        const predicted = sort === "return" ? pickReturn(c.marker.returns, horizon) : null;
        return <li key={c.complex_id}>
        <button type="button" className="home" aria-pressed={selectedId === c.complex_id}
          onClick={() => onSelect(c)} onMouseEnter={() => onHover(c.complex_id)} onMouseLeave={() => onHover(null)}
          onFocus={() => onHover(c.complex_id)} onBlur={() => onHover(null)}>
          <b>{c.name}</b>
          <span className="home-place">{dongOf(c.complex_id)} · {c.built > 0 ? c.built + "년" : "준공연도 미상"}</span>
          <span className="home-price"><strong>{formatEok(c.marker.marker_price_manwon)}</strong> · {markerPyeongLabel(c.marker)}
            {c.marker.last_contract_date && " · " + c.marker.last_contract_date}</span>
          <span className="home-meta">거래 {(c.trade_count ?? 0).toLocaleString("ko-KR")}건
            {sort === "return" && <> · {predicted == null ? "예측 없음"
              : horizonLabel(predicted.months) + " " + formatChange(predicted.value)}</>}</span>
          {isMediumConfidence(c.marker) && <span className="confidence-badge">{MEDIUM_CONFIDENCE_BADGE}</span>}
        </button>
        <div className="list-home-actions">
          <button type="button" aria-pressed={favoriteOf(c.marker)} onClick={() => onToggleFavorite(c.marker)}>
            {favoriteOf(c.marker) ? "♥ 관심 단지" : "♡ 관심 저장"}</button>
          <button type="button" aria-pressed={compared.some(row => row.complex_id === c.complex_id)} onClick={() => onToggleCompare(c.marker)}>
            {compared.some(row => row.complex_id === c.complex_id) ? "✓ 비교에서 빼기" : "＋ 비교에 담기"}</button>
        </div>
      </li>;
      })}</ul>
      {items.length > shown && <button type="button" className="list-more" onClick={onMore}>
        더 보기 ({shown}/{items.length})</button>}
    </>}
  </section>;
}

const count = value => Number(value || 0).toLocaleString("ko-KR");

// Market summary of one district from /api/districts; hidden without a summary (older API, static fallback).
export function DistrictSummary({ district }) {
  const summary = district?.summary;
  if (!summary) return null;
  const { apt_index_change_3m: apt3, apt_index_change_12m: apt12, jeonse_index_change_12m: jeonse } = summary;
  return <section className="district-summary" aria-label={district.name + " 시장 요약"}>
    <h3>{district.name} 시장 요약</h3>
    {(apt3 != null || apt12 != null) && <div className="latest-trade-line">
      <span>아파트 매매지수</span>
      <strong>{apt3 != null && <>3개월 <b className={changeClass(apt3)}>{formatChange(apt3)}</b></>}
        {apt3 != null && apt12 != null && " · "}
        {apt12 != null && <>12개월 <b className={changeClass(apt12)}>{formatChange(apt12)}</b></>}</strong>
    </div>}
    {jeonse != null && <div className="latest-trade-line">
      <span>아파트 전세지수</span>
      <strong>12개월 <b className={changeClass(jeonse)}>{formatChange(jeonse)}</b> <small>({summary.jeonse_month})</small></strong>
    </div>}
    <div className="latest-trade-line">
      <span>거래량</span><strong>최근 1년 {count(summary.trades_1y)}건 · 3년 {count(summary.trades_3y)}건</strong>
    </div>
    <p className="past-error-line">한국부동산원 지수{summary.index_month ? "(예측 입력 " + summary.index_month + " 기준)" : ""}와
      취소를 뺀 실거래 건수입니다.</p>
  </section>;
}

export default React.memo(ComplexList);
