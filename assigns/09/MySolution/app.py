from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.exceptions import BadRequest, MethodNotAllowed, RequestEntityTooLarge

from .lambda_service import forward_rpc
from .rules import RecordNotFound, StoreError, check_revision, etag
from .store import InMemoryStore, Store
from .validation import (
    page_parameters, validate_case_payload, validate_collection_payload,
    validate_json_object, validate_program_payload,
)

logger = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 1_048_576


def error_body(code: str, message: str, current_revision: int | None = None) -> dict[str, Any]:
    detail: dict[str, Any] = {"code": code, "message": message}
    if current_revision is not None:
        detail["current_revision"] = current_revision
    return {"error": detail}


def create_app(store: Store | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.url_map.merge_slashes = False
    app.config["PROVIDE_AUTOMATIC_OPTIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    backend = store if store is not None else InMemoryStore()
    app.config["LAMBDA_RPC_URL"] = os.environ.get("LAMBDA_RPC_URL", "http://127.0.0.1:8001/rpc")

    @app.before_request
    def validate_transport():
        if request.url_rule is None or not request.path.startswith("/api/v1/"):
            return
        if request.content_length is not None and request.content_length > MAX_REQUEST_BYTES:
            raise RequestEntityTooLarge()
        if request.content_length is None and request.environ.get("wsgi.input_terminated"):
            # With chunked transfer there is no declared length. Probe one extra byte.
            request.max_content_length = MAX_REQUEST_BYTES + 1
            if len(request.get_data()) > MAX_REQUEST_BYTES:
                raise RequestEntityTooLarge()
        if request.args and request.endpoint not in {"list_programs", "list_collections"}:
            raise StoreError("This route does not accept query parameters")
        if request.method in {"GET", "HEAD", "DELETE"} and request.get_data():
            raise StoreError("This method takes no request body")

    @app.errorhandler(BadRequest)
    def bad_request(_error):
        return jsonify(error_body("invalid_request", "Malformed HTTP request")), 400

    @app.errorhandler(413)
    def request_too_large(_error: Exception):
        body = error_body("capacity_limit", "Request body is too large")
        return jsonify(body), 413

    @app.errorhandler(404)
    def missing_route(_error: Exception):
        return jsonify(error_body("record_not_found", "Route or record not found")), 404

    @app.errorhandler(405)
    def method_not_allowed(error: MethodNotAllowed):
        response = jsonify(error_body("invalid_request", "Method not allowed"))
        response.headers["Allow"] = ", ".join(sorted(error.valid_methods or []))
        return response, 405

    @app.errorhandler(StoreError)
    def store_error(error: StoreError):
        response = jsonify(error_body(error.code, error.message, error.current_revision))
        if error.current_revision is not None:
            response.headers["ETag"] = etag(error.current_revision)
        return response, error.status

    @app.errorhandler(Exception)
    def unexpected(error: Exception):
        logger.exception("Unexpected database service failure")
        return jsonify(error_body("internal_error", "An internal server error occurred")), 500

    def successful_record(response_data: dict[str, Any], record: dict[str, Any], status: int = 200):
        response = jsonify(response_data)
        response.status_code = status
        response.headers["ETag"] = etag(record["revision"])
        return response

    web_dir = Path(__file__).resolve().parent / "web"

    @app.get("/")
    def index():
        return send_from_directory(web_dir, "index.html")

    @app.get("/app.js")
    def app_js():
        return send_from_directory(web_dir, "app.js")

    @app.get("/adapters.js")
    def adapters_js():
        return send_from_directory(web_dir, "adapters.js")

    @app.get("/styles.css")
    def styles():
        return send_from_directory(web_dir, "styles.css")

    @app.get("/api/v1/health")
    def health():
        return jsonify({"status": "ok", "version": "1.0"}), 200

    @app.post("/api/v1/programs")
    def create_program():
        record = backend.create_program(validate_program_payload(validate_json_object()))
        return successful_record({"program": record}, record, 201)

    @app.get("/api/v1/programs")
    def list_programs():
        limit, cursor = page_parameters()
        return jsonify(backend.list_programs(limit, cursor)), 200

    @app.get("/api/v1/programs/<record_id>")
    def get_program(record_id: str):
        record = backend.get_program(record_id)
        return successful_record({"program": record}, record)

    @app.put("/api/v1/programs/<record_id>")
    def update_program(record_id: str):
        check_revision(backend.get_program(record_id), request.headers.get("If-Match"))
        record = backend.update_program(
            record_id,
            request.headers.get("If-Match"),
            validate_program_payload(validate_json_object()),
        )
        return successful_record({"program": record}, record)

    @app.delete("/api/v1/programs/<record_id>")
    def delete_program(record_id: str):
        backend.delete_program(record_id, request.headers.get("If-Match"))
        return Response(status=204, headers={"ETag": request.headers["If-Match"]})

    @app.post("/api/v1/collections")
    def create_collection():
        record = backend.create_collection(validate_collection_payload(validate_json_object()))
        return successful_record({"collection": record}, record, 201)

    @app.get("/api/v1/collections")
    def list_collections():
        limit, cursor = page_parameters()
        return jsonify(backend.list_collections(limit, cursor)), 200

    @app.get("/api/v1/collections/<record_id>")
    def get_collection(record_id: str):
        record = backend.get_collection(record_id)
        return successful_record({"collection": record}, record)

    @app.put("/api/v1/collections/<record_id>")
    def update_collection(record_id: str):
        check_revision(backend.get_collection(record_id), request.headers.get("If-Match"))
        record = backend.update_collection(
            record_id,
            request.headers.get("If-Match"),
            validate_collection_payload(validate_json_object()),
        )
        return successful_record({"collection": record}, record)

    @app.delete("/api/v1/collections/<record_id>")
    def delete_collection(record_id: str):
        backend.delete_collection(record_id, request.headers.get("If-Match"))
        return Response(status=204, headers={"ETag": request.headers["If-Match"]})

    @app.post("/api/v1/collections/<record_id>/cases")
    def add_case(record_id: str):
        check_revision(backend.get_collection(record_id), request.headers.get("If-Match"))
        record = backend.add_case(
            record_id,
            request.headers.get("If-Match"),
            validate_case_payload(validate_json_object()),
        )
        return successful_record({"collection": record}, record, 201)

    @app.put("/api/v1/collections/<record_id>/cases/<case_id>")
    def update_case(record_id: str, case_id: str):
        collection = backend.get_collection(record_id)
        if not any(case["id"] == case_id for case in collection["cases"]):
            raise RecordNotFound("Case not found")
        check_revision(collection, request.headers.get("If-Match"))
        record = backend.update_case(
            record_id,
            case_id,
            request.headers.get("If-Match"),
            validate_case_payload(validate_json_object()),
        )
        return successful_record({"collection": record}, record)

    @app.delete("/api/v1/collections/<record_id>/cases/<case_id>")
    def delete_case(record_id: str, case_id: str):
        record = backend.delete_case(
            record_id,
            case_id,
            request.headers.get("If-Match"),
        )
        return successful_record({"collection": record}, record)

    @app.post("/rpc")
    def lambda_rpc():
        if request.mimetype != "application/json":
            return jsonify(error_body("invalid_request", "Content-Type must be application/json")), 415
        return forward_rpc(app.config["LAMBDA_RPC_URL"], request.get_data())

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, use_reloader=False)
