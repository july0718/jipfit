import React, { useEffect, useMemo, useRef, useState } from "react";

import { ComparisonChart } from "./PriceCharts";
import { readTrades } from "./staticData";
import { facilityFields, readApi, readForecast } from "./ComplexDetail";
import { formatChange, formatWon, groupPyeongLabel, horizonLabel, tradePyeongLabel } from "./display.mjs";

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
        if (!controller.signal.aborted) setResult({ item, attempt, detail, forecast, trades, count: trades.length, latest: trades[0] });
      }).catch(err => {
        if (!controller.signal.aborted) setResult({ item, attempt, error: err.message });
      });
    return () => controller.abort();
  }, [item, attempt]);
  return { item, data: result?.item === item && result?.attempt === attempt ? result : null,
    retry: () => setAttempt(n => n + 1) };
}

export default function Comparison({ items, months, setMonths, remove, close }) {
  const dialog = useRef(null);
  const columns = [useComparedHome(items[0]), useComparedHome(items[1]),
    useComparedHome(items[2]), useComparedHome(items[3])].filter(column => column.item);
  useEffect(() => { dialog.current.showModal(); }, []);
  const fields = [
    ["예측 기준월", d => d.forecast ? d.forecast.as_of : "—"],
    ["평형", d => groupPyeongLabel(d.item)],
    ["전용면적군", d => "전용 " + d.item.area_group + "㎡군"],
    ["모델 대표면적", d => d.forecast ? d.forecast.representative_area + "㎡" : "—"],
    ["준공연도", d => {
      const built = d.item.built === undefined ? d.detail.built : d.item.built;
      return built > 0 ? built + "년" : "미상";
    }],
    ...facilityFields.map(([label, show]) => [label, d => show(d.item.facilities)]),
    ["모델 기준가", d => d.forecast ? formatWon(d.forecast.reference_price_manwon) : "산정값 없음"],
    [horizonLabel(months) + " 후 예상가격", (_, f) => f ? formatWon(f.price_manwon) : "예측 없음"],
    ["모델 기준가 대비 변화율", (_, f) => f ? formatChange(f.return_percent) +
      (f.months >= 24 && f.cagr_percent != null ? ` (연평균 ${formatChange(f.cagr_percent)})` : "") : "—"],
    ["기준가 대비 예상 차액", (d, f) => f ? formatWon(f.price_manwon - d.forecast.reference_price_manwon) : "—"],
    ["이 면적군 유효 거래", d => d.count.toLocaleString("ko-KR") + "건"],
    ["최근 실거래", d => d.latest ? <>{formatWon(d.latest.price_manwon)}<small>{d.latest.contract_date} · {tradePyeongLabel(d.latest)} · {d.latest.floor ?? "미상"}층</small></> : "거래 없음"]
  ];
  // Only the periods the compared models answered with, plus the one currently chosen.
  const compareHorizons = useMemo(() => {
    const found = new Set([months]);
    for (const col of columns) {
      for (const f of col.data?.forecast?.forecasts || []) found.add(Number(f.months));
    }
    return [...found].sort((a, b) => a - b);
  }, [columns, months]);
  return <dialog ref={dialog} className="compare-dialog" aria-labelledby="compare-title" onClose={close}>
    <div className="compare-heading"><h2 id="compare-title">단지 비교</h2><button onClick={() => dialog.current.close()}>닫기</button></div>
    {items.length === 0 ? <p>단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요.</p> : <>
      <label>같은 예측 기간으로 보기<select value={months} onChange={e => setMonths(Number(e.target.value))}>
        {compareHorizons.map(m => <option key={m} value={m}>{horizonLabel(m)}</option>)}</select></label>
      <div className="compare-scroll"><table><thead><tr><th>비교 항목</th>{columns.map(({item,data,retry}, i) =>
        <th key={i}>{item ? <>{item.name}<small>{item.address}</small><button onClick={() => remove(item)}>비교에서 빼기</button>
          {data?.error && <small role="alert">{data.error} <button onClick={retry}>다시 조회</button></small>}</> : ""}</th>
      )}</tr></thead><tbody>{fields.map(([label, value]) => <tr key={label}><th scope="row">{label}</th>
        {columns.map(({item,data}, i) => <td key={i}>{!item || data?.error ? "—" : !data ? "조회 중…" :
          value(data, data.forecast?.forecasts.find(f => f.months === months))}</td>)}</tr>)}</tbody></table></div>
      <ComparisonChart columns={columns}/>
      <small>예상 차액은 모델 기준가 대비 변화이며 거래 비용은 포함하지 않습니다.</small></>}
  </dialog>;
}
