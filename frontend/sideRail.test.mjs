import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const {default: SideRail, RAIL_ITEMS, railCurrent} = load("SideRail.jsx");
const noop = () => {};
const rail = props => renderToStaticMarkup(React.createElement(SideRail,
  {expanded: false, overlay: false, current: "home", onSelect: noop, onClose: noop, ...props}));
const read = name => readFileSync(import.meta.dirname + "/" + name, "utf8");

test("the rail has the four entries in order with icons and labels", () => {
  assert.deepEqual(RAIL_ITEMS.map(item => item.label), ["홈", "조건으로 찾기", "맞춤 전세", "예측 성능"]);
  const html = rail();
  const labels = [...html.matchAll(/class="rail-label">([^<]+)</g)].map(match => match[1]);
  assert.deepEqual(labels, ["홈", "조건으로 찾기", "맞춤 전세", "예측 성능"]);
  assert.equal((html.match(/<svg /g) || []).length, 4);
  assert.match(html, /<nav [^>]*aria-label="주 메뉴"/);
});

test("exactly the entry for the current screen is marked aria-current", () => {
  for (const key of RAIL_ITEMS.map(item => item.key)) {
    const html = rail({current: key});
    assert.equal((html.match(/aria-current="page"/g) || []).length, 1);
    assert.match(html, new RegExp(`data-key="${key}"[^>]*aria-current="page"`));
  }
});

test("railCurrent follows the screen: detail keeps 홈, the performance window wins", () => {
  assert.equal(railCurrent({mode: "sale", performanceOpen: false, view: "list"}), "home");
  assert.equal(railCurrent({mode: "sale", performanceOpen: false, view: "detail"}), "home");
  assert.equal(railCurrent({mode: "sale", performanceOpen: false, view: "filter"}), "filters");
  assert.equal(railCurrent({mode: "renewal", performanceOpen: false, view: "list"}), "renewal");
  assert.equal(railCurrent({mode: "renewal", performanceOpen: true, view: "list"}), "performance");
  assert.equal(railCurrent({mode: "sale", performanceOpen: true, view: "detail"}), "performance");
});

test("an unfolded menu over the panel gets a backdrop and the folded one does not", () => {
  assert.match(rail({expanded: true, overlay: true}), /rail-backdrop/);
  assert.doesNotMatch(rail({expanded: true, overlay: false}), /rail-backdrop/);
  assert.match(rail({expanded: true}), /class="side-rail expanded"/);
});

test("the top bar menu button folds the rail and the panel has its own × button", () => {
  const app = read("app.jsx");
  assert.match(app, /aria-label=\{railOpen \? "메뉴 접기" : "메뉴 펼치기"\}/);
  assert.match(app, /aria-expanded=\{railOpen\} aria-controls="side-rail"/);
  assert.match(app, /className="panel-close" aria-label="패널 닫기"/);
  assert.doesNotMatch(app, /panel-collapse|목록 패널 접기/);
  assert.match(read("Dockerfile"), /SideRail\.jsx/);
});

test("the mobile drawer leaves the header toggle in place to close it", () => {
  assert.match(read("app.jsx"), /narrow && railOpen \? "×" : "☰"/);
  const mobile = read("style.css").split("@media (max-width:959px)").find(block => block.includes(".rail-backdrop { display:block"));
  assert.match(mobile, /\.side-rail \{ position:absolute;/);
  assert.match(mobile, /\.rail-backdrop \{ display:block; position:absolute;/);
});

test("login and signed-in account buttons both reflect the panel state", () => {
  const {AccountActions} = load("Experience.jsx");
  for (const username of ["", "tester"]) {
    for (const active of [false, true]) {
      const html = renderToStaticMarkup(React.createElement(AccountActions, {
        account: {profile: {username}, busy: false}, active, onAccount: noop, onLogout: noop
      }));
      assert.match(html, new RegExp('aria-pressed="' + active + '"[^>]*>' + (username ? "내 집핏" : "로그인")));
    }
  }
});

test("the renewal form stays mounted but steps aside for the account panel", () => {
  const app = read("app.jsx");
  assert.match(app, /const accountOpen = panel\.view === "account" && panel\.open/);
  assert.match(app, /const renewalVisible = mode === "renewal" && !accountOpen/);
  assert.match(app, /mode === "renewal" && <div className="mode-overlay" hidden=\{!renewalVisible\}><Personal embedded/);
});
