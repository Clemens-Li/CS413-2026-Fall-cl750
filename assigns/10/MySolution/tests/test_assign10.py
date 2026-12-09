from __future__ import annotations

import sqlite3

from conftest import origin_headers


def bootstrap(client):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    return response.get_json()["csrfToken"]


def register(client, username, password):
    token = bootstrap(client)
    return client.post(
        "/api/v1/auth/register", json={"username": username, "password": password},
        headers=origin_headers(token),
    )


def login(client, username, password):
    token = bootstrap(client)
    response = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password},
        headers=origin_headers(token),
    )
    return response, response.get_json().get("csrfToken") if response.status_code == 200 else None


def test_registration_login_me_logout(client):
    password = "Correct horse battery staple!"
    assert register(client, "  Alice  ", password).status_code == 201
    response, token = login(client, "alice", password)
    assert response.status_code == 200
    assert token and "lambda-session" in response.headers["Set-Cookie"]
    assert client.get("/api/v1/auth/me").status_code == 200
    assert "password_verifier" not in client.get("/api/v1/auth/me").get_data(as_text=True)
    assert client.post("/api/v1/auth/logout", headers=origin_headers(token)).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_password_validation_normalization_and_duplicate(client):
    short = register(client, "short", "too short")
    assert short.status_code == 400
    blocklisted = register(client, "blocked", "password123")
    assert blocklisted.status_code == 400
    password = "Unicode \u2603 password"
    assert len(password) >= 15
    assert register(client, "Bob", password).status_code == 201
    duplicate = register(client, " bob ", password)
    assert duplicate.status_code == 201


def test_generic_wrong_and_unknown_login(client):
    password = "Another valid password"
    register(client, "known", password)
    wrong, _ = login(client, "known", "wrong password")
    unknown, _ = login(client, "unknown", "wrong password")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json()["error"]["code"] == unknown.get_json()["error"]["code"]


def test_sessions_csrf_origin_and_library_auth(client):
    password = "Library password value"
    register(client, "owner", password)
    _, token = login(client, "owner", password)
    assert client.post("/api/v1/programs", json={"name": "x", "source": "1"}).status_code == 403
    assert client.post(
        "/api/v1/programs", json={"name": "x", "source": "1"},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": token},
    ).status_code == 403
    created = client.post(
        "/api/v1/programs", json={"name": "x", "source": "1"},
        headers=origin_headers(token),
    )
    assert created.status_code == 201
    assert "owner_id" not in created.get_json()["program"]
    assert client.get("/api/v1/programs").status_code == 200


def test_user_isolation_cross_account(client):
    password = "Per account password"
    register(client, "first", password)
    _, first_token = login(client, "first", password)
    created = client.post(
        "/api/v1/programs", json={"name": "private", "source": "1"},
        headers=origin_headers(first_token),
    )
    program_id = created.get_json()["program"]["id"]
    register(client, "second", password)
    _, second_token = login(client, "second", password)
    assert client.get("/api/v1/programs").get_json()["items"] == []
    assert client.get(f"/api/v1/programs/{program_id}").status_code == 404
    stale = client.put(
        f"/api/v1/programs/{program_id}",
        json={"name": "stolen", "source": "2"}, headers=origin_headers(second_token) | {"If-Match": '"1"'},
    )
    assert stale.status_code == 404


def test_password_change_revokes_old_and_rotates_session(client):
    old_password = "Old password with enough"
    new_password = "New password with plenty"
    register(client, "changer", old_password)
    _, old_token = login(client, "changer", old_password)
    response = client.put(
        "/api/v1/auth/password",
        json={"currentPassword": old_password, "newPassword": new_password},
        headers=origin_headers(old_token),
    )
    assert response.status_code == 200
    new_token = response.get_json()["csrfToken"]
    assert new_token != old_token
    assert client.get("/api/v1/auth/me").status_code == 200
    new_login, _ = login(client, "changer", new_password)
    assert new_login.status_code == 200
    assert "lambda-session" in new_login.headers["Set-Cookie"]
    old_login, _ = login(client, "changer", old_password)
    assert old_login.status_code == 401


def test_durable_restart_and_verifier_database_storage(app, tmp_path):
    client = app.test_client()
    password = "Durable password account"
    register(client, "durable", password)
    _, token = login(client, "durable", password)
    created = client.post(
        "/api/v1/programs", json={"name": "saved", "source": "42"},
        headers=origin_headers(token),
    )
    assert created.status_code == 201
    database = tmp_path / "test.sqlite3"
    connection = sqlite3.connect(database)
    row = connection.execute("SELECT password_verifier FROM accounts WHERE username_normalized='durable'").fetchone()
    assert row and "$argon2id$" in row[0]
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    connection.close()

    restarted = app.test_client()
    assert restarted.get("/api/v1/auth/me").status_code == 401
    _, token = login(restarted, "durable", password)
    record_id = created.get_json()["program"]["id"]
    assert restarted.get(f"/api/v1/programs/{record_id}", headers=origin_headers()).status_code == 200
