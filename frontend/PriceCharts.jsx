import React, { useEffect, useMemo, useState } from "react";
import { readStaticReference, referenceBandPoints } from "./forecastReference.mjs";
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

// Combined timeline: historical monthly median dots + dashed forecast line from as_of.
export const ForecastTimeline = React.memo(function ForecastTimeline({ rows, forecast }) {
  const [showReference, setShowReference] = useState(false);
  const [staticReference, setStaticReference] = useState(null);
  const [picked, setPicked] = useState(null);

  useEffect(() => {
    // The API may still return an older Gwangjin reference. Never use it.
    let active = true;
    readStaticReference().then(reference => { if (active) setStaticReference(reference); });
    return () => { active = false; };
  }, []);

  useEffect(() => { setPicked(null); }, [forecast]);

  const history = useMemo(() => monthlyPrices(rows), [rows]);

  const basePoint = forecast ? {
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
      cagrPercent: f.cagr_percent,
      lowPrice: f.low_price_manwon,
      highPrice: f.high_price_manwon,
      label: targetMonth(forecast.as_of, f.months),
      horizon: horizonLabel(f.months)
    }));
  }, [forecast, basePoint?.time]);

  const quantileBand = useMemo(() => futurePoints
    .filter(p => p.lowPrice != null && p.highPrice != null)
    .map(p => ({time: p.time, lower: Number(p.lowPrice), upper: Number(p.highPrice)})), [futurePoints]);
  const hasQuantiles = quantileBand.length === futurePoints.length && quantileBand.length > 0;

  const reference = useMemo(() => {
    if (!forecast || hasQuantiles) return [];
    return referenceBandPoints({...forecast, historical_reference: staticReference});
  }, [forecast, hasQuantiles, staticReference]);
  const available = Boolean(forecast) && reference.length === futurePoints.length && futurePoints.length > 0;

  const activeBand = hasQuantiles
    ? quantileBand
    : (showReference && available && basePoint
      ? reference.map(r => ({time: basePoint.time + r.time, lower: r.lower, upper: r.upper}))
      : []);

  const forecastLine = basePoint ? [basePoint, ...futurePoints] : [];
  const allTimes = [...history.map(p => p.time), ...forecastLine.map(p => p.time)];
  if (!allTimes.length) return <p className="chart-empty">표시할 유효 실거래나 예측 자료가 없습니다.</p>;

  const allPrices = [
    ...history.map(p => p.price / 10000),
    ...forecastLine.map(p => p.price / 10000),
    ...activeBand.flatMap(b => [b.lower / 10000, b.upper / 10000])
  ];
  const first = Math.min(...allTimes);
  const last = Math.max(...allTimes);
  const minP = Math.min(...allPrices);
  const maxP = Math.max(...allPrices);
  const pad = Math.max((maxP - minP) * 0.1, 0.05);
  const low = Math.max(0, minP - pad);
  const high = maxP + pad;

  const x = t => first === last ? 240 : 52 + (t - first) / (last - first) * 384;
  const y = eok => 152 - (eok - low) / (high - low) * 128;

  const envelope = activeBand.length && basePoint
    ? [{time: basePoint.time, lower: basePoint.price, upper: basePoint.price}, ...activeBand]
    : [];
  const polygon = envelope.length > 1 ? [
    ...envelope.map(p => x(p.time) + "," + y(p.upper / 10000)),
    ...[...envelope].reverse().map(p => x(p.time) + "," + y(p.lower / 10000))
  ].join(" ") : null;

  const ticks = [first];
  if (basePoint && basePoint.time > first && basePoint.time < last) {
    if (x(basePoint.time) - x(first) > 54 && x(last) - x(basePoint.time) > 54) ticks.push(basePoint.time);
  }
  if (last !== first) ticks.push(last);

  const selectedPoint = futurePoints.find(p => p.months === picked) || null;

  return <section className="forecast-timeline">
    <figure className="price-chart">
      <figcaption>실거래 추이 및 예측 (억 원)</figcaption>
      <svg viewBox="0 0 460 186" role="img" aria-label="월별 실거래가 중앙값과 기간별 예측 매매가">
        {[low, (low + high) / 2, high].map(v => <g key={v}>
          <line x1="52" x2="436" y1={y(v)} y2={y(v)} stroke="#d5dfdd"/>
          <text x="46" y={y(v) + 4} textAnchor="end">{v.toFixed(2)}</text>
        </g>)}
        {basePoint && <line x1={x(basePoint.time)} x2={x(basePoint.time)} y1="20" y2="152"
          stroke="#bbcfc4" strokeDasharray="3 3"/>}
        {polygon && <polygon points={polygon} fill="#a6c8dc" fillOpacity="0.45">
          <title>{hasQuantiles
            ? "80% 예측 범위(10~90백분위)"
            : "2025년 서울 통합 HGB 모델의 과거 홀드아웃 오차 10~90백분위 참고범위. 현재 운영 모델의 신뢰구간 아님."}</title>
        </polygon>}
        {history.map((p, i) => <g key={"h-" + p.time}>
          {i > 0 && p.time - history[i - 1].time <= 3 &&
            <line x1={x(history[i - 1].time)} y1={y(history[i - 1].price / 10000)}
              x2={x(p.time)} y2={y(p.price / 10000)} stroke="#4b635e" strokeWidth="1.6"/>}
          <circle cx={x(p.time)} cy={y(p.price / 10000)} r="2.6" fill="#4b635e">
            <title>{p.label} ({p.count}건) · {formatWon(p.price)}</title>
          </circle>
        </g>)}
        {forecastLine.map((p, i) => i > 0 && <line key={"fl-" + p.time}
          x1={x(forecastLine[i - 1].time)} y1={y(forecastLine[i - 1].price / 10000)}
          x2={x(p.time)} y2={y(p.price / 10000)} stroke="#087e74" strokeWidth="2.2" strokeDasharray="5 4"/>)}
        {basePoint && <circle cx={x(basePoint.time)} cy={y(basePoint.price / 10000)} r="3.5"
          fill="#fff" stroke="#087e74" strokeWidth="2">
          <title>모델 기준가 ({basePoint.label}) · {formatWon(basePoint.price)}</title>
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
        {ticks.map(t => <text key={"t-" + t} x={x(t)} y="174" textAnchor="middle">{monthLabel(t)}</text>)}
      </svg>
    </figure>
    {futurePoints.length > 0 && (selectedPoint
      ? <p className="chart-callout" role="status">
          <strong>{selectedPoint.horizon} ({selectedPoint.label})</strong> · {formatWon(selectedPoint.price)} ·{" "}
          <span className={changeClass(selectedPoint.returnPercent)}>
            {formatChange(selectedPoint.returnPercent)}
          </span>
          {selectedPoint.months >= 24 && selectedPoint.cagrPercent != null &&
            <> (연평균 {formatChange(selectedPoint.cagrPercent)})</>}
          {selectedPoint.lowPrice != null && selectedPoint.highPrice != null &&
            <> · 80% 예측 범위 {formatEok(selectedPoint.lowPrice)}~{formatEok(selectedPoint.highPrice)}</>}
        </p>
      : <p className="chart-hint">예측점을 누르면 대상 연월·예상가·변화율을 볼 수 있습니다.</p>)}
    {hasOneYearForecast(futurePoints) &&
      <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    {forecast && (hasQuantiles
      ? <p className="chart-note" role="note">음영 구간은 보정된 80% 예측 범위(10~90백분위)입니다. 장기일수록 거시·공급 변수에 따른 불확실성이 커집니다.</p>
      : available && <div className="reference-toggle">
          <label><input type="checkbox" checked={showReference}
            onChange={e => setShowReference(e.target.checked)}/> 서울 통합 HGB 과거 검증 오차 참고범위 표시</label>
          {showReference && <p className="chart-note" role="note">참고용: 2025년 서울 통합 HGB의 과거 홀드아웃 오차(10~90백분위)를 단순 적용한 값입니다. 현재 모델의 신뢰구간 아님.</p>}
        </div>)}
  </section>;
});

const colors = ["#087e74", "#994b19", "#5952a4", "#9c3457"];

function comparedSeries(column) {
  const history = monthlyPrices(column.data?.trades || []);
  const fc = column.data?.forecast;
  const future = fc && Number(fc.reference_price_manwon) > 0 ? [
    {time: monthNum(fc.as_of), price: Number(fc.reference_price_manwon), label: fc.as_of, isBase: true},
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
          {j > 0 && <line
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
