import { nextPollDelay, POLL_BACKOFF_CAP_MS, POLL_HIDDEN_MS, POLL_VISIBLE_MS } from "./pollDelay";

test("a healthy visible tab waits 30 seconds", () => {
  expect(nextPollDelay({ ok: true, failures: 0, hidden: false })).toBe(POLL_VISIBLE_MS);
});

test("a hidden tab waits at least two minutes", () => {
  expect(nextPollDelay({ ok: true, failures: 0, hidden: true })).toBe(POLL_HIDDEN_MS);
  expect(nextPollDelay({ ok: false, failures: 1, hidden: true })).toBe(POLL_HIDDEN_MS);
});

test("failures double from 5 seconds and cap at a minute", () => {
  expect(nextPollDelay({ ok: false, failures: 1, hidden: false })).toBe(5000);
  expect(nextPollDelay({ ok: false, failures: 2, hidden: false })).toBe(10000);
  expect(nextPollDelay({ ok: false, failures: 3, hidden: false })).toBe(20000);
  expect(nextPollDelay({ ok: false, failures: 8, hidden: false })).toBe(POLL_BACKOFF_CAP_MS);
});
