# Animated LAMBDA3 N-Queens Search

A local 8×8 browser animation of a LAMBDA3 continuation-passing N-Queens
search. The solver also supports board sizes 4 through 10 for tests and
laziness checks. Search events are delivered incrementally over JSON-RPC; the
server does not precompute or transmit the full trace.

## Requirements and setup

- Python 3.12 or later (tested with Python 3.14.2)
- Flask 3.1 (`requirements.txt`)
- The supplied sibling `LAMBDA3/` directory
- No JavaScript packages, database, account, or external service

From `assigns/08/`, install dependencies and start the local server:

```powershell
python -m pip install -r MySolution/requirements.txt
python -m MySolution.app
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in a browser. The JSON-RPC
endpoint is `http://127.0.0.1:8000/rpc`.

Run the automated tests from `assigns/08/`:

```powershell
python -m unittest discover -s MySolution/tests -v
```

Directly type-check the LAMBDA3 solver source from `assigns/08/`:

```powershell
python -c "import sys; sys.path.insert(0, 'MySolution'); import solver; solver._solver_values(); print('LAMBDA3 solver type-checked')"
```

The automated solver tests also execute `MySolution/solver.lam` through the
supplied LAMBDA3 interpreter.

## Browser controls

- **Start** opens a fresh 8×8 search without requesting its first event.
- **Step** requests and displays exactly one event.
- **Play/Pause** incrementally requests one event at a time at the selected
  playback speed.
- **Next solution** animates until it reaches the next solution or completion.
- **Reset** closes the current stream when possible and opens a fresh search.
- The solution counter increments only on a `solution` event. Search completion
  is shown separately when the final `done` event arrives.

Try, place, reject, backtrack, and solution states use distinct square colors.
The event log keeps the most recent 100 entries. Network and JSON-RPC errors
are shown in the status area.

## RPC examples

All requests use JSON-RPC 2.0, `POST`, and `Content-Type: application/json`.
The following PowerShell `curl.exe` examples each show a method request.

Health:

```powershell
curl.exe -sS http://127.0.0.1:8000/rpc -H "Content-Type: application/json" --data-raw '{"jsonrpc":"2.0","method":"service.health","params":{},"id":"health"}'
```

Open a size-8 stream:

```powershell
curl.exe -sS http://127.0.0.1:8000/rpc -H "Content-Type: application/json" --data-raw '{"jsonrpc":"2.0","method":"queens.open","params":{"size":8},"id":"open"}'
```

Fetch one event (replace `<uuid4>` with the returned ID):

```powershell
curl.exe -sS http://127.0.0.1:8000/rpc -H "Content-Type: application/json" --data-raw '{"jsonrpc":"2.0","method":"queens.next","params":{"stream_id":"<uuid4>","limit":1},"id":"next"}'
```

Close a stream:

```powershell
curl.exe -sS http://127.0.0.1:8000/rpc -H "Content-Type: application/json" --data-raw '{"jsonrpc":"2.0","method":"queens.close","params":{"stream_id":"<uuid4>"},"id":"close"}'
```

The supported methods, exact event shapes, errors, lifecycle, and response
codes are described in [`DESIGN.md`](./DESIGN.md).

## Limits

- Board sizes are integers from 4 through 10; the browser visualization is 8×8.
- `queens.next` limits are integers from 1 through 32.
- Streams live only in this server process and expire after 900 seconds without
  successful use. A server restart invalidates all stream IDs.
- Completed solver closures are released when the `done` event is returned;
  a lightweight completion marker is retained to support repeated `next`.
- JSON-RPC batches are not supported.
- The service has no authentication and is intended for local use only. It
  never evaluates browser-supplied LAMBDA source code.
