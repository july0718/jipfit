import test from "node:test";
import assert from "node:assert/strict";
import { buildSearch, parseUrlState } from "./urlState.mjs";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";

test("state round-trips through the query and keeps unrelated parameters", () => {
  const state = {gu: "송파구", horizon: 12, complexId: "서울특별시 송파구 가락동|913|헬리오시티", areaGroup: 85, mode: "renewal",
    filters: {...EMPTY_FILTERS, priceMax: "15", priceBands: ["from10"], exclusiveBands: ["e85"], station: "500", households: "1000"}};
  const search = buildSearch("?map=1&gu=old", state);
  assert.match(search, /^\?map=1&/);
  assert.deepEqual(parseUrlState(search), {...state, gu: "송파구"});
});
test("defaults leave no managed query and unknown values are dropped", () => {
  assert.equal(buildSearch("", {gu: "", horizon: null, complexId: "", areaGroup: null, mode: "sale", filters: EMPTY_FILTERS}), "");
  const parsed = parseUrlState("?horizon=7&mode=x&price_min=abc&size=e85,zzz&area_group=-3&gu=" + "가".repeat(30));
  assert.equal(parsed.horizon, null);
  assert.equal(parsed.mode, "sale");
  assert.equal(parsed.filters.priceMin, "");
  assert.deepEqual(parsed.filters.exclusiveBands, ["e85"]);
  assert.equal(parsed.areaGroup, null);
  assert.equal(parsed.gu, "");
});
