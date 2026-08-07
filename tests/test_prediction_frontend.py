"""No-build frontend checks for the prediction panel.

The behavioral helpers run under Node's built-in test runner; the remaining
checks protect the HTML/CSS integration and static-hostable architecture.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def test_prediction_board_javascript_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed; pure frontend helper checks unavailable")

    result = subprocess.run(
        [node, "--test", str(ROOT / "tests" / "frontend" / "test_prediction_board.js")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, f"Node frontend tests failed:\n{result.stdout}\n{result.stderr}"


def test_overview_row_contains_device_roles_and_prediction_in_order():
    """The standalone Bench Health panel was removed (redundant with the
    per-bench health trend already shown in the Incident Timeline panel) --
    this only checks the overview row's own internal ordering now."""
    html = (WEB / "index.html").read_text(encoding="utf-8")

    overview_start = html.index('class="overview-row"')
    device_position = html.index("device-roles", overview_start)
    prediction_position = html.index('id="prediction-panel"', overview_start)
    assert "<h2>Bench Health</h2>" not in html
    assert overview_start < device_position < prediction_position


def test_overview_css_has_content_sized_desktop_panels_and_mobile_stacking():
    """Panels used to be force-stretched to the tallest sibling
    (align-items: stretch + height: 100%), which left large dead
    whitespace below shorter panels with no flex-grow content to absorb
    it. Switched to content-sized panels (align-items: start) with a
    shared min-height floor so mismatched heights don't look stubby --
    this checks that intentional replacement, not the old constraint."""
    css = (WEB / "styles.css").read_text(encoding="utf-8")

    assert re.search(r"\.overview-row\s*\{[^}]*display\s*:\s*grid", css, re.DOTALL)
    assert re.search(
        r"\.overview-row\s*\{[^}]*grid-template-columns\s*:\s*minmax\([^;]+1fr\)\s+minmax\([^;]+2\.5fr\)",
        css,
        re.DOTALL,
    )
    assert re.search(r"\.overview-row\s*\{[^}]*align-items\s*:\s*start", css, re.DOTALL)
    assert re.search(r"\.overview-row\s*>\s*\.panel\s*\{[^}]*min-height\s*:", css, re.DOTALL)
    assert re.search(r"\.status-panel\s*\{[^}]*grid-column\s*:\s*1\s*/\s*-1", css)
    assert re.search(r"@media\s*\([^)]*max-width\s*:\s*640px[^)]*\)[\s\S]*?\.overview-row\s*\{[^}]*1fr", css)


def test_prediction_controls_and_chart_have_accessible_names_and_text_alternative():
    html = (WEB / "index.html").read_text(encoding="utf-8")

    assert 'id="prediction-bench-select"' in html
    assert re.search(r"<label[^>]*for=\"prediction-bench-select\"", html)
    assert 'id="prediction-test-select"' in html
    assert re.search(r"<label[^>]*for=\"prediction-test-select\"", html)
    assert 'id="prediction-chart-summary"' in html
    assert re.search(r'id="prediction-chart-summary"[^>]*(aria-live|role)=', html)
    assert 'id="prediction-inspection"' in html
    for minutes in (5, 15, 60):
        assert re.search(rf'data-prediction-window=\"{minutes}\"', html)


def test_dashboard_uses_no_runtime_cdn_and_loads_prediction_helpers_locally():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    external_assets = re.findall(r"(?:src|href)=\"(https?://[^\"]+)\"", html)

    assert external_assets == []
    assert re.search(r'<script[^>]+src=\"\./prediction_board\.js(\?[^\"]*)?\"', html)


def test_untrusted_prediction_text_is_escaped_before_html_rendering():
    helper_source = (WEB / "prediction_board.js").read_text(encoding="utf-8")
    app_source = (WEB / "app.js").read_text(encoding="utf-8")

    assert "function escapeHtml" in helper_source
    assert re.search(r"const\s+escapeHtml\s*=\s*\w+\.escapeHtml", app_source)
    assert len(re.findall(r"escapeHtml\(", app_source)) >= 5
    assert "contributing_factors" in app_source


def test_reduced_motion_and_horizontal_overflow_are_addressed():
    css = (WEB / "styles.css").read_text(encoding="utf-8")

    assert "prefers-reduced-motion" in css
    assert re.search(r"\[hidden\]\s*\{[^}]*display\s*:\s*none\s*!important", css, re.DOTALL)
    assert re.search(r"(body|html|\.prediction-panel|\.overview-row)[^{]*\{[^}]*(overflow-x|max-width|min-width)", css, re.DOTALL)


def test_prediction_stream_updates_only_its_panel_and_keeps_native_reconnect():
    source = (WEB / "app.js").read_text(encoding="utf-8")
    handler = source[
        source.index("function _handlePredictionStreamEvent") : source.index("function _startPredictionSse")
    ]
    stream_setup = source[
        source.index("function _startPredictionSse") : source.index("function _startSse")
    ]

    assert "renderPrediction();" in handler
    assert re.search(r"(?<!Prediction)\brender\(\)", handler) is None
    assert 'new EventSource(apiUrl("/api/predictions/stream"))' in stream_setup
    assert "streamFailed = true" in stream_setup
    assert "native EventSource retries" in stream_setup
    assert "_predictionSseSource.close()" not in stream_setup[stream_setup.index(".onerror") :]


def test_demo_loader_uses_all_static_prediction_artifacts():
    source = (WEB / "app.js").read_text(encoding="utf-8")

    for filename in ("prediction_current.json", "prediction_history.json", "test_runs.json"):
        assert f'demoUrl("{filename}")' in source
