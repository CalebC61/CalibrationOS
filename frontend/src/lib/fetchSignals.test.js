import {
  isFailedFetch,
  isRetryableFailure,
  shouldExpirePortalSession,
  shouldExpireStaffSession,
} from "./fetchSignals";

const bearer = { headers: { Authorization: "Bearer token" } };

test("a wrong password on the sign-in form does not expire a session", () => {
  const staff = { response: { status: 401 }, config: { url: "/auth/login", baseURL: "https://api.example/api", ...bearer } };
  const portal = { response: { status: 401 }, config: { url: "/portal/auth/login", baseURL: "https://api.example/api", ...bearer } };
  expect(shouldExpireStaffSession(staff)).toBe(false);
  expect(shouldExpirePortalSession(portal)).toBe(false);
  expect(shouldExpireStaffSession(portal)).toBe(false);
});

test("a 401 on a signed-in request expires that session", () => {
  const error = { response: { status: 401 }, config: { url: "/jobs", baseURL: "https://api.example/api", ...bearer } };
  expect(shouldExpireStaffSession(error)).toBe(true);
  const portal = { response: { status: 401 }, config: { url: "/portal/me", baseURL: "https://api.example/api", ...bearer } };
  expect(shouldExpirePortalSession(portal)).toBe(true);
});

test("a public 401 without a bearer token stays on the page", () => {
  const error = { response: { status: 401 }, config: { url: "/owner-action/abc", headers: {} } };
  expect(shouldExpireStaffSession(error)).toBe(false);
});

test("dropped connections and 5xx retry; validation errors do not", () => {
  expect(isRetryableFailure({ isAxiosError: true, message: "Network Error" })).toBe(true);
  expect(isRetryableFailure({ response: { status: 503 }, message: "down" })).toBe(true);
  expect(isRetryableFailure({ response: { status: 404 }, message: "missing" })).toBe(false);
  expect(isRetryableFailure({ response: { status: 422 }, message: "bad" })).toBe(false);
});

test("a failed fetch is not a programming error", () => {
  expect(isFailedFetch({ isAxiosError: true, message: "Network Error" })).toBe(true);
  expect(isFailedFetch(new Error("Failed to fetch"))).toBe(true);
  expect(isFailedFetch(new TypeError("Cannot read properties of undefined"))).toBe(false);
  expect(isFailedFetch(new Error("render exploded"))).toBe(false);
});
