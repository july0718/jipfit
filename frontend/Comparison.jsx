import React, { useEffect, useMemo, useRef, useState } from "react";

import { ComparisonChart, ComparisonPoint, colors } from "./PriceCharts";
import {
  RADAR_AXES, SCHOOL_LEVELS, bestIndexes, priceDistribution, radarDrawable, radarPoint, radarValues, recentTradeCount, schoolAt,
  tradesWithinYears
} from "./housingAnalysis.mjs";
import { formatPp, pastError, readReportOnce } from "./performance.mjs";
import { readTrades } from "./staticData";
import { facilityFields, readApi, readForecast } from "./ComplexDetail";
import { isPublicMonth, sanitizeForecast } from "./publicForecast.mjs";
import {
  BASE_LABEL, MEDIUM_CONFIDENCE_BADGE, ONE_YEAR_FORECAST_CAUTION, TRADE_LABEL, changeClass, formatChange, formatEok, formatWon,
  groupPyeongLabel, hasOneYearForecast, horizonLabel, isMediumConfidence, isOneYearHorizon, tradePyeongLabel
} from "./display.mjs";
import { hint } from "./HoverHint";

// The fixed summary may name one forecast basis only when every compared complex has a forecast.
// While loading, after an error, or when a candidate has no forecast, the basis sentence is left out.
export function comparisonBasisLabel(columns) {
  const asOf = columns.map(column => column.data?.forecast?.as_of);
  if (!asOf.length || asOf.some(month => typeof month !== "string" || !month)) return null;
  return new Set(asOf).size === 1 ? "예측 기준 " + asOf[0] : "단지별 기준월 다름";
}

export function comparisonSummaryText(columns, months) {
  return [`예측 기간 ${horizonLabel(months)}`, comparisonBasisLabel(columns), "단지별 선택 면적",
    "최근 실거래는 한 건 기준"].filter(Boolean).join(" · ");
}

export const AREA_DIFFERENCE_LIMIT = 10;
// Only the selected representative areas count. A gap of exactly 10㎡ is not "more than 10㎡".
export function areasDifferBeyond(items, limit = AREA_DIFFERENCE_LIMIT) {
  const areas = items.map(item => Number(item?.representative_area))
    .filter(area => Number.isFinite(area) && area > 0);
  return areas.length > 1 && Math.max(...areas) - Math.min(...areas) > limit + 1e-9;
}

// The basis line under the top row: the forecast period, one basis month, the area rule and, when it
// holds, the sentence about areas that differ. The period itself is chosen with the buttons in the top row.
export function CompareToolbar({ columns, months }) {
  const areaNotice = areasDifferBeyond(columns.map(column => column.item));
  return <div className="compare-toolbar">
    <p className="compare-summary">{comparisonSummaryText(columns, months)}</p>
    {areaNotice && <p className="compare-area-note" role="note">면적이 다른 단지를 비교하고 있습니다.</p>}
  </div>;
}

