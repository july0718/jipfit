// Local-only account simulation. Imported by dev-server, never by the deployed app.
// All data lives in memory; these requests never reach the production account API.
const profiles = new Map();
let current = null;
let nextId = 1;
const create = (username, email = "preview@example.test") => ({username, email, favorites: [],
  preferences: {}, comparison_lists: [], comparisons: [], notes: []});
profiles.set("preview_user", {password: "preview-only-2026", profile: create("preview_user")});
const guest = () => ({username: null, email: null, favorites: []});

export async function previewAccount(request, response, pathname, names) {
  const send = (data, status = 200) => {
    response.writeHead(status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
    response.end(JSON.stringify(data));
  };
  if (request.method === "GET") return send(current || guest());
  if (request.headers["x-jipfit-action"] !== "1") return send({detail: "집핏 화면에서 다시 시도해 주세요."}, 403);
  const chunks = []; let length = 0;
  for await (const chunk of request) {
    length += chunk.length;
    if (length > 65536) return send({detail: "요청이 너무 큽니다."}, 413);
    chunks.push(chunk);
  }
  let body;
  try { body = JSON.parse(Buffer.concat(chunks).toString() || "{}"); }
  catch { return send({detail: "입력 형식을 확인해 주세요."}, 400); }
  const action = pathname.slice("/api/account".length);
  if (action === "/check-username") return send({available: !profiles.has(body.username), message: "시안용 아이디입니다."});
  if (action === "/send-register-code") return send({sent: true, expires_in: 600,
    message: "로컬 테스트 인증번호는 123456입니다. 실제 이메일은 발송하지 않았어요."});
  if (action === "/register") {
    if (body.code !== "123456") return send({detail: "로컬 테스트 인증번호 123456을 입력해 주세요."}, 400);
    if (profiles.has(body.username)) return send({detail: "다른 테스트 아이디를 선택해 주세요."}, 409);
    current = create(body.username, body.email);
    profiles.set(body.username, {password: body.password, profile: current});
    return send(current, 201);
  }
  if (action === "/login") {
    const user = profiles.get(body.username);
    if (!user || user.password !== body.password) return send({detail: "테스트 계정은 preview_user / preview-only-2026입니다."}, 401);
    current = user.profile; return send(current);
  }
  if (action === "/logout") {current = null; return send(guest());}
  if (!current) return send({detail: "테스트 계정으로 로그인해 주세요."}, 401);
  if (action === "/preferences") current.preferences = {...body};
  else if (action === "/favorite") {
    current.favorites = current.favorites.filter(f => f.complex_id !== body.complex_id || f.area_group !== body.area_group);
    if (body.save) current.favorites.push({...body, ...(names.get(body.complex_id) || {name: body.complex_id, address: ""}), new_trades: 0, new_month: null, latest_trade_id: 0});
  } else if (action === "/comparison-list") {
    if (!Array.isArray(body.items) || body.items.length < 2 || body.items.length > 4) return send({detail: "2~4개 후보를 선택해 주세요."}, 422);
    current.comparison_lists.unshift({id: nextId++, name: body.name, months: body.months, items: body.items});
  } else if (action === "/comparison-list/delete") current.comparison_lists = current.comparison_lists.filter(c => c.id !== body.id);
  else if (action === "/note") {
    current.notes = current.notes.filter(n => n.complex_id !== body.complex_id);
    if (body.note?.trim()) current.notes.push({complex_id: body.complex_id, note: body.note});
  } else if (action === "/seen") { /* Local preview has no trade notifications. */ }
  else return send({detail: "이 계정 기능은 로컬 화면 확인 모드에서 지원하지 않습니다."}, 501);
  return send(current);
}
