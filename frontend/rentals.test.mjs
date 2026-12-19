import test from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";
import { indicatorPercent, jeonseIndicators, readRentals, rentalRange, rentalUrl, rentalValue } from "./rentals.mjs";

const url = rentalUrl("단지+1", 85, 6);
const fixture = {
  complex_id: "단지+1", area_group: 85, months: 6,
  start_date: "2026-07-01", end_date: "2026-12-19",
  types: [{
    area: 84.91, jeonse: { n: 0, recent: [] },
    monthly: { n: 0, bands: [], recent: [] }, sale: { n: 1 },
    comparison: { status: "자료 부족" },
    conversion: { jeonse_n: 0, monthly_n: 0, formula: "중앙값(100 × 12 × 월세 / (신규 전세 중앙값 − 보증금))" }
  }]
};

test("rental queries isolate complex, area and allowed periods", () => {
  assert.equal(new URL(url, "https://example.org").searchParams.get("complex_id"), "단지+1");
  assert.match(rentalUrl("a", 85, 12), /area_group=85&months=12$/);
  assert.equal(rentalUrl("a", 85, 3), null);
  assert.equal(rentalUrl("a", null, 6), null);
});

test("rental fetch forwards cancellation and rejects stale or mixed results", async t => {
  const { signal } = new AbortController();
  let body = fixture;
  const mock = t.mock.method(globalThis, "fetch", async () => Response.json(body));
  assert.deepEqual(await readRentals(url, signal), fixture);
  assert.equal(mock.mock.calls[0].arguments[1].signal, signal);
  for (const change of [{ complex_id: "b" }, { area_group: 60 }, { months: 12 },
    { types: [{ ...fixture.types[0], jeonse: { n: 1, recent: [{ area: 84.92, month: "2026-12" }] } }] }]) {
    body = { ...fixture, ...change };
    await assert.rejects(readRentals(url, signal), /불일치/);
  }
  body = { ...fixture, types: [] };
  assert.deepEqual(await readRentals(url, signal), body);
});

test("rental amounts preserve zero, negative gaps and missing samples", () => {
  assert.equal(rentalValue(0), "0만원");
  assert.equal(rentalValue(-2000), "-2,000만원");
  assert.equal(rentalValue(3.125, "%"), "3.13%");
  assert.equal(rentalValue(null), "자료 부족");
  const stats = { n: 2, min: 0, median: 5000, max: 10000 };
  assert.equal(rentalRange(stats), "0 / 5,000 / 10,000만원");
  assert.equal(rentalRange({ ...stats, n: 0 }), "자료 부족");
  assert.equal(rentalRange({ ...stats, median: null }), "자료 부족");
});

test("percentage formatting keeps nearby values on the correct side of cutoffs", () => {
  assert.equal(indicatorPercent(69.999), "70% 미만");
  assert.equal(indicatorPercent(79.999), "80% 미만");
  assert.equal(indicatorPercent(-4.999), "-5% 초과");
  assert.equal(indicatorPercent(-9.999), "-10% 초과");
  assert.equal(indicatorPercent(-0.001), "0% 미만");
  assert.equal(indicatorPercent(80), "80%");
  assert.equal(indicatorPercent(null), "자료 부족");
});

test("legacy ratios use unrounded values without inventing history", () => {
  for (const [ratio_pct, label] of [[69.999, "일반 구간"], [70, "고전세가율 주의"],
    [79.999, "고전세가율 주의"], [80, "고전세가율 높음"]]) {
    const result = jeonseIndicators({ jeonse: { n: 2 }, sale: { n: 2 },
      comparison: { status: "ok", ratio_pct } });
    assert.equal(result.ratioLabel, label);
    assert.equal(result.changeText, "자료 부족");
    assert.equal(result.changeLabel, null);
  }
});

test("jeonse changes remain independent of sale samples and preserve direction", () => {
  for (const [pct, label, expected] of [[-10, "역전세 압력 높음", "-10% · 1,000만원 하락"],
    [-5, "하락 주의", "-5% · 500만원 하락"], [0, null, "0% · 0만원 변동 없음"],
    [5, null, "5% · 500만원 상승"]]) {
    const result = jeonseIndicators({ jeonse: { n: 2, median: 10000 + pct * 100 },
      sale: { n: 0 }, comparison: { status: "자료 부족" },
      jeonse_change: { status: "ok", current_n: 2, previous_n: 2, previous_median_manwon: 10000,
        change_pct: pct, difference_manwon: pct * 100, absolute_difference_manwon: Math.abs(pct * 100), label } });
    assert.equal(result.ratioLabel, null);
    assert.equal(result.changeLabel, label);
    assert.equal(result.changeText, expected);
  }
});

