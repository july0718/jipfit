import React, { useEffect, useRef, useState } from "react";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";
import {
  ONE_YEAR_FORECAST_CAUTION, changeClass, formatChange, formatEok, groupPyeongLabel, horizonLabel, isOneYearHorizon
} from "./display.mjs";
import { readForecast } from "./ComplexDetail";

export function Brand({onClick}) {
  const content = <><img src="/jipfit-mark.png" alt="" width="40" height="40"/>집핏 <small>JipFit</small></>;
  return onClick ? <button type="button" className="jipfit-brand" onClick={onClick} aria-label="집핏 시작 화면">{content}</button>
    : <span className="jipfit-brand">{content}</span>;
}

export const emptyPreferences = {purpose: "", district: "", size: "", price_min: null, price_max: null};
const sizeBands = {small: ["e60"], medium: ["e85"], large: ["e135", "e136"]};
export function preferenceFilters(value) {
  return {...EMPTY_FILTERS, exclusiveBands: sizeBands[value.size] || [],
    priceMin: value.price_min == null ? "" : String(value.price_min),
    priceMax: value.price_max == null ? "" : String(value.price_max)};
}

export function ConditionFields({value, setValue, districts, purpose = false}) {
  const update = (key, next) => setValue(previous => ({...previous, [key]: next}));
  return <>
    {purpose && <fieldset className="preference-purpose"><legend>집을 찾는 목적 <small>선택</small></legend>
      <div>{["실거주", "투자 참고", "아직 미정"].map(name => <label key={name}>
        <input type="radio" name="purpose" value={name} checked={value.purpose === name}
          onChange={() => update("purpose", name)}/>{name}</label>)}</div></fieldset>}
    <div className="entry-fields">
      <label>관심 지역<select value={value.district} onChange={e => update("district", e.target.value)}>
        <option value="">서울 전체</option>{districts.map(d => <option key={d.name}>{d.name}</option>)}</select></label>
      <label>전용면적<select value={value.size} onChange={e => update("size", e.target.value)}>
        <option value="">면적 상관없음</option><option value="small">60㎡ 이하</option>
        <option value="medium">60㎡ 초과 ~ 85㎡ 이하</option><option value="large">85㎡ 초과</option></select></label>
      <label>최소 예산 (억 원)<input type="number" min="0" max="10000" step="0.1" inputMode="decimal"
        placeholder="제한 없음" value={value.price_min ?? ""}
        onChange={e => update("price_min", e.target.value === "" ? null : Number(e.target.value))}/></label>
      <label>최대 예산 (억 원)<input type="number" min="0" max="10000" step="0.1" inputMode="decimal"
        placeholder="제한 없음" value={value.price_max ?? ""}
        onChange={e => update("price_max", e.target.value === "" ? null : Number(e.target.value))}/></label>
    </div>
  </>;
}

export function preferencesError(value) {
  return value.price_min != null && value.price_max != null && value.price_min > value.price_max
    ? "최대 예산을 최소 예산 이상으로 입력해 주세요." : "";
}

export function AccountActions({account, onAccount, onLogout, active = false}) {
  const {profile, busy} = account;
  return <div className="session-actions" aria-label="계정 메뉴">
    {profile.username ? <>
      <span className="session-welcome"><strong title={profile.username}>{profile.username}</strong>님, 반가워요</span>
      <button type="button" aria-pressed={active} onClick={onAccount}>내 집핏</button>
      <button type="button" disabled={busy} onClick={onLogout}>로그아웃</button>
    </> : <button type="button" disabled={busy} onClick={onAccount}>{busy ? "계정 확인 중…" : "로그인 · 회원가입"}</button>}
  </div>;
}

