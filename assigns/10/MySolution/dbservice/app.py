"""Flask HTTP transport for password-authenticated LAMBDA-studio."""

from __future__ import annotations

import logging
import secrets
import unicodedata
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import BadRequest, HTTPException, RequestEntityTooLarge

from .auth import AuthLayer, normalize_password, normalize_username, utc_now, iso
from .errors import ApiError
from .lambda_rpc import register_rpc_routes
from .service import DatabaseService
from .store import SQLiteStore
from .validation import (
    MAX_REQUEST_BYTES,
    validate_case,
    validate_collection,
    validate_identifier,
    validate_page_size,
    validate_program,
)

logger = logging.getLogger(__name__)


def create_app(store: SQLiteStore | None = None, database: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    app.config["APPLICATION_ORIGIN"] = __import__("os").environ.get("LAMBDA_APPLICATION_ORIGIN", "http://127.0.0.1:5000")
    app.config["SECURE_COOKIES"] = __import__("os").environ.get("LAMBDA_SECURE_COOKIES", "0") == "1"
    app.config["SECRET_KEY"] = __import__("os").environ.get("LAMBDA_SECRET_KEY", "development-only-change-in-production")
    app.json.sort_keys = False
    repository = store if store is not None else SQLiteStore(database or __import__("os").environ.get("LAMBDA_DATABASE", "lambda_studio.sqlite3"))
    auth = AuthLayer(repository, app.config["SECRET_KEY"])
    service = DatabaseService(repository)
    app.extensions["database_store"] = repository
    app.extensions["database_service"] = service
    app.extensions["auth"] = auth
    register_rpc_routes(app)
    studio_dir = Path(__file__).resolve().parent.parent / "studio"
    session_cookie_name = "__Host-lambda-session" if app.config["SECURE_COOKIES"] else "lambda-session"
    csrf_cookie_name = "__Host-lambda-csrf" if app.config["SECURE_COOKIES"] else "lambda-csrf"

    @app.get("/")
    def studio_home():
        return send_from_directory(studio_dir, "index.html")

    @app.get("/signin")
    @app.get("/register")
    def auth_page():
        return send_from_directory(studio_dir, "index.html")

    @app.get("/studio/<path:filename>")
    def studio_asset(filename: str):
        return send_from_directory(studio_dir, filename)

    @app.errorhandler(ApiError)
    def api_error(error: ApiError):
        response = jsonify(error.body())
        response.status_code = error.status
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_error: RequestEntityTooLarge):
        return jsonify({"error": {"code": "invalid_request", "message": "Request body exceeds the 1000000-byte limit."}}), 413

    @app.errorhandler(BadRequest)
    def malformed_json(_error: BadRequest):
        return jsonify({"error": {"code": "invalid_request", "message": "Malformed JSON request body."}}), 400

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        code = "record_not_found" if error.code == 404 else "method_not_allowed" if error.code == 405 else "invalid_request"
        return jsonify({"error": {"code": code, "message": error.name}}), error.code

    @app.errorhandler(Exception)
    def unexpected(error: Exception):
        logger.exception("Unexpected LAMBDA-studio service failure")
        return jsonify({"error": {"code": "internal_error", "message": "An unexpected server error occurred."}}), 500

    def json_body() -> dict[str, Any]:
        if request.mimetype != "application/json":
            raise ApiError(415, "unsupported_media_type", "Content-Type must be application/json.")
        value = request.get_json(silent=False)
        if not isinstance(value, dict):
            raise ApiError(400, "invalid_request", "Request body must be a JSON object.")
        return value

    def check_origin() -> None:
        origin = request.headers.get("Origin")
        if origin != app.config["APPLICATION_ORIGIN"]:
            raise ApiError(403, "csrf_validation_failed", "Origin validation failed.")

    def page_parameters() -> tuple[int, str | None]:
        unknown = set(request.args.keys()) - {"limit", "cursor"}
        if unknown:
            raise ApiError(400, "invalid_request", f"Unknown query parameter(s): {', '.join(sorted(unknown))}.")
        for key in request.args:
            if len(request.args.getlist(key)) != 1:
                raise ApiError(400, "invalid_request", f"Query parameter '{key}' may appear only once.")
        return validate_page_size(request.args.get("limit")), request.args.get("cursor")

    def require_session() -> tuple[str, str]:
        session_cookie = request.cookies.get(session_cookie_name)
        session = auth.get_session(session_cookie)
        if session is None:
            raise ApiError(401, "authentication_required", "Sign in to continue.")
        return session

    def require_csrf(account_id: str | None = None, csrf_verifier: str | None = None) -> None:
        check_origin()
        token = request.headers.get("X-CSRF-Token")
        if not token:
            raise ApiError(403, "csrf_validation_failed", "A valid CSRF token is required.")
        if account_id is None:
            context = request.cookies.get(csrf_cookie_name)
            if not context or not auth.valid_csrf_token(token, context):
                raise ApiError(403, "csrf_validation_failed", "A valid CSRF token is required.")
            return
        if "." not in token:
            raise ApiError(403, "csrf_validation_failed", "A valid CSRF token is required.")
        context = token.rsplit(".", 1)[0]
        if auth.verifier_hash(context) != csrf_verifier or not auth.valid_csrf_token(token, context):
            raise ApiError(403, "csrf_validation_failed", "A valid CSRF token is required.")

    def set_session_cookie(response, session_id: str) -> None:
        response.set_cookie(
            session_cookie_name, session_id, httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/",
        )

    def clear_session_cookie(response) -> None:
        response.set_cookie(
            session_cookie_name, "", httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/", expires=0,
        )

    def entity_response(key: str, row: dict[str, Any], status: int = 200):
        response = jsonify({key: row})
        response.status_code = status
        response.headers["ETag"] = f'"{row["revision"]}"'
        return response

    @app.get("/api/v1/health")
    def health():
        return jsonify({"status": "ok", "version": "1.0"})

    @app.get("/api/v1/auth/csrf")
    def csrf_bootstrap():
        context = secrets.token_urlsafe(24)
        token = auth.csrf_token(context)
        response = jsonify({"csrfToken": token})
        response.set_cookie(
            csrf_cookie_name, context, httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/", max_age=600,
        )
        return response

    @app.post("/api/v1/auth/register")
    def register():
        require_csrf()
        body = json_body()
        if set(body) - {"username", "password"}:
            raise ApiError(400, "invalid_request", "Unexpected registration fields.")
        username = normalize_username(body.get("username"))
        password = normalize_password(body.get("password"))
        key = username.casefold()
        client_key = request.remote_addr or "unknown"
        wait = auth.throttle.blocked(key, client_key)
        if wait:
            response = jsonify({"error": {"code": "rate_limited", "message": "Please try again later."}})
            response.status_code, response.headers["Retry-After"] = 429, str(wait)
            return response
        with repository.transaction() as connection:
            duplicate = connection.execute(
                "SELECT 1 FROM accounts WHERE username_normalized=?", (username.casefold(),)
            ).fetchone()
            if duplicate:
                auth.throttle.failure(key)
                auth.throttle.failure(client_key)
            else:
                account_id = secrets.token_urlsafe(24)
                now = iso(utc_now())
                try:
                    connection.execute(
                        "INSERT INTO accounts(id,username,username_normalized,password_verifier,created_at,updated_at)"
                        " VALUES(?,?,?,?,?,?)",
                        (account_id, username, username.casefold(), auth.hash_password(password), now, now),
                    )
                except Exception:
                    raise ApiError(500, "internal_error", "An unexpected server error occurred.")
                auth.throttle.success(key, client_key)
        return jsonify({"ok": True, "message": "If the account can be created, registration is complete."}), 201

    @app.post("/api/v1/auth/login")
    def login():
        require_csrf()
        body = json_body()
        if set(body) - {"username", "password"}:
            raise ApiError(400, "invalid_request", "Unexpected login fields.")
        username = normalize_username(body.get("username"))
        password = unicodedata_normalize(body.get("password"))
        client_key = request.remote_addr or "unknown"
        wait = auth.throttle.blocked(username.casefold(), client_key)
        if wait:
            return generic_login_failure(wait)
        with repository.connect() as connection:
            account = connection.execute(
                "SELECT id,password_verifier FROM accounts WHERE username_normalized=?", (username.casefold(),)
            ).fetchone()
        valid = account is not None and auth.verify_password(password, account["password_verifier"])
        if not valid:
            auth.throttle.failure(username.casefold())
            auth.throttle.failure(client_key)
            return generic_login_failure()
        auth.throttle.success(username.casefold(), client_key)
        session_id, csrf_token, _ = auth.create_session(account["id"])
        response = jsonify({"ok": True, "user": {"id": account["id"], "username": username}, "csrfToken": csrf_token})
        set_session_cookie(response, session_id)
        response.set_cookie(csrf_cookie_name, "", expires=0, path="/")
        return response

    def unicodedata_normalize(value):
        import unicodedata
        if not isinstance(value, str):
            return ""
        return unicodedata.normalize("NFC", value)

    def generic_login_failure(wait: int = 0):
        response = jsonify({"error": {"code": "invalid_credentials", "message": "Username or password is invalid."}})
        response.status_code = 401
        if wait:
            response.headers["Retry-After"] = str(wait)
        return response

    @app.post("/api/v1/auth/logout")
    def logout():
        account_id, csrf_verifier = require_session()
        require_csrf(account_id, csrf_verifier)
        auth.revoke_session(request.cookies.get(session_cookie_name))
        response = jsonify({"ok": True})
        clear_session_cookie(response)
        response.set_cookie(csrf_cookie_name, "", expires=0, path="/")
        return response

    @app.get("/api/v1/auth/me")
    def me():
        account_id, _ = require_session()
        with repository.connect() as connection:
            account = connection.execute("SELECT id,username FROM accounts WHERE id=?", (account_id,)).fetchone()
        if account is None:
            raise ApiError(401, "authentication_required", "Sign in to continue.")
        return jsonify({"user": {"id": account["id"], "username": account["username"]}})

    @app.put("/api/v1/auth/password")
    def password_change():
        account_id, csrf_verifier = require_session()
        require_csrf(account_id, csrf_verifier)
        body = json_body()
        if set(body) - {"currentPassword", "newPassword"}:
            raise ApiError(400, "invalid_request", "Unexpected password fields.")
        current = unicodedata_normalize(body.get("currentPassword"))
        new_password = normalize_password(body.get("newPassword"))
        client_key = request.remote_addr or "unknown"
        wait = auth.throttle.blocked(account_id, client_key)
        if wait:
            response = jsonify({"error": {"code": "rate_limited", "message": "Please try again later."}})
            response.status_code, response.headers["Retry-After"] = 429, str(wait)
            return response
        with repository.connect() as connection:
            account = connection.execute("SELECT password_verifier FROM accounts WHERE id=?", (account_id,)).fetchone()
        if account is None or not auth.verify_password(current, account["password_verifier"]):
            auth.throttle.failure(account_id)
            auth.throttle.failure(client_key)
            raise ApiError(401, "invalid_credentials", "Current password is invalid.")
        auth.throttle.success(account_id, client_key)
        verifier = auth.hash_password(new_password)
        with repository.transaction() as connection:
            connection.execute(
                "UPDATE accounts SET password_verifier=?,updated_at=? WHERE id=?", (verifier, iso(utc_now()), account_id)
            )
        auth.revoke_account_sessions(account_id)
        session_id, csrf_token, _ = auth.create_session(account_id)
        response = jsonify({"ok": True, "csrfToken": csrf_token})
        set_session_cookie(response, session_id)
        return response

    def authenticated():
        account_id, csrf_verifier = require_session()
        if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
            require_csrf(account_id, csrf_verifier)
        return account_id

    def program_response(row: dict[str, Any], status: int = 200):
        response = jsonify({"program": row})
        response.status_code = status
        response.headers["ETag"] = f'"{row["revision"]}"'
        return response

    def collection_response(row: dict[str, Any], status: int = 200):
        response = jsonify({"collection": row})
        response.status_code = status
        response.headers["ETag"] = f'"{row["revision"]}"'
        return response

    @app.route("/api/v1/programs", methods=["GET", "POST"])
    def programs():
        owner_id = authenticated()
        if request.method == "POST":
            return program_response(service.create_program(owner_id, validate_program(json_body())), 201)
        limit, cursor = page_parameters()
        return jsonify(service.list_records(owner_id, "programs", limit, cursor))

    @app.route("/api/v1/programs/<record_id>", methods=["GET", "PUT", "DELETE"])
    def program(record_id: str):
        owner_id = authenticated()
        record_id = validate_identifier(record_id)
        if request.method == "GET":
            return program_response(service.get_program(owner_id, record_id))
        if request.method == "PUT":
            return program_response(service.update_program(owner_id, record_id, validate_program(json_body()), request.headers.get("If-Match")))
        service.delete_program(owner_id, record_id, request.headers.get("If-Match"))
        return "", 204

    @app.route("/api/v1/collections", methods=["GET", "POST"])
    def collections():
        owner_id = authenticated()
        if request.method == "POST":
            return collection_response(service.create_collection(owner_id, validate_collection(json_body())), 201)
        limit, cursor = page_parameters()
        return jsonify(service.list_records(owner_id, "collections", limit, cursor))

    @app.route("/api/v1/collections/<collection_id>", methods=["GET", "PUT", "DELETE"])
    def collection(collection_id: str):
        owner_id = authenticated()
        collection_id = validate_identifier(collection_id)
        if request.method == "GET":
            return collection_response(service.get_collection(owner_id, collection_id))
        if request.method == "PUT":
            return collection_response(service.update_collection(owner_id, collection_id, validate_collection(json_body()), request.headers.get("If-Match")))
        service.delete_collection(owner_id, collection_id, request.headers.get("If-Match"))
        return "", 204

    @app.route("/api/v1/collections/<collection_id>/cases", methods=["POST"])
    def add_case(collection_id: str):
        owner_id = authenticated()
        return collection_response(
            service.add_case(owner_id, validate_identifier(collection_id), validate_case(json_body()), request.headers.get("If-Match")), 201
        )

    @app.route("/api/v1/collections/<collection_id>/cases/<case_id>", methods=["PUT", "DELETE"])
    def case(collection_id: str, case_id: str):
        owner_id = authenticated()
        collection_id = validate_identifier(collection_id)
        case_id = validate_identifier(case_id)
        if request.method == "PUT":
            row = service.update_case(owner_id, collection_id, case_id, validate_case(json_body()), request.headers.get("If-Match"))
        else:
            row = service.delete_case(owner_id, collection_id, case_id, request.headers.get("If-Match"))
        return collection_response(row)

    return app
