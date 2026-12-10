import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const root = fileURLToPath(new URL("../korea/", import.meta.url));
const entry = join(root, "demo.html");
const vendorFiles = ["pdf.min.mjs", "pdf.worker.min.mjs", "LICENSE", "SOURCE.txt"];

// These classic scripts share a browser global scope. Keep their HTML order and
// retain a root-level bundle so the PDF reader's relative import still resolves.
function workspaceAssets() {
  const scriptTag = /<script defer src="([\w-]+\.js)"><\/script>/g;
  let scriptName;
  return {
    name: "korea-workspace-assets",
    buildStart() {
      const html = readFileSync(entry, "utf8");
      const scripts = Array.from(html.matchAll(scriptTag), ([, name]) => {
        const path = join(root, name);
        this.addWatchFile(path);
        return readFileSync(path, "utf8");
      });
      if (!scripts.length || /<script\b/i.test(html.replace(scriptTag, ""))) {
        this.error("Expected local deferred workspace scripts in demo.html");
      }
      const source = scripts.join("\n;\n");
      const catalogPath = join(root, "test-catalog.json");
      this.addWatchFile(catalogPath);
      this.emitFile({ type: "asset", fileName: "catalog-snapshot.json", source: readFileSync(catalogPath) });
      for (const type of ["Observation", "Procedure", "DiagnosticReport"]) {
        const fileName = `fixtures/myhealthway/${type}.json`;
        const path = join(root, fileName);
        this.addWatchFile(path);
        this.emitFile({ type: "asset", fileName, source: readFileSync(path) });
      }
      const digest = createHash("sha256").update(source).digest("hex").slice(0, 16);
      scriptName = `workspace-${digest}.js`;
      this.emitFile({ type: "asset", fileName: scriptName, source });
      for (const name of vendorFiles) {
        const fileName = `vendor/pdfjs/${name}`;
        this.addWatchFile(join(root, fileName));
        this.emitFile({ type: "asset", fileName, source: readFileSync(join(root, fileName)) });
      }
    },
    transformIndexHtml: {
      order: "pre",
      handler(html) {
        return {
          html: html.replace(scriptTag, ""),
          tags: [{ tag: "script", attrs: { src: scriptName, defer: true, "vite-ignore": true }, injectTo: "head" }],
        };
      },
    },
  };
}

export default defineConfig({
  root,
  base: "./",
  publicDir: false,
  build: { rollupOptions: { input: entry } },
  plugins: [workspaceAssets()],
});