export function Entry({districts, onExplore, onAccount, account, onLogout}) {
  const [mode, setMode] = useState("start");
  const [value, setValue] = useState(emptyPreferences);
  const [error, setError] = useState("");
  return <main className="entry-page">
    <header><Brand/><AccountActions account={account} onAccount={onAccount} onLogout={onLogout}/></header>
    <section className="entry-content">
      {mode === "start" ? <>
        <p className="entry-kicker">내 조건에 맞는 집을 찾는 집핏</p>
        <h1>지금 가격부터 미래 전망까지,<br/>나에게 맞는 집을 비교하세요.</h1>
        <p className="entry-intro">실거래로 현재를 확인하고, 알고리즘의 가격 전망과 검증 근거를 함께 살펴보세요.</p>
        <div className="entry-value-strip" aria-label="집핏으로 비교하는 순서">
          <span><b>01</b> 내 조건으로 후보 찾기</span><span><b>02</b> 현재 가격·미래 전망 비교</span><span><b>03</b> 근거 확인 후 저장</span>
        </div>
        <div className="entry-choices">
          <button type="button" onClick={() => setMode("conditions")}><span className="entry-choice-symbol">⌕</span>
            <strong>조건에 만족하는 집을<br/>보고 싶어요!</strong><span>예산과 면적을 정하고, 내 조건에 맞는 후보부터 찾아보세요.</span><b>조건 고르기 →</b></button>
          <button type="button" onClick={() => onExplore(null)}><span className="entry-choice-symbol">⌖</span>
            <strong>지역별로 자세하게<br/>보고 싶어요</strong><span>지도에서 관심 지역의 단지와 거래 내역을 살펴보세요.</span><b>바로 지도 보기 →</b></button>
        </div><p className="entry-guest">회원가입 없이 검색·비교·가격 전망을 이용할 수 있어요.</p>
      </> : <>
        <button type="button" className="link-button" onClick={() => setMode("start")}>← 처음으로</button>
        <p className="entry-kicker">조건으로 찾기</p><h1>어떤 집이면 좋을까요?</h1>
        <p>우선 지역·예산·면적만 골라보세요. 나중에 바꿔도 괜찮아요.</p>
        <form onSubmit={e => {e.preventDefault(); const problem = preferencesError(value); setError(problem); if (!problem) onExplore(value);}}>
          <ConditionFields value={value} setValue={setValue} districts={districts}/>
          {error && <p role="alert">{error}</p>}
          <div className="entry-actions"><span>현재 제공 범위: 서울 아파트 매매</span><button className="primary-button">이 조건으로 집 찾기 →</button></div>
        </form>
      </>}
    </section><footer>서울 아파트 매매 · 베타 서비스</footer>
  </main>;
}

// 현재 필터를 조건 창의 입력값으로 되돌린다. 조건 창과 상단 칩이 같은 필터 상태를 쓰게 하는 연결이다.
export function filtersToPreferences(filters, district = "") {
  const size = ["e60", "e85"].includes(filters.exclusiveBands?.[0]) && filters.exclusiveBands.length === 1
    ? {e60: "small", e85: "medium"}[filters.exclusiveBands[0]]
    : filters.exclusiveBands?.length && filters.exclusiveBands.every(key => ["e135", "e136"].includes(key)) ? "large" : "";
  const num = value => value === "" || value == null || !Number.isFinite(Number(value)) ? null : Number(value);
  return {...emptyPreferences, district, size, price_min: num(filters.priceMin), price_max: num(filters.priceMax)};
}

// The same condition fields are available from the map toolbar.
export function ConditionsDialog({districts, onApply, onClose, initial}) {
  const dialog = useRef(null);
  const [value, setValue] = useState({...emptyPreferences, ...initial});
  const [error, setError] = useState("");
  useEffect(() => { dialog.current?.showModal(); }, []);
  function submit(event) {
    event.preventDefault();
    const problem = preferencesError(value);
    setError(problem);
    if (problem) return;
    onApply(value);
    dialog.current?.close();
  }
  return <dialog ref={dialog} className="conditions-dialog" aria-labelledby="conditions-title" onClose={onClose}>
    <div className="conditions-heading">
      <div><p className="entry-kicker">조건으로 찾기</p><h2 id="conditions-title">어떤 집이면 좋을까요?</h2></div>
      <button type="button" className="conditions-close" onClick={() => dialog.current.close()}>닫기</button>
    </div>
    <form className="conditions-body" onSubmit={submit}>
      <p>우선 지역·예산·면적만 골라보세요. 나중에 바꿔도 괜찮아요.</p>
      <ConditionFields value={value} setValue={setValue} districts={districts}/>
      {error && <p role="alert">{error}</p>}
      <div className="entry-actions"><span>현재 제공 범위: 서울 아파트 매매</span><button className="primary-button">이 조건으로 집 찾기 →</button></div>
    </form>
  </dialog>;
}

export function PreferenceEditor({initial, districts, busy, onSave, onSkip}) {
  const [value, setValue] = useState({...emptyPreferences, ...initial});
  const [error, setError] = useState("");
  return <form className="preference-editor" onSubmit={e => {e.preventDefault(); const problem = preferencesError(value); setError(problem); if (!problem) onSave(value);}}>
    <h3>어떤 집을 찾고 계세요? <small>선택</small></h3><p>입력하지 않아도 탐색할 수 있어요. 나중에 수정하거나 지울 수 있어요.</p>
    <ConditionFields value={value} setValue={setValue} districts={districts} purpose/>
    <small>지역·예산·면적은 다음 검색에 불러올 수 있어요. 목적은 후보 순위나 예측값을 바꾸지 않아요.</small>
    {error && <p role="alert">{error}</p>}
    <div className="entry-actions"><button type="button" disabled={busy} onClick={onSkip}>나중에 설정할게요</button><button className="primary-button" disabled={busy}>선호 정보 저장</button></div>
  </form>;
}

