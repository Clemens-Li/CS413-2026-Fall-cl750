import unittest

from MySolution.jsonrpc import UNKNOWN_STREAM_CODE, create_app
from MySolution.streams import STREAM_TTL_SECONDS, StreamManager


def request(method, params=None, request_id="request-id"):
    value = {"jsonrpc": "2.0", "method": method, "id": request_id}
    if params is not None:
        value["params"] = params
    return value


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class JsonRpcTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.manager = StreamManager(clock=self.clock)
        self.app = create_app(self.manager)
        self.client = self.app.test_client()

    def post(self, payload):
        return self.client.post("/rpc", json=payload)

    def assert_result(self, response, request_id, result):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {
            "jsonrpc": "2.0",
            "result": result,
            "id": request_id,
        })

    def assert_error(self, response, request_id, code):
        self.assertEqual(response.status_code, 200)
        body = response.json
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], request_id)
        self.assertEqual(body["error"]["code"], code)
        self.assertNotIn("result", body)
        self.assertNotIn("traceback", str(body).lower())
        self.assertNotIn("filesystem", str(body).lower())
        return body["error"]

    def open(self, size=4):
        response = self.post(request("queens.open", {"size": size}))
        self.assertEqual(response.status_code, 200)
        return response.json["result"]["stream_id"]

    def test_health_ids_and_static_client(self):
        self.assert_result(
            self.post(request("service.health", {}, "health")),
            "health",
            {"status": "ok", "version": "1.0"},
        )
        self.assert_result(
            self.post(request("service.health", {}, 17)),
            17,
            {"status": "ok", "version": "1.0"},
        )
        index = self.client.get("/")
        self.assertEqual(index.status_code, 200)
        index.close()
        script = self.client.get("/app.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("limit: 1", script.get_data(as_text=True))
        script.close()

    def test_open_is_lazy_and_next_honors_limits(self):
        stream_id = self.open(10)
        stream, _last_access = self.manager._active[stream_id]
        self.assertEqual(stream.forced_cells, 0)
        self.assertFalse(stream.pending_cell_forced)

        one = self.post(request(
            "queens.next",
            {"stream_id": stream_id, "limit": 1},
        ))
        self.assertEqual(len(one.json["result"]["events"]), 1)
        self.assertFalse(one.json["result"]["done"])
        self.assertEqual(stream.forced_cells, 1)
        self.assertFalse(stream.pending_cell_forced)

        thirty_two = self.post(request(
            "queens.next",
            {"stream_id": stream_id, "limit": 32},
        ))
        self.assertLessEqual(len(thirty_two.json["result"]["events"]), 32)
        self.assertEqual(len(thirty_two.json["result"]["events"]), 32)

    def test_parameter_validation_precedes_stream_allocation(self):
        for size in (3, 11, True, 8.0, "8"):
            with self.subTest(size=size):
                self.assert_error(
                    self.post(request("queens.open", {"size": size})),
                    "request-id",
                    -32602,
                )
        self.assertEqual(self.manager.active_count, 0)

        stream_id = self.open()
        for limit in (0, 33, True, 1.0, "1"):
            with self.subTest(limit=limit):
                self.assert_error(
                    self.post(request(
                        "queens.next",
                        {"stream_id": stream_id, "limit": limit},
                    )),
                    "request-id",
                    -32602,
                )
        self.assert_error(
            self.post(request("queens.open", {"size": 4, "extra": 1})),
            "request-id",
            -32602,
        )
        self.assert_error(
            self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 1, "extra": 1},
            )),
            "request-id",
            -32602,
        )

    def test_supported_board_sizes_open_and_advance(self):
        for size in range(4, 11):
            with self.subTest(size=size):
                stream_id = self.open(size)
                response = self.post(request(
                    "queens.next",
                    {"stream_id": stream_id, "limit": 1},
                ))
                events = response.json["result"]["events"]
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0], {
                    "event": "try",
                    "column": 0,
                    "row": 0,
                    "board": [],
                })
                self.assert_result(
                    self.post(request(
                        "queens.close",
                        {"stream_id": stream_id},
                    )),
                    "request-id",
                    {"closed": True},
                )

    def test_json_rpc_envelopes_methods_notifications_and_transport(self):
        self.assert_error(
            self.post({"jsonrpc": "1.0", "method": "service.health", "id": 1}),
            None,
            -32600,
        )
        self.assert_error(
            self.post({"jsonrpc": "2.0", "method": "service.health", "id": True,
                       "params": {}}),
            None,
            -32600,
        )
        self.assert_error(
            self.post(request("service.health", {"extra": 1})),
            "request-id",
            -32602,
        )
        self.assert_error(
            self.post(request("missing.method", {})),
            "request-id",
            -32601,
        )
        self.assert_error(
            self.post(request("service.health")),
            "request-id",
            -32602,
        )

        notification = {
            "jsonrpc": "2.0",
            "method": "service.health",
            "params": {},
        }
        response = self.post(notification)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.data, b"")
        notification_error = self.post({
            "jsonrpc": "2.0",
            "method": "queens.open",
            "params": {"size": 3},
        })
        self.assertEqual(notification_error.status_code, 204)
        open_notification = self.post({
            "jsonrpc": "2.0",
            "method": "queens.open",
            "params": {"size": 4},
        })
        self.assertEqual(open_notification.status_code, 204)
        self.assertEqual(self.manager.active_count, 1)

        malformed = self.client.post(
            "/rpc",
            data=b'{"jsonrpc":',
            content_type="application/json",
        )
        self.assert_error(malformed, None, -32700)
        unsupported = self.client.post("/rpc", data="{}", content_type="text/plain")
        self.assertEqual(unsupported.status_code, 415)
        self.assert_error(self.post([]), None, -32600)

    def test_unknown_close_completion_and_expiration(self):
        unknown = self.post(request(
            "queens.next",
            {"stream_id": "missing", "limit": 1},
        ))
        self.assert_error(unknown, "request-id", UNKNOWN_STREAM_CODE)

        stream_id = self.open()
        self.assert_result(
            self.post(request("queens.close", {"stream_id": stream_id})),
            "request-id",
            {"closed": True},
        )
        self.assert_error(
            self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 1},
            )),
            "request-id",
            UNKNOWN_STREAM_CODE,
        )

        expiring_id = self.open()
        self.clock.now += STREAM_TTL_SECONDS
        self.assert_error(
            self.post(request(
                "queens.next",
                {"stream_id": expiring_id, "limit": 1},
            )),
            "request-id",
            UNKNOWN_STREAM_CODE,
        )
        self.assertEqual(self.manager.active_count, 0)

        completed_id = self.open(4)
        completed = False
        while not completed:
            response = self.post(request(
                "queens.next",
                {"stream_id": completed_id, "limit": 32},
            ))
            completed = response.json["result"]["done"]
        self.clock.now += STREAM_TTL_SECONDS
        self.assert_error(
            self.post(request(
                "queens.next",
                {"stream_id": completed_id, "limit": 1},
            )),
            "request-id",
            UNKNOWN_STREAM_CODE,
        )

    def test_done_event_removes_solver_and_repeated_next_is_empty(self):
        stream_id = self.open(4)
        found_done = False
        while not found_done:
            response = self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 32},
            ))
            result = response.json["result"]
            self.assertLessEqual(len(result["events"]), 32)
            found_done = result["done"]
            if found_done:
                self.assertEqual(result["events"][-1], {"event": "done"})
        self.assertEqual(self.manager.active_count, 0)
        self.assert_result(
            self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 32},
            )),
            "request-id",
            {"events": [], "done": True},
        )
        self.assert_result(
            self.post(request("queens.close", {"stream_id": stream_id})),
            "request-id",
            {"closed": True},
        )
        self.assert_error(
            self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 1},
            )),
            "request-id",
            UNKNOWN_STREAM_CODE,
        )

    def test_http_flow_finds_all_92_eight_queen_solutions(self):
        stream_id = self.open(8)
        solutions = []
        batch_sizes = []
        done = False
        while not done:
            response = self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 32},
                request_id=len(batch_sizes),
            ))
            self.assertEqual(response.status_code, 200)
            result = response.json["result"]
            batch_sizes.append(len(result["events"]))
            self.assertLessEqual(len(result["events"]), 32)
            for event in result["events"]:
                if event["event"] == "solution":
                    solutions.append(tuple(event["board"]))
            done = result["done"]
        self.assertEqual(len(solutions), 92)
        self.assertEqual(len(set(solutions)), 92)
        self.assertTrue(batch_sizes)
        self.assertEqual(
            self.post(request(
                "queens.next",
                {"stream_id": stream_id, "limit": 1},
            )).json["result"],
            {"events": [], "done": True},
        )


if __name__ == "__main__":
    unittest.main()
