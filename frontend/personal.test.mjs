import test from "node:test";
import assert from "node:assert/strict";

import {createRequire} from "node:module";
import {buildSync} from "esbuild";
import React from "react";
import {renderToStaticMarkup} from "react-dom/server";

const {outputFiles} = buildSync({
  entryPoints:[import.meta.dirname + "/Personal.jsx"], bundle:true, write:false, platform:"node", external:["react"]
});
const component = {exports:{}};
new Function("module","require",outputFiles[0].text)(component,createRequire(import.meta.url));
const {default:Personal, Results, activities, activeMonth, ratedItems} = component.exports;
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const item = {complex_id:"A+B",name:"가람",address:"서울",area:"59.0001",n:3,median:45000,
  previous:50000,previous_n:2,sale_n:2,ratio:80,change:-10,band:"여유"};
const query = {district:"광진구",budget:50000,page:0};
const data = {items:[item],total:13};
const raw = {...item,grade:"활발",zero_active_notice:true,zero_active_message:"0건 주의",score:76543};
const rows = activities([item],[raw]);

test("initial search and disabled results never display activity", () => {
  const shell = render(Personal);
  assert.match(shell,/등기부등본과 보증보험/);
  assert.doesNotMatch(shell,/5% 인상/);
  const html = render(Results,{query,data,rows,origin:null});
  for (const label of ["여유","고전세가율 높음","역전세 압력 높음","5,000만원 하락","A%2BB","59.0001","personal-next"]) assert.ok(html.includes(label),label);
  assert.doesNotMatch(html,/거래 예측|활발|0건 주의/);
});
test("only exact pairs with approved grades and valid warnings are usable", () => {
  for (const patch of [{area:"59.00010"},{complex_id:"B"},{grade:"보통"},{grade:"기타"},{zero_active_message:""}])
    assert.deepEqual(activities([item],[{...raw,...patch}]),[null]);
  assert.deepEqual(activities([item],[]),[]);
  const html = render(Results,{query,data,origin:"2027-01",rows});
  assert.match(html,/활발/);
  assert.match(html,/0건 주의.*2026-11까지의 12개월.*실거래 집계와 기간이 다릅니다/);
  assert.doesNotMatch(html,/76543|점수|확률|순위|JP8/);
});
test("unavailable activity preserves statistics and small sample caution", () => {
  const html = render(Results,{query,data:{items:[{...item,n:1}]},origin:"2027-01",rows:[]});
  assert.match(html,/자료 부족/);
  assert.equal(html.split("소표본 주의(N=1)").length,2);
  assert.match(html,/45,000만원/);
  assert.doesNotMatch(html,/역전세 압력 높음|고전세가율 높음/);
});
test("renewal grades the current home and every alternative, each once and in the same order", () => {
  const props = {query:{deposit:40000},data:{current:item,scenario:42000,
    items:[{...item,complex_id:"B",name:"나루"},{...item,complex_id:"C",name:"다온"}]},
    rows:[{grade:"희소"},rows[0],{grade:"보통"}],origin:"2027-01"};
  const html = render(Results,props);
  for (const label of ["40,000만원","42,000만원","3,000만원","50,000만원"]) assert.ok(html.includes(label),label);
  const cards = html.split('data-testid="personal-card"').slice(1);
  assert.deepEqual(cards.map(card => [card.match(/가람|나루|다온/)[0], card.match(/전세 거래 예측 · (활발|보통|희소)/)[1]]),
    [["가람","희소"],["나루","활발"],["다온","보통"]]);
  assert.match(render(Results,{...props,rows:null}),/전세 거래 예측 · 조회 중/);
  assert.deepEqual(ratedItems(props.data).map(home => home.name),["가람","나루","다온"]);
  assert.deepEqual(ratedItems(data),[item]);
  assert.equal(ratedItems(undefined),undefined);
  assert.doesNotMatch(render(Results,{...props,origin:null}),/활발|0건 주의/);
});

test("activity requires enabled config with a valid reference month", () => {
  for (const origin_month of [undefined,null,"2027-13","2027-00","2027-1"])
    assert.equal(activeMonth({enabled:true,origin_month}),null);
  assert.equal(activeMonth({enabled:false,origin_month:"2027-01"}),null);
  assert.equal(activeMonth({enabled:true,origin_month:"2027-01"}),"2027-01");
  assert.match(render(Results,{query,data,rows,origin:"2027-02"}),/2026-12까지의 12개월/);
});

test("renewal shows conclusion first, then assumption, market and change cards in order", () => {
  const html = render(Results,{query:{deposit:40000},data:{current:{...item,median:80000,previous:70000},scenario:89250,items:[]},
    rows:[],origin:null});
  assert.match(html,/data-testid="renewal-conclusion"[^>]*>5% 인상 시\(8억 9,250만원\)/);
  const order = ["renewal-conclusion","① 내 재계약 가정액","② 현재 신규 시세","③ 2년 전 시세"].map(label => html.indexOf(label));
  assert.ok(order.every((at,i) => at > -1 && (!i || at > order[i-1])), String(order));
});