// 담은 처음 두 단지의 예측을 읽어 80% 범위까지 한 번에 보여 준다. 실패하면 목록에 있는 값만 쓴다.
function useTrayForecasts(items, enabled) {
  const [state, setState] = useState({});
  const key = items.slice(0, 2).map(i => i.complex_id + ":" + i.area_group).join("|");
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setState({});
    items.slice(0, 2).forEach(item => {
      readForecast(new URLSearchParams({complex_id: item.complex_id, area_group: item.area_group}), controller.signal)
        .then(data => { if (!controller.signal.aborted) setState(prev => ({...prev, [item.complex_id + ":" + item.area_group]: data})); })
        .catch(() => {});
    });
    return () => controller.abort();
  }, [key, enabled]);
  return state;
}

const stationDistance = item => item.facilities?.station?.[2] != null
  ? Number(item.facilities.station[2]).toLocaleString("ko-KR") + "m" : "정보 없음";
const buildingAge = item => item.built > 0 ? new Date().getFullYear() - item.built + "년차 (" + item.built + ")" : "미상";

function TraySummary({items, months}) {
  const pair = items.slice(0, 2);
  const forecasts = useTrayForecasts(items, true);
  const cells = pair.map(item => {
    const data = forecasts[item.complex_id + ":" + item.area_group];
    const point = data?.forecasts?.find(f => f.months === months);
    const change = point ? point.return_percent : item.returns?.[months];
    return {item, change: Number.isFinite(change) ? change : null,
      range: point?.low_price_manwon != null && point?.high_price_manwon != null
        ? formatEok(point.low_price_manwon) + " ~ " + formatEok(point.high_price_manwon) : data === undefined ? "불러오는 중" : "자료 없음"};
  });
  const [a, b] = cells;
  const gap = a.change != null && b.change != null ? a.change - b.change : null;
  const conclusion = gap == null ? "예상 변동률을 비교할 수 없는 단지가 있습니다. 비교 화면에서 근거를 확인하세요."
    : Math.abs(gap) < 0.05 ? horizonLabel(months) + " 예상 변동률은 두 단지가 비슷합니다."
    : a.item.name + "의 " + horizonLabel(months) + " 예상 변동률이 " + b.item.name + "보다 " + Math.abs(gap).toFixed(1) + "%p " + (gap > 0 ? "높습니다." : "낮습니다.");
  const rows = [
    ["현재가", c => c.item.marker_price_manwon ? formatEok(c.item.marker_price_manwon) : "거래 없음"],
    ["예상 변동률 · " + horizonLabel(months), c => <b className={changeClass(c.change)}>{c.change == null ? "예측 없음" : formatChange(c.change)}</b>],
    ["80% 범위", c => c.range],
    ["연식", c => buildingAge(c.item)],
    ["세대수", c => c.item.facilities?.households != null ? c.item.facilities.households.toLocaleString("ko-KR") + "세대" : "정보 없음"],
    ["역 거리", c => stationDistance(c.item)]
  ];
  return <div className="tray-summary" aria-label="두 단지 핵심 비교">
    <p className="tray-conclusion" role="status">{conclusion}</p>
    <table><thead><tr><th scope="col"><span className="sr-only">항목</span></th>
      {cells.map(c => <th scope="col" key={c.item.complex_id}>{c.item.name}</th>)}</tr></thead>
      <tbody>{rows.map(([label, show]) => <tr key={label}><th scope="row">{label}</th>
        {cells.map(c => <td key={c.item.complex_id}>{show(c)}</td>)}</tr>)}</tbody></table>
    {isOneYearHorizon(months) && <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    {items.length > 2 && <small>처음 담은 두 단지만 요약합니다. 전체는 비교하기에서 확인하세요.</small>}
  </div>;
}

export function CompareTray({items, remove, clear, open, months = 6}) {
  return <section className="compare-tray" aria-label="비교할 후보">
    <div className="compare-tray-heading"><strong>비교할 단지 <span>{items.length} / 4</span></strong>
      <button type="button" onClick={clear}>모두 비우기</button></div>
    <div className="compare-tray-items">{items.map(item => <span key={item.complex_id}>{item.name} · {groupPyeongLabel(item)}
      <button type="button" onClick={() => remove(item)} aria-label={item.name + " 비교에서 빼기"}>×</button></span>)}</div>
    {items.length >= 2 && <TraySummary items={items} months={months}/>}
    <div className="compare-tray-actions"><small role="status">{items.length < 2 ? "한 단지만 더 담으면 비교할 수 있어요." : "후보를 같은 항목으로 나란히 살펴보세요."}</small>
      <button type="button" className="primary-button" disabled={items.length < 2} onClick={open}>{items.length}개 후보 비교하기 →</button></div>
  </section>;
}
