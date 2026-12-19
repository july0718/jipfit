import React, { useState } from "react";
import { SCHOOL_LEVELS, schoolAt } from "./housingAnalysis.mjs";
import { districtOf } from "./staticData";
import { buildingAge, officialSchedules, scenario, verifiedDistance } from "./longTerm.mjs";

const display = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 4 });
const format = value => value !== 0 && Math.abs(value) < 0.0001 ? value.toString() : display.format(value);

export function Scenario() {
  const [result, setResult] = useState(null);
  function calculate(event) {
    event.preventDefault();
    const input = new FormData(event.currentTarget);
    setResult(scenario(input.get("amount"), input.get("rate")));
  }

  return <div className="scenario">
    <h3>3·5년 시나리오 직접 입력</h3>
    <form onSubmit={calculate} onChange={() => setResult(null)} autoComplete="off" noValidate>
      <label>기준금액 (만원)<input name="amount" type="number" step="any" required/></label>
      <label>연변화율 (%)<input name="rate" type="number" min="-100" step="any" required/></label>
      <button type="submit">계산하기</button>
    </form>
    <small>매년 같은 비율로 복리 계산하며 세금과 금융비용은 제외합니다.</small>
    <p>직접 입력한 연변화율을 적용한 가정입니다. 미래 가격을 예측한 값이 아닙니다.</p>
    <div aria-live="polite" aria-atomic="true">
      {result?.error ? <p role="alert">{result.error}</p> : result &&
        <table aria-label="직접 입력 가정 비교">
          <thead><tr>{["기준금액", "연변화율", "3년 후", "5년 후"].map(label =>
            <th key={label} scope="col">{label}</th>)}</tr></thead>
          <tbody><tr>
            <td>{format(result.principal)}만원</td><td>{format(result.rate)}%</td>
            <td>{format(result.three)}만원</td><td>{format(result.five)}만원</td>
          </tr></tbody>
        </table>}
    </div>
  </div>;
}

export const DETAIL_TABS = ["가격·예측", "실거래", "전월세", "입지·학군"];

// 상세 패널 상단에 고정되는 4탭. 패널 본문은 호출하는 쪽에서 `hidden`으로 나눈다.
export function DetailTabs({ tab, onChange, id }) {
  const last = DETAIL_TABS.length - 1;
  function navigate(event) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0 : event.key === "End" ? last
      : (tab + (event.key === "ArrowLeft" ? last : 1)) % (last + 1);
    onChange(next);
    event.currentTarget.children[next].focus();
  }
  return <div className="outlook-tabs detail-tabs" role="tablist" aria-label="상세 구분" onKeyDown={navigate}>
    {DETAIL_TABS.map((label, index) =>
      <button type="button" key={label} role="tab" id={id + "tab" + index}
        aria-controls={id + "panel" + index} aria-selected={tab === index}
        tabIndex={tab === index ? 0 : -1} onClick={() => onChange(index)}>{label}</button>)}
  </div>;
}

export function HoldingConditions({ complex }) {
  const { facilities, facility_sources: sources, holding } = complex;
  const cutoff = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(new Date());
  const age = buildingAge(holding?.construction, complex.complex_id, cutoff);
  const schedules = officialSchedules(holding?.schedules, districtOf(complex.complex_id), cutoff);
  const rows = [
    ["지하철역", verifiedDistance(facilities?.station, sources, "station", cutoff)],
    ...SCHOOL_LEVELS.map(level => [level, verifiedDistance(schoolAt(facilities, level), sources, "school", cutoff)])
  ];
  return <section className="holding-conditions" aria-label="시장 흐름 · 5~10년 보유 여건">
    <h3>시장 흐름 · 5~10년 보유 여건</h3>
    <dl>
      <dt>준공연도</dt><dd>{age ? <>{age.built}년<small>{age.source} · {age.as_of}</small></> : "자료 부족"}</dd>
      <dt>현재 연식</dt><dd>{age ? age.current + "년" : "자료 부족"}</dd>
      <dt>5년 후</dt><dd>{age ? age.five + "년" : "자료 부족"}</dd>
      <dt>10년 후</dt><dd>{age ? age.ten + "년" : "자료 부족"}</dd>
    </dl>
    <small>{age ? cutoff.slice(0, 4) + "년 기준 연도 차이입니다. 재건축 가능 여부는 별도 확인이 필요합니다."
      : "준공연도와 출처, 기준일을 함께 확인해야 연식을 계산할 수 있습니다."}</small>
    <p>가장 가까운 역과 학교까지의 직선거리입니다. 배정 학교는 별도로 확인하세요.</p>
    <dl>{rows.map(([label, data]) => <React.Fragment key={label}>
      <dt>{label}</dt><dd>{data ? <>{data.name} · {format(data.meters)} m<small>{data.source}</small></> : "자료 부족"}</dd>
    </React.Fragment>)}</dl>
    <dl><dt>공식 입주 일정</dt><dd>{schedules.length ? schedules.map(row =>
      <div key={row.project_id}>{row.project_id} · {row.status === "cancelled" ? "취소" :
        <>{row.region} {row.month} 예정 · {format(row.units)}세대</>}
        <small>{row.source} · {row.checked} 확인</small>
      </div>) : "자료 부족 · 최신 일정 미확인"}</dd></dl>
  </section>;
}
