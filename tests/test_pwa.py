import json

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_app_shell_links_installable_manifest():
    response = client.get("/app")
    assert response.status_code == 200
    assert 'rel="manifest"' in response.text
    assert "/static/manifest.webmanifest" in response.text


def test_manifest_declares_standalone_app():
    response = client.get("/static/manifest.webmanifest")
    assert response.status_code == 200
    manifest = response.json()
    assert manifest["start_url"] == "/app"
    assert manifest["display"] == "standalone"
    assert manifest["icons"][0]["src"] == "/static/icon.svg"


def test_service_worker_is_root_scoped_and_does_not_cache_api_data():
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers["service-worker-allowed"] == "/"
    assert 'url.pathname.startsWith("/api/")' in response.text
    assert "Never cache account data" in response.text


def test_app_icon_is_served():
    response = client.get("/static/icon.svg")
    assert response.status_code == 200
    assert "<svg" in response.text
