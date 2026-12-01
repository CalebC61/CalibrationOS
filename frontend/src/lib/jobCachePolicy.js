import { JOB_CACHE_NAME } from "./savedJobs";

export { JOB_CACHE_NAME };

/** NetworkFirst gives up and shows the saved copy after this many seconds. */
export const JOB_NETWORK_TIMEOUT_SECONDS = 3;

/**
 * Public pages are prerendered HTML. The service worker must not replace them
 * with the empty app shell.
 */
export const PUBLIC_NAV_DENYLIST = [
  /^\/(?:\?|$)/,
  /^\/services(?:\/|\?|$)/,
  /^\/pricing(?:\/|\?|$)/,
  /^\/service-area(?:\/|\?|$)/,
  /^\/about(?:\/|\?|$)/,
  /^\/faq(?:\/|\?|$)/,
  /^\/contact(?:\/|\?|$)/,
];

export function isPublicNavigation(pathname) {
  return PUBLIC_NAV_DENYLIST.some((pattern) => pattern.test(pathname || ""));
}

function asUrl(url) {
  if (url instanceof URL) return url;
  return new URL(String(url), "http://local.invalid");
}

/**
 * Owner and field job reads only: the day list and one job.
 * Not documents, not portal day-map, not auth, not Stripe, not writes.
 */
export function isFieldJobGet(url, method = "GET") {
  if (String(method || "GET").toUpperCase() !== "GET") return false;
  let path = "";
  try {
    path = asUrl(url).pathname || "";
  } catch {
    return false;
  }
  if (path === "/api/jobs") return true;
  return /^\/api\/jobs\/[^/]+$/.test(path);
}

/** The `_` query on every GET is a browser-cache buster. Ignore it in the service worker. */
export function fieldJobCacheKey(url) {
  const parsed = asUrl(url);
  parsed.searchParams.delete("_");
  parsed.hash = "";
  return parsed.toString();
}