// One fixed card per complex: number and colour, name, area, recent trade → forecast and the change from the
// forecast basis. Numbers follow the compared order, the same 1..4 the map pins use.
export function CompareCard({ item, number, data, months, retry, remove, active = null, setFocus = () => {} }) {
  const prediction = data?.forecast?.forecasts.find(f => f.months === months);
  const dim = active != null && active !== number - 1;
  return <article className={"compare-card" + (active === number - 1 ? " active" : "") + (dim ? " dim" : "")}
    style={{"--series": seriesColor(number - 1)}} onMouseEnter={() => setFocus(number - 1)} onMouseLeave={() => setFocus(null)}
    onClick={() => setFocus(active === number - 1 ? null : number - 1)}>
    <div className="compare-card-head">
      <h4><span className="series-number" style={{background: seriesColor(number - 1)}}>{number}</span> <span className="compare-card-name">{item.name}</span></h4>
      <button type="button" className="compare-card-remove" aria-label={item.name + " 비교에서 빼기"}
        onClick={event => {event.stopPropagation(); remove(item);}}>×</button>
    </div>
    <p className="compare-card-area">{groupPyeongLabel(item)}</p>
    {!data ? <p className="compare-card-state" role="status">불러오는 중이에요.</p>
      : data.error ? <p className="compare-card-state" role="alert">불러오지 못했어요. <button type="button" onClick={event => {event.stopPropagation(); retry();}}>다시 조회</button></p> : <>
      <p className="compare-card-path"><span>{TRADE_LABEL} <b>{data.latest ? formatEok(data.latest.price_manwon) : "거래 없음"}</b></span>
        <span><span aria-hidden="true">→ </span>{horizonLabel(months)} 후 예측가 <b>{prediction ? formatEok(prediction.price_manwon) : "예측 없음"}</b></span></p>
      <p className="compare-card-change">{prediction
        ? <>{BASE_LABEL} 대비 <strong className={changeClass(prediction.return_percent)}>{formatChange(prediction.return_percent)}</strong></>
        : "이 기간의 예측 없음"}
        {isMediumConfidence(data.forecast) && <small className="compare-card-badge"> · {MEDIUM_CONFIDENCE_BADGE}</small>}</p>
    </>}
    <span className="compare-card-short" aria-hidden="true">{prediction ? formatChange(prediction.return_percent) : "—"}</span>
  </article>;
}

// ---- 한눈에: the radar, the price positions and the price distribution ----
const seriesColor = index => colors[index % colors.length];
const seriesName = (column, index) => <><span className="series-number" style={{background: seriesColor(index)}}>{index + 1}</span> {column.item.name}</>;
const columnState = column => column.data?.error ? "error" : column.data ? "ready" : "loading";
const stateText = column => columnState(column) === "error" ? "자료를 불러오지 못했어요" : "조회 중";

// Axis values of one complex; null until its trades are known.
export function columnRadar(column, today = new Date()) {
  if (columnState(column) !== "ready") return null;
  const {item, data} = column;
  return radarValues({built: item.built === undefined ? data.detail?.built : item.built, facilities: item.facilities,
    tradeCount: recentTradeCount(data.trades, today)}, today);
}

const RADAR_CENTER = [160, 135], RADAR_RADIUS = 92, RADAR_DASHES = [undefined, "7 4", "2 3", "9 3 2 3"];
const RADAR_LABEL_SPOT = [[0, -11, "middle"], [11, 4, "start"], [10, 14, "start"], [-10, 14, "end"], [-11, 4, "end"]];

