// Bundled by scripts/prerender.mjs for Node. Renders one public page to an HTML string.
import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom";
import HomePage from "../src/marketing/HomePage";
import { AboutPage, AreaPage, FaqPage, PricingPage, ServicesPage } from "../src/marketing/InfoPages";
import ContactPage from "../src/marketing/ContactPage";
import { PAGE_META } from "../src/marketing/pageMeta";

// Keep in step with the public routes in src/App.js. /signup is left out: it is a form, not a page to index.
const PAGES = {
  "/": HomePage,
  "/services": ServicesPage,
  "/pricing": PricingPage,
  "/service-area": AreaPage,
  "/about": AboutPage,
  "/faq": FaqPage,
  "/contact": ContactPage,
};

export const ROUTES = Object.keys(PAGES);

export function render(route) {
  const Page = PAGES[route];
  return {
    html: renderToString(
      <StaticRouter location={route}>
        <Page />
      </StaticRouter>,
    ),
    meta: PAGE_META[route],
  };
}
