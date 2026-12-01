let waiting = null;
const listeners = new Set();

function emit() {
  listeners.forEach((listener) => listener(waiting));
}

export function getWaitingWorker() {
  return waiting;
}

export function subscribeUpdate(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function noteWaitingWorker(worker) {
  waiting = worker || null;
  emit();
}

export function reloadForUpdate() {
  const worker = waiting;
  if (!worker) {
    window.location.reload();
    return;
  }
  const reload = () => window.location.reload();
  navigator.serviceWorker.addEventListener("controllerchange", reload, { once: true });
  worker.postMessage({ type: "SKIP_WAITING" });
}

export function activateWaitingOnHide() {
  if (!waiting) return;
  waiting.postMessage({ type: "SKIP_WAITING" });
}
