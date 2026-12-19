import React, { useEffect, useRef, useState } from "react";

import { DEFAULT_SORT, HORIZONS, activeHorizons, districtRows, formatCount, formatPercent, formatPp,
  hasLiveResults, liveStatus, nextSort, PERFORMANCE_SUMMARY_NOTE, readReport, sortRows, summaryRows, trendChart,
  trendTable, intervalValues, priceRows } from "./performance.mjs";

const COLORS = {3: "#087e74", 6: "#994b19", 12: "#5952a4"};
const METRICS = [
  ["scored", "채점 표본", formatCount],
  ["mae_pp", "MAE", formatPp],
  ["bias_pp", "Bias", formatPp],
  ["direction_pct", "방향 적중률", formatPercent]
];
const SUMMARY = [...METRICS, ["coverage_pct", "채점 가능 비율", formatPercent],
  ["interval80_coverage_pct", "80% 구간 포함률", value => value == null ? "자료 부족" : formatPercent(value)],
  ["interval80_n", "구간 N", formatCount], ["flat_mae_pp", "비교: 가격 그대로 MAE", formatPp]];

function ModelVersion({ sha }) {
  return typeof sha === "string" && sha ? <code title={sha}>{sha.slice(0, 12)}</code> : "자료 부족";
}

function PriceSummary({ source, official = false }) {
  const title = official ? "과거 공식 검증분" : "실서비스 확정분";
  return <section className="performance-price">
    <h3>{title}</h3>
    <table aria-label={title + " 가격 오차율"}>
      <thead><tr><th>만기</th><th>평균<br/>MAPE</th><th>중앙값<br/>MedAPE</th><th>유효 N</th></tr></thead>
      <tbody>{priceRows(source, official).map(row =>
        <React.Fragment key={[row.horizon, row.model, row.start, row.end, row.asOf].join("/")}>
          <tr className="price-values"><th scope="row">{row.horizon}개월</th>
            <td>{row.mean}</td><td>{row.median}</td><td>{row.count}</td></tr>
          <tr className="price-source"><td colSpan="4">
            <span>기준월 {row.start && row.end ? row.start + "~" + row.end : "자료 부족"}</span>
            <span>평가 기준 {row.asOf || "자료 부족"}</span>
            <span>모델 <ModelVersion sha={row.model}/></span>
          </td></tr>
        </React.Fragment>)}</tbody>
    </table>
    <p>가격 오차율 = |예측가 − 실현가| ÷ 실현가 × 100. MAPE는 평균, MedAPE는 중앙값이며 낮을수록 가격 차이가 작습니다.</p>
  </section>;
}

const Scroll = ({ label, children }) =>
  <div className="performance-scroll" role="region" aria-label={label} tabIndex="0">{children}</div>;

const period = run => run.test_start && run.test_end ? run.test_start + "~" + run.test_end : "자료 부족";

function MetricTable({ caption, rows, showModel = false }) {
  const hasDrift = rows.some(row => row.drift_mae_pp != null);
  const columns = hasDrift ? [...SUMMARY, ["drift_mae_pp", "비교: 명목 추세 MAE", formatPp]] : SUMMARY;
  return <Scroll label={caption}><table><caption>{caption}</caption>
    <thead><tr><th>기간</th>{showModel && <th>모델</th>}{columns.map(([key, label]) => <th key={key}>{label}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.horizon + (row.model_sha256 || "")}>
      <th scope="row">{row.horizon >= 12 && row.horizon % 12 === 0 ? (row.horizon / 12) + "년" : row.horizon + "개월"}</th>
      {showModel && <td><ModelVersion sha={row.model_sha256}/></td>}
      {columns.map(([key, , format]) => <td key={key}>{format(row[key])}</td>)}
    </tr>)}</tbody></table></Scroll>;
}

