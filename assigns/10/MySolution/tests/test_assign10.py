from __future__ import annotations

import secrets
import sqlite3
from http.cookies import SimpleCookie

import pytest

from conftest import origin_headers
from dbservice import create_app
from dbservice.store import SQLiteStore
from tools.backup_restore import backup, integrity, restore


def bootstrap(client):
    response = client.get("/api/v1/auth/csrf", headers=origin_headers())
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


def login_remote(client, username, password, remote_addr):
    token = bootstrap(client)
    response = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password},
        headers=origin_headers(token), environ_base={"REMOTE_ADDR": remote_addr},
    )
    return response, response.get_json().get("csrfToken") if response.status_code == 200 else None


def raw_cookie(response, name):
    cookie = SimpleCookie()
    cookie.load(response.headers["Set-Cookie"])
    return cookie[name].value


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
    assert register(client, "long", "x" * 256).status_code == 201
    assert register(client, "too-long", "x" * 257).status_code == 400

    decomposed = "Cafe\u0301 passwords!"
    assert register(client, "nfc", decomposed).status_code == 201
    response, _ = login(client, "nfc", "Caf\u00e9 passwords!")
    assert response.status_code == 200


def test_generic_wrong_and_unknown_login(client):
    password = "Another valid password"
    register(client, "known", password)
    wrong, _ = login(client, "known", "wrong but long enough")
    unknown, _ = login(client, "unknown", "wrong but long enough")
    assert wrong.json == unknown.json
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


def test_password_change_revokes_other_active_session(app):
    password = "Other active session password"
    current = app.test_client()
    other = app.test_client()
    register(current, "other-session", password)
    _, current_token = login(current, "other-session", password)
    _, other_token = login(other, "other-session", password)
    assert other_token
    response = current.put(
        "/api/v1/auth/password",
        json={"currentPassword": password, "newPassword": "Changed other session password"},
        headers=origin_headers(current_token),
    )
    assert response.status_code == 200
    assert current.get("/api/v1/auth/me").status_code == 200
    assert other.get("/api/v1/auth/me").status_code == 401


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

    restarted_app = create_app(database=str(tmp_path / "test.sqlite3"))
    restarted_app.config.update(TESTING=True)
    restarted = restarted_app.test_client()
    restarted.set_cookie("lambda-session", client.get_cookie("lambda-session").value)
    assert restarted.get("/api/v1/auth/me").status_code == 200
    restarted.delete_cookie("lambda-session")
    assert restarted.get("/api/v1/auth/me").status_code == 401
    _, token = login(restarted, "durable", password)
    record_id = created.get_json()["program"]["id"]
    assert restarted.get(f"/api/v1/programs/{record_id}", headers=origin_headers()).status_code == 200


def test_bootstrap_requires_origin_and_csrf_context_is_session_bound(client):
    assert client.get("/api/v1/auth/csrf").status_code == 403
    password = "Context binding password"
    register(client, "context", password)
    old_context = bootstrap(client)
    response, session_token = login(client, "context", password)
    assert response.status_code == 200
    assert client.post(
        "/api/v1/programs", json={"name": "old", "source": "1"},
        headers=origin_headers(old_context),
    ).status_code == 403
    assert client.post(
        "/api/v1/programs", json={"name": "new", "source": "1"},
        headers=origin_headers(session_token),
    ).status_code == 201


