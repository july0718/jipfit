import React, { useEffect, useMemo, useState } from "react";
import { adjacentForecastMonths, hasContinuousBand, sanitizeForecast } from "./publicForecast.mjs";
import { commonBase, monthLabel, monthNum, monthlySeries, seriesExtremes } from "./chartSeries.mjs";
import {
  BASE_LABEL, ONE_YEAR_FORECAST_CAUTION, RANGE24_LABEL, changeClass, changeTone, forecastLabel, formatChange, formatEok,
  formatWon, groupPyeongLabel, hasOneYearForecast, horizonLabel, oneYearCautionFor, targetMonth
} from "./display.mjs";
import { hint } from "./HoverHint";

const rangeHint = (range, time) => hint({title: `${RANGE24_LABEL} · ${monthLabel(time)}`,
  value: `${formatEok(range.low_price_manwon)} ~ ${formatEok(range.high_price_manwon)}`});
// The card of a forecast point; a one-year forecast keeps its caution.
const forecastCard = p => ({title: `${p.label} · ${forecastLabel(p.months)}`, value: formatWon(p.price),
  rows: [["기준가 대비", formatChange(p.returnPercent), changeTone(p.returnPercent)],
    ...(p.lowPrice != null && p.highPrice != null ? [["80% 예측 범위", `${formatEok(p.lowPrice)} ~ ${formatEok(p.highPrice)}`]] : [])],
  note: oneYearCautionFor(p) || undefined});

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

// Keyboard target for the focusable timeline: arrows step one calendar month, Home/End jump to the ends.
export function timelineMonthForKey(times, current, key) {
  if (!Array.isArray(times) || !times.length) return null;
  if (key === "Home") return times[0];
  if (key === "End") return times[times.length - 1];
  if (key !== "ArrowLeft" && key !== "ArrowRight") return null;
  const at = times.indexOf(current);
  if (key === "ArrowLeft") return times[Math.max(0, (at < 0 ? times.length : at) - 1)];
  return times[Math.min(times.length - 1, (at < 0 ? -1 : at) + 1)];
}

const LEGEND = {
  history: ["실거래", <><path d="M1 7H27" stroke="#5B6673" strokeWidth="1.6"/><circle cx="14" cy="7" r="3" fill="#5B6673"/></>],
  forecast: ["예측(1년까지)", <><path d="M1 7H27" stroke="#047857" strokeWidth="2.2" strokeDasharray="5 4"/>
    <circle cx="14" cy="7" r="4" fill="#047857"/></>],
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

// The line draws itself when the chart first comes into view (CSS in style.css; nothing moves with reduced
// motion). Without IntersectionObserver the chart is simply there.
function useSeen() {
  const [node, setNode] = useState(null);
  const [seen, setSeen] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (seen || !node) return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setSeen(true);
    }, {threshold: 0.35});
    observer.observe(node);
    return () => observer.disconnect();
  }, [node, seen]);
  return [setNode, seen ? "" : " chart-waiting"];
}

