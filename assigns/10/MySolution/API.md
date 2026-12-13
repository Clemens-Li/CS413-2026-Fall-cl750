# LAMBDA-studio HTTP contract

The local origin is `http://127.0.0.1:5000`. GET requests to `/`, `/signin`, `/register` and `/studio/*` are public. The REST routes below use JSON and the prefix `/api/v1`. [OpenAPI 3.1](openapi.yaml) describes each operation. Public `POST /rpc` uses the separate [Assign07 JSON-RPC contract](Assig07/RPC.md). It receives no library authority, accepts at most 65,536 UTF-8 bytes of nonblank source and limits interpretation to two seconds per call.

## Authentication

| Method | Path | Required | Request → success |
|---|---|---|---|
| GET | `/health` | Public | 200 `{"status":"ok","version":"1.0"}` |
| GET | `/auth/csrf` | Public, exact Origin or same-origin Referer when Origin is absent | 200 `{"csrfToken":"<token>"}`, sets a context cookie if anonymous |
| POST | `/auth/register` | Origin and CSRF | Credentials → 201 generic acknowledgement |
| POST | `/auth/login` | Origin and CSRF | Credentials → 200 user, new cookie and token |
| POST | `/auth/logout` | Session, Origin and CSRF | No body → 200 `{"ok":true}`, revokes the row and clears cookies |
| GET | `/auth/me` | Session | 200 `{"user":{"id":"account-A","username":"alice"}}` |
| PUT | `/auth/password` | Session, Origin and CSRF | Current and new passwords → 200 `{"ok":true,"csrfToken":"<fresh-token>"}` and a new cookie |

