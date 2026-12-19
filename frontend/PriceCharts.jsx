import React, { useEffect, useMemo, useState } from "react";
import { adjacentForecastMonths, hasContinuousBand, sanitizeForecast } from "./publicForecast.mjs";
import {
  ONE_YEAR_FORECAST_CAUTION, changeClass, formatChange, formatEok, formatWon, groupPyeongLabel,
  hasOneYearForecast, horizonLabel, oneYearCautionFor, targetMonth
} from "./display.mjs";

function monthNum(ym) {
  const [year, month] = ym.split("-").map(Number);
  return year * 12 + month;
}

const monthLabel = t => Math.floor((t - 1) / 12) + "-" + String((t - 1) % 12 + 1).padStart(2, "0");

function monthlyPrices(rows) {
  const buckets = new Map();
  for (const row of rows || []) {
    if (row.is_cancelled || !(Number(row.price_manwon) > 0)) continue;
    const month = row.contract_date.slice(0, 7);
    if (!buckets.has(month)) buckets.set(month, []);
    buckets.get(month).push(Number(row.price_manwon));
  }
  return Array.from(buckets.keys()).sort().map(label => {
    const values = buckets.get(label).sort((a, b) => a - b);
    const middle = Math.floor(values.length / 2);
    const price = values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
    return {time: monthNum(label), price, label, count: values.length};
  });
}

// 값이 가깝거나 같은 글자표가 겹치지 않도록 세로 간격을 벌린다. 값의 위아래 순서는 유지한다.
export function spreadLabels(labels, gap, top, bottom) {
  const placed = [...labels].sort((a, b) => a.at - b.at).map(label => ({...label, y: label.at}));
  placed.forEach((label, i) => { label.y = Math.max(label.y, i ? placed[i - 1].y + gap : top); });
  for (let i = placed.length - 1; i >= 0; i--) {
    placed[i].y = Math.min(placed[i].y, i === placed.length - 1 ? bottom : placed[i + 1].y - gap);
  }
  return placed;
}

const LEGEND = {
  history: ["실거래", <><path d="M1 7H27" stroke="#4b635e" strokeWidth="1.6"/><circle cx="14" cy="7" r="3" fill="#4b635e"/></>],
  forecast: ["예측(1년까지)", <><path d="M1 7H27" stroke="#087e74" strokeWidth="2.2" strokeDasharray="5 4"/>
    <circle cx="14" cy="7" r="4" fill="#087e74"/></>],
  range: ["24개월 참고 범위", <><path d="M2 7L25 1V13Z" fill="#a6c8dc"/><path d="M25 1V13" stroke="#346588" strokeWidth="3"/></>],
  bar: ["24개월 참고 범위", <rect x="8" y="1" width="12" height="12" rx="2" fill="#a6c8dc" stroke="#346588"/>],
  deposit: ["내 보증금", <path d="M1 7H27" stroke="#5952a4" strokeWidth="2.4"/>],
  drop: ["내가 정한 하락 가정", <path d="M2 7H27" stroke="#b3400e" strokeWidth="3" strokeLinecap="round" strokeDasharray="0.1 5.5"/>]
};

function ChartLegend({ keys }) {
  return <ul className="chart-legend" aria-label="그래프 범례">{keys.map(key => <li key={key}>
    <svg viewBox="0 0 28 14" aria-hidden="true">{LEGEND[key][1]}</svg>{LEGEND[key][0]}
  </li>)}</ul>;
}

