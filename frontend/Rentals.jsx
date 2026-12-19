import React, { useEffect, useState } from "react";
import { indicatorPercent, jeonseIndicators, readRentals, rentalPeriods, rentalRange, rentalUrl, rentalValue, smallSampleLabel } from "./rentals.mjs";

function Contracts({ title, rows }) {
  const contracts = rows.filter(row => ["new", "renewal"].includes(row.contract_kind));
  if (!contracts.length) return <p>{title} 최근 계약 · 자료 부족</p>;
  return <details>
    <summary>{title} 최근 계약 {contracts.length}건</summary>
    <ul>
      {contracts.map((row, index) => <li key={index}>
        <span>{row.month} · {row.area.toFixed(2)}㎡ · {row.floor == null ? "층 미상" : row.floor + "층"}</span>
        <span className="rentals-badge">{row.contract_kind === "renewal" ? "갱신" : "신규"}</span>
        <strong>보증금 {rentalValue(row.deposit_manwon)} · 월세 {rentalValue(row.monthly_rent_manwon)}</strong>
      </li>)}
    </ul>
  </details>;
}

function JeonseIndicators({ type, report }) {
  const { jeonse, sale, jeonse_change: change } = type;
  const { ratio, ratioLabel, gap, changeLabel, changeText } = jeonseIndicators(type);
  const { start_date, end_date, history_start_date, history_end_date } = report;
  const history = history_start_date && history_end_date ? history_start_date + " ~ " + history_end_date : "자료 부족";
  return <div className="rentals-risk" role="group" aria-label="전세 가격 위험 참고 지표" aria-live="polite">
    <h4>전세 가격 위험 참고 지표</h4>
    <p>현재 {start_date} ~ {end_date}</p>
    <p>신규 전세 중앙값 {rentalValue(jeonse.n ? jeonse.median : null)} · N={jeonse.n}</p>
    <div className="rentals-ratio">
      <h5>전세가율 참고 구간</h5>
      <p>매매 중앙값 {rentalValue(sale.n ? sale.median : null)} · N={sale.n}</p>
      <strong>{indicatorPercent(ratio)}</strong>
      {ratioLabel && <span className="rentals-risk-badge" data-neutral={ratioLabel === "일반 구간" || ratioLabel === smallSampleLabel}>{ratioLabel}</span>}
      <p>매매가와 전세가 차이 {rentalValue(gap)}</p>
      <p>최근 매매와 신규 전세의 계약월 차이가 6개월 이내일 때 두 중앙값을 비교합니다.</p>
      <p>참고 기준 · 70% 미만 일반 구간, 70% 이상 80% 미만 주의, 80% 이상 높음</p>
    </div>
    <div className="rentals-change">
      <h5>2년 전 대비 전세 시세 변화</h5>
      <p>과거 {history}</p>
      <p>신규 전세 중앙값 {rentalValue(change?.previous_n ? change.previous_median_manwon : null)} · N={change?.previous_n ?? "미확인"}</p>
      <strong>{changeText}</strong>
      {changeLabel && <span className="rentals-risk-badge" data-neutral={changeLabel === smallSampleLabel}>{changeLabel}</span>}
      <p>참고 기준 · −10% 이하 역전세 압력 높음, −10% 초과 −5% 이하 하락 주의</p>
    </div>
  </div>;
}