def test_malformed_verifier_and_malformed_session_fail_closed(app, client):
    password = "Malformed verifier password"
    register(client, "malformed", password)
    database = app.extensions["database_store"].database
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE accounts SET password_verifier='not-an-argon2-verifier' WHERE username_normalized='malformed'"
    )
    connection.commit()
    connection.close()
    response, _ = login(client, "malformed", password)
    assert response.status_code == 401

    register(client, "session", password)
    response, _ = login(client, "session", password)
    assert response.status_code == 200
    session_id = raw_cookie(response, "lambda-session")
    connection = sqlite3.connect(database)
    verifier = app.extensions["auth"].verifier_hash(session_id)
    connection.execute("UPDATE sessions SET expires_at='malformed' WHERE verifier=?", (verifier,))
    connection.commit()
    connection.close()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_session_rotation_expiry_and_revocation(client):
    password = "Session rotation password"
    register(client, "rotation", password)
    first, _ = login(client, "rotation", password)
    old_cookie = raw_cookie(first, "lambda-session")
    second, _ = login(client, "rotation", password)
    assert second.status_code == 200
    assert raw_cookie(second, "lambda-session") != old_cookie
    client.set_cookie("lambda-session", old_cookie)
    assert client.get("/api/v1/auth/me").status_code == 401

    client.set_cookie("lambda-session", raw_cookie(second, "lambda-session"))
    assert client.get("/api/v1/auth/me").status_code == 200
    connection = sqlite3.connect(client.application.extensions["database_store"].database)
    verifier = client.application.extensions["auth"].verifier_hash(raw_cookie(second, "lambda-session"))
    connection.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00Z' WHERE verifier=?", (verifier,))
    connection.commit()
    assert client.get("/api/v1/auth/me").status_code == 401
    connection.execute(
        "UPDATE sessions SET expires_at='2099-01-01T00:00:00Z',revoked=1 WHERE verifier=?", (verifier,)
    )
    connection.commit()
    connection.close()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_account_oriented_login_and_registration_throttles(client):
    password = "Throttle account password"
    register(client, "throttle", password)
    wrong1, _ = login_remote(client, "throttle", "wrong password", "10.0.0.1")
    wrong2, _ = login_remote(client, "throttle", "wrong password", "10.0.0.2")
    assert wrong1.status_code == wrong2.status_code == 401
    valid, _ = login_remote(client, "throttle", password, "10.0.0.3")
    assert valid.status_code == 429

    register(client, "register-throttle", password)
    duplicate1 = client.post(
        "/api/v1/auth/register", json={"username": "register-throttle", "password": password},
        headers=origin_headers(bootstrap(client)), environ_base={"REMOTE_ADDR": "10.0.1.1"},
    )
    duplicate2 = client.post(
        "/api/v1/auth/register", json={"username": "register-throttle", "password": password},
        headers=origin_headers(bootstrap(client)), environ_base={"REMOTE_ADDR": "10.0.1.2"},
    )
    assert duplicate1.status_code == duplicate2.status_code == 201
    duplicate3 = client.post(
        "/api/v1/auth/register", json={"username": "register-throttle", "password": password},
        headers=origin_headers(bootstrap(client)), environ_base={"REMOTE_ADDR": "10.0.1.3"},
    )
    assert duplicate3.status_code == 429


def test_password_change_account_throttle(client):
    password = "Password change throttle"
    register(client, "password-throttle", password)
    _, token = login(client, "password-throttle", password)
    for remote in ("10.1.0.1", "10.1.0.2"):
        response = client.put(
            "/api/v1/auth/password",
            json={"currentPassword": "wrong password", "newPassword": "A new password with length"},
            headers=origin_headers(token), environ_base={"REMOTE_ADDR": remote},
        )
        assert response.status_code == 401
    response = client.put(
        "/api/v1/auth/password",
        json={"currentPassword": password, "newPassword": "A new password with length"},
        headers=origin_headers(token), environ_base={"REMOTE_ADDR": "10.1.0.3"},
    )
    assert response.status_code == 429


def test_cursor_is_account_and_kind_bound(client):
    password = "Cursor isolation password"
    register(client, "cursor-owner", password)
    _, token = login(client, "cursor-owner", password)
    headers = origin_headers(token)
    for name in ("p1", "p2"):
        assert client.post(
            "/api/v1/programs", json={"name": name, "source": "1"}, headers=headers
        ).status_code == 201
    program_page = client.get("/api/v1/programs?limit=1", headers=headers)
    program_cursor = program_page.get_json()["next_cursor"]
    assert program_cursor
    assert client.get(
        f"/api/v1/collections?limit=1&cursor={program_cursor}", headers=headers
    ).status_code == 400

    register(client, "cursor-other", password)
    _, other_token = login(client, "cursor-other", password)
    assert client.get(
        f"/api/v1/programs?limit=1&cursor={program_cursor}", headers=origin_headers(other_token)
    ).status_code == 400


