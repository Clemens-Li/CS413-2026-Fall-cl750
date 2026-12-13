"""Exercise abrupt process exit and the documented commands on disposable files."""
from pathlib import Path
import subprocess
import sys

import pytest

from dbservice import create_app
from test_assign10 import login, sign_in

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import os, sys
from dbservice import create_app
db, owner, collection, phase = sys.argv[1:]
service = create_app(database=db).extensions["database_service"]
if phase == "before":
    touch = service._touch_collection
    def stop(connection, collection_id):
        touch(connection, collection_id)
        os._exit(23)
    service._touch_collection = stop
service.add_case(owner, collection, {
    "name": "sum", "source": "20 + 22", "expected": {"kind": "value", "value": "42"}
}, '"1"')
os._exit(24)
"""


@pytest.mark.parametrize("phase,exit_code", [("before", 23), ("after", 24)])
def test_process_exit_around_commit_and_cli_recovery(app, client, tmp_path, phase, exit_code):
    database = app.extensions["database_store"].database
    password, headers = sign_in(client)
    owner = client.get("/api/v1/auth/me").json["user"]["id"]
    original = client.post("/api/v1/collections", json={"name": "checks"}, headers=headers).json["collection"]
    path = "/api/v1/collections/" + original["id"]
    child = subprocess.run([sys.executable, "-B", "-c", CHILD, database, owner, original["id"], phase],
                           cwd=ROOT, timeout=30)
    assert child.returncode == exit_code

    def command(*args):
        return subprocess.run([sys.executable, "-B", "tools/backup_restore.py", *args], cwd=ROOT,
                              check=True, text=True, capture_output=True, timeout=30).stdout.strip()

    assert command("integrity", database) == "ok"
    restarted = create_app(database=database).test_client()
    cookie = client.get_cookie("lambda-session").value
    restarted.set_cookie("lambda-session", cookie)
    current = restarted.get(path).json["collection"]
    if phase == "before":
        assert current == original
    else:
        assert current["revision"] == 2
        case, = current["cases"]
        assert case["name"] == "sum" and case["source"] == "20 + 22"
        assert case["expected"] == {"kind": "value", "value": "42"}

    saved = tmp_path / "backups" / "copy.sqlite3"
    restored = tmp_path / "recovered.sqlite3"
    command("backup", database, saved)
    assert command("integrity", saved) == "ok"
    command("restore", saved, restored)
    assert command("integrity", restored) == "ok"
    recovered = create_app(database=str(restored)).test_client()
    recovered.set_cookie("lambda-session", cookie)
    assert recovered.get(path).status_code == 401
    assert login(recovered, "reader", password)[0].status_code == 200
    assert recovered.get(path).json["collection"] == current
