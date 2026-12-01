// Runs after `craco build` (see the "build" script). Writes the public pages as static
// HTML so search engines, link previews, and AI tools can read the copy without running
// JavaScript. In the browser React still starts with createRoot, which replaces the
// pre-rendered markup with the same page.
//
//   build/index.html          the home page, pre-rendered
//   build/<route>/index.html  the other public pages (routed in vercel.json)
//   build/app.html            the empty app shell, served for every other path
//   build/sitemap.xml, build/robots.txt
//
// PUBLIC_SITE_URL sets the host used in canonical links and the sitemap.

import { build } from "esbuild";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.join(root, "build");
const bundle = path.join(root, "node_modules", ".cache", "prerender", "entry.cjs");
const SITE = (process.env.PUBLIC_SITE_URL || "https://www.thecalibrationcrew.us").replace(/\/+$/, "");
const OG_IMAGE = `${SITE}/marketing/logo-crew.jpg`;

await build({
  entryPoints: [path.join(root, "scripts", "prerender-entry.jsx")],
  outfile: bundle,
  bundle: true,
  platform: "node",
  format: "cjs",
  jsx: "automatic",
  packages: "external",
  loader: { ".js": "jsx", ".css": "empty" },
  define: { "process.env.REACT_APP_BACKEND_URL": JSON.stringify(process.env.REACT_APP_BACKEND_URL || "") },
  logLevel: "warning",
});
const { ROUTES, render } = createRequire(import.meta.url)(bundle);

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const pageUrl = (route) => (route === "/" ? `${SITE}/` : `${SITE}${route}`);

// Replace exactly one match or stop the build. A function replacement keeps "$125" literal.
function swap(html, pattern, value, label) {
  let hits = 0;
  const next = html.replace(pattern, () => { hits += 1; return value; });
  if (hits !== 1) throw new Error(`prerender: expected one ${label} in build/index.html, found ${hits}`);
  return next;
}

const shell = await readFile(path.join(out, "index.html"), "utf8");
if (!shell.includes('<div id="root"></div>')) {
  throw new Error("prerender: build/index.html is not the empty app shell. Run craco build first.");
}
await writeFile(path.join(out, "app.html"), shell);

for (const route of ROUTES) {
  const { html, meta } = render(route);
  if (!meta) throw new Error(`prerender: no PAGE_META entry for ${route}`);
  const url = pageUrl(route);
  const tags = [
    `<link rel="canonical" href="${url}"/>`,
    `<meta property="og:type" content="website"/>`,
    `<meta property="og:site_name" content="The Calibration Crew"/>`,
    `<meta property="og:title" content="${esc(meta.title)}"/>`,
    `<meta property="og:description" content="${esc(meta.description)}"/>`,
    `<meta property="og:url" content="${url}"/>`,
    `<meta property="og:image" content="${OG_IMAGE}"/>`,
    `<meta name="twitter:card" content="summary"/>`,
  ].join("");

  let page = swap(shell, /<title>[^<]*<\/title>/g, `<title>${esc(meta.title)}</title>`, "<title>");
  page = swap(page, /<meta name="description" content="[^"]*"\/?>/g, `<meta name="description" content="${esc(meta.description)}"/>`, "description meta");
  page = swap(page, /<noscript>[^<]*<\/noscript>/g, "", "<noscript>");
  page = swap(page, /<\/head>/g, `${tags}</head>`, "</head>");
  page = swap(page, /<div id="root"><\/div>/g, `<div id="root">${html}</div>`, "root div");

  const dir = route === "/" ? out : path.join(out, route.slice(1));
  await mkdir(dir, { recursive: true });
  await writeFile(path.join(dir, "index.html"), page);
}

await writeFile(
  path.join(out, "sitemap.xml"),
  `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${ROUTES.map((r) => `  <url><loc>${pageUrl(r)}</loc></url>`).join("\n")}\n</urlset>\n`,
);
await writeFile(
  path.join(out, "robots.txt"),
  ["User-agent: *", "Disallow: /portal/", "Disallow: /book/", "Disallow: /scorecard/", "Disallow: /owner-action/", "", `Sitemap: ${SITE}/sitemap.xml`, ""].join("\n"),
);

console.log(`prerender: wrote ${ROUTES.length} pages, sitemap.xml, robots.txt for ${SITE}`);
