# Design

## Solver state and invariant

The solver state is `(size, row, board)`. Rows are considered in increasing
order. The internal `List[sint]` board stores the newest row first; its head is
the queen in row `row - 1`. The invariant is that the board contains exactly
one column for each row in `[0, row)`, and no two queens share a column or
diagonal. Public event snapshots reverse this list so array index `r` is the
queen column in row `r`.

The solver tries columns `0` through `size - 1` from left to right. The pure
LAMBDA3 predicate `queen_safe(column, distance, board)` checks each earlier
queen. The recursive CPS checker `check_safe` performs the same comparisons,
calling its safe or conflict continuation immediately rather than returning a
Boolean. `place(column, board)` extends the internal board. Event creation is
handled by `emit_lazy`, which builds the public row-order snapshot.

## CPS control flow and laziness

Let `Event` be the internal tuple
`(kind, column, row, List[sint])`, with kind numbers documented in
[`solver.lam`](./solver.lam). The CPS conventions are:

```text
Success = (Board, unit -> Strm[Event]) -> Strm[Event]
Failure = unit -> Strm[Event]
Safe    = unit -> Strm[Event]
Conflict = unit -> Strm[Event]

search(row, board, success, exhausted):
  if row == size:
    success(board, exhausted)
  else:
    try_column(row, 0, board, success, exhausted)

try_column(row, col, board, success, exhausted):
  if col == size:
    exhausted()
  else:
    emit_lazy(try(col, row, board), lambda:
      check_safe(col, 1, board,
        lambda:
          next_board = place(col, board)
          emit_lazy(place(col, row, next_board), lambda:
            search(row + 1, next_board, success,
              lambda:
                emit_lazy(backtrack(col, row, board), lambda:
                  try_column(row, col + 1, board, success, exhausted)))),
        lambda:
          emit_lazy(reject(col, row, board), lambda:
            try_column(row, col + 1, board, success, exhausted))))

on_solution(board, resume):
  emit_lazy(solution(board), resume)
```

In the LAMBDA3 implementation, `try_column` is a local recursive helper inside
`search_row`. This arrangement gives the two routines mutual recursion without
requiring forward declarations in LAMBDA3's sequential `let` declarations.
After a solution, its success continuation emits that board and retains the
failure continuation for the exact search point. Each failed child emits a
backtrack before trying the next column; rejected candidates emit `reject` and
move directly to the next candidate. Exhausting the root invokes the failure
continuation that emits the sole final `done`.

`Strm[T]` is the supplied LAMBDA3 `Lazy[Stcn[T]]`. `emit_lazy` delays creating
the stream constructor until its cell is forced, and puts the continuation
inside a separate lazy tail. Opening a stream therefore evaluates no search
branch. Forcing one cell does only the work required to create that event and
does not invoke its continuation. The next candidate or continuation runs only
when the consumer forces that cell's tail. The Python adapter calls LAMBDA3's
`lazy_eval` once per returned event and stores the untouched tail value.

The code reuses the supplied standard-library `list_reverse`, `list_cons`,
and `list_nilq` operations and LAMBDA3's `Strm` primitives. It does not reuse
the example's eager-in-spirit direct-style search: this search creates events
in CPS and never creates a solution list first.

## Event schema

All boards in the RPC representation are arrays of queen columns in row order.

| Kind | JSON fields | Board meaning |
| --- | --- | --- |
| `try` | `event`, `column`, `row`, `board` | Partial board before this candidate |
| `place` | `event`, `column`, `row`, `board` | Partial board including this queen |
| `reject` | `event`, `column`, `row`, `board` | Partial board that conflicts with candidate |
| `backtrack` | `event`, `column`, `row`, `board` | Restored board after this branch failed |
| `solution` | `event`, `board` | Complete board |
| `done` | `event` | No more solutions; occurs exactly once |

Example event:

```json
{"event":"place","column":2,"row":1,"board":[0,2]}
```

## RPC service and stream lifecycle

The Flask HTTP handler in `jsonrpc.py` only accepts `POST /rpc` with JSON.
It validates JSON-RPC envelopes and fixed method parameters, then delegates to
the process-local `StreamManager`. The manager serializes each open/next/close
operation with a lock, and contains only `QueenStream` values from the reviewed
LAMBDA3 solver. No source text or arbitrary function names are accepted.

Stream IDs are UUID4 strings. Inactive streams expire after 900 seconds,
measured from the last successful open/next use. Expiration cleanup runs on
each manager operation. `queens.close` removes either an active stream or a
completed-stream marker. When `done` is returned, the active stream and its
lazy closures are removed immediately; a small completed marker is kept so
subsequent `queens.next` calls can return `{ "events": [], "done": true }`.
That marker also expires after the same inactivity period.

`queens.next` requires `limit` to be an integer from 1 through 32 and never
returns more than the requested number of events. A completed or unknown,
closed, or expired ID raises application error `-32001` with message
`Unknown, closed, or expired stream ID`. Standard JSON-RPC errors use `-32600`
(invalid request), `-32601` (unknown method), `-32602` (invalid parameters),
and `-32603` (internal error). Internal exceptions are logged server-side;
tracebacks, paths, and interpreter closures are not returned. Valid
notifications are executed without a response body and return HTTP 204.
Calls and JSON-RPC errors return HTTP 200. Batches are not supported and are
rejected as invalid requests.

### Example JSON-RPC exchanges

Health:

```json
{"jsonrpc":"2.0","method":"service.health","params":{},"id":"health"}
{"jsonrpc":"2.0","result":{"status":"ok","version":"1.0"},"id":"health"}
```

Open (the stream is still unforced):

```json
{"jsonrpc":"2.0","method":"queens.open","params":{"size":8},"id":"open"}
{"jsonrpc":"2.0","result":{"stream_id":"<uuid4>","size":8},"id":"open"}
```

Next:

```json
{"jsonrpc":"2.0","method":"queens.next","params":{"stream_id":"<uuid4>","limit":1},"id":"next"}
{"jsonrpc":"2.0","result":{"events":[{"event":"try","column":0,"row":0,"board":[]}],"done":false},"id":"next"}
```

Close:

```json
{"jsonrpc":"2.0","method":"queens.close","params":{"stream_id":"<uuid4>"},"id":"close"}
{"jsonrpc":"2.0","result":{"closed":true},"id":"close"}
```

## Component diagram

```text
+-------------------+     HTTP POST /rpc      +------------------+
| Browser animation | -----------------------> | HTTP endpoint    |
| incremental fetch | <----------------------- |                  |
+-------------------+                           +--------+---------+
                                                         |
                                                         v
                                                +--------+---------+
                                                | JSON-RPC         |
                                                | dispatcher       |
                                                +--------+---------+
                                                         |
                                                         v
                                                +--------+---------+
                                                | Process-local    |
                                                | stream table/lock|
                                                +--------+---------+
                                                         |
                                                         v
                                                +--------+---------+
                                                | LAMBDA3 CPS      |
                                                | solver           |
                                                +--------+---------+
                                                         |
                                                         v
                                                +--------+---------+
                                                | Lazy event       |
                                                | stream           |
                                                +------------------+
```