// Price timeline: history is a neutral solid line, forecast is green and dashed. The selected month has a
// persistent summary above the chart, and the chart itself is one keyboard/pointer target.
function PriceTimeline({ rows, forecast: rawForecast, months, hideCaution = false }) {
  const forecast = useMemo(() => sanitizeForecast(rawForecast), [rawForecast]);
  const range = months === 24 && forecast?.range_24 ? forecast.range_24 : null;
  const rangeTime = range ? monthNum(range.as_of) + 24 : null;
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
  const rawHistory = useMemo(() => monthlySeries(rows), [rows]);
  const lastTradeTime = rawHistory.length ? rawHistory[rawHistory.length - 1].time : null;
  const seedTimes = [
    ...rawHistory.map(p => p.time),
    ...(basePoint ? [basePoint.time] : []),
    ...futurePoints.map(p => p.time),
    ...(rangeTime != null ? [rangeTime] : [])
  ];
  const hasData = seedTimes.length > 0;
  const firstTime = hasData ? Math.min(...seedTimes) : 0;
  const lastTime = hasData ? Math.max(...seedTimes) : 0;
  const history = useMemo(() => hasData ? monthlySeries(rows, monthLabel(lastTime)) : [],
    [rows, lastTime, hasData]);
  const [pickedTime, setPickedTime] = useState(null);
  const [figureRef, waiting] = useSeen();
  const [visible, setVisible] = useState({history: true, forecast: true, range: true});

  useEffect(() => { setPickedTime(null); }, [forecast, months]);
  if (!hasData) return <p className="chart-empty">표시할 유효 실거래나 예측 자료가 없습니다.</p>;

  const allTimes = Array.from({length: lastTime - firstTime + 1}, (_, i) => firstTime + i);
  const hasHistory = history.some(p => p.count > 0 && p.price != null);
  const hasForecast = futurePoints.length > 0;
  const hasRange = Boolean(range);
  const historyVisible = hasHistory && visible.history;
  const forecastVisible = hasForecast && visible.forecast;
  const rangeVisible = hasRange && visible.range;
  const shownCount = Number(historyVisible) + Number(forecastVisible) + Number(rangeVisible);
  const requestedPoint = futurePoints.find(p => p.months === Number(months));
  const defaultTime = requestedPoint?.time ?? lastTradeTime ?? rangeTime ?? futurePoints.at(-1)?.time ??
    basePoint?.time ?? firstTime;
  const selectedTime = pickedTime != null && pickedTime >= firstTime && pickedTime <= lastTime
    ? pickedTime : defaultTime;
  const selectedHistory = history.find(p => p.time === selectedTime && p.count > 0);
  const selectedForecast = futurePoints.find(p => p.time === selectedTime);
  const selectedBase = Boolean(basePoint && basePoint.time === selectedTime);
  // Months after the forecast base month have not happened yet, so a median (or "no trades") would be wrong.
  const selectedIsFuture = Boolean(basePoint && selectedTime > basePoint.time && !selectedHistory);
  const selectedRange = Boolean(range && rangeTime === selectedTime);
  const extremes = seriesExtremes(history);
  const hasQuantiles = hasContinuousBand(futurePoints);
  const activeBand = hasQuantiles ? futurePoints.map(p =>
    ({time: p.time, lower: p.lowPrice, upper: p.highPrice})) : [];
  const forecastLine = basePoint ? [basePoint, ...futurePoints] : [];
  const allPrices = [
    ...(range ? [range.low_price_manwon / 10000, range.high_price_manwon / 10000] : []),
    ...history.filter(p => p.price != null).map(p => p.price / 10000),
    ...forecastLine.map(p => p.price / 10000),
    ...activeBand.flatMap(b => [b.lower / 10000, b.upper / 10000])
  ];
  const minP = Math.min(...allPrices);
  const maxP = Math.max(...allPrices);
  const pad = Math.max((maxP - minP) * 0.1, 0.05);
  const low = Math.max(0, minP - pad);
  const high = maxP + pad;
  const yearPoint = range && futurePoints.find(p => p.months === 12);
  const labelled = Boolean(yearPoint);
  const right = labelled ? 336 : 436;
  const priceBottom = 152;
  const plotTop = 46;
  const volumeTop = priceBottom + 14;
  const volumeHeadY = volumeTop + 9;
  const volumeBarTop = volumeTop + 14;
  const volumeBottom = volumeBarTop + 34;
  const axisY = hasHistory ? volumeBottom + 17 : priceBottom + 22;
  const svgHeight = hasHistory ? volumeBottom + 31 : priceBottom + 34;
  const x = t => firstTime === lastTime ? 240 : 52 + (t - firstTime) / (lastTime - firstTime) * (right - 52);
  const y = eok => priceBottom - (eok - low) / (high - low) * (priceBottom - plotTop);
  const yearHasBand = yearPoint && yearPoint.lowPrice != null && yearPoint.highPrice != null;
  const funnel = yearPoint ? [
    [yearPoint.time, yearHasBand ? yearPoint.highPrice : yearPoint.price],
    [rangeTime, range.high_price_manwon], [rangeTime, range.low_price_manwon],
    [yearPoint.time, yearHasBand ? yearPoint.lowPrice : yearPoint.price]
  ].map(([t, price]) => x(t) + "," + y(price / 10000)).join(" ") : null;
  const rangeEndLabels = labelled ? spreadLabels([
    ...(rangeVisible ? [["상단", range.high_price_manwon, "#346588"], ["하단", range.low_price_manwon, "#346588"]] : [])
  ].map(([name, price, color]) => ({name, price, color, at: y(price / 10000)})), 17, 20, priceBottom) : [];
  const envelope = activeBand.length && basePoint
    ? [{time: basePoint.time, lower: basePoint.price, upper: basePoint.price}, ...activeBand] : [];
  const polygon = envelope.length > 1 ? [
    ...envelope.map(p => x(p.time) + "," + y(p.upper / 10000)),
    ...[...envelope].reverse().map(p => x(p.time) + "," + y(p.lower / 10000))
  ].join(" ") : null;
  // A new home draws its chart again; a new period or a toggled series of the same home does not redraw the rest.
  const drawKey = basePoint ? basePoint.label + ":" + basePoint.price : "trades";
  const baseTime = basePoint?.time ?? null;
  const ticks = [firstTime];
  const tickGap = labelled ? 64 : 54;
  if (baseTime != null && baseTime > firstTime && baseTime < lastTime) {
    if (x(baseTime) - x(firstTime) > tickGap && x(lastTime) - x(baseTime) > tickGap) ticks.push(baseTime);
  }
  if (lastTime !== firstTime) ticks.push(lastTime);

  let previousTraded = null;
  const historyMarks = historyVisible ? history.map(p => {
    if (!(p.count > 0) || p.price == null) return null;
    const previous = previousTraded;
    previousTraded = p;
    return <g key={"h-" + p.time}>
      {previous && p.time - previous.time <= 3 &&
        <line x1={x(previous.time)} y1={y(previous.price / 10000)}
          x2={x(p.time)} y2={y(p.price / 10000)} stroke="#5B6673" strokeWidth="1.6"/>}
      <circle cx={x(p.time)} cy={y(p.price / 10000)} r={p.time === selectedTime ? 4 : 2.8}
        fill="#5B6673" stroke={p.time === selectedTime ? "#fff" : "none"} strokeWidth="1.4"/>
    </g>;
  }) : [];

  const extremeLabelWidth = text => [...text].reduce((sum, ch) => sum + (ch.charCodeAt(0) > 255 ? 10.5 : 6.3), 0);
  // Extremes live in their own two-row band above the plot, so they can never collide with
  // each other, the plot border, the forecast-end label, or the range labels.
  const extremeLabels = extremes && historyVisible ? [
    {name: "high", time: extremes.high.time, text: "월 중앙값 최고 " + formatEok(extremes.high.price), y: 14},
    {name: "low", time: extremes.low.time, text: "월 중앙값 최저 " + formatEok(extremes.low.price), y: 29}
  ] : [];
  const lastFuture = futurePoints[futurePoints.length - 1];
  const forecastEndLabel = forecastVisible && lastFuture ? {
    x: Math.min(right - 2, Math.max(60, x(lastFuture.time) - 5)),
    y: Math.max(plotTop + 10, y(lastFuture.price / 10000) - 13)
  } : null;
  const maxCount = Math.max(0, ...history.map(p => Number(p.count) || 0));
  const barWidth = firstTime === lastTime ? 8
    : Math.max(1, Math.min(9, ((right - 52) / (lastTime - firstTime)) * 0.62));
  const volumeBars = historyVisible && hasHistory ? history.map((p, i) => {
    if (!(Number(p.count) > 0)) return null;
    const height = (Number(p.count) / maxCount) * (volumeBottom - volumeBarTop);
    const left = Math.max(52, Math.min(right - barWidth, x(p.time) - barWidth / 2));
    return <rect key={"vol-" + p.time} className={"volume-bar" + (p.time === selectedTime ? " active" : "")}
      x={left} y={volumeBottom - height} width={barWidth} height={height} rx="1.2"
      style={{animationDelay: Math.round(i / history.length * 900) + "ms"}}/>;
  }) : [];

  // Every month with a value gets a full-height column, so the card does not need the mouse on a 3px dot.
  const monthCards = new Map();
  const atMonth = (time, price) => {
    if (!monthCards.has(time)) monthCards.set(time, {time, price, card: {title: monthLabel(time), rows: []}});
    return monthCards.get(time).card;
  };
  if (historyVisible) for (const p of history) if (p.count > 0 && p.price != null)
    atMonth(p.time, p.price).rows.push(["월 중앙값", formatWon(p.price)], ["거래", p.count + "건"]);
  if (forecastVisible && basePoint) atMonth(basePoint.time, basePoint.price).rows.push([BASE_LABEL, formatWon(basePoint.price)]);
  if (forecastVisible) for (const p of futurePoints) {
    const card = atMonth(p.time, p.price), {value, rows, ...rest} = forecastCard(p);
    // A month that already has trades keeps them, and the forecast joins as one more row.
    Object.assign(card, rest, card.rows.length ? {rows: [...card.rows, ["예측", value], ...rows]} : {value, rows});
  }
  const monthHits = [...monthCards.values()].sort((a, b) => a.time - b.time).map(({time, price, card}, i, all) => {
    const at = x(time), near = other => other ? Math.min(28, Math.abs(x(other.time) - at) / 2) : 16;
    const left = near(all[i - 1]);
    return <g key={"hit-" + time} className="chart-hit" {...hint(card)}>
      <path d={`M${at - left} ${plotTop - 4}H${at + near(all[i + 1])}V${hasHistory ? volumeBottom : priceBottom}H${at - left}Z`} fill="transparent"/>
      <circle data-hint-point="" cx={at} cy={y(price / 10000)} r="7"/>
    </g>;
  });

  const onKeyDown = event => {
    const target = timelineMonthForKey(allTimes, selectedTime, event.key);
    if (target != null) { event.preventDefault(); setPickedTime(target); }
  };
  const pickFromPointer = event => {
    if (firstTime === lastTime) { setPickedTime(firstTime); return; }
    const box = event.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    const px = Math.max(52, Math.min(right, (event.clientX - box.left) / box.width * 460));
    setPickedTime(Math.round(firstTime + (px - 52) / (right - 52) * (lastTime - firstTime)));
  };
  const toggle = (key, label) => <label className="chart-toggle" key={key}>
    <input type="checkbox" checked={visible[key]}
      onChange={event => setVisible(current => ({...current, [key]: event.target.checked}))}/>{label}
  </label>;

  return <section className="forecast-timeline">
    <div className="chart-summary" aria-live="polite" aria-atomic="true">
      <div className="chart-summary-month"><span>선택한 달</span><strong>{monthLabel(selectedTime)}</strong></div>
      <dl className="chart-summary-values">
        {!selectedIsFuture && <div><dt>월 중앙값</dt><dd>{selectedHistory
          ? <>{formatWon(selectedHistory.price)} <small>거래 {selectedHistory.count}건</small></>
          : "거래 없음"}</dd></div>}
        {selectedForecast && <div className="chart-summary-forecast">
          <dt>{forecastLabel(selectedForecast.months)}</dt>
          <dd>{formatWon(selectedForecast.price)} <small>기준가 대비{" "}
            <span className={changeClass(selectedForecast.returnPercent)}>{formatChange(selectedForecast.returnPercent)}</span>
          </small></dd>
        </div>}
        {basePoint && selectedBase && <div><dt>{BASE_LABEL}</dt><dd>{formatWon(basePoint.price)}</dd></div>}
        {range && selectedRange && <div><dt>{RANGE24_LABEL}</dt>
          <dd>{formatEok(range.low_price_manwon)} ~ {formatEok(range.high_price_manwon)}</dd></div>}
      </dl>
    </div>
    <div className="chart-toggles" role="group" aria-label="차트 표시 항목">
      {hasHistory && toggle("history", "실거래")}
      {hasForecast && toggle("forecast", "예측")}
      {hasRange && toggle("range", RANGE24_LABEL)}
    </div>
    {shownCount === 0 ? <p className="chart-empty" role="status">표시할 항목을 하나 이상 고르세요.</p>
      : <figure ref={figureRef} className={"price-chart" + (labelled ? " labelled-chart" : "") + waiting}>
        <figcaption>실거래 추이 및 예측 (억 원)</figcaption>
        <svg className="timeline-chart" viewBox={"0 0 460 " + svgHeight} role="img" tabIndex={0}
          aria-label={(range ? "월별 실거래가 중앙값과 24개월 후 매매가 범위" : "월별 실거래가 중앙값과 기간별 예측 매매가") +
            ". 좌우 화살표로 달을 이동하고 Home과 End로 처음과 끝을 선택합니다."}
          onKeyDown={onKeyDown} onClick={pickFromPointer}>
          {[low, (low + high) / 2, high].map(v => <g key={v}>
            <line x1="52" x2={right} y1={y(v)} y2={y(v)} stroke="#E5E8EB"/>
            <text x="46" y={y(v) + 4} textAnchor="end">{v.toFixed(v < 100 ? 2 : 0)}</text>
          </g>)}
          {basePoint && <line x1={x(basePoint.time)} x2={x(basePoint.time)} y1={plotTop - 4} y2={priceBottom}
            stroke="#D1D6DB" strokeDasharray="3 3"/>}
          <line className="chart-picked-line" x1={x(selectedTime)} x2={x(selectedTime)} y1={plotTop - 4} y2={priceBottom}/>
          {funnel && rangeVisible && <g key={"funnel-" + drawKey} className="draw-forecast" {...rangeHint(range, rangeTime)}>
            <polygon className="range-funnel" points={funnel} fill="#a6c8dc" fillOpacity="0.6"/>
            <line x1={x(rangeTime)} x2={x(rangeTime)} y1={y(range.high_price_manwon / 10000)}
              y2={y(range.low_price_manwon / 10000)} stroke="#346588" strokeWidth="3"/>
          </g>}
          {range && !funnel && rangeVisible && <rect x={x(rangeTime) - 8} y={y(range.high_price_manwon / 10000)} width="16"
            height={y(range.low_price_manwon / 10000) - y(range.high_price_manwon / 10000)}
            fill="#a6c8dc" stroke="#346588" rx="2" {...rangeHint(range, rangeTime)}/>}
          {polygon && forecastVisible && <polygon points={polygon} fill="#a6c8dc" fillOpacity="0.45" key={"band-" + drawKey} className="draw-forecast" {...hint("80% 예측 범위(10~90백분위)")}/>}
          {historyVisible && <g key={"history-" + drawKey} className="draw-history">{historyMarks}</g>}
          {forecastVisible && <g key={"forecast-" + drawKey} className="draw-forecast">
          {forecastLine.map((p, i) => i > 0 && adjacentForecastMonths(forecastLine[i - 1].months, p.months) && <line key={"fl-" + p.time}
            x1={x(forecastLine[i - 1].time)} y1={y(forecastLine[i - 1].price / 10000)}
            x2={x(p.time)} y2={y(p.price / 10000)} stroke="#047857" strokeWidth="2.2" strokeDasharray="5 4"/>)}
          {basePoint && <circle cx={x(basePoint.time)} cy={y(basePoint.price / 10000)} r="3.5"
            fill="#fff" stroke="#047857" strokeWidth="2"/>}
          {futurePoints.map(p => {
            const active = selectedTime === p.time;
            return <circle key={"fp-" + p.months} className={"forecast-dot" + (active ? " active" : "")}
              cx={x(p.time)} cy={y(p.price / 10000)} r={active ? 6 : 4.5}
              fill={active ? "#191F28" : "#047857"} stroke="#fff" strokeWidth="1.5"/>;
          })}
          </g>}
          {extremeLabels.map(label => {
            const px = x(label.time), width = extremeLabelWidth(label.text);
            const onLeft = px <= (52 + right) / 2;
            const textX = onLeft ? Math.min(Math.max(52, px), Math.max(52, right - width))
              : Math.max(52 + width, Math.min(right, px));
            return <text key={label.name + drawKey} className="chart-extreme-label draw-label" x={textX} y={label.y}
              textAnchor={onLeft ? "start" : "end"}>{label.text}</text>;
          })}
          {forecastEndLabel && <text key={"end-" + drawKey} className="forecast-end-label draw-label" x={forecastEndLabel.x} y={forecastEndLabel.y}
            textAnchor="end">예측</text>}
          {rangeEndLabels.map(label => <g key={label.name} className="chart-end-label">
            <path d={`M${right + (funnel || !range ? 3 : 9)} ${label.at}L${right + 15} ${label.y}`} fill="none" stroke={label.color} strokeWidth="1.4"/>
            <text x={right + 18} y={label.y + 5}>{label.name} {label.price < 1000000 ? formatEok(label.price) : Math.round(label.price / 10000) + "억"}</text>
          </g>)}
          {hasHistory && historyVisible && <g key={"volume-" + drawKey} className="volume-bars">
            <text x="52" y={volumeHeadY}>거래량(건)</text>
            <text x={right} y={volumeHeadY} textAnchor="end">최댓값 {maxCount}건</text>
            {volumeBars}
          </g>}
          <g>{monthHits}</g>
          {ticks.map(t => <text key={"t-" + t} x={x(t)} y={axisY} textAnchor="middle">{monthLabel(t)}</text>)}
        </svg>
        {funnel && rangeVisible && <p className="chart-note">1년까지는 예측값, 1~2년은 24개월 참고 범위까지 이어 그린 표시입니다. 중간 달의 범위를 계산한 값은 아닙니다.</p>}
        {range && !funnel && rangeVisible && <p className="chart-note">파란 막대는 24개월 후 매매가의 참고 범위입니다.</p>}
      </figure>}
    {!hideCaution && hasOneYearForecast(futurePoints) &&
      <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
    {forecast && hasQuantiles && forecastVisible &&
      <p className="chart-note" role="note">{funnel ? "12개월까지의 음영은" : "음영 구간은"} 보정된 80% 예측 범위(10~90백분위)입니다. 장기일수록 거시·공급 변수에 따른 불확실성이 커집니다.</p>}
    <p className="chart-basis">실거래: 국토교통부 실거래가 월 중앙값{forecast ? ` · 예측 기준 ${forecast.as_of}` : ""}</p>
  </section>;
}

// Combined deposit timeline kept verbatim for the jeonse down-payment check. saleBase(매매 중앙값)를 주면
// 보증금 선과 24개월 하락 가정 선을 겹치고 세로축을 0부터 그린다.
const DepositTimeline = React.memo(function DepositTimeline({ rows, forecast: rawForecast, months, hideCaution = false,
  saleBase = null, dropPrice = null, deposit = null, startMonth = null }) {
  const forecast = useMemo(() => sanitizeForecast(rawForecast), [rawForecast]);
  const range = months === 24 && forecast?.range_24;
  const rangeTime = range && monthNum(range.as_of) + 24;
  const overlay = saleBase > 0 && dropPrice != null;
  const hasDeposit = overlay && deposit > 0;
  const overlayTime = overlay ? monthNum(forecast?.as_of ?? startMonth) : null;
  const [picked, setPicked] = useState(null);
  const [figureRef, waiting] = useSeen();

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
    <figure ref={figureRef} className={"price-chart" + (labelled ? " labelled-chart" : "") + waiting}>
      <figcaption>{overlay ? `실거래·예측과 ${hasDeposit ? "내 보증금" : "하락 가정"} (억 원)` : "실거래 추이 및 예측 (억 원)"}</figcaption>
      <svg viewBox={"0 0 460 " + (bottom + 34)} role="img" aria-label={(range ? "월별 실거래가 중앙값과 24개월 후 매매가 범위" : "월별 실거래가 중앙값과 기간별 예측 매매가") +
        (hasDeposit ? ", 내 보증금" : "") + (overlay ? ", 내가 정한 하락 가정" : "")}>
        {[low, (low + high) / 2, high].map(v => <g key={v}>
          <line x1="52" x2={right} y1={y(v)} y2={y(v)} stroke="#E5E8EB"/>
          <text x="46" y={y(v) + 4} textAnchor="end">{v.toFixed(v < 100 ? 2 : 0)}</text>
        </g>)}
        {basePoint && <line x1={x(basePoint.time)} x2={x(basePoint.time)} y1="20" y2={bottom}
          stroke="#D1D6DB" strokeDasharray="3 3"/>}
        {funnel && <g className="draw-forecast" {...rangeHint(range, rangeTime)}>
          <polygon className="range-funnel" points={funnel} fill="#a6c8dc" fillOpacity="0.6"/>
          <line x1={x(rangeTime)} x2={x(rangeTime)} y1={y(range.high_price_manwon / 10000)}
            y2={y(range.low_price_manwon / 10000)} stroke="#346588" strokeWidth="3"/>
        </g>}
        {range && !funnel && <rect x={x(rangeTime) - 8} y={y(range.high_price_manwon / 10000)} width="16"
          height={y(range.low_price_manwon / 10000) - y(range.high_price_manwon / 10000)}
          fill="#a6c8dc" stroke="#346588" rx="2" {...rangeHint(range, rangeTime)}/>}
        {polygon && <polygon points={polygon} fill="#a6c8dc" fillOpacity="0.45" className="draw-forecast" {...hint("80% 예측 범위(10~90백분위)")}/>}
        {hasDeposit && <line x1="52" x2={right} y1={y(deposit / 10000)} y2={y(deposit / 10000)}
          stroke="#5952a4" strokeWidth="2.4" {...hint({title: "내 보증금", value: formatWon(deposit)})}/>}
        {history.length > 0 && <g className="draw-history">{history.map((p, i) => <g key={"h-" + p.time}>
          {i > 0 && p.time - history[i - 1].time <= 3 &&
            <line x1={x(history[i - 1].time)} y1={y(history[i - 1].price / 10000)}
              x2={x(p.time)} y2={y(p.price / 10000)} stroke="#5B6673" strokeWidth="1.6"/>}
          <circle cx={x(p.time)} cy={y(p.price / 10000)} r="2.6" fill="#5B6673" stroke="transparent" strokeWidth="8"
            {...hint({title: p.label, rows: [["월 중앙값", formatWon(p.price)], ["거래", p.count + "건"]]})}/>
        </g>)}</g>}
        {basePoint && <g className="draw-forecast">
        {forecastLine.map((p, i) => i > 0 && adjacentForecastMonths(forecastLine[i - 1].months, p.months) && <line key={"fl-" + p.time}
          x1={x(forecastLine[i - 1].time)} y1={y(forecastLine[i - 1].price / 10000)}
          x2={x(p.time)} y2={y(p.price / 10000)} stroke="#047857" strokeWidth="2.2" strokeDasharray="5 4"/>)}
        {basePoint && <circle cx={x(basePoint.time)} cy={y(basePoint.price / 10000)} r="3.5"
          fill="#fff" stroke="#047857" strokeWidth="2"
          {...hint({title: basePoint.label, rows: [[BASE_LABEL, formatWon(basePoint.price)]]})}/>}
        {futurePoints.map(p => {
          const active = picked === p.months;
          const desc = `${p.horizon} (${p.label}) · ${formatWon(p.price)} · ${formatChange(p.returnPercent)}`;
          const caution = oneYearCautionFor(p);
          return <circle key={"fp-" + p.months} className={"forecast-dot" + (active ? " active" : "")}
            cx={x(p.time)} cy={y(p.price / 10000)} r={active ? 6 : 4.5}
            fill={active ? "#191F28" : "#047857"} stroke="#fff" strokeWidth="1.5"
            tabIndex={0} role="button" aria-label={caution ? `${desc} · ${caution}` : desc}
            onClick={() => setPicked(p.months)}
            onFocus={() => setPicked(p.months)}
            onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setPicked(p.months); } }}
            {...hint(forecastCard(p))}/>;
        })}
        </g>}
        {overlay && <line x1={x(overlayTime)} x2={right} y1={y(saleBase / 10000)} y2={y(dropPrice / 10000)}
          stroke="#b3400e" strokeWidth="3" strokeLinecap="round" strokeDasharray="0.1 5.5"
          {...hint({title: "내가 정한 하락 가정", value: `${formatWon(saleBase)} → ${formatWon(dropPrice)}`})}/>}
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