def test_transaction_injection_rolls_back_complete_mutation(client, monkeypatch):
    password = "Transaction injection password"
    register(client, "transaction", password)
    _, token = login(client, "transaction", password)
    headers = origin_headers(token)
    row = client.post("/api/v1/collections", json={"name": "checks"}, headers=headers).json["collection"]
    service = client.application.extensions["database_service"]
    touched = service._touch_collection
    observed = []

    def interrupt(connection, collection_id):
        touched(connection, collection_id)
        observed.append(connection.execute("SELECT count(*) FROM cases").fetchone()[0])
        raise RuntimeError("simulated interruption before case transaction commit")

    monkeypatch.setattr(service, "_touch_collection", interrupt)
    path = f"/api/v1/collections/{row['id']}"
    case = {"name": "example", "source": "42", "expected": {"kind": "value", "value": "42"}}
    assert client.post(path + "/cases", json=case, headers=headers | {"If-Match": '"1"'}).status_code == 500
    assert observed == [1]
    database = client.application.extensions["database_store"].database
    assert integrity(database) == ["ok"]
    restarted = create_app(database=database).test_client()
    restarted.set_cookie("lambda-session", client.get_cookie("lambda-session").value)
    assert restarted.get(path).json["collection"] == row


def test_https_cookie_flags(monkeypatch, tmp_path):
    monkeypatch.setenv("LAMBDA_SECURE_COOKIES", "1")
    app = create_app(database=str(tmp_path / "secure.sqlite3"))
    client = app.test_client()
    password = "Secure cookie password"
    register(client, "secure", password)
    response, _ = login(client, "secure", password)
    cookie = response.headers["Set-Cookie"]
    assert "__Host-lambda-session" in cookie
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/"


def test_backup_restore_and_integrity(tmp_path):
    live = tmp_path / "live.sqlite3"
    backup_file = tmp_path / "outside" / "backup.sqlite3"
    restored = tmp_path / "restored.sqlite3"
    store = SQLiteStore(live)
    with store.transaction() as connection:
        connection.execute(
            "INSERT INTO accounts(id,username,username_normalized,password_verifier,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)",
            ("account-id", "backup", "backup", "verifier", "now", "now"),
        )
    backup(str(live), str(backup_file))
    assert integrity(str(backup_file)) == ["ok"]
    restore(str(backup_file), str(restored))
    assert integrity(str(restored)) == ["ok"]
    connection = sqlite3.connect(restored)
    assert connection.execute(
        "SELECT username FROM accounts WHERE id='account-id'"
    ).fetchone()[0] == "backup"
    connection.close()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v1/programs"),
    ("GET", "/api/v1/programs/unknown"),
    ("PUT", "/api/v1/programs/unknown"),
    ("DELETE", "/api/v1/programs/unknown"),
    ("POST", "/api/v1/programs"),
    ("GET", "/api/v1/collections"),
    ("GET", "/api/v1/collections/unknown"),
    ("PUT", "/api/v1/collections/unknown"),
    ("DELETE", "/api/v1/collections/unknown"),
    ("POST", "/api/v1/collections"),
    ("POST", "/api/v1/collections/unknown/cases"),
    ("PUT", "/api/v1/collections/unknown/cases/unknown"),
    ("DELETE", "/api/v1/collections/unknown/cases/unknown"),
])
def test_every_library_route_requires_session(client, method, path):
    response = client.open(path, method=method, json={})
    assert response.status_code == 401


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/programs"),
    ("PUT", "/api/v1/programs/unknown"),
    ("DELETE", "/api/v1/programs/unknown"),
    ("POST", "/api/v1/collections"),
    ("PUT", "/api/v1/collections/unknown"),
    ("DELETE", "/api/v1/collections/unknown"),
    ("POST", "/api/v1/collections/unknown/cases"),
    ("PUT", "/api/v1/collections/unknown/cases/unknown"),
    ("DELETE", "/api/v1/collections/unknown/cases/unknown"),
])
def test_every_library_mutation_requires_csrf(client, method, path):
    password = "Every mutation csrf password"
    register(client, "csrf-routes", password)
    _, token = login(client, "csrf-routes", password)
    assert token
    response = client.open(path, method=method, json={}, headers=origin_headers())
    assert response.status_code == 403
    for headers in (origin_headers("invalid"), {"X-CSRF-Token": token},
                    {"Origin": "https://other.example", "X-CSRF-Token": token}):
        assert client.open(path, method=method, json={}, headers=headers).status_code == 403


