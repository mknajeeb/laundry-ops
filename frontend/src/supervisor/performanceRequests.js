// Request sequencing and labelling for the Supervisor Performance view.
// Display logic only. No calculation, no payload change.

// Label of what a response actually contains, taken from the response itself and never
// from the controls. "Day 2026-12-17" or "Week 2026-12-13 to 2026-12-19".
export function describeResult(data) {
  if (!data) return "";
  const period = String(data.period || "day").toLowerCase();
  const name = period.charAt(0).toUpperCase() + period.slice(1);
  const start = data.period_start;
  const end = data.period_end;
  if (period === "day" || !start || !end || start === end) return `${name} ${start || end || ""}`.trim();
  return `${name} ${start} to ${end}`;
}

// Label of what the controls currently ask for.
export function describeRequest(date, period) {
  const name = String(period || "day").charAt(0).toUpperCase() + String(period || "day").slice(1);
  return `${name} ending ${date}`;
}

// True while the controls point at a different date or period than the data on screen.
// Stale data stays visible but must not be actionable or look current.
export function isStale(shown, date, period) {
  if (!shown) return false;
  return shown.date !== date || shown.period !== period;
}

// Latest request wins. Starting a request aborts the previous one. A request that was
// replaced can never deliver its result or its error, even if the transport ignores abort.
export function createLatestRequest() {
  let current = null;
  return {
    run(start, { onResult, onError, onSettled } = {}) {
      current?.abort();
      const controller = new AbortController();
      current = controller;
      const isCurrent = () => current === controller && !controller.signal.aborted;
      return Promise.resolve()
        .then(() => start(controller.signal))
        .then((value) => {
          if (isCurrent()) onResult?.(value);
        })
        .catch((error) => {
          const cancelled = error?.code === "ERR_CANCELED" || error?.name === "CanceledError" || error?.name === "AbortError";
          if (isCurrent() && !cancelled) onError?.(error);
        })
        .finally(() => {
          if (current === controller) onSettled?.();
        });
    },
    abort() {
      current?.abort();
    },
    isActive() {
      return Boolean(current && !current.signal.aborted);
    },
  };
}
