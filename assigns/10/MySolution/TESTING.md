# Assign10 Testing Evidence

Run:

```sh
python -m pytest -q
```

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
| Live password-authenticated real LAMBDA3 walkthrough | `tools/integration_demo.py` | Passed: saved/reloaded program and passed value/syntax cases |

The suite uses isolated temporary SQLite databases and public HTTP endpoints.
No password verifier or session identifier is asserted from HTTP responses.
The remaining implementation should be checked against a live browser and real
LAMBDA3 interpretation for a final walkthrough.
