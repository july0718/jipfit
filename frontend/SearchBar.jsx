import React, { useEffect, useMemo, useRef, useState } from "react";

import { inBatches } from "./staticData";
import { groupDongs, isDemolitionConfirmed, positionedComplexes } from "./mapData";
import { EMPTY_FILTERS, SCHOOL_LEVELS, activeFilters, searchComplexes, searchRegions } from "./housingAnalysis.mjs";
import { EXCLUSIVE_BANDS, PRICE_BANDS, PYEONG_BANDS, dongOf, formatEok, markerGroup, markerPyeongLabel }
  from "./display.mjs";
import { SEOUL_ALL } from "./regionBounds.mjs";

const CITY = "서울특별시";
const SEARCH_DELAY_MS = 150;
const COMPLEX_LIMIT = 20;
// Fewer name matches than this among the loaded districts starts a search of the whole city.
const ENOUGH_RESULTS = 5;

function Chips({ label, bands, selected, toggle }) {
  return <div className="chip-line" role="group" aria-label={label}>
    <span>{label}</span>
    {bands.map(band => <button key={band.key} type="button" className="chip" aria-pressed={selected.includes(band.key)}
      onClick={() => toggle(selected.includes(band.key) ? selected.filter(k => k !== band.key) : [...selected, band.key])}>
      {band.label}</button>)}
  </div>;
}

// District column, then the dongs of the district being looked at.
function RegionPicker({ districts, region, complexesOf, load, onPickDistrict, onPickDong }) {
  const [browsing, setBrowsing] = useState(region.district);
  const [error, setError] = useState("");
  const panel = useRef(null);
  const allSeoul = browsing === SEOUL_ALL;
  const complexes = allSeoul ? null : complexesOf(browsing);
  const dongs = useMemo(() => allSeoul ? [] : groupDongs(positionedComplexes(complexes)), [complexes, allSeoul]);
  const names = useMemo(() => districts.map(d => d.name).sort((a, b) => a.localeCompare(b, "ko")), [districts]);
  useEffect(() => {
    if (browsing === SEOUL_ALL) {
      setError("");
      return;
    }
    let active = true;
    setError("");
    load(browsing).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [browsing, load]);
  useEffect(() => {
    const current = panel.current.querySelector("[aria-current=true]") || panel.current.querySelector("[data-column] button");
    current?.focus({preventScroll: true});
    current?.scrollIntoView({block: "nearest"});
  }, []);

  function onKeyDown(event) {
    const column = event.target.closest("[data-column]");
    if (!column || !event.key.startsWith("Arrow")) return;
    event.preventDefault();
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      const options = [...column.querySelectorAll("button")];
      const next = options.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1);
      options[Math.max(0, Math.min(options.length - 1, next))]?.focus();
    } else {
      const other = event.key === "ArrowRight" ? "dong" : "district";
      const target = panel.current.querySelector('[data-column="' + other + '"]');
      (target.querySelector("[aria-current=true]") || target.querySelector("button"))?.focus();
    }
  }

  return <div ref={panel} className="popup region-popup" role="dialog" aria-label="지역 선택" onKeyDown={onKeyDown}>
    <div className="city-tabs" role="tablist" aria-label="시·도">
      <button type="button" role="tab" aria-selected="true">{CITY}</button></div>
    <div className="region-columns">
      <div><h3>시 · 군 · 구</h3><ul data-column="district">
        <li key={SEOUL_ALL}><button type="button" aria-current={browsing === SEOUL_ALL}
          onClick={() => { setBrowsing(SEOUL_ALL); onPickDistrict(SEOUL_ALL); }}>
          {SEOUL_ALL}{browsing === SEOUL_ALL && <span aria-hidden="true">›</span>}</button></li>
        {names.map(name => <li key={name}><button type="button" aria-current={name === browsing}
          onClick={() => { setBrowsing(name); onPickDistrict(name); }}>
          {name}{name === browsing && <span aria-hidden="true">›</span>}</button></li>)}
      </ul></div>
      <div><h3>읍 · 면 · 동</h3><ul data-column="dong">
        {allSeoul ? <li className="region-note">구를 선택하면 읍·면·동을 볼 수 있습니다.</li>
          : error ? <li className="region-note" role="alert">{error}</li>
          : !complexes ? <li className="region-note" role="status">불러오는 중</li>
          : dongs.map(item => <li key={item.dong}><button type="button"
              aria-current={browsing === region.district && item.dong === region.dong}
              onClick={() => onPickDong(browsing, item.dong, item.complexes)}>
              {item.dong}<small>{item.complexes.length}</small></button></li>)}
      </ul></div>
    </div>
  </div>;
}

