import json
from pathlib import Path
import shutil
import subprocess

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"


def test_frontend_loads_config_before_app_without_duplicate_api_base():
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    cfg_pos = html.find("config.js")
    app_pos = html.find("app.js")
    assert cfg_pos != -1 and app_pos != -1
    assert cfg_pos < app_pos

    config_js = (FRONTEND_DIR / "config.js").read_text(encoding="utf-8")
    assert "window.BEAD_API_BASE" in config_js

    app_js = (FRONTEND_DIR / "app.js").read_text(encoding="utf-8")
    assert "window.BEAD_API_BASE" in app_js
    assert app_js.count("const API_BASE") == 1
    assert "escapeHtml" in app_js
    assert "copyTextSafe" in app_js
    assert "isValidEmail" in app_js
    assert "answer-status" in app_js
    assert "data.degraded" in app_js
    assert "textValue" in app_js
    assert "safeUrl" in app_js
    assert "Not listed" in app_js
    assert "rfiPhase" in app_js
    assert "warnings" in app_js
    assert "renderSources" in app_js
    assert "cleanAnswerText" in app_js
    assert "safeMailtoUrl" in app_js
    assert "Prepare RFI" in app_js
    assert "Prepare / Submit RFI" not in app_js
    sources_fn = app_js.split("function renderSources")[1].split("function copyTextSafe")[0]
    assert "e.text" not in sources_fn
    assert 'e["text"]' not in sources_fn


def test_vercel_rewrites_route_docs_and_api_to_backend():
    config = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
    backend_sources = [
        rule["source"] for rule in config["rewrites"]
        if rule.get("destination", {}).get("service") == "backend"
    ]
    assert config["services"]["frontend"]["root"] == "frontend/"
    assert config["services"]["backend"]["entrypoint"] == "app.main:app"
    for source in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/api/(.*)"):
        assert source in backend_sources


def test_frontend_brand_palette_tokens_present():
    css = (FRONTEND_DIR / "style.css").read_text(encoding="utf-8")
    for token in ("#0166FE", "#004EC2", "#18181B", "#FFFFFF", "#FAFAFA"):
        assert token in css
    assert "--bead-copper" not in css


def test_frontend_js_syntax_with_node_if_available():
    node = shutil.which("node")
    if not node:
        return
    for js_file in ("config.js", "app.js"):
        res = subprocess.run(
            [node, "--check", str(FRONTEND_DIR / js_file)],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"Syntax error in {js_file}: {res.stderr}"
