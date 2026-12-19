import React, { useEffect, useId, useMemo, useState } from "react";

import { ForecastTimeline } from "./PriceCharts";
import { DetailTabs, HoldingConditions, Scenario } from "./LongTerm";
import { Rentals } from "./Rentals";
import { sanitizeForecast } from "./publicForecast.mjs";
import { readTrades } from "./staticData";
import { tradeSummary } from "./tradeSummary.mjs";
import { TRADE_PAGE_SIZE, tradePage, tradePageCount } from "./tradePaging.mjs";
import { NearbyInfo } from "./NearbyInfo";
import { FutureInfo } from "./FutureInfo";
import { formatPp, pastError } from "./performance.mjs";
import { SCHOOL_LEVELS as schoolLevels, schoolAt } from "./housingAnalysis.mjs";
import {
  ONE_YEAR_FORECAST_CAUTION,
  MEDIUM_CONFIDENCE_BADGE,
  MEDIUM_CONFIDENCE_NOTE,
  formatArea,
  formatChange,
  formatEok,
  formatWon,
  changeClass,
  forecastPeriodLabel,
  groupPyeongLabel,
  hasOneYearForecast,
  horizonExplanation,
  schoolReferenceRows,
  horizonGroups,
  horizonLabel,
  isMediumConfidence,
  isOneYearHorizon,
  markerPyeongLabel,
  perPyeong,
  pyeongBasis,
  targetMonth,
  targetWindow,
  tradePyeongLabel,
  unitTypeLines
} from "./display.mjs";

export async function readApi(url, signal) {
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const failure = new Error(typeof error.detail === "string" ? error.detail : "서버에 연결할 수 없습니다.");
    failure.status = response.status;
    throw failure;
  }
  return response.json();
}

export async function readForecast(params, signal) {
  try {
    return sanitizeForecast(await readApi("/api/predict?" + params, signal));
  } catch (error) {
    if (error.status === 404 && error.message === "선택한 단지와 면적군의 모델 입력이 없습니다.") return null;
    throw error;
  }
}

const seoulTime = value => new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" });

const nearbyLabel = row => row ? row[0] + " · " + row[1] + " · " + row[2].toLocaleString("ko-KR") + " m" : "정보 없음";
const scaleFields = [
  ["총세대수", f => f?.households != null ? f.households.toLocaleString("ko-KR") + "세대" : "정보 없음"],
  ["세대당 주차대수", f => f?.parking != null ? f.parking.toFixed(2) + "대/세대" : "정보 없음"]
];
const distanceFields = [
  ["가까운 지하철역", f => nearbyLabel(f?.station)],
  ...schoolLevels.map(level => ["가까운 " + level, f => nearbyLabel(schoolAt(f, level))])
];

export const facilityFields = [...scaleFields, ...distanceFields];

function FacilityList({ fields, facilities }) {
  return <dl className="facility-details">
    {fields.map(([label, show]) => <React.Fragment key={label}>
      <dt>{label}</dt><dd>{show(facilities)}</dd>
    </React.Fragment>)}
  </dl>;
}

const TRADE_RANGES = [
  { years: 3, label: "최근 3년" },
  { years: 5, label: "최근 5년" },
  { years: 0, label: "전체" }
];

