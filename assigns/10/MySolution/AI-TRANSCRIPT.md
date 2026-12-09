# AI Assistance

AI assistance was used to plan and implement this project from the provided
Assign09 reference solution and Assign10 specification. Important work included:

- Replacing process-local state with SQLite transactions.
- Adding Argon2id passwords, opaque durable sessions, CSRF, and account ownership.
- Updating studio authentication/storage adapters.
- Writing focused HTTP and persistence tests and recovery documentation.

The implementation was reviewed against the assignment requirements and tested
with Python compilation and `python -m pytest -q`. The final suite passed
15 tests with 4 subtests. Recovery and live-browser claims should remain limited
to commands and tests actually exercised; no external deployment was made.
