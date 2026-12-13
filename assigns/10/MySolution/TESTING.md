# Assign10 Testing Evidence

Run:

```sh
python -m pytest -q
```

Observed result on 2026-12-13: `98 passed, 25 subtests passed`.

| Requirement | Test | Observed |
|---|---|---|
| Registration, login, logout, current user | `test_registration_login_me_logout` | Passed |
| Username/duplicate/password policy | `test_password_validation_normalization_and_duplicate` | Passed |
| Generic login failures | `test_generic_wrong_and_unknown_login` | Passed |
| Protected library routes and CSRF/origin | `test_sessions_csrf_origin_and_library_auth` | Passed |
| Per-account data isolation | `test_user_isolation_cross_account` | Passed |
| Password rotation and revocation | `test_password_change_revokes_old_and_rotates_session` | Passed |
| SQLite durability, Argon2 verifier, integrity, restart | `test_durable_restart_and_verifier_database_storage` | Passed |
| ETags, stale writes, duplicate names, pagination, nested cases | `test_etag_duplicate_stale_pagination_and_cases` | Passed |
| Origin, anonymous/session-bound CSRF context | `test_bootstrap_requires_origin_and_csrf_context_is_session_bound` | Passed |
| Malformed verifiers and session timestamps | `test_malformed_verifier_and_malformed_session_fail_closed` | Passed |
| Session rotation, expiry, and revocation | `test_session_rotation_expiry_and_revocation` | Passed |
| Account-oriented registration/login throttling | `test_account_oriented_login_and_registration_throttles` | Passed |
| Password-change throttling | `test_password_change_account_throttle` | Passed |
| Cursor account/kind isolation | `test_cursor_is_account_and_kind_bound` | Passed |
| Transaction interruption rollback | `test_transaction_injection_rolls_back_complete_mutation` | Passed |
| Secure cookie attributes | `test_https_cookie_flags` | Passed |
| Backup, restore, and integrity | `test_backup_restore_and_integrity` | Passed |
| Browser bootstrap referrer and reload session | `test_reload_session_and_exact_bootstrap_referrer` | Passed |
| Restore discards sessions and preserves library | `test_restore_discards_sessions_and_preserves_program` | Passed |
| Automated browser registration, reload, 401 draft recovery, and real RPC cases | `tests/browser_walkthrough.cjs` | Passed on 2026-12-13 |
| Every library route authentication and CSRF | `test_every_library_route_requires_session`, `test_every_library_mutation_requires_csrf` | Passed |
| Assign09 validation, snapshots, concurrency, and capacities | `test_invalid_program_payloads`, `test_list_snapshot_survives_update_delete_and_create`, `test_concurrent_same_revision_has_one_winner`, `test_collection_and_total_capacity_limits` | Passed |
| Live password-authenticated real LAMBDA3 walkthrough | `tools/integration_demo.py` | Passed: saved/reloaded program and passed value/syntax cases |
| Account and password boundaries | `test_username_boundaries_and_context_blocklist`, `test_password_change_revokes_other_active_session` | Passed |
| Auth write protections and expiry | `test_auth_writes_check_token_and_origin`, `test_timed_csrf_and_bounded_throttle` | Passed |
| Cookie rejection and sensitive output | `test_malformed_cookie_absolute_expiry_and_logout_replay`, `test_no_secret_echo_or_log` | Passed |
| Read safety and cross-account writes | `test_reads_including_head_never_delete_or_edit`, `test_foreign_records_match_missing_on_all_writes_and_reads` | Passed |
| Ordered case edits, stale delete and program independence | `test_case_order_revision_and_independent_snapshot` | Passed |
| Restart and recovery | `test_cursor_expires_on_restart_while_session_survives`, `test_process_exit_around_commit_and_cli_recovery`, `test_bad_backup_cannot_replace_live_database` | Passed |
| Assign07 and integrated LAMBDA3 | `test_interpret_values`, `test_rpc_errors_validation_and_media_type`, `test_function_format_and_compilers`, `test_mounted_rpc_trace_and_errors` | Passed |

## How to reproduce the evidence

Tested on Windows with Python 3.14.2, Flask 3.1.2, argon2-cffi 25.1.0, pytest 9.2.0, Node 24.13.0 and playwright-core 1.66.0. Use the [setup instructions](README.md). Run the suite from MySolution with the default loopback settings. To show the most important checks individually, run these commands.

```powershell
python -m pytest -q tests/test_assign10.py -k "foreign_records or timed_csrf or no_secret"
python -m pytest -q tests/test_assign09_retained.py -k "concurrent or snapshot"
python -m pytest -q tests/test_recovery.py
python -m pytest -q Assig07 LAMBDA3/mylib/TEST tests/test_assign10.py -k "interpret_values or mounted_rpc or compilers"
python tools/check_demo.py
```

## What the results show

- **HTTP and identity.** The Flask clients exercised real hashing and cookie handling on temporary SQLite files. Malformed verifiers and revoked cookies failed. Anonymous and signed-in writes rejected absent or foreign Origins and bad tokens. After two failed logins, blocked attempts did not extend the delay. A valid login worked when the clock reached the deadline. An injected exception containing sensitive values did not echo those values into the error body or captured application log. Cookie headers and deliberate CSRF bootstrap and rotation responses are the permitted delivery channels.
- **Isolation and revisions.** Independent clients received identical 404 bodies for unknown and foreign resources, including every nested case mutation. Identical names were accepted for different owners. GET and HEAD preserved records, even with If-Match. Two concurrent writes to revision 1 returned one 200 and one 409, leaving revision 2. A changed, deleted or newly created program did not alter an existing list snapshot.
- **Persistence.** An injected exception after the case insertion and parent update returned 500 and rolled back both. The child process tests used `os._exit` before and after commit. The first recovered revision 1 with zero cases. The second recovered revision 2 with the full case. The CLI backup, restore and integrity commands passed for each. Old cookies were rejected after restore, and fresh authentication returned the recovered collection. A structurally unrelated file failed validation without replacing the original database.
- **Language.** The real interpreter produced 42 for the closure example and 720 for factorial. The HTTP checks also cover tuple and list formatting, syntax and type errors, size limits, notifications and both compiler targets. The mounted test checks for the addition expression in generated Python and JavaScript. It does not run generated code.
- **Live integration.** The HTTP demo created a random account, saved and reloaded the program and collection, verified RPC IDs and matched 42 and the syntax category. Chromium signed in, reloaded, signed out in another tab, observed an actual 401, reauthenticated and saved the draft. While a second run was in flight, the browser delayed one real request and saved a different source and expectation. The original two rows stayed intact. Reloading produced the new type error. Case deletion, stale-save recovery, password rotation followed by a successful save, logout and a clean second account also passed.

## Boundaries of the tests

Test-only helpers use temporary paths, controlled timestamps, simulated client addresses, deliberately malformed rows, smaller capacity constants and injected failures. The Assign07 failure test uses a broken backend solely to exercise error sanitization. The two successful integration drivers use the real verifier and LAMBDA3. The browser test delays a request without supplying a simulated response. The disposable server binds only to loopback and uses an automatically selected port.

No public HTTPS deployment or external-network checks were performed. The Secure-cookie check inspects response attributes. Hardware power cuts, disk exhaustion, sustained production load and forced interpreter timeout were not tested. The public bonus is not claimed.
