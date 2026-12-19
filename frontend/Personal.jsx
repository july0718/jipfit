import React, {useEffect, useMemo, useState} from "react";
import {indicatorPercent, dashboardIndicators as jeonseIndicators, koreanAmount, renewalConclusion, rentalValue, smallSampleLabel} from "./rentals.mjs";

async function api(path, signal, data) {
  const response = await fetch("/api/personal/" + path, {
    signal, cache:"no-store",
    ...(data && {method:"POST", headers:{"X-Jipfit-Action":"1","Content-Type":"application/json"}, body:JSON.stringify(data)})
  });
  if (!response.ok) throw new Error("조회 실패");
  return response.json();
}

function useRequest(path, body) {
  const [state, setState] = useState({});
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    const publish = result => {
      if (!controller.signal.aborted) setState({path, body, ...result});
    };
    api(path, controller.signal, body).then(data => publish({data})).catch(() => publish({error:true}));
    return () => controller.abort();
  }, [path, body]);
  return path && path === state.path && body === state.body ? state : {loading:!!path};
}

export function activeMonth(data) {
  return data?.enabled === true && typeof data.origin_month === "string" &&
    /^\d{4}-(0[1-9]|1[0-2])$/.test(data.origin_month) ? data.origin_month : null;
}

function observationEnd(origin) {
  // 기준월 t에서 2개월 전까지의 12개월(t-13 … t-2)만 전망에 사용한다.
  const date = new Date(origin + "-01T00:00:00Z");
  date.setUTCMonth(date.getUTCMonth() - 2);
  return date.toISOString().slice(0, 7);
}

// 기준월 설정은 화면을 열 때 한 번만 읽는다(주기적 재조회 없음).
function useOrigin() {
  const [origin, setOrigin] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    api("config", controller.signal).then(data => {
      if (!controller.signal.aborted) setOrigin(activeMonth(data));
    }).catch(() => { if (!controller.signal.aborted) setOrigin(null); });
    return () => controller.abort();
  }, []);
  return origin;
}

export function activities(items, rows) {
  if (!Array.isArray(rows) || rows.length !== items.length) return [];
  return items.map(({complex_id, area}, i) => {
    const row = rows[i];
    if (!complex_id || typeof area !== "string" || !area || row?.complex_id !== complex_id ||
        row.area !== area || !["활발","보통","희소"].includes(row.grade) ||
        typeof row.zero_active_notice !== "boolean" ||
        (row.zero_active_notice && (row.grade !== "활발" ||
          typeof row.zero_active_message !== "string" || !row.zero_active_message.trim()))) return null;
    return {grade:row.grade, warning:row.zero_active_notice ? row.zero_active_message : null};
  });
}

// Which homes get a grade: the list, and in a renewal the current home before it.
export function ratedItems(data) {
  return !data ? undefined : data.current ? [data.current, ...data.items] : data.items;
}

function useActivities(items, origin) {
  const [result, setResult] = useState(null);
  useEffect(() => {
    setResult(null);
    if (!origin || !items?.length) return;
    const controller = new AbortController();
    const body = {items:items.map(({complex_id,area}) => ({complex_id,area}))};
    api("activity", controller.signal, body).then(rows => {
      if (!controller.signal.aborted) setResult({origin, items, rows:activities(items,rows)});
    }).catch(() => {
      if (!controller.signal.aborted) setResult({origin, items, rows:[]});
    });
    return () => controller.abort();
  }, [origin, items]);
  return origin && items && result?.origin === origin && result.items === items ? result.rows : null;
}

