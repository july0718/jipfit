import test from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";

test("market outlook forwards only public GET requests without account cookies", async t => {
  const snapshot = {month:"2024-09", target_month:"2026-09", historical:true};
  const upstream = t.mock.method(globalThis, "fetch", async () => Response.json(snapshot));
  const env = {API_ORIGIN:"https://api.invalid"};
  const path = "/api/market/outlook-24m";
  const url = "https://site.invalid" + path;
  for (const method of ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]) {
    assert.equal((await worker.fetch(new Request(url, {method}), env)).status, 405);
  }
  const response = await worker.fetch(new Request(url, {headers:{Cookie:"jipfit_session=test"}}), env);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), snapshot);
  assert.equal(upstream.mock.callCount(), 1);
  const [target, options] = upstream.mock.calls[0].arguments;
  assert.equal(target.href, env.API_ORIGIN + path);
  assert.equal(options.method, "GET");
  assert.equal(options.headers.has("Cookie"), false);
});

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