function FilterMenu({ filters, setFilters }) {
  const panel = useRef(null);
  // Opened from the keyboard, the focus moves in; Tab then walks the options without closing the menu.
  useEffect(() => { panel.current?.querySelector("button, input, select")?.focus(); }, []);
  const set = (key, value) => setFilters(previous => ({...previous, [key]: value}));
  const number = (key, label, step = "1") => <label key={key}>{label}
    <input type="number" min="0" step={step} inputMode="decimal" placeholder="제한 없음" value={filters[key]}
      onChange={e => set(key, e.target.value)}/></label>;
  return <div ref={panel} className="popup filter-popup" role="dialog" aria-label="조건">
    <section><h3>평형대</h3>
      <Chips label="공급 평형대" bands={PYEONG_BANDS} selected={filters.pyeongBands} toggle={v => set("pyeongBands", v)}/>
      <Chips label="전용면적" bands={EXCLUSIVE_BANDS} selected={filters.exclusiveBands} toggle={v => set("exclusiveBands", v)}/>
      {filters.pyeongBands.length > 0 && <p className="filter-note" role="note">
        공급면적이 확인된 단지만 해당됩니다(현재 면적군의 약 4%). 평형이 확인되지 않은 단지는 전용면적 칩으로 찾아 주세요.</p>}
    </section>
    <section><h3>단지</h3>
      <Chips label="가격대" bands={PRICE_BANDS} selected={filters.priceBands} toggle={v => set("priceBands", v)}/>
      <div className="filter-grid">
        {number("yearMin", "준공연도 최소")}{number("yearMax", "준공연도 최대")}
        {number("households", "최소 세대수")}{number("parking", "최소 세대당 주차(대)", "0.01")}
        {number("station", "역까지 최대 직선거리(m)")}{number("school", "학교까지 최대 직선거리(m)")}
        <label>학교급<select value={filters.schoolLevel} onChange={e => set("schoolLevel", e.target.value)}>
          {SCHOOL_LEVELS.map(level => <option key={level}>{level}</option>)}</select></label>
        <label className="filter-check"><input type="checkbox" checked={filters.onlyReady}
          onChange={e => set("onlyReady", e.target.checked)}/> 예측 가능한 평형만</label>
      </div>
    </section>
    <button type="button" onClick={() => setFilters(EMPTY_FILTERS)}>조건 초기화</button>
  </div>;
}

function ComplexSearch({ districts, complexesOf, load, query, setQuery, open, setOpen, onFocusOpen, onPickRegion, onPickComplex }) {
  const [term, setTerm] = useState("");
  const [active, setActive] = useState(0);
  const [citywide, setCitywide] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef(null);
  useEffect(() => {
    const timer = setTimeout(() => { setTerm(query.trim()); setActive(0); }, SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [query]);

  const names = districts.map(d => d.name);
  const loaded = names.filter(name => complexesOf(name));
  // Nothing is gathered while the suggestions are closed.
  const known = open && term ? loaded.flatMap(name => complexesOf(name)).filter(c => !isDemolitionConfirmed(c)) : [];
  const found = searchComplexes(known, term);
  const suggestions = [
    ...searchRegions(names, known, term).map(item => ({...item, key: "region:" + item.district + item.dong})),
    ...found.slice(0, COMPLEX_LIMIT).map(complex => ({complex, key: complex.complex_id}))
  ];
  const searching = open && term.length >= 2;
  const needMore = searching && loaded.length < names.length && found.length < ENOUGH_RESULTS;
  useEffect(() => {
    if (!searching) setCitywide(false);
    else if (needMore) setCitywide(true);
  }, [searching, needMore]);
  useEffect(() => {
    if (!citywide) return;
    let running = true;
    setFailed(false);
    (async () => {
      const rest = names.filter(name => !complexesOf(name));
      for (let start = 0; start < rest.length && running; start += 4) {
        await inBatches(rest.slice(start, start + 4), load).catch(() => { if (running) setFailed(true); });
      }
    })();
    return () => { running = false; };
  }, [citywide]);

  function pick(item) {
    if (!item) return;
    setOpen(false);
    input.current.blur();
    if (item.complex) {
      setQuery(item.complex.name);
      onPickComplex(item.complex);
    } else {
      setQuery("");
      onPickRegion(item.district, item.dong);
    }
  }
  function onKeyDown(event) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      setActive(n => Math.max(0, Math.min(suggestions.length - 1, n + (event.key === "ArrowDown" ? 1 : -1))));
    }
  }
  function submit(event) {
    event.preventDefault();
    if (open) pick(suggestions[active]);
    else setOpen(true);
  }
  const shown = open && term !== "";
  const activeId = shown && suggestions[active] ? "search-option-" + active : undefined;
  useEffect(() => { if (activeId) document.getElementById(activeId)?.scrollIntoView({block: "nearest"}); }, [activeId]);

  return <form className="search-field" role="search" onSubmit={submit}>
    <span className="search-kind">단지</span>
    <input ref={input} type="search" value={query} placeholder="단지명을 입력하세요" aria-label="단지명 검색"
      role="combobox" aria-expanded={shown} aria-controls="search-suggestions" aria-activedescendant={activeId}
      autoComplete="off" onChange={e => { setQuery(e.target.value); setOpen(true); }} onFocus={onFocusOpen}
      onKeyDown={onKeyDown}/>
    <button type="submit" className="search-submit" aria-label="검색">
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/>
        <path d="M15.5 15.5 21 21"/></svg></button>
    {shown && <div className="popup suggest-popup">
      {citywide && loaded.length < names.length &&
        <p role="status">서울 전체 검색 중 ({loaded.length}/{names.length})</p>}
      {failed && <p role="alert">일부 구를 불러오지 못해 결과가 빠졌을 수 있습니다.</p>}
      <ul id="search-suggestions" role="listbox" aria-label="검색 제안">
        {suggestions.map((item, i) => {
          const group = item.complex && markerGroup(item.complex.groups);
          return <li key={item.key} id={"search-option-" + i} role="option" aria-selected={i === active}
            onMouseDown={e => e.preventDefault()} onClick={() => pick(item)}>
            {item.complex ? <><b>{item.complex.name}</b><span>{dongOf(item.complex.complex_id)}</span>
                <span>{group ? formatEok(group.marker_price_manwon) + " · " + markerPyeongLabel(group) : "거래가 미상"}</span></>
              : <><em>지역</em><b>{item.district}{item.dong && " " + item.dong}</b></>}
          </li>;
        })}
      </ul>
      {!suggestions.length && !needMore && <p>일치하는 지역이나 단지가 없습니다.</p>}
    </div>}
  </form>;
}

