import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const script = fileURLToPath(new URL("./build.mjs", import.meta.url));
const template = '<link rel="stylesheet" href="/style.css"><script src="/config.js"></script><script defer src="/app.js"></script>';

test("build hashes output bytes and replaces only changed assets", (t) => {
  const cwd = mkdtempSync(join(tmpdir(), "jipfit-build-"));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const write = (name, data) => writeFileSync(join(cwd, name), data);
  const read = (name) => readFileSync(join(cwd, name));
  const dist = join(cwd, "dist");
  mkdirSync(join(dist, "metadata"), { recursive: true });
  write("dist/metadata/keep.json", "{}");
  write("dist/_worker.js", "worker");
  write("dist/app.js", "legacy");
  write("dist/style.css", "legacy");
  write("index.html", template);
  write("app.jsx", "console.log(1);");
  write("style.css", "body { color: red; }\r\n");
  write("config.js", "window.config = {};");
  write("jipfit-mark.png", Buffer.from([137, 80, 78, 71]));

  function build() {
    execFileSync(process.execPath, [script], { cwd });
    const html = read("dist/index.html").toString();
    const [, app] = html.match(/src="\/(app\.[a-f0-9]{16}\.js)"/);
    const [, style] = html.match(/href="\/(style\.[a-f0-9]{16}\.css)"/);
    assert.equal(html, template.replace("/app.js", "/" + app).replace("/style.css", "/" + style));
    assert.equal(read("index.html").toString(), template);
    for (const name of [app, style]) {
      const hash = createHash("sha256").update(read("dist/" + name)).digest("hex").slice(0, 16);
      assert.equal(name.split(".")[1], hash);
    }
    assert.deepEqual(read("dist/" + style), read("style.css"));
    for (const name of ["config.js", "jipfit-mark.png"]) {
      assert.deepEqual(read("dist/" + name), read(name));
    }
    assert.deepEqual(new Set(readdirSync(dist)), new Set([
      app, style, "index.html", "config.js", "jipfit-mark.png", "_worker.js", "metadata",
    ]));
    assert.equal(read("dist/_worker.js").toString(), "worker");
    assert.equal(read("dist/metadata/keep.json").toString(), "{}");
    return { app, style };
  }

  const first = build();
  assert.deepEqual(build(), first);
  write("style.css", "body { color: blue; }");
  const cssChange = build();
  assert.equal(cssChange.app, first.app);
  assert.notEqual(cssChange.style, first.style);
  write("app.jsx", "console.log(2);");
  const jsChange = build();
  assert.notEqual(jsChange.app, cssChange.app);
  assert.equal(jsChange.style, cssChange.style);
});
