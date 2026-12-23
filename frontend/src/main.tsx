import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// The Trusted Types default policy must exist before anything renders (D2).
import { SERVICE_WORKER_URL } from "./app/tt.js";
import { App } from "./app/App.js";
import "./index.css";

const container = document.getElementById("root");
if (container === null) {
  throw new Error("root element missing");
}
createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Service worker: registered from an external file; it caches ONLY the
// static shell and never any API response (D6).
if ("serviceWorker" in navigator) {
  void navigator.serviceWorker.register(SERVICE_WORKER_URL);
}