export default function SearchBar({ districts, region, complexesOf, load, filters, setFilters, onPickDistrict,
  onPickDong, onPickComplex }) {
  const [menu, setMenu] = useState("");
  const [query, setQuery] = useState("");
  const root = useRef(null);
  const chips = activeFilters(filters);
  const complexCount = chips.filter(c => c.group === "complex").length;
  const sizeCount = chips.length - complexCount;
  useEffect(() => {
    if (!menu) return;
    const outside = event => { if (!root.current.contains(event.target)) setMenu(""); };
    document.addEventListener("pointerdown", outside, true);
    return () => document.removeEventListener("pointerdown", outside, true);
  }, [menu]);
  function onKeyDown(event) {
    if (event.key !== "Escape" || !menu) return;
    event.preventDefault();
    root.current.querySelector('[data-menu="' + menu + '"]')?.focus();
    setMenu("");
  }
  const toggle = name => setMenu(current => current === name ? "" : name);
  const pickRegion = (district, dong) => dong ? onPickDong(district, dong) : onPickDistrict(district);

  return <div ref={root} className="search-bar" onKeyDown={onKeyDown}
    onBlur={e => { if (e.relatedTarget && !root.current.contains(e.relatedTarget)) setMenu(""); }}>
    <div className="bar">
      <button type="button" className="bar-region" data-menu="region" aria-haspopup="dialog"
        aria-expanded={menu === "region"} aria-label={"지역 선택, 현재 " + region.district + " " + region.dong}
        disabled={!districts.length} onClick={() => toggle("region")}>
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M12 2a7 7 0 0 0-7 7c0 5 7 13 7 13s7-8 7-13a7 7 0 0 0-7-7Zm0 9.5a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5Z"/></svg>
        <span className="wide">{region.district === SEOUL_ALL ? "" : CITY + " "}</span><span>{region.district}</span>
        {region.dong && <span className="wide"> {region.dong}</span>}<i aria-hidden="true">▾</i>
      </button>
      <button type="button" className="bar-filter" data-menu="filter" aria-haspopup="dialog"
        aria-expanded={menu === "filter"} onClick={() => toggle("filter")}>
        <span className="wide">단지 <b className={complexCount ? "on" : ""}>{complexCount}</b> / 평형대{" "}
          <b className={sizeCount ? "on" : ""}>{sizeCount}</b></span>
        <span className="narrow">필터 <b className={chips.length ? "on" : ""}>{chips.length}</b></span>
        <i aria-hidden="true">▾</i>
      </button>
      <ComplexSearch districts={districts} complexesOf={complexesOf} load={load} query={query} setQuery={setQuery}
        open={menu === "search"} setOpen={value => setMenu(current => value ? "search" : current === "search" ? "" : current)}
        onFocusOpen={() => setMenu(current => current || "search")}
        onPickRegion={pickRegion} onPickComplex={onPickComplex}/>
    </div>
    {menu === "region" && <RegionPicker districts={districts} region={region} complexesOf={complexesOf} load={load}
      onPickDistrict={onPickDistrict} onPickDong={(district, dong) => { setMenu(""); onPickDong(district, dong); }}/>}
    {menu === "filter" && <FilterMenu filters={filters} setFilters={setFilters}/>}
    {chips.length > 0 && !menu && <div className="applied-chips" aria-label="켠 조건">
      {chips.map(chip => <button key={chip.key} type="button" className="chip" aria-label={chip.label + " 조건 해제"}
        onClick={() => setFilters(chip.clear)}>{chip.label} <span aria-hidden="true">×</span></button>)}
      <button type="button" className="chip reset" onClick={() => setFilters(EMPTY_FILTERS)}>초기화</button>
    </div>}
  </div>;
}