export const ForecastTimeline = React.memo(function ForecastTimeline(props) {
  return Number(props.saleBase) > 0 ? <DepositTimeline {...props}/> : <PriceTimeline {...props}/>;
});

export const colors = ["#047857", "#994b19", "#5952a4", "#9c3457"];

function comparisonSeries(column) {
  const history = monthlySeries(column.data?.trades || []).filter(p => p.count > 0 && p.price != null);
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
  return {label: column.item.name + " " + groupPyeongLabel(column.item), history, future};
}

// Each ranked color also has a different point shape, so the series never rely on color alone.
export function ComparisonPoint({ index, x, y, r, color, hollow = false }) {
  const paint = {fill: hollow ? "#fff" : color, stroke: hollow ? color : "none", strokeWidth: hollow ? 1.5 : 0};
  if (index % 4 === 0) return <circle cx={x} cy={y} r={r} {...paint}/>;
  if (index % 4 === 1) return <rect x={x - r} y={y - r} width={r * 2} height={r * 2} rx={r * 0.22} {...paint}/>;
  if (index % 4 === 2) return <path d={`M${x} ${y - r}L${x + r} ${y}L${x} ${y + r}L${x - r} ${y}Z`} {...paint}/>;
  return <path d={`M${x} ${y - r}L${x + r} ${y + r}L${x - r} ${y + r}Z`} {...paint}/>;
}

