# Hosting the Dashboard on GitHub Pages

`web/` is a fully static site -- plain HTML/CSS/JS, no build step, no
bundler, no framework. It's designed to run two ways:

## Demo mode (GitHub Pages, no backend)

This is what a judge sees if they just click a GitHub Pages link with no
LabMate backend running anywhere.

1. Generate (or regenerate) the static snapshot:
   ```
   .venv/Scripts/python.exe scripts/run_demo_scenario.py
   ```
   This runs the real agent pipeline against the deterministic Bench B3
   overheating story and writes 9 JSON files to `web/demo_data/`.
2. Enable GitHub Pages for this repo: **Settings -> Pages -> Deploy
   from a branch -> branch `main`, folder `/web`** (or push `web/`'s
   contents to a `gh-pages` branch, whichever this repo's Pages config
   uses).
3. Visit the published URL. `web/config.js` defaults `mode: "demo"`, so
   the dashboard loads `web/demo_data/*.json` directly via `fetch()` --
   no CORS, no backend, no credentials, works from a phone browser on
   any network.

## Live mode (dashboard + local FastAPI backend)

For an interactive demo where a judge can inject their own anomalies:

1. Run the backend: `.venv/Scripts/python.exe -m uvicorn app.main:app`
   (listens on `http://localhost:8000` by default; the backend also
   serves `web/` itself at `/`, so `http://localhost:8000/` works with
   zero extra steps).
2. If instead loading the dashboard from GitHub Pages while pointing at
   a local backend: click the **Live** toggle in the top bar (or edit
   `web/config.js`'s `apiBaseUrl`). CORS is open (`*`) on the FastAPI
   side by default (`Settings.cors_allow_origins`) specifically so a
   GitHub-Pages-hosted page can call `localhost:8000`.
3. If the live backend is unreachable for any reason, the dashboard
   automatically falls back to demo mode and shows a banner -- it never
   just shows a blank/broken page.

## Limitations of the static (demo) mode

- It shows one fixed, deterministic story (Bench B3 overheating). It
  cannot inject different anomalies, run recovery interactively, or
  submit new feedback -- those require the live backend.
- The Demo Control Panel section in demo mode only offers "reload
  snapshot," not live actions -- this is intentional, not a bug: there
  is no backend to send those actions to.
