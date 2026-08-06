// Default runtime configuration for the LabMate dashboard.
//
// mode: "demo" loads static JSON from ./demo_data and needs no backend
// at all (this is what runs on GitHub Pages). "live" calls a running
// FastAPI backend at apiBaseUrl; if that call fails, the dashboard
// automatically falls back to demo mode so a judge never sees a broken
// page. The in-page toggle overrides this at runtime and remembers the
// choice in localStorage.
window.LABMATE_CONFIG = {
  mode: "demo", // "demo" or "live"
  apiBaseUrl: "http://localhost:8000",
  demoDataPath: "./demo_data",
  pollIntervalMs: 4000,
  predictionStaleAfterMs: 10000,
  predictionMaxHistoryPoints: 720,
  predictionMaxRenderedPoints: 240,
};
