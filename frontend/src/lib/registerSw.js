import { activateWaitingOnHide, noteWaitingWorker } from "./appUpdate";

function watch(registration) {
  if (registration.waiting && navigator.serviceWorker.controller) {
    noteWaitingWorker(registration.waiting);
  }
  registration.addEventListener("updatefound", () => {
    const installing = registration.installing;
    if (!installing) return;
    installing.addEventListener("statechange", () => {
      if (installing.state === "installed" && navigator.serviceWorker.controller) {
        noteWaitingWorker(installing);
      }
    });
  });
}

/** Register the production service worker. Development and tests stay on the network. */
export function registerAppServiceWorker() {
  if (process.env.NODE_ENV !== "production") return;
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").then(watch).catch(() => {});
  });
  window.addEventListener("pagehide", () => {
    activateWaitingOnHide();
  });
}
