import { ExpirationPlugin, NetworkFirst, Serwist } from "serwist";
import {
  JOB_CACHE_NAME,
  JOB_NETWORK_TIMEOUT_SECONDS,
  PUBLIC_NAV_DENYLIST,
  fieldJobCacheKey,
  isFieldJobGet,
} from "../src/lib/jobCachePolicy.js";

const CACHED_AT = "x-calos-cached-at";

function withCachedStamp(response) {
  const headers = new Headers(response.headers);
  const at = headers.get(CACHED_AT) || new Date().toISOString();
  headers.set(CACHED_AT, at);
  const control = headers.get("Cache-Control") || "private";
  headers.set("Cache-Control", `${control}, calos-cached=${at}`);
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

const jobGets = new NetworkFirst({
  cacheName: JOB_CACHE_NAME,
  networkTimeoutSeconds: JOB_NETWORK_TIMEOUT_SECONDS,
  plugins: [
    new ExpirationPlugin({
      maxEntries: 40,
      maxAgeSeconds: 48 * 60 * 60,
      purgeOnQuotaError: true,
    }),
    {
      cacheKeyWillBeUsed: async ({ request }) => fieldJobCacheKey(request.url),
      cacheWillUpdate: async ({ response }) => {
        if (!response || response.type === "opaque" || response.status !== 200) return null;
        const headers = new Headers(response.headers);
        headers.set(CACHED_AT, new Date().toISOString());
        return new Response(await response.clone().blob(), {
          status: response.status,
          statusText: response.statusText,
          headers,
        });
      },
      cachedResponseWillBeUsed: async ({ cachedResponse }) => {
        if (!cachedResponse) return null;
        return withCachedStamp(cachedResponse);
      },
    },
  ],
});

const serwist = new Serwist({
  precacheEntries: self.__SW_MANIFEST,
  skipWaiting: false,
  clientsClaim: true,
  navigationPreload: false,
  disableDevLogs: true,
  precacheOptions: {
    cleanupOutdatedCaches: true,
    navigateFallback: "/app.html",
    navigateFallbackDenylist: PUBLIC_NAV_DENYLIST,
  },
  runtimeCaching: [
    {
      matcher: ({ url, request }) => isFieldJobGet(url, request.method),
      handler: jobGets,
      method: "GET",
    },
  ],
});

serwist.addEventListeners();