Usernames are trimmed, matched against `[A-Za-z0-9][A-Za-z0-9_-]{2,31}` in full and compared case-insensitively. Passwords use NFC and 15–256 Unicode code points. The [password policy](README.md#account-and-security-policy) lists the blocklist and rate limits. New accounts and duplicate names receive the same acknowledgement and consume identical quotas. The response cannot confirm availability. A validly formatted unknown username and an incorrect password both yield 401 `invalid_credentials`.

A bootstrap returns a signed token valid for up to 600 seconds. Anonymous registration and sign-in require the matching HttpOnly `lambda-csrf` cookie. When already signed in, bootstrap returns a token for that session instead. Send the entire JSON `csrfToken` value as one `X-CSRF-Token` header, without quotes or a prefix. Use exact Origin on every REST write. Read the replacement token after login and password change. Previous contexts fail. Refresh via bootstrap after expiration or a server key change.

The server generates 256 random session bits. SQLite stores SHA-256 verifiers, owner, activity, deadlines and revocation. Cookie attributes are HttpOnly, SameSite=Lax and Path=/ without Domain. HTTPS adds Secure and prefixes both cookie names with `__Host-`. HTTP is only for loopback. A session survives an ordinary restart within its 30-minute idle and 12-hour absolute deadlines. Login replaces the presented session. Password change verifies the old password and revokes all prior sessions. Restore strips all sessions. No credentialed cross-origin access is enabled.

### Account sequence

All values in angle brackets stand for private values. The browser handles Cookie and Set-Cookie automatically. Examples below show the local HTTP names.

```http
GET /api/v1/auth/csrf
Origin: http://127.0.0.1:5000

HTTP/1.1 200 OK
Set-Cookie: lambda-csrf=<context>; Max-Age=600; HttpOnly; Path=/; SameSite=Lax

{"csrfToken":"<anonymous-token>"}

POST /api/v1/auth/register
Origin: http://127.0.0.1:5000
Content-Type: application/json
Cookie: lambda-csrf=<context>
X-CSRF-Token: <anonymous-token>

{"username":"alice","password":"<password-placeholder>"}

HTTP/1.1 201 Created

{"ok":true,"message":"If the account can be created, registration is complete."}

POST /api/v1/auth/login
Origin: http://127.0.0.1:5000
Content-Type: application/json
Cookie: lambda-csrf=<context>
X-CSRF-Token: <anonymous-token>

{"username":"alice","password":"<password-placeholder>"}

HTTP/1.1 200 OK
Set-Cookie: lambda-session=<opaque>; Max-Age=43200; HttpOnly; Path=/; SameSite=Lax

{"ok":true,"user":{"id":"account-A","username":"alice"},"csrfToken":"<session-token>"}

PUT /api/v1/auth/password
Origin: http://127.0.0.1:5000
Content-Type: application/json
Cookie: lambda-session=<opaque>
X-CSRF-Token: <session-token>

{"currentPassword":"<old-password-placeholder>","newPassword":"<new-password-placeholder>"}
```

## Library operations

Every row requires a valid session. All writes additionally require Origin and CSRF. The server supplies the owner ID. A case inherits its collection's owner. Missing or foreign resources return the same 404 before the revision check. SQLite commits each complete mutation before success. The REST service stores source as text and never executes it.

| Method | Path | Body | If-Match | Response |
|---|---|---|---|---|
| POST | `/programs` | Program input | — | 201 program |
| GET | `/programs` | — | — | 200 program page |
| GET | `/programs/{id}` | — | — | 200 program |
| PUT | `/programs/{id}` | Program input | Program | 200 program |
| DELETE | `/programs/{id}` | — | Program | 204 empty |
| POST | `/collections` | Collection input | — | 201 collection with no cases |
| GET | `/collections` | — | — | 200 collection page |
| GET | `/collections/{id}` | — | — | 200 collection |
| PUT | `/collections/{id}` | Collection input | Collection | 200 collection, cases preserved |
| DELETE | `/collections/{id}` | — | Collection | 204 empty, cases removed |
| POST | `/collections/{id}/cases` | Case input | Collection | 201 collection with case appended |
| PUT | `/collections/{id}/cases/{case_id}` | Case input | Collection | 200 collection, case ID and position preserved |
| DELETE | `/collections/{id}/cases/{case_id}` | — | Collection | 200 collection, remaining order preserved |

Program input requires `name` and `source`. Collection input requires `name`. Case input requires `name`, `source` and `expected`. All accept an optional string `description` defaulting to `""`. Reject extra fields, including owner IDs. Bodies are at most 1,000,000 bytes. Descriptions can have 2,000 characters. Names are trimmed, nonblank and at most 200 characters. Uniqueness is case-sensitive within an account's programs, within its collections, or within one collection's cases. Source and expected values are nonempty strings of at most 100,000 characters. A case stores its own source even if a program is later deleted.

```json
{"name":"sum","source":"20 + 22","expected":{"kind":"value","value":"42"}}
```

The other exact expectation shapes are `{"kind":"error","category":"syntax"}` and `{"kind":"error","category":"type"}`. Only -32010 and -32011 match those respective categories. Transport failures and timeouts fail the case.

IDs are opaque strings of at most 128 characters. A single record response wraps the record in `program` or `collection` and has a strong ETag. A page contains full unwrapped records in ascending ID order and `next_cursor` (string or null). The only list parameters are `limit` (1–100, default 50) and `cursor` (at most 256 characters), each at most once. On the first multi-page read, SQLite stores the complete ordered account snapshot. Tokens identify a snapshot and offset, and only work for that user and resource kind until restart. Later writes do not affect the chain. A single-page read needs no saved snapshot. An account may hold 10,000 programs, collections and cases combined, with up to 500 cases per collection.

### Save, list, read and change

```http
POST /api/v1/programs
Origin: http://127.0.0.1:5000
Content-Type: application/json
Cookie: lambda-session=<opaque>
X-CSRF-Token: <session-token>

{"name":"sum","source":"20 + 22"}

HTTP/1.1 201 Created
ETag: "1"

{"program":{"id":"p1","name":"sum","description":"","source":"20 + 22","revision":1,"created_at":"2026-12-13T12:00:00.000Z","updated_at":"2026-12-13T12:00:00.000Z"}}
```

With the same session, `GET /api/v1/programs/p1` returns 200 with this same body and ETag. `GET /api/v1/programs?limit=1` returns 200 with the following page when this is the only record.

```json
{"items":[{"id":"p1","name":"sum","description":"","source":"20 + 22","revision":1,"created_at":"2026-12-13T12:00:00.000Z","updated_at":"2026-12-13T12:00:00.000Z"}],"next_cursor":null}
```

With the same write headers plus `If-Match: "1"`, `PUT /api/v1/programs/p1` with `{"name":"sum","source":"21 + 21"}` returns 200 and `ETag: "2"`. Each accepted update advances one revision. `DELETE /api/v1/programs/p1` with `If-Match: "2"` then returns 204 without a body.

After `POST /api/v1/collections` with `{"name":"checks"}`, append the sample case above to `/api/v1/collections/c1/cases` with the new collection's `If-Match: "1"`. The 201 response carries `ETag: "2"` and a complete ordered collection.

```json
{"collection":{"id":"c1","name":"checks","description":"","revision":2,"created_at":"2026-12-13T12:00:00.000Z","updated_at":"2026-12-13T12:01:00.000Z","cases":[{"id":"k1","name":"sum","description":"","source":"20 + 22","expected":{"kind":"value","value":"42"}}]}}
```

## Error responses

| Situation | HTTP | JSON response |
|---|---|---|
| Missing or expired cookie on GET programs | 401 | `{"error":{"code":"authentication_required","message":"Sign in to continue."}}` |
| Missing token on an authenticated write | 403 | `{"error":{"code":"csrf_validation_failed","message":"A valid CSRF token is required."}}` |
| Account B reads A's `/api/v1/programs/p1` | 404 | `{"error":{"code":"record_not_found","message":"The requested record was not found."}}` |
| PUT sends revision 1 after revision 2 committed | 409 | `{"error":{"code":"revision_conflict","message":"The record changed since it was read.","current_revision":2}}` |

Other codes are 400 for invalid fields, username, password policy, JSON or cursor, 405 for unsupported methods, 409 for `duplicate_name` or `capacity_limit`, 413 for oversize input, 415 for unsupported media, 428 for `precondition_required`, 429 for `rate_limited` with `Retry-After` seconds, and 500 for `internal_error`. Stale and missing preconditions return the current revision. No API error redirects to HTML.