function AreaStats({ type, report }) {
  const { jeonse, monthly, conversion } = type;
  const convertible = conversion.status === "ok" && conversion.jeonse_n >= 3 && conversion.monthly_n > 0;
  return <>
    <h4>순수전세 · 신규 N={jeonse.n}</h4>
    <p>보증금 최소 / 중앙 / 최대</p>
    <strong>{rentalRange(jeonse)}</strong>
    <JeonseIndicators type={type} report={report} />
    <Contracts title="전세" rows={jeonse.recent} />
    <h4>월세·반전세 · 신규 N={monthly.n}</h4>
    <p>보증금 구간별 월세 최소 / 중앙 / 최대</p>
    {monthly.bands.length ? <ul>
      {monthly.bands.map(band => <li key={band.lower}>
        <span>{rentalValue(band.lower)} 이상 {rentalValue(band.upper)} 미만 · N={band.n}</span>
        <strong>{rentalRange(band)}</strong>
      </li>)}
    </ul> : <strong>자료 부족</strong>}
    <Contracts title="월세·반전세" rows={monthly.recent} />
    <h4>참고 전환율 (연) · {rentalValue(convertible ? conversion.rate_pct : null, "%")}</h4>
    <p>신규 전세 N={conversion.jeonse_n} · 비교 가능한 신규 월세 N={conversion.monthly_n}</p>
    <p>{conversion.formula}</p>
    <p>신규 전세가 3건 이상일 때 최근 전세 계약월과 6개월 이내이고 보증금이 전세 중앙값보다 낮은 신규 월세만 사용합니다.</p>
  </>;
}

function RentalResults({ url, retry }) {
  const [result, setResult] = useState(null);
  const [areaIndex, setAreaIndex] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    readRentals(url, signal)
      .then(data => { if (!signal.aborted) setResult({ data }); })
      .catch(() => { if (!signal.aborted) setResult({ failed: true }); });
    return () => controller.abort();
  }, [url]);

  if (!result) return <p role="status">전월세 계약을 불러오는 중입니다.</p>;
  if (result.failed) return <div role="alert">
    전월세 현황을 불러오지 못했습니다. <button type="button" onClick={retry}>다시 시도</button>
  </div>;
  const { start_date, end_date, history_start_date, history_end_date, types } = result.data;
  return <>
    <p role="status">{start_date} ~ {end_date} · 계약일 기준</p>
    {!types.length ? <>
      <p>자료 부족 · 신규 전세 N=0 · 신규 월세 N=0 · 매매 N=0</p>
      {history_start_date && history_end_date &&
        <p>과거 {history_start_date} ~ {history_end_date} · 신규 전세 N=0</p>}
    </> : <>
      <label>전용면적 <select value={areaIndex} onChange={event => setAreaIndex(Number(event.target.value))}>
        {types.map(({ area }, index) => <option value={index} key={area}>{area.toFixed(2)}㎡</option>)}
      </select></label>
      <p>선택한 전용면적의 신규 계약만 집계합니다. 갱신은 목록에만 표시하고 계약 구분 미상은 제외합니다.</p>
      <AreaStats key={areaIndex} type={types[areaIndex]} report={result.data} />
    </>}
  </>;
}

export function Rentals({ complexId, areaGroup }) {
  const [months, setMonths] = useState(6);
  const [attempt, setAttempt] = useState(0);
  const url = rentalUrl(complexId, areaGroup, months);
  return <section className="rentals" aria-label="전월세 현황">
    <h3>전월세 현황</h3>
    <p>실거래 기반 현황 정보(예측 아님)·출처: 국토교통부 실거래가</p>
    <p className="rentals-notice">본 지표는 국토교통부 실거래가 기반의 가격 구조 참고 정보이며, 전세사기 여부나 계약상 위험 유무를 판정하지 않습니다. 실제 계약 전 등기부등본(선순위 근저당·신탁), 임대인 체납 여부, 전세보증보험 가입 가능 여부를 반드시 별도 확인하세요.</p>
    <div role="group" aria-label="전월세 조회 기간">
      {rentalPeriods.map(period => <button key={period} type="button" aria-pressed={months === period}
        onClick={() => setMonths(period)}>최근 {period}개월</button>)}
    </div>
    {url ? <RentalResults key={JSON.stringify([url, attempt])} url={url} retry={() => setAttempt(n => n + 1)} />
      : <p>단지와 면적을 선택해 주세요.</p>}
  </section>;
}
