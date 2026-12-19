import assert from "node:assert/strict";
import {mkdir, writeFile} from "node:fs/promises";
import {join} from "node:path";
import {parseArgs} from "node:util";
import {JEONSE_GRADES} from "./jeonseMap.mjs";

const {values} = parseArgs({options: {
  "base-url": {type: "string", default: "http://127.0.0.1:59480"},
  widths: {type: "string", default: "1280,375"}
}});
const base = new URL(values["base-url"]);
assert.equal(base.origin, "http://127.0.0.1:59480", "격리 서버 전용");
const output = process.env.JIPFIT_MAP_OUTPUT;
assert.ok(output, "JIPFIT_MAP_OUTPUT 디렉터리를 지정하세요");
await mkdir(output, {recursive: true});
const {chromium} = await import(process.env.JIPFIT_PLAYWRIGHT_PATH || "playwright");
const browser = await chromium.launch({channel: "chrome", headless: true});
const endpoint = "/api/rentals/activity/map";
const summaryEndpoint = endpoint + "/summary";
const mapUrls = [endpoint, summaryEndpoint].map(path => base.origin + path);
const summary = [];

async function verify(page, report) {
  const list = page.locator("section.complex-list");
  // 변화율·전세 토글은 지도 우측 도구 모음에 있다.
  const sale = page.getByRole("checkbox", {name: /매매가 예측 표시/});
  const toggle = page.getByRole("checkbox", {name: /전세 거래 활발도 예측 표시/});
  const grades = list.locator(".jeonse-grades");
  const selects = list.locator(".list-controls select");
  const ready = () => page.locator('section.complex-list[aria-busy="false"]').waitFor({timeout: 180000});
  const capture = name => page.screenshot({path: join(output, report.width + "-" + name + ".png")});
  const batches = [];
  const catalogs = [];
  const calls = [];
  const overflowCheck = async selector => {
    const overflow = await page.locator(selector).evaluate(section => Math.max(
      ...[document.documentElement, section].map(node => node.scrollWidth - node.clientWidth)));
    report.maxOverflow = Math.max(report.maxOverflow, overflow);
    assert.equal(overflow, 0, selector + " 가로 넘침");
  };
  let outage = false;
  page.on("pageerror", () => report.pageErrors++);
  page.on("console", message => {
    if (message.type() !== "error") return;
    const url = message.location().url;
    if (url && !url.startsWith(base.origin + "/")) return;
    if (mapUrls.includes(url) && /Failed to load resource.*(413|503)/.test(message.text())) return;
    report.consoleErrors++;
  });
  await page.route("**/*", route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== base.origin) return route.abort();
    if (url.pathname === "/api/personal/activity") report.personalActivity++;
    if (mapUrls.includes(url.href)) {
      calls.push({path: url.pathname, method: request.method(), body: request.postDataJSON()});
      report.requests++;
      if (outage) return route.fulfill({status: 503, json: {detail: "unavailable"}});
    }
    return route.continue();
  });
  page.on("response", response => {
    if (new URL(response.url()).pathname === "/api/complexes") catalogs.push(response.json().catch(() => []));
    if (!mapUrls.includes(response.url()) || outage) return;
    if (response.status() === 413) report.splits++;
    else batches.push(response.json().catch(() => null));
  });

  async function snapshot() {
    await ready();
    const more = list.locator(".list-more");
    while (await more.count()) {
      const previous = await list.locator(".home").count();
      await more.click();
      assert.ok(await list.locator(".home").count() > previous);
    }
    const {rows, pins, total, overflow} = await list.evaluate(section => {
      function read(node) {
        const badge = node.querySelector("[data-jeonse-grade]")?.dataset;
        return {id: node.dataset.complexId, grade: badge?.jeonseGrade, area: badge?.jeonseArea,
          warning: node.querySelector(".jeonse-caution")?.textContent};
      }
      const root = document.documentElement;
      return {
        rows: [...section.querySelectorAll(".home")].map(read),
        pins: [...document.querySelectorAll(".coordinate-map .price-pin, .coordinate-map .cluster-pin")]
          .map(node => node.dataset.memberIds ? {ids: JSON.parse(node.dataset.memberIds),
            count: parseInt(node.textContent, 10), badge: !!node.querySelector("[data-jeonse-grade]")} : read(node)),
        total: Number(section.querySelector("h2").textContent.replace(/\D/g, "")),
        overflow: Math.max(...[root, section, section.querySelector(".list-controls")].map(n => n.scrollWidth - n.clientWidth))
      };
    });
    report.maxOverflow = Math.max(report.maxOverflow, overflow);
    assert.equal(overflow, 0, "지도 가로 넘침");
    assert.equal(rows.length, total);
    const byId = new Map(rows.map(row => [row.id, row]));
    assert.equal(byId.size, total);
    const ids = [];
    for (const pin of pins) {
      if (pin.ids) {
        assert.equal(pin.ids.length, pin.count);
        assert.ok(!pin.badge);
        ids.push(...pin.ids);
      } else {
        const row = byId.get(pin.id);
        assert.ok(pin.id && row);
        assert.equal(pin.grade, row.grade);
        assert.equal(pin.area, row.area);
        ids.push(pin.id);
      }
    }
    assert.deepEqual(ids.sort(), [...byId.keys()].sort());
    return rows;
  }

  await page.goto(base.origin + "/?map=1");
  await page.locator(".coordinate-map").waitFor();
  await list.locator(".home").first().waitFor();
  await ready();
  assert.ok(!await toggle.isChecked() && !await sale.isChecked());
  assert.equal(await grades.count(), 0);
  await capture("off");
  const ids = rows => rows.map(row => row.id);
  const sortBy = async (sort, period) => {
    await selects.first().selectOption(sort);
    if (period) await selects.nth(1).selectOption(period);
  };
  for (const saleOn of [false, true]) {
    const before = report.requests;
    await sale.setChecked(saleOn);
    const orders = [];
    for (const sort of ["count", "recent", "return"]) {
      await sortBy(sort);
      const periods = await selects.nth(1).locator("option").evaluateAll(nodes => nodes.map(n => n.value));
      for (const period of periods.length ? periods : [null]) {
        await sortBy(sort, period);
        const rows = await snapshot();
        assert.ok(rows.length && rows.every(row => !row.grade && !row.area));
        orders.push({sort, period, original: ids(rows)});
      }
    }
    assert.equal(report.requests, before);
    const candidates = new Set(orders[0].original);
    const pair = (id, group) => JSON.stringify([id, group]);
    const scope = new Set((await Promise.all(catalogs)).flat()
      .filter(row => candidates.has(row.complex_id) && (!saleOn || row.predictable))
      .map(row => pair(row.complex_id, row.area_group)));
    assert.ok(scope.size >= candidates.size);
    const path = scope.size > 256 ? summaryEndpoint : endpoint;
    batches.length = 0;
    const started = performance.now();
    await toggle.check();
    await ready();
    const requests = report.requests - before;
    assert.ok(requests > 0);
    assert.ok(calls.slice(before).every(c => c.method === "POST" && c.path === path));
    if (path === summaryEndpoint) {
      assert.equal(requests, 1);
      assert.deepEqual(calls.at(-1).body, {});
    }
    const run = {saleOn, path, pairs: scope.size, requests, elapsedMs: Math.round(performance.now() - started),
      orders: orders.length, candidates: orders[0].original.length, masks: {}};
    report.runs.push(run);
    const results = new Map([...candidates].map(id => [id, []]));
    const seen = new Set();
    for (const batch of await Promise.all(batches)) {
      for (const {complex_id, area_group, areas} of batch.items) {
        const key = pair(complex_id, area_group);
        if (path === summaryEndpoint && !scope.has(key)) continue;
        assert.ok(scope.has(key) && !seen.has(key));
        seen.add(key);
        results.get(complex_id).push(...areas);
      }
    }
    if (path === endpoint) assert.deepEqual(seen, scope);
    assert.ok(seen.size);
    async function compare(original, allowed) {
      const rows = await snapshot();
      assert.deepEqual(ids(rows), original.filter(id => results.get(id).some(a => allowed.includes(a.grade))));
      for (const row of rows) {
        const match = results.get(row.id).find(a => a.exclusive_m2 === row.area && a.grade === row.grade);
        assert.ok(match && allowed.includes(row.grade));
        assert.equal(row.warning, match.zero_active_message);
      }
      return rows.length;
    }
    for (const {sort, period, original} of orders) {
      await sortBy(sort, period);
      await compare(original, JEONSE_GRADES);
    }
    const last = orders.at(-1);
    for (const mask of [7, 6, 4, 5, 1, 3, 2, 0]) {
      const allowed = JEONSE_GRADES.filter((_, i) => mask & (1 << i));
      for (const grade of JEONSE_GRADES) {
        const box = grades.getByRole("checkbox", {name: new RegExp(grade)});
        if (mask === 7) assert.ok(await box.isChecked());
        else await box.setChecked(allowed.includes(grade));
      }
      run.masks[mask] = await compare(last.original, allowed);
      if (mask === 7) {
        await toggle.scrollIntoViewIfNeeded();
        await capture(saleOn ? "both" : "jeonse");
      }
    }
    await grades.getByText(/등급을 하나 이상/).waitFor();
    await grades.getByRole("button", {name: /전체 선택/}).click();
    await ready();
    assert.equal(report.requests, before + requests);
    await toggle.uncheck();
    assert.deepEqual(ids(await snapshot()), last.original);
    assert.equal(await page.locator("[data-jeonse-grade]").count(), 0);
    assert.equal(await sale.isChecked(), saleOn);
    assert.equal(report.requests, before + requests);

    outage = true;
    await toggle.check();
    await list.getByRole("alert").filter({hasText: /전세/}).waitFor();
    assert.equal(calls.at(-1).path, path);
    assert.equal((await snapshot()).length, 0);
    await capture(saleOn ? "503-sale" : "503");
    outage = false;
    await list.getByRole("alert").getByRole("button", {name: /재시도|다시/}).click();
    assert.equal(await compare(last.original, JEONSE_GRADES), run.masks[7]);
    await toggle.uncheck();
    await ready();
  }

  await sale.uncheck();
  await toggle.check();
  const rows = await snapshot();
  assert.ok(rows.length);
  report.zoom = [];
  for (const name of ["지도 확대", "지도 축소"]) {
    const previous = report.requests;
    const start = performance.now();
    await page.getByRole("button", {name, exact: true}).click();
    await list.locator("xpath=self::*[@aria-busy='true']").waitFor();
    await ready();
    const elapsedMs = Math.round(performance.now() - start);
    const moved = await snapshot();
    assert.ok(report.requests > previous && moved.every(row => row.grade && row.area));
    if (name === "지도 확대") assert.ok(moved.length < rows.length);
    else assert.deepEqual(ids(moved), ids(rows));
    report.zoom.push({name, requests: report.requests - previous, elapsedMs, count: moved.length});
  }
  const index = Math.max(0, rows.findIndex(row => row.warning));
  const expected = rows[index];
  await list.locator(".home").nth(index).click();
  const outlook = page.getByTestId("outlook");
  await outlook.locator("[data-grade][data-testid=grade]").waitFor();
  assert.equal(await outlook.locator("select").inputValue(), expected.area);
  assert.equal(await outlook.getByTestId("grade").getAttribute("data-grade"), expected.grade);
  assert.equal(await outlook.getByTestId("warning").count(), expected.warning ? 1 : 0);
  await outlook.scrollIntoViewIfNeeded();
  const tabs = page.getByRole("tablist", {name: "상세 구분"}).getByRole("tab");
  assert.deepEqual(await tabs.allTextContents(), ["가격·예측", "실거래", "전월세", "입지·학군"]);
  assert.equal(await tabs.nth(2).getAttribute("aria-selected"), "true");
  // The sticky header extends into the pane's padding. Measure the actual scroll container.
  const detailPane = ".panel-view:has(.complex-detail)";
  await overflowCheck(detailPane);
  await capture("detail");
  await tabs.nth(3).click();
  await page.locator(".holding-conditions").waitFor();
  await overflowCheck(detailPane);
  await capture("long");
  await page.goBack();
  await toggle.waitFor();
  assert.ok(await toggle.isChecked());
  await toggle.uncheck();
  await ready();
  // The rental warning may belong to a group without a sale forecast.
  await sale.check();
  await ready();
  const prediction = page.waitForResponse(r => new URL(r.url()).pathname === "/api/predict");
  await list.locator(".home").first().click();
  const forecast = await (await prediction).json();
  const range = forecast.range_24;
  assert.equal(range.months, 24);
  assert.equal(range.as_of, forecast.as_of);
  assert.ok(range.low_price_manwon > 0 && range.low_price_manwon < range.high_price_manwon);
  await tabs.first().click();
  const month = page.getByRole("button", {name: "24개월", exact: true});
  await month.click();
  assert.equal(await month.getAttribute("aria-pressed"), "true");
  const card = page.locator(".forecast-summary").filter({hasText: "24개월 후 매매가 범위"});
  const price = value => (value / 10000).toFixed(1) + "억";
  assert.equal(await card.locator("strong").innerText(),
    price(range.low_price_manwon) + " ~ " + price(range.high_price_manwon));
  await card.getByText("과거 검증 포함률 약 " + Math.round(range.coverage_pct) + "%").waitFor();
  await page.getByRole("img", {name: /24개월 후 매매가 범위/}).waitFor();
  await overflowCheck(detailPane);
  await card.scrollIntoViewIfNeeded();
  await capture("range24");
  report.detail = {tabs: 3, rangeMonths: range.months};

  const config = page.waitForResponse(base.origin + "/api/personal/config");
  await page.goto(base.origin + "/?personal=1");
  assert.equal((await (await config).json()).enabled, false);
  const field = name => page.locator('.jp-personal [name="' + name + '"]');
  await field("district").selectOption("송파구");
  await field("budget").fill("50000");
  async function submit(path) {
    const response = page.waitForResponse(base.origin + "/api/personal/" + path);
    await page.getByTestId("personal-submit").click();
    const data = await (await response).json();
    await page.getByTestId("personal-results").waitFor();
    assert.equal(await page.getByTestId("personal-card").count(), data.items.length + Number(path === "renewal"));
    assert.equal(await page.locator('[data-testid^="activity-"]').count(), 0);
    await overflowCheck(".jp-personal");
    await capture(path);
    return data;
  }
  const search = await submit("search");
  assert.ok(search.items.length);
  const first = search.items[0];
  await page.getByTestId("mode-b").click();
  await field("complex_id").selectOption(first.complex_id);
  await field("area").selectOption(first.area);
  await field("deposit").fill("50000");
  const renewal = await submit("renewal");
  assert.equal(renewal.scenario, 52500);
  assert.equal(renewal.current.complex_id, first.complex_id);
  await page.getByTestId("renewal-comparison").waitFor();
  assert.equal(report.personalActivity, 0);
  report.personalOff = {search: search.items.length, renewal: renewal.items.length};
  assert.equal(report.pageErrors + report.consoleErrors, 0);
}

try {
  for (const width of values.widths.split(",").map(Number)) {
    const report = {width, runs: [], requests: 0, splits: 0, maxOverflow: 0, personalActivity: 0,
      pageErrors: 0, consoleErrors: 0, passed: false};
    summary.push(report);
    const page = await browser.newPage({viewport: {width, height: 844}, serviceWorkers: "block"});
    try {
      await verify(page, report);
      report.passed = true;
    } catch (error) {
      await page.screenshot({path: join(output, width + "-failed.png")}).catch(() => {});
      console.error(width, error.name, error.stack?.split("\n").filter(line => line.includes("jeonseMap.e2e.mjs")));
      process.exitCode = 1;
    } finally {
      await page.close();
      await writeFile(join(output, "summary.json"), JSON.stringify(summary, null, 2));
      console.log(JSON.stringify(report));
    }
  }
} finally {
  await browser.close();
}
