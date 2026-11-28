from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from app.security import AuthenticationMiddleware
from app.services.auth_store import AuthStore

PASSWORD = "A very strong password with numbers 482!"

def test_protected_middleware_requires_session_and_csrf_for_writes(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    user = store.register_user("person@example.com", PASSWORD)
    issued = store.create_session(user["user_id"])
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware, auth_store=store, auth_required=True)
    @app.get("/api/v1/auth/config")
    def public_auth_config():
        return {"authentication_required": True}
    @app.get("/api/v1/private")
    def private_read(request: Request):
        return {"user_id": request.state.user["user_id"]}
    @app.post("/api/v1/private")
    def private_write(request: Request):
        return {"user_id": request.state.user["user_id"]}
    client = TestClient(app)
    assert client.get("/api/v1/auth/config").status_code == 200
    assert client.get("/api/v1/private").status_code == 401
    client.cookies.set("fi_session", issued["session_token"], path="/")
    client.cookies.set("fi_csrf", issued["csrf_token"], path="/")
    read = client.get("/api/v1/private")
    assert read.status_code == 200
    assert read.json()["user_id"] == user["user_id"]
    assert client.post("/api/v1/private", json={}).status_code == 403
    allowed = client.post("/api/v1/private", json={}, headers={"X-CSRF-Token": issued["csrf_token"]})
    assert allowed.status_code == 200
    assert allowed.json()["user_id"] == user["user_id"]
