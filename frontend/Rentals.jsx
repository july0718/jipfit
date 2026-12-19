import React, {useEffect, useRef, useState} from "react";
import {areaKey, contracts, indicatorPercent, dashboardIndicators as jeonseIndicators, kstMonth, loadActivities, pickType,
  readRentals, rentalPeriods, rentalRange, rentalUrl, rentalValue} from "./rentals.mjs";

const states = {insufficient: "— 자료 부족", unavailable: "조회 실패", updating: "갱신 중"};
// JP8 remains unregistered. No loader or customer-facing placeholder is mounted.
const ENABLE_JP8_PUBLIC = false;
const PriceRange = null;
function Grade({result, main}) {
  return <span className="jr-grade" data-testid={main ? "grade" : undefined} data-grade={result?.grade}>
    {result?.grade ?? states[result?.status] ?? "조회 중"}
  </span>;
}

function Toggle({items, value, change}) {
  return <div className="jr-toggle">{items.map(([key, label]) =>
    <button key={key} type="button" aria-pressed={key === value} onClick={() => change(key)}>{label}</button>)}</div>;
}

function Risk({type, report}) {
  const {sale, jeonse, jeonse_change: change} = type;
  const {ratio, ratioLabel, gap, changeLabel, changeText} = jeonseIndicators(type);
  return <section data-testid="risk">
    <h3>전세 가격 참고 지표</h3>
    <p>{report.start_date} ~ {report.end_date} · 신규 전세 중앙값 {rentalValue(jeonse.median)} ({jeonse.n}건)</p>
    <div className="jr-grid">
      <div><h4>전세가율</h4><strong>{indicatorPercent(ratio)}</strong>
        {ratioLabel && <em>{ratioLabel}</em>}
        <p>매매 중앙값 {rentalValue(sale.median)} ({sale.n}건)<br/>매매와 전세 차이 {rentalValue(gap)}</p>
        <small>최근 계약월 차이가 6개월 이내일 때 비교합니다. 70% 이상 주의, 80% 이상 높음</small>
      </div>
      <div><h4>2년 전 대비 역전세 압력</h4><strong>{changeText}</strong>
        {changeLabel && <em>{changeLabel}</em>}
        <p>과거 전세 중앙값 {rentalValue(change?.previous_median_manwon)} ({change?.previous_n ?? "—"}건)<br/>
          {report.history_start_date} ~ {report.history_end_date}</p>
        <small>5% 이상 하락 시 주의, 10% 이상 하락 시 역전세 압력 높음</small>
      </div>
    </div>
    <aside>계약 전 등기부등본과 전세보증금 반환보증보험 가입 가능 여부를 꼭 확인하세요.</aside>
  </section>;
}

function History({type}) {
  const [rental, setRental] = useState("jeonse");
  const [kind, setKind] = useState("new");
  const rows = contracts(type, rental, kind);
  const {monthly, conversion: c} = type;
  return <div data-testid="contracts">
    <h4>최근 계약 내역 · {type.exclusive_m2 ?? type.area}㎡</h4>
    <div className="jr-row">
      <Toggle items={[["jeonse","순수전세"],["monthly","월세"]]} value={rental} change={setRental}/>
      <Toggle items={[["new","신규"],["renewal","갱신"]]} value={kind} change={setKind}/>
    </div>
    {rows.length ? <ul>{rows.map((r, i) => <li key={i} data-kind={r.contract_kind} data-rental={r.rental_type}>
      <span>{r.month} · {r.floor == null ? "층 미상" : r.floor + "층"} · {kind === "new" ? "신규" : "갱신"}</span>
      <b>보증금 {rentalValue(r.deposit_manwon)}{rental === "monthly" && " · 월세 " + rentalValue(r.monthly_rent_manwon)}</b>
    </li>)}</ul> : <p>조건에 맞는 계약이 없습니다.</p>}
    {rental === "monthly" && kind === "new" && <details>
      <summary>신규 월세 {monthly.n}건 · 보증금별 월세와 연 전환율</summary>
      <p>보증금 구간별 월세 최소 / 중앙 / 최대</p>
      {monthly.bands.map(b => <p key={b.lower}>{rentalValue(b.lower)} 이상 {rentalValue(b.upper)} 미만 ({b.n}건) · {rentalRange(b)}</p>)}
      <p>참고 전환율 (연) {rentalValue(c.status === "ok" && c.jeonse_n >= 3 && c.monthly_n > 0 ? c.rate_pct : null, "%")}
        {" "}· 신규 전세 {c.jeonse_n}건 · 비교 가능한 신규 월세 {c.monthly_n}건</p><small>{c.formula}</small>
    </details>}
  </div>;
}

function forecast(type, results) {
  return type.exclusive_m2 == null ? {status: "insufficient"} : results[type.exclusive_m2];
}

