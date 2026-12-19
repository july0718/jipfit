import test from "node:test";
import assert from "node:assert/strict";
import worker from "./_worker.js";

test("internal and unknown rental paths never reach assets or the API", async () => {
  for (const path of ["/internal/jeonse/raw", "/internal/jeonse/publish", "/internal/jeonse/range",
    "/api/jeonse/range", "/api/personal/admin", "/api/rentals/activity/other", "/api/rentals/activity/map/internal"]) {
    const response = await worker.fetch(new Request("https://site.invalid"+path), {});
    assert.equal(response.status,404);
  }
});

test("personal and rental routes enforce methods, POST origin and no-store", async t => {
  const upstream = t.mock.method(globalThis,"fetch",async () => Response.json({ok:true}));
  const env = {API_ORIGIN:"https://api.invalid"};
  for (const suffix of ["rentals","rentals/activity","rentals/activity/batch","rentals/activity/map","rentals/activity/map/summary",
    "personal/config","personal/districts","personal/homes","personal/search","personal/renewal","personal/activity"]) {
    const url="https://site.invalid/api/"+suffix;
    const post=suffix.startsWith("rentals/activity/map") || /^personal\/(search|renewal|activity)$/.test(suffix);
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
  assert.equal(upstream.mock.callCount(),11);
});

for (const suffix of ["", "/summary"]) test("map"+suffix+" exposes the upstream edition and no session cookies", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => Response.json({items:[]}, {
    headers:{"X-Jipfit-Edition":"edition-1", "Set-Cookie":"jipfit_session=test"}
  }));
  const env = {API_ORIGIN:"https://api.invalid"};
  const path = "/api/rentals/activity/map"+suffix;
  const body = suffix ? "{}" : JSON.stringify({items:[{complex_id:"a", area_group:60}]});
  const headers = {"X-Jipfit-Action":"1", "X-Jipfit-Edition":"client", Cookie:"jipfit_session=test"};
  const response = await worker.fetch(new Request("https://site.invalid"+path, {method:"POST", headers, body}), env);
  assert.equal(response.headers.get("X-Jipfit-Edition"), "edition-1");
  assert.equal(response.headers.has("Set-Cookie"), false);
  const [target, options] = upstream.mock.calls[0].arguments;
  assert.equal(target.href, env.API_ORIGIN+path);
  assert.equal(options.method, "POST");
  assert.equal(options.cache, "no-store");
  assert.equal(options.headers.get("Content-Type"), "application/json");
  assert.equal(options.headers.get("X-Jipfit-Action"), "1");
  assert.equal(options.headers.has("X-Jipfit-Edition"), false);
  assert.equal(options.headers.has("Cookie"), false);
  assert.equal(await new Response(options.body).text(), body);
  const batch = await worker.fetch(new Request("https://site.invalid/api/rentals/activity/batch"), env);
  assert.equal(batch.headers.has("X-Jipfit-Edition"), false);
});