function Card({item, activity, showActivity, loading, budget, origin}) {
  const {complex_id,name,address,area,n,median,ratio,change,previous,previous_n,sale_n,distance_m} = item;
  const difference = median - previous;
  const stats = jeonseIndicators({
    jeonse:{n,median}, sale:{n:sale_n}, comparison:{status:"ok",ratio_pct:ratio},
    jeonse_change:{status:"ok", current_n:n, previous_n, previous_median_manwon:previous,
      change_pct:change, difference_manwon:difference, absolute_difference_manwon:Math.abs(difference),
      label:change <= -10 ? "역전세 압력 높음" : change <= -5 ? "하락 주의" : null}
  });
  const smallSamples = [[n,"신규 전세"],[sale_n,"매매"],[previous_n,"2년 전 신규 전세"]]
    .filter(([count]) => count === 1).map(([,label]) => label);
  const band = Number.isFinite(median) && ["여유","적정","도전"].includes(item.band) ? item.band : "자료 부족";
  return <article data-testid="personal-card">
    <div className="jp-tags">
      {budget != null && <span data-band={band}>{band}</span>}
      {showActivity && <span data-testid="activity-badge" data-grade={activity?.grade}>전세 거래 예측 · {activity?.grade || (loading ? "조회 중" : "자료 부족")}</span>}
    </div>
    <h3>{name} · {area}㎡</h3>
    <small>{address}{Number.isFinite(distance_m) && " · " + rentalValue(Math.round(distance_m),"m")}</small>
    <p><strong>{rentalValue(median)}</strong> · 신규 {n ?? 0}건</p>
    {smallSamples.length > 0 && <em>{smallSampleLabel} · {smallSamples.join(", ")}</em>}
    <dl>
      <dt>전세가율</dt><dd>{indicatorPercent(stats.ratio)} {stats.ratioLabel && stats.ratioLabel !== smallSampleLabel && <em>{stats.ratioLabel}</em>}</dd>
      <dt>2년 전 대비</dt><dd>{stats.changeText} {stats.changeLabel && stats.changeLabel !== smallSampleLabel && <em>{stats.changeLabel}</em>}</dd>
    </dl>
    {showActivity && activity?.warning && <p data-testid="activity-warning">
      {activity.warning} 전망은 {observationEnd(origin)}까지의 12개월을 관측해, 이번 달을 포함한 최근 12개월 실거래 집계와 기간이 다릅니다.
    </p>}
    <a href={"/?" + new URLSearchParams({complex_id,exclusive_m2:area})}>단지 상세 보기 →</a>
  </article>;
}

export function Results({data, query, origin, rows, onPage}) {
  const enabled = !!origin;
  const {current,scenario,items,total} = data;
  const renewal = query.deposit != null;
  const {page} = query;
  const conclusion = renewal ? renewalConclusion(scenario, current?.median) : null;
  const changeText = renewal ? jeonseIndicators({
    jeonse:{n:current.n, median:current.median}, sale:{n:current.sale_n}, comparison:{status:"ok", ratio_pct:current.ratio},
    jeonse_change:{status:"ok", current_n:current.n, previous_n:current.previous_n, previous_median_manwon:current.previous,
      change_pct:current.change, difference_manwon:current.median - current.previous,
      absolute_difference_manwon:Math.abs(current.median - current.previous), label:null}
  }).changeText : "";
  // `rows` follows ratedItems(): the current home first in a renewal, then the list in its own order.
  const card = (item, i) => <Card key={JSON.stringify([item.complex_id,item.area])} item={item}
    origin={origin} budget={query.budget} showActivity={enabled} loading={enabled && !rows} activity={rows?.[i]}/>;
  return <section data-testid="personal-results">
    {renewal && <div data-testid="renewal-comparison">
      <h2>만기 보증금 비교</h2>
      {conclusion && <p className="jp-conclusion" data-tone={conclusion.tone} data-testid="renewal-conclusion">{conclusion.text}</p>}
      <div className="jp-grid">
        <article><small>① 내 재계약 가정액 (5% 인상)</small><strong>{rentalValue(scenario)}</strong>
          <small>현재 보증금 {rentalValue(query.deposit)}</small></article>
        <article><small>② 현재 신규 시세 · 신규 {current.n ?? 0}건</small>
          <strong>{rentalValue(current.median)}</strong>
          <small>가정액 대비 차액</small>
          <strong className="jp-diff">{Number.isFinite(current.median) ? rentalValue(current.median - scenario) : "자료 부족"}</strong></article>
        <article><small>③ 2년 전 시세 대비 변동 · {current.previous_n ?? 0}건</small>
          <strong>{rentalValue(current.previous)}</strong>
          <small>{changeText}</small></article>
      </div>
      <h2>현재 단지 지표</h2>
      <div className="jp-grid">{card(current, 0)}</div>
      <h2>예산 내 주변 단지</h2>
      <p>가정액 {rentalValue(scenario)} 이하 · 반경 3km 이내 · 전용면적 ±5㎡ · 가까운 순</p>
    </div>}
    {!renewal && <h2>{query.district} · {total}개 면적</h2>}
    {enabled && <p className="jp-activity-note">전세 거래 예측은 앞으로 3개월 안에 신규 전세 계약이 나올 가능성을 서울 안에서 비교한 등급입니다. 거래 건수·가격·매물 수를 예측하지 않습니다.</p>}
    {!items.length && <p>조건에 맞는 단지가 없습니다.</p>}
    <div className="jp-grid">{items.map((item,i) => card(item, renewal ? i + 1 : i))}</div>
    {!renewal && total > 12 && <div className="jp-pages">
      <button data-testid="personal-prev" disabled={!page} onClick={() => onPage(page-1)}>이전</button>
      {page+1} / {Math.ceil(total/12)}
      <button data-testid="personal-next" disabled={(page+1)*12 >= total} onClick={() => onPage(page+1)}>다음</button>
    </div>}
  </section>;
}

