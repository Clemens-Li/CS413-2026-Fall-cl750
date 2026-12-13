"""Flask HTTP transport for password-authenticated LAMBDA-studio."""

from __future__ import annotations

import logging
import os
from urllib.parse import urlsplit
import secrets
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import BadRequest, HTTPException, RequestEntityTooLarge

from .auth import CSRF_SECONDS, AuthLayer, login_password, normalize_password, normalize_username, utc_now, iso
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
    app.config["APPLICATION_ORIGIN"] = os.environ.get("LAMBDA_APPLICATION_ORIGIN", "http://127.0.0.1:5000")
    origin = urlsplit(app.config["APPLICATION_ORIGIN"])
    loopback = origin.hostname in {"localhost", "127.0.0.1", "::1"}
    if origin.scheme not in {"https", "http"} or not origin.hostname or origin.path or origin.query or origin.fragment or origin.username or origin.password:
        raise ValueError("Configure a single application origin without a path or credentials.")
    if origin.scheme == "http" and not loopback:
        raise ValueError("HTTP development requires a loopback origin.")
    app.config["SECURE_COOKIES"] = origin.scheme == "https" or os.environ.get("LAMBDA_SECURE_COOKIES") == "1"
    secret = os.environ.get("LAMBDA_SECRET_KEY")
    if not loopback and (not secret or len(secret) < 32):
        raise ValueError("Configure a random deployment key of at least 32 characters.")
    app.config["SECRET_KEY"] = secret or secrets.token_urlsafe(32)
    app.json.sort_keys = False
    repository = store if store is not None else SQLiteStore(database or os.environ.get("LAMBDA_DATABASE", "lambda_studio.sqlite3"))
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

    @app.after_request
    def prevent_account_caching(response):
        if request.path.startswith("/api/"):
            response.cache_control.no_store = True
        return response

    @app.errorhandler(ApiError)
    def api_error(error: ApiError):
        response = jsonify(error.body())
        response.status_code = error.status
        if error.current_revision is not None:
            response.set_etag(str(error.current_revision))
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_error: RequestEntityTooLarge):
        del _error
        return jsonify({"error": {"code": "invalid_request", "message": "Request body exceeds the 1000000-byte limit."}}), 413

    @app.errorhandler(BadRequest)
    def malformed_json(_error: BadRequest):
        del _error
        return jsonify({"error": {"code": "invalid_request", "message": "Malformed JSON request body."}}), 400

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        code = "record_not_found" if error.code == 404 else "method_not_allowed" if error.code == 405 else "invalid_request"
        return jsonify({"error": {"code": code, "message": error.name}}), error.code

    @app.errorhandler(Exception)
    def unexpected(error: Exception):
        logger.error("Unexpected LAMBDA-studio service failure (%s)", type(error).__name__)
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
        if account_id is None:
            valid = auth.valid_csrf_token(token, anonymous=request.cookies.get(csrf_cookie_name))
        else:
            valid = auth.valid_csrf_token(token, session_verifier=csrf_verifier)
        if not valid:
            raise ApiError(403, "csrf_validation_failed", "A valid CSRF token is required.")

    def set_session_cookie(response, session_id: str) -> None:
        response.set_cookie(
            session_cookie_name, session_id, httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/", max_age=auth.absolute_seconds,
        )

    def clear_named_cookie(response, name: str) -> None:
        response.set_cookie(
            name, "", httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/", expires=0,
        )

    def clear_session_cookie(response) -> None:
        clear_named_cookie(response, session_cookie_name)

    def rate_limited(wait: int):
        response = jsonify({"error": {"code": "rate_limited", "message": "Please try again later."}})
        response.status_code = 429
        response.headers["Retry-After"] = str(wait)
        return response

    @app.get("/api/v1/health")
    def health():
        return jsonify({"status": "ok", "version": "1.0"})

    @app.get("/api/v1/auth/csrf")
    def csrf_bootstrap():
        # Browsers normally send Referer instead of Origin for same-origin GET.
        if "Origin" in request.headers or not request.referrer:
            check_origin()
        else:
            try:
                referrer = urlsplit(request.referrer)
                referrer_origin = f"{referrer.scheme}://{referrer.netloc}"
            except ValueError:
                raise ApiError(403, "csrf_validation_failed", "Origin validation failed.") from None
            if referrer_origin != app.config["APPLICATION_ORIGIN"]:
                raise ApiError(403, "csrf_validation_failed", "Origin validation failed.")
        cookie = request.cookies.get(session_cookie_name)
        if auth.get_session(cookie):
            token = auth.refresh_session_csrf(cookie)
            if token:
                response = jsonify({"csrfToken": token})
                response.cache_control.no_store = True
                return response
        context = auth.anonymous_context()
        response = jsonify({"csrfToken": auth.csrf_token(context)})
        response.cache_control.no_store = True
        response.set_cookie(
            csrf_cookie_name, context, httponly=True, secure=app.config["SECURE_COOKIES"],
            samesite="Lax", path="/", max_age=CSRF_SECONDS,
        )
        return response

    @app.post("/api/v1/auth/register")
    def register():
        require_csrf(*(auth.get_session(request.cookies.get(session_cookie_name)) or ()))
        wait = auth.throttle.attempt((f"register-client:{request.remote_addr}", 20))
        if wait:
            return rate_limited(wait)
        body = json_body()
        if set(body) - {"username", "password"}:
            raise ApiError(400, "invalid_request", "Unexpected registration fields.")
        username = normalize_username(body.get("username"))
        # Charge identical quotas for new and existing usernames to keep the reply generic.
        wait = auth.throttle.attempt((f"register-account:{username.casefold()}", 3))
        if wait:
            return rate_limited(wait)
        password = normalize_password(body.get("password"))
        verifier = auth.hasher.hash(password)
        with repository.transaction() as connection:
            now = iso(utc_now())
            connection.execute(
                "INSERT INTO accounts(id,username,username_normalized,password_verifier,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?) ON CONFLICT(username_normalized) DO NOTHING",
                (secrets.token_urlsafe(24), username, username.casefold(), verifier, now, now),
            )
        return jsonify({"ok": True, "message": "If the account can be created, registration is complete."}), 201

    @app.post("/api/v1/auth/login")
    def login():
        require_csrf(*(auth.get_session(request.cookies.get(session_cookie_name)) or ()))
        body = json_body()
        if set(body) - {"username", "password"}:
            raise ApiError(400, "invalid_request", "Unexpected login fields.")
        username = normalize_username(body.get("username"))
        wait = auth.throttle.attempt((f"login-client:{request.remote_addr}", 30),
                                     (f"login-account:{username.casefold()}", 15))
        if wait:
            return rate_limited(wait)
        account_key = f"account:{username.casefold()}"
        client_key = f"client:{request.remote_addr or 'unknown'}"
        client_wait = auth.throttle.retry_after(client_key)
        if client_wait:
            return rate_limited(client_wait)
        password = login_password(body.get("password"))
        account_wait = auth.throttle.retry_after(account_key)
        if account_wait:
            return rate_limited(account_wait)
        if password is None:
            auth.throttle.failure(account_key)
            auth.throttle.failure(client_key)
            return generic_login_failure()
        with repository.connect() as connection:
            account = connection.execute(
                "SELECT id,username,password_verifier FROM accounts WHERE username_normalized=?",
                (username.casefold(),),
            ).fetchone()
        verifier = account["password_verifier"] if account is not None else auth.dummy_verifier
        valid = auth.verify_password(password, verifier) and account is not None
        if not valid:
            auth.throttle.failure(account_key)
            auth.throttle.failure(client_key)
            return generic_login_failure()
        auth.throttle.success(account_key, client_key)
        session_id, csrf_token = auth.login_session(
            account["id"], password, account["password_verifier"], request.cookies.get(session_cookie_name),
        )
        response = jsonify({"ok": True, "user": {"id": account["id"], "username": account["username"]}, "csrfToken": csrf_token})
        set_session_cookie(response, session_id)
        clear_named_cookie(response, csrf_cookie_name)
        return response

    def generic_login_failure():
        response = jsonify({"error": {"code": "invalid_credentials", "message": "Username or password is invalid."}})
        response.status_code = 401
        return response

    @app.post("/api/v1/auth/logout")
    def logout():
        account_id, csrf_verifier = require_session()
        require_csrf(account_id, csrf_verifier)
        auth.revoke_session(request.cookies.get(session_cookie_name))
        response = jsonify({"ok": True})
        clear_session_cookie(response)
        clear_named_cookie(response, csrf_cookie_name)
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
        wait = auth.throttle.attempt((f"change-client:{request.remote_addr}", 30),
                                     (f"change-account:{account_id}", 15))
        if wait:
            return rate_limited(wait)
        new_password = normalize_password(body.get("newPassword"))
        client_key = f"client:{request.remote_addr or 'unknown'}"
        account_key = f"password:{account_id}"
        client_wait = auth.throttle.retry_after(client_key)
        if client_wait:
            return rate_limited(client_wait)
        current = login_password(body.get("currentPassword"))
        account_wait = auth.throttle.retry_after(account_key)
        if account_wait:
            return rate_limited(account_wait)
        with repository.connect() as connection:
            account = connection.execute("SELECT password_verifier FROM accounts WHERE id=?", (account_id,)).fetchone()
        valid = account is not None and current is not None and auth.verify_password(current, account["password_verifier"])
        if not valid:
            auth.throttle.failure(account_key)
            auth.throttle.failure(client_key)
            raise ApiError(401, "invalid_credentials", "Current password is invalid.")
        auth.throttle.success(account_key, client_key)
        try:
            verifier = auth.hasher.hash(new_password)
        except Exception:
            raise ApiError(500, "internal_error", "An unexpected server error occurred.") from None
        session_id, csrf_token = auth.change_password(account_id, account["password_verifier"], verifier)
        response = jsonify({"ok": True, "csrfToken": csrf_token})
        set_session_cookie(response, session_id)
        return response

    def authenticated():
        account_id, csrf_verifier = require_session()
        if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
            require_csrf(account_id, csrf_verifier)
        if request.args and not (request.endpoint in {"programs", "collections"} and request.method in {"GET", "HEAD"}):
            raise ApiError(400, "invalid_request", "This operation takes no query parameters.")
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
        if request.method in {"GET", "HEAD"}:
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
        if request.method in {"GET", "HEAD"}:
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
