import React, { useEffect, useMemo, useState } from "react";

import { ForecastChart, TradeChart } from "./PriceCharts";
import { readTrades } from "./staticData";
import { SCHOOL_LEVELS as schoolLevels, schoolAt, changePercent } from "./housingAnalysis.mjs";
import { groupPyeongLabel, horizonLabel, perPyeong, tradePyeongLabel } from "./display.mjs";

const money = value => Math.round(value).toLocaleString("ko-KR") + "만 원";
const percent = new Intl.NumberFormat("ko-KR", {
  signDisplay: "exceptZero", minimumFractionDigits: 2, maximumFractionDigits: 2
});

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
    return await readApi("/api/predict?" + params, signal);
  } catch (error) {
    if (error.status === 404 && error.message === "선택한 단지와 면적군의 모델 입력이 없습니다.") return null;
    throw error;
  }
}

const seoulTime = value => new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" });

const nearbyLabel = row => row ? row[0] + " · " + row[1] + " · " + row[2].toLocaleString("ko-KR") + " m" : "정보 없음";
export const facilityFields = [
  ["총세대수", f => f?.households != null ? f.households.toLocaleString("ko-KR") + "세대" : "정보 없음"],
  ["세대당 주차대수", f => f?.parking != null ? f.parking.toFixed(2) + "대/세대" : "정보 없음"],
  ["가까운 지하철역", f => nearbyLabel(f?.station)],
  ...schoolLevels.map(level => ["가까운 " + level, f => nearbyLabel(schoolAt(f,level))])
];
function FacilityPanel({ facilities, sources }) {
  return <section><h3>단지 규모와 주변 시설</h3><dl className="facility-details">
    {facilityFields.map(([label,show])=><React.Fragment key={label}><dt>{label}</dt><dd>{show(facilities)}</dd></React.Fragment>)}
  </dl><small>거리 기준은 수록된 시설까지의 직선거리입니다. 학교 배정은 별도 확인이 필요합니다.
    {sources?.length > 0 && <><br/>자료 기준: {sources.join(" / ")}</>}</small></section>;
}

