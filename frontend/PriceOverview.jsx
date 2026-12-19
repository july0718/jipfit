import React from "react";

import {
  BASE_LABEL,
  RANGE24_LABEL,
  TRADE_LABEL,
  changeClass,
  forecastLabel,
  formatChange,
  formatEok,
  rangeCoverageLabel,
  recentTradesLabel,
  targetMonth,
  unitAreaLabel
} from "./display.mjs";

const positive = value => value != null && Number.isFinite(Number(value)) && Number(value) > 0;
const finite = value => value != null && Number.isFinite(Number(value));

// The 24-month summary keeps its one-decimal eok wording. The compact reference line uses the same
// wording so the range reads identically whether or not 24 months is the chosen horizon.
const eok1 = value => (Number(value) / 10000).toFixed(1) + "억";
const signedPercent = value => (value > 0 ? "+" : "") + Number(value).toFixed(1) + "%";

function hasValidRange24(range) {
  return Boolean(range) && typeof range.as_of === "string"
    && positive(range.low_price_manwon) && positive(range.high_price_manwon)
    && Number(range.low_price_manwon) < Number(range.high_price_manwon)
    && finite(range.low_return_percent) && finite(range.high_return_percent)
    && finite(range.coverage_pct) && finite(range.validation_n);
}

// Same content as the previous Range24Summary, with the coverage label now naming the historical check.
// This is the left column only, so .forecast-summary never contains the latest-trade column.
function Range24Summary({ range }) {
  return <div className="forecast-summary price-overview-forecast" aria-live="polite">
    <span>24개월 후 매매가 범위 · {targetMonth(range.as_of, 24)}</span>
    <strong>{eok1(range.low_price_manwon)} ~ {eok1(range.high_price_manwon)}</strong>
    <small>예측 기준 대비 {signedPercent(range.low_return_percent)} ~ {signedPercent(range.high_return_percent)}</small>
    <p className="confidence-badge">{rangeCoverageLabel(range)}</p>
    <p className="confidence-note">실측 포함률은 과거 검증 사례 {Number(range.validation_n).toLocaleString("ko-KR")}건 중 실제 가격이 제시한 범위에 들어온 비율이에요.
      24개월 뒤에는 시장 변화로 불확실성이 커져 실제 거래 가격이 이 범위를 벗어날 수 있어요.</p>
  </div>;
}

// Left column for 3, 6 and 12 months: the forecast price and its change against the forecast base price.
function ForecastColumn({ data, forecast, months }) {
  const low = forecast.low_price_manwon, high = forecast.high_price_manwon;
  const hasRange = positive(low) && positive(high) && Number(low) <= Number(high);
  // The small reference line only needs the two prices; the full 24-month card needs a clean range.
  const range24 = data.range_24;
  const hasRange24 = Boolean(range24) && positive(range24.low_price_manwon) && positive(range24.high_price_manwon);
  const changeTone = changeClass(forecast.return_percent);
  return <div className="price-overview-forecast" aria-live="polite">
    <span className="price-overview-label">{forecastLabel(months)} · {targetMonth(data.as_of, months)}</span>
    <strong className="price-overview-price">{formatEok(forecast.price_manwon)}</strong>
    <p className={["price-overview-basis", changeTone].filter(Boolean).join(" ")}>
      {`${BASE_LABEL} ${formatEok(data.reference_price_manwon)} 대비 ${formatChange(forecast.return_percent)}`}
    </p>
    {hasRange && <p className="price-overview-range">
      {`80% 예상 범위 ${formatEok(low)} ~ ${formatEok(high)}`}
    </p>}
    {hasRange24 && <p className="price-overview-range24">
      {`${RANGE24_LABEL} ${eok1(range24.low_price_manwon)} ~ ${eok1(range24.high_price_manwon)}`}
    </p>}
  </div>;
}

export default function PriceOverview({ home, data, forecast, months, count1y, latest, unit }) {
  const horizon = months != null && Number.isFinite(Number(months)) ? Number(months) : null;
  // `data` is the forecast response and `forecast` the row for the chosen horizon. If only one is passed,
  // the other is read from it, so the columns still work while the parent is loading or has no forecast.
  const info = data ?? (Array.isArray(forecast?.forecasts) ? forecast : null);
  const selected = (forecast && horizon != null && Number(forecast.months) === horizon ? forecast : null)
    ?? (info?.forecasts || []).find(row => horizon != null && Number(row?.months) === horizon)
    ?? null;
  const range = horizon === 24 && hasValidRange24(info?.range_24) ? info.range_24 : null;
  const hasForecast = !range && selected != null && info != null
    && typeof info.as_of === "string" && positive(info.reference_price_manwon)
    && positive(selected.price_manwon) && finite(selected.return_percent);

  // `latest` is already the latest non-cancelled trade; the guard keeps a cancelled row from ever showing.
  const trade = latest && !latest.is_cancelled ? latest : null;
  const waitingForTrades = trade == null && count1y == null;
  const floor = trade?.floor != null && trade.floor !== "" ? trade.floor + "층" : null;
  const meta = trade ? [unitAreaLabel(home, unit), floor].filter(Boolean).join(" · ") : null;

  return <section className="price-overview" aria-label="예측가와 최근 실거래">
    {range ? <Range24Summary range={range}/>
      : hasForecast ? <ForecastColumn data={info} forecast={selected} months={horizon}/>
      : <div className="price-overview-forecast is-empty" aria-live="polite">
          {horizon != null && <span className="price-overview-label">{forecastLabel(horizon)}</span>}
          <strong className="price-overview-price">—</strong>
        </div>}

    <div className="price-overview-trade">
      <span className="price-overview-label">
        {trade?.contract_date ? `${TRADE_LABEL} · ${trade.contract_date}` : TRADE_LABEL}
      </span>
      {trade ? <>
        <strong className="price-overview-price">{formatEok(trade.price_manwon)}</strong>
        {meta && <p className="price-overview-meta">{meta}</p>}
      </> : waitingForTrades ? null : <p className="price-overview-empty">유효 거래 없음</p>}
      {count1y != null && <p className="price-overview-count">{recentTradesLabel(count1y)}</p>}
    </div>
  </section>;
}
