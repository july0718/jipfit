import test from "node:test";
import assert from "node:assert/strict";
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
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const noop = () => {};

test("detail tabs are the five fixed sections", () => {
  const {DetailTabs, DETAIL_TABS} = load("LongTerm.jsx");
  assert.deepEqual(DETAIL_TABS, ["가격·예측", "기본정보", "실거래", "전월세", "입지·학군"]);
  const html = render(DetailTabs, {tab: 3, onChange: noop, id: "x"});
  assert.equal((html.match(/role="tab"/g) || []).length, 5);
  assert.match(html, /aria-selected="true"[^>]*>전월세/);
});
