import React, {useEffect, useRef, useState} from "react";
import {ForecastTimeline} from "./PriceCharts";
import {areaKey, contracts, depositRisk, indicatorPercent, dashboardIndicators as jeonseIndicators, koreanAmount, kstMonth,
  loadActivities, parseDeposit, pickType, readRentals, renewalConclusion, rentalPeriods, rentalRange, rentalUrl, rentalValue,
  riskDrops, sharesForecast, smallSampleLabel} from "./rentals.mjs";

const states = {insufficient: "— 자료 부족", unavailable: "조회 실패", updating: "갱신 중"};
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

const noRows = [];
const dropText = drop => drop ? "-" + drop + "%" : "0%";

function remainderText(value) {
  if (value === 0) return "남는 금액 없음 (보증금과 같음)";
  return koreanAmount(Math.abs(value)) + (value > 0 ? " 남음" : " 부족");
}

// 2년 위험 점검: 내 보증금과 직접 고른 하락 가정을 비교한다. 입력값은 저장하거나 서버로 보내지 않는다.
function DepositCheck({type, report, sale = {}, scenario = {}, setScenario}) {
  const {rows, forecast, areaGroup, groupLabel} = sale;
  const {drop = 20} = scenario;
  const ready = depositRisk(type, null, drop);
  if (!ready) return <div className="jr-check" data-testid="risk24">
    <h3>2년 위험 점검</h3>
    <strong>자료 부족</strong>
    <p>최근 {report.months}개월 매매와 신규 전세를 비교할 거래가 부족해 계산하지 않습니다.</p>
  </div>;

  const {median} = type.jeonse;
  const text = scenario.text ?? String(Math.round(median));
  const deposit = parseDeposit(text);
  const result = depositRisk(type, deposit, drop);
  // 첫 값은 현재 시세 그대로라 비교할 뜻이 없다. 직접 입력했을 때만 재계약 문장을 보여 준다.
  const renewal = deposit == null || scenario.text == null ? null : renewalConclusion(Math.round(deposit * 105 / 100), median);
  const shared = sharesForecast(type, areaGroup);
  const range = shared && forecast?.range_24;
  const area = (type.exclusive_m2 ?? type.area) + "㎡";
  const change = patch => setScenario?.({area: areaKey(type), text: scenario.text, drop, ...patch});

  return <div className="jr-check" data-testid="risk24">
    <h3>2년 위험 점검</h3>
    <p>2년 뒤 집값이 내려가면 내 보증금을 집값으로 채울 수 있는지 계산해 봅니다.</p>
    <div className="jr-check-inputs">
      <label>내 보증금 (만원)
        <input type="text" inputMode="numeric" autoComplete="off" value={text} aria-invalid={deposit == null}
          onChange={event => change({text: event.target.value})}/>
        <output>{koreanAmount(deposit) || "\u00a0"}</output>
      </label>
      <div role="group" aria-label="하락 가정">
        <span>하락 가정 (2년 뒤)</span>
        <Toggle items={riskDrops.map(value => [value, dropText(value)])} value={drop} change={value => change({drop: value})}/>
      </div>
    </div>
    {result.smallSample && <em>{smallSampleLabel}</em>}
    {deposit == null
      ? <p className="jr-check-error" role="alert">보증금은 0보다 크고 1,000억원 이하인 숫자(만원)로 입력해 주세요. 올바르게 입력하면 다시 계산합니다.</p>
      : <div aria-live="polite">
        <dl>
          <div><dt>{dropText(drop)} 가정 시 집값</dt><dd>{koreanAmount(result.price)}</dd></div>
          <div data-tone={result.remainder < 0 ? "short" : undefined}><dt>보증금을 빼면</dt><dd>{remainderText(result.remainder)}</dd></div>
          <div><dt>보증금과 같아지는 하락률</dt>
            <dd>{result.breakEven == null ? "이미 보증금 이하" : rentalValue(-Math.round(result.breakEven * 10) / 10 || 0, "%")}</dd></div>
        </dl>
        {renewal && <p>재계약 비교 · {renewal.text}</p>}
      </div>}
    {shared ? <ForecastTimeline rows={rows || noRows} forecast={forecast} months={24}
        saleBase={result.sale} dropPrice={result.price} deposit={deposit} startMonth={report.end_date.slice(0, 7)}/>
      : <p className="jr-check-other">위에서 해당 평형을 선택하면 예측과 함께 볼 수 있습니다.</p>}
    <ul className="jr-check-notes">
      {shared && !range && <li>{forecast === undefined ? "예측값을 아직 불러오지 못해" : forecast ? "24개월 참고 범위가 없어" : "이 평형의 예측 자료가 없어"}
        {" "}{forecast ? "예측은 1년까지만" : "보증금과 하락 가정만"} 표시합니다.</li>}
      <li>하락 가정은 AI 예측이 아니라 직접 고른 계산입니다. 전용 {area}의 최근 {report.months}개월 매매 중앙값 {koreanAmount(result.sale)}({type.sale.n}건)에서 시작합니다.</li>
      {shared && <li>그래프의 실거래와 예측은 {groupLabel || "같은 평형"} 묶음 기준이라 전용 {area}만의 매매 중앙값과 다를 수 있습니다.</li>}
      {range && <li>24개월 범위는 참고용이며 과거 실측 포함률은 약 {Math.round(range.coverage_pct)}%입니다.</li>}
      <li>등기부에 먼저 잡힌 대출과 경매 비용은 빠져 있어 실제 위험은 더 클 수 있습니다.</li>
    </ul>
  </div>;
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

export function Dashboard({report, type, select, results, retry, sale, scenario, setScenario}) {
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
    </section>
    <Risk type={type} report={report}/>
    <DepositCheck {...{type, report, sale, setScenario}}
      scenario={scenario?.area === area ? scenario : {drop: scenario?.drop}}/>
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

function Results({url, area, select, retry, sale, scenario, setScenario}) {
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
  return <Dashboard {...{report, type, select, results, sale, scenario, setScenario}} retry={() => {
    loaded.current.clear();
    setResults({});
    setAttempt(n => n + 1);
  }}/>;
}

function Panel({complexId, areaGroup, initialArea, rows, forecast, groupLabel}) {
  const [months, setMonths] = useState(12);
  const [area, setArea] = useState(initialArea);
  // 보증금 입력은 조회 기간을 바꾸거나 다시 조회해도 남고, 전용면적을 바꾸면 그 면적의 첫 값으로 돌아간다.
  const [scenario, setScenario] = useState(null);
  const select = next => {
    setArea(next);
    setScenario(prev => prev && prev.area !== next ? {drop: prev.drop} : prev);
  };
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
    {url ? <Results key={url + ":" + version} {...{url, area, select, retry, scenario, setScenario}}
      sale={{rows, forecast, areaGroup, groupLabel}}/> : <p>전월세 자료 부족</p>}
  </div>;
}

export function Rentals(props) {
  return <Panel key={JSON.stringify([props.complexId, props.areaGroup, props.initialArea])} {...props}/>;
}