function Trend({ trend }) {
  if (!trend) return <p>기준월별 추세는 확장 기간 평가 결과를 가져오면 표시합니다.</p>;
  const chart = trendChart(trend.by_month);
  if (!chart) return <p>기준월별 추세에 표시할 값이 없습니다.</p>;
  return <figure className="price-chart">
    <figcaption>기준월별 MAE (%p) · 기준월 {period(trend)}</figcaption>
    <svg viewBox={"0 0 " + chart.width + " " + chart.height} role="img" aria-label="기준월별 3·6·12개월 예측의 MAE 추세">
      {chart.yTicks.map(tick => <g key={tick.value}>
        <line x1={chart.left} x2={chart.width - chart.right} y1={tick.y} y2={tick.y} stroke="#d5dfdd"/>
        <text x={chart.left - 6} y={tick.y + 4} textAnchor="end">{tick.value}</text>
      </g>)}
      {chart.xTicks.map(tick =>
        <text key={tick.month} x={tick.x} y={chart.height - 8} textAnchor="middle">{tick.month}</text>)}
      {chart.series.map(({ horizon, points, segments }) => <g key={horizon} fill={COLORS[horizon]}>
        {segments.map(([from, to]) =>
          <line key={to.month} x1={from.x} y1={from.y} x2={to.x} y2={to.y} stroke={COLORS[horizon]} strokeWidth="2"/>)}
        {points.map(point => <circle key={point.month} cx={point.x} cy={point.y} r="3">
          <title>{point.month} · {horizon}개월 · MAE {formatPp(point.value)}</title>
        </circle>)}
      </g>)}
    </svg>
    <ul className="comparison-legend">{HORIZONS.map(h =>
      <li key={h}><span style={{ background: COLORS[h] }}/>{h}개월 예측</li>)}</ul>
    <details><summary>표로 보기</summary>
      <Scroll label="기준월별 MAE 표"><table>
        <thead><tr><th>기준월</th>{HORIZONS.map(h => <th key={h}>{h}개월 MAE</th>)}</tr></thead>
        <tbody>{trendTable(trend.by_month).map(row => <tr key={row.month}><th scope="row">{row.month}</th>
          {row.values.map((value, i) => <td key={HORIZONS[i]}>{formatPp(value)}</td>)}</tr>)}</tbody>
      </table></Scroll>
    </details>
  </figure>;
}

function Districts({ rows }) {
  const horizons = activeHorizons(rows);
  const [horizon, setHorizon] = useState(3);
  const [sort, setSort] = useState(DEFAULT_SORT);
  const header = (key, label) =>
    <th key={key} aria-sort={sort.key !== key ? "none" : sort.ascending ? "ascending" : "descending"}>
      <button onClick={() => setSort(current => nextSort(current, key))}>
        {label}{sort.key === key && <span aria-hidden="true">{sort.ascending ? " ▲" : " ▼"}</span>}</button></th>;
  return <>
    <label>예측 기간<select value={horizon} onChange={e => setHorizon(Number(e.target.value))}>
      {horizons.map(h => <option key={h} value={h}>{h >= 12 && h % 12 === 0 ? (h / 12) + "년" : h + "개월"}</option>)}</select></label>
    <Scroll label="구별 과거 검증 표"><table>
      <thead><tr>{header("name", "구")}{METRICS.map(([key, label]) => header(key, key === "scored" ? "표본" : label))}</tr></thead>
      <tbody>{sortRows(districtRows(rows, horizon), sort).map(row => <tr key={row.district}>
        <th scope="row">{row.name}</th>
        {METRICS.map(([key, , format]) => <td key={key}>{format(row[key])}</td>)}
      </tr>)}</tbody>
    </table></Scroll>
  </>;
}

function Live({ live }) {
  const severalModels = new Set(live.by_horizon.map(row => row.model_sha256)).size > 1;
  return <>
    <p>{liveStatus(live)}</p>
    {hasLiveResults(live) && <MetricTable caption="실시간 추적 결과"
      rows={live.by_horizon.map(row => ({...row, ...intervalValues(row)}))} showModel={severalModels}/>}
  </>;
}

