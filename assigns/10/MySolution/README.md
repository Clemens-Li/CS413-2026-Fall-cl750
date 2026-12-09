# Assign10 — Password-Authenticated LAMBDA-studio

This project combines the Assign09 REST library and studio with application-owned
accounts, Argon2id password verifiers, opaque server-side sessions, CSRF protection,
and a SQLite durable store. Source is never executed while database routes run;
collection cases execute through the real Assign07 `/rpc` LAMBDA3 service.

## Setup

Python 3.12 or newer:

```sh
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`. Register an account at `/register`, then sign in.
The studio is served from `/`.

Environment variables:

- `LAMBDA_DATABASE`: SQLite path, default `lambda_studio.sqlite3`.
- `LAMBDA_SECRET_KEY`: server-only key for signed CSRF contexts. Set a random secret for persistent deployments.
- `LAMBDA_APPLICATION_ORIGIN`: exact Origin, default `http://127.0.0.1:5000`.
- `LAMBDA_SECURE_COOKIES`: `1` for HTTPS deployments; default `0` for loopback HTTP only.

Do not place secrets or database backups in source control.

## Account and security policy

Usernames trim whitespace and compare case-insensitively. Acceptable names are
3-32 ASCII letters, digits, `_`, or `-`, beginning with an alphanumeric.
Passwords use NFC normalization and 15-256 Unicode code points. No composition
rules are imposed. `password`, `password123`, `123456789012345`, the documented
context phrase, and `letmein123456789` are blocked. Registration returns a
generic acknowledgement and login errors are generic.

Argon2id uses 19 MiB memory, 2 iterations, and 1 lane through `argon2-cffi`.
Each verifier contains algorithm and work parameters. Successful login can
upgrade an older verifier with `check_needs_rehash`.
On the development machine this configuration hashed a test password in about
21 ms.

Failed login/registration/password-change attempts are throttled with bounded
2-second-to-60-second delays keyed by normalized account and remote client.
Throttling cannot create a permanent account lockout.

## Sessions and CSRF

Session IDs contain 256 bits of random entropy. SQLite stores only SHA-256
verifiers and session metadata. The idle lifetime is 30 minutes and absolute
lifetime is 12 hours. Sign-in and password change rotate the session. Password
change revokes all other sessions. Logout revokes the current session.
Sessions survive process restart because this implementation stores them in
SQLite, and are invalidated if password change revokes them or expiry passes.

Cookies are HttpOnly, SameSite=Lax, Path=/, and Secure under HTTPS. `__Host-`
cookie names are used when `LAMBDA_SECURE_COOKIES=1`; loopback HTTP uses
narrowly named `lambda-session` and `lambda-csrf` cookies. Unsafe requests require
both exact Origin validation and `X-CSRF-Token`.

## Durable database and recovery

The SQLite database enables foreign keys, WAL journal mode, `FULL` synchronous
mode, and a busy timeout. Mutations commit inside a transaction before a success
response is returned.

Backup while the service is running:

```sh
python tools/backup_restore.py backup lambda_studio.sqlite3 outside/lambda-backup.sqlite3
```

Validate and restore:

```sh
python tools/backup_restore.py integrity outside/lambda-backup.sqlite3
python tools/backup_restore.py restore outside/lambda-backup.sqlite3 live-recovered.sqlite3
```

Validate the restored file before replacing a live database. Stop the service,
replace the database and, when present, its `-wal`/`-shm` files, then restart.
Backups contain password verifiers and account records, so restrict backup
filesystem access. Restore does not guarantee that backed-up sessions remain
usable: password changes, logout, revocation, and expiry are enforced on use.

The initial schema is created transactionally at startup; there is no automatic
destructive migration path. Account deletion is not implemented. Data retention
is therefore until operators remove or replace the database or implement an
account-deletion procedure. A future account deletion must remove owned records
and sessions in one transaction.

## Tests

```sh
python -m pytest -q
```

Test-to-requirement evidence is in `TESTING.md`.

## Backup/run/recovery commands

```sh
python app.py
python tools/backup_restore.py integrity lambda_studio.sqlite3
python tools/backup_restore.py backup lambda_studio.sqlite3 outside/backup.sqlite3
python tools/backup_restore.py restore outside/backup.sqlite3 live-recovered.sqlite3
```

## RPC and API

See `API.md`, `openapi.yaml`, and `Assig07/RPC.md`. The `/rpc` endpoint is public
and has no library/account access. It has a 64 KiB source limit and a 2-second
interpretation timeout.

## Project explanation

The browser uses an `AuthenticationAdapter` for sign-in and CSRF and a
`StorageAdapter` for REST requests. The server separates authentication logic,
HTTP transport, database domain rules, and SQLite persistence. A session cookie
resolves to an account ID; every library route derives ownership from that ID.
No owner ID is accepted from request content or URL query content.

Browser unsaved program/collection/case drafts remain in JavaScript state when
a `401` occurs. The UI shows an authentication prompt and does not discard the
draft. Collection results are associated with snapshots of case ID, source,
and expected outcome captured before execution.

The system deliberately lacks email verification, password reset, account
recovery, MFA, and production key/secret management. It is suitable for local
classroom use, not identity proofing or public production deployment.

## Architecture

```text
Browser studio
  |-- AuthenticationAdapter -> /api/v1/auth/* -> Password + session + CSRF
  |-- StorageAdapter --------> /api/v1/programs, /api/v1/collections
  |                                  |
  |                                  v
  |                            DatabaseService
  |                                  |
  |                                  v
  |                           SQLiteStore
  |
  `-- LAMBDA3 JSON-RPC client -> POST /rpc -> LAMBDA3
```
