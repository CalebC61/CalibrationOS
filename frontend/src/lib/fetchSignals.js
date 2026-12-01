function requestUrl(config) {
  return `${config?.baseURL || ""}${config?.url || ""}`;
}

export function isPortalLoginRequest(config) {
  return requestUrl(config).includes("/portal/auth/login");
}

export function isStaffLoginRequest(config) {
  if (isPortalLoginRequest(config)) return false;
  return requestUrl(config).includes("/auth/login");
}

export function sentBearer(config) {
  const headers = config?.headers;
  if (!headers) return false;
  let value = "";
  if (typeof headers.get === "function") {
    value = headers.get("Authorization") || headers.get("authorization") || "";
  }
  if (!value) value = headers.Authorization || headers.authorization || "";
  return String(value).startsWith("Bearer ");
}

export function shouldExpireStaffSession(error) {
  if (error?.response?.status !== 401) return false;
  if (isPortalLoginRequest(error?.config) || isStaffLoginRequest(error?.config)) return false;
  return sentBearer(error.config);
}

export function shouldExpirePortalSession(error) {
  if (error?.response?.status !== 401) return false;
  if (isPortalLoginRequest(error?.config)) return false;
  return sentBearer(error.config);
}

/** A dropped request or a 5xx. Validation errors are not retries. */
export function isRetryableFailure(error) {
  if (!error || typeof error !== "object") return false;
  const status = error.response?.status;
  if (status === 400 || status === 401 || status === 403 || status === 404 || status === 409 || status === 422) {
    return false;
  }
  if (status == null) {
    const message = String(error.message || "");
    return Boolean(
      error.isAxiosError
      || error.request
      || error.code === "ERR_NETWORK"
      || error.code === "ECONNABORTED"
      || message === "Network Error"
      || message === "Failed to fetch"
      || message === "Load failed",
    );
  }
  return status === 408 || status >= 500;
}

/**
 * True for an HTTP client failure. Programming errors still crash the shell.
 * Axios errors carry isAxiosError or a response status. A bare TypeError does not.
 */
export function isFailedFetch(reason) {
  if (!reason || typeof reason !== "object") return false;
  if (reason.isAxiosError) return true;
  if (reason.response && typeof reason.response.status === "number") return true;
  if (reason.request && reason.response == null && reason.name !== "TypeError") return true;
  const message = String(reason.message || "");
  return message === "Failed to fetch" || message === "Network Error" || message === "Load failed";
}