function ComplexSummary({ id, built }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    readApi("/api/complex?" + new URLSearchParams({ complex_id: id }), controller.signal)
      .then(result => { if (!controller.signal.aborted) setDetail(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [id]);
  if (error) return <p role="alert">단지 상세 조회 실패 · {error}</p>;
  if (!detail) return <p>단지 상세 조회 중…</p>;
  const year = built ?? detail.built;
  return <section><h2>{detail.name}</h2><p>{detail.address}</p>
    <p>{year > 0 ? year + "년 준공 · 경과 " + (new Date().getFullYear() - year) + "년" : "준공연도 미상"}
    {" · "}전용면적군 {detail.area_groups.map(g => g.area_group + "㎡").join(", ")}</p><p>거래 동기화 {detail.last_sync_at ? seoulTime(detail.last_sync_at) + " (한국시간)" : "기록 없음"}</p></section>;
}

const HORIZON_GROUPS = [
  { key: "all", label: "전체" },
  { key: "short", label: "단기 (3·6·12개월)" },
  { key: "mid", label: "중기 (2·3년)" },
  { key: "long", label: "장기 (4·5년)" },
];

function horizonGroupOf(f) {
  if (f.horizon_group) return f.horizon_group;
  return f.months <= 12 ? "short" : f.months <= 36 ? "mid" : "long";
}

function Results({ home, data }) {
  const [group, setGroup] = useState("all");
  const hasLong = data.forecasts.some(f => f.months > 12);
  const hasInterval = data.forecasts.some(f => f.low_price_manwon != null && f.high_price_manwon != null);
  const rows = hasLong && group !== "all"
    ? data.forecasts.filter(f => horizonGroupOf(f) === group)
    : data.forecasts;
  return <>
    <h2>예측 <small>{groupPyeongLabel(home)}</small></h2>
    {data.confidence_tier === "medium" && <p className="confidence-badge" role="note">최근 거래 적음 · 단지/동 추세 보완 (참고용)</p>}
    <div className="reference"><span>입력 기준월 {data.as_of} · 기준가</span><strong>{money(data.reference_price_manwon)}</strong></div>
    {hasLong && <div className="horizon-tabs" role="tablist" aria-label="예측 기간 구분">
      {HORIZON_GROUPS.map(tab => <button key={tab.key} type="button" role="tab" aria-selected={group === tab.key}
        onClick={() => setGroup(tab.key)}>{tab.label}</button>)}
    </div>}
    <table><caption>기간별 예측</caption><thead><tr>
      <th>예측 기간</th><th>예측 매매가</th><th>모델 기준가 대비</th>{hasInterval && <th>80% 예측 범위</th>}
    </tr></thead><tbody>{rows.map(f =>
      <tr key={f.months}><th scope="row">{horizonLabel(f.months)} 후</th><td>{money(f.price_manwon)}</td>
        <td className={f.return_percent >= 0 ? "positive" : "negative"}>
          {percent.format(f.return_percent)}%
          {f.months >= 24 && f.cagr_percent != null && <small> (연평균 {percent.format(f.cagr_percent)}%)</small>}
        </td>
        {hasInterval && <td>{f.low_price_manwon != null && f.high_price_manwon != null
          ? money(f.low_price_manwon) + " ~ " + money(f.high_price_manwon) : "—"}</td>}
      </tr>
    )}</tbody></table>
    <p>{data.model_version ? "모델 " + data.model_version : "서울 통합 HGB 모델"}</p>
    <ForecastChart data={data}/>
    {data.calculated_at && <p>예측 계산 {seoulTime(data.calculated_at)} (한국시간)</p>}
  </>;
}

function TradeHistory({ complexId, areaGroup, forecast }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState(0);
  const pageSize = 20;
  const [years, setYears] = useState(0);
  const visibleRows = useMemo(() => {
    if (!years || !rows) return rows;
    const today = new Date();
    const cutoff = new Date(Date.UTC(today.getUTCFullYear() - years, today.getUTCMonth(), today.getUTCDate()));
    return rows.filter(row => row.contract_date >= cutoff.toISOString().slice(0, 10));
  }, [rows, years]);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    readTrades(complexId, areaGroup, controller.signal)
      .then(result => { if (!controller.signal.aborted) setRows(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [complexId, areaGroup, attempt]);

  const latest = rows?.find(row => !row.is_cancelled && Number(row.price_manwon) > 0);
  return <section className="trade-history"><h2>실거래 이력</h2>
    {error ? <p role="alert">{error} <button onClick={() => setAttempt(a => a + 1)}>다시 조회</button></p>
      : rows === null ? <p>실거래 이력을 불러오는 중입니다.</p>
      : rows.length === 0 ? <p>이 면적군에 등록된 실거래가 없습니다.</p>
      : <>{latest && <section><h3>최근 유효 실거래와 예측가</h3>
          <p>{latest.contract_date} · {tradePyeongLabel(latest)} · {money(latest.price_manwon)}
            {perPyeong(latest, "exclusive") != null && <> · 전용면적 1평당 {money(perPyeong(latest, "exclusive"))}</>}</p>
          {forecast && <table><caption>입력 기준월 {forecast.as_of} · 대표면적 {forecast.representative_area}㎡</caption>
            <thead><tr><th>기간</th><th>예측가</th><th>최근 실거래 대비 차액</th><th>최근 실거래 대비</th></tr></thead>
            <tbody>{forecast.forecasts.map(f => <tr key={f.months}><th>{horizonLabel(f.months)}</th><td>{money(f.price_manwon)}</td>
              <td>{money(f.price_manwon - latest.price_manwon)}</td><td>{percent.format(changePercent(f.price_manwon, latest.price_manwon))}%</td></tr>)}</tbody>
          </table>}</section>}<label>거래 조회 기간<select value={years} onChange={e => { setYears(Number(e.target.value)); setPage(0); }}>
            {[1, 3, 5, 0].map(n => <option key={n} value={n}>{n ? "최근 " + n + "년" : "전체 기간"}</option>)}
          </select></label><TradeChart rows={visibleRows}/><table><caption>최근 계약순 · 총 {visibleRows.length.toLocaleString("ko-KR")}건</caption>
          <thead><tr><th>계약일</th><th>전용면적 (㎡)</th><th>층</th><th>거래금액 (만 원)</th><th>전용평당가 (만 원/평)</th></tr></thead>
          <tbody>{visibleRows.slice(page * pageSize, (page + 1) * pageSize).map((row, index) =>
            <tr key={index}><td>{row.contract_date}{row.is_cancelled && <strong> · 계약 해제</strong>}</td><td>{Number(row.area).toLocaleString("ko-KR", { maximumFractionDigits: 6 })}</td>
              <td>{row.floor ?? "미상"}</td><td>{Number(row.price_manwon).toLocaleString("ko-KR")}</td><td>{perPyeong(row, "exclusive")?.toLocaleString("ko-KR", {maximumFractionDigits: 0}) ?? "—"}</td></tr>
          )}</tbody></table>
          {visibleRows.length > pageSize && <div>
            <button disabled={page === 0} onClick={() => setPage(n => n - 1)}>앞 페이지</button>
            {" "}{page + 1} / {Math.ceil(visibleRows.length / pageSize)}{" "}
            <button disabled={(page + 1) * pageSize >= visibleRows.length} onClick={() => setPage(n => n + 1)}>이전 거래</button>
          </div>}</>}
  </section>;
}

function useForecast(complexId, areaGroup) {
  const [state, setState] = useState({data: undefined, error: ""});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState({data: undefined, error: ""});
    readForecast(new URLSearchParams({ complex_id: complexId, area_group: areaGroup }), controller.signal)
      .then(data => { if (!controller.signal.aborted) setState({data, error: ""}); })
      .catch(err => { if (!controller.signal.aborted) setState({data: undefined, error: err.message}); });
    return () => controller.abort();
  }, [complexId, areaGroup, attempt]);
  return {...state, retry: () => setAttempt(n => n + 1)};
}

function GroupResult({ home }) {
  const { data, error, retry } = useForecast(home.complex_id, home.area_group);
  return <>
    {data === null ? <p>이 면적군에는 예측에 필요한 월별 입력이 없습니다.</p>
      : data ? <Results home={home} data={data}/>
      : error ? <p role="alert">예측 요청 실패 · {error} <button onClick={retry}>다시 예측</button></p>
      : <p>예측값을 계산하고 있습니다.</p>}
    <TradeHistory complexId={home.complex_id} areaGroup={home.area_group} forecast={data}/>
  </>;
}

export default function ComplexDetail({ complex, home, onChangeGroup, onBack, comparedGroup, onToggleCompare,
  showFacilities, setShowFacilities }) {
  return <section className="complex-detail" aria-label="단지 상세">
    <button type="button" onClick={onBack}>← 목록</button>
    <ComplexSummary key={complex.complex_id} id={complex.complex_id} built={complex.built}/>
    <FacilityPanel facilities={complex.facilities} sources={complex.facility_sources}/>
    {complex.facilities && <label><input type="checkbox" checked={showFacilities}
      onChange={e => setShowFacilities(e.target.checked)}/> 지도에 역·학교 표시</label>}
    <label>면적군<select value={home.area_group} onChange={e => onChangeGroup(Number(e.target.value))}>
      {complex.groups.map(g => <option key={g.area_group} value={g.area_group}>
        {groupPyeongLabel(g)} · 전용 {g.representative_area}㎡{g.predictable ? "" : " · 예측 입력 없음"}
      </option>)}
    </select></label>
    <button type="button" onClick={() => onToggleCompare(home)}>{comparedGroup == null ? "이 평형으로 비교에 담기"
      : comparedGroup === home.area_group ? "비교에서 이 단지 빼기" : "비교 평형을 현재 선택으로 변경"}</button>
    <GroupResult key={JSON.stringify([home.complex_id, home.area_group])} home={home}/>
  </section>;
}
