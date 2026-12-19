import React, { useState } from "react";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";
import { groupPyeongLabel } from "./display.mjs";
import { hint } from "./HoverHint";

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
      <span className="session-welcome"><strong {...hint(profile.username, {cut: true})}>{profile.username}</strong>님, 반가워요</span>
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

// 담은 단지는 한 줄 트레이에만 보여 주고, 자세한 비교표는 비교 화면에서 본다.
// months는 호출부 계약 유지용이며 트레이에서는 더 이상 예측을 읽지 않는다.
export function CompareTray({items, remove, clear, open, months = 6, expanded = true, onToggle}) {
  const count = items.length;
  if (!expanded) {
    // 접힌 모습: 지도 아래 가운데 알약. 0개여도 보이고, 2개 이상이면 바로 비교 화면으로 갈 수 있다.
    return <div className="compare-pill" data-empty={count === 0}>
      <button type="button" className="compare-pill-toggle" aria-expanded="false" aria-controls="compare-tray"
        onClick={onToggle}>비교 {count}/4</button>
      {count >= 2 && <button type="button" className="primary-button compare-pill-open" onClick={open}>비교하기</button>}
    </div>;
  }
  return <section className="compare-tray" id="compare-tray" aria-label="비교할 후보">
    <strong className="compare-tray-count">비교 {count}/4</strong>
    {count === 0 ? <p className="compare-tray-hint">지도 가격표의 + 를 눌러 담아 보세요</p> : <div className="compare-tray-chips">
      {items.map((item, index) => <span className="compare-tray-chip" key={item.complex_id}>
        <span className="compare-tray-chip-number" aria-hidden="true">{index + 1}</span>
        <span className="compare-tray-chip-name" {...hint(item.name, {cut: true})}>{item.name}</span>
        <span className="compare-tray-chip-size">{groupPyeongLabel(item)}</span>
        <button type="button" className="compare-tray-chip-remove" onClick={() => remove(item)}
          aria-label={item.name + " 비교에서 빼기"}>×</button>
      </span>)}
      {Array.from({length: Math.max(0, 4 - count)}, (_, slot) =>
        <span className="compare-slot" key={"slot" + slot} aria-hidden="true">+</span>)}
    </div>}
    <p className="compare-tray-status sr-only" role="status">{count < 2 ? "한 단지만 더 담으면 비교할 수 있어요." : "후보를 같은 항목으로 나란히 살펴보세요."}</p>
    {count > 0 && <button type="button" className="primary-button compare-tray-open" disabled={count < 2} onClick={open}>비교하기</button>}
    {count > 0 && <button type="button" className="compare-tray-clear" onClick={clear}>비우기</button>}
    {onToggle && <button type="button" className="compare-tray-fold" aria-expanded="true" aria-controls="compare-tray"
      onClick={onToggle}>접기</button>}
  </section>;
}
