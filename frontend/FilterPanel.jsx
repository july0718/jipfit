import React, { useEffect, useRef, useState } from "react";

import { EMPTY_FILTERS, SCHOOL_LEVELS, activeFilters } from "./housingAnalysis.mjs";
import { EXCLUSIVE_BANDS, PRICE_BANDS, PYEONG_BANDS } from "./display.mjs";
import { preferencesError } from "./Experience";

// A-3: 조건은 왼쪽 패널 안에서만 다룬다. FilterBar는 목록 위 칩 줄, FilterPanel은 목록↔필터로 전환되는 필터 화면이다.
// 모든 조건 변경은 기존처럼 setFilters로 즉시 반영하고, 찾는 범위(app.jsx의 conditionScope)만 onScope로 넘긴다.

const NEW_BUILD_YEARS = 10;
const STATION_METERS = "500";
const LARGE_HOUSEHOLDS = "1000";
const SUPPLY_NOTE =
  "공급면적이 확인된 단지만 해당됩니다(현재 면적군의 약 4%). 평형이 확인되지 않은 단지는 전용면적으로 찾아 주세요.";

const QUICK_CHIPS = [
  {key: "station", label: "역세권 500m"},
  {key: "newBuild", label: "신축 10년 이내"},
  {key: "households", label: "1,000세대+"}
];

// FilterBar의 바로 켜고 끄는 칩. 켜짐 여부와 눌렀을 때의 변경분을 같은 규칙으로 계산한다.
export function quickChipState(filters, key, year = new Date().getFullYear()) {
  const f = {...EMPTY_FILTERS, ...filters};
  if (key === "station") return f.station === STATION_METERS;
  if (key === "newBuild") return f.yearMin === String(year - NEW_BUILD_YEARS) && f.yearMax === "";
  if (key === "households") return f.households === LARGE_HOUSEHOLDS;
  return false;
}

export function quickChipPatch(filters, key, year = new Date().getFullYear()) {
  const f = {...EMPTY_FILTERS, ...filters};
  if (key === "station") return {station: f.station === STATION_METERS ? "" : STATION_METERS};
  if (key === "newBuild") {
    return quickChipState(f, key, year)
      ? {yearMin: "", yearMax: ""}
      : {yearMin: String(year - NEW_BUILD_YEARS), yearMax: ""};
  }
  if (key === "households") return {households: f.households === LARGE_HOUSEHOLDS ? "" : LARGE_HOUSEHOLDS};
  return {};
}

// 한 줄 칩들은 서로 대안이고, 같은 칩을 다시 누르면 꺼진다.
export function toggleBand(filters, line, key) {
  const selected = filters?.[line] || [];
  return {...filters, [line]: selected.includes(key) ? selected.filter(item => item !== key) : [...selected, key]};
}

// 섹션별 초기화가 지우는 값. 그 섹션 밖의 조건은 그대로 둔다.
export const SECTION_RESETS = {
  price: {priceBands: [], priceMin: "", priceMax: ""},
  exclusive: {exclusiveBands: []},
  complex: {yearMin: "", yearMax: "", households: "", parking: ""},
  location: {station: "", school: "", schoolLevel: SCHOOL_LEVELS[0]},
  onlyReady: {onlyReady: false},
  pyeong: {pyeongBands: []}
};

export function resetSection(filters, section) {
  return {...filters, ...(SECTION_RESETS[section] || {})};
}

// 시작 화면의 조건 입력과 같은 문구·같은 판단(preferencesError)을 쓴다.
export function priceError(filters) {
  const num = value => value === "" || value == null || !Number.isFinite(Number(value)) ? null : Number(value);
  return preferencesError({price_min: num(filters?.priceMin), price_max: num(filters?.priceMax)});
}

const filled = value => value != null && value !== "";
const hasBudget = f => (f.priceBands || []).length > 0 || filled(f.priceMin) || filled(f.priceMax);
const hasSize = f => (f.exclusiveBands || []).length > 0;

