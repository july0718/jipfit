import React, { useEffect, useMemo, useRef, useState } from "react";

import { ComparisonChart } from "./PriceCharts";
import { comparisonHighlights } from "./housingAnalysis.mjs";
import { formatPp, pastError, readReportOnce } from "./performance.mjs";
import { readTrades } from "./staticData";
import { facilityFields, readApi, readForecast } from "./ComplexDetail";
import { isPublicMonth, sanitizeForecast } from "./publicForecast.mjs";
import {
  BASE_LABEL, MEDIUM_CONFIDENCE_BADGE, TRADE_LABEL, formatChange, formatWon, groupPyeongLabel,
  horizonLabel, isMediumConfidence, targetMonth, tradePyeongLabel
} from "./display.mjs";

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

// The summary line and the period selector share one sticky row at the top of the dialog.
export function CompareToolbar({ columns, months, horizons, setMonths }) {
  const areaNotice = areasDifferBeyond(columns.map(column => column.item));
  return <div className="compare-toolbar">
    <div className="compare-summary-group">
      <p className="compare-summary">{comparisonSummaryText(columns, months)}</p>
      {areaNotice && <p className="compare-area-note" role="note">면적이 다른 단지를 비교하고 있습니다.</p>}
    </div>
    <label className="compare-period">같은 예측 기간으로 보기<select value={months} onChange={e => setMonths(Number(e.target.value))}>
      {horizons.map(m => <option key={m} value={m}>{horizonLabel(m)}</option>)}</select></label>
  </div>;
}

