from __future__ import annotations

import threading

import pytest

from conftest import origin_headers
from dbservice import service as service_module
from dbservice.validation import MAX_SOURCE_CHARS
from test_assign10 import raw_cookie, register, login


def authenticated(client, username="user"):
    password = "A sufficiently long password"
    register(client, username, password)
    response, token = login(client, username, password)
    return password, token, raw_cookie(response, "lambda-session")


def test_etag_duplicate_stale_pagination_and_cases(client):
    _, token, _ = authenticated(client)
    h = origin_headers(token)
    first = client.post("/api/v1/programs", json={"name": "one", "source": "1"}, headers=h)
    second = client.post("/api/v1/programs", json={"name": "two", "source": "2"}, headers=h)
    assert first.status_code == second.status_code == 201
    row = first.get_json()["program"]
    stale = client.put(
        f"/api/v1/programs/{row['id']}", json={"name": "changed", "source": "3"},
        headers=h | {"If-Match": '"0"'},
    )
    assert stale.status_code == 409
    duplicate = client.put(
        f"/api/v1/programs/{row['id']}", json={"name": "two", "source": "3"},
        headers=h | {"If-Match": '"1"'},
    )
    assert duplicate.status_code == 409

    page1 = client.get("/api/v1/programs?limit=1", headers=h)
    assert page1.status_code == 200 and page1.get_json()["next_cursor"]
    cursor = page1.get_json()["next_cursor"]
    page2 = client.get(f"/api/v1/programs?limit=1&cursor={cursor}", headers=h)
    assert page2.status_code == 200

    collection = client.post(
        "/api/v1/collections", json={"name": "checks", "description": ""},
        headers=h,
    )
    assert collection.status_code == 201
    collection_row = collection.get_json()["collection"]
    case = client.post(
        f"/api/v1/collections/{collection_row['id']}/cases",
        json={"name": "sum", "source": "1 + 2", "expected": {"kind": "value", "value": "3"}},
        headers=h | {"If-Match": '"1"'},
    )
    assert case.status_code == 201
    assert len(case.get_json()["collection"]["cases"]) == 1


@pytest.mark.parametrize("payload", [
    {},
    {"name": "ok"},
    {"name": 7, "source": "1"},
    {"name": "  ", "source": "1"},
    {"name": "n", "source": ""},
    {"name": "n", "source": "1", "extra": True},
])
def test_invalid_program_payloads(client, payload):
    _, token, _ = authenticated(client)
    response = client.post("/api/v1/programs", json=payload, headers=origin_headers(token))
    assert response.status_code == 400


def test_size_limits_preconditions_and_no_partial_duplicate_update(client):
    _, token, _ = authenticated(client)
    headers = origin_headers(token)
    oversized = client.post(
        "/api/v1/programs",
        json={"name": "large", "source": "x" * (MAX_SOURCE_CHARS + 1)},
        headers=headers,
    )
    assert oversized.status_code == 413
    first = client.post(
        "/api/v1/programs", json={"name": "one", "source": "1"}, headers=headers
    ).get_json()["program"]
    second = client.post(
        "/api/v1/programs", json={"name": "two", "source": "2"}, headers=headers
    ).get_json()["program"]
    missing = client.put(
        f"/api/v1/programs/{second['id']}", json={"name": "changed", "source": "9"},
        headers=headers,
    )
    assert missing.status_code == 428
    duplicate = client.put(
        f"/api/v1/programs/{second['id']}", json={"name": "one", "source": "9"},
        headers=headers | {"If-Match": '"1"'},
    )
    assert duplicate.status_code == 409
    current = client.get(f"/api/v1/programs/{second['id']}", headers=headers).get_json()["program"]
    assert current == second
    assert client.get(f"/api/v1/programs/{first['id']}", headers=headers).get_json()["program"] == first


def test_list_snapshot_survives_update_delete_and_create(client):
    _, token, _ = authenticated(client)
    headers = origin_headers(token)
    rows = []
    for index in range(3):
        response = client.post(
            "/api/v1/programs", json={"name": f"p{index}", "source": str(index)}, headers=headers
        )
        rows.append(response.get_json()["program"])
    ordered = sorted(rows, key=lambda row: row["id"])
    first = client.get("/api/v1/programs?limit=1", headers=headers).get_json()
    cursor = first["next_cursor"]
    client.put(
        f"/api/v1/programs/{ordered[1]['id']}",
        json={"name": "changed", "source": "99"},
        headers=headers | {"If-Match": '"1"'},
    )
    client.delete(
        f"/api/v1/programs/{ordered[2]['id']}",
        headers=headers | {"If-Match": '"1"'},
    )
    client.post(
        "/api/v1/programs", json={"name": "late", "source": "4"}, headers=headers
    )
    second = client.get(
        f"/api/v1/programs?limit=1&cursor={cursor}", headers=headers
    ).get_json()
    third = client.get(
        f"/api/v1/programs?limit=1&cursor={second['next_cursor']}", headers=headers
    ).get_json()
    assert second["items"][0] == ordered[1]
    assert third["items"][0] == ordered[2]


def test_concurrent_same_revision_has_one_winner(client):
    _, token, session_cookie = authenticated(client)
    row = client.post(
        "/api/v1/programs", json={"name": "race", "source": "1"},
        headers=origin_headers(token),
    ).get_json()["program"]
    barrier = threading.Barrier(2)
    results = []

    def update(name):
        with client.application.test_client() as thread_client:
            thread_client.set_cookie("lambda-session", session_cookie)
            barrier.wait()
            response = thread_client.put(
                f"/api/v1/programs/{row['id']}",
                json={"name": name, "source": name},
                headers=origin_headers(token) | {"If-Match": '"1"'},
            )
            results.append(response.status_code)

    workers = [threading.Thread(target=update, args=(f"winner-{index}",)) for index in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert sorted(results) == [200, 409]
    current = client.get(f"/api/v1/programs/{row['id']}", headers=origin_headers()).get_json()["program"]
    assert current["revision"] == 2


def test_collection_and_total_capacity_limits(client, monkeypatch):
    _, token, _ = authenticated(client)
    headers = origin_headers(token)
    monkeypatch.setattr(service_module, "MAX_CASES_PER_COLLECTION", 1)
    collection = client.post(
        "/api/v1/collections", json={"name": "capacity"}, headers=headers
    ).get_json()["collection"]
    case = {"name": "only", "source": "1", "expected": {"kind": "value", "value": "1"}}
    assert client.post(
        f"/api/v1/collections/{collection['id']}/cases",
        json=case, headers=headers | {"If-Match": '"1"'},
    ).status_code == 201
    second = client.post(
        f"/api/v1/collections/{collection['id']}/cases",
        json={**case, "name": "second"},
        headers=headers | {"If-Match": '"2"'},
    )
    assert second.status_code == 409

    monkeypatch.setattr(service_module, "MAX_TOTAL_RECORDS", 1)
    assert client.post(
        "/api/v1/programs", json={"name": "blocked", "source": "1"}, headers=headers
    ).status_code == 409
