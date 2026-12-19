import test from "node:test";
import assert from "node:assert/strict";
import {activityResult, contracts, dashboardIndicators as jeonseIndicators, kstMonth, loadActivities, pickType, readRentals, rentalUrl} from "./rentals.mjs";

test("exact area precedes group and six or twelve months only", () => {
  const types = ["59.800001","59.800002"].map(exclusive_m2 => ({exclusive_m2, area_group: 60}));
  assert.equal(pickType(types, "59.800002", 60), types[1]);
  assert.equal(pickType(types, "59.80000200", 60), types[1]);
  assert.equal(pickType(types, "59.800002000000001", 60), undefined);
  assert.equal(pickType(types, "unknown", 60), undefined);
  assert.equal(rentalUrl("a",60,3), null);
  assert.equal(rentalUrl("a",60,12), "/api/rentals?complex_id=a&area_group=60&months=12");
});

test("four mutually exclusive histories reject ambiguous records", () => {
  const recent = ["jeonse","monthly"].flatMap(rental_type => ["new","renewal",null].map(contract_kind =>
    ({area: 60, rental_type, contract_kind, monthly_rent_manwon: rental_type === "monthly" ? 10 : 0})));
  recent.push({...recent[0], monthly_rent_manwon: 10}, {...recent[1], area: 61});
  for (const r of recent.slice(0,6).filter(r => r.contract_kind)) {
    assert.deepEqual(contracts({area: 60, monthly: {recent}, jeonse: {recent}}, r.rental_type, r.contract_kind), [r]);
  }
});

test("one observation on either side takes precedence", () => {
  for (const [j,s,p] of [[1,3,3],[3,1,3],[3,3,1],[3,3,3]]) {
    const info = jeonseIndicators({jeonse:{n:j,median:90}, sale:{n:s},
      comparison:{status:"ok",ratio_pct:80}, jeonse_change:{status:"ok",current_n:j,previous_n:p,
        previous_median_manwon:100,change_pct:-10,difference_manwon:-10,absolute_difference_manwon:10,label:"역전세 압력 높음"}});
    assert.equal(info.ratioLabel, Math.min(j,s) === 1 ? "소표본 주의(N=1)" : "고전세가율 높음");
    assert.equal(info.changeLabel, Math.min(j,p) === 1 ? "소표본 주의(N=1)" : "역전세 압력 높음");
  }
});

test("KST origin, t-2 disclosure lag, forward quarter and warning", () => {
  assert.equal(kstMonth(Date.parse("2026-12-31T15:00Z")), "2027-01");
  const data = {status:"ok", grade:"활발", zero_active_notice:true, zero_active_message:"주의",
    origin_month:"2026-12",data_through:"2026-10",target_start:"2027-01",target_end:"2027-03",exclusive_m2:"60.10"};
  const read = patch => activityResult({...data,...patch},"60.10","2026-12");
  assert.equal(read({}).warning,"주의");
  assert.equal(read({zero_active_notice:false}).warning,null);
  for (const patch of [{exclusive_m2:"60.11"},{grade:"90%"},{grade:"보통"},{data_through:"2026-11"},
    {origin_month:"2026-11"},{target_end:"2027-02"}]) assert.equal(read(patch).status,"unavailable");
});

test("single priority request, no late publishes or batches after abort", async t => {
  const requests = [];
  const controller = new AbortController();
  let selected = "5";
  t.mock.method(globalThis,"fetch",url => new Promise(resolve => requests.push({url, resolve})));
  const work = loadActivities("A",["1","2","3","4","5"],selected,controller.signal,()=>assert.fail());
  assert.equal(requests.length,1);
  assert.equal(requests[0].url,"/api/rentals/activity?complex_id=A&exclusive_m2=5");
  controller.abort();
  requests.forEach(r=>r.resolve({ok:false}));
  await work;
});

