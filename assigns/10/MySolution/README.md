# LAMBDA-studio · CS413 Assignment 10

This local app saves LAMBDA source and ordered test cases in a per-account SQLite library. Only the separate Assign07 JSON-RPC service runs source. The [explanation](EXPLANATION.md), [presentation](Presentation.html), [test results](TESTING.md), [REST contract](API.md), [OpenAPI specification](openapi.yaml) and [RPC contract](Assig07/RPC.md) are included here.

## Start the studio

Run these commands from `assigns/10/MySolution` using Python 3.12 or newer. A fresh virtual environment is recommended.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Use [the local studio](http://127.0.0.1:5000/), [registration](http://127.0.0.1:5000/register) or [sign-in](http://127.0.0.1:5000/signin). Use the exact address including the port. The [health endpoint](http://127.0.0.1:5000/api/v1/health) is public. The studio calls `/api/v1/auth/*`, `/api/v1/programs`, `/api/v1/collections` and `POST /rpc` on the same server.

1. Choose a new local username and a unique password. Click **Register**, then **Sign in**. A duplicate name receives the same reply to protect account privacy.
2. Save a program named **Addition** containing `20 + 22`. Reload and open it from the list. Edit and save again. A stale save keeps your text and offers **Reload server copy**.
3. Enter **Arithmetic** as the collection name. Add **Sum** with source `20 + 22` and formatted value `42`. Add **Incomplete** with source `if then` and expected **Syntax error**. Reopen the collection and select **Run collection**. Both rows should pass.
4. To demonstrate session loss, type an unsaved edit, sign out in another tab and save in the first tab. Sign in again with the original account. The draft and revision remain available. Reloading the page discards unsaved drafts. Switching accounts asks for confirmation and clears the previous workspace.
5. Use **Change password** to replace the verifier and revoke other sessions. **Sign out** revokes the current one.

## Configuration

| Variable | Default and use |
|---|---|
| `LAMBDA_DATABASE` | `lambda_studio.sqlite3` in the working directory. Use a private absolute path to keep data outside the repository. |
| `LAMBDA_APPLICATION_ORIGIN` | `http://127.0.0.1:5000`. Exact origin without trailing slash. Plain HTTP is restricted to loopback. |
| `LAMBDA_SECRET_KEY` | Random per-process CSRF signing key unless supplied. A non-loopback configuration requires a private random value of at least 32 characters. |
| `LAMBDA_SECURE_COOKIES` | HTTPS automatically uses Secure cookies. Setting this to `1` forces Secure. Leave unset on the loopback HTTP demo. |

The launch script binds to 127.0.0.1 on port 5000. Changing a configuration variable alone does not provide TLS or change that bind address. Keep the development server local. The optional public deployment bonus is outside this submission.

## Account and security policy

Usernames have 3–32 ASCII letters, digits, underscores or hyphens after trimming and start with a letter or digit. Lookup ignores case. Ownership uses the immutable random account ID. Passwords have 15–256 Unicode code points after NFC normalization, including spaces. Paste and autofill are allowed. There are no composition requirements. A trimmed, case-folded copy is compared to this blocklist. The password itself retains spaces and case.

- Common entries include `password`, `password123`, `123456789012345`, `correct-horse-battery-staple` and `letmein123456789`.
- Project-specific entries are `lambda-studio-2026`, `cs413-lambda-studio` and `lambda-studio-password`.

Argon2id uses 19 MiB, two iterations and one lane. The salted encoded verifier includes its settings so successful verification can trigger an upgrade. A local benchmark on December 13, 2026 used Python 3.14.2, argon2-cffi 25.1.0, a random password, a warm-up hash and ten timed calls of each operation using `perf_counter`. Median hash and verify times were 40.7 ms and 42.1 ms. This balances a memory cost per guess with responsive local sign-in. Hardware and load affect timings.

Registration allows three requests per normalized name and 20 per client in fixed 60-second windows. New and duplicate requests count equally. Login and password change each allow 15 attempts per account and 30 per client per 60-second window. Starting with the second failed credential check, account and client delays grow from 2 to 60 seconds. Blocked retries do not extend an active delay. A successful check clears the corresponding failure counters. HTTP 429 carries `Retry-After` in seconds. Throttles live in one process and reset on restart. Shared client addresses can affect other users.

Session cookies have 256 random bits, HttpOnly, SameSite=Lax, Path=/ and no Domain. HTTPS adds Secure and the `__Host-` prefix. Local HTTP uses `lambda-session` and `lambda-csrf`. Only verifiers and metadata persist. Sessions survive an ordinary restart within a 30-minute idle and 12-hour absolute lifetime. A fresh signing key requires a new CSRF bootstrap. Unsafe REST operations require the exact Origin and the signed, context-bound token in `X-CSRF-Token`. The ten-minute token stays in page memory. The adapter refreshes it before a write after nine minutes. Logout and password changes invalidate prior session contexts.

This classroom system has no identity proofing, email verification, password reset, external account recovery, social sign-in, MFA, production key management or automatic account deletion. Records remain until deleted or the database is retired or restored. Operators must protect and expire old backups separately. Any future account deletion must remove all owned data and sessions atomically.

## Architecture

```mermaid
flowchart TD
  subgraph Browser
    Forms["Register, sign in and change password"] --> Auth["AuthenticationAdapter"]
    Editor["Program and case editors"] --> Storage["StorageAdapter"]
    Auth -->|"CSRF header"| Storage
    Editor -->|"Captured cases"| Run["Lambda3Client"]
  end
  Auth --> HTTP["Flask authentication routes"]
  HTTP --> Verify["Argon2id password verification"]
  HTTP --> Session["Session, Origin and CSRF checks"]
  Storage --> API["Versioned library REST API"]
  API --> Session
  Session -->|"Verified account ID"| Service["DatabaseService"]
  Verify --> Store["SQLiteStore"]
  Session --> Store
  Service --> Store
  Store --> DB[("Accounts, session hashes and per-user library")]
  Run --> RPC["Public POST /rpc"]
  RPC --> Lambda["LAMBDA3 parser, checker, evaluator and compilers"]
```

The two service paths share a Flask origin. The RPC adapter accepts source directly and has no database interface. The storage adapter uses revision tags and never executes source. See [the full trace](EXPLANATION.md) for the exact request and transaction order.

## Backup and recovery

The first launch creates the initial schema and indexes transactionally. Later starts reuse these tables and clear transient pagination snapshots and cursors. There is no destructive schema upgrade mechanism. Back up before changing the schema. Foreign keys, WAL, FULL synchronous mode and a 30-second busy timeout apply to live connections. A write uses `BEGIN IMMEDIATE` and commits before success.

Choose a private directory outside the project, with access restricted to the operator. In the same PowerShell environment as the server, set the paths below. Choose a fresh filename for each backup.

```powershell
$live = if ($env:LAMBDA_DATABASE) { $env:LAMBDA_DATABASE } else { "lambda_studio.sqlite3" }
$folder = Join-Path $HOME "lambda-private"
$copy = Join-Path $folder "backup-01.sqlite3"
$recovered = Join-Path $folder "recovered-01.sqlite3"
python tools/backup_restore.py integrity $live
python tools/backup_restore.py backup $live $copy
python tools/backup_restore.py integrity $copy
```

The SQLite online backup API can copy a running database. The tool checks SQLite integrity, foreign keys and required tables. It removes sessions and cursor snapshots from an in-memory copy, vacuums and validates it before writing the destination. It does not copy environment files or deployment keys. The account records and password verifiers remain sensitive.

After a crash, preserve the database and any matching WAL and SHM files together. Restart against the same path and check integrity. If recovery from backup is necessary, stop the service, keep the original files untouched and restore to a fresh path.

```powershell
python tools/backup_restore.py restore $copy $recovered
python tools/backup_restore.py integrity $recovered
```

Proceed only after `ok`. Start the restored file separately, sign in again and check a known program and ordered cases.

```powershell
$env:LAMBDA_DATABASE = $recovered
python app.py
```

Keep the verified path configured on future launches. Do not combine a restored database with the old file's WAL or SHM. A restore rolls back data and passwords to the backup time. All old session cookies fail. A failed validation means the original files should remain in place.

## Tests and presentation

In a clean shell with the Python dependencies installed, run the suite. For the live demonstration install Node.js 20 or newer, then use the locked browser dependency.

```powershell
python -m pytest -q
npm ci
npx playwright-core install chromium
python tools/check_demo.py
```

The last command starts a disposable server on a free loopback port, runs both real clients, then shuts it down. It does not use your normal library. See [TESTING.md](TESTING.md) for the fixtures and results. Open `Presentation.html` directly in a browser. Use arrow keys to navigate and **N** to toggle speaker notes.
