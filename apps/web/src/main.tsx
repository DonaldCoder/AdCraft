import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { HealthProvider } from "./app/HealthProvider";
import "./styles/base.css";
import "./styles/theme.css";

if (typeof window !== "undefined") {
  window.addEventListener("error", (event) => {
    if (typeof event.message === "string" && event.message.startsWith("ResizeObserver loop")) {
      event.preventDefault();
      return;
    }
    if (import.meta.env.DEV && !(event.error instanceof Error)) {
      console.warn("[AdCraft] Non-Error window error:", {
        message: event.message,
        filename: event.filename,
        lineno: event.lineno,
        colno: event.colno,
        error: event.error,
      });
    }
  });
  window.addEventListener("unhandledrejection", (event) => {
    if (import.meta.env.DEV && !(event.reason instanceof Error)) {
      console.warn("[AdCraft] Non-Error unhandled rejection:", event.reason);
    }
  });
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <HealthProvider>
      <App />
    </HealthProvider>
  </StrictMode>,
);
