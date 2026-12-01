jest.mock("axios", () => ({
  __esModule: true,
  default: {
    create: () => {
      const slot = { rejected: null };
      if (!global.__calosHandlers) global.__calosHandlers = [];
      global.__calosHandlers.push(slot);
      return {
        interceptors: {
          request: { use: jest.fn() },
          response: { use: (_ok, bad) => { slot.rejected = bad; } },
        },
      };
    },
  },
}));

jest.mock("./redirect", () => ({ redirectTo: jest.fn() }));

import { setStoredAuth } from "./api";
import { setPortalAuth } from "./portalApi";
import { resetConnectivity } from "./connectivity";
import { redirectTo } from "./redirect";

beforeEach(() => {
  localStorage.clear();
  redirectTo.mockClear();
  resetConnectivity();
});

test("an expired owner token goes to sign-in and drops the saved session", async () => {
  localStorage.setItem("cos_token", "old");
  localStorage.setItem("cos_role", "owner");
  localStorage.setItem("cos_name", "Caleb");
  await expect(global.__calosHandlers[0].rejected({
    response: { status: 401 },
    config: { url: "/jobs", baseURL: "https://api.example/api", headers: { Authorization: "Bearer old" } },
  })).rejects.toBeTruthy();
  expect(redirectTo).toHaveBeenCalledWith("/login");
  expect(localStorage.getItem("cos_token")).toBeNull();
  expect(localStorage.getItem("cos_name")).toBeNull();
});

test("a wrong owner password stays on the sign-in form", async () => {
  await expect(global.__calosHandlers[0].rejected({
    response: { status: 401, data: { detail: "Incorrect email or password" } },
    config: { url: "/auth/login", baseURL: "https://api.example/api", headers: {} },
  })).rejects.toBeTruthy();
  expect(redirectTo).not.toHaveBeenCalled();
});

test("an expired shop token goes to the shop sign-in", async () => {
  localStorage.setItem("cos_portal_token", "shop");
  localStorage.setItem("cos_portal_name", "Pat");
  await expect(global.__calosHandlers[1].rejected({
    response: { status: 401 },
    config: { url: "/portal/me", baseURL: "https://api.example/api", headers: { Authorization: "Bearer shop" } },
  })).rejects.toBeTruthy();
  expect(redirectTo).toHaveBeenCalledWith("/portal/login");
  expect(localStorage.getItem("cos_portal_token")).toBeNull();
});

test("signing in or out clears saved jobs", async () => {
  const deleted = [];
  global.caches = {
    keys: async () => ["serwist-precache-v2", "field-jobs"],
    delete: async (key) => { deleted.push(key); return true; },
  };
  setStoredAuth({ token: "a", role: "owner", name: "Caleb", tech_id: "t1" });
  setPortalAuth(null);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(deleted).toEqual(["field-jobs", "field-jobs"]);
  expect(deleted).not.toContain("serwist-precache-v2");
  delete global.caches;
});