function BandChips({ label, bands, selected, onToggle }) {
  return <div className="chip-line filter-band-chips" role="group" aria-label={label}>
    {bands.map(band => <button key={band.key} type="button" className="chip" aria-pressed={selected.includes(band.key)}
      onClick={() => onToggle(band.key)}>{band.label}</button>)}
  </div>;
}

// 가격·면적 칩 글자. 고른 값이 하나면 그 값, 둘 이상이면 개수로 쓴다.
const rangeText = (min, max) => filled(min) && filled(max) ? min + "~" + max + "억" : filled(min) ? min + "억 이상" : max + "억 이하";
export function priceChipLabel(filters) {
  const f = {...EMPTY_FILTERS, ...filters};
  const bands = f.priceBands || [];
  const custom = filled(f.priceMin) || filled(f.priceMax);
  const count = bands.length + (custom ? 1 : 0);
  if (count === 0) return "가격";
  if (count > 1) return "가격 " + count + "개";
  return "가격 " + (bands.length ? PRICE_BANDS.find(band => band.key === bands[0])?.label || "" : rangeText(f.priceMin, f.priceMax));
}

export function sizeChipLabel(filters) {
  const bands = {...EMPTY_FILTERS, ...filters}.exclusiveBands || [];
  if (bands.length === 0) return "면적";
  if (bands.length > 1) return "면적 " + bands.length + "개";
  return "면적 " + (EXCLUSIVE_BANDS.find(band => band.key === bands[0])?.label || "");
}

