// /api/health is left out on purpose: only the Docker healthchecks on the operating PC use it.
const methods = {
  "/api/rentals": "GET",
  "/api/rentals/activity": "GET", "/api/rentals/activity/batch": "GET",
  "/api/rentals/activity/map": "POST", "/api/rentals/activity/map/summary": "POST",
  "/api/personal/config": "GET", "/api/personal/districts": "GET", "/api/personal/homes": "GET",
  "/api/personal/search": "POST", "/api/personal/renewal": "POST", "/api/personal/activity": "POST",
  "/api/facilities": "GET", "/api/complex": "GET", "/api/trades": "GET", "/api/complexes": "GET", "/api/districts": "GET", "/api/predict": "GET", "/api/performance": "GET", "/api/account": "GET",
  "/api/account/register": "POST", "/api/account/login": "POST",
  "/api/account/check-username": "POST", "/api/account/send-register-code": "POST",
  "/api/account/find-username": "POST", "/api/account/send-reset-code": "POST",
  "/api/account/reset-password": "POST", "/api/account/change-password": "POST",
  "/api/account/comparison": "POST", "/api/account/note": "POST", "/api/account/seen": "POST",
  "/api/account/logout": "POST", "/api/account/favorite": "POST",
  "/api/account/preferences": "POST", "/api/account/comparison-list": "POST",
  "/api/account/comparison-list/delete": "POST"
};

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const error = (detail, status) => Response.json({detail}, {status, headers: {"Cache-Control": "no-store"}});
    if (/^\/internal(?:\/|$)/i.test(url.pathname)) return error("지원하지 않는 요청입니다.", 404);
    if (!url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    if (!methods[url.pathname]) return error("지원하지 않는 요청입니다.", 404);
    if (request.method !== methods[url.pathname]) return error("지원하지 않는 메서드입니다.", 405);
    const headers = new Headers({Accept:"application/json"});
    const account = url.pathname.startsWith("/api/account");
    if (account) {
      const session = (request.headers.get("Cookie") || "").split(";").map(c => c.trim())
        .find(c => /^jipfit_session=[A-Za-z0-9_-]+$/.test(c));
      if (session) headers.set("Cookie", session);
    }
    const post = request.method === "POST";
    if (post) {
      if (request.headers.get("X-Jipfit-Action") !== "1" ||
          (request.headers.has("Origin") && request.headers.get("Origin") !== url.origin)) return error("다시 시도해 주세요.", 403);
      headers.set("Content-Type","application/json");
      headers.set("X-Jipfit-Action","1");
    }
    let origin;
    try {
      origin = new URL(env.API_ORIGIN);
      if (origin.protocol !== "https:" || origin.host === url.host) throw new Error();
    } catch {
      return error("공개 사이트의 API_ORIGIN 설정을 확인해 주세요.", 503);
    }
    try {
      const response = await fetch(new URL(url.pathname + url.search, origin.origin), {
        headers, method: request.method, body: post ? request.body : undefined, redirect: "manual", cache: "no-store"
      });
      if (!response.headers.get("content-type")?.includes("application/json"))
        return error(`예측 서버 대신 다른 응답을 받았습니다 (HTTP ${response.status}). 터널 연결을 확인해 주세요.`, 502);
      const out = new Headers({"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store"});
      if (url.pathname === "/api/rentals/activity/map" || url.pathname === "/api/rentals/activity/map/summary") {
        const edition = response.headers.get("X-Jipfit-Edition");
        if (edition) out.set("X-Jipfit-Edition", edition);
      }
      const cookie = response.headers.get("Set-Cookie");
      if (account && cookie?.startsWith("jipfit_session=")) out.set("Set-Cookie",cookie);
      return new Response(response.body,{status:response.status,headers:out});
    } catch {
      return error("집핏 서버 연결을 확인해 주세요.", 503);
    }
  }
};
