"""HTTP and JSON-RPC 2.0 envelope handling for the N-Queens service."""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, send_from_directory

from .streams import (
    MAX_BOARD_SIZE,
    MAX_EVENT_LIMIT,
    MIN_BOARD_SIZE,
    MIN_EVENT_LIMIT,
    STREAM_TTL_SECONDS,
    StreamManager,
    StreamNotFound,
)

logger = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 1_048_576
UNKNOWN_STREAM_CODE = -32001


class RpcFault(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(
    code: int,
    message: str,
    request_id: Any = None,
) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "error": {"code": code, "message": message},
        "id": request_id,
    }


def _valid_id(value: Any) -> bool:
    if value is None or isinstance(value, str):
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return not isinstance(value, float) or math.isfinite(value)
    return False


def _validate_envelope(value: Any) -> tuple[bool, Any]:
    if not isinstance(value, dict):
        return False, None
    request_id = value.get("id")
    if (
        value.get("jsonrpc") != "2.0"
        or not isinstance(value.get("method"), str)
        or ("id" in value and not _valid_id(request_id))
    ):
        return False, None
    return True, request_id


def _params(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RpcFault(-32602, "Invalid params")
    return value


def _exact_parameters(
    params: dict[str, Any],
    required: set[str],
) -> None:
    if set(params) != required:
        raise RpcFault(-32602, "Invalid params")


def _dispatch(method: str, raw_params: Any, streams: StreamManager) -> Any:
    methods = {
        "service.health",
        "queens.open",
        "queens.next",
        "queens.close",
    }
    if method not in methods:
        raise RpcFault(-32601, "Method not found")

    params = _params(raw_params)
    if method == "service.health":
        _exact_parameters(params, set())
        return {"status": "ok", "version": "1.0"}

    if method == "queens.open":
        _exact_parameters(params, {"size"})
        size = params["size"]
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or not MIN_BOARD_SIZE <= size <= MAX_BOARD_SIZE
        ):
            raise RpcFault(-32602, "Invalid params")
        return streams.open(size)

    if method == "queens.next":
        _exact_parameters(params, {"stream_id", "limit"})
        stream_id = params["stream_id"]
        limit = params["limit"]
        if not isinstance(stream_id, str) or not stream_id:
            raise RpcFault(-32602, "Invalid params")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not MIN_EVENT_LIMIT <= limit <= MAX_EVENT_LIMIT
        ):
            raise RpcFault(-32602, "Invalid params")
        return streams.next(stream_id, limit)

    _exact_parameters(params, {"stream_id"})
    stream_id = params["stream_id"]
    if not isinstance(stream_id, str) or not stream_id:
        raise RpcFault(-32602, "Invalid params")
    return streams.close(stream_id)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def create_app(streams: StreamManager | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    stream_manager = streams if streams is not None else StreamManager()
    web_root = Path(__file__).with_name("web")

    @app.errorhandler(413)
    def request_too_large(_error: Exception) -> tuple[Response, int]:
        return jsonify({"error": "Request body too large"}), 413

    @app.get("/")
    def index() -> Response:
        return send_from_directory(web_root, "index.html")

    @app.get("/<path:asset>")
    def web_asset(asset: str) -> Response:
        return send_from_directory(web_root, asset)

    @app.post("/rpc")
    def rpc() -> Response:
        if request.mimetype != "application/json":
            return jsonify({"error": "Content-Type must be application/json"}), 415

        try:
            payload = json.loads(
                request.get_data(cache=False).decode("utf-8"),
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return jsonify(_error(-32700, "Parse error")), 200

        valid, request_id = _validate_envelope(payload)
        if not valid:
            return jsonify(_error(-32600, "Invalid Request")), 200

        is_notification = "id" not in payload
        try:
            result = _dispatch(
                payload["method"],
                payload.get("params"),
                stream_manager,
            )
            response = {"jsonrpc": "2.0", "result": result, "id": request_id}
        except RpcFault as fault:
            response = _error(fault.code, fault.message, request_id)
        except StreamNotFound:
            response = _error(
                UNKNOWN_STREAM_CODE,
                "Unknown, closed, or expired stream ID",
                request_id,
            )
        except Exception:
            logger.exception("Unexpected N-Queens RPC failure")
            response = _error(-32603, "Internal error", request_id)

        if is_notification:
            return Response(status=204)
        return jsonify(response), 200

    app.config["STREAM_TTL_SECONDS"] = STREAM_TTL_SECONDS
    return app