// Props: {filters, setFilters, onOpen, compact} — 지도 위 한 줄 칩. 가격·면적은 칩 아래 작은 창에서 바로 고르고,
// 역세권·신축·세대수는 칩 자체가 켜고 끄는 스위치다. compact(960px 미만)에서는 가격·면적도 전체 화면 필터를 연다.
// 켠 조건 줄은 AppliedFilters가 목록 맨 위에 그린다.
export function FilterBar({ filters, setFilters, onOpen, compact = false }) {
  const f = {...EMPTY_FILTERS, ...filters};
  const year = new Date().getFullYear();
  const chips = activeFilters(f);
  const [openKey, setOpenKey] = useState(null);
  const [popLeft, setPopLeft] = useState(0);
  const [edge, setEdge] = useState({left: false, right: false});
  const root = useRef(null);
  const scroller = useRef(null);
  const chipRefs = useRef({});
  const open = () => { if (onOpen) onOpen(); };
  const toggleQuick = key => setFilters(previous => ({...previous, ...quickChipPatch(previous, key, year)}));
  const error = priceError(f);
  const measure = () => {
    const node = scroller.current;
    if (!node) return;
    setEdge(previous => {
      const next = {left: node.scrollLeft > 1, right: node.scrollLeft + node.clientWidth < node.scrollWidth - 1};
      return previous.left === next.left && previous.right === next.right ? previous : next;
    });
  };
  useEffect(() => {
    const node = scroller.current;
    if (!node) return;
    measure();
    const onScroll = () => { setOpenKey(null); measure(); };
    node.addEventListener("scroll", onScroll, {passive: true});
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(node);
    window.addEventListener("resize", measure);
    return () => { node.removeEventListener("scroll", onScroll); observer?.disconnect(); window.removeEventListener("resize", measure); };
  });
  useEffect(() => {
    if (!openKey) return;
    const outside = event => { if (!root.current?.contains(event.target)) setOpenKey(null); };
    const escape = event => {
      if (event.key !== "Escape") return;
      chipRefs.current[openKey]?.focus();
      setOpenKey(null);
    };
    // Capture phase: the Naver map stops mouse events from reaching the document in the bubbling phase.
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", escape);
    };
  }, [openKey]);
  const togglePopover = key => {
    if (compact) return open();
    if (openKey === key) return setOpenKey(null);
    const chip = chipRefs.current[key], box = root.current;
    if (chip && box) {
      const left = chip.getBoundingClientRect().left - box.getBoundingClientRect().left;
      setPopLeft(Math.max(0, Math.min(left, box.clientWidth - 304)));
    }
    setOpenKey(key);
  };
  const toggle = (line, key) => setFilters(previous => toggleBand(previous, line, key));
  const reset = section => setFilters(previous => resetSection(previous, section));
  const set = (key, value) => setFilters(previous => ({...previous, [key]: value}));
  const popChip = (key, label, active) => <button type="button" className="chip" data-active={active}
    ref={node => { chipRefs.current[key] = node; }} aria-haspopup={compact ? undefined : "dialog"}
    aria-expanded={compact ? undefined : openKey === key} onClick={() => togglePopover(key)}>{label}</button>;
  const scrollBy = amount => scroller.current?.scrollBy({left: amount, behavior: "smooth"});
  return <div className="map-filters" ref={root}>
    <button type="button" className="map-filter-arrow" aria-label="조건 줄 왼쪽으로 넘기기" hidden={!edge.left}
      onClick={() => scrollBy(-240)}><span aria-hidden="true">‹</span></button>
    <div className="map-filter-chips" role="group" aria-label="빠른 조건" ref={scroller}>
      <button type="button" className="chip" data-active={chips.length > 0} onClick={open}>상세 필터 {chips.length}</button>
      {popChip("price", priceChipLabel(f), hasBudget(f))}
      {popChip("size", sizeChipLabel(f), hasSize(f))}
      {QUICK_CHIPS.map(chip => <button key={chip.key} type="button" className="chip"
        aria-pressed={quickChipState(f, chip.key, year)} onClick={() => toggleQuick(chip.key)}>{chip.label}</button>)}
    </div>
    <button type="button" className="map-filter-arrow" aria-label="조건 줄 오른쪽으로 넘기기" hidden={!edge.right}
      onClick={() => scrollBy(240)}><span aria-hidden="true">›</span></button>
    {openKey === "price" && <div className="filter-popover" role="dialog" aria-label="가격" style={{left: popLeft}}>
      <div className="filter-section-head"><h3>가격</h3>
        <button type="button" className="filter-section-reset" aria-label="가격 초기화" onClick={() => reset("price")}>초기화</button></div>
      <BandChips label="가격대" bands={PRICE_BANDS} selected={f.priceBands || []} onToggle={key => toggle("priceBands", key)}/>
      <div className="filter-grid">
        <NumberField label="최소 (억 원)" field="priceMin" filters={f} step="0.1" onChange={set} invalid={Boolean(error)}/>
        <NumberField label="최대 (억 원)" field="priceMax" filters={f} step="0.1" onChange={set} invalid={Boolean(error)}/>
      </div>
      {error && <p className="filter-error" id="filter-price-error" role="alert">{error}</p>}
    </div>}
    {openKey === "size" && <div className="filter-popover" role="dialog" aria-label="면적" style={{left: popLeft}}>
      <div className="filter-section-head"><h3>전용면적</h3>
        <button type="button" className="filter-section-reset" aria-label="전용면적 초기화" onClick={() => reset("exclusive")}>초기화</button></div>
      <BandChips label="전용면적" bands={EXCLUSIVE_BANDS} selected={f.exclusiveBands || []}
        onToggle={key => toggle("exclusiveBands", key)}/>
    </div>}
  </div>;
}

// 켠 조건 줄: 목록 맨 위에 둔다. 켠 조건이 없으면 아무것도 그리지 않는다.
export function AppliedFilters({ filters, setFilters }) {
  const chips = activeFilters({...EMPTY_FILTERS, ...filters});
  if (!chips.length) return null;
  return <div className="filter-bar"><div className="filter-bar-applied" role="group" aria-label="켠 조건">
    {chips.map(chip => <button key={chip.key} type="button" className="chip" aria-label={chip.label + " 조건 해제"}
      onClick={() => setFilters(chip.clear)}>{chip.label} <span aria-hidden="true">×</span></button>)}
    <button type="button" className="chip reset" onClick={() => setFilters(EMPTY_FILTERS)}>초기화</button>
  </div></div>;
}

