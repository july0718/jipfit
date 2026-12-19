import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const { outputFiles } = buildSync({
  entryPoints: [import.meta.dirname + "/MarketOutlook.jsx"], bundle: true,
  write: false, platform: "node", external: ["react"]
});
const component = { exports: {} };
new Function("module", "require", outputFiles[0].text)(component, createRequire(import.meta.url));
const { MarketOutlookCard } = component.exports;
const render = data => renderToStaticMarkup(React.createElement(MarketOutlookCard, { data }));
const snapshot = {
  month: "2024-09", target_month: "2026-09", historical: true, model: "D_F_BOND_DEMAND_MICRO_MKT",
  q10: 23.467783010048166, q50: 45.608744857217474, q90: 77.33564870056036,
  p: 0.013451647981096847, note: "참고용 · 서울 25개 구 공통 실거래 기준"
};

test("서울 전체 과거 검증용 전망은 변동률과 하락 확률을 구분한다", () => {
  const html = render(snapshot);
  for (const value of ["과거 검증용 전망", "2024-09", "2026-09", snapshot.note,
    "개별 단지 예측이 아닌 서울 전체 시장 참고 지표입니다.", "+23.47%", "+45.61%", "+77.34%", "1.35%"]) {
    assert.ok(html.includes(value), value);
  }
  assert.doesNotMatch(html, /만원|억원/);
  const mixed = render({ ...snapshot, q10: -10, q50: -5, q90: 10 });
  assert.match(mixed, /left:25%/);
  assert.match(mixed, /-5.00%/);
});

test("로딩과 오류를 구분하고 잘못된 검증 구간과 수치를 숨긴다", () => {
  assert.match(render(undefined), /불러오는 중/);
  assert.match(render(null), /다시 시도/);
  for (const invalid of [{ historical: false }, { target_month: "2026-10" }, { month: "2024-10" },
    { model: "other" }, { p: -1 }, { p: 1.1 }, { q50: NaN }, { q10: 50 }, { q90: null },
    { q10: 0, q50: 0, q90: 0 }]) {
    const html = render({ ...snapshot, ...invalid });
    assert.match(html, /다시 시도/);
    assert.doesNotMatch(html, /%/);
  }
});
