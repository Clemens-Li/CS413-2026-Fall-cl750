# LAMBDA-studio Assign10 API

Base URL: `http://127.0.0.1:5000`. Requests and responses use JSON where shown.
The public JSON-RPC service is `POST /rpc`; see `Assig07/RPC.md`.

## Authentication and browser security

- Username: trim surrounding whitespace, 3-32 ASCII letters/digits/`_`/`-`, first character alphanumeric. Lookup is case-insensitive.
- Password: NFC-normalized, 15-256 Unicode code points. Passwords are Argon2id hashes; no plaintext or fast hash is stored.
- Sessions use 256-bit opaque IDs. Only SHA-256 verifiers are stored in SQLite. Idle lifetime is 30 minutes; absolute lifetime is 12 hours.
- Cookie name: `__Host-lambda-session` over HTTPS, or `lambda-session` for loopback HTTP testing. Cookies are `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` when configured.
- Unsafe methods require `X-CSRF-Token` and an exact `Origin` match. `GET /api/v1/auth/csrf` establishes an anonymous short-lived context and returns `csrfToken`.
- Login and password change replace CSRF context/session. Logout revokes and clears the session.

## Route table

| Method | Route | Access |
|---|---|---|
| GET | `/api/v1/health` | Public |
| GET | `/api/v1/auth/csrf` | Public bootstrap |
| POST | `/api/v1/auth/register` | Public; CSRF and Origin |
| POST | `/api/v1/auth/login` | Public; CSRF and Origin |
| POST | `/api/v1/auth/logout` | Session; CSRF and Origin |
| GET | `/api/v1/auth/me` | Session |
| PUT | `/api/v1/auth/password` | Session; CSRF and Origin |
| GET/POST | `/api/v1/programs` | Session |
| GET/PUT/DELETE | `/api/v1/programs/{id}` | Session |
| GET/POST | `/api/v1/collections` | Session |
| GET/PUT/DELETE | `/api/v1/collections/{id}` | Session |
| POST | `/api/v1/collections/{id}/cases` | Session |
| PUT/DELETE | `/api/v1/collections/{id}/cases/{case_id}` | Session |
| POST | `/rpc` | Public separate LAMBDA3 service |

All library mutations use `If-Match: "<revision>"` and return `ETag: "<revision>"`.
Programs and collections are owned by the server-validated account ID. Cross-account lookup returns `404 record_not_found`.
Lists use snapshots with account-bound cursors. Capacity is 10,000 records per account and 500 cases per collection.

## Error envelope

```json
{"error":{"code":"authentication_required","message":"Sign in to continue."}}
```

Status behavior: `401` missing/invalid/expired/revoked session, `403` CSRF/origin failure, `404` missing or inaccessible record,
`409` duplicate/stale/capacity conflict, `428` missing ETag, `400` validation, `413` oversized body, `415` wrong media type,
and `500` internal failure.

## Examples

Registration placeholder password:

```text
GET /api/v1/auth/csrf
POST /api/v1/auth/register
X-CSRF-Token: <ANONYMOUS_CSRF_TOKEN>
{"username":"alice","password":"<password-placeholder>"}
```

Sign-in:

```text
POST /api/v1/auth/login
Cookie: lambda-csrf=<HTTPONLY_CONTEXT>
X-CSRF-Token: <ANONYMOUS_CSRF_TOKEN>
{"username":"alice","password":"<password-placeholder>"}
```

The response sets an HttpOnly session cookie and returns a fresh session-bound `csrfToken`.

Authenticated mutation:

```text
POST /api/v1/programs
Cookie: lambda-session=<OPAQUE_SESSION_COOKIE>
X-CSRF-Token: <SESSION_CSRF_TOKEN>
{"name":"factorial","source":"6 * 7"}
```

Missing session:

```json
{"error":{"code":"authentication_required","message":"Sign in to continue."}}
```

Failed CSRF/origin:

```json
{"error":{"code":"csrf_validation_failed","message":"Origin validation failed."}}
```

Stale write:

```json
{"error":{"code":"revision_conflict","message":"The record changed since it was read.","current_revision":2}}
```
