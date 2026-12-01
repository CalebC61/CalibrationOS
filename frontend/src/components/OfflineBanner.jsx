import { useEffect, useState } from "react";
import { getConnectivity, offlineBannerText, subscribeConnectivity } from "../lib/connectivity";

export default function OfflineBanner() {
  const [current, setCurrent] = useState(getConnectivity);
  useEffect(() => subscribeConnectivity(setCurrent), []);
  const text = offlineBannerText(current);
  if (!text) return null;
  return (
    <p className="offline-banner" role="status" aria-live="polite" data-testid="offline-banner">
      {text}
    </p>
  );
}
