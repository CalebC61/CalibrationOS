/** Runtime cache name passed to Serwist. It is used as-is, not prefixed. */
export const JOB_CACHE_NAME = "field-jobs";

/** Drop saved job responses. The app shell precache stays so sign-in still opens. */
export async function clearSavedJobs() {
  if (typeof caches === "undefined" || !caches?.keys) return;
  try {
    const keys = await caches.keys();
    await Promise.all(
      keys.filter((key) => key === JOB_CACHE_NAME || key.includes(JOB_CACHE_NAME)).map((key) => caches.delete(key)),
    );
  } catch {
    // Signing out still finishes if storage is blocked.
  }
}