// Five fixed 0~10 axes. A complex without a value on an axis has no point there, and with fewer than
// three values no shape. No total, rank or recommendation is made.
export function RadarChart({ columns, today = new Date(), focus = null, setFocus = () => {} }) {
  const values = columns.map(column => columnRadar(column, today));
  const [cx, cy] = RADAR_CENTER, count = RADAR_AXES.length;
  const ring = level => RADAR_AXES.map((_, i) => radarPoint(i, count, level, cx, cy, RADAR_RADIUS).map(n => n.toFixed(1)).join(",")).join(" ");
  return <div className="radar-block">
    <div className="radar-figure">
      <svg viewBox="0 0 320 240" role="img" aria-label="다섯 가지 입지 항목을 정해진 0~10 기준으로 환산한 오각형">
        {[2.5, 5, 7.5, 10].map(level => <polygon key={level} points={ring(level)} fill="none" className="radar-ring"/>)}
        {RADAR_AXES.map((axis, i) => {
          const [x, y] = radarPoint(i, count, 10, cx, cy, RADAR_RADIUS);
          const [dx, dy, anchor] = RADAR_LABEL_SPOT[i];
          return <g key={axis.key}><line x1={cx} y1={cy} x2={x.toFixed(1)} y2={y.toFixed(1)} className="radar-ring"/>
            <text x={(x + dx).toFixed(1)} y={(y + dy).toFixed(1)} textAnchor={anchor} fontSize="12" className="radar-axis-label">{axis.label}</text></g>;
        })}
        {columns.map((column, i) => {
          const rows = values[i];
          if (!rows || !radarDrawable(rows)) return null;
          const dim = focus != null && focus !== i, color = seriesColor(i);
          const scored = rows.map((row, axis) => ({row, axis})).filter(({row}) => row.score != null);
          const points = scored.map(({row, axis}) => radarPoint(axis, count, row.score, cx, cy, RADAR_RADIUS));
          return <g key={column.item.complex_id} className="radar-shape" opacity={dim ? 0.2 : 1}>
            <polygon points={points.map(p => p.map(n => n.toFixed(1)).join(",")).join(" ")} fill={color}
              fillOpacity={focus === i ? 0.22 : 0.1} stroke={color} strokeWidth={focus === i ? 3 : 2} strokeDasharray={RADAR_DASHES[i % 4]}/>
            {scored.map(({row, axis}, j) => <g key={row.key} {...hint({title: column.item.name, rows: [[RADAR_AXES[axis].label, row.text]]})}>
              <circle cx={points[j][0]} cy={points[j][1]} r="8" fill="transparent"/>
              <ComparisonPoint index={i} x={points[j][0]} y={points[j][1]} r={3.6} color={color}/></g>)}
          </g>;
        })}
      </svg>
      <ul className="radar-legend" aria-label="오각형 범례">{columns.map((column, i) =>
        <li key={column.item.complex_id}><button type="button" aria-pressed={focus === i}
          onMouseEnter={() => setFocus(i)} onMouseLeave={() => setFocus(null)} onFocus={() => setFocus(i)} onBlur={() => setFocus(null)}
          onClick={() => setFocus(focus === i ? null : i)}>
          <svg viewBox="0 0 30 14" aria-hidden="true"><line x1="1" x2="29" y1="7" y2="7" stroke={seriesColor(i)} strokeWidth="2" strokeDasharray={RADAR_DASHES[i % 4]}/></svg>
          {seriesName(column, i)}</button></li>)}</ul>
    </div>
    <div className="radar-side">
      <table className="radar-values"><caption className="sr-only">항목별 원래 값</caption>
        <thead><tr><th scope="col">항목</th>{columns.map((column, i) => <th scope="col" key={i}>
          <span className="series-number" style={{background: seriesColor(i)}}>{i + 1}</span></th>)}</tr></thead>
        <tbody>{RADAR_AXES.map((axis, a) => <tr key={axis.key}><th scope="row">{axis.label}</th>
          {columns.map((column, i) => <td key={i}>{values[i] ? values[i][a].text : stateText(column)}</td>)}</tr>)}</tbody></table>
      {columns.map((column, i) => values[i] && !radarDrawable(values[i]) &&
        <p className="radar-note" key={column.item.complex_id}>{column.item.name}: 값이 3개보다 적어 도형을 그리지 않았어요.</p>)}
      <p className="radar-basis">정해진 기준으로 0~10 환산 · 가격 전망이나 매수 판단이 아님</p>
      <details className="radar-standards"><summary>기준 보기</summary>
        <table><thead><tr><th scope="col">항목</th><th scope="col">10점</th><th scope="col">0점</th><th scope="col">사이</th></tr></thead>
          <tbody>{RADAR_AXES.map(axis => <tr key={axis.key}><th scope="row">{axis.label}</th><td>{axis.ten}</td><td>{axis.zero}</td><td>{axis.rule}</td></tr>)}</tbody></table>
        <small>신축은 준공 후 연수, 지하철은 가까운 역, 학교는 가까운 학교까지의 직선거리, 거래량은 선택 면적군의 최근 12개월 유효 거래 수예요.</small>
      </details>
    </div>
  </div>;
}

