import { createHash } from "node:crypto";
import { copyFile, mkdir, readFile, readdir, unlink, writeFile } from "node:fs/promises";
import { build } from "esbuild";

const hash = bytes => createHash("sha256").update(bytes).digest("hex").slice(0, 16);
const template = await readFile("index.html", "utf8");
for (const reference of ['href="/style.css"', 'src="/app.js"']) {
  if (!template.includes(reference)) throw new Error(`Missing ${reference} in index.html`);
}

const bundle = await build({entryPoints: ["app.jsx"], bundle: true, minify: true, write: false});
const js = bundle.outputFiles[0].contents;
const css = await readFile("style.css");
const appName = `app.${hash(js)}.js`;
const styleName = `style.${hash(css)}.css`;
const html = template
  .replaceAll('href="/style.css"', `href="/${styleName}"`)
  .replaceAll('src="/app.js"', `src="/${appName}"`);

await mkdir("dist", {recursive: true});
await writeFile(`dist/${appName}`, js);
await writeFile(`dist/${styleName}`, css);
await copyFile("config.js", "dist/config.js");
await copyFile("jipfit-mark.png", "dist/jipfit-mark.png");
await writeFile("dist/index.html", html);

// Remove only superseded bundles after switching the HTML to the new pair.
for (const entry of await readdir("dist", {withFileTypes: true})) {
  if (!entry.isFile() || entry.name === appName || entry.name === styleName) continue;
  if (/^(?:app(?:\.[a-f0-9]{16})?\.js|style(?:\.[a-f0-9]{16})?\.css)$/.test(entry.name)) {
    await unlink(`dist/${entry.name}`);
  }
}
