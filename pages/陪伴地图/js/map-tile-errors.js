// Use the same status and cancellation rules in the bridge and after camera movement.
export function tileStatus(error) {
  const code = Number(error?.status ?? error?.statusCode);
  if (code >= 100 && code < 600) return code;
  return Number(String(error?.message || "").match(/\b([45]\d\d)\b/)?.[1]) || 0;
}

export function isTransientTileFailure(status, message = "") {
  const text = String(message);
  if (/abort|cancel|取消|中止/i.test(text)) return false;
  const code = tileStatus({ status, message });
  if (code) return code === 408 || code === 429 || (code >= 500 && code !== 501 && code !== 505);
  return /timeout|timed out|network|failed to fetch|unavailable|econn|超时|网络中断/i.test(text);
}

export function canRetryTile(error) {
  return Boolean(error && !error.retryExhausted && !error.refused && error.name !== "AbortError" &&
    (error.code === "REQUEST_TIMEOUT" || isTransientTileFailure(tileStatus(error), error.message)));
}

export function tileAbortError() {
  return Object.assign(new Error("Tile request canceled"), { name: "AbortError" });
}