test("ordered repeated keys in batches of 64, missing precision never requested", async t => {
  const urls = [], seen = [];
  t.mock.method(globalThis,"fetch",async url => {
    urls.push(url);
    const keys = new URL(url,"http://localhost").searchParams.getAll("exclusive_m2");
    const rows = keys.map(() => ({status:"insufficient"}));
    return {ok:true,json:async () => url.includes("/batch?") ? rows : rows[0]};
  });
  const areas = Array.from({length:66}, (_,i) => String(i+1));
  await loadActivities("A",[null,undefined,...areas],"66",new AbortController().signal,
    (key,result) => {assert.equal(result.status,"insufficient"); seen.push(key);});
  assert.equal(urls.length,3);
  assert.equal(urls[0],"/api/rentals/activity?complex_id=A&exclusive_m2=66");
  assert.equal(urls[1],"/api/rentals/activity/batch?complex_id=A&exclusive_m2="+areas.slice(0,64).join("&exclusive_m2="));
  assert.equal(urls[2],"/api/rentals/activity/batch?complex_id=A&exclusive_m2=65");
  assert.deepEqual(seen,["66",...areas.slice(0,65)]);
});

test("legacy statistics remain selectable without precise area strings", async t => {
  const type = {area:60,jeonse:{n:0,recent:[]},monthly:{n:0,recent:[],bands:[]},comparison:{},
    sale:{n:1},conversion:{jeonse_n:0,monthly_n:0,formula:""}};
  const data = {complex_id:"A",area_group:60,months:12,start_date:"2026-01-01",end_date:"2026-12-01",
    types:[type,{...type,area:61,exclusive_m2:null}]};
  const request = t.mock.method(globalThis,"fetch",async () => ({ok:true,json:async () => data}));
  const {types} = await readRentals(rentalUrl("A",60,12), undefined, true);
  assert.equal(request.mock.calls[0].arguments[0], "/api/rentals?complex_id=A&area_group=60&months=12&exact=true");
  assert.equal(pickType(types,"60.00",60),type);
  assert.equal(pickType(types,"legacy:61",60),types[1]);
  assert.equal(jeonseIndicators(type).ratioLabel,"소표본 주의(N=1)");
});

import {createRequire} from "node:module";
import {buildSync} from "esbuild";
import React from "react";
import {renderToStaticMarkup} from "react-dom/server";

const {outputFiles} = buildSync({
  entryPoints:[import.meta.dirname + "/Rentals.jsx"], bundle:true, write:false, platform:"node", external:["react"]
});
const component = {exports:{}};
new Function("module","require",outputFiles[0].text)(component,createRequire(import.meta.url));
const {Dashboard, Rentals} = component.exports;
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));

test("initial shell supports missing group and independent loading", () => {
  assert.match(render(Rentals,{}),/자료 부족/);
  assert.match(render(Rentals,{complexId:"A",areaGroup:60}),/조회 중/);
});

test("three blocks show only approved fields and selected warning", () => {
  const type = {exclusive_m2:"60.001",area:60.001,jeonse:{n:1,median:20000,min:20000,max:20000,recent:[]},
    sale:{n:2,median:30000},comparison:{status:"ok",ratio_pct:66.67}};
  const report = {months:12,types:[type,{...type,exclusive_m2:"60.002"}]};
  const active = {grade:"활발",status:"ok",origin:"2026-12",through:"2026-10",start:"2027-01",end:"2027-03",
    warning:"주의문", probability:0.832,score:321,rank:555};
  const html = render(Dashboard,{report,type,results:{"60.001":active,"60.002":{status:"insufficient"}}});
  for (const value of ["outlook","risk","comparison","contracts","warning","grade","활발","— 자료 부족","소표본 주의(N=1)",
    "등기부등본","보증보험 가입 가능 여부","66.67%","2027-01","60.002㎡","주의문"]) assert.ok(html.includes(value),value);
  assert.equal(html.match(/<section/g).length,3);
  assert.equal(html.match(/<th>/g).length,5);
  assert.doesNotMatch(html,/JP8|전세사기|안전|확률|점수|순위|0\.832|321|555/);
  assert.doesNotMatch(html.split("</section>")[0],/%/);
  assert.doesNotMatch(render(Dashboard,{report,type,results:{"60.002":active}}),/주의문/);
  const legacy = {...type,exclusive_m2:null};
  const old = render(Dashboard,{report:{...report,types:[legacy]}, type:legacy,results:{"60.001":active}});
  assert.match(old,/— 자료 부족/);
  assert.match(old,/66.67%/);
  assert.doesNotMatch(old,/활발(?!도)|주의문/);
});
