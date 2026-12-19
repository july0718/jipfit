import React, { useEffect, useMemo, useState } from "react";

import { formatEok, formatWon, perPyeong, tradePyeongLabel, unitAreaLabel } from "./display.mjs";
import { TRADE_PAGE_SIZE, tradePage, tradePageCount } from "./tradePaging.mjs";
import { tradeExtremes } from "./tradeSummary.mjs";

// Props: {rows, allRows, error, retry, basis, unit, years}
// rows is the selected period (null while loading): its count, table, paging and single-trade
// extremes all come from the same rows. allRows is the unfiltered history and only tells the two
// empty states apart. This component never imports ComplexDetail.
//
// 평 | ㎡ applies to the 평형 column. A row without a confirmed supply pyeong keeps "전용";
// unitAreaLabel decides the wording. Without a unit prop the previous tradePyeongLabel is kept.
function tradeAreaLabel(row, unit) {
  if (unit !== "pyeong" && unit !== "m2") return tradePyeongLabel(row);
  const pyeong = Number(row.pyeong);
  const group = pyeong > 0
    ? {pyeong_min: pyeong, pyeong_max: pyeong, representative_area: row.area}
    : {representative_area: row.area};
  return unitAreaLabel(group, unit);
}

export default function TradeHistory({ rows, allRows, error, retry, basis, unit, years }) {
  const [page, setPage] = useState(0);
  // A different period or a different complex/area group replaces rows, so start from the first page.
  useEffect(() => { setPage(0); }, [rows, years]);

  const extremes = useMemo(() => tradeExtremes(rows), [rows]);
  const pageCount = tradePageCount(rows);
  const currentPage = Math.min(Math.max(0, page), pageCount - 1);
  const pageRows = tradePage(rows, currentPage);
  const hasAnyTrades = Boolean((allRows || rows)?.length);

  return <section className="trade-history" aria-label="실거래 이력">
    <h3>실거래 이력{rows && <small> · {rows.length.toLocaleString("ko-KR")}건</small>}</h3>
    {error ? <p role="alert">{error} <button type="button" onClick={retry}>다시 조회</button></p>
      : rows == null ? <p>실거래 이력을 불러오는 중입니다.</p>
      : rows.length === 0 ? <p>{hasAnyTrades
        ? "선택한 기간에 실거래가 없습니다. ‘전체’를 눌러 확인해 보세요."
        : "이 면적군에 등록된 실거래가 없습니다."}</p>
      : <>
        {extremes && <ul className="trade-extremes" aria-label="선택 기간 최고·최저 실거래">
          <li className="trade-extreme-high"><b>최고</b> <strong>{formatEok(extremes.high.price)}</strong> <small>({extremes.high.date})</small></li>
          <li className="trade-extreme-low"><b>최저</b> <strong>{formatEok(extremes.low.price)}</strong> <small>({extremes.low.date})</small></li>
        </ul>}
        <div className="trade-table-wrap">
          <table>
            <thead><tr>
              <th>계약일</th>
              <th>평형</th>
              <th>층</th>
              <th>거래금액</th>
              <th>{basis === "supply" ? "공급평당가" : "전용평당가"}</th>
            </tr></thead>
            <tbody>{pageRows.map((row, index) => {
              const rowIndex = currentPage * TRADE_PAGE_SIZE + index;
              const unitPrice = perPyeong(row, basis);
              // One trade each: the extreme rows tradeExtremes picked over the whole period.
              // The badge follows its row onto whichever page shows it; cancelled rows never match.
              const badge = !extremes ? null
                : rowIndex === extremes.high.index ? "high"
                : rowIndex === extremes.low.index ? "low" : null;
              return <tr key={rowIndex} className={row.is_cancelled ? "cancelled-trade" : undefined}>
                <td>{row.contract_date}{row.is_cancelled && <strong> · 해제</strong>}</td>
                <td>{tradeAreaLabel(row, unit)}</td>
                <td>{row.floor ?? "미상"}</td>
                <td>
                  {formatWon(row.price_manwon)}{badge && <>{" "}<span className={`trade-badge trade-badge-${badge}`}>{badge === "high" ? "최고" : "최저"}</span></>}
                </td>
                <td>{unitPrice != null ? Math.round(unitPrice).toLocaleString("ko-KR") + "만" : "—"}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
        {rows.length > TRADE_PAGE_SIZE && <div className="trade-pager">
          <button type="button" disabled={currentPage === 0} onClick={() => setPage(Math.max(0, currentPage - 1))}>앞 페이지</button>
          <span>{currentPage + 1} / {pageCount}</span>
          <button type="button" disabled={currentPage + 1 >= pageCount} onClick={() => setPage(Math.min(pageCount - 1, currentPage + 1))}>이전 거래</button>
        </div>}
      </>}
  </section>;
}
