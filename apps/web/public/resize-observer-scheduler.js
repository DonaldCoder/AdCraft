(() => {
  if (typeof window === "undefined" || typeof window.ResizeObserver !== "function") return;
  if (window.__adcraftResizeObserverPatched) return;
  window.__adcraftResizeObserverPatched = true;

  const NativeResizeObserver = window.ResizeObserver;

  class ScheduledResizeObserver extends NativeResizeObserver {
    constructor(callback) {
      let frameId = null;
      let latestEntries = new Map();
      let disconnected = false;

      super((entries, observer) => {
        if (disconnected) return;
        for (const entry of entries) {
          latestEntries.set(entry.target, entry);
        }
        if (frameId !== null) return;
        frameId = window.requestAnimationFrame(() => {
          frameId = null;
          if (disconnected || latestEntries.size === 0) return;
          const batch = Array.from(latestEntries.values());
          latestEntries.clear();
          callback(batch, observer);
        });
      });

      const originalUnobserve = this.unobserve.bind(this);
      this.unobserve = (target) => {
        latestEntries.delete(target);
        return originalUnobserve(target);
      };

      const originalDisconnect = this.disconnect.bind(this);
      this.disconnect = () => {
        disconnected = true;
        latestEntries.clear();
        if (frameId !== null) {
          window.cancelAnimationFrame(frameId);
          frameId = null;
        }
        return originalDisconnect();
      };
    }
  }

  window.ResizeObserver = ScheduledResizeObserver;
})();
