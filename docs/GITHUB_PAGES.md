# Hosting the Dashboard on GitHub Pages

`web/` is a fully static site -- plain HTML/CSS/JS, no build step, no
bundler, no framework. `.github/workflows/deploy-pages.yml` publishes it
to GitHub Pages automatically on every push to `main` that touches
`web/` -- no manual "Settings -> Pages" branch/folder configuration
needed (Pages is set to deploy via that workflow already). The
dashboard runs two ways depending purely on what it can reach at its
own origin, no separate build for either:

## What a Pages visitor actually sees (no backend reachable)

This is what anyone sees who just clicks the GitHub Pages link with no
LabMate backend running anywhere -- the common case, since Pages is a
static host and can't run the Python backend or reach your Arduino.

`web/config.js` defaults to `mode: "live"` and `apiBaseUrl:
window.location.origin` -- on Pages, that origin serves no API, so the
very first live request fails and the dashboard **automatically falls
back to Demo mode** (a banner explains why) rather than showing a
blank/broken page. Demo mode loads the static, deterministic Bench B3
overheating story from `web/demo_data/*.json` via `fetch()` -- no CORS,
no backend, no credentials, works from a phone browser on any network.

To refresh that static story:
```
.venv/Scripts/python.exe scripts/run_demo_scenario.py
```
This runs the real agent pipeline against the scripted scenario and
(re)writes the JSON files under `web/demo_data/`.

## Live mode (dashboard + a reachable FastAPI backend)

For an interactive demo where a visitor can see real sensor data or
inject their own anomalies, the frontend needs to actually reach a
running backend at its own origin:

1. Run the backend: `.venv/Scripts/python.exe -m uvicorn app.main:app
   --host 0.0.0.0` (listens on `http://0.0.0.0:8000`; it also serves
   `web/` itself at `/`, so opening `http://localhost:8000/` -- or
   `http://<your-LAN-IP>:8000/` from another device on the same
   network -- works with zero extra steps, live mode included, no
   config editing).
2. To make that same backend reachable from anywhere, not just the
   local network, put a public tunnel (e.g. ngrok, Cloudflare Tunnel)
   in front of it and share *that* URL instead -- `apiBaseUrl` still
   resolves correctly since it's origin-relative.
3. The GitHub Pages link itself is a different origin from your
   backend (`hrushh22.github.io` vs. wherever the backend runs), so it
   can never automatically discover a local or tunneled backend --
   that link will always show Demo mode. Share the backend's own URL
   (LAN IP or tunnel) instead when live data matters.
4. If the live backend goes unreachable mid-session for any reason,
   the dashboard falls back to Demo mode and shows a banner -- it
   never just shows a blank/broken page.

## Limitations of the static (demo) mode

- It shows one fixed, deterministic story (Bench B3 overheating). It
  cannot inject different anomalies, run recovery interactively, or
  submit new feedback -- those require the live backend.
- The Demo Control Panel section in demo mode only offers "reload
  snapshot," not live actions -- this is intentional, not a bug: there
  is no backend to send those actions to.
