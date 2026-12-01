import {
  PUBLIC_NAV_DENYLIST,
  fieldJobCacheKey,
  isFieldJobGet,
  isPublicNavigation,
} from "./jobCachePolicy";

function denied(pathnameAndSearch) {
  return PUBLIC_NAV_DENYLIST.some((pattern) => pattern.test(pathnameAndSearch));
}

test("only today's job reads are cached", () => {
  expect(isFieldJobGet("https://api.example/api/jobs?date_str=2026-12-01&_=1", "GET")).toBe(true);
  expect(isFieldJobGet("https://api.example/api/jobs/job-1", "GET")).toBe(true);
  expect(isFieldJobGet("https://api.example/api/jobs/job-1/documents", "GET")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/jobs/job-1", "POST")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/jobs/job-1/trip-fee", "POST")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/auth/login", "POST")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/portal/day-map?date_str=2026-12-01", "GET")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/charge-queue", "GET")).toBe(false);
  expect(isFieldJobGet("https://api.example/api/shops/shop-1", "GET")).toBe(false);
});

test("the browser cache-buster is not part of the service worker key", () => {
  const key = fieldJobCacheKey("https://api.example/api/jobs?date_str=2026-12-01&_=171000");
  expect(key).toBe("https://api.example/api/jobs?date_str=2026-12-01");
  expect(fieldJobCacheKey("https://api.example/api/jobs/job-1?_=2")).toBe("https://api.example/api/jobs/job-1");
});

test("prerendered marketing pages are not replaced by the app shell", () => {
  expect(isPublicNavigation("/")).toBe(true);
  expect(isPublicNavigation("/services")).toBe(true);
  expect(isPublicNavigation("/pricing")).toBe(true);
  expect(denied("/")).toBe(true);
  expect(denied("/services")).toBe(true);
  expect(denied("/services?ref=card")).toBe(true);
  expect(denied("/contact/")).toBe(true);
  expect(denied("/field")).toBe(false);
  expect(denied("/login")).toBe(false);
  expect(denied("/portal/login")).toBe(false);
});