function useComplexInfo(complexId) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setDetail(null);
    setError("");
    readApi("/api/complex?" + new URLSearchParams({ complex_id: complexId }), controller.signal)
      .then(result => { if (!controller.signal.aborted) setDetail(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [complexId]);
  return { detail, error };
}

export function useForecast(complexId, areaGroup) {
  const [state, setState] = useState({ data: undefined, error: "" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    if (!complexId) return;
    setState({ data: undefined, error: "" });
    readForecast(new URLSearchParams({ complex_id: complexId, area_group: areaGroup }), controller.signal)
      .then(data => { if (!controller.signal.aborted) setState({ complexId, areaGroup, data, error: "" }); })
      .catch(err => { if (!controller.signal.aborted) setState({ complexId, areaGroup, data: undefined, error: err.message }); });
    return () => controller.abort();
  }, [complexId, areaGroup, attempt]);
  const current = state.complexId === complexId && state.areaGroup === areaGroup ? state : {};
  return { ...current, retry: () => setAttempt(n => n + 1) };
}

function useTrades(complexId, areaGroup) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setRows(null);
    setError("");
    readTrades(complexId, areaGroup, controller.signal)
      .then(result => { if (!controller.signal.aborted) setRows(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [complexId, areaGroup, attempt]);
  return { rows, error, retry: () => setAttempt(n => n + 1) };
}

function Contribution({ factor }) {
  return <div className={factor.key === "correction" ? "model-correction" : undefined}>
    <dt>{factor.label}</dt>
    <dd className={changeClass(factor.percent_points)}>{formatChange(factor.percent_points)}p</dd>
  </div>;
}

function ForecastExplanation({ explanation, months }) {
  const horizon = horizonExplanation(explanation, months);
  if (!horizon) return null;
  return <section className="forecast-explanation forecast-reasons drawer-section">
    <h4>왜 이렇게 예상했나요?</h4>
    <dl>
      <div><dt>{horizonLabel(months)} 후 평상시 예측</dt><dd>{formatChange(horizon.reference_percent)}</dd></div>
      {horizon.factors.map(factor => <Contribution key={factor.key} factor={factor}/>)}
      {horizon.correction && <Contribution factor={horizon.correction}/>}
      <div className="forecast-result"><dt>예상 변화율</dt><dd>{formatChange(horizon.return_percent)}</dd></div>
    </dl>
    {horizon.sentences.map((line, index) => <p key={index}>{line}</p>)}
    {explanation.regime && <strong>지역 국면 · {explanation.regime}</strong>}
    {explanation.regime_sentence && <p>{explanation.regime_sentence}</p>}
    {explanation.note && <small>{explanation.note}</small>}
  </section>;
}

const SCHOOL_ANALYSIS_NOTE = "같은 구 안에서 학군 상위 단지는 가격이 27~37% 높았지만, 이후 1년 상승률 차이는 해마다 달랐습니다(2019~2024 분석).";

function SchoolReference({ info }) {
  const rows = schoolReferenceRows(info);
  if (!rows) return null;
  return <>
  <section className="forecast-explanation forecast-reasons school-reference drawer-section">
    <h4>학군 참고 정보</h4>
    <p>예측에 쓰지 않은 참고 정보입니다. 재수 비율은 공시 '기타' 기준 추정치로, 실제 재수율과 다를 수 있습니다.</p>
    <strong>같은 구의 가까운 중학교 · 특목고·자사고 진학률</strong>
    <dl>{rows.schools.map(({ name, distance, rate }) =>
      <div key={name}><dt>{name} · {distance}</dt><dd>{rate}</dd></div>)}</dl>
    <p>단지에서 학교까지의 직선거리입니다. 배정 학교는 별도로 확인해 주세요.</p>
    <strong>{info.school_group} 학교군 · 서울 {info.group_count}개 학교군 중 비율이 높은 순</strong>
    <dl>{rows.group.map(({ label, rate, rank }) =>
      <div key={label}><dt>{label}</dt><dd>{rate} · {rank}위</dd></div>)}</dl>
    <small>{info.source}</small>
  </section>
  <small className="school-reference-note">{SCHOOL_ANALYSIS_NOTE}</small>
  </>;
}

function Range24Summary({ range }) {
  const percent = value => (value > 0 ? "+" : "") + value.toFixed(1) + "%";
  return <div className="forecast-summary" aria-live="polite">
    <span>24개월 후 매매가 범위 · {targetMonth(range.as_of, 24)}</span>
    <strong>{(range.low_price_manwon / 10000).toFixed(1)}억 ~ {(range.high_price_manwon / 10000).toFixed(1)}억</strong>
    <small>예측 기준 대비 {percent(range.low_return_percent)} ~ {percent(range.high_return_percent)}</small>
    <p className="confidence-badge">참고용 · 실측 포함률 약 {Math.round(range.coverage_pct)}%</p>
    <p className="confidence-note">실측 포함률은 과거 검증 사례 {range.validation_n.toLocaleString("ko-KR")}건 중 실제 가격이 제시한 범위에 들어온 비율이에요.
      24개월 뒤에는 시장 변화로 불확실성이 커져 실제 거래 가격이 이 범위를 벗어날 수 있어요.</p>
  </div>;
}

function Hero({ home, data, forecast, months }) {
  const price = home.marker_price_manwon;
  const hasRange = forecast.low_price_manwon != null && forecast.high_price_manwon != null;
  return <div className="forecast-hero" aria-live="polite">
    <span className="hero-label">{horizonLabel(months)} 후 예상 · {targetMonth(data.as_of, months)}</span>
    <p className="hero-line">
      <span>{price ? formatEok(price) : "—"}</span>
      <i aria-hidden="true">→</i>
      <strong>{formatEok(forecast.price_manwon)}</strong>
      <b className={changeClass(forecast.return_percent)}>({formatChange(forecast.return_percent)} · {horizonLabel(months)})</b>
    </p>
    {hasRange && <p className="hero-range">80% 예상 범위 <b>{formatEok(forecast.low_price_manwon)} ~ {formatEok(forecast.high_price_manwon)}</b></p>}
    <small className="hero-base">
      {price ? "현재가 = 최근 실거래가 " + [home.last_contract_date, markerPyeongLabel(home)].filter(Boolean).join(" · ")
        : "최근 실거래가 없음 · 유효 거래 없음"}
    </small>
  </div>;
}

export function ForecastCard({ home, data: raw, error, retry, lastSyncAt, report, onOpenPerformance, months, setMonths }) {
  const data = useMemo(() => sanitizeForecast(raw), [raw]);
  const [groupKey, setGroupKey] = useState("all");
  useEffect(() => { setGroupKey("all"); }, [data]);

  const groups = data ? horizonGroups(data.forecasts) : null;
  const hasInterval = Boolean(data?.forecasts.some(f => f.low_price_manwon != null && f.high_price_manwon != null));
  const rows = !data ? []
    : groups && groupKey !== "all"
      ? (groups.find(g => g.key === groupKey)?.forecasts || data.forecasts)
      : data.forecasts;

  const range = months === 24 && data?.range_24;
  const refHorizon = range ? null : months;
  const selectedForecast = data?.forecasts.find(f => f.months === months);
  const mae = refHorizon != null ? pastError(report, refHorizon) : null;
  const official = report?.backtest?.official;
  const pastErrorText = mae != null
    ? `${horizonLabel(refHorizon)} 예측 과거 평균오차 ${formatPp(mae)}` +
      (official?.test_start && official?.test_end ? ` (${official.test_start}~${official.test_end})` : "")
    : report
      ? "과거 오차 집계 준비 중" + (report.live?.first_month ? ` · 실시간 추적 ${report.live.first_month}부터 기록` : "")
      : null;
  const selectedIsOneYear = Boolean(selectedForecast && isOneYearHorizon(selectedForecast.months));

  return <section className="forecast-card" aria-label="매매가 예측">
    {data === null ? <>
      <div className="latest-trade-line">
        <span>최근 실거래가</span>
        {home.marker_price_manwon
          ? <><strong>{formatEok(home.marker_price_manwon)}</strong>
              <small>{[home.last_contract_date, markerPyeongLabel(home)].filter(Boolean).join(" · ")}</small></>
          : <small>유효 거래 없음</small>}
      </div>
      <p className="forecast-empty">
        선택한 면적군의 예측을 제공할 수 없어요. 거래가 부족하거나 모델 입력이 없는 경우에 해당할 수 있어요. 과거 거래는 계속 확인할 수 있어요.
      </p></> : error ? <p role="alert">
      예측 요청 실패 · {error} <button type="button" onClick={retry}>다시 예측</button>
    </p> : !data ? <p className="forecast-loading">예측값을 계산하고 있습니다.</p> : <>
      <div className="forecast-periods" aria-label="미래 전망 기간">{data.forecasts.map(f =>
        <button type="button" key={f.months} aria-pressed={months === f.months}
          onClick={() => setMonths(f.months)}>{forecastPeriodLabel(f)}</button>)}
        {data.range_24 && <button type="button" aria-pressed={months === 24}
          onClick={() => setMonths(24)}>24개월</button>}
      </div>
      {!range && isMediumConfidence(data) && <>
        <p className="confidence-badge" role="note">{MEDIUM_CONFIDENCE_BADGE}</p>
        <p className="confidence-note" role="note">{MEDIUM_CONFIDENCE_NOTE}</p>
      </>}
      {range ? <Range24Summary range={range}/> : selectedForecast && <>
        <Hero home={home} data={data} forecast={selectedForecast} months={months}/>
        {selectedIsOneYear && <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
        <p className="reference-note">
          <span className="info-mark" tabIndex={0} title="변동률은 예측 기준 가격 대비입니다. 최근 실거래 한 건과 다를 수 있어요.">ⓘ 기준가 차이</span>{" "}
          변동률은 예측 기준 가격 {formatWon(data.reference_price_manwon)}({data.as_of} 기준) 대비입니다.</p>
      </>}
    </>}

    <details className="forecast-drawer">
      <summary>예측 근거 · 검증 · 고지</summary>
      {data && !range && <>
        {selectedForecast && <ForecastExplanation explanation={data.explanation} months={months}/>}
        <SchoolReference info={data.explanation?.school_reference}/>
        <FutureInfo info={data.explanation?.future_info}/>
        <section className="drawer-section forecast-explanation">
          <h4>최근 실거래가와 예측 기준 가격은 왜 다른가요?</h4>
          <p>최근 실거래가는 실제로 체결된 한 건의 거래 가격이에요. 예측 기준 가격은 여러 거래와 시장 변화를 반영해 예측을 시작하는 가격이라 최근 한 건과 다를 수 있어요.</p>
        </section>
        <section className="drawer-section forecast-all-periods">
          <h4>전체 기간의 예상 가격</h4>
          {groups && <div className="horizon-tabs" role="tablist" aria-label="예측 기간 구분">
            <button type="button" role="tab" aria-selected={groupKey === "all"}
              onClick={() => setGroupKey("all")}>전체</button>
            {groups.map(tab => <button key={tab.key} type="button" role="tab"
              aria-selected={groupKey === tab.key} onClick={() => setGroupKey(tab.key)}>{tab.label}</button>)}
          </div>}
          <div className="forecast-table-wrap">
            <table className="forecast-table">
              <thead><tr>
                <th>기간</th>
                <th>대상 연월</th>
                <th>예상가</th>
                <th>모델 기준가 대비</th>
                {hasInterval && <th>80% 예측 범위</th>}
              </tr></thead>
              <tbody>{rows.map(f => <tr key={f.months}>
                <th scope="row">{horizonLabel(f.months)}</th>
                <td className="target-cell">
                  <span>{targetMonth(data.as_of, f.months)}</span>
                  <small>{targetWindow(data.as_of, f.months)} 거래 기준</small>
                </td>
                <td>{formatWon(f.price_manwon)}</td>
                <td className={changeClass(f.return_percent)}>
                  <span>{formatChange(f.return_percent)}</span>
                </td>
                {hasInterval && <td>{f.low_price_manwon != null && f.high_price_manwon != null
                  ? formatEok(f.low_price_manwon) + "~" + formatEok(f.high_price_manwon) : "자료 부족"}</td>}
              </tr>)}</tbody>
            </table>
          </div>
          {/* 상단 배너가 12개월 선택 때 이미 보여 주므로, 다른 기간을 고른 경우에만 표에서 한 번 알린다. */}
          {!selectedIsOneYear && hasOneYearForecast(rows) &&
            <p className="forecast-caution" role="note">{ONE_YEAR_FORECAST_CAUTION}</p>}
        </section>
        <p className="past-error-line">80%는 모델이 설정한 명목 범위입니다. 실제 포함률은 검증 결과에서 확인하세요.
          {data.forecasts.some(f => f.low_price_manwon == null || f.high_price_manwon == null) &&
            " 유효한 상한과 하한이 모두 확인되지 않은 기간은 범위를 표시하지 않습니다."}</p>
        {pastErrorText && <p className="past-error-line">{pastErrorText}</p>}
        {!pastErrorText && <p className="past-error-line">검증 결과 준비 중 · 결과가 연결되면 실제 가격과의 차이를 함께 보여드려요.</p>}
        <div className="forecast-caveat">
          <p className="past-error-line">{targetMonth(data.as_of, -2)} 계약 거래까지 반영{data.calculated_at ? " · 계산 " + seoulTime(data.calculated_at) : ""}</p>
          <p className="past-error-line">과거 실거래, 금리, 구별 지수로 만든 통계 모델의 추정치입니다.</p>
          <p className="past-error-line">실제 거래 가격을 보장하지 않으며 투자 권유가 아닙니다.</p>
        </div>
      </>}
      <div className="forecast-meta">
        <small>{lastSyncAt ? "거래 동기화 " + seoulTime(lastSyncAt) + " (한국시간)" : "거래 동기화 기록 없음"}</small>
        {onOpenPerformance && <button type="button" className="link-button" onClick={onOpenPerformance}>예측 근거 보기</button>}
      </div>
      {!range && data?.model_version && <small className="model-version">모델 {data.model_version}</small>}
    </details>
  </section>;
}

function RangeBar({ years, setYears }) {
  return <div className="range-bar" role="group" aria-label="과거 거래 표시 기간"><span>과거 거래</span>
    {TRADE_RANGES.map(r => <button key={r.years} type="button" className="chip"
      aria-pressed={years === r.years} onClick={() => setYears(r.years)}>{r.label}</button>)}
  </div>;
}

function TradeSummary({ rows }) {
  const summary = useMemo(() => tradeSummary(rows), [rows]);
  const { recentMedian, change1y, peak, count1y, count3y } = summary;
  return <>
    <h3>실거래 요약 (선택 평형)</h3>
    <section className="forecast-card trade-summary" aria-label="실거래 요약">
      {recentMedian != null && <div className="latest-trade-line">
        <span>최근 3개월 중앙값</span><strong>{formatWon(recentMedian)}</strong>
      </div>}
      {change1y != null && <div className="latest-trade-line">
        <span>1년 전 대비</span><strong className={changeClass(change1y)}>{formatChange(change1y)}</strong>
      </div>}
      {peak && <div className="latest-trade-line">
        <span>최고 월 대비</span>
        {peak.change >= 0
          ? <><strong>최고 수준</strong><small>(이전 최고 {peak.month} 이상)</small></>
          : <><strong className={changeClass(peak.change)}>{formatChange(peak.change)}</strong><small>({peak.month})</small></>}
      </div>}
      <div className="latest-trade-line">
        <span>거래량</span>
        <strong>최근 1년 {count1y.toLocaleString("ko-KR")}건 · 3년 {count3y.toLocaleString("ko-KR")}건</strong>
      </div>
      <p className="past-error-line">실거래 중앙값 기준이며 추정 시세가 아닙니다. 거래가 적으면 일부 항목을 표시하지 않습니다.</p>
    </section>
  </>;
}

export default function ComplexDetail(props) {
  const { complex_id, area_group } = props.home;
  const [tab, setTab] = useState(props.initialArea ? 2 : 0);
  return <DetailContent tab={tab} setTab={setTab} key={JSON.stringify([complex_id, area_group])} {...props}/>;
}

function DetailContent({
  tab, setTab, initialArea, initialMonths, onMonthsChange,
  complex,
  home,
  onChangeGroup,
  onBack,
  comparedGroup,
  onToggleCompare,
  forecastState,
  showFacilities,
  setShowFacilities,
  report,
  onOpenPerformance,
  favorite,
  onToggleFavorite,
  noteOpen,
  onToggleNote,
  noteSlot
}) {
  const tabId = useId();
  const { detail } = useComplexInfo(complex.complex_id);
  const { data, error: forecastError, retry: retryForecast } = forecastState;
  const forecast = useMemo(() => sanitizeForecast(data), [data]);
  const [rentalsOpened, setRentalsOpened] = useState(tab === 2);
  const explanation = forecast?.explanation;
  const { rows: trades, error: tradesError, retry: retryTrades } = useTrades(home.complex_id, home.area_group);

  const [years, setYears] = useState(3);
  const [page, setPage] = useState(0);
  // 지도·목록에서 고른 기간을 이어받고, 24개월(목록에 없는 기간)만 상세 안에서 따로 둔다.
  const [forecastMonths, setForecastMonthsLocal] = useState(initialMonths || 6);
  const setForecastMonths = months => {
    setForecastMonthsLocal(months);
    if (months !== 24) onMonthsChange?.(months);
  };
  useEffect(() => {
    if (forecastMonths === 24 && forecast?.range_24) return;
    if (forecast && !forecast.forecasts.some(f => f.months === forecastMonths)) setForecastMonthsLocal(forecast.forecasts[0]?.months || 6);
  }, [forecast, forecastMonths]);
  const visibleForecast = useMemo(() => forecast ? {...forecast,
    forecasts: forecast.forecasts.filter(f => f.months <= forecastMonths)} : forecast, [forecast, forecastMonths]);
  useEffect(() => { setPage(0); }, [home.complex_id, home.area_group, years]);

  const visibleRows = useMemo(() => {
    if (!trades) return null;
    if (!years) return trades;
    const today = new Date();
    const cutoff = new Date(Date.UTC(today.getUTCFullYear() - years, today.getUTCMonth(), today.getUTCDate()));
    return trades.filter(row => row.contract_date >= cutoff.toISOString().slice(0, 10));
  }, [trades, years]);

  const year = complex.built > 0 ? complex.built : (detail?.built > 0 ? detail.built : null);
  const metaParts = [
    year && year + "년 준공",
    complex.facilities?.households != null && complex.facilities.households.toLocaleString("ko-KR") + "세대",
    complex.facilities?.parking != null && "세대당 " + complex.facilities.parking.toFixed(2) + "대"
  ].filter(Boolean);

  const basis = pyeongBasis(home);
  const unitLines = unitTypeLines(detail?.unit_types, home.area_group, home.representative_area);
  const hasConfirmedUnitTypes = Boolean(
    detail?.unit_types?.some(t => t.area_group === home.area_group && Number(t.supply_area) > 0)
  );
  const partialNotice = basis === "exclusive" && hasConfirmedUnitTypes;

  const compareLabel = comparedGroup == null ? "비교 담기"
    : comparedGroup === home.area_group ? "비교 빼기" : "비교 변경";

  return <section className="complex-detail" aria-label="단지 상세">
    <header className="detail-head">
      <div className="detail-top">
        <button type="button" className="back-button" onClick={onBack}>← 목록</button>
        <div className="detail-actions">
          <button type="button" aria-pressed={Boolean(favorite)}
            onClick={onToggleFavorite}>{favorite ? "관심 ★" : "관심 ☆"}</button>
          <button type="button" aria-pressed={comparedGroup === home.area_group}
            onClick={() => onToggleCompare(home)}>{compareLabel}</button>
          <button type="button" aria-pressed={Boolean(noteOpen)}
            onClick={onToggleNote}>메모</button>
        </div>
      </div>
      <h2>{complex.name}</h2>
      <p className="detail-address">{complex.address}</p>
      {metaParts.length > 0 && <p className="detail-meta">{metaParts.join(" · ")}</p>}
      <DetailTabs id={tabId} tab={tab} onChange={next => {
        if (next === 2) setRentalsOpened(true);
        setTab(next);
      }}/>
    </header>

    {noteOpen && <div className="detail-note-slot">{noteSlot}</div>}

    <div className="pyeong-tabs" role="tablist" aria-label="평형 선택">
      {complex.groups.map(g => <button key={g.area_group} type="button" role="tab"
        className="pyeong-tab" aria-selected={g.area_group === home.area_group}
        onClick={() => onChangeGroup(g.area_group)}>
        <b>{groupPyeongLabel(g)}</b>
        <small>전용 {formatArea(g.representative_area)}</small>
        {!g.predictable && <span className="tab-unpredictable">예측 없음</span>}
      </button>)}
    </div>

    <div className="unit-type-lines">
      {unitLines.map((line, i) => <p key={i}>{line}</p>)}
      {partialNotice && <p className="partial-notice">일부 주택형 공급면적 미확인</p>}
    </div>

    <div role="tabpanel" id={tabId + "panel0"} aria-labelledby={tabId + "tab0"} hidden={tab !== 0}>
      <ForecastCard home={home} data={forecast} error={forecastError} retry={retryForecast}
        lastSyncAt={detail?.last_sync_at} report={report} onOpenPerformance={onOpenPerformance}
        months={forecastMonths} setMonths={setForecastMonths}/>
      <h3>과거 거래와 미래 전망</h3><p className="chart-context">과거 거래 표시 기간과 미래 예측 기간은 서로 달라요.</p>
      <RangeBar years={years} setYears={setYears}/>
      {/* 12개월을 고르면 위 예측 카드가 주의 문구를 이미 보여 준다. 24개월 카드에는 없으므로 그때만 차트에서 알린다. */}
      <ForecastTimeline rows={visibleRows || []} forecast={visibleForecast} months={forecastMonths}
        hideCaution={forecastMonths !== 24}/>
      <details className="scenario-drawer"><summary>3·5년 시나리오 직접 계산</summary><Scenario/></details>
      <p className="detail-footnote">가까운 전용면적의 거래를 묶어 예측합니다.</p>
    </div>

    <div role="tabpanel" id={tabId + "panel1"} aria-labelledby={tabId + "tab1"} hidden={tab !== 1}>
      {trades && <TradeSummary rows={trades}/>}
      <RangeBar years={years} setYears={setYears}/>
      <section className="trade-history" aria-label="실거래 이력">
        <h3>실거래 이력{visibleRows && <small> · {visibleRows.length.toLocaleString("ko-KR")}건</small>}</h3>
        {tradesError ? <p role="alert">{tradesError} <button type="button" onClick={retryTrades}>다시 조회</button></p>
          : visibleRows === null ? <p>실거래 이력을 불러오는 중입니다.</p>
          : visibleRows.length === 0 ? <p>{trades?.length ? "선택한 기간에 실거래가 없습니다. ‘전체’를 눌러 확인해 보세요." : "이 면적군에 등록된 실거래가 없습니다."}</p>
          : <>
            <div className="trade-table-wrap">
              <table>
                <thead><tr>
                  <th>계약일</th>
                  <th>평형</th>
                  <th>층</th>
                  <th>거래금액</th>
                  <th>{basis === "supply" ? "공급평당가" : "전용평당가"}</th>
                </tr></thead>
                <tbody>{tradePage(visibleRows, page).map((row, index) => {
                  const unitPrice = perPyeong(row, basis);
                  return <tr key={page * TRADE_PAGE_SIZE + index} className={row.is_cancelled ? "cancelled-trade" : undefined}>
                    <td>{row.contract_date}{row.is_cancelled && <strong> · 해제</strong>}</td>
                    <td>{tradePyeongLabel(row)}</td>
                    <td>{row.floor ?? "미상"}</td>
                    <td>{formatWon(row.price_manwon)}</td>
                    <td>{unitPrice != null ? Math.round(unitPrice).toLocaleString("ko-KR") + "만" : "—"}</td>
                  </tr>;
                })}</tbody>
              </table>
            </div>
            {visibleRows.length > TRADE_PAGE_SIZE && <div className="trade-pager">
              <button type="button" disabled={page === 0} onClick={() => setPage(n => n - 1)}>앞 페이지</button>
              <span>{page + 1} / {tradePageCount(visibleRows)}</span>
              <button type="button" disabled={page + 1 >= tradePageCount(visibleRows)}
                onClick={() => setPage(n => n + 1)}>이전 거래</button>
            </div>}
          </>}
      </section>
    </div>

    <div role="tabpanel" id={tabId + "panel2"} aria-labelledby={tabId + "tab2"} hidden={tab !== 2}>
      {rentalsOpened && <Rentals complexId={home.complex_id} areaGroup={home.area_group} initialArea={initialArea}
        rows={visibleRows} forecast={forecast} groupLabel={groupPyeongLabel(home)}/>}
    </div>

    <div role="tabpanel" id={tabId + "panel3"} aria-labelledby={tabId + "tab3"} hidden={tab !== 3}>
      <HoldingConditions complex={complex}/>
      <details className="detail-facilities">
        <summary>주변 시설 · 단지 규모</summary>
        <FacilityList fields={scaleFields} facilities={complex.facilities}/>
        <p className="distance-note">참고 정보 · 예측 모델은 이 값을 쓰지 않습니다</p>
        <FacilityList fields={distanceFields} facilities={complex.facilities}/>
        <NearbyInfo info={explanation?.nearby}/>
        <small>지도 오른쪽 도구의 ‘생활시설’을 켜면 역·학교·생활시설·개통 예정 역이 지도에 표시됩니다.
          거리 기준은 수록된 시설까지의 직선거리이며 학교 배정은 별도 확인이 필요합니다.
          {complex.facility_sources?.length > 0 && <><br/>자료 기준: {complex.facility_sources.join(" / ")}</>}</small>
      </details>
    </div>
  </section>;
}
