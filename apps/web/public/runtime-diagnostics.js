(() => {
  if (typeof window === "undefined" || window.__adcraftDiagnosticsInstalled) return;
  window.__adcraftDiagnosticsInstalled = true;

  const MAX_EVENTS = 20;
  let loggedCount = 0;

  function sanitizePath(raw) {
    if (typeof raw !== "string" || !raw) return "";
    try {
      const parsed = new URL(raw, window.location.href);
      return parsed.pathname.slice(0, 200);
    } catch {
      return raw.split("?")[0].slice(0, 200);
    }
  }

  function classify(message) {
    const lower = String(message || "").toLowerCase();
    if (lower.includes("resizeobserver")) return "resize_observer";
    if (lower.includes("securityerror") || lower.includes("localstorage")) return "storage_security";
    if (lower.includes("chunk") || lower.includes("dynamically imported module")) return "chunk_load";
    return "runtime_error";
  }

  function emit(kind, message, source) {
    if (loggedCount >= MAX_EVENTS) return;
    loggedCount += 1;
    try {
      console.error(
        JSON.stringify({
          event: "adcraft_browser_error",
          kind,
          category: classify(message),
          path: sanitizePath(window.location.pathname),
          source: sanitizePath(source),
          message: String(message || "Unknown error").slice(0, 240),
        }),
      );
    } catch {
      // Never throw from diagnostics.
    }
  }

  window.addEventListener("error", (event) => {
    emit("error", event.message || event.error?.message, event.filename);
  });

  window.addEventListener("unhandledrejection", (event) => {
    const reason = event.reason;
    const message = reason instanceof Error ? reason.message : String(reason || "Unhandled rejection");
    emit("unhandledrejection", message, "");
  });
})();