export default function Personal({embedded = false}) {
  const [renewal, setRenewal] = useState(false);
  const [district, setDistrict] = useState("");
  const [id, setId] = useState("");
  const [query, setQuery] = useState(null);
  const [invalid, setInvalid] = useState(false);
  const [deposit, setDeposit] = useState("");
  const districts = useRequest("districts");
  const homes = useRequest(renewal && district ? "homes?" + new URLSearchParams({district}) : null);
  const selected = homes.data?.find(home => home.complex_id === id);
  const result = useRequest(query && (renewal ? "renewal" : "search"), query);
  const origin = useOrigin();
  const rows = useActivities(useMemo(() => ratedItems(result.data), [result.data]), origin);
  function clear() { setQuery(null); setInvalid(false); }
  function submit(event) {
    event.preventDefault();
    const {area,deposit,budget,low,high} = Object.fromEntries(new FormData(event.currentTarget));
    if (!renewal && +low >= +high) { setInvalid(true); return; }
    setQuery(renewal ? {district,complex_id:id,area,deposit:+deposit}
      : {district,budget:+budget,low:+low,high:+high,page:0});
  }
  const Shell = embedded ? "section" : "main";
  return <Shell className={"jp-personal" + (embedded ? " embedded" : "")}>
    {!embedded && <a href="?map=1">← 집핏 지도</a>} {!embedded && "·"} <small>맞춤 전세</small>
    <h1>{renewal ? "만기 후에도 이 집에 살까?" : "내 예산으로 어디까지 가능할까?"}</h1>
    <div className="jp-modes">
      {["신규 탐색","만기 예정"].map((label,i) => <button key={label}
        data-testid={i ? "mode-b" : "mode-a"} aria-pressed={renewal === !!i}
        onClick={() => { if (renewal !== !!i) { clear(); setId(""); setDeposit(""); setRenewal(!!i); } }}>{label}</button>)}
    </div>
    <form onChange={clear} onSubmit={submit}>
      <label>서울 자치구<select required name="district" value={district}
        onChange={event => {setDistrict(event.target.value); setId("");}}>
        <option value="">자치구 선택</option>
        {districts.data?.map(value => <option key={value}>{value}</option>)}
      </select></label>
      {/* Keys: without them React reuses the inputs of the other mode, values included. */}
      {renewal ? <React.Fragment key="renewal">
        <label>현재 단지<select required name="complex_id" value={id} onChange={event => setId(event.target.value)}>
          <option value="">{homes.loading ? "조회 중…" : "단지 선택"}</option>
          {homes.data?.map(home => <option key={home.complex_id} value={home.complex_id}>{home.name} · {home.address}</option>)}
        </select></label>
        <label>전용면적<select required key={id} name="area">
          <option value="">면적 선택</option>
          {selected?.areas.map(area => <option key={area} value={area}>{area}㎡</option>)}
        </select></label>
        <label>현재 보증금 (만원)<input required type="number" min="1" name="deposit" placeholder="예) 45000"
          value={deposit} onChange={event => setDeposit(event.target.value)}/>
          <output className="jp-amount" data-testid="deposit-preview">{koreanAmount(deposit) || "\u00a0"}</output></label>
      </React.Fragment> : <React.Fragment key="search">
        <label>전세 예산 (만원)<input required type="number" min="1" name="budget" placeholder="예) 50000"/></label>
        <label>전용면적 이상 (㎡)<input required type="number" min="0" step="any" name="low" defaultValue="59"/></label>
        <label>전용면적 미만 (㎡)<input required type="number" min="0" step="any" name="high" defaultValue="85"/></label>
      </React.Fragment>}
      <button data-testid="personal-submit" disabled={result.loading}>{renewal ? "보증금 비교" : "단지 찾기"}</button>
    </form>
    <aside>
      <b>최근 12개월 신규 순수전세 실거래 중앙값 기준</b>
      {!renewal && <p>여유 · 예산의 90% 이하　 적정 · 90% 초과~예산 이하　 도전 · 예산 초과</p>}
      {renewal && <p>보증금 5% 인상은 비교를 위한 가정입니다. 실제 적용 여부는 계약서와 관련 법령을 직접 확인하세요.</p>}
      <p>전세가율은 참고 지표이며, 2년 전 대비 전세가 변동은 역전세 압력을 살피는 참고 지표입니다. 등기부등본과 보증보험 가입 가능 여부를 직접 확인하세요.</p>
    </aside>
    {invalid && <p role="alert">면적 상한을 하한보다 크게 입력하세요.</p>}
    {(districts.error || homes.error || result.error) && <p role="alert">조회하지 못했습니다. 입력 조건을 확인하고 다시 시도하세요.</p>}
    {result.loading && <p role="status">실거래 조회 중…</p>}
    {result.data && <Results data={result.data} query={query} origin={origin} rows={rows}
      onPage={page => setQuery({...query,page})}/>}
  </Shell>;
}
