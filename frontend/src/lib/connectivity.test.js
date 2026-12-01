import { render, screen } from "@testing-library/react";
import OfflineBanner from "../components/OfflineBanner";
import {
  noteCached,
  noteFetchError,
  noteFetchSuccess,
  noteOffline,
  offlineBannerText,
  resetConnectivity,
} from "./connectivity";

afterEach(() => {
  resetConnectivity();
});

test("a live response clears the offline banner", () => {
  noteOffline();
  noteFetchSuccess({ headers: { "cache-control": "private" } });
  expect(offlineBannerText()).toBe("");
});

test("a cached job response names the Phoenix time it was saved", () => {
  noteFetchSuccess({ headers: { "cache-control": "private, calos-cached=2026-12-01T17:04:00.000Z" } });
  expect(offlineBannerText()).toMatch(/Offline, showing saved jobs from 10:04\s*AM/);
  noteFetchError({ isAxiosError: true, message: "Network Error" });
  expect(offlineBannerText()).toMatch(/Offline, showing saved jobs from 10:04\s*AM/);
});

test("a dropped connection without a saved copy says it is retrying", () => {
  noteFetchError({ response: { status: 503 }, message: "down" });
  expect(offlineBannerText()).toBe("Offline, retrying");
  noteFetchError({ response: { status: 401 } });
  expect(offlineBannerText()).toBe("Offline, retrying");
});

test("the banner renders that sentence", () => {
  noteCached("2026-12-01T17:04:00.000Z");
  render(<OfflineBanner />);
  expect(screen.getByTestId("offline-banner").textContent).toMatch(/Offline, showing saved jobs from 10:04\s*AM/);
});
