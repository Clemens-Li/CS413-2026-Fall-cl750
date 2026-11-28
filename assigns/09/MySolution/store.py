"""Thread-safe, replaceable storage for the v1 resources."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import threading
from typing import Any, Protocol

from .rules import (
    MAX_CASES_PER_COLLECTION, MAX_COLLECTIONS, MAX_PROGRAMS, MAX_TOTAL_RECORDS,
    CapacityLimit, InvalidRequest, RecordNotFound, check_revision, new_record,
    opaque_id, revised, unique_name,
)


class Store(Protocol):
    def create_program(self, data: dict[str, Any]) -> dict[str, Any]: ...
    def list_programs(self, limit: int, cursor: str | None) -> dict[str, Any]: ...
    def get_program(self, record_id: str) -> dict[str, Any]: ...
    def update_program(self, record_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]: ...
    def delete_program(self, record_id: str, if_match: str | None) -> None: ...
    def create_collection(self, data: dict[str, Any]) -> dict[str, Any]: ...
    def list_collections(self, limit: int, cursor: str | None) -> dict[str, Any]: ...
    def get_collection(self, record_id: str) -> dict[str, Any]: ...
    def update_collection(self, record_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]: ...
    def delete_collection(self, record_id: str, if_match: str | None) -> None: ...
    def add_case(self, collection_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]: ...
    def update_case(self, collection_id: str, case_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]: ...
    def delete_case(self, collection_id: str, case_id: str, if_match: str | None) -> dict[str, Any]: ...


@dataclass
class _Snapshot:
    kind: str
    records: list[dict[str, Any]]
    tokens: dict[int, str] = field(default_factory=dict)


class InMemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._programs: dict[str, dict[str, Any]] = {}
        self._collections: dict[str, dict[str, Any]] = {}
        self._cursors: dict[str, tuple[_Snapshot, int]] = {}
        self._case_count = 0

    def _check_total_capacity(self) -> None:
        if len(self._programs) + len(self._collections) + self._case_count >= MAX_TOTAL_RECORDS:
            raise CapacityLimit("Total record capacity limit exceeded")

    def _page(self, kind: str, records: dict, limit: int, cursor: str | None) -> dict[str, Any]:
        with self._lock:
            if cursor is None:
                ordered = sorted(records.values(), key=lambda row: (row["created_at"], row["id"]))
                if len(ordered) <= limit:
                    return {"items": copy.deepcopy(ordered), "next_cursor": None}
                # Writes replace whole records and case lists. Earlier versions can be
                # shared across snapshots; callers receive detached copies.
                snapshot = _Snapshot(kind, ordered)
                offset = 0
            else:
                entry = self._cursors.get(cursor)
                if entry is None or entry[0].kind != kind:
                    raise InvalidRequest("Invalid or expired cursor")
                snapshot, offset = entry

            end = offset + limit
            next_cursor = None
            if end < len(snapshot.records):
                if end not in snapshot.tokens:
                    token = opaque_id()
                    snapshot.tokens[end] = token
                    self._cursors[token] = (snapshot, end)
                next_cursor = snapshot.tokens[end]
            return {"items": copy.deepcopy(snapshot.records[offset:end]), "next_cursor": next_cursor}

    def create_program(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._check_total_capacity()
            if len(self._programs) >= MAX_PROGRAMS:
                raise CapacityLimit("Program capacity limit exceeded")
            name = unique_name(self._programs.values(), data["name"], "Program")
            record = new_record({"name": name, "description": data.get("description", ""), "source": data["source"]})
            self._programs[record["id"]] = record
            return copy.deepcopy(record)

    def list_programs(self, limit: int, cursor: str | None) -> dict[str, Any]:
        return self._page("program", self._programs, limit, cursor)

    def get_program(self, record_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._programs.get(record_id)
            if record is None:
                raise RecordNotFound("Program not found")
            return copy.deepcopy(record)

    def update_program(self, record_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            record = self._programs.get(record_id)
            if record is None:
                raise RecordNotFound("Program not found")
            check_revision(record, if_match)
            name = unique_name(self._programs.values(), data["name"], "Program", record_id)
            record = revised(record, name=name, description=data.get("description", ""), source=data["source"])
            self._programs[record_id] = record
            return copy.deepcopy(record)

    def delete_program(self, record_id: str, if_match: str | None) -> None:
        with self._lock:
            record = self._programs.get(record_id)
            if record is None:
                raise RecordNotFound("Program not found")
            check_revision(record, if_match)
            del self._programs[record_id]

    def create_collection(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._check_total_capacity()
            if len(self._collections) >= MAX_COLLECTIONS:
                raise CapacityLimit("Collection capacity limit exceeded")
            name = unique_name(self._collections.values(), data["name"], "Collection")
            record = new_record({"name": name, "description": data.get("description", ""), "cases": []})
            self._collections[record["id"]] = record
            return copy.deepcopy(record)

    def list_collections(self, limit: int, cursor: str | None) -> dict[str, Any]:
        return self._page("collection", self._collections, limit, cursor)

    def get_collection(self, record_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._collections.get(record_id)
            if record is None:
                raise RecordNotFound("Collection not found")
            return copy.deepcopy(record)

    def update_collection(self, record_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            record = self._collections.get(record_id)
            if record is None:
                raise RecordNotFound("Collection not found")
            check_revision(record, if_match)
            name = unique_name(self._collections.values(), data["name"], "Collection", record_id)
            record = revised(record, name=name, description=data.get("description", ""))
            self._collections[record_id] = record
            return copy.deepcopy(record)

    def delete_collection(self, record_id: str, if_match: str | None) -> None:
        with self._lock:
            record = self._collections.get(record_id)
            if record is None:
                raise RecordNotFound("Collection not found")
            check_revision(record, if_match)
            self._case_count -= len(record["cases"])
            del self._collections[record_id]

    def add_case(self, collection_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            collection = self._collections.get(collection_id)
            if collection is None:
                raise RecordNotFound("Collection not found")
            check_revision(collection, if_match)
            self._check_total_capacity()
            if len(collection["cases"]) >= MAX_CASES_PER_COLLECTION:
                raise CapacityLimit("Collection case capacity limit exceeded")
            name = unique_name(collection["cases"], data["name"], "Case")
            case = {
                "id": opaque_id(),
                "name": name,
                "source": data["source"],
                "expected": copy.deepcopy(data["expected"]),
                "description": data.get("description", ""),
            }
            collection = revised(collection, cases=[*collection["cases"], case])
            self._collections[collection_id] = collection
            self._case_count += 1
            return copy.deepcopy(collection)

    def update_case(self, collection_id: str, case_id: str, if_match: str | None, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            collection = self._collections.get(collection_id)
            if collection is None:
                raise RecordNotFound("Collection not found")
            index = self._case_index(collection, case_id)
            check_revision(collection, if_match)
            name = unique_name(collection["cases"], data["name"], "Case", case_id)
            cases = collection["cases"].copy()
            cases[index] = {
                "id": case_id, "name": name, "source": data["source"],
                "expected": copy.deepcopy(data["expected"]), "description": data.get("description", ""),
            }
            collection = revised(collection, cases=cases)
            self._collections[collection_id] = collection
            return copy.deepcopy(collection)

    def delete_case(self, collection_id: str, case_id: str, if_match: str | None) -> dict[str, Any]:
        with self._lock:
            collection = self._collections.get(collection_id)
            if collection is None:
                raise RecordNotFound("Collection not found")
            index = self._case_index(collection, case_id)
            check_revision(collection, if_match)
            cases = collection["cases"].copy()
            del cases[index]
            collection = revised(collection, cases=cases)
            self._collections[collection_id] = collection
            self._case_count -= 1
            return copy.deepcopy(collection)

    @staticmethod
    def _case_index(collection: dict, case_id: str) -> int:
        for index, case in enumerate(collection["cases"]):
            if case["id"] == case_id:
                return index
        raise RecordNotFound("Case not found")
