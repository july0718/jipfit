import test from "node:test";
import assert from "node:assert/strict";
import { comparisonRequest } from "./accountCompatibility.mjs";
const items = [1,2,3,4].map(n => ({complex_id: "home"+n, area_group: n===1?60:85}));
test("legacy server keeps both area choices, horizon and name as comparison note", () => {
  const request = comparisonRequest(items.slice(0,2),12,"내 후보",{username:"member"});
  assert.equal(request.path,"/comparison");
  assert.deepEqual(request.body,{left_id:"home1",left_area:60,right_id:"home2",right_area:85,months:12,note:"내 후보"});
});
test("legacy server cannot silently drop the third and fourth home", () => {
  assert.equal(comparisonRequest(items,12,"내 후보",{username:"member"}),null);
});
test("new server preserves four named candidates without sending display-only fields", () => {
  const request = comparisonRequest(items.map(item=>({...item,name:"표시 이름"})),6,"내 후보",{comparison_lists:[]});
  assert.equal(request.path,"/comparison-list");
  assert.deepEqual(request.body,{name:"내 후보",months:6,items});
});
test("one home never creates a saved comparison", () => {
  assert.equal(comparisonRequest(items.slice(0,1),12,"내 후보",{comparison_lists:[]}),null);
});
