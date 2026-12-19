import assert from "node:assert/strict";
import { test } from "node:test";
import { createRequire } from "node:module";
import { readFileSync, readdirSync } from "node:fs";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/HoverHint.jsx"],
  bundle: true, write: false, platform: "node", external: ["react"]});
const loaded = {exports: {}};
new Function("module", "require", outputFiles[0].text)(loaded, createRequire(import.meta.url));
const {hint, readHint, HintBody} = loaded.exports;

test("a hint travels on one attribute and comes back unchanged", () => {
  assert.deepEqual(hint(undefined), {});
  assert.deepEqual(hint("설명"), {"data-hint": "설명"});
  assert.deepEqual(hint("긴 이름", {cut: true}), {"data-hint": "긴 이름", "data-hint-cut": ""});
  const card = {title: "2027-06", value: "17억", rows: [["기준가 대비", "+9.86%", "up"]]};
  assert.deepEqual(readHint(hint(card)["data-hint"]), card);
  assert.equal(readHint("{깨진 글"), "{깨진 글");
});

test("the card writes the title, the value, the rows and the caution", () => {
  const html = renderToStaticMarkup(React.createElement(HintBody, {content: {title: "2027-06", value: "17억",
    rows: [["기준가 대비", "+9.86%", "up"]], note: "주의"}}));
  assert.match(html, /2027-06.*17억.*기준가 대비.*class="tone-up">\+9\.86%.*주의/);
});

test("no screen uses the browser's own tooltip", () => {
  for (const file of readdirSync(import.meta.dirname).filter(name => name.endsWith(".jsx"))) {
    const source = readFileSync(import.meta.dirname + "/" + file, "utf8");
    assert.doesNotMatch(source, /<title>|<[a-z]+\b[^<>]*\stitle=/, file);
  }
});
