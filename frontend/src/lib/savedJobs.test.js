import { JOB_CACHE_NAME, clearSavedJobs } from "./savedJobs";

test("logout deletes the saved job cache and leaves the app shell", async () => {
  const deleted = [];
  global.caches = {
    keys: async () => ["serwist-precache-v2", JOB_CACHE_NAME, "other"],
    delete: async (key) => {
      deleted.push(key);
      return true;
    },
  };
  await clearSavedJobs();
  expect(deleted).toEqual([JOB_CACHE_NAME]);
  delete global.caches;
});
