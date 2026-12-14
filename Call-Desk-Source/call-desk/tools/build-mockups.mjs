// Bundle the production-free demo inline so each mockup works on its own offline.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { runInNewContext } from "node:vm";

const root = fileURLToPath(new URL("../", import.meta.url));
const read = path => readFileSync(join(root, path), "utf8");
const brand = runInNewContext(read("src/config.js") + "\nconfig.brand");
const safeTitle = String(brand).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const inline = read("index.html")
  .replace(/<link rel="stylesheet" href="([^"]+)">/g, (_, file) => `<style>${read(file)}</style>`)
  .replace(/<script src="([^"]+)"><\/script>/g, (_, file) =>
    `<script>${read(file).replace(/<\/script/gi, "<\\/script")}</script>`);

// Independent frames never overwrite one another or the regular app.
const preview = inline.replace("<body>", '<body data-preview="true">');
const json = value => JSON.stringify(value).replaceAll("<", "\\u003c");
mkdirSync(join(root, "mockups"), { recursive: true });
for (const device of ["Desktop", "Mobile"]) {
  const result = read("tools/preview.html")
    .replaceAll("__DEVICE__", device)
    .replace("__BRAND__", () => safeTitle)
    .replace("__APP__", () => json(preview));
  writeFileSync(join(root, "mockups", "Call-Desk-" + device + ".html"), result);
}
console.log("Built both interactive mockups.");