def test_reload_session_and_exact_bootstrap_referrer(client):
    password = "A password for browser reload"
    register(client, "reload", password)
    _, first = login(client, "reload", password)
    for referer in ("https://elsewhere.example/", "http://127.0.0.1:5001/"):
        assert client.get("/api/v1/auth/csrf", headers={"Referer": referer}).status_code == 403
    assert client.get("/api/v1/auth/csrf", headers={"Referer": "http://[bad"}).status_code == 403
    reload = client.get("/api/v1/auth/csrf", headers={"Referer": "http://127.0.0.1:5000/signin"})
    assert reload.status_code == 200 and reload.cache_control.no_store
    for name, token in (("first", first), ("reload", reload.json["csrfToken"])):
        assert client.post("/api/v1/programs", json={"name": name, "source": "42"},
                           headers=origin_headers(token)).status_code == 201


def test_restore_discards_sessions_and_preserves_program(client, tmp_path):
    password = "A password for restored data"
    register(client, "restore", password)
    _, token = login(client, "restore", password)
    cookie = client.get_cookie("lambda-session").value
    program = client.post("/api/v1/programs", json={"name": "saved", "source": "42"},
                          headers=origin_headers(token)).json["program"]
    live = client.application.extensions["database_store"].database
    saved, recovered = tmp_path / "backup.db", tmp_path / "restored.db"
    backup(live, saved)
    with sqlite3.connect(saved) as connection:
        assert connection.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
    assert client.post("/api/v1/auth/logout", headers=origin_headers(token)).status_code == 200
    restore(saved, recovered)
    restored = create_app(database=str(recovered)).test_client()
    restored.set_cookie("lambda-session", cookie)
    assert restored.get("/api/v1/auth/me").status_code == 401
    assert login(restored, "restore", password)[0].status_code == 200
    assert restored.get(f"/api/v1/programs/{program['id']}").json["program"] == program

def sign_in(client, name="reader"):
    password = secrets.token_urlsafe(24)
    assert register(client, name, password).status_code == 201
    response, token = login(client, name, password)
    assert response.status_code == 200
    return password, origin_headers(token)


def test_username_boundaries_and_context_blocklist(client):
    password = secrets.token_urlsafe(24)
    for invalid in ("ab", "-abc", "_abc", "f oo", "a" * 33, "naïve", 5):
        assert register(client, invalid, password).status_code == 400
    assert register(client, "blocked", "CS413-LAMBDA-STUDIO").json["error"]["code"] == "password_blocklisted"
    name = "1" + "a" * 31
    good = register(client, name, "x" * 15)
    duplicate = register(client, " " + name.upper() + " ", password)
    assert good.status_code == duplicate.status_code == 201 and good.json == duplicate.json
    assert login(client, name, "x" * 15)[0].status_code == 200
    assert login(client, name, password)[0].status_code == 401


def test_auth_writes_check_token_and_origin(client):
    def reject(method, action, token):
        for headers in (origin_headers(), origin_headers("bad"), {"X-CSRF-Token": token},
                        {"Origin": "https://elsewhere.example", "X-CSRF-Token": token}):
            response = client.open("/api/v1/auth/" + action, method=method, json={}, headers=headers)
            assert response.status_code == 403 and response.json["error"]["code"] == "csrf_validation_failed"

    for action in ("register", "login"):
        reject("POST", action, bootstrap(client))
    assert client.post("/api/v1/auth/logout").status_code == 401
    assert client.put("/api/v1/auth/password").status_code == 401
    _, headers = sign_in(client)
    reject("POST", "logout", headers["X-CSRF-Token"])
    reject("PUT", "password", headers["X-CSRF-Token"])
    assert client.get("/api/v1/auth/me").status_code == 200


def test_timed_csrf_and_bounded_throttle(app, client, monkeypatch):
    from itsdangerous import TimestampSigner
    now = [1000]
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: now[0])
    app.extensions["auth"].throttle.clock = lambda: now[0]
    token = bootstrap(client)
    now[0] += 601
    assert client.post("/api/v1/auth/register", json={}, headers=origin_headers(token)).status_code == 403
    password, headers = sign_in(client)
    now[0] += 601
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 403
    assert client.post("/api/v1/auth/logout", headers=origin_headers(bootstrap(client))).status_code == 200
    for _ in range(2):
        assert login(client, "reader", secrets.token_urlsafe(24))[0].status_code == 401
    for name in ("reader", "another"):
        response, _ = login(client, name, password)
        assert response.status_code == 429 and response.headers["Retry-After"] == "2"
    now[0] += 1
    assert login(client, "reader", password)[0].headers["Retry-After"] == "1"
    now[0] += 1
    assert login(client, "reader", password)[0].status_code == 200