// Combined timeline: historical monthly median dots + dashed forecast line from as_of.
// saleBase(매매 중앙값)를 주면 보증금 선과 24개월 하락 가정 선을 겹치고 세로축을 0부터 그린다.
export const ForecastTimeline = React.memo(function ForecastTimeline({ rows, forecast: rawForecast, months, hideCaution = false,
  saleBase = null, dropPrice = null, deposit = null, startMonth = null }) {
  const forecast = useMemo(() => sanitizeForecast(rawForecast), [rawForecast]);
  const range = months === 24 && forecast?.range_24;
  const rangeTime = range && monthNum(range.as_of) + 24;
  const overlay = saleBase > 0 && dropPrice != null;
  const hasDeposit = overlay && deposit > 0;
  const overlayTime = overlay ? monthNum(forecast?.as_of ?? startMonth) : null;
  const [picked, setPicked] = useState(null);

  useEffect(() => { setPicked(null); }, [forecast]);

  const history = useMemo(() => monthlyPrices(rows), [rows]);

  const basePoint = forecast ? {
    months: 0,
    time: monthNum(forecast.as_of),
    price: Number(forecast.reference_price_manwon),
    label: forecast.as_of
  } : null;

  const futurePoints = useMemo(() => {
    if (!forecast || !basePoint) return [];
    return forecast.forecasts.map(f => ({
      time: basePoint.time + Number(f.months),
      months: Number(f.months),
      price: Number(f.price_manwon),
      returnPercent: f.return_percent,
      lowPrice: f.low_price_manwon,
      highPrice: f.high_price_manwon,
      label: targetMonth(forecast.as_of, f.months),
      horizon: horizonLabel(f.months)
    }));
  }, [forecast, basePoint?.time]);

  const hasQuantiles = hasContinuousBand(futurePoints);
  const activeBand = hasQuantiles ? futurePoints.map(p =>
    ({time: p.time, lower: p.lowPrice, upper: p.highPrice})) : [];

  const forecastLine = basePoint ? [basePoint, ...futurePoints] : [];
  const allTimes = [...history.map(p => p.time), ...forecastLine.map(p => p.time)];
  if (range) allTimes.push(monthNum(range.as_of), rangeTime);
  if (overlay) allTimes.push(overlayTime, overlayTime + 24);
  if (!allTimes.length) return <p className="chart-empty">표시할 유효 실거래나 예측 자료가 없습니다.</p>;

  const allPrices = [
    ...(range ? [range.low_price_manwon / 10000, range.high_price_manwon / 10000] : []),
    ...history.map(p => p.price / 10000),
    ...forecastLine.map(p => p.price / 10000),
    ...activeBand.flatMap(b => [b.lower / 10000, b.upper / 10000]),
    ...(overlay ? [saleBase, dropPrice, deposit || 0].map(price => price / 10000) : [])
  ];
  const first = Math.min(...allTimes);
  const last = Math.max(...allTimes);
  const minP = Math.min(...allPrices);
  const maxP = Math.max(...allPrices);
  const pad = Math.max((maxP - minP) * 0.1, 0.05);
  const low = overlay ? 0 : Math.max(0, minP - pad);
  const high = maxP + pad;

  // 24개월 깔때기: 12개월 예측점(유효한 상·하한이 있으면 그 폭)에서 24개월 범위까지 잇는다.
  const yearPoint = range && futurePoints.find(p => p.months === 12);
  const labelled = Boolean(yearPoint || overlay);
  const right = labelled ? 336 : 436;
  const bottom = overlay ? 212 : 152;

  const x = t => first === last ? 240 : 52 + (t - first) / (last - first) * (right - 52);
  const y = eok => bottom - (eok - low) / (high - low) * (bottom - 24);

  const yearHasBand = yearPoint && yearPoint.lowPrice != null && yearPoint.highPrice != null;
  const funnel = yearPoint ? [
    [yearPoint.time, yearHasBand ? yearPoint.highPrice : yearPoint.price],
    [rangeTime, range.high_price_manwon], [rangeTime, range.low_price_manwon],
    [yearPoint.time, yearHasBand ? yearPoint.lowPrice : yearPoint.price]
  ].map(([t, price]) => x(t) + "," + y(price / 10000)).join(" ") : null;

  const endLabels = labelled ? spreadLabels([
    ...(range ? [["상단", range.high_price_manwon, "#346588"], ["하단", range.low_price_manwon, "#346588"]] : []),
    ...(hasDeposit ? [["보증금", deposit, "#5952a4"]] : []),
    ...(overlay ? [["가정", dropPrice, "#b3400e"]] : [])
  ].map(([name, price, color]) => ({name, price, color, at: y(price / 10000)})), 17, 20, bottom) : [];

  const envelope = activeBand.length && basePoint
    ? [{time: basePoint.time, lower: basePoint.price, upper: basePoint.price}, ...activeBand]
    : [];
  const polygon = envelope.length > 1 ? [
    ...envelope.map(p => x(p.time) + "," + y(p.upper / 10000)),
    ...[...envelope].reverse().map(p => x(p.time) + "," + y(p.lower / 10000))
  ].join(" ") : null;

  const ticks = [first];
  const baseTime = basePoint?.time ?? overlayTime;
  const tickGap = labelled ? 64 : 54;
  if (baseTime != null && baseTime > first && baseTime < last) {
    if (x(baseTime) - x(first) > tickGap && x(last) - x(baseTime) > tickGap) ticks.push(baseTime);
  }
  if (last !== first) ticks.push(last);

  const selectedPoint = futurePoints.find(p => p.months === picked) || null;

  const legend = !labelled ? [] : [
    history.length && "history", futurePoints.length && "forecast", range && (funnel ? "range" : "bar"),
    hasDeposit && "deposit", overlay && "drop"
  ].filter(Boolean);

  return <section className="forecast-timeline">
    <figure className={"price-chart" + (labelled ? " labelled-chart" : "")}>
      <figcaption>{overlay ? `실거래·예측과 ${hasDeposit ? "내 보증금" : "하락 가정"} (억 원)` : "실거래 추이 및 예측 (억 원)"}</figcaption>
      <svg viewBox={"0 0 460 " + (bottom + 34)} role="img" aria-label={(range ? "월별 실거래가 중앙값과 24개월 후 매매가 범위" : "월별 실거래가 중앙값과 기간별 예측 매매가") +
        (hasDeposit ? ", 내 보증금" : "") + (overlay ? ", 내가 정한 하락 가정" : "")}>
        {[low, (low + high) / 2, high].map(v => <g key={v}>
          <line x1="52" x2={right} y1={y(v)} y2={y(v)} stroke="#d5dfdd"/>
          <text x="46" y={y(v) + 4} textAnchor="end">{v.toFixed(v < 100 ? 2 : 0)}</text>
        </g>)}
        {basePoint && <line x1={x(basePoint.time)} x2={x(basePoint.time)} y1="20" y2={bottom}
          stroke="#bbcfc4" strokeDasharray="3 3"/>}
        {funnel && <g>
          <title>{`24개월 참고 범위 (${monthLabel(rangeTime)}) · ${formatEok(range.low_price_manwon)} ~ ${formatEok(range.high_price_manwon)}`}</title>
          <polygon className="range-funnel" points={funnel} fill="#a6c8dc" fillOpacity="0.6"/>
          <line x1={x(rangeTime)} x2={x(rangeTime)} y1={y(range.high_price_manwon / 10000)}
            y2={y(range.low_price_manwon / 10000)} stroke="#346588" strokeWidth="3"/>
        </g>}
        {range && !funnel && <rect x={x(rangeTime) - 8} y={y(range.high_price_manwon / 10000)} width="16"
          height={y(range.low_price_manwon / 10000) - y(range.high_price_manwon / 10000)}
          fill="#a6c8dc" stroke="#346588" rx="2">
          <title>{`${monthLabel(rangeTime)} · ${formatEok(range.low_price_manwon)} ~ ${formatEok(range.high_price_manwon)}`}</title>
        </rect>}
        {polygon && <polygon points={polygon} fill="#a6c8dc" fillOpacity="0.45">
          <title>80% 예측 범위(10~90백분위)</title>
        </polygon>}
        {hasDeposit && <line x1="52" x2={right} y1={y(deposit / 10000)} y2={y(deposit / 10000)}
          stroke="#5952a4" strokeWidth="2.4"><title>{`내 보증금 · ${formatWon(deposit)}`}</title></line>}
        {history.map((p, i) => <g key={"h-" + p.time}>
          {i > 0 && p.time - history[i - 1].time <= 3 &&
            <line x1={x(history[i - 1].time)} y1={y(history[i - 1].price / 10000)}
              x2={x(p.time)} y2={y(p.price / 10000)} stroke="#4b635e" strokeWidth="1.6"/>}
          <circle cx={x(p.time)} cy={y(p.price / 10000)} r="2.6" fill="#4b635e">
            <title>{p.label} ({p.count}건) · {formatWon(p.price)}</title>
          </circle>
        </g>)}
        {forecastLine.map((p, i) => i > 0 && adjacentForecastMonths(forecastLine[i - 1].months, p.months) && <line key={"fl-" + p.time}
          x1={x(forecastLine[i - 1].time)} y1={y(forecastLine[i - 1].price / 10000)}
          x2={x(p.time)} y2={y(p.price / 10000)} stroke="#087e74" strokeWidth="2.2" strokeDasharray="5 4"/>)}
        {basePoint && <circle cx={x(basePoint.time)} cy={y(basePoint.price / 10000)} r="3.5"
          fill="#fff" stroke="#087e74" strokeWidth="2">
          <title>{`모델 기준가 (${basePoint.label}) · ${formatWon(basePoint.price)}`}</title>
        </circle>}
        {futurePoints.map(p => {
          const active = picked === p.months;
          const desc = `${p.horizon} (${p.label}) · ${formatWon(p.price)} · ${formatChange(p.returnPercent)}`;
          const caution = oneYearCautionFor(p);
          return <circle key={"fp-" + p.months} className={"forecast-dot" + (active ? " active" : "")}
            cx={x(p.time)} cy={y(p.price / 10000)} r={active ? 6 : 4.5}
            fill={active ? "#172f2b" : "#087e74"} stroke="#fff" strokeWidth="1.5"
            tabIndex={0} role="button" aria-label={caution ? `${desc} · ${caution}` : desc}
            onClick={() => setPicked(p.months)}
            onFocus={() => setPicked(p.months)}
            onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setPicked(p.months); } }}>
            <title>{caution ? `${desc}\n${caution}` : desc}</title>
          </circle>;
        })}
        {overlay && <line x1={x(overlayTime)} x2={right} y1={y(saleBase / 10000)} y2={y(dropPrice / 10000)}
          stroke="#b3400e" strokeWidth="3" strokeLinecap="round" strokeDasharray="0.1 5.5">
          <title>{`내가 정한 하락 가정 · ${formatWon(saleBase)} → ${formatWon(dropPrice)}`}</title>
        </line>}
        {endLabels.map(label => <g key={label.name} className="chart-end-label">
          <path d={`M${right + (funnel || !range ? 3 : 9)} ${label.at}L${right + 15} ${label.y}`} fill="none" stroke={label.color} strokeWidth="1.4"/>
          <text x={right + 18} y={label.y + 5}>{label.name} {label.price < 1000000 ? formatEok(label.price) : Math.round(label.price / 10000) + "억"}</text>
        </g>)}
        {ticks.map(t => <text key={"t-" + t} x={x(t)} y={bottom + 22} textAnchor="middle">{monthLabel(t)}</text>)}
      </svg>
      {legend.length > 0 && <ChartLegend keys={legend}/>}
    </figure>
    {funnel && <p className="chart-note">1년까지는 예측값, 1~2년은 24개월 참고 범위까지 이어 그린 표시입니다. 중간 달의 범위를 계산한 값은 아닙니다.</p>}
    {range && !funnel && <p className="chart-note">파란 막대는 24개월 후 매매가의 참고 범위입니다.</p>}
    {futurePoints.length > 0 && (selectedPoint
      ? <p className="chart-callout" role="status">
          <strong>{selectedPoint.horizon} ({selectedPoint.label})</strong> · {formatWon(selectedPoint.price)} ·{" "}
          <span className={changeClass(selectedPoint.returnPercent)}>
            {formatChange(selectedPoint.returnPercent)}
          </span>
          {selectedPoint.lowPrice != null && selectedPoint.highPrice != null &&
            <> · 80% 예측 범위 {formatEok(selectedPoint.lowPrice)}~{formatEok(selectedPoint.highPrice)}</>}
        </p>
      : <p className="chart-hint">예측점을 누르면 대상 연월·예상가·변화율을 볼 수 있습니다.</p>)}
    {!hideCaution && hasOneYearForecast(futurePoints) &&
      <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    {forecast && hasQuantiles &&
      <p className="chart-note" role="note">{funnel ? "12개월까지의 음영은" : "음영 구간은"} 보정된 80% 예측 범위(10~90백분위)입니다. 장기일수록 거시·공급 변수에 따른 불확실성이 커집니다.</p>}
  </section>;
});

