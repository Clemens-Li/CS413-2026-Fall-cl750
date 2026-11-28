# Assignment 9 verification

On November 28, 2026, all **21 tests passed** in 20.998 seconds on Windows with Python 3.14.2, Flask 3.1.2 and Chrome 158. The run included 20 HTTP/contract tests and one end-to-end browser test. Run the following commands from `assigns/09`.

```powershell
# Complete suite
python -B -m unittest discover -s MySolution/tests -v
# Database only, without a browser or Assignment 7
python -B -m unittest discover -s MySolution/tests -p test_api.py -v
python -B -m unittest discover -s MySolution/tests -p test_contract.py -v
```

## Behavior mapping

| Behavior verified | Automated tests |
| --- | --- |
| Health, JSON content types, malformed and non-object JSON, field types, unknown and oversized fields | `test_health_and_content_type_errors`, `test_validation_unknown_fields_blank_and_parameters`, `test_invalid_types_limits_and_missing_case_precedence` |
| Exact source, description and HTTP size boundaries, oversized DELETE and chunked requests, UTC timestamps, 404/405 and Allow | `test_transport_and_boundaries` |
| Program CRUD, ETags, duplicate names, missing IDs and required headers | `test_program_crud_and_revision`, `test_missing_if_match_missing_record_and_duplicate_names` |
| All conditional routes, malformed and stale tags, missing-child precedence, revision headers and unchanged records after rejection | `test_mutation_preconditions_and_missing_targets` |
| Header preconditions take precedence over malformed JSON and unsupported content types | `test_preconditions_take_precedence_over_body_validation` |
| Collection metadata CRUD, case CRUD and ordering, name trimming and uniqueness scopes, stable case IDs | `test_collection_cases_order_revisions_and_crud`, `test_collection_metadata_and_failed_mutations_are_atomic`, `test_name_scopes_order_and_atomic_validation` |
| Page sizes, deterministic order, later additions, retained updates and deletions, replay, cross-resource tokens and a fresh store | `test_snapshot_pagination_and_page_boundaries`, `test_snapshot_retains_updated_and_deleted_records`, `test_collection_snapshot_replay_scope_and_restart` |
| Per-kind, per-collection and total limits, capacity released by deletion, default and maximum page sizes | `test_live_capacity_and_release` |
| Exactly one same-revision update succeeds, including a race between metadata and a case mutation | `test_concurrent_atomic_updates_one_winner`, `test_concurrent_case_and_metadata_share_a_revision` |
| Editing or deleting a program preserves a case's source, deleting a collection removes its cases | `test_delete_collection_and_program_preserve_program_snapshots` |
| Redacted JSON response to an internal failure and correspondence between the 14 documented operations and Flask routes | `test_internal_error_is_json_and_redacted`, `test_openapi_routes_match_service` |
| Studio save, reopen after refresh, unsaved indicators, conflicting program and collection edits, case editing and deletion, real execution and service loss | `BrowserTest.test_live_studio` |

The API tests create records through Flask's HTTP test client. Concurrency tests use separate clients with a barrier so both requests carry the same revision. The internal-error test injects a failing storage call to check the HTTP error envelope.

## Browser results

The test starts the repository's Assignment 7 service in a separate Python process, opens the studio in a fresh Chrome profile and drives the visible controls. It saves `20 + 22`, refreshes the page and reopens the program. Competing writes verify that the draft survives a conflict and that reloading fetches the winning version.

| Stored case | Observation | Studio verdict |
| --- | --- | --- |
| `0`, expecting `1` | Formatted value `0` | FAIL |
| `20 + 22`, expecting `42` | Formatted value `42` | PASS |
| `1 / 0`, expecting a type error | LAMBDA3 internal execution error | FAIL |
| Recursive Fibonacci, expecting a syntax error | LAMBDA3 execution deadline exceeded | FAIL |
| `if then`, expecting a syntax error | Syntax error | PASS |
| `1 + true`, expecting a type error | Type-check error | PASS |

The studio completed all six cases and reported **3 passed, 3 failed** for revision 7. During that run the browser saved a new name, source and expectation for the addition case. The results still showed the original ID, name and source. The harness delays delivery of a real RPC response to make the edit reproducible.

Finally, the harness deleted one case and stopped its own Assignment 7 instance. The studio reported five individual HTTP 503 failures and still allowed collection and program deletion. The deliberate division by zero produces a diagnostic in Assignment 7's server log during the successful test run.
