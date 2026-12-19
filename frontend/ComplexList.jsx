import React from "react";
import { JEONSE_GRADES } from "./jeonseMap.mjs";
import { rankOf } from "./districtRank.mjs";
import {
  ONE_YEAR_FORECAST_CAUTION, MEDIUM_CONFIDENCE_BADGE, changeClass, dongOf, formatChange, formatEok,
  horizonLabel, isMediumConfidence, isOneYearHorizon, markerPyeongLabel, pickReturn,
  TRADE_LABEL, forecastLabel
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

// A-5: shown before zooming the map in and when no complex passes the conditions.
// The callbacks are wired by app.jsx: search bar focus, filter panel, district picker and resetting conditions.
function ListEmptyPrompt({ onSearch, onOpenFilters, onOpenDistrictPicker, onResetConditions, canReset }) {
  return <div className="list-empty">
    <h3 className="list-empty-title">어떤 집이 궁금하세요?</h3>
    <div className="list-empty-actions">
      <button type="button" className="list-empty-action" onClick={onSearch}>단지 검색</button>
      <button type="button" className="list-empty-action" onClick={onOpenFilters}>조건으로 찾기</button>
      <button type="button" className="list-empty-action" onClick={onOpenDistrictPicker}>지도에서 고르기</button>
      {canReset && <button type="button" className="list-empty-action list-empty-reset"
        onClick={onResetConditions}>조건 초기화</button>}
    </div>
  </div>;
}

function ComplexList({ items, shown, onMore, zoomedOut, loading, error, retry, sort, setSort, horizon, horizons,
  setHorizon, showBadges, setShowBadges, selectedId, onSelect, onHover,
  jeonseEnabled, setJeonseEnabled, jeonseGrades, setJeonseGrades, jeonseLoading, jeonseProgress, jeonseError, retryJeonse,
  compared, onToggleCompare, favoriteOf, onToggleFavorite,
  onSearch, onOpenFilters, onOpenDistrictPicker, onResetConditions, hasActiveConditions = false, dongName = null }) {
  const noGrades = jeonseEnabled && !jeonseGrades.length;
  const actions = { onSearch, onOpenFilters, onOpenDistrictPicker, onResetConditions };
  // No empty guidance while the list or the jeonse filter is still loading or has failed.
  const settled = !loading && !error && !jeonseLoading && !jeonseError;
  return <section className="complex-list" aria-label="단지 목록" aria-busy={loading || jeonseLoading}>
    <div className="list-head">
      <div className="list-head-row">
        <h2>{zoomedOut || jeonseLoading || jeonseError || (jeonseEnabled && loading)
          ? "단지 목록" : (dongName || "지도 범위") + " " + items.length.toLocaleString("ko-KR") + "개 단지"}</h2>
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
        {jeonseEnabled && <div className="jeonse-grades" role="group" aria-label="전세 거래 활발도 등급">
          <div className="list-controls-row">
            {JEONSE_GRADES.map(grade => <label key={grade} data-grade={grade}>
              <input type="checkbox" checked={jeonseGrades.includes(grade)}
                onChange={e => setJeonseGrades(e.target.checked ? [...jeonseGrades, grade]
                  : jeonseGrades.filter(value => value !== grade))}/>
              <i aria-hidden="true"/>{grade}
            </label>)}
          </div>
          {noGrades ? <p role="status">등급을 하나 이상 선택하세요.{" "}
            <button type="button" onClick={() => setJeonseGrades(JEONSE_GRADES)}>전체 선택</button></p>
            : <p>선택한 등급의 전용면적이 있는 단지만 표시합니다.</p>}
        </div>}
      </div>
      {!zoomedOut && isOneYearHorizon(horizon) && (sort === "return" || showBadges) &&
        items.some(c => c.marker.returns?.[horizon] != null) &&
        <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    </div>
    {error && <p className="list-note" role="alert">{error} <button type="button" onClick={retry}>다시 불러오기</button></p>}
    {jeonseLoading && <div className="list-note jeonse-progress">
      <span role="status">전세 거래 활발도 예측 조회 중</span>
      {jeonseProgress?.total > 0 && <> <span>(면적군 {count(jeonseProgress.done)} / {count(jeonseProgress.total)})</span>
        <progress aria-label="전세 거래 활발도 예측 면적군 조회" value={jeonseProgress.done} max={jeonseProgress.total}/>
        {jeonseProgress.total >= 1000 && <p>조회할 면적군이 많습니다. 지역이나 면적 범위를 좁히면 더 빨리 확인할 수 있습니다.</p>}
      </>}
    </div>}
    {jeonseError && <p className="list-note" role="alert">{jeonseError}{" "}
      <button type="button" onClick={retryJeonse}>다시 시도</button>{" "}
      <button type="button" onClick={() => setJeonseEnabled(false)}>전세 필터 해제</button></p>}
    {zoomedOut ? <>
      <p className="list-note">확대하면 단지 목록이 보입니다.</p>
      {settled && <ListEmptyPrompt {...actions}/>}
    </> : <>
      {loading && !items.length && !error && <p className="list-note" role="status">단지를 불러오는 중입니다.</p>}
      {settled && !noGrades && !items.length && <>
        <p className="list-note">지도 범위에 조건에 맞는 단지가 없습니다. 지도를 옮기거나 조건을 바꿔 보세요.</p>
        <ListEmptyPrompt {...actions} canReset={hasActiveConditions}/>
      </>}
      <ul>{items.slice(0, shown).map(c => {
        const predicted = sort === "return" ? pickReturn(c.marker.returns, horizon) : null;
        const isCompared = compared.some(row => row.complex_id === c.complex_id);
        return <li key={c.complex_id} className="home-row">
        <button type="button" className="home" data-complex-id={c.complex_id} aria-pressed={selectedId === c.complex_id}
          onClick={() => onSelect(c)} onMouseEnter={() => onHover(c.complex_id)} onMouseLeave={() => onHover(null)}
          onFocus={() => onHover(c.complex_id)} onBlur={() => onHover(null)}>
          <b>{c.name}</b>
          <span className="home-place">{dongOf(c.complex_id)} · {c.built > 0 ? c.built + "년" : "준공연도 미상"}</span>
          <span className="home-price"><small className="home-price-label">{TRADE_LABEL}</small>{" "}
            <strong>{formatEok(c.marker.marker_price_manwon)}</strong> · {markerPyeongLabel(c.marker)}
            {c.marker.last_contract_date && " · " + c.marker.last_contract_date}</span>
          <span className="home-meta">누적 거래 {(c.trade_count ?? 0).toLocaleString("ko-KR")}건
            {sort === "return" && <> · {predicted == null ? "예측 없음"
              : <>{forecastLabel(predicted.months)}{" "}
                <strong className={changeClass(predicted.value)}>{formatChange(predicted.value)}</strong></>}</>}</span>
          {isMediumConfidence(c.marker) && <span className="confidence-badge">{MEDIUM_CONFIDENCE_BADGE}</span>}
          {c.jeonse && <>
            <span className="jeonse-badge" data-jeonse-grade={c.jeonse.grade} data-jeonse-area={c.jeonse.exclusive_m2}>
              전세 {c.jeonse.exclusive_m2}㎡ · {c.jeonse.grade}
              {c.jeonse.extraCount > 0 && ` 외 ${c.jeonse.extraCount}개 면적`}
            </span>
            {c.jeonse.zero_active_notice && <span className="jeonse-caution">{c.jeonse.zero_active_message}</span>}
          </>}
        </button>
        <div className="home-side">
          <button type="button" className="compare-toggle" aria-pressed={isCompared}
            aria-label={c.name + (isCompared ? " 비교에서 빼기" : " 비교에 담기")}
            onClick={() => onToggleCompare(c.marker)}>{isCompared ? "✓ 비교중" : "+ 비교"}</button>
          <button type="button" className="favorite-toggle" aria-pressed={favoriteOf(c.marker)}
            aria-label={c.name + (favoriteOf(c.marker) ? " 관심 해제" : " 관심 저장")}
            onClick={() => onToggleFavorite(c.marker)}>{favoriteOf(c.marker) ? "♥" : "♡"}</button>
        </div>
      </li>;
      })}</ul>
      {items.length > shown && <button type="button" className="list-more" onClick={onMore}>
        더 보기 ({shown}/{items.length})</button>}
    </>}
  </section>;
}

const count = value => Number(value || 0).toLocaleString("ko-KR");

const REVEAL_MS = 1100;
const standsStill = () => typeof window === "undefined" || typeof window.requestAnimationFrame !== "function" ||
  Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);

// Runs from 0 to 1 once for each `key` while `active`, and again after the card was away (inactive).
// Without a browser or with reduced motion it is 1 from the start.
function useReveal(key, active) {
  const [still] = React.useState(standsStill);
  const [state, setState] = React.useState({key: null, t: 0});
  const played = React.useRef(null);
  React.useEffect(() => {
    if (still) return;
    if (!active) { played.current = null; setState({key: null, t: 0}); return; }
    if (played.current === key) return;
    let frame, start = null;
    const finish = () => { cancelAnimationFrame(frame); played.current = key; setState({key, t: 1}); };
    const step = now => {
      start ??= now;
      const part = Math.min(1, (now - start) / REVEAL_MS);
      if (part === 1) { clearTimeout(limit); finish(); return; }
      setState({key, t: 1 - (1 - part) ** 3});
      frame = requestAnimationFrame(step);
    };
    const limit = setTimeout(finish, REVEAL_MS + 600); // a paused page still ends on the real numbers
    frame = requestAnimationFrame(step);
    return () => { cancelAnimationFrame(frame); clearTimeout(limit); };
  }, [key, active, still]);
  return still ? 1 : state.key === key ? state.t : 0;
}

// One row of the district card: the value, its place among the Seoul districts and a bar from lowest to highest.
// `reveal` (0 to 1) moves the dot and counts the value up; the rank appears when it reaches 1. A row without
// `showRank` (the forecast) keeps the space of the rank, so all values stay in one column.
function RankRow({ label, sub, subClass, value, valueClass, stat, format, reveal, showRank = true }) {
  const ranked = stat && stat.rank != null;
  const valueText = format(reveal === 1 ? value : value * reveal);
  return <div className="district-row">
    <div className="district-row-name"><span>{label}</span>{sub && <small className={subClass}>{sub}</small>}</div>
    <div className="district-row-value">
      <strong className={valueClass}>{valueText}</strong>
      {ranked && !showRank && <span className="district-rank-space" aria-hidden="true"/>}
      {ranked && showRank && <span className={"district-rank" + (reveal === 1 ? " shown" : "")} aria-label={"서울 " + stat.total + "개 구 중 " + stat.rank + "위"}>{stat.rank}위</span>}
    </div>
    {ranked && <>
      <div className="district-bar" aria-hidden="true">
        <i className="district-bar-median" style={{left: stat.medianPosition + "%"}}/>
        <i className="district-bar-dot" style={{left: stat.position * reveal + "%"}}/>
      </div>
      <div className="district-bar-range"><span>{format(stat.min)}</span><span>{format(stat.max)}</span></div>
    </>}
  </div>;
}

// Market summary of one district from /api/districts, placed among all districts: past index changes, trade
// counts and, without a rank, the mean of the complexes' own 1-year forecasts. Hidden without a summary (older API, static fallback). Open on wide screens, one line on narrow
// ones; what the user toggles stays when the district changes.
export function DistrictSummary({ district, districts = [], narrow = false, active = true }) {
  const [userOpen, setUserOpen] = React.useState(null);
  const summary = district?.summary;
  const open = userOpen ?? !narrow;
  const reveal = useReveal(district?.name, active && open && Boolean(summary));
  if (!summary) return null;
  const { apt_index_change_3m: apt3, apt_index_change_12m: apt12, jeonse_index_change_12m: jeonse } = summary;
  const apt = rankOf(districts, district.name, "apt_index_change_12m", "index_month");
  const jeonseStat = rankOf(districts, district.name, "jeonse_index_change_12m", "jeonse_month");
  const trades = rankOf(districts, district.name, "trades_1y");
  const average = summary.forecast_return_12m;
  const forecast = rankOf(districts, district.name, "forecast_return_12m", "index_month");
  const total = [apt, jeonseStat, trades].find(stat => stat?.rank != null)?.total;
  const toggle = () => setUserOpen(!open);
  const tradeLabel = summary.trades_1y == null ? "" : "거래 " + count(summary.trades_1y) + "건";
  const oneLine = [district.name,
    apt12 != null ? "매매 1년 " + formatChange(apt12) : tradeLabel,
    apt?.rank != null ? "서울 " + apt.rank + "위" : ""].filter(Boolean).join(" · ");
  const percent = value => formatChange(value);
  const trades1y = value => count(Math.round(value)) + "건";
  return <section className="district-summary" aria-label={district.name + " 시장 요약"} data-open={open ? "true" : "false"}>
    {open ? <>
      <div className="district-summary-head">
        <h3>{district.name} 시장 요약</h3>
        {total != null && <small>서울 {total}개 구 비교</small>}
        <button type="button" className="district-toggle" aria-expanded="true" onClick={toggle}>접기</button>
      </div>
      {(apt12 != null) && <RankRow label="매매지수 1년" reveal={reveal} stat={apt} format={percent}
        sub={apt3 != null ? "3개월 " + formatChange(apt3) : ""} subClass={changeClass(apt3)}
        value={apt12} valueClass={changeClass(apt12)}/>}
      {jeonse != null && <RankRow label="전세지수 1년" reveal={reveal} stat={jeonseStat} format={percent}
        sub={summary.jeonse_month ? summary.jeonse_month + " 기준" : ""}
        value={jeonse} valueClass={changeClass(jeonse)}/>}
      {summary.trades_1y != null && <RankRow label="거래 1년" reveal={reveal} stat={trades} format={trades1y}
        value={summary.trades_1y}/>}
      {average != null && <RankRow label="1년 예측" sub="단지 예측 평균" reveal={reveal} stat={forecast} showRank={false}
        format={percent} value={average} valueClass={changeClass(average)}/>}
      <details className="district-basis">
        <summary>기준 보기</summary>
        <p>세로선은 비교한 구의 중앙값입니다.</p>
        <p>3년 거래 {count(summary.trades_3y)}건</p>
        <p className="past-error-line">한국부동산원 지수{summary.index_month ? "(예측 입력 " + summary.index_month + " 기준)" : ""}와
          취소를 뺀 실거래 건수입니다.</p>
        {average != null && <p>1년 예측은 예측할 수 있는 단지·면적의 예측을 단순 평균한 값입니다. 과거 검증에서 구 사이의 순서는
          잘 맞지 않아 순위를 붙이지 않았습니다. {ONE_YEAR_FORECAST_CAUTION}</p>}
      </details>
    </> : <button type="button" className="district-collapsed" aria-expanded="false" onClick={toggle}>
      <span>{oneLine}</span><i aria-hidden="true">펼치기</i></button>}
  </section>;
}

export default React.memo(ComplexList);
