"""Record shapes and mutation rules shared by the REST and storage layers."""
from collections.abc import Iterable
from datetime import datetime, timezone
import re
from typing import Any
import uuid


MAX_SOURCE_CHARACTERS = 65_536
MAX_DESCRIPTION_CHARACTERS = 4_000
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 50
MAX_PROGRAMS = 1_000
MAX_COLLECTIONS = 1_000
MAX_CASES_PER_COLLECTION = 500
MAX_TOTAL_RECORDS = 2_000


class StoreError(Exception):
    code = "invalid_request"
    status = 400

    def __init__(self, message: str, current_revision: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.current_revision = current_revision


class RecordNotFound(StoreError):
    code = "record_not_found"
    status = 404

    def __init__(self, message: str = "Record not found") -> None:
        super().__init__(message)


class DuplicateName(StoreError):
    code = "duplicate_name"
    status = 409


class RevisionConflict(StoreError):
    code = "revision_conflict"
    status = 409


class CapacityLimit(StoreError):
    code = "capacity_limit"
    status = 409


class PreconditionRequired(StoreError):
    code = "revision_conflict"
    status = 428


class InvalidRequest(StoreError):
    code = "invalid_request"
    status = 400


class UnsupportedMedia(StoreError):
    code = "invalid_request"
    status = 415


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def opaque_id() -> str:
    return uuid.uuid4().hex


def etag(revision: int) -> str:
    return f'"{revision}"'


def check_revision(record: dict[str, Any], if_match: str | None) -> None:
    if if_match is None:
        raise PreconditionRequired("If-Match header is required", record["revision"])
    if re.fullmatch(r'"[0-9]+"', if_match) is None:
        raise InvalidRequest("If-Match must be a quoted decimal revision")
    if if_match != etag(record["revision"]):
        raise RevisionConflict(
            "The record was modified by another request",
            record["revision"],
        )


def unique_name(records: Iterable[dict], name: str, kind: str, current_id: str | None = None) -> str:
    name = name.strip()
    if any(row["name"] == name and row["id"] != current_id for row in records):
        raise DuplicateName(f"{kind} name '{name}' already exists")
    return name


def new_record(fields: dict) -> dict:
    now = utc_now()
    return {**fields, "id": opaque_id(), "created_at": now, "updated_at": now, "revision": 1}


def revised(record: dict, **fields) -> dict:
    return {**record, **fields, "updated_at": utc_now(), "revision": record["revision"] + 1}