def test_malformed_cookie_absolute_expiry_and_logout_replay(app, client):
    client.set_cookie("lambda-session", "not-a-real-cookie")
    assert client.get("/api/v1/auth/me").status_code == 401
    password, headers = sign_in(client)
    cookie = client.get_cookie("lambda-session").value
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    client.set_cookie("lambda-session", cookie)
    assert client.get("/api/v1/auth/me").status_code == 401
    for deadline in ("2000-01-01T00:00:00Z", "2099-01-01T00:00:00"):
        assert login(client, "reader", password)[0].status_code == 200
        with app.extensions["database_store"].transaction() as db:
            db.execute("UPDATE sessions SET absolute_expires_at=?", (deadline,))
        assert client.get("/api/v1/auth/me").status_code == 401


def test_no_secret_echo_or_log(app, client, caplog, monkeypatch):
    password, headers = sign_in(client)
    cookie = client.get_cookie("lambda-session").value
    with app.extensions["database_store"].connect() as db:
        verifier = db.execute("SELECT password_verifier FROM accounts").fetchone()[0]
        session = db.execute("SELECT * FROM sessions").fetchone()
        assert cookie not in tuple(session)
    secrets_to_check = (cookie, password, verifier, headers["X-CSRF-Token"])
    me = client.get("/api/v1/auth/me")
    assert set(me.json["user"]) == {"id", "username"} and me.cache_control.no_store

    def fail(*args):
        raise RuntimeError(" ".join(secrets_to_check))

    monkeypatch.setattr(app.extensions["database_service"], "create_program", fail)
    error = client.post("/api/v1/programs", headers=headers, json={"name": "blocked", "source": "42"})
    assert error.status_code == 500
    for value in secrets_to_check:
        assert value not in caplog.text + me.text + error.text
    assert "Traceback" not in error.text


def test_reads_including_head_never_delete_or_edit(client):
    _, headers = sign_in(client)
    for kind, fields in (("program", {"source": "1"}), ("collection", {})):
        root = "/api/v1/" + kind + "s"
        row = client.post(root, json={"name": "one", **fields}, headers=headers).json[kind]
        path = root + "/" + row["id"]
        for method in ("GET", "HEAD"):
            response = client.open(path, method=method, headers={"If-Match": '"1"'})
            assert response.status_code == 200 and response.headers["ETag"] == '"1"'
        assert client.get(path).json[kind] == row
        assert client.get(root).json == {"items": [row], "next_cursor": None}
        assert client.get(path + "?owner_id=other").status_code == 400


def test_foreign_records_match_missing_on_all_writes_and_reads(app):
    first, second = app.test_client(), app.test_client()
    _, a = sign_in(first, "first")
    _, b = sign_in(second, "second")
    program = {"name": "same", "source": "42"}
    collection = {"name": "same"}
    case = dict(program, expected={"kind": "value", "value": "42"})
    roots = ["/api/v1/programs", "/api/v1/collections"]
    pid = first.post(roots[0], headers=a, json=program).json["program"]["id"]
    cid = first.post(roots[1], headers=a, json=collection).json["collection"]["id"]
    original = first.post(f"{roots[1]}/{cid}/cases", headers=a | {"If-Match": '"1"'}, json=case).json
    kid = original["collection"]["cases"][0]["id"]
    for root, fields in zip(roots, (program, collection)):
        assert second.get(root).json["items"] == []
        assert second.post(root, headers=b, json=fields).status_code == 201
    for path, methods, fields in (
        (f"{roots[0]}/{pid}", ["GET", "PUT", "DELETE"], program),
        (f"{roots[1]}/{cid}", ["GET", "PUT", "DELETE"], collection),
        (f"{roots[1]}/{cid}/cases", ["POST"], case),
        (f"{roots[1]}/{cid}/cases/{kid}", ["PUT", "DELETE"], case),
    ):
        missing = path.replace(pid, "missing").replace(cid, "missing")
        for method in methods:
            actual, unknown = [second.open(url, method=method, json=fields, headers=b) for url in (path, missing)]
            assert actual.status_code == unknown.status_code == 404
            assert actual.json == unknown.json and "ETag" not in actual.headers
    assert first.get(f"{roots[1]}/{cid}").json == original
    assert first.get(f"{roots[0]}/{pid}").status_code == 200


