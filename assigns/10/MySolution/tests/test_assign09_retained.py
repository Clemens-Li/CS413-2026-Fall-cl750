from __future__ import annotations

from conftest import origin_headers
from test_assign10 import bootstrap, register, login


def authenticated(client, username="user"):
    password = "A sufficiently long password"
    register(client, username, password)
    _, token = login(client, username, password)
    return password, token


def test_etag_duplicate_stale_pagination_and_cases(client):
    _, token = authenticated(client)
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