export function Dashboard({report, type, select, results, retry}) {
  const area = areaKey(type);
  const result = forecast(type, results);
  return <>
    <section data-testid="outlook">
      <div className="jr-row"><h3>AI 전세 거래 전망</h3>
        <select aria-label="전용면적" value={area} onChange={e => select(e.target.value)}>
          {report.types.map(t => <option key={areaKey(t)} value={areaKey(t)}>{t.exclusive_m2 ?? t.area}㎡</option>)}
        </select>
      </div>
      <div className="jr-hero" aria-live="polite">
        <h4>향후 3개월 신규 전세 거래 전망</h4>
        <Grade result={result} main/>
        {result?.status === "ok" && <p>{result.start} ~ {result.end} · 기준월 {result.origin} · 자료 기준월 {result.through}</p>}
        <small>서울 전체 상대평가 · 공시 시차 2개월</small>
        {["unavailable","updating"].includes(result?.status) && <button type="button" onClick={retry}>다시 조회</button>}
      </div>
      {result?.warning && <aside data-testid="warning">{result.warning} 전망용 집계는 {result.through}까지의 12개월로, 아래 실거래 조회 기간과 다를 수 있습니다.</aside>}
      <p>신규 전세 계약이 한 건 이상 관측될 가능성을 서울 내 다른 단지·면적과 비교했습니다. 매물 수나 원하는 가격의 계약을 보장하지 않습니다.</p>
      <h4>최근 {report.months}개월 신규 순수전세 실거래 범위 · {type.jeonse.n}건</h4>
      <strong>{rentalRange(type.jeonse)}</strong> <small>최소 / 중앙 / 최대</small>
      {ENABLE_JP8_PUBLIC && PriceRange && <PriceRange type={type}/>}
    </section>
    <Risk type={type} report={report}/>
    <section>
      <h3>단지 전체 면적 비교</h3>
      <p>최근 {report.months}개월 신규 순수전세 중앙값 기준 · 면적을 선택하면 상세 내역이 바뀝니다.</p>
      <div className="jr-scroll"><table data-testid="comparison" aria-label="전용면적별 실거래와 전망">
        <thead><tr>{["전용면적","최근 신규 전세가","전세가율","최근 신규 건수","AI 거래 전망"].map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{report.types.map(t => <tr key={areaKey(t)} data-selected={area === areaKey(t)} onClick={() => select(areaKey(t))}>
          <th scope="row"><button type="button" aria-pressed={area === areaKey(t)}>{t.exclusive_m2 ?? t.area}㎡</button></th>
          <td>{rentalValue(t.jeonse.median)}</td><td>{indicatorPercent(jeonseIndicators(t).ratio)}</td>
          <td>{t.jeonse.n}건</td><td><Grade result={forecast(t, results)}/></td>
        </tr>)}</tbody>
      </table></div>
      <History type={type}/>
    </section>
  </>;
}

function Results({url, area, select, retry}) {
  const [report, setReport] = useState(null);
  const [results, setResults] = useState({});
  const [attempt, setAttempt] = useState(0);
  const loaded = useRef(new Set());
  const type = report && pickType(report.types, area, report.area_group);


  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    readRentals(url, signal, true).then(data => {
      if (!signal.aborted) setReport(data);
    }).catch(() => { if (!signal.aborted) setReport(false); });
    return () => controller.abort();
  }, [url]);
  useEffect(() => {
    if (!type) return;
    const controller = new AbortController();
    const pending = report.types.map(t => t.exclusive_m2).filter(key => !loaded.current.has(key));
    loadActivities(report.complex_id, pending, type.exclusive_m2,
      controller.signal, (key, result) => {
        loaded.current.add(key);
        setResults(prev => ({...prev, [key]: result}));
      });
    return () => controller.abort();
  }, [report, type, attempt]);
  if (report === false) return <p>전월세 조회 실패 <button type="button" onClick={retry}>다시 조회</button></p>;
  if (!report) return <p role="status">실거래 조회 중…</p>;
  if (!report.types.length) return <p>전월세 자료 부족</p>;
  if (!type) return <section>
    <Grade main result={{status:"insufficient"}}/>
    <p>해당 전용면적의 자료가 없습니다. 전용면적을 선택하세요.</p>
    <select aria-label="전용면적" value="" onChange={e => select(e.target.value)}>
      <option value="" disabled>전용면적 선택</option>
      {report.types.map(t => <option key={areaKey(t)} value={areaKey(t)}>{t.exclusive_m2 ?? t.area}㎡</option>)}
    </select>
  </section>;
  return <Dashboard {...{report, type, select, results}} retry={() => {
    loaded.current.clear();
    setResults({});
    setAttempt(n => n + 1);
  }}/>;
}

function Panel({complexId, areaGroup, initialArea}) {
  const [months, setMonths] = useState(12);
  const [area, select] = useState(initialArea);
  const [version, setVersion] = useState(0);
  const retry = () => setVersion(n => n + 1);
  const url = rentalUrl(complexId, areaGroup, months);
  useEffect(() => {
    const origin = kstMonth();
    const timer = setInterval(() => { if (kstMonth() !== origin) retry(); }, 1000);
    const resume = () => { if (!document.hidden) retry(); };
    document.addEventListener("visibilitychange", resume);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [version]);
  return <div className="jr">
    <div className="jr-row"><h2>전월세 현황</h2>
      <Toggle items={rentalPeriods.map(n => [n,n+"개월"])} value={months} change={setMonths}/>
    </div>
    {url ? <Results key={url + ":" + version} {...{url, area, select, retry}}/> : <p>전월세 자료 부족</p>}
  </div>;
}

export function Rentals(props) {
  return <Panel key={JSON.stringify([props.complexId, props.areaGroup, props.initialArea])} {...props}/>;
}
