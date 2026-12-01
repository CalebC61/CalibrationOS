import { useEffect, useRef } from "react";
import { noteFetchError } from "./connectivity";
import { isRetryableFailure } from "./fetchSignals";
import { nextPollDelay } from "./pollDelay";

/** Call `run` now, and again with backoff while the failure is a dropped connection or a 5xx. */
export function startRetrying(run, isCancelled = () => false) {
  let failures = 0;
  let timer = null;
  let stopped = false;

  const attempt = async () => {
    if (stopped || isCancelled()) return;
    try {
      await run();
    } catch (error) {
      if (stopped || isCancelled()) return;
      if (error?.response?.status === 401) return;
      noteFetchError(error);
      if (!isRetryableFailure(error)) return;
      failures += 1;
      const delay = nextPollDelay({
        ok: false,
        failures,
        hidden: typeof document !== "undefined" && document.visibilityState === "hidden",
      });
      timer = setTimeout(attempt, delay);
    }
  };

  attempt();
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
  };
}

export function useGuardedLoad(run, deps) {
  const ref = useRef(run);
  ref.current = run;
  useEffect(() => {
    let cancelled = false;
    const stop = startRetrying(() => ref.current(), () => cancelled);
    return () => {
      cancelled = true;
      stop();
    };
    // The caller passes the dependencies that should start a new load.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