// The plot spans 3%~77% of the figure's width, so the drawing follows the column width while the marks and
// the text keep their own pixel size. The change text sits to the right of the right-most mark.
const POSITION_FROM = 3, POSITION_TO = 77;
export function positionValues(column, months) {
  if (columnState(column) !== "ready") return null;
  const {data} = column;
  const prediction = data.forecast?.forecasts.find(f => f.months === months);
  const pick = value => Number(value) > 0 ? Number(value) : null;
  return {latest: pick(data.latest?.price_manwon), base: pick(data.forecast?.reference_price_manwon),
    predicted: pick(prediction?.price_manwon), change: prediction?.return_percent};
}

// One row per complex on a price axis shared by every row: latest trade ●, forecast basis ○, forecast ◆.
export function PricePositions({ columns, months, focus = null }) {
  const rows = columns.map(column => positionValues(column, months));
  const known = rows.flatMap(row => row ? [row.latest, row.base, row.predicted].filter(v => v != null) : []);
  const [low, high] = known.length ? [Math.min(...known), Math.max(...known)] : [0, 1];
  const pad = high === low ? Math.max(low * 0.05, 1) : (high - low) * 0.06;
  const [from, to] = [low - pad, high + pad];
  const at = value => (POSITION_FROM + (value - from) / (to - from) * (POSITION_TO - POSITION_FROM)).toFixed(2) + "%";
  const ticks = [low, (low + high) / 2, high];
  return <div className="price-positions">
    <p className="position-key" aria-label="기호 설명"><span><i className="key-dot" aria-hidden="true"/> {TRADE_LABEL}</span>
      <span><i className="key-ring" aria-hidden="true"/> {BASE_LABEL}</span>
      <span><i className="key-diamond" aria-hidden="true"/> {horizonLabel(months)} 후 예측가</span></p>
    {known.length > 0 && <div className="position-row position-axis" aria-hidden="true"><span/>
      <svg height="18">{ticks.map((value, i) =>
        <text key={i} x={at(value)} y="12" textAnchor="middle" fontSize="11" className="position-tick">{formatEok(value)}</text>)}</svg></div>}
    <ul>{columns.map((column, i) => {
      const row = rows[i], color = seriesColor(i);
      const has = row && (row.latest != null || row.base != null || row.predicted != null);
      const right = has ? Math.max(...[row.latest, row.base, row.predicted].filter(v => v != null)) : 0;
      return <li key={column.item.complex_id} className={"position-row" + (focus != null && focus !== i ? " dim" : "")}>
        <span className="position-name">{seriesName(column, i)}</span>
        {!row ? <small>{stateText(column)}</small> : !has ? <small>거래·예측 자료 없음</small> : <>
          <svg height="30" role="img" aria-label={[row.latest != null && TRADE_LABEL + " " + formatEok(row.latest),
            row.base != null && BASE_LABEL + " " + formatEok(row.base),
            row.predicted != null && horizonLabel(months) + " 후 예측가 " + formatEok(row.predicted)].filter(Boolean).join(", ")}>
            {row.base != null && row.predicted != null &&
              <line x1={at(row.base)} x2={at(row.predicted)} y1="15" y2="15" stroke={color} strokeWidth="2"/>}
            {row.base != null && <circle cx={at(row.base)} cy="15" r="5" fill="#fff" stroke={color} strokeWidth="2"/>}
            {row.predicted != null && <svg x={at(row.predicted)} y="0" overflow="visible">
              <path d="M0 9L6 15L0 21L-6 15Z" fill={color}/></svg>}
            {row.latest != null && <circle cx={at(row.latest)} cy="15" r="5" fill={color}/>}
            {row.predicted != null && row.base != null && <text x={at(right)} dx="12" y="19" fontSize="12" fontWeight="700" className="position-change">{formatChange(row.change)}</text>}
          </svg>
          {row.predicted == null && <small className="position-none">이 기간의 예측 없음</small>}</>}
      </li>;
    })}</ul>
  </div>;
}

