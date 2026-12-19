// Local check server (not deployed): the built app from disk plus a pass-through to the running API.
// MOCK=long rewrites forecasts into a seven-horizon model with 80% ranges and a medium confidence tier.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { dirname, extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import { groupOf } from "./display.mjs";
import { previewAccount } from "./preview-accounts.mjs";

const root = dirname(fileURLToPath(import.meta.url));
const port = Number(process.env.PORT || 5174);
const origin = process.env.API_ORIGIN || "http://127.0.0.1:8000";
const mock = process.env.MOCK === "long";
const localPreview = process.env.LOCAL_PREVIEW === "1";
const previewNames = new Map();
const files = {"/": "dist/index.html", "/index.html": "dist/index.html", "/config.js": "dist/config.js", "/jipfit-mark.png": "dist/jipfit-mark.png"};
const types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json", ".png": "image/png"};
const LONG = [24, 36, 48, 60];

const grow = (yearly, months) => ((1 + yearly / 100) ** (months / 12) - 1) * 100;

function mockForecast(body) {
  const year = body.forecasts?.find(f => f.months === 12);
  if (!year) return body;
  const base = body.reference_price_manwon;
  const price = percent => base * (1 + percent / 100);
  const short = body.forecasts.filter(f => f.months <= 12);
  const long = LONG.map(months => {
    const percent = grow(year.return_percent, months);
    return {months, price_manwon: price(percent), return_percent: percent, cagr_percent: year.return_percent};
  });
  return {...body, confidence_tier: "medium", forecasts: [...short, ...long].map(f => {
    const spread = 6 * Math.sqrt(f.months / 12);
    const low = f.return_percent - spread, high = f.return_percent + spread;
    return {...f,
      horizon_group: groupOf({months: f.months}),
      cagr_percent: f.months >= 12 ? f.cagr_percent : null,
      low_return_percent: low, high_return_percent: high,
      low_price_manwon: price(low), high_price_manwon: price(high)};
  })};
}

const mockRows = rows => rows.map(row => row.returns?.["12"] == null ? row : {...row,
  returns: {...row.returns, ...Object.fromEntries(LONG.map(m => [String(m), grow(row.returns["12"], m)]))}});

async function proxy(request, response, url) {
  if (localPreview && url.pathname.startsWith("/api/account"))
    return previewAccount(request, response, url.pathname, previewNames);
  if (localPreview && request.method !== "GET") {
    response.writeHead(405, {"Content-Type": "application/json"});
    return response.end(JSON.stringify({detail: "화면 확인 모드에서는 운영 데이터를 변경하지 않습니다."}));
  }
  const headers = {};
  for (const name of ["accept", "content-type", "cookie", "x-jipfit-action"]) {
    if (request.headers[name] && !(localPreview && name === "cookie")) headers[name] = request.headers[name];
  }
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const answer = await fetch(new URL(url.pathname + url.search, origin), {
    method: request.method, headers, redirect: "manual",
    body: chunks.length ? Buffer.concat(chunks) : undefined
  });
  let body = Buffer.from(await answer.arrayBuffer());
  if (localPreview && answer.ok && url.pathname === "/api/complexes") {
    try {for (const row of JSON.parse(body)) previewNames.set(row.complex_id, {name: row.name, address: row.address});} catch { /* Preserve the API response. */ }
  }
  const rewrite = mock && answer.ok &&
    {"/api/predict": mockForecast, "/api/complexes": mockRows}[url.pathname];
  if (rewrite) body = Buffer.from(JSON.stringify(rewrite(JSON.parse(body))));
  const out = {"Content-Type": answer.headers.get("content-type") || "application/json", "Cache-Control": "no-store"};
  const edition = answer.headers.get("x-jipfit-edition"); // the jeonse map checks it on every answer
  if (edition) out["X-Jipfit-Edition"] = edition;
  const cookies = answer.headers.getSetCookie();
  if (cookies.length) out["Set-Cookie"] = cookies;
  response.writeHead(answer.status, out);
  response.end(body);
}

function localPath(pathname) {
  if (files[pathname]) return join(root, files[pathname]);
  if (/^\/(?:app\.[a-f0-9]{16}\.js|style\.[a-f0-9]{16}\.css)$/.test(pathname)) return join(root, "dist", pathname);
  if (!pathname.startsWith("/metadata/")) return null;
  const base = join(root, "public", "metadata");
  const path = normalize(join(base, decodeURIComponent(pathname.slice("/metadata/".length))));
  return path.startsWith(base + sep) ? path : null;
}

createServer(async (request, response) => {
  try {
    const url = new URL(request.url, "http://localhost");
    if (url.pathname.startsWith("/api/")) return await proxy(request, response, url);
    const path = localPath(url.pathname);
    // Files are read on every request, so a new build shows up on reload.
    let body = path && await readFile(path).catch(() => null);
    if (!body) {
      response.writeHead(404, {"Content-Type": "text/plain; charset=utf-8"});
      return response.end("Not found");
    }
    if (localPreview && url.pathname === "/config.js") body = Buffer.concat([body,
      Buffer.from('\nwindow.JIPFIT_LOCAL_PREVIEW=true;document.documentElement.classList.add("local-preview");\n')]);
    response.writeHead(200, {"Content-Type": (types[extname(path)] || "application/octet-stream") + "; charset=utf-8",
      "Cache-Control": "no-store"});
    response.end(body);
  } catch (error) {
    console.error(error.message);
    response.writeHead(502, {"Content-Type": "application/json; charset=utf-8"});
    response.end(JSON.stringify({detail: "확인 서버가 API에 연결하지 못했습니다."}));
  }
}).listen(port, process.env.HOST || "127.0.0.1", () => {
  const url = "http://localhost:" + port;
  console.log(url + " -> " + origin + (localPreview ? " (local test accounts)" : mock ? " (MOCK=long)" : ""));
  if (localPreview) console.log("테스트 로그인: preview_user / preview-only-2026. 운영 계정은 사용하지 마세요.");
  if (process.env.OPEN_PREVIEW === "1") spawn("/usr/bin/open", [url], {stdio: "ignore"}).on("error", console.error);
}).on("error", error => {console.error("미리보기 실행 실패:", error.message); process.exitCode = 1;});
