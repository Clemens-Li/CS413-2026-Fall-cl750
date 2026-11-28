"""Validate the v1 request shape before passing data to the store."""
import json
import re
from typing import Any

from flask import request

from .rules import (
    DEFAULT_PAGE_SIZE, MAX_DESCRIPTION_CHARACTERS, MAX_PAGE_SIZE, MAX_SOURCE_CHARACTERS,
    StoreError, UnsupportedMedia,
)


def reject_nonfinite(value: str) -> None:
    raise ValueError(value)


def validate_json_object() -> dict[str, Any]:
    if request.mimetype != "application/json":
        raise UnsupportedMedia("Content-Type must be application/json")

    try:
        payload = json.loads(
            request.get_data(cache=False).decode("utf-8"),
            parse_constant=reject_nonfinite,
        )
    except (ValueError, RecursionError):
        raise StoreError("Malformed JSON")
    if not isinstance(payload, dict):
        raise StoreError("Request body must be a JSON object")
    return payload


def exact_fields(payload: dict[str, Any], required: set[str], optional: set[str]) -> None:
    allowed = required | optional
    unknown = set(payload) - allowed
    missing = required - set(payload)
    if unknown:
        raise StoreError(f"Unknown request fields: {', '.join(sorted(unknown))}")
    if missing:
        raise StoreError(f"Missing request fields: {', '.join(sorted(missing))}")


def validate_name(payload: dict[str, Any]) -> str:
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise StoreError("Name must be a nonempty string")
    return name.strip()


def validate_source(payload: dict[str, Any]) -> str:
    source = payload.get("source")
    if not isinstance(source, str) or not source.strip():
        raise StoreError("Source must be a nonempty string")
    if len(source) > MAX_SOURCE_CHARACTERS:
        raise StoreError(
            f"Source exceeds the {MAX_SOURCE_CHARACTERS}-character limit"
        )
    return source


def validate_description(payload: dict[str, Any]) -> str:
    description = payload.get("description", "")
    if not isinstance(description, str):
        raise StoreError("Description must be a string")
    if len(description) > MAX_DESCRIPTION_CHARACTERS:
        raise StoreError(
            f"Description exceeds the {MAX_DESCRIPTION_CHARACTERS}-character limit"
        )
    return description


def validate_expected(expected: Any) -> dict[str, Any]:
    if not isinstance(expected, dict):
        raise StoreError("Expected must be a tagged object")
    kind = expected.get("kind")
    if kind == "value":
        if set(expected) != {"kind", "value"} or not isinstance(expected.get("value"), str):
            raise StoreError("Invalid value expectation")
        return {"kind": "value", "value": expected["value"]}
    if kind == "error":
        if set(expected) != {"kind", "category"}:
            raise StoreError("Invalid error expectation")
        if expected.get("category") not in ("syntax", "type"):
            raise StoreError("Error category must be 'syntax' or 'type'")
        return {"kind": "error", "category": expected["category"]}
    raise StoreError("Expected kind must be 'value' or 'error'")


def validate_program_payload(payload: dict[str, Any]) -> dict[str, Any]:
    exact_fields(payload, {"name", "source"}, {"description"})
    return {
        "name": validate_name(payload),
        "source": validate_source(payload),
        "description": validate_description(payload),
    }


def validate_collection_payload(payload: dict[str, Any]) -> dict[str, Any]:
    exact_fields(payload, {"name"}, {"description"})
    return {
        "name": validate_name(payload),
        "description": validate_description(payload),
    }


def validate_case_payload(payload: dict[str, Any]) -> dict[str, Any]:
    exact_fields(payload, {"name", "source", "expected"}, {"description"})
    return {
        "name": validate_name(payload),
        "source": validate_source(payload),
        "expected": validate_expected(payload["expected"]),
        "description": validate_description(payload),
    }


def page_parameters() -> tuple[int, str | None]:
    if any(len(values) != 1 for _, values in request.args.lists()):
        raise StoreError("Each query parameter may appear only once")
    unknown = set(request.args.keys()) - {"limit", "cursor"}
    if unknown:
        raise StoreError(f"Unknown query parameters: {', '.join(sorted(unknown))}")
    raw_limit = request.args.get("limit", str(DEFAULT_PAGE_SIZE))
    raw_cursor = request.args.get("cursor")
    if not re.fullmatch(r"[0-9]{1,3}", raw_limit):
        raise StoreError("limit must be an integer")
    limit = int(raw_limit)
    if limit < 1 or limit > MAX_PAGE_SIZE:
        raise StoreError(
            f"limit must be between 1 and {MAX_PAGE_SIZE}"
        )
    if raw_cursor is not None and not 1 <= len(raw_cursor) <= 512:
        raise StoreError("Invalid cursor")
    return limit, raw_cursor
