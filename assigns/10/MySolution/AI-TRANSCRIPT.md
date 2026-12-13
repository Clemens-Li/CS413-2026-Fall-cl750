# AI Assistance

AI assistance was used to plan and implement this project from the provided
Assign09 reference solution and Assign10 specification. Important work included:

- Replacing process-local state with SQLite transactions.
- Adding Argon2id passwords, opaque durable sessions, CSRF, and account ownership.
- Updating studio authentication/storage adapters.
- Writing focused HTTP and persistence tests and recovery documentation.

## December 13 review against Assign10.md

The review request was to check the project against the full assignment and identify the work left for the student. AI assistance compared the code and documents with the rubric, ran the baseline suite (81 tests and 25 subtests), and identified gaps in safe HEAD handling, session-bound token lifetime, concurrent collection reads, generic registration quotas, cross-account UI state and the API examples.

The review added regression tests, a password-change form, a disposable live demo runner, recovery checks using separate child processes, clearer setup instructions, additional explanation, and presentation slides with speaker notes. The LAMBDA3 examples were checked against the bundled parser, checker, evaluator and compiler outputs. The revised suite passed 98 tests and 25 subtests. The HTTP driver and Chromium walkthrough ran against a temporary server with real password verification and LAMBDA3. See [TESTING.md](TESTING.md) for what was and was not exercised.

The live student presentation, explanation in the student's own words and final submission remain the student's responsibility. No public deployment was made.
