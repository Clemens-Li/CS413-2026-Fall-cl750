# AI Assistance Transcript

This project used an AI coding assistant (GitHub Copilot using the Copilot SDK
in VS Code) for implementation and review.

Significant assistance:

- Read and decomposed the full Assignment 9 specification.
- Designed separate route, validation, storage, LAMBDA3 adapter, and browser
  adapter modules.
- Implemented the in-memory store with RLock protection, revisions, ETags,
  snapshot cursors, and atomic mutations.
- Implemented and reviewed Flask HTTP routes and JSON-RPC `/rpc` integration.
- Added browser workflows for saved programs and test collections.
- Added API, OpenAPI, setup, test, and architecture documentation.

Review process:

1. Compared each required route and entity field with `API.md`.
2. Reviewed HTTP codes and JSON error-envelope behavior.
3. Ran the Flask test suite after each core correction.
4. Verified stale updates, missing preconditions, unknown IDs, duplicate names,
   pagination snapshots, concurrent mutation, collection deletion, and LAMBDA3
   success/error execution.
5. Checked that the database service never parses or executes LAMBDA source;
   execution is delegated exclusively to the LAMBDA3 adapter.

Subsequent correctness review used OpenAI Codex to inspect the implementation,
repair validation, pagination, missing-record handling and client behavior, and
add and run regression tests. The reviewer should independently inspect these
changes and the remaining limitations documented in TESTING.md.

Codex added and ran the headless Chrome workflow against separate studio and Assignment 7 processes, updated the HTTP relay and contract, and checked the displayed collection outcomes.

## November 28 rubric review

OpenAI Codex compared Assign09.md with the implementation, probed the HTTP boundary, and found incorrect precondition precedence, a missing conflict ETag, and an oversized DELETE that could remove a record. Codex revised the API contract, added checks for these cases, introduced a 2,000-record aggregate limit, and separated validation, revision rules, storage, and the HTTP relay. It also updated the browser to use returned ETags and retain case identities during execution.

Verification used Flask test clients, simultaneous writes from separate clients, and headless Chrome with the real Assignment 7 service. The browser test exercised a mid-run edit, syntax and type errors, a timeout, an unexpected execution failure, and an offline service. The complete suite passed all 20 tests. TESTING.md records the observed outcomes.