function Definitions({ indexed }) {
  return <details className="performance-terms"><summary>정의</summary><dl>
    <dt>MAE</dt><dd>예측 상승률과 실제 상승률의 차이(절댓값)의 평균입니다. 작을수록 정확합니다.</dd>
    <dt>Bias</dt><dd>예측 상승률 − 실제 상승률의 평균입니다. 음수는 실제보다 낮게 예측했다는 뜻입니다.</dd>
    <dt>방향 적중률</dt><dd>예측과 실제의 상승·하락 방향이 같은 비율입니다.</dd>
    <dt>채점 가능 비율</dt><dd>예측 대상 중 결과 기간에 거래가 있어 채점한 비율입니다.</dd>
    <dt>80% 구간 포함률</dt><dd>예측 당시의 하한·상한과 실현값이 모두 확인된 표본(구간 N) 중 실현값이 양 끝을 포함한 구간 안에 든 비율입니다.</dd>
    <dt>비교: 가격 그대로</dt><dd>가격이 변하지 않는다(상승률 0%)고 본 단순 기준의 오차입니다.</dd>
    <dt>결과 확정</dt><dd>실제값은 목표 월과 그 앞 2개월의 월별 ㎡당 거래가 중앙값의 중앙값입니다. 신고 지연을 감안해
      목표 월에서 2개월이 지난 뒤(기준월 + 예측 기간 + 2개월) 채점합니다.</dd>
    <dt>지수 보정 (현재 {indexed ? "켜짐" : "꺼짐"})</dt><dd>켜져 있을 때 기록한 실시간 추적의 예측 상승률은 사이트에 공개한
      예상가를 지수 보정 전의 거래 기준가격과 비교한 값입니다. 따라서 공개한 예상가가 실제 거래가에서 얼마나 벗어났는지를
      재며, 단지 화면의 ‘기준가 대비’ 상승률과 다를 수 있습니다. 꺼져 있을 때의 기록은 과거 검증과 같은 방식입니다.</dd>
  </dl></details>;
}

function Report({ report }) {
  const { backtest: { official, trend }, live, current_model: model, range_24: range } = report;
  return <>
    <PriceSummary source={live}/>
    <PriceSummary source={official} official/>
    <h3>24개월 예측 범위 검증</h3>
    {range?.status === "available" ? <>
      <p>목표 포함률 80% · 과거 검증 {formatCount(range.validation_n)}건 중 실제 가격이 범위에 든 비율은 {formatPercent(range.validation_coverage_pct)}입니다.
        목표 월까지 6개월간의 거래를 기준으로 합니다.</p>
      <details><summary>검증 회차별 포함률</summary>
        <ul>{range.folds.map(row => <li key={row.fold}>{row.fold} · {formatPercent(row.coverage_pct)} ({formatCount(row.n)}건)</li>)}</ul>
      </details>
    </> : <p>24개월 예측 범위는 검증 중입니다.</p>}
    <h3>기간별 요약</h3>
    <p>과거 검증 모델의 학습 기준은 {official?.model_cutoff || "자료 부족"}입니다.
      현재 모델(학습 기준 {model.cutoff || "자료 부족"})의 성능은 아래 ‘실시간 추적’에 쌓입니다.</p>
    <p className="performance-summary-note">{PERFORMANCE_SUMMARY_NOTE}</p>
    {official ? <MetricTable rows={summaryRows(official.by_horizon)}
        caption={"과거 검증 · 기준월 " + period(official)}/>
      : <p>과거 검증 결과가 아직 없습니다.</p>}
    <h3>기준월별 추세</h3>
    <Trend trend={trend}/>
    <h3>구별 결과</h3>
    {official ? <Districts rows={official.by_district}/> : <p>과거 검증 결과가 아직 없습니다.</p>}
    <h3>실시간 추적</h3>
    <Live live={live}/>
    <Definitions indexed={model.indexed_reference}/>
  </>;
}

export default function Performance({ close }) {
  const dialog = useRef(null);
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    readReport(controller.signal)
      .then(result => { if (!controller.signal.aborted) setReport(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [attempt]);
  return <dialog ref={dialog} className="performance-dialog" aria-labelledby="performance-title" onClose={close}>
    <div className="compare-heading"><h2 id="performance-title">예측 성능</h2><button onClick={() => dialog.current.close()}>닫기</button></div>
    {error ? <p role="alert">{error} <button onClick={() => setAttempt(n => n + 1)}>다시 시도</button></p>
      : report ? <Report report={report}/>
      : <p role="status">예측 성능을 불러오는 중입니다.</p>}
  </dialog>;
}
