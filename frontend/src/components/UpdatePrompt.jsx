import { useEffect, useState } from "react";
import { getWaitingWorker, reloadForUpdate, subscribeUpdate } from "../lib/appUpdate";

export default function UpdatePrompt() {
  const [waiting, setWaiting] = useState(getWaitingWorker);
  useEffect(() => subscribeUpdate(setWaiting), []);
  if (!waiting) return null;
  return (
    <div className="update-prompt" role="region" aria-label="App update" data-testid="update-prompt">
      <p>A new version is ready.</p>
      <button type="button" className="btn btn-primary" onClick={reloadForUpdate} data-testid="update-reload">
        Reload
      </button>
    </div>
  );
}
