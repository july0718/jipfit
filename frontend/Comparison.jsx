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

export default function Comparison({ items, months, setMonths, remove, close, save, busy, error, signedIn = false, saveLimit = 4 }) {
  const dialog = useRef(null);
  const [onlyDifferent, setOnlyDifferent] = useState(false);
  const [name, setName] = useState("관심 후보 비교");
  const [saved, setSaved] = useState(false);
  useEffect(() => setSaved(false), [items, months]);
  const columns = [useComparedHome(items[0]), useComparedHome(items[1]),
    useComparedHome(items[2]), useComparedHome(items[3])].filter(column => column.item);
  useEffect(() => { dialog.current.showModal(); }, []);
  const fields = [
    ["최근 실거래가", d => d.latest ? <>{formatWon(d.latest.price_manwon)}<small>{d.latest.contract_date} · {tradePyeongLabel(d.latest)} · {d.latest.floor ?? "미상"}층</small></> : "거래 없음"],
    ["전용면적", d => d.item.representative_area ? d.item.representative_area + "㎡ · " + groupPyeongLabel(d.item) : "정보 없음"],
    ["준공연도", d => {
      const built = d.item.built === undefined ? d.detail.built : d.item.built;
      return built > 0 ? built + "년" : "미상";
    }],
    ...facilityFields.map(([label, show]) => [label, d => show(d.item.facilities)]),
    ["예측 기준 가격", d => d.forecast ? <>{formatWon(d.forecast.reference_price_manwon)}<small>{d.forecast.as_of} 기준</small></> : "산정값 없음"],
    [horizonLabel(months) + " 후 예상가격", (_, f) => f ? formatWon(f.price_manwon) : "예측 없음"],
    ["예측 기준 대비 변화율", (_, f) => f ? formatChange(f.return_percent) +
      (f.months >= 24 && f.cagr_percent != null ? ` (연평균 ${formatChange(f.cagr_percent)})` : "") : "—"],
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
  return <dialog ref={dialog} className="compare-dialog" aria-labelledby="compare-title" onClose={close}>
    <div className="compare-heading"><div><h2 id="compare-title">후보별 차이를 살펴보세요</h2><p>가격·면적·생활 조건을 같은 항목으로 비교해요.</p></div><div className="compare-heading-actions">
      <button type="button" onClick={() => dialog.current.close()}>후보 추가·변경</button>
      <button type="button" className="compare-close" aria-label="비교 화면 닫기" onClick={() => dialog.current.close()}>닫기 ×</button>
    </div></div>
    <div className="compare-body">{items.length === 0 ? <p>단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요.</p> : <>
      <label>같은 예측 기간으로 보기<select value={months} onChange={e => setMonths(Number(e.target.value))}>
        {compareHorizons.map(m => <option key={m} value={m}>{horizonLabel(m)}</option>)}</select></label>
      <label className="compare-differences"><input type="checkbox" checked={onlyDifferent}
        onChange={e => setOnlyDifferent(e.target.checked)}/> 차이가 있는 항목만 보기</label>
      <div className="compare-scroll"><table><thead><tr><th>비교 항목</th>{columns.map(({item,data,retry}, i) =>
        <th key={i}>{item ? <>{item.name}<small>{item.address}</small><button onClick={() => remove(item)}>비교에서 빼기</button>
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