const eokText = manwon => String(Number((manwon / 10000).toFixed(1)));
export const binLabel = bin => eokText(bin.from) + "~" + eokText(bin.to) + "억";

// Recent three years of valid trades of the chosen area, in the same price bins for every complex.
export function PriceDistribution({ columns, today = new Date() }) {
  const lists = columns.map(column => columnState(column) === "ready" ? tradesWithinYears(column.data.trades, 3, today) : null);
  const distribution = priceDistribution(lists);
  return <section className="price-distribution" aria-labelledby="price-distribution-title">
    <h3 id="price-distribution-title">실거래 가격대 분포</h3>
    <p className="distribution-basis">최근 3년 유효 실거래 · 선택한 면적군 · 막대 길이는 단지별 최다 구간 기준</p>
    <div className="distribution-grid">{columns.map((column, i) => {
      const series = distribution?.series[i], color = seriesColor(i);
      return <div className="distribution-column" key={column.item.complex_id}>
        <h4>{seriesName(column, i)}{series && <small> · 거래 {series.total.toLocaleString("ko-KR")}건</small>}</h4>
        {!series ? <p>{columnState(column) === "ready" ? "최근 3년 거래가 없어요." : stateText(column)}</p> : <>
          {series.few && <p className="distribution-few">거래가 적어 분포를 읽기 어려움</p>}
          <ol>{distribution.bins.map((bin, b) => <li key={b}>
            <span className="dist-bin">{binLabel(bin)}</span>
            <span className="dist-bar"><i style={{width: (series.peak ? series.counts[b] / series.peak * 100 : 0) + "%", background: color}}/></span>
            <span className={"dist-count" + (series.counts[b] ? "" : " none")}>{series.counts[b] ? series.counts[b] + "건" : "–"}</span>
            <b className="dist-peak">{series.peak > 0 && series.counts[b] === series.peak ? "최다" : ""}</b></li>)}</ol></>}
      </div>;
    })}</div>
    {!distribution && <p>최근 3년 실거래가 있는 단지가 없어요.</p>}
  </section>;
}

function useComparedHome(item) {
  const [result, setResult] = useState(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!item) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ complex_id: item.complex_id, area_group: item.area_group });
    const read = path => readApi(path + "?" + params, controller.signal);
    Promise.all([readTrades(item.complex_id, item.area_group, controller.signal), read("/api/complex"), readForecast(params, controller.signal)])
      .then(([rows, detail, forecast]) => {
        const trades = rows.filter(r => !r.is_cancelled);
        if (!controller.signal.aborted) setResult({ item, attempt, detail, forecast: sanitizeForecast(forecast), trades, count: trades.length, latest: trades[0] });
      }).catch(err => {
        if (!controller.signal.aborted) setResult({ item, attempt, error: err.message });
      });
    return () => controller.abort();
  }, [item, attempt]);
  return { item, data: result?.item === item && result?.attempt === attempt ? result : null,
    retry: () => setAttempt(n => n + 1) };
}

const builtYear = d => {
  const built = Number(d.item.built === undefined ? d.detail?.built : d.item.built);
  return built > 0 ? built : null;
};
// Rows of the conditions table whose better value (newer, larger, closer) is underlined and bold.
const BEST_ROWS = {
  "준공연도": [builtYear, "high"],
  "총세대수": [d => d.item.facilities?.households, "high"],
  "세대당 주차대수": [d => d.item.facilities?.parking, "high"],
  "가까운 지하철역": [d => d.item.facilities?.station?.[2], "low"],
  ...Object.fromEntries(SCHOOL_LEVELS.map(level => ["가까운 " + level, [d => schoolAt(d.item.facilities, level)?.[2], "low"]]))
};

