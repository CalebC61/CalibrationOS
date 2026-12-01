import { isRetryableFailure } from "./fetchSignals";

let state = { offline: false, cachedAt: null };
const listeners = new Set();

function commit(next) {
  if (next.offline === state.offline && next.cachedAt === state.cachedAt) return;
  state = next;
  listeners.forEach((listener) => listener(state));
}

export function getConnectivity() {
  return state;
}

/** Test helper. Puts the banner back to a live connection. */
export function resetConnectivity() {
  state = { offline: false, cachedAt: null };
  listeners.forEach((listener) => listener(state));
}

export function subscribeConnectivity(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function noteOffline() {
  commit({ offline: true, cachedAt: state.cachedAt });
}

export function noteCached(cachedAt) {
  commit({ offline: true, cachedAt: cachedAt || null });
}

export function noteOnline() {
  commit({ offline: false, cachedAt: null });
}

export function headerValue(headers, name) {
  if (!headers) return "";
  if (typeof headers.get === "function") {
    const fromGet = headers.get(name) || headers.get(name.toLowerCase());
    if (fromGet) return String(fromGet);
  }
  const lower = name.toLowerCase();
  const value = headers[lower] || headers[name];
  return value == null ? "" : String(value);
}

/** ISO time the service worker stored this job response, or null for a live response. */
export function cachedStamp(response) {
  const control = headerValue(response?.headers, "cache-control");
  const match = /calos-cached=([^,\s]+)/.exec(control);
  if (!match) return null;
  const when = new Date(match[1]);
  if (Number.isNaN(when.getTime())) return null;
  return when.toISOString();
}

export function noteFetchSuccess(response) {
  const stamp = cachedStamp(response);
  if (stamp) noteCached(stamp);
  else noteOnline();
}

export function noteFetchError(error) {
  if (error?.response?.status === 401) return;
  if (isRetryableFailure(error)) noteOffline();
}

export function offlineBannerText(current = state) {
  if (!current?.offline) return "";
  if (!current.cachedAt) return "Offline, retrying";
  const when = new Date(current.cachedAt);
  if (Number.isNaN(when.getTime())) return "Offline, showing saved jobs";
  const time = when.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/Phoenix",
  });
  return `Offline, showing saved jobs from ${time}`;
}