export function ComparisonChart({ columns, initialMode = "price", hideCaution = false }) {
  const [mode, setMode] = useState(initialMode === "index" ? "index" : "price");
  const [figureRef, waiting] = useSeen();
  const series = useMemo(() => columns.map(comparisonSeries), [columns]);
  const base = commonBase(series.map(s => s.history));
  const hasCommon = Boolean(base);
  useEffect(() => { if (mode === "index" && !hasCommon) setMode("price"); }, [mode, hasCommon]);
  const effectiveMode = mode === "index" && base ? "index" : "price";
  const shown = series.map((s, i) => {
    const baseValue = base?.values[i];
    const from = effectiveMode === "index" ? base.time : -Infinity;
    return {...s, baseValue,
      history: s.history.filter(p => p.time >= from),
      future: s.future.filter(p => p.time >= from)};
  });
  const allPoints = shown.flatMap(s => [...s.history, ...s.future]);
  if (!allPoints.length) return null;
  const times = allPoints.map(p => p.time);
  const yVal = (p, i) => effectiveMode === "index"
    ? p.price / shown[i].baseValue * 100 : p.price / 10000;
  const values = shown.flatMap((s, i) => [...s.history, ...s.future].map(p => yVal(p, i)));
  const first = Math.min(...times), last = Math.max(...times);
  const min = Math.min(...values), max = Math.max(...values);
  const margin = Math.max((max - min) * 0.08, effectiveMode === "index" ? 1 : 0.02);
  const low = effectiveMode === "index" ? min - margin : Math.max(0, min - margin), high = max + margin;
  const x = t => first === last ? 300 : 60 + (t - first) * 480 / (last - first);
  const y = v => 150 - (v - low) * 132 / (high - low);
  const formatY = v => effectiveMode === "index" ? v.toFixed(1) : v.toFixed(2);
  const tickTimes = [first];
  if (effectiveMode === "index" && base && base.time > first && base.time < last &&
      x(base.time) - x(first) > 60 && x(last) - x(base.time) > 60) tickTimes.push(base.time);
  if (last !== first) tickTimes.push(last);
  const badges = spreadLabels(shown.map((s, i) => {
    const lastPoint = [...s.history, ...s.future].sort((a, b) => a.time - b.time).at(-1);
    if (!lastPoint) return null;
    const at = Math.max(14, Math.min(160, y(yVal(lastPoint, i))));
    return {index: i, color: colors[i % colors.length], at, x: Math.min(554, Math.max(62, x(lastPoint.time) + 10))};
  }).filter(Boolean), 16, 14, 162);
  const allReady = columns.every(column => column.data && !column.data.error);
  const baseReason = columns.some(column => column.data?.error)
    ? "자료를 불러오지 못한 단지가 있어 공통 시작월을 계산할 수 없습니다."
    : allReady ? "모든 단지에 거래가 있는 공통 달이 없어 공통 시작월=100을 표시할 수 없습니다."
      : "단지별 자료를 모두 불러온 뒤 공통 시작월을 계산할 수 있습니다.";
  return <figure ref={figureRef} className={"price-chart comparison-chart" + waiting}>
    <div className="comparison-chart-head">
      <figcaption>{effectiveMode === "index"
        ? `단지별 실거래 추이 및 예측 (공통 시작월=${base.label}을 100으로 환산)`
        : "단지별 실거래 추이 및 예측 (억 원)"}</figcaption>
      <div className="axis-toggle" role="group" aria-label="세로축 기준">
        <button type="button" className="chip" aria-pressed={effectiveMode === "price"}
          onClick={() => setMode("price")}>가격(억)</button>
        <button type="button" className="chip" aria-pressed={effectiveMode === "index"}
          disabled={!hasCommon} aria-describedby={!hasCommon ? "comparison-base-reason" : undefined}
          onClick={() => setMode("index")}>공통 시작월=100</button>
      </div>
    </div>
    {!hasCommon && <p id="comparison-base-reason" className="comparison-base-note" role="status">{baseReason}</p>}
    {effectiveMode === "index" && <p className="comparison-base-month">공통 시작월 {base.label}=100</p>}
    <svg viewBox="0 0 594 180" role="img"
      aria-label={effectiveMode === "index"
        ? `${base.label}을 100으로 환산해 같은 기간과 축으로 비교한 월별 실거래가와 예측`
        : "같은 기간과 축으로 비교한 월별 실거래가와 예측"}>
      {[low, (low + high) / 2, high].map(v => <g key={v}><line x1="60" x2="540" y1={y(v)} y2={y(v)} stroke="#E5E8EB"/>
        <text x="53" y={y(v) + 4} textAnchor="end">{formatY(v)}</text></g>)}
      {tickTimes.map(t => <text key={t} x={x(t)} y="173" textAnchor="middle">{monthLabel(t)}</text>)}
      {shown.map(({history, future}, i) => {
        const color = colors[i % colors.length];
        let previous = null;
        const historyNodes = history.map(p => {
          const prior = previous;
          previous = p;
          const cy = y(yVal(p, i));
          return <g key={"h-" + p.time}>
            {prior && p.time - prior.time <= 3 && <line x1={x(prior.time)} y1={y(yVal(prior, i))}
              x2={x(p.time)} y2={cy} stroke={color} strokeWidth="1.6"/>}
            <g {...hint({title: shown[i].label, rows: [[p.label + " 월 중앙값", formatWon(p.price)],
              ...(effectiveMode === "index" ? [["공통 시작월=100", yVal(p, i).toFixed(1)]] : [])]})}>
              <circle cx={x(p.time)} cy={cy} r="6" fill="transparent"/>
              <ComparisonPoint index={i} x={x(p.time)} y={cy} r={history.length > 60 ? 1.5 : 2.8} color={color}/></g>
          </g>;
        });
        const futureNodes = future.map((p, j) => <g key={"f-" + p.time}>
          {j > 0 && adjacentForecastMonths(future[j - 1].months, p.months) && <line
            x1={x(future[j - 1].time)} y1={y(yVal(future[j - 1], i))}
            x2={x(p.time)} y2={y(yVal(p, i))} stroke={color} strokeWidth="2" strokeDasharray="5 4"/>}
          <g {...hint({title: shown[i].label, rows: [[p.label + " " + (p.isBase ? BASE_LABEL : forecastLabel(p.months)), formatWon(p.price)],
            ...(effectiveMode === "index" ? [["공통 시작월=100", yVal(p, i).toFixed(1)]] : [])],
            note: p.isBase ? undefined : oneYearCautionFor(p) || undefined})}>
            <circle cx={x(p.time)} cy={y(yVal(p, i))} r="7" fill="transparent"/>
            <ComparisonPoint index={i} x={x(p.time)} y={y(yVal(p, i))} r={p.isBase ? 2.8 : 3.6}
              color={color} hollow={p.isBase}/></g>
        </g>);
        return <g key={shown[i].label + i}>{history.length > 0 && <g className="draw-history">{historyNodes}</g>}
          {future.length > 0 && <g className="draw-forecast">{futureNodes}</g>}</g>;
      })}
      {badges.map(badge => <g key={badge.index} className="comparison-end-number draw-label">
        <circle cx={badge.x} cy={badge.y} r="7.5" fill={badge.color} stroke="#fff" strokeWidth="1.5"/>
        <text x={badge.x} y={badge.y + 3.5} textAnchor="middle" fill="#fff" fontSize="10" fontWeight="700">{badge.index + 1}</text>
      </g>)}
    </svg>
    <ul className="comparison-legend">{shown.map(({label, history, future}, i) => <li key={i}>
      <span className="comparison-legend-number" style={{background: colors[i % colors.length]}}>{i + 1}</span>{label}
      {!history.length && !future.length && (columns[i].data ? " · 자료 없음" : " · 조회 중")}
    </li>)}</ul>
    <small>{effectiveMode === "index"
      ? `${base.label}의 월 중앙값을 100으로 두고 실거래와 예측을 같은 기준으로 환산했습니다.`
      : "실선은 월별 실거래 중앙값, 점선은 모델 기준가에서 각 기간 예측가까지의 추이입니다."}</small>
    {!hideCaution && series.some(s => hasOneYearForecast(s.future)) &&
      <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
  </figure>;
}