function conditionFields(months) {
  return [
    [TRADE_LABEL, d => d.latest ? <>{formatWon(d.latest.price_manwon)}<small>{d.latest.contract_date} · {tradePyeongLabel(d.latest)} · {d.latest.floor ?? "미상"}층</small></> : "거래 없음"],
    ["전용면적", d => d.item.representative_area ? d.item.representative_area + "㎡ · " + groupPyeongLabel(d.item) : "정보 없음"],
    ["준공연도", d => { const built = builtYear(d); return built ? built + "년" : "미상"; }],
    ...facilityFields.map(([label, show]) => [label, d => show(d.item.facilities)]),
    [BASE_LABEL, d => d.forecast ? <>{formatWon(d.forecast.reference_price_manwon)}<small>{d.forecast.as_of} 기준</small></> : "산정값 없음"],
    [horizonLabel(months) + " 후 예측가", (_, f) => f ? formatWon(f.price_manwon) : "예측 없음"],
    ["기준가 대비 변화율", (_, f) => f ? formatChange(f.return_percent) : "—"],
    ["기준가 대비 예상 차액", (d, f) => f ? formatWon(f.price_manwon - d.forecast.reference_price_manwon) : "—"],
    ["이 면적군 유효 거래", d => d.count.toLocaleString("ko-KR") + "건"],
  ];
}

// 조건표: the table with its different-only filter; price and forecast rows are never marked.
export function ConditionsTab({ columns, months, onlyDifferent, setOnlyDifferent = () => {} }) {
  const prediction = data => data.forecast?.forecasts.find(f => f.months === months);
  const fields = conditionFields(months);
  const text = value => React.isValidElement(value) ? React.Children.toArray(value.props.children).map(text).join(" ") : String(value ?? "");
  const shownFields = fields.filter(([, value]) => {
    if (!onlyDifferent || columns.some(c => !c.data || c.data.error)) return true;
    return new Set(columns.map(c => text(value(c.data, prediction(c.data))))).size > 1;
  });
  return <>
    <label className="compare-differences"><input type="checkbox" checked={onlyDifferent}
      onChange={e => setOnlyDifferent(e.target.checked)}/> 차이가 있는 항목만 보기</label>
    <div className="compare-scroll"><table><thead><tr><th>비교 항목</th>{columns.map(({item, data, retry}, i) =>
      <th key={i}>{item ? <>{seriesName({item}, i)}<small>{item.address}</small>
        {data?.error && <small role="alert">{data.error} <button type="button" onClick={retry}>다시 조회</button></small>}</> : ""}</th>
    )}</tr></thead><tbody>{shownFields.map(([label, value]) => {
      const best = BEST_ROWS[label] ? bestIndexes(columns.map(c => c.data && !c.data.error ? BEST_ROWS[label][0](c.data) : null), BEST_ROWS[label][1]) : [];
      return <tr key={label}><th scope="row">{label}</th>
        {columns.map(({item, data}, i) => {
          if (!item || data?.error) return <td key={i}>—</td>;
          if (!data) return <td key={i}>조회 중…</td>;
          const shown = value(data, prediction(data));
          return <td key={i}>{best.includes(i) ? <span className="compare-best" {...hint("비교 단지 중 더 새것이거나 크거나 가까운 값")}>{shown}</span> : shown}</td>;
        })}</tr>;
    })}</tbody></table></div>
  </>;
}

export const COMPARE_TABS = [["glance", "한눈에"], ["price", "가격"], ["table", "조건표"]];

// The body of the tab that is chosen. The one-year caution is drawn once by the screen, never in here.
export function ComparePanel({ tab, columns, months, focus = null, setFocus = () => {}, onlyDifferent = false, setOnlyDifferent, today = new Date() }) {
  if (tab === "price") return <><ComparisonChart columns={columns} hideCaution/><PriceDistribution columns={columns} today={today}/></>;
  if (tab === "table") return <ConditionsTab columns={columns} months={months} onlyDifferent={onlyDifferent} setOnlyDifferent={setOnlyDifferent}/>;
  return <div className="compare-glance"><RadarChart columns={columns} today={today} focus={focus} setFocus={setFocus}/>
    <PricePositions columns={columns} months={months} focus={focus}/></div>;
}