test("one contract overrides legacy badges independently without hiding values", () => {
  const small = "소표본 참고 (거래 1건)";
  for (const [current_n, saleN, previous_n, ratioLabel, changeLabel] of [
    [1, 2, 2, small, small], [2, 1, 2, small, "역전세 압력 높음"],
    [2, 2, 1, "고전세가율 높음", small], [1, 1, 1, small, small]
  ]) {
    const result = jeonseIndicators({ jeonse: { n: current_n, median: 8000 }, sale: { n: saleN },
      comparison: { status: "ok", ratio_pct: 80, ratio_label: "고전세가율 높음", gap_manwon: 2000 },
      jeonse_change: { status: "ok", current_n, previous_n, previous_median_manwon: 10000,
        change_pct: -20, difference_manwon: -2000, absolute_difference_manwon: 2000, label: "역전세 압력 높음" } });
    assert.deepEqual(result, { ratio: 80, ratioLabel, gap: 2000, changeLabel, changeText: "-20% · 2,000만원 하락" });
  }
});

test("single samples also cover ordinary ratios and unchanged prices, after checking availability", () => {
  const type = { jeonse: { n: 1, median: 8000 }, sale: { n: 2 },
    comparison: { status: "ok", ratio_pct: 50 },
    jeonse_change: { status: "ok", current_n: 1, previous_n: 2, previous_median_manwon: 8000,
      change_pct: 0, difference_manwon: 0, absolute_difference_manwon: 0, label: null } };
  const result = jeonseIndicators(type);
  assert.equal(result.ratioLabel, "소표본 참고 (거래 1건)");
  assert.equal(result.changeLabel, "소표본 참고 (거래 1건)");
  type.comparison.status = "자료 부족";
  type.jeonse_change.previous_median_manwon = null;
  assert.deepEqual(jeonseIndicators(type), { ratio: null, ratioLabel: null, gap: null,
    changeLabel: null, changeText: "자료 부족" });
});

test("missing previous samples suppress only the change", () => {
  const result = jeonseIndicators({ jeonse: { n: 1, median: 8000 }, sale: { n: 2 },
    comparison: { status: "ok", ratio_pct: 80, ratio_label: "고전세가율 높음", gap_manwon: 2000 },
    jeonse_change: { status: "자료 부족", current_n: 1, previous_n: 0, previous_median_manwon: null } });
  assert.equal(result.ratio, 80);
  assert.equal(result.gap, 2000);
  assert.equal(result.changeText, "자료 부족");
  assert.equal(result.changeLabel, null);
});

test("Pages permits GET only for rentals", async t => {
  const mock = t.mock.method(globalThis, "fetch", async () => Response.json(fixture));
  const send = method => worker.fetch(new Request("https://example.org" + url, { method }),
    { API_ORIGIN: "https://api.example.org" });
  assert.equal((await send("POST")).status, 405);
  assert.deepEqual(await (await send("GET")).json(), fixture);
  assert.equal(mock.mock.callCount(), 1);
  assert.equal(String(mock.mock.calls[0].arguments[0]), "https://api.example.org" + url);
});

import {koreanAmount, renewalConclusion} from "./rentals.mjs";
test("koreanAmount formats 만원 input as 억 text and blanks invalid input", () => {
  assert.equal(koreanAmount(85000), "8억 5,000만원");
  assert.equal(koreanAmount(100000), "10억원");
  assert.equal(koreanAmount(9250), "9,250만원");
  for (const bad of ["", 0, -1, NaN, "abc"]) assert.equal(koreanAmount(bad), "");
});
test("renewalConclusion branches by gap and refuses missing data", () => {
  const high = renewalConclusion(89250, 80000);
  assert.equal(high.tone, "higher");
  assert.match(high.text, /8억 9,250만원.*8억원.*9,250만원 비쌉니다.*협상 여지/);
  assert.equal(renewalConclusion(70000, 80000).tone, "lower");
  assert.equal(renewalConclusion(80400, 80000).tone, "similar");
  assert.equal(renewalConclusion(80000, null), null);
});
