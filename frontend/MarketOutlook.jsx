import React, { useEffect, useState } from "react";

function validSnapshot(data) {
  // 24R5의 봉인된 기준월과 24개월 후 대상월만 표시한다.
  return data?.historical === true && data.month === "2024-09" && data.target_month === "2026-09"
    && data.model === "D_F_BOND_DEMAND_MICRO_MKT"
    && typeof data.note === "string" && data.note.trim().length > 0
    && [data.q10, data.q50, data.q90, data.p].every(Number.isFinite)
    && data.q10 <= data.q50 && data.q50 <= data.q90 && data.q10 < data.q90
    && data.p >= 0 && data.p <= 1;
}

const signed = value => (value > 0 ? "+" : "") + value.toFixed(2) + "%";

export function MarketOutlookCard({ data, retry }) {
  const valid = validSnapshot(data);
  return <section className="market-outlook" aria-live="polite">
    <h3>서울 전체 24개월 시장 전망 (참고용)</h3>
    <p>개별 단지 예측이 아닌 서울 전체 시장 참고 지표입니다.</p>
    {data === undefined ? <p>시장 전망을 불러오는 중입니다.</p> : !valid ?
      <p>시장 전망을 불러오지 못했습니다. <button type="button" onClick={retry}>다시 시도</button></p> :
      <>
        <div className="market-period">
          <strong>과거 검증용 전망 · 24R5</strong>
          <span>기준 {data.month} → 대상 {data.target_month}</span>
        </div>
        <div className="market-stats">
          <span>24개월 변동률 중앙값 (Q50)<b>{signed(data.q50)}</b></span>
          <span>하락 확률<b>{(data.p * 100).toFixed(2)}%</b></span>
        </div>
        <div className="market-range" aria-hidden="true">
          <i style={{ left: (data.q50 - data.q10) / (data.q90 - data.q10) * 100 + "%" }}/>
        </div>
        <div className="market-bounds">
          <span>Q10 {signed(data.q10)}</span><span>Q90 {signed(data.q90)}</span>
        </div>
        <small>{data.note}</small>
      </>}
  </section>;
}

export function MarketOutlook() {
  const [data, setData] = useState();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    fetch("/api/market/outlook-24m", { signal })
      .then(response => response.ok ? response.json() : null)
      .then(result => { if (!signal.aborted) setData(result); })
      .catch(() => { if (!signal.aborted) setData(null); });
    return () => controller.abort();
  }, [attempt]);
  return <MarketOutlookCard data={data} retry={() => {
    setData(undefined);
    setAttempt(n => n + 1);
  }}/>;
}
