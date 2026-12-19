import test from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";

test("internal and unknown rental paths never reach assets or the API", async () => {
  for (const path of ["/internal/jeonse/raw", "/internal/jeonse/publish", "/internal/jeonse/range",
    "/api/jeonse/range", "/api/personal/admin", "/api/rentals/activity/other"]) {
    const response = await worker.fetch(new Request("https://site.invalid"+path), {});
    assert.equal(response.status,404);
  }
});

test("personal and rental routes enforce methods, POST origin and no-store", async t => {
  const upstream = t.mock.method(globalThis,"fetch",async () => Response.json({ok:true}));
  const env = {API_ORIGIN:"https://api.invalid"};
  for (const suffix of ["rentals","rentals/activity","rentals/activity/batch",
    "personal/config","personal/districts","personal/homes","personal/search","personal/renewal","personal/activity"]) {
    const url="https://site.invalid/api/"+suffix;
    const post=/^personal\/(search|renewal|activity)$/.test(suffix);
    const method=post?"POST":"GET";
    const headers={"X-Jipfit-Action":"1",Origin:"https://site.invalid"};
    assert.equal((await worker.fetch(new Request(url,{method:post?"GET":"POST"}),env)).status,405);
    if(post) {
      assert.equal((await worker.fetch(new Request(url,{method}),env)).status,403);
      assert.equal((await worker.fetch(new Request(url,{method,headers:{...headers,Origin:"https://other.invalid"}}),env)).status,403);
    }
    const response=await worker.fetch(new Request(url,{method,headers}),env);
    assert.equal(response.status,200);
    assert.equal(response.headers.get("cache-control"),"no-store");
  }
  assert.equal(upstream.mock.callCount(),9);
});
