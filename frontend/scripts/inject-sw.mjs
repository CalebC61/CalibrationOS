// After `craco build` and `scripts/prerender.mjs`. Bundles the service worker
// with esbuild (already used by prerender), then @serwist/build injectManifest
// writes the precache list into it. injectManifest does not bundle imports.
//
//   build/sw.js     the worker
//   build/app.html  the shell precached for signed-in routes
// Public HTML stays out of the precache so those pages still come from the network.

import { injectManifest } from "@serwist/build";
import { build } from "esbuild";
import { mkdir, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.join(root, "build");
const bundled = path.join(root, "node_modules", ".cache", "calos-sw", "sw-bundled.js");

await mkdir(path.dirname(bundled), { recursive: true });
await build({
  entryPoints: [path.join(root, "sw", "sw.js")],
  outfile: bundled,
  bundle: true,
  format: "iife",
  platform: "browser",
  target: "es2020",
  sourcemap: false,
  legalComments: "none",
  define: { "process.env.NODE_ENV": "\"production\"" },
  logLevel: "warning",
});

const { count, size, warnings } = await injectManifest({
  swSrc: bundled,
  swDest: path.join(out, "sw.js"),
  globDirectory: out,
  globPatterns: [
    "app.html",
    "manifest.webmanifest",
    "**/*.{js,css,png,ico,svg,webp,jpg,jpeg,woff,woff2}",
  ],
  globIgnores: ["sw.js", "**/*.map", "index.html", "**/index.html"],
  maximumFileSizeToCacheInBytes: 8 * 1024 * 1024,
});

await rm(bundled, { force: true });
for (const warning of warnings || []) console.warn(`inject-sw: ${warning}`);
console.log(`inject-sw: precached ${count} files (${size} bytes) into build/sw.js`);
