#!/usr/bin/env python3
"""Password-authenticated live integration demonstration."""

from __future__ import annotations

import argparse
import json
import secrets
import urllib.error
import urllib.request


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self.origin = base
        self.csrf = None

    def call(self, path: str, method: str = "GET", body=None, extra_headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Origin": self.origin}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.csrf and method in {"POST", "PUT", "DELETE"}:
            headers["X-CSRF-Token"] = self.csrf
        headers.update(extra_headers or {})
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None, response.headers
        except urllib.error.HTTPError as error:
            raw = error.read()
            raise RuntimeError(f"HTTP {error.code}: {raw.decode('utf-8', 'replace')}") from error

    def bootstrap(self):
        _, body, _ = self.call("/api/v1/auth/csrf")
        self.csrf = body["csrfToken"]

    def register_and_login(self, username: str, password: str):
        self.bootstrap()
        self.call("/api/v1/auth/register", "POST", {"username": username, "password": password})
        self.bootstrap()
        _, body, _ = self.call("/api/v1/auth/login", "POST", {"username": username, "password": password})
        self.csrf = body["csrfToken"]


def rpc(client: Client, source: str, request_id: str):
    _, body, _ = client.call(
        "/rpc", "POST",
        {"jsonrpc": "2.0", "method": "lambda.interpret", "params": {"source": source}, "id": request_id},
    )
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="http://127.0.0.1:5000")
    args = parser.parse_args()
    client = Client(args.database)
    suffix = secrets.token_hex(4)
    password = secrets.token_urlsafe(24)
    program_id = None
    collection_id = None
    passed = False
    try:
        client.register_and_login(f"demo_{suffix}", password)
    except Exception as error:
        print(f"Authentication failed: {error}")
        return 1

    try:
        _, created, _ = client.call(
            "/api/v1/programs", "POST",
            {"name": f"integration-{suffix}", "source": "20 + 22"},
        )
        program = created["program"]
        program_id = program["id"]
        _, reloaded, _ = client.call(f"/api/v1/programs/{program['id']}")
        print(f"Saved and reloaded program {reloaded['program']['name']} at revision {reloaded['program']['revision']}.")

        _, made, headers = client.call("/api/v1/collections", "POST", {"name": f"checks-{suffix}"})
        collection = made["collection"]
        collection_id = collection["id"]
        cases = [
            {"name": "arithmetic value", "source": "20 + 22", "expected": {"kind": "value", "value": "42"}},
            {"name": "syntax category", "source": "if then", "expected": {"kind": "error", "category": "syntax"}},
        ]
        for case in cases:
            _, added, headers = client.call(
                f"/api/v1/collections/{collection_id}/cases", "POST", case,
                {"If-Match": headers["ETag"]},
            )
            collection = added["collection"]
        _, saved, _ = client.call(f"/api/v1/collections/{collection_id}")
        if saved["collection"] != collection or reloaded["program"] != program:
            raise RuntimeError("Saved record differs from its reloaded copy.")
        outcomes = []
        for case in collection["cases"]:
            result = rpc(client, case["source"], case["id"])
            if result.get("id") != case["id"]:
                raise RuntimeError("RPC response ID does not match its case.")
            if case["expected"]["kind"] == "value":
                passed = result.get("result", {}).get("value") == case["expected"]["value"]
                detail = result.get("result", {}).get("value", "RPC failure")
            else:
                passed = result.get("error", {}).get("code") == -32010
                detail = result.get("error", {}).get("message", "Unexpected success")
            print(f"{'PASS' if passed else 'FAIL'} {case['name']} | case {case['id']} | {detail}")
            outcomes.append(passed)
        print("Demo preserved case IDs and source snapshots.")
        return 0 if all(outcomes) else 1
    except Exception as error:
        print(f"Integration demo failed: {error}")
        return 1
    finally:
        if collection_id:
            try:
                _, _, collection_headers = client.call(f"/api/v1/collections/{collection_id}")
                client.call(
                    f"/api/v1/collections/{collection_id}", "DELETE",
                    extra_headers={"If-Match": collection_headers["ETag"]},
                )
            except Exception as error:
                print(f"Collection cleanup failed: {error}")
        if program_id:
            try:
                _, _, program_headers = client.call(f"/api/v1/programs/{program_id}")
                client.call(
                    f"/api/v1/programs/{program_id}", "DELETE",
                    extra_headers={"If-Match": program_headers["ETag"]},
                )
            except Exception as error:
                print(f"Program cleanup failed: {error}")


if __name__ == "__main__":
    raise SystemExit(main())