export default function Comparison({ items, months: requested, setMonths, remove, close, save, busy, error, signedIn = false, saveLimit = 4 }) {
  const months = isPublicMonth(requested) ? requested : 6;
  const dialog = useRef(null);
  const saveDialog = useRef(null);
  const [onlyDifferent, setOnlyDifferent] = useState(false);
  const [tab, setTab] = useState("glance");
  const [focus, setFocus] = useState(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [name, setName] = useState("관심 후보 비교");
  const [saved, setSaved] = useState(false);
  const [report, setReport] = useState(null);
  const [reportStatus, setReportStatus] = useState("loading");
  const today = new Date();
  useEffect(() => {
    let active = true;
    readReportOnce().then(value => {if (active) {setReport(value); setReportStatus("ready");}})
      .catch(() => {if (active) setReportStatus("error");});
    return () => {active = false;};
  }, []);
  useEffect(() => setSaved(false), [items, months]);
  const columns = [useComparedHome(items[0]), useComparedHome(items[1]),
    useComparedHome(items[2]), useComparedHome(items[3])].filter(column => column.item);
  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => { if (saveOpen && !saveDialog.current.open) saveDialog.current.showModal(); }, [saveOpen]);
  // Only the periods the compared models answered with, plus the one currently chosen.
  const compareHorizons = useMemo(() => {
    const found = new Set([months]);
    for (const col of columns) {
      for (const f of col.data?.forecast?.forecasts || []) found.add(Number(f.months));
    }
    return [...found].sort((a, b) => a - b);
  }, [columns, months]);
  const official = report?.backtest?.official;
  const historicalError = pastError(report, months);
  const flatError = official?.by_horizon?.find(row => Number(row.horizon) === Number(months) && row.model === "flat")?.mae_pp;
  // The one-year caution is shown once, outside the tabs: whenever 1 year is chosen, and on the price tab
  // whenever the chart draws a one-year forecast point.
  const showCaution = isOneYearHorizon(months) ||
    (tab === "price" && columns.some(column => hasOneYearForecast(column.data?.forecast?.forecasts)));
  const moveTab = event => {
    const at = COMPARE_TABS.findIndex(([key]) => key === tab);
    const next = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : event.key === "Home" ? 0 : event.key === "End" ? COMPARE_TABS.length - 1 : null;
    if (next == null) return;
    event.preventDefault();
    const key = COMPARE_TABS[(next + COMPARE_TABS.length) % COMPARE_TABS.length][0];
    setTab(key);
    document.getElementById("compare-tab-" + key)?.focus();
  };
  return <dialog ref={dialog} className="compare-dialog" aria-labelledby="compare-title" onClose={close}>
    <div className="compare-top">
      <div className="compare-bar">
        <h2 id="compare-title"><span className="compare-title-long">단지 </span>비교 <span>{items.length}/4</span></h2>
        <div className="compare-periods" role="group" aria-label="예측 기간">{compareHorizons.map(m =>
          <button type="button" key={m} aria-pressed={m === months} onClick={() => setMonths(m)}>{horizonLabel(m)}</button>)}</div>
        <button type="button" className="compare-save-open" onClick={() => setSaveOpen(true)}>저장</button>
        <button type="button" className="compare-close" aria-label="비교 화면 닫기" onClick={() => dialog.current.close()}>×</button>
      </div>
      {items.length > 0 && <div className="compare-cards">{columns.map(({item, data, retry}, index) =>
        <CompareCard key={item.complex_id} item={item} number={index + 1} data={data} months={months} retry={retry}
          remove={remove} active={focus} setFocus={setFocus}/>)}</div>}
    </div>
    <div className="compare-body">{items.length === 0 ? <p>단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요.</p> : <>
      <CompareToolbar columns={columns} months={months}/>
      {showCaution && <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
      <div className="compare-tabs" role="tablist" aria-label="비교 보기" onKeyDown={moveTab}>{COMPARE_TABS.map(([key, label]) =>
        <button type="button" role="tab" key={key} id={"compare-tab-" + key} aria-selected={tab === key} aria-controls="compare-panel"
          tabIndex={tab === key ? 0 : -1} onClick={() => setTab(key)}>{label}</button>)}</div>
      <div id="compare-panel" role="tabpanel" aria-labelledby={"compare-tab-" + tab} className="compare-panel">
        <ComparePanel tab={tab} columns={columns} months={months} focus={focus} setFocus={setFocus}
          onlyDifferent={onlyDifferent} setOnlyDifferent={setOnlyDifferent} today={today}/></div>
      <section className="compare-evidence" aria-label="가격 전망의 검증 근거">
        <p>{historicalError != null ? `과거 평균오차 ${formatPp(historicalError)}`
          : reportStatus === "loading" ? "공개 과거 검증 자료를 불러오고 있어요."
          : reportStatus === "error" ? "검증 자료를 불러오지 못했어요. 현재는 예측값만 확인할 수 있어요."
          : "선택한 기간의 공개 과거 검증 결과가 아직 없어요."}</p>
        <details className="compare-notes"><summary>근거·주의</summary>
          {official?.test_start && official?.test_end && <p>검증 기준월: {official.test_start} ~ {official.test_end}</p>}
          {historicalError != null && <p>예측 상승률과 실제 상승률 사이 차이의 평균이에요. 가격 오차율(%)과 다른 단위인 %p로 표시해요.</p>}
          {flatError != null && Number.isFinite(Number(flatError)) && <p>같은 기간에 가격이 그대로라고 가정한 기준의 평균오차: {formatPp(flatError)}</p>}
          <p>서울 모델의 공통 과거 검증 자료이며, 이 단지의 정확도나 예상가격 범위를 뜻하지 않아요.</p>
          <p>과거 검증 성능이 미래 결과를 보장하지는 않아요. 금리·정책·거래량 변화와 실제 집 상태도 함께 확인하세요.</p>
          <p>현재 조회한 자료의 단순 비교예요. 면적·거래 시점 차이가 있어 저평가나 매수 추천을 의미하지 않아요.</p>
          <p>면적과 거래 시점이 다를 수 있어요. 예상 차액은 예측 기준 가격 대비 변화이며 거래 비용은 포함하지 않습니다.</p>
        </details>
      </section></>}</div>
    <dialog ref={saveDialog} className="compare-save-dialog" aria-labelledby="compare-save-title" onClose={() => setSaveOpen(false)}>
      <form className="comparison-save" onSubmit={async e => {e.preventDefault(); if (await save(name.trim())) setSaved(true);}}>
        <h3 id="compare-save-title">비교 목록 저장</h3>
        <label>비교 목록 이름<input maxLength={80} required value={name} onChange={e => {setName(e.target.value); setSaved(false);}}/></label>
        <button className="primary-button" disabled={busy || items.length < 2 || items.length > saveLimit || !name.trim() || saved}>{saved ? "저장했어요" : "비교 목록 저장"}</button>
        <button type="button" className="compare-save-cancel" onClick={() => saveDialog.current.close()}>닫기</button>
        <small>{items.length > saveLimit ? "현재 저장은 2개 단지까지 지원해요. 화면에서는 최대 4개를 비교할 수 있어요." : signedIn ? "저장한 목록은 내 집핏에서 다시 열 수 있어요." : "로그인하면 이 후보들을 다음에도 다시 비교할 수 있어요."}</small>
        {saved && <p role="status">내 집핏에 저장했어요.</p>}{error && <p role="alert">{error}</p>}
      </form>
    </dialog>
  </dialog>;
}