function NumberField({ label, field, filters, onChange, step = "1", invalid = false }) {
  return <label>{label}
    <input type="number" min="0" step={step} inputMode="decimal" placeholder="제한 없음" value={filters[field] ?? ""}
      aria-invalid={invalid ? "true" : undefined} aria-describedby={invalid ? "filter-price-error" : undefined}
      onChange={event => onChange(field, event.target.value)}/>
  </label>;
}

export default function FilterPanel({ filters, setFilters, districts = [], scope = null, onScope, count = 0, loading = false,
  zoomedOut = false, onClose }) {
  const f = {...EMPTY_FILTERS, ...filters};
  const total = Number.isFinite(Number(count)) ? Number(count) : 0;
  // The map range has no complexes to count while the map is zoomed out; that is not a filter result.
  const needsZoom = zoomedOut && scope == null && total === 0;
  const error = priceError(f);
  const set = (key, value) => setFilters(previous => ({...previous, [key]: value}));
  const toggle = (line, key) => setFilters(previous => toggleBand(previous, line, key));
  const reset = section => setFilters(previous => resetSection(previous, section));
  const scopeChange = next => { if (onScope) onScope(next); };
  // 전체 초기화는 필터 값과 찾는 범위를 모두 기본으로 되돌린다(지도 범위).
  const resetAll = () => { setFilters(EMPTY_FILTERS); scopeChange(null); };
  const close = () => { if (onClose) onClose(); };
  const names = (Array.isArray(districts) ? districts : []).map(district => district?.name).filter(Boolean);
  const options = typeof scope === "string" && scope && !names.includes(scope) ? [scope, ...names] : names;

  return <form className="filter-panel" aria-label="조건으로 찾기" onSubmit={event => event.preventDefault()}>
    <div className="filter-scroll">
      <div className="filter-top">
        <button type="button" className="filter-back" onClick={close}>← 목록으로</button>
      </div>
      <section className="filter-section filter-scope" aria-labelledby="filter-scope-title">
        <div className="filter-section-head">
          <h3 id="filter-scope-title">찾는 범위</h3>
          <button type="button" className="filter-section-reset" aria-label="찾는 범위 초기화"
            onClick={() => scopeChange(null)}>초기화</button>
        </div>
        <div className="filter-scope-options" role="radiogroup" aria-label="찾는 범위">
          <label><input type="radio" name="filter-scope" value="map" checked={scope == null}
            onChange={() => scopeChange(null)}/> 지도 범위</label>
          <label><input type="radio" name="filter-scope" value="seoul" checked={scope === ""}
            onChange={() => scopeChange("")}/> 서울 전체</label>
        </div>
        <label className="filter-select">구
          <select value={typeof scope === "string" ? scope : ""}
            onChange={event => { if (event.target.value) scopeChange(event.target.value); }}>
            <option value="">구 선택</option>
            {options.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
      </section>
      <section className="filter-section filter-price" aria-labelledby="filter-price-title">
        <div className="filter-section-head">
          <h3 id="filter-price-title">가격</h3>
          <button type="button" className="filter-section-reset" aria-label="가격 초기화"
            onClick={() => reset("price")}>초기화</button>
        </div>
        <BandChips label="가격대" bands={PRICE_BANDS} selected={f.priceBands || []} onToggle={key => toggle("priceBands", key)}/>
        <div className="filter-grid">
          <NumberField label="최소 (억 원)" field="priceMin" filters={f} step="0.1" onChange={set} invalid={Boolean(error)}/>
          <NumberField label="최대 (억 원)" field="priceMax" filters={f} step="0.1" onChange={set} invalid={Boolean(error)}/>
        </div>
        {error && <p className="filter-error" id="filter-price-error" role="alert">{error}</p>}
      </section>
      <section className="filter-section filter-size" aria-labelledby="filter-size-title">
        <div className="filter-section-head">
          <h3 id="filter-size-title">전용면적</h3>
          <button type="button" className="filter-section-reset" aria-label="전용면적 초기화"
            onClick={() => reset("exclusive")}>초기화</button>
        </div>
        <BandChips label="전용면적" bands={EXCLUSIVE_BANDS} selected={f.exclusiveBands || []}
          onToggle={key => toggle("exclusiveBands", key)}/>
      </section>
      <section className="filter-section filter-complex" aria-labelledby="filter-complex-title">
        <div className="filter-section-head">
          <h3 id="filter-complex-title">단지</h3>
          <button type="button" className="filter-section-reset" aria-label="단지 초기화"
            onClick={() => reset("complex")}>초기화</button>
        </div>
        <div className="filter-grid">
          <NumberField label="준공연도 최소" field="yearMin" filters={f} onChange={set}/>
          <NumberField label="준공연도 최대" field="yearMax" filters={f} onChange={set}/>
          <NumberField label="최소 세대수" field="households" filters={f} onChange={set}/>
          <NumberField label="최소 세대당 주차(대)" field="parking" filters={f} step="0.01" onChange={set}/>
        </div>
      </section>
      <section className="filter-section filter-location" aria-labelledby="filter-location-title">
        <div className="filter-section-head">
          <h3 id="filter-location-title">입지</h3>
          <button type="button" className="filter-section-reset" aria-label="입지 초기화"
            onClick={() => reset("location")}>초기화</button>
        </div>
        <div className="filter-grid">
          <NumberField label="역까지 최대 직선거리(m)" field="station" filters={f} onChange={set}/>
          <label>학교급<select value={f.schoolLevel} onChange={event => set("schoolLevel", event.target.value)}>
            {SCHOOL_LEVELS.map(level => <option key={level}>{level}</option>)}</select></label>
          <NumberField label="학교까지 최대 직선거리(m)" field="school" filters={f} onChange={set}/>
        </div>
      </section>
      <section className="filter-section filter-ready" aria-label="예측 가능한 평형만">
        <label className="filter-check filter-ready-check"><input type="checkbox" checked={Boolean(f.onlyReady)}
          onChange={event => set("onlyReady", event.target.checked)}/> 예측 가능한 평형만</label>
        <button type="button" className="filter-section-reset" aria-label="예측 가능한 평형만 초기화"
          onClick={() => reset("onlyReady")}>초기화</button>
      </section>
      <details className="filter-more filter-section">
        <summary>공급 평형대</summary>
        <div className="filter-more-body">
          <BandChips label="공급 평형대" bands={PYEONG_BANDS} selected={f.pyeongBands || []}
            onToggle={key => toggle("pyeongBands", key)}/>
          <p className="filter-note" role="note">{SUPPLY_NOTE}</p>
          <button type="button" className="filter-section-reset" aria-label="공급 평형대 초기화"
            onClick={() => reset("pyeong")}>초기화</button>
        </div>
      </details>
    </div>
    <div className="filter-footer">
      {loading ? <p className="filter-loading" role="status">단지를 불러오는 중…</p>
        : needsZoom ? <p className="filter-zero" role="status">지도를 확대하거나 찾는 범위를 고르면 단지 수가 나옵니다</p>
        : total === 0 && <p className="filter-zero" role="status">조건에 맞는 단지가 없습니다</p>}
      <div className="filter-actions">
        <button type="button" className="filter-reset-all" onClick={resetAll}>전체 초기화</button>
        <button type="button" className="primary-button filter-apply" aria-busy={loading || undefined}
          onClick={close}>{needsZoom ? "목록으로" : total.toLocaleString("ko-KR") + "개 단지 보기"}</button>
      </div>
    </div>
  </form>;
}
