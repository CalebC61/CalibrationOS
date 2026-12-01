/** Visible field list while requests are succeeding. */
export const POLL_VISIBLE_MS = 30_000;
/** Phone in a pocket or a background tab. */
export const POLL_HIDDEN_MS = 120_000;
export const POLL_BACKOFF_START_MS = 5_000;
export const POLL_BACKOFF_CAP_MS = 60_000;

/**
 * Next wait before a field refresh.
 * A healthy visible tab waits 30s. A hidden tab waits at least 2 minutes.
 * After a failure the wait doubles from 5s and caps at 60s, and a hidden tab
 * still waits at least 2 minutes.
 */
export function nextPollDelay({ ok, failures, hidden }) {
  const attempt = Math.max(1, Number(failures) || 1);
  const base = ok
    ? POLL_VISIBLE_MS
    : Math.min(POLL_BACKOFF_CAP_MS, POLL_BACKOFF_START_MS * 2 ** (attempt - 1));
  if (!hidden) return base;
  return Math.max(base, POLL_HIDDEN_MS);
}