// One candidate card. Numbers follow the compared order, the same 1..4 the map pins use.
export function OutlookCandidate({ item, number, data, months, retry }) {
  const prediction = data?.forecast?.forecasts.find(f => f.months === months);
  return <article className="outlook-candidate">
    <h4><span className="compare-number">{number}</span> {item.name}</h4>
    <p className="outlook-area">{groupPyeongLabel(item)}</p>
    {!data ? <p role="status">가격과 전망을 불러오는 중이에요.</p> : data.error ? <p role="alert">자료를 불러오지 못했어요. <button onClick={retry}>다시 조회</button></p> : <>
      <dl className="outlook-price-path">
        <div><dt>{TRADE_LABEL}</dt><dd>{data.latest ? formatWon(data.latest.price_manwon) : "거래 없음"}
          {data.latest && <small>{data.latest.contract_date} · {tradePyeongLabel(data.latest)}</small>}</dd></div>
        <div><dt>{BASE_LABEL}</dt><dd>{data.forecast ? formatWon(data.forecast.reference_price_manwon) : "산정값 없음"}
          {data.forecast && <small>{data.forecast.as_of} 기준</small>}</dd></div>
        <div className="outlook-future"><dt>{horizonLabel(months)} 후 예측가{data.forecast ? ` · ${targetMonth(data.forecast.as_of, months)}` : ""}</dt>
          <dd>{prediction ? formatWon(prediction.price_manwon) : "이 기간의 예측 없음"}
            {prediction && <small>기준가 대비 {formatChange(prediction.return_percent)}</small>}</dd></div>
      </dl>
      <p className="outlook-data-note">이 면적군 유효 거래 {data.count.toLocaleString("ko-KR")}건
        {isMediumConfidence(data.forecast) && " · " + MEDIUM_CONFIDENCE_BADGE}</p>
    </>}
  </article>;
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

export default function Comparison({ items, months: requested, setMonths, remove, close, save, busy, error, signedIn = false, saveLimit = 4 }) {
  const months = isPublicMonth(requested) ? requested : 6;
  const dialog = useRef(null);
  const [onlyDifferent, setOnlyDifferent] = useState(false);
  const [name, setName] = useState("관심 후보 비교");
  const [saved, setSaved] = useState(false);
  const [report, setReport] = useState(null);
  const [reportStatus, setReportStatus] = useState("loading");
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
  const fields = [
    [TRADE_LABEL, d => d.latest ? <>{formatWon(d.latest.price_manwon)}<small>{d.latest.contract_date} · {tradePyeongLabel(d.latest)} · {d.latest.floor ?? "미상"}층</small></> : "거래 없음"],
    ["전용면적", d => d.item.representative_area ? d.item.representative_area + "㎡ · " + groupPyeongLabel(d.item) : "정보 없음"],
    ["준공연도", d => {
      const built = d.item.built === undefined ? d.detail.built : d.item.built;
      return built > 0 ? built + "년" : "미상";
    }],
    ...facilityFields.map(([label, show]) => [label, d => show(d.item.facilities)]),
    [BASE_LABEL, d => d.forecast ? <>{formatWon(d.forecast.reference_price_manwon)}<small>{d.forecast.as_of} 기준</small></> : "산정값 없음"],
    [horizonLabel(months) + " 후 예측가", (_, f) => f ? formatWon(f.price_manwon) : "예측 없음"],
    ["기준가 대비 변화율", (_, f) => f ? formatChange(f.return_percent) : "—"],
    ["기준가 대비 예상 차액", (d, f) => f ? formatWon(f.price_manwon - d.forecast.reference_price_manwon) : "—"],
    ["이 면적군 유효 거래", d => d.count.toLocaleString("ko-KR") + "건"],
  ];
  const shownFields = fields.filter(([, value]) => {
    if (!onlyDifferent || columns.some(c => !c.data || c.data.error)) return true;
    const values = columns.map(c => value(c.data, c.data.forecast?.forecasts.find(f => f.months === months)));
    const text = value => React.isValidElement(value) ? React.Children.toArray(value.props.children).map(text).join(" ") : String(value ?? "");
    return new Set(values.map(text)).size > 1;
  });
  // Only the periods the compared models answered with, plus the one currently chosen.
  const compareHorizons = useMemo(() => {
    const found = new Set([months]);
    for (const col of columns) {
      for (const f of col.data?.forecast?.forecasts || []) found.add(Number(f.months));
    }
    return [...found].sort((a, b) => a - b);
  }, [columns, months]);
  const highlights = comparisonHighlights(columns.map(column => column.data));
  const official = report?.backtest?.official;
  const historicalError = pastError(report, months);
  const flatError = official?.by_horizon?.find(row => Number(row.horizon) === Number(months) && row.model === "flat")?.mae_pp;
  return <dialog ref={dialog} className="compare-dialog" aria-labelledby="compare-title" onClose={close}>
    <div className="compare-top">
    <div className="compare-heading"><div><h2 id="compare-title">후보별 차이를 살펴보세요</h2><p>현재 가격과 미래 전망, 근거까지 함께 비교해요.</p></div><div className="compare-heading-actions">
      <button type="button" onClick={() => dialog.current.close()}>후보 추가·변경</button>
      <button type="button" className="compare-close" aria-label="비교 화면 닫기" onClick={() => dialog.current.close()}>닫기 ×</button>
    </div></div>
      {items.length > 0 && <CompareToolbar columns={columns} months={months} horizons={compareHorizons} setMonths={setMonths}/>}
    </div>
    <div className="compare-body">{items.length === 0 ? <p>단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요.</p> : <>
      <section className="outlook-overview" aria-labelledby="outlook-title">
        <div className="outlook-section-heading"><div><p className="entry-kicker">집핏 가격 전망 비교</p>
          <h3 id="outlook-title">지금과 {horizonLabel(months)} 후를 나란히</h3></div><span>실거래 기반 단지 비교</span></div>
        <div className="outlook-candidates">{columns.map(({item,data,retry}, index) =>
          <OutlookCandidate key={item.complex_id} item={item} number={index + 1} data={data} months={months} retry={retry}/>)}</div>
        <p className="outlook-caption">최근 실거래는 실제 거래 한 건, 예측 기준가는 전망을 계산하는 출발점이에요. 단지별 면적·거래 시점이 다를 수 있어요.</p>
      </section>
      <section className="outlook-evidence" aria-label="가격 전망의 검증 근거">
        <strong>전망과 함께 확인할 근거</strong>
        <p>{historicalError != null ? `${horizonLabel(months)} 전망의 공개 과거 검증 · 상승률 평균오차 ${formatPp(historicalError)}`
          : reportStatus === "loading" ? "공개 과거 검증 자료를 불러오고 있어요."
          : reportStatus === "error" ? "검증 자료를 불러오지 못했어요. 현재는 예측값만 확인할 수 있어요."
          : "선택한 기간의 공개 과거 검증 결과가 아직 없어요."}</p>
        <small>서울 모델의 공통 과거 검증 자료이며, 이 단지의 정확도나 예상가격 범위를 뜻하지 않아요.</small>
        <details><summary>검증 내용과 해석 보기</summary>
          {official?.test_start && official?.test_end && <p>검증 기준월: {official.test_start} ~ {official.test_end}</p>}
          {historicalError != null && <p>예측 상승률과 실제 상승률 사이 차이의 평균이에요. 가격 오차율(%)과 다른 단위인 %p로 표시해요.</p>}
          {flatError != null && Number.isFinite(Number(flatError)) && <p>같은 기간에 가격이 그대로라고 가정한 기준의 평균오차: {formatPp(flatError)}</p>}
          <p>과거 검증 성능이 미래 결과를 보장하지는 않아요. 금리·정책·거래량 변화와 실제 집 상태도 함께 확인하세요.</p>
        </details>
      </section>
      {highlights.length > 0 && <section className="outlook-highlights" aria-labelledby="outlook-highlights-title">
        <h3 id="outlook-highlights-title">후보별 차이 한눈에</h3><ul>{highlights.map(text => <li key={text}>{text}</li>)}</ul>
        <small>현재 조회한 자료의 단순 비교예요. 면적·거래 시점 차이가 있어 저평가나 매수 추천을 의미하지 않아요.</small>
      </section>}
      <h3 className="comparison-detail-title">세부 조건과 과거 추이</h3>
      <label className="compare-differences"><input type="checkbox" checked={onlyDifferent}
        onChange={e => setOnlyDifferent(e.target.checked)}/> 차이가 있는 항목만 보기</label>
      <div className="compare-scroll"><table><thead><tr><th>비교 항목</th>{columns.map(({item,data,retry}, i) =>
        <th key={i}>{item ? <><span className="compare-number">{i + 1}</span> {item.name}<small>{item.address}</small><button onClick={() => remove(item)}>비교에서 빼기</button>
          {data?.error && <small role="alert">{data.error} <button onClick={retry}>다시 조회</button></small>}</> : ""}</th>
      )}</tr></thead><tbody>{shownFields.map(([label, value]) => <tr key={label}><th scope="row">{label}</th>
        {columns.map(({item,data}, i) => <td key={i}>{!item || data?.error ? "—" : !data ? "조회 중…" :
          value(data, data.forecast?.forecasts.find(f => f.months === months))}</td>)}</tr>)}</tbody></table></div>
      <ComparisonChart columns={columns}/>
      <small>면적과 거래 시점이 다를 수 있어요. 예상 차액은 예측 기준 가격 대비 변화이며 거래 비용은 포함하지 않습니다.</small>
      <form className="comparison-save" onSubmit={async e => {e.preventDefault(); if (await save(name.trim())) setSaved(true);}}>
        <label>비교 목록 이름<input maxLength={80} required value={name} onChange={e => {setName(e.target.value); setSaved(false);}}/></label>
        <button className="primary-button" disabled={busy || items.length < 2 || items.length > saveLimit || !name.trim() || saved}>{saved ? "저장했어요" : "비교 목록 저장"}</button>
        <small>{items.length > saveLimit ? "현재 저장은 2개 단지까지 지원해요. 화면에서는 최대 4개를 비교할 수 있어요." : signedIn ? "저장한 목록은 내 집핏에서 다시 열 수 있어요." : "로그인하면 이 후보들을 다음에도 다시 비교할 수 있어요."}</small>
        {saved && <p role="status">내 집핏에 저장했어요.</p>}{error && <p role="alert">{error}</p>}
      </form></>}</div>
  </dialog>;
}
