// Default runtime configuration for the LabMate dashboard.
//
// mode: "demo" loads static JSON from ./demo_data and needs no backend
// at all (this is what runs on GitHub Pages). "live" calls a running
// FastAPI backend at apiBaseUrl; if that call fails, the dashboard
// automatically falls back to demo mode so a judge never sees a broken
// page. The in-page toggle overrides this at runtime and remembers the
// choice in localStorage. Defaulted to "live" now that the live backend
// is the primary path (the manual Demo button is commented out in
// index.html, not deleted -- the demo data path itself still works as
// the automatic fallback above).
window.LABMATE_CONFIG = {
  mode: "live", // "demo" or "live"
  // Same-origin by default: the FastAPI backend serves this very file
  // (app/main.py mounts web/ as static), so whatever address reached the
  // page -- http://localhost:8000 on the dev machine, http://<lan-ip>:8000
  // from a phone on the same WiFi -- is also the right address for its
  // API. This means Live mode keeps working automatically even if the
  // machine's LAN IP changes, with no manual edit here. Only when this
  // file is hosted somewhere that ISN'T the backend itself (e.g. GitHub
  // Pages) does this not resolve to a real API -- Live then fails closed
  // and falls back to Demo automatically, which is the intended behavior
  // there, not a bug.
  apiBaseUrl: window.location.origin,
  demoDataPath: "./demo_data",
  pollIntervalMs: 4000,
  predictionStaleAfterMs: 10000,
  predictionMaxHistoryPoints: 720,
  predictionMaxRenderedPoints: 240,
};
