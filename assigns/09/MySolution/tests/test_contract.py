"""Boundary conditions that matter to clients of the v1 contract."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch

from MySolution.app import create_app
from MySolution.store import InMemoryStore


PROGRAMS = "/api/v1/programs"
COLLECTIONS = "/api/v1/collections"
CASE = {"name": "Case", "source": "  1\n", "expected": {"kind": "value", "value": "1"}}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.mimetype, "application/json")
        self.assertEqual(set(response.json), {"error"})
        self.assertEqual(response.json["error"]["code"], code)
        self.assertTrue(response.json["error"]["message"])

    def create(self, path, body, headers=None):
        response = self.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status_code, 201, response.json)
        return response

    def collection_path(self, name="Collection"):
        record = self.create(COLLECTIONS, {"name": name}).json["collection"]
        return COLLECTIONS + "/" + record["id"]

    def test_transport_and_boundaries(self):
        payload = {"name": "Boundary", "source": "x" * 65536, "description": "d" * 4000}
        raw = json.dumps(payload).encode().ljust(1048576, b" ")
        response = self.client.post(PROGRAMS, data=raw, content_type="application/json; charset=utf-8")
        self.assertEqual(response.status_code, 201)
        record = response.json["program"]
        path = PROGRAMS + "/" + record["id"]
        for date in ("created_at", "updated_at"):
            self.assertEqual(datetime.fromisoformat(record[date]).utcoffset(), timedelta(0))
        self.assertEqual(record["created_at"], record["updated_at"])
        self.assertEqual(response.headers["ETag"], '"1"')
        self.assertEqual(self.client.get("/api/v1/health").mimetype, "application/json")
        self.assert_error(self.client.patch(path), 405, "invalid_request")
        self.assertIn("PUT", self.client.patch(path).allow)
        self.assert_error(self.client.get("/api/v1/no-such-route"), 404, "record_not_found")
        for query in ("limit=1&limit=2", "cursor=&limit=1", "limit=1.5", "cursor=" + "x" * 513):
            self.assert_error(self.client.get(PROGRAMS + "?" + query), 400, "invalid_request")
        self.assert_error(self.client.get(path + "?limit=1"), 400, "invalid_request")
        for wrong in (b"null", b"[]", b"42", b'{"name":NaN}', b"\xff", b"[" * 1500 + b"]" * 1500):
            self.assert_error(self.client.post(PROGRAMS, data=wrong, content_type="application/json"),
                              400, "invalid_request")
        self.assert_error(self.client.post(PROGRAMS, data="{}"), 415, "invalid_request")
        headers = {"If-Match": '"1"'}
        self.assert_error(self.client.delete(path, data=raw + b" ", headers=headers), 413, "capacity_limit")
        self.assert_error(self.client.delete(path, data="{}", headers=headers), 400, "invalid_request")
        chunked = {"wsgi.input_terminated": True, "HTTP_TRANSFER_ENCODING": "chunked", "CONTENT_LENGTH": ""}
        self.assert_error(self.client.post(PROGRAMS, data=raw + b" ", content_type="application/json",
                                          environ_overrides=chunked), 413, "capacity_limit")
        self.assertEqual(self.client.get(path).json["program"], record)
        deleted = self.client.delete(path, headers=headers)
        self.assertEqual((deleted.status_code, deleted.data, deleted.headers["ETag"]), (204, b"", '"1"'))

    def test_mutation_preconditions_and_missing_targets(self):
        p = self.create(PROGRAMS, {"name": "p", "source": "1"}).json["program"]
        pp = PROGRAMS + "/" + p["id"]
        cp = self.collection_path()
        c = self.create(cp + "/cases", CASE, {"If-Match": '"1"'}).json["collection"]
        case_path = cp + "/cases/" + c["cases"][0]["id"]
        for path, rev, methods in ((pp, 1, ("PUT", "DELETE")), (cp, 2, ("PUT", "DELETE")),
                                   (cp + "/cases", 2, ("POST",)), (case_path, 2, ("PUT", "DELETE"))):
            for method in methods:
                with self.subTest(path=path, method=method):
                    for header, status in ((None, 428), ('"99"', 409), ("1", 400), ('W/"1"', 400), ("*", 400)):
                        headers = {} if header is None else {"If-Match": header}
                        response = self.client.open(path, method=method, headers=headers)
                        if status == 400:
                            self.assert_error(response, status, "invalid_request")
                        else:
                            self.assert_error(response, status, "revision_conflict")
                            self.assertEqual(response.json["error"]["current_revision"], rev)
                            self.assertEqual(response.headers["ETag"], f'"{rev}"')
        self.assertEqual(self.client.get(pp).json["program"], p)
        self.assertEqual(self.client.get(cp).json["collection"], c)
        for path, method in ((PROGRAMS + "/unknown", "PUT"), (COLLECTIONS + "/unknown", "DELETE"),
                             (COLLECTIONS + "/unknown/cases", "POST"), (cp + "/cases/unknown", "PUT"),
                             (cp + "/cases/unknown", "DELETE")):
            for headers in ({}, {"If-Match": '"99"'}):
                self.assert_error(self.client.open(path, method=method, headers=headers), 404, "record_not_found")

    def test_preconditions_take_precedence_over_body_validation(self):
        program = self.create(PROGRAMS, {"name": "Precondition", "source": "1"}).json["program"]
        path = PROGRAMS + "/" + program["id"]

        stale_json = self.client.put(
            path,
            data=b'{"name":',
            content_type="application/json",
            headers={"If-Match": '"99"'},
        )
        self.assert_error(stale_json, 409, "revision_conflict")
        self.assertEqual(stale_json.json["error"]["current_revision"], 1)

        stale_media_type = self.client.put(
            path,
            data="not json",
            content_type="text/plain",
            headers={"If-Match": '"99"'},
        )
        self.assert_error(stale_media_type, 409, "revision_conflict")

        missing_precondition = self.client.put(
            path,
            data=b'{"name":',
            content_type="application/json",
        )
        self.assert_error(missing_precondition, 428, "revision_conflict")
        self.assertEqual(missing_precondition.json["error"]["current_revision"], 1)

        current_precondition = self.client.put(
            path,
            data=b'{"name":',
            content_type="application/json",
            headers={"If-Match": '"1"'},
        )
        self.assert_error(current_precondition, 400, "invalid_request")

        current_media_type = self.client.put(
            path,
            data="not json",
            content_type="text/plain",
            headers={"If-Match": '"1"'},
        )
        self.assert_error(current_media_type, 415, "invalid_request")

    def test_name_scopes_order_and_atomic_validation(self):
        cp = self.collection_path(" Same ")
        other = self.collection_path("Other")
        p = self.create(PROGRAMS, {"name": "  Same ", "source": CASE["source"]}).json["program"]
        self.assertEqual((p["name"], p["description"], p["source"]), ("Same", "", CASE["source"]))
        self.assert_error(self.client.post(COLLECTIONS, json={"name": "Same  "}), 409, "duplicate_name")
        self.assert_error(self.client.put(other, json={"name": " Same"}, headers={"If-Match": '"1"'}),
                          409, "duplicate_name")
        self.create(other + "/cases", dict(CASE, name="Same"), {"If-Match": '"1"'})
        for i, name in enumerate(("First", " Same ", "Third"), 1):
            added = self.create(cp + "/cases", dict(CASE, name=name), {"If-Match": f'"{i}"'})
            self.assertEqual(added.headers["ETag"], f'"{i+1}"')
        c = added.json["collection"]
        first, middle, third = c["cases"]
        self.assertEqual(middle["name"], "Same")
        tag = {"If-Match": added.headers["ETag"]}
        mid_path = cp + "/cases/" + middle["id"]
        self.assert_error(self.client.post(cp + "/cases", json=dict(CASE, name=" Same"), headers=tag),
                          409, "duplicate_name")
        self.assert_error(self.client.put(mid_path, json=dict(CASE, name="First "), headers=tag),
                          409, "duplicate_name")
        for body in ({"name": "Changed", "cases": []}, {"name": "Changed", "revision": 9}):
            self.assert_error(self.client.put(cp, json=body, headers=tag), 400, "invalid_request")
        for bad in (dict(CASE, id=middle["id"]), dict(CASE, name=4), dict(CASE, source=False),
                    dict(CASE, expected=None), dict(CASE, expected={"kind": "value", "value": 1})):
            self.assert_error(self.client.put(mid_path, json=bad, headers=tag), 400, "invalid_request")
        self.assertEqual(self.client.get(cp).json["collection"], c)
        updated = self.client.put(mid_path, json=dict(CASE, name="Renamed", description="detail"), headers=tag)
        expected = [first, dict(middle, name="Renamed", description="detail"), third]
        self.assertEqual(updated.json["collection"]["cases"], expected)
        self.assertEqual(updated.headers["ETag"], '"5"')
        deleted = self.client.delete(mid_path, headers={"If-Match": updated.headers["ETag"]})
        self.assertEqual(deleted.json["collection"]["cases"], [first, third])
        self.assertEqual(deleted.headers["ETag"], '"6"')

    def test_collection_snapshot_replay_scope_and_restart(self):
        self.assertEqual(self.client.get(COLLECTIONS).json, {"items": [], "next_cursor": None})
        for name in ("A", "B", "C", "D"):
            path = self.collection_path(name)
            self.create(path + "/cases", CASE, {"If-Match": '"1"'})
        captured = self.client.get(COLLECTIONS).json["items"]
        self.assertEqual(captured, sorted(captured, key=lambda r: (r["created_at"], r["id"])))
        first = self.client.get(COLLECTIONS + "?limit=1").json
        token = first["next_cursor"]
        self.assertEqual(first["items"], captured[:1])
        path = COLLECTIONS + "/" + captured[1]["id"]
        mid_case = path + "/cases/" + captured[1]["cases"][0]["id"]
        self.assertEqual(self.client.put(mid_case, json=dict(CASE, source="99"),
                                         headers={"If-Match": '"2"'}).status_code, 200)
        self.assertEqual(self.client.delete(COLLECTIONS + "/" + captured[2]["id"],
                                            headers={"If-Match": '"2"'}).status_code, 204)
        self.collection_path("Later")
        query = {"limit": 2, "cursor": token}
        second = self.client.get(COLLECTIONS, query_string=query).json
        self.assertEqual(second, self.client.get(COLLECTIONS, query_string=query).json)
        last = self.client.get(COLLECTIONS, query_string={"cursor": second["next_cursor"]}).json
        self.assertEqual(last["next_cursor"], None)
        self.assertEqual(first["items"] + second["items"] + last["items"], captured)
        self.assert_error(self.client.get(PROGRAMS, query_string=query), 400, "invalid_request")
        fresh = create_app().test_client()
        self.assert_error(fresh.get(COLLECTIONS, query_string=query), 400, "invalid_request")
        self.assertEqual(fresh.get(COLLECTIONS).json["items"], [])

    def test_live_capacity_and_release(self):
        cp = self.collection_path("Full")
        for i in range(500):
            r = self.create(cp + "/cases", dict(CASE, name=str(i)), {"If-Match": f'"{i+1}"'})
        headers = {"If-Match": r.headers["ETag"]}
        self.assert_error(self.client.post(cp + "/cases", json=CASE, headers=headers), 409, "capacity_limit")
        self.assertEqual(self.client.get(cp).headers["ETag"], '"501"')
        for i in range(1000):
            self.create(PROGRAMS, {"name": str(i), "source": "1"})
        self.assertEqual(len(self.client.get(PROGRAMS).json["items"]), 50)
        self.assertEqual(len(self.client.get(PROGRAMS + "?limit=100").json["items"]), 100)
        self.assert_error(self.client.post(PROGRAMS, json={"name": "extra", "source": "1"}), 409, "capacity_limit")
        for i in range(499):
            self.collection_path(str(i))
        self.assert_error(self.client.post(COLLECTIONS, json={"name": "overflow"}), 409, "capacity_limit")
        case_id = r.json["collection"]["cases"][0]["id"]
        removed = self.client.delete(cp + "/cases/" + case_id, headers=headers)
        self.assertEqual(removed.headers["ETag"], '"502"')
        self.collection_path("one slot")
        self.assert_error(self.client.post(COLLECTIONS, json={"name": "overflow"}), 409, "capacity_limit")
        self.assertEqual(self.client.delete(cp, headers={"If-Match": '"502"'}).status_code, 204)
        for i in range(500):
            self.collection_path("replacement " + str(i))
        self.assert_error(self.client.post(COLLECTIONS, json={"name": "overflow"}), 409, "capacity_limit")
        # Remove a program to isolate the per-collection limit from the total limit.
        first = self.client.get(PROGRAMS + "?limit=1").json["items"][0]
        self.assertEqual(self.client.delete(PROGRAMS + "/" + first["id"], headers={"If-Match": '"1"'}).status_code, 204)
        self.assert_error(self.client.post(COLLECTIONS, json={"name": "overflow"}), 409, "capacity_limit")

    def test_concurrent_case_and_metadata_share_a_revision(self):
        path = self.collection_path()
        gate = Barrier(2)
        def write(method, url, body):
            client = self.app.test_client()
            gate.wait(timeout=5)
            return client.open(url, method=method, json=body, headers={"If-Match": '"1"'})
        with ThreadPoolExecutor(2) as pool:
            append = pool.submit(write, "POST", path + "/cases", CASE)
            rename = pool.submit(write, "PUT", path, {"name": "Changed"})
            replies = [append.result(), rename.result()]
        self.assertEqual(sum(r.status_code in (200, 201) for r in replies), 1)
        winner = next(r for r in replies if r.status_code in (200, 201))
        loser = next(r for r in replies if r.status_code == 409)
        self.assert_error(loser, 409, "revision_conflict")
        self.assertEqual(loser.headers["ETag"], '"2"')
        self.assertEqual(self.client.get(path).json, winner.json)
        record = winner.json["collection"]
        self.assertEqual(record["revision"], 2)
        self.assertIn((record["name"], len(record["cases"])), (("Collection", 1), ("Changed", 0)))

    def test_internal_error_is_json_and_redacted(self):
        store = InMemoryStore()
        client = create_app(store).test_client()
        with patch.object(store, "list_programs", side_effect=RuntimeError("private detail")), \
                self.assertLogs("MySolution.app", level="ERROR"):
            response = client.get(PROGRAMS)
        self.assert_error(response, 500, "internal_error")
        self.assertNotIn("private detail", response.get_data(as_text=True))

    def test_openapi_routes_match_service(self):
        spec = json.loads((Path(__file__).resolve().parents[1] / "openapi.json").read_text())
        declared = {(method.upper(), path) for path, ops in spec["paths"].items() for method in ops}
        exposed = set()
        for rule in self.app.url_map.iter_rules():
            if rule.rule.startswith("/api/v1/"):
                path = rule.rule.replace("<record_id>", "{id}").replace("<case_id>", "{case_id}")
                exposed.update((method, path) for method in rule.methods - {"HEAD", "OPTIONS"})
        self.assertEqual(declared, exposed)
