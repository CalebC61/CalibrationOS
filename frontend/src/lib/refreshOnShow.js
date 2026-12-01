import { useEffect } from "react";
import { noteFetchError } from "./connectivity";

/** Refetch when the owner comes back to the tab, the window, or a cached page. */
export function useRefreshOnShow(refresh) {
  useEffect(() => {
    if (typeof refresh !== "function") return undefined;
    function onShow() {
      Promise.resolve().then(() => refresh()).catch((error) => noteFetchError(error));
    }
    function onVisible() {
      if (document.visibilityState === "visible") onShow();
    }
    window.addEventListener("focus", onShow);
    window.addEventListener("pageshow", onShow);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("focus", onShow);
      window.removeEventListener("pageshow", onShow);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh]);
}