const colors = ["#087e74", "#994b19", "#5952a4", "#9c3457"];

function comparedSeries(column) {
  const history = monthlyPrices(column.data?.trades || []);
  const fc = sanitizeForecast(column.data?.forecast);
  const future = fc && Number(fc.reference_price_manwon) > 0 ? [
    {months: 0, time: monthNum(fc.as_of), price: Number(fc.reference_price_manwon), label: fc.as_of, isBase: true},
    ...fc.forecasts.map(f => ({
      time: monthNum(fc.as_of) + Number(f.months),
      months: Number(f.months),
      price: Number(f.price_manwon),
      label: targetMonth(fc.as_of, f.months),
      horizon: horizonLabel(f.months),
      returnPercent: f.return_percent
    }))
  ] : [];
  const basePrice = history[0]?.price || future[0]?.price || null;
  return {
    label: column.item.name + " " + groupPyeongLabel(column.item),
    history,
    future,
    basePrice
  };
}

export function ComparisonChart({ columns }) {
  const [mode, setMode] = useState("price");
  const series = columns.map(comparedSeries);
  const allPoints = series.flatMap(s => [...s.history, ...s.future]);
  if (!allPoints.length) return null;
  const times = allPoints.map(p => p.time);
  const yVal = (p, base) => mode === "rate"
    ? (base ? (p.price / base - 1) * 100 : 0)
    : p.price / 10000;
  const values = series.flatMap(s => [...s.history, ...s.future].map(p => yVal(p, s.basePrice)));
  const first = Math.min(...times), last = Math.max(...times);
  const min = Math.min(...values), max = Math.max(...values);
  const margin = Math.max((max - min) * 0.08, mode === "rate" ? 1 : 0.02);
  const low = mode === "rate" ? min - margin : Math.max(0, min - margin), high = max + margin;
  const x = t => first === last ? 300 : 60 + (t - first) * 480 / (last - first);
  const y = v => 150 - (v - low) * 132 / (high - low);
  const formatY = v => mode === "rate" ? v.toFixed(1) + "%" : v.toFixed(2);
  return <figure className="price-chart comparison-chart">
    <div className="comparison-chart-head">
      <figcaption>단지별 실거래 추이 및 예측 ({mode === "rate" ? "첫 거래월 대비 변동률 %" : "억 원"})</figcaption>
      <div className="axis-toggle" role="group" aria-label="세로축 단위">
        <button type="button" className="chip" aria-pressed={mode === "price"}
          onClick={() => setMode("price")}>가격(억)</button>
        <button type="button" className="chip" aria-pressed={mode === "rate"}
          onClick={() => setMode("rate")}>변동률(%)</button>
      </div>
    </div>
    <svg viewBox="0 0 594 180" role="img" aria-label="같은 기간과 축으로 비교한 월별 실거래가와 예측">
      {[low, (low + high) / 2, high].map(v => <g key={v}><line x1="60" x2="540" y1={y(v)} y2={y(v)} stroke="#d5dfdd"/>
        <text x="53" y={y(v) + 4} textAnchor="end">{formatY(v)}</text></g>)}
      {Array.from(new Set([first, last])).map(t => <text key={t} x={x(t)} y="173" textAnchor="middle">{monthLabel(t)}</text>)}
      {series.map(({label, history, future, basePrice}, i) => <g key={label + i} fill={colors[i]}>
        {history.map((p, j) => <g key={"h-" + p.time}>
          {j > 0 && p.time - history[j - 1].time <= 3 && <line
            x1={x(history[j - 1].time)} y1={y(yVal(history[j - 1], basePrice))}
            x2={x(p.time)} y2={y(yVal(p, basePrice))} stroke={colors[i]} strokeWidth="1.6"/>}
          <circle cx={x(p.time)} cy={y(yVal(p, basePrice))} r="2.8">
            <title>{label} · {p.label} · {formatWon(p.price)}{mode === "rate" ? ` (${formatChange(yVal(p, basePrice))})` : ""}</title>
          </circle>
        </g>)}
        {future.map((p, j) => <g key={"f-" + p.time}>
          {j > 0 && adjacentForecastMonths(future[j - 1].months, p.months) && <line
            x1={x(future[j - 1].time)} y1={y(yVal(future[j - 1], basePrice))}
            x2={x(p.time)} y2={y(yVal(p, basePrice))} stroke={colors[i]} strokeWidth="2" strokeDasharray="5 4"/>}
          <circle cx={x(p.time)} cy={y(yVal(p, basePrice))} r={p.isBase ? "2.5" : "3.5"}
            fill={p.isBase ? "#fff" : colors[i]} stroke={colors[i]} strokeWidth="1.5">
            <title>{`${label} · ${p.isBase ? `모델 기준가 (${p.label})` : `${p.horizon} 예측 (${p.label})`} · ${formatWon(p.price)}` +
              (!p.isBase && oneYearCautionFor(p) ? `\n${ONE_YEAR_FORECAST_CAUTION}` : "")}</title>
          </circle>
        </g>)}
      </g>)}
    </svg><ul className="comparison-legend">{series.map(({label, history, future}, i) => <li key={i}>
      <span style={{background: colors[i]}}/>{label}
      {!history.length && !future.length && (columns[i].data ? " · 자료 없음" : " · 조회 중")}
    </li>)}</ul>
    <small>실선은 월별 실거래 중앙값, 점선은 모델 기준가에서 각 기간 예측가까지의 추이입니다.</small>
    {series.some(s => hasOneYearForecast(s.future)) &&
      <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
  </figure>;
}
