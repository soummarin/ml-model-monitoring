import pytest

from tests.conftest import PASSWORD, login

API = "/api/v1"


def make_user(admin, role, email=None):
    email = email or f"{role}@example.com"
    r = admin.post(f"{API}/users", json={"email": email, "password": PASSWORD, "role": role})
    assert r.status_code == 201, r.text
    return r.json(), login(admin, email)


def test_everything_needs_authentication(app, client):
    """Walk every registered route, so a new endpoint cannot forget its guard."""
    open_paths = {f"{API}/auth/login", "/health/live", "/health/ready"}
    checked = 0
    for path, ops in client.get("/api/openapi.json").json()["paths"].items():
        if path in open_paths:
            continue
        for method in ops:
            url = path
            for name in (
                "model_id",
                "version_id",
                "run_id",
                "alert_id",
                "rule_id",
                "report_id",
                "dataset_id",
                "user_id",
                "key_id",
                "token",
            ):
                url = url.replace("{" + name + "}", "x")
            r = client.request(method, url.replace("{pk}", "1"))
            assert r.status_code == 401, f"{method} {path} returned {r.status_code}"
            checked += 1
    assert checked > 40


def test_bad_logins_look_the_same(client):
    bodies = [
        client.post(f"{API}/auth/login", data={"username": u, "password": "wrong-password"}).json()
        for u in ("admin@example.com", "nobody@example.com")
    ]
    assert bodies[0] == bodies[1]


def test_passwords_are_hashed(client, db):
    from modelpulse.models import User

    stored = db.query(User).one().password_hash
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


@pytest.mark.parametrize(("role", "read", "write", "manage"), [
    ("viewer", 200, 403, 403), ("engineer", 200, 201, 403), ("admin", 200, 201, 200),
])  # fmt: skip
def test_role_matrix(admin, role, read, write, manage):
    _, headers = make_user(admin, role, f"{role}2@example.com")
    body = {"name": f"m-{role}", "task_type": "regression"}
    assert admin.get(f"{API}/models", headers=headers).status_code == read
    assert admin.post(f"{API}/models", json=body, headers=headers).status_code == write
    assert admin.get(f"{API}/users", headers=headers).status_code == manage


def test_ingest_key_can_only_write_events(setup):
    c = setup.client
    key = c.post(f"{API}/api-keys", json={"name": "svc"}).json()
    del c.headers["Authorization"]
    h = {"X-API-Key": key["key"]}
    events = setup.events(setup.reference.head(3))
    url = f"{API}/versions/{setup.versions['linear']}/predictions/batch"
    assert c.post(url, json={"events": events}, headers=h).status_code == 201
    assert c.get(f"{API}/models", headers=h).status_code == 403
    c.headers.update(login(c))
    listed = c.get(f"{API}/api-keys").json()[0]
    assert "key" not in listed and listed["last_used_at"]
    c.delete(f"{API}/api-keys/{key['id']}")
    del c.headers["Authorization"]
    assert c.post(url, json={"events": events}, headers=h).status_code == 401


def test_deactivation_and_password_change_revoke_tokens(admin):
    user, headers = make_user(admin, "viewer")
    r = admin.post(
        f"{API}/auth/password",
        headers=headers,
        json={"current_password": PASSWORD, "new_password": "another-long-password"},
    )
    assert r.status_code == 200
    assert admin.get(f"{API}/auth/me", headers=headers).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert admin.get(f"{API}/auth/me", headers=fresh).status_code == 200
    admin.patch(f"{API}/users/{user['id']}", json={"is_active": False})
    assert admin.get(f"{API}/auth/me", headers=fresh).status_code == 401


def test_last_admin_cannot_be_removed(admin):
    me = admin.get(f"{API}/auth/me").json()
    assert admin.patch(f"{API}/users/{me['id']}", json={"role": "viewer"}).status_code == 409


def test_forged_tokens_are_rejected(client):
    import jwt

    for token in (
        jwt.encode({"sub": "x", "tv": 0, "exp": 9999999999}, "k" * 40, algorithm="HS256"),
        jwt.encode({"sub": "x", "tv": 0, "exp": 9999999999}, None, algorithm="none"),
    ):
        r = client.get(f"{API}/models", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401


def test_login_is_rate_limited(client):
    codes = [
        client.post(f"{API}/auth/login", data={"username": "a@b.co", "password": "x"}).status_code
        for _ in range(12)
    ]
    assert codes[0] == 401 and codes[-1] == 429


def test_validation_errors_do_not_echo_input(admin):
    r = admin.post(f"{API}/users", json={"email": "bad", "password": "short-pw", "role": "admin"})
    assert r.status_code == 422 and "short-pw" not in r.text


def test_missing_secret_stops_startup(monkeypatch):
    from pydantic import ValidationError

    from modelpulse.config import Settings

    monkeypatch.delenv("MODELPULSE_SECRET_KEY")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
