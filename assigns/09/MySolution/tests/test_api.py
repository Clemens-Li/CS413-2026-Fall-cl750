import threading
import unittest

from MySolution.app import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def post_json(self, path, body, headers=None):
        headers = headers or {}
        return self.client.post(path, json=body, headers=headers)

    def create_program(self, name="Factorial", source="42"):
        response = self.post_json("/api/v1/programs", {
            "name": name,
            "source": source,
            "description": "A program",
        })
        self.assertEqual(response.status_code, 201)
        return response.json["program"]

    def create_collection(self, name="Arithmetic"):
        response = self.post_json("/api/v1/collections", {
            "name": name,
            "description": "Cases",
        })
        self.assertEqual(response.status_code, 201)
        return response.json["collection"]

    def test_health_and_content_type_errors(self):
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json, {"status": "ok", "version": "1.0"})
        unsupported = self.client.post(
            "/api/v1/programs", data='{"name":"x","source":"1"}',
            content_type="text/plain",
        )
        self.assertEqual(unsupported.status_code, 415)
        malformed = self.client.post(
            "/api/v1/programs", data='{"name":',
            content_type="application/json",
        )
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(malformed.json["error"]["code"], "invalid_request")

    def test_program_crud_and_revision(self):
        program = self.create_program()
        etag = f'"{program["revision"]}"'
        fetched = self.client.get(f"/api/v1/programs/{program['id']}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.headers["ETag"], etag)
        updated = self.client.put(
            f"/api/v1/programs/{program['id']}",
            json={"name": "  Factorial 2 ", "source": "720", "description": ""},
            headers={"If-Match": etag},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["program"]["name"], "Factorial 2")
        self.assertEqual(updated.json["program"]["revision"], 2)
        self.assertEqual(updated.headers["ETag"], '"2"')
        stale = self.client.put(
            f"/api/v1/programs/{program['id']}",
            json={"name": "No", "source": "1"},
            headers={"If-Match": '"1"'},
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json["error"]["current_revision"], 2)
        deleted = self.client.delete(
            f"/api/v1/programs/{program['id']}",
            headers={"If-Match": '"2"'},
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get(f"/api/v1/programs/{program['id']}").status_code, 404)

    def test_missing_if_match_missing_record_and_duplicate_names(self):
        program = self.create_program()
        missing = self.client.put(
            f"/api/v1/programs/{program['id']}",
            json={"name": "A", "source": "1"},
        )
        self.assertEqual(missing.status_code, 428)
        unknown = self.client.delete(
            "/api/v1/programs/no-such-id",
            headers={"If-Match": '"1"'},
        )
        self.assertEqual(unknown.status_code, 404)
        duplicate = self.post_json("/api/v1/programs", {"name": "Factorial", "source": "1"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json["error"]["code"], "duplicate_name")

    def test_collection_cases_order_revisions_and_crud(self):
        collection = self.create_collection()
        cid = collection["id"]
        first = self.post_json(
            f"/api/v1/collections/{cid}/cases",
            {"name": " Six factorial ", "source": "720", "expected": {"kind": "value", "value": "720"}},
            {"If-Match": '"1"'},
        )
        self.assertEqual(first.status_code, 201)
        collection = first.json["collection"]
        self.assertEqual(collection["cases"][0]["name"], "Six factorial")
        self.assertEqual(collection["revision"], 2)
        case_id = collection["cases"][0]["id"]
        updated = self.client.put(
            f"/api/v1/collections/{cid}/cases/{case_id}",
            json={"name": "Syntax", "source": "if then", "expected": {"kind": "error", "category": "syntax"}},
            headers={"If-Match": '"2"'},
        )
        self.assertEqual(updated.status_code, 200)
        collection = updated.json["collection"]
        self.assertEqual(collection["revision"], 3)
        self.assertEqual(collection["cases"][0]["id"], case_id)
        deleted = self.client.delete(
            f"/api/v1/collections/{cid}/cases/{case_id}",
            headers={"If-Match": '"3"'},
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json["collection"]["cases"], [])

    def test_validation_unknown_fields_blank_and_parameters(self):
        cases = [
            ({}, 400),
            ({"name": " ", "source": "1"}, 400),
            ({"name": "x", "source": " "}, 400),
            ({"name": "x", "source": "1", "unknown": True}, 400),
            ({"name": "x", "source": "1", "description": 3}, 400),
        ]
        for body, status in cases:
            with self.subTest(body=body):
                response = self.post_json("/api/v1/programs", body)
                self.assertEqual(response.status_code, status)

        bad_expected = self.post_json(
            "/api/v1/collections",
            {"name": "Bad"},
        )
        cid = bad_expected.json["collection"]["id"]
        for expected in (
            {"kind": "value"},
            {"kind": "value", "value": "1", "extra": True},
            {"kind": "error", "category": "runtime"},
            {"kind": "other"},
        ):
            with self.subTest(expected=expected):
                response = self.post_json(
                    f"/api/v1/collections/{cid}/cases",
                    {"name": "Case", "source": "1", "expected": expected},
                    {"If-Match": '"1"'},
                )
                self.assertEqual(response.status_code, 400)

        self.assertEqual(self.client.get("/api/v1/programs?limit=0").status_code, 400)
        self.assertEqual(self.client.get("/api/v1/programs?limit=101").status_code, 400)
        self.assertEqual(self.client.get("/api/v1/programs?other=1").status_code, 400)
        self.assertEqual(self.client.get("/api/v1/programs?limit=wat").status_code, 400)

    def test_snapshot_pagination_and_page_boundaries(self):
        for index in range(3):
            self.create_program(f"P{index}", str(index))
        first = self.client.get("/api/v1/programs?limit=1")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json["items"]), 1)
        cursor = first.json["next_cursor"]
        self.assertIsNotNone(cursor)
        later = self.create_program("Later", "later")
        second = self.client.get(f"/api/v1/programs?limit=1&cursor={cursor}")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json["items"]), 1)
        self.assertNotEqual(second.json["items"][0]["id"], later["id"])

    def test_concurrent_atomic_updates_one_winner(self):
        program = self.create_program("Race", "1")
        barrier = threading.Barrier(3)
        results = []

        threads = [
            threading.Thread(target=lambda i=i: self._concurrent_put(self.app.test_client(), program["id"], i, barrier, results))
            for i in range(2)
        ]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(sorted(results), [200, 409])
        fetched = self.client.get(f"/api/v1/programs/{program['id']}")
        self.assertEqual(fetched.json["program"]["revision"], 2)

    def _concurrent_put(self, client, record_id, index, barrier, results):
        barrier.wait()
        response = client.put(
            f"/api/v1/programs/{record_id}",
            json={"name": f"Winner{index}", "source": "2"},
            headers={"If-Match": '"1"'},
        )
        results.append(response.status_code)

    def test_delete_collection_and_program_preserve_program_snapshots(self):
        program = self.create_program("Keep", "1")
        collection = self.create_collection("Delete Me")
        cid = collection["id"]
        case = self.post_json(
            f"/api/v1/collections/{cid}/cases",
            {"name": "Value", "source": program["source"], "expected": {"kind": "value", "value": "1"}},
            {"If-Match": '"1"'},
        ).json["collection"]["cases"][0]
        program_path = f"/api/v1/programs/{program['id']}"
        saved = self.client.put(program_path, json={"name": "Keep", "source": "2"}, headers={"If-Match": '"1"'})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.client.get(f"/api/v1/collections/{cid}").json["collection"]["cases"], [case])
        self.assertEqual(self.client.delete(program_path, headers={"If-Match": saved.headers["ETag"]}).status_code, 204)
        self.assertEqual(self.client.get(f"/api/v1/collections/{cid}").json["collection"]["cases"], [case])
        self.assertEqual(self.client.delete(
            f"/api/v1/collections/{cid}", headers={"If-Match": '"2"'}).status_code, 204)
        self.assertEqual(self.client.delete(f"/api/v1/collections/{cid}/cases/{case['id']}").status_code, 404)

    def test_invalid_types_limits_and_missing_case_precedence(self):
        cid = self.create_collection()["id"]
        for category in ([], {}, None, 1):
            response = self.post_json(f"/api/v1/collections/{cid}/cases", {
                "name": "x", "source": "1", "expected": {"kind": "error", "category": category}
            }, {"If-Match": '"1"'})
            self.assertEqual(response.status_code, 400)
        for method in (self.client.put, self.client.delete):
            kwargs = {"json": {"name": "x", "source": "1", "expected": {"kind": "value", "value": "1"}}} if method == self.client.put else {}
            self.assertEqual(method(f"/api/v1/collections/{cid}/cases/missing", **kwargs).status_code, 404)
        for query in ("limit=²", "limit=" + "9" * 5000, "cursor=bad.²"):
            self.assertEqual(self.client.get("/api/v1/programs?" + query).status_code, 400)
        self.assertEqual(self.post_json("/api/v1/programs", {"name": "x", "source": "x" * 65537}).status_code, 400)
        self.assertEqual(self.post_json("/api/v1/programs", {"name": "x", "source": "1", "description": "x" * 4001}).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/programs", data="x" * 1048577, content_type="application/json").status_code, 413)

    def test_snapshot_retains_updated_and_deleted_records(self):
        original = [self.create_program(f"P{i}", str(i)) for i in range(4)]
        page = self.client.get("/api/v1/programs?limit=1").json
        expected = {p["id"]: p for p in original}
        victim = next(p for p in original if p["id"] != page["items"][0]["id"])
        self.client.delete(f"/api/v1/programs/{victim['id']}", headers={"If-Match": '"1"'})
        other = next(p for p in original if p["id"] not in (victim["id"], page["items"][0]["id"]))
        self.client.put(f"/api/v1/programs/{other['id']}", json={"name": "changed", "source": "changed"}, headers={"If-Match": '"1"'})
        self.create_program("new", "1")
        items = list(page["items"])
        while page["next_cursor"]:
            page = self.client.get("/api/v1/programs", query_string={"limit": 1, "cursor": page["next_cursor"]}).json
            items.extend(page["items"])
        self.assertEqual({p["id"]: p for p in items}, expected)

    def test_collection_metadata_and_failed_mutations_are_atomic(self):
        c = self.create_collection()
        path = f"/api/v1/collections/{c['id']}"
        c = self.post_json(path + "/cases", {"name": "x", "source": "1", "expected": {"kind": "value", "value": "1"}}, {"If-Match": '"1"'}).json["collection"]
        updated = self.client.put(path, json={"name": "renamed"}, headers={"If-Match": '"2"'}).json["collection"]
        self.assertEqual(updated["cases"], c["cases"])
        self.assertEqual(updated["revision"], 3)
        self.assertEqual(self.client.delete(path, headers={"If-Match": '"2"'}).status_code, 409)
        self.assertEqual(self.client.get(path).json["collection"], updated)

if __name__ == "__main__":
    unittest.main()