def test_case_order_revision_and_independent_snapshot(client):
    _, headers = sign_in(client)
    program = {"name": "saved", "source": "42"}
    p = client.post("/api/v1/programs", json=program, headers=headers).json["program"]
    c = client.post("/api/v1/collections", json={"name": "tests"}, headers=headers).json["collection"]
    path = "/api/v1/collections/" + c["id"]
    payload = dict(program, expected={"kind": "value", "value": "42"})
    for i, name in enumerate(("A", "B", "C"), 1):
        response = client.post(path + "/cases", json=dict(payload, name=name),
                               headers=headers | {"If-Match": f'"{i}"'})
        assert response.status_code == 201 and response.headers["ETag"] == f'"{i+1}"'
    cases = response.json["collection"]["cases"]
    assert client.delete("/api/v1/programs/" + p["id"], headers=headers | {"If-Match": '"1"'}).status_code == 204
    assert client.get(path).json["collection"]["cases"] == cases
    case_path = path + "/cases/" + cases[1]["id"]
    for bad in ({"kind": "value", "value": "42", "category": "syntax"}, {"kind": "error", "category": "other"}):
        assert client.put(case_path, json=dict(payload, expected=bad), headers=headers | {"If-Match": '"4"'}).status_code == 400
    edited = client.put(case_path, json=dict(payload, name="edited"), headers=headers | {"If-Match": '"4"'})
    assert edited.json["collection"]["cases"] == [cases[0], dict(cases[1], name="edited"), cases[2]]
    stale = client.delete(case_path, headers=headers | {"If-Match": '"4"'})
    assert stale.status_code == 409 and stale.json["error"]["current_revision"] == 5
    assert client.get(path).json == edited.json
    deleted = client.delete(case_path, headers=headers | {"If-Match": '"5"'})
    assert deleted.headers["ETag"] == '"6"' and deleted.json["collection"]["cases"] == [cases[0], cases[2]]


def test_cursor_expires_on_restart_while_session_survives(app, client):
    _, headers = sign_in(client)
    for name in ("one", "two"):
        client.post("/api/v1/collections", headers=headers, json={"name": name})
    cursor = client.get("/api/v1/collections?limit=1").json["next_cursor"]
    assert cursor
    restarted = create_app(database=app.extensions["database_store"].database).test_client()
    restarted.set_cookie("lambda-session", client.get_cookie("lambda-session").value)
    assert restarted.get("/api/v1/collections?cursor=" + cursor).status_code == 400
    assert len(restarted.get("/api/v1/collections").json["items"]) == 2


def test_bad_backup_cannot_replace_live_database(app, client, tmp_path):
    _, headers = sign_in(client)
    row = client.post("/api/v1/collections", json={"name": "keep"}, headers=headers).json["collection"]
    bad = tmp_path / "unrelated.sqlite3"
    with sqlite3.connect(bad) as db:
        db.execute("CREATE TABLE unrelated(id INTEGER)")
    from tools.backup_restore import RestoreError
    with pytest.raises(RestoreError):
        restore(bad, app.extensions["database_store"].database)
    assert client.get("/api/v1/collections/" + row["id"]).json["collection"] == row


def test_mounted_rpc_trace_and_errors(client):
    def rpc(method, **params):
        reply = client.post("/rpc", json={"jsonrpc": "2.0", "method": method, "params": params, "id": "trace"})
        assert reply.status_code == 200 and reply.json["id"] == "trace"
        return reply.json

    source = "let f : sint -> sint = lam (x: sint) => x + 1 in f(41) end"
    assert rpc("lambda.interpret", source=source)["result"] == {"type": "sint", "value": "42"}
    assert rpc("lambda.typecheck", source="missing")["error"]["code"] == -32011
    assert rpc("lambda.typecheck", source="if then")["error"]["code"] == -32010
    assert rpc("lambda.typecheck", source="x" * 65537)["error"]["code"] == -32602
    for target in ("python", "javascript"):
        assert "_v3 = (_v1 + _v2)" in rpc("lambda.compile", source="20 + 22", target=target)["result"]["code"]
