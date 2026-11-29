from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_browser_workspace_is_served_with_its_assets():
    page = client.get("/app")
    assert page.status_code == 200
    assert "Football Intel" in page.text
    assert 'id="source-text"' in page.text
    assert 'id="confirm-button"' in page.text
    assert 'id="portability-section"' in page.text
    assert 'id="portability-source-bookmaker"' in page.text
    assert 'id="portability-destination-bookmaker"' in page.text

    stylesheet = client.get("/static/styles.css")
    assert stylesheet.status_code == 200
    assert "workspace-grid" in stylesheet.text

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "/bet-slips/fixtures/confirm-selections" in script.text
    assert "/bet-slips/portability-check-stored" in script.text
    assert "stored destination observations" in script.text


def test_root_api_advertises_browser_workspace():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["app"] == "/app"
