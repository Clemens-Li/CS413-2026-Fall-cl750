# Testing

Run from `assigns/08/` with:

```powershell
python -m unittest discover -s MySolution/tests -v
```

| Requirement | Test | Result |
| --- | --- | --- |
| LAMBDA3 same-row, both diagonal, and safe checks | `test_lambda3_safety_same_row_both_diagonals_and_safe_choice` | Pass |
| Lazy construction, bounded prefix, untouched tail | `test_open_and_bounded_prefix_leave_stream_tails_unforced`, `test_open_is_lazy_and_next_honors_limits` | Pass |
| CPS success/failure, snapshots, resumption, event kinds | `test_four_queens_cps_success_failure_and_event_snapshots` | Pass |
| All 92 unique deterministic 8×8 solutions and final `done` | `test_eight_queens_all_distinct_valid_boards_and_deterministic_order` | Pass |
| RPC envelope IDs, methods, notifications, malformed JSON | `test_json_rpc_envelopes_methods_notifications_and_transport` | Pass |
| Size/limit validation before allocation and limits 1/32 | `test_parameter_validation_precedes_stream_allocation`, `test_open_is_lazy_and_next_honors_limits` | Pass |
| All supported sizes 4 through 10 open and advance | `test_supported_board_sizes_open_and_advance` | Pass |
| Unknown, close, completion, repeated next, expiration | `test_unknown_close_completion_and_expiration`, `test_done_event_removes_solver_and_repeated_next_is_empty` | Pass |
| Full HTTP flow through all 92 solutions to `done` | `test_http_flow_finds_all_92_eight_queen_solutions` | Pass |
| Browser assets served and incremental request code present | `test_health_ids_and_static_client` | Pass |
| Start, Step, Play/Pause, Next solution, Reset, completion, solution styling, and RPC failure | Playwright browser checks against local service and controlled RPC responses | Pass |

The lazy tests use `QueenStream.forced_cells`, the interpreter's actual pending
`D0Vlazy.evaluated` state, and the actual LAMBDA3-backed stream: stream
construction forces zero cells, each `next_event` forces one cell, and the
next cell remains unevaluated. This is not inferred from a formatted lazy
placeholder.

## Browser manual test checklist

With the service running, open `http://127.0.0.1:8000/` and verify:

1. Start opens the search and shows that no event has yet been requested.
2. Step adds exactly one recent event and updates the board's highlighted
   square; consecutive steps show try/place/reject/backtrack states.
3. Play advances the trace; Pause stops it; changing the speed slider changes
   the interval between visible steps.
4. Next solution continues to a solution event, increments the counter once,
   and stops. Repeat until the final search-complete status.
5. The final `done` status is distinct from a solution. Start or Reset opens a
   new search and clears the counter and log.
6. With the server stopped or browser network access blocked, use a control
   and confirm the status area displays an RPC/network error.

## Observed results

`python -m unittest discover -s MySolution/tests -v` completed successfully:
12 tests passed, including the complete 8×8 solver run and the full 8×8 HTTP
stream test.

Playwright checks confirmed that Start opens without an event, Step advances
one event, Play/Pause stops advancing, Next solution finds the first solution,
try/place/reject/backtrack/solution states style their intended squares, Reset
and Start clear the UI and reopen, the final `done` response is distinct from
a solution, and a failed fetch is shown as an RPC error.
