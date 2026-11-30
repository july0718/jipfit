// Local check server (not deployed): the built app from disk plus a pass-through to the running API.
// MOCK=long rewrites forecasts into a seven-horizon model with 80% ranges and a medium confidence tier.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { dirname, extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const port = Number(process.env.PORT || 5174);
const origin = process.env.API_ORIGIN || "http://127.0.0.1:8000";
const mock = process.env.MOCK === "long";
const files = {"/": "index.html", "/style.css": "style.css", "/config.js": "config.js", "/app.js": "dist/app.js"};
const types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json"};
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
      horizon_group: f.months <= 12 ? "short" : f.months <= 36 ? "mid" : "long",
      cagr_percent: f.months >= 12 ? f.cagr_percent : null,
      low_return_percent: low, high_return_percent: high,
      low_price_manwon: price(low), high_price_manwon: price(high)};
  })};
}

const mockRows = rows => rows.map(row => row.returns?.["12"] == null ? row : {...row,
  returns: {...row.returns, ...Object.fromEntries(LONG.map(m => [String(m), grow(row.returns["12"], m)]))}});

async function proxy(request, response, url) {
  const headers = {};
  for (const name of ["accept", "content-type", "cookie", "x-jipfit-action"]) {
    if (request.headers[name]) headers[name] = request.headers[name];
  }
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const answer = await fetch(new URL(url.pathname + url.search, origin), {
    method: request.method, headers, redirect: "manual",
    body: chunks.length ? Buffer.concat(chunks) : undefined
  });
  let body = Buffer.from(await answer.arrayBuffer());
  const rewrite = mock && answer.ok &&
    {"/api/predict": mockForecast, "/api/complexes": mockRows}[url.pathname];
  if (rewrite) body = Buffer.from(JSON.stringify(rewrite(JSON.parse(body))));
  const out = {"Content-Type": answer.headers.get("content-type") || "application/json", "Cache-Control": "no-store"};
  const cookies = answer.headers.getSetCookie();
  if (cookies.length) out["Set-Cookie"] = cookies;
  response.writeHead(answer.status, out);
  response.end(body);
}

function localPath(pathname) {
  if (files[pathname]) return join(root, files[pathname]);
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
    const body = path && await readFile(path).catch(() => null);
    if (!body) {
      response.writeHead(404, {"Content-Type": "text/plain; charset=utf-8"});
      return response.end("Not found");
    }
    response.writeHead(200, {"Content-Type": (types[extname(path)] || "application/octet-stream") + "; charset=utf-8",
      "Cache-Control": "no-store"});
    response.end(body);
  } catch (error) {
    console.error(error.message);
    response.writeHead(502, {"Content-Type": "application/json; charset=utf-8"});
    response.end(JSON.stringify({detail: "확인 서버가 API에 연결하지 못했습니다."}));
  }
}).listen(port, "0.0.0.0", () => console.log("http://localhost:" + port + " -> " + origin + (mock ? " (MOCK=long)" : "")));
