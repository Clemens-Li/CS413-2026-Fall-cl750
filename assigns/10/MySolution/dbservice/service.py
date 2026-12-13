"""Per-account domain operations backed by SQLite."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from typing import Any

from .errors import ApiError
from .store import SQLiteStore
from .validation import MAX_CASES_PER_COLLECTION, MAX_TOTAL_RECORDS


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class DatabaseService:
    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    @staticmethod
    def _new_id() -> str:
        return secrets.token_urlsafe(16)

    def _record_count(self, connection, owner_id: str) -> int:
        programs = connection.execute("SELECT COUNT(*) FROM programs WHERE owner_id=?", (owner_id,)).fetchone()[0]
        collections = connection.execute("SELECT COUNT(*) FROM collections WHERE owner_id=?", (owner_id,)).fetchone()[0]
        cases = connection.execute(
            "SELECT COUNT(*) FROM cases c JOIN collections q ON q.id=c.collection_id WHERE q.owner_id=?", (owner_id,)
        ).fetchone()[0]
        return programs + collections + cases

    def _ensure_capacity(self, connection, owner_id: str, additional: int = 1) -> None:
        if self._record_count(connection, owner_id) + additional > MAX_TOTAL_RECORDS:
            raise ApiError(409, "capacity_limit", "The account record capacity has been reached.")

    @staticmethod
    def _require_match(record: dict[str, Any], if_match: str | None) -> None:
        if if_match is None:
            raise ApiError(428, "precondition_required", "Send the current ETag in If-Match.", current_revision=record["revision"])
        if if_match.strip() != f'"{record["revision"]}"':
            raise ApiError(409, "revision_conflict", "The record changed since it was read.", current_revision=record["revision"])

    def _program_row(self, connection, owner_id: str, record_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT * FROM programs WHERE id=? AND owner_id=?", (record_id, owner_id)
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result.pop("owner_id", None)
        return result

    def _collection_row(self, connection, owner_id: str, record_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT * FROM collections WHERE id=? AND owner_id=?", (record_id, owner_id)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result.pop("owner_id", None)
        cases = connection.execute(
            "SELECT * FROM cases WHERE collection_id=? ORDER BY position", (record_id,)
        ).fetchall()
        result["cases"] = [self._case_dict(case) for case in cases]
        return result

    @staticmethod
    def _case_dict(row) -> dict[str, Any]:
        expected = {"kind": row["expected_kind"]}
        if row["expected_kind"] == "value":
            expected["value"] = row["expected_value"]
        else:
            expected["category"] = row["expected_category"]
        return {
            "id": row["id"], "name": row["name"], "description": row["description"],
            "source": row["source"], "expected": expected,
        }

    @staticmethod
    def _not_found() -> ApiError:
        return ApiError(404, "record_not_found", "The requested record was not found.")

    def create_program(self, owner_id: str, fields: dict[str, str]) -> dict[str, Any]:
        with self.store.transaction() as connection:
            self._ensure_capacity(connection, owner_id)
            if connection.execute("SELECT 1 FROM programs WHERE owner_id=? AND name=?", (owner_id, fields["name"])).fetchone():
                raise ApiError(409, "duplicate_name", "That name is already in use.")
            now = utc_now()
            record_id = self._new_id()
            connection.execute(
                "INSERT INTO programs(id,owner_id,name,description,source,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (record_id, owner_id, fields["name"], fields.get("description", ""), fields["source"], 1, now, now),
            )
            return self._program_row(connection, owner_id, record_id)

    def get_program(self, owner_id: str, record_id: str) -> dict[str, Any]:
        with self.store.connect() as connection:
            row = self._program_row(connection, owner_id, record_id)
        if row is None:
            raise self._not_found()
        return row

    def update_program(self, owner_id: str, record_id: str, fields: dict[str, str], if_match: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            row = self._program_row(connection, owner_id, record_id)
            if row is None:
                raise self._not_found()
            self._require_match(row, if_match)
            duplicate = connection.execute(
                "SELECT 1 FROM programs WHERE owner_id=? AND name=? AND id<>?", (owner_id, fields["name"], record_id)
            ).fetchone()
            if duplicate:
                raise ApiError(409, "duplicate_name", "That name is already in use.")
            connection.execute(
                "UPDATE programs SET name=?,description=?,source=?,revision=revision+1,updated_at=? WHERE id=? AND owner_id=?",
                (fields["name"], fields.get("description", ""), fields["source"], utc_now(), record_id, owner_id),
            )
            return self._program_row(connection, owner_id, record_id)

    def delete_program(self, owner_id: str, record_id: str, if_match: str | None) -> None:
        with self.store.transaction() as connection:
            row = self._program_row(connection, owner_id, record_id)
            if row is None:
                raise self._not_found()
            self._require_match(row, if_match)
            connection.execute("DELETE FROM programs WHERE id=? AND owner_id=?", (record_id, owner_id))

    def create_collection(self, owner_id: str, fields: dict[str, str]) -> dict[str, Any]:
        with self.store.transaction() as connection:
            self._ensure_capacity(connection, owner_id)
            if connection.execute("SELECT 1 FROM collections WHERE owner_id=? AND name=?", (owner_id, fields["name"])).fetchone():
                raise ApiError(409, "duplicate_name", "That name is already in use.")
            now = utc_now()
            record_id = self._new_id()
            connection.execute(
                "INSERT INTO collections(id,owner_id,name,description,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (record_id, owner_id, fields["name"], fields.get("description", ""), 1, now, now),
            )
            return self._collection_row(connection, owner_id, record_id)

    def get_collection(self, owner_id: str, record_id: str) -> dict[str, Any]:
        with self.store.connect() as connection:
            # Read metadata and ordered cases from the same committed snapshot.
            connection.execute("BEGIN")
            row = self._collection_row(connection, owner_id, record_id)
        if row is None:
            raise self._not_found()
        return row

    def update_collection(self, owner_id: str, record_id: str, fields: dict[str, str], if_match: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            row = self._collection_row(connection, owner_id, record_id)
            if row is None:
                raise self._not_found()
            self._require_match(row, if_match)
            duplicate = connection.execute(
                "SELECT 1 FROM collections WHERE owner_id=? AND name=? AND id<>?", (owner_id, fields["name"], record_id)
            ).fetchone()
            if duplicate:
                raise ApiError(409, "duplicate_name", "That name is already in use.")
            connection.execute(
                "UPDATE collections SET name=?,description=?,revision=revision+1,updated_at=? WHERE id=? AND owner_id=?",
                (fields["name"], fields.get("description", ""), utc_now(), record_id, owner_id),
            )
            return self._collection_row(connection, owner_id, record_id)

    def delete_collection(self, owner_id: str, record_id: str, if_match: str | None) -> None:
        with self.store.transaction() as connection:
            row = self._collection_row(connection, owner_id, record_id)
            if row is None:
                raise self._not_found()
            self._require_match(row, if_match)
            connection.execute("DELETE FROM collections WHERE id=? AND owner_id=?", (record_id, owner_id))

    def add_case(self, owner_id: str, collection_id: str, fields: dict[str, Any], if_match: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            collection = self._collection_row(connection, owner_id, collection_id)
            if collection is None:
                raise self._not_found()
            self._require_match(collection, if_match)
            if len(collection["cases"]) >= MAX_CASES_PER_COLLECTION:
                raise ApiError(409, "capacity_limit", "This collection has reached its case limit.")
            if connection.execute("SELECT 1 FROM cases WHERE collection_id=? AND name=?", (collection_id, fields["name"])).fetchone():
                raise ApiError(409, "duplicate_name", "That case name is already in use in this collection.")
            self._ensure_capacity(connection, owner_id)
            case_id = self._new_id()
            expected = fields["expected"]
            connection.execute(
                "INSERT INTO cases(id,collection_id,name,description,source,expected_kind,expected_value,expected_category,position)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (case_id, collection_id, fields["name"], fields.get("description", ""), fields["source"],
                 expected["kind"], expected.get("value"), expected.get("category"), len(collection["cases"])),
            )
            self._touch_collection(connection, collection_id)
            return self._collection_row(connection, owner_id, collection_id)

    def update_case(self, owner_id: str, collection_id: str, case_id: str, fields: dict[str, Any], if_match: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            collection = self._collection_row(connection, owner_id, collection_id)
            if collection is None or not any(case["id"] == case_id for case in collection["cases"]):
                raise self._not_found()
            self._require_match(collection, if_match)
            duplicate = connection.execute(
                "SELECT 1 FROM cases WHERE collection_id=? AND name=? AND id<>?", (collection_id, fields["name"], case_id)
            ).fetchone()
            if duplicate:
                raise ApiError(409, "duplicate_name", "That case name is already in use in this collection.")
            expected = fields["expected"]
            connection.execute(
                "UPDATE cases SET name=?,description=?,source=?,expected_kind=?,expected_value=?,expected_category=? WHERE id=? AND collection_id=?",
                (fields["name"], fields.get("description", ""), fields["source"], expected["kind"],
                 expected.get("value"), expected.get("category"), case_id, collection_id),
            )
            self._touch_collection(connection, collection_id)
            return self._collection_row(connection, owner_id, collection_id)

    def delete_case(self, owner_id: str, collection_id: str, case_id: str, if_match: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            collection = self._collection_row(connection, owner_id, collection_id)
            if collection is None or not any(case["id"] == case_id for case in collection["cases"]):
                raise self._not_found()
            self._require_match(collection, if_match)
            result = connection.execute("DELETE FROM cases WHERE id=? AND collection_id=?", (case_id, collection_id))
            if result.rowcount == 0:
                raise self._not_found()
            remaining = connection.execute(
                "SELECT id FROM cases WHERE collection_id=? ORDER BY position", (collection_id,)
            ).fetchall()
            for position, row in enumerate(remaining):
                connection.execute("UPDATE cases SET position=? WHERE id=?", (position, row["id"]))
            self._touch_collection(connection, collection_id)
            return self._collection_row(connection, owner_id, collection_id)

    @staticmethod
    def _touch_collection(connection, collection_id: str) -> None:
        connection.execute(
            "UPDATE collections SET revision=revision+1,updated_at=? WHERE id=?", (utc_now(), collection_id)
        )

    def list_records(self, owner_id: str, kind: str, limit: int, cursor: str | None) -> dict[str, Any]:
        with self.store.transaction() as connection:
            if cursor is None:
                if kind == "programs":
                    rows = connection.execute(
                        "SELECT * FROM programs WHERE owner_id=? ORDER BY id", (owner_id,)
                    ).fetchall()
                    snapshot = []
                    for row in rows:
                        item = dict(row)
                        item.pop("owner_id", None)
                        snapshot.append(item)
                else:
                    snapshot = []
                    rows = connection.execute(
                        "SELECT id FROM collections WHERE owner_id=? ORDER BY id", (owner_id,)
                    ).fetchall()
                    for row in rows:
                        snapshot.append(self._collection_row(connection, owner_id, row["id"]))
                if len(snapshot) <= limit:
                    return {"items": snapshot, "next_cursor": None}
                snapshot_id = secrets.token_urlsafe(18)
                connection.execute(
                    "INSERT INTO pagination_snapshots(id,owner_id,kind,items) VALUES(?,?,?,?)",
                    (snapshot_id, owner_id, kind, json.dumps(snapshot, sort_keys=True)),
                )
                offset = 0
            else:
                if len(cursor) > 256:
                    raise ApiError(400, "invalid_request", "The cursor is invalid or has expired.")
                cursor_row = connection.execute(
                    "SELECT c.snapshot_id,c.offset_value,s.owner_id FROM pagination_cursors c "
                    "JOIN pagination_snapshots s ON s.id=c.snapshot_id WHERE c.cursor=? AND s.kind=?",
                    (cursor, kind),
                ).fetchone()
                if cursor_row is None or cursor_row["owner_id"] != owner_id:
                    raise ApiError(400, "invalid_request", "The cursor is invalid or has expired.")
                snapshot_id = cursor_row["snapshot_id"]
                offset = cursor_row["offset_value"]
                snapshot_row = connection.execute(
                    "SELECT items FROM pagination_snapshots WHERE id=? AND owner_id=?", (snapshot_id, owner_id)
                ).fetchone()
                snapshot = json.loads(snapshot_row["items"])
            page = snapshot[offset:offset + limit]
            next_offset = offset + len(page)
            next_cursor = None
            if next_offset < len(snapshot):
                next_cursor = secrets.token_urlsafe(24)
                connection.execute(
                    "INSERT INTO pagination_cursors(cursor,snapshot_id,offset_value) VALUES(?,?,?)",
                    (next_cursor, snapshot_id, next_offset),
                )
            return {"items": page, "next_cursor": next_cursor}
