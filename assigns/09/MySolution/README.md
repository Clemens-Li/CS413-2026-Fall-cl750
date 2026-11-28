# Assignment 9 | In-memory LAMBDA Studio

The studio stores named programs and ordered test collections in a single local Flask process. Refreshing the browser keeps the records. Stopping or restarting the database clears all records and pagination snapshots. Assignment 7 executes saved test cases in a separate process.

## Setup and startup

Use Python 3.12 or later. The verified configuration used Python 3.14.2, Flask 3.1.2, and Chrome 158 on Windows. Collection runs need the repository's `assigns/07/MySolution` HTTP service and `assigns/07/LAMBDA3` runtime. No JavaScript package installation is required.

Start two terminals in `assigns/09` with the same Python environment. In the first, install the declared dependency and start the database.

```powershell
python -m pip install -r MySolution/requirements.txt
python -B -m MySolution.app
```

In the second, start Assignment 7 on port 8001.

```powershell
cd ../07
python -B -m flask --app MySolution.app run --host 127.0.0.1 --port 8001
```

Open [the studio](http://127.0.0.1:8000/). Its REST base URL is `http://127.0.0.1:8000/api/v1`. The same-origin execution relay forwards requests to `http://127.0.0.1:8001/rpc`. To use a different Assignment 7 instance, set `LAMBDA_RPC_URL` before starting the database. Storage works independently of the execution service.

## Try a collection

1. Select **New program**, name it `Addition`, enter `20 + 22` as its source and save. Refresh the page and open **Addition**. The editor shows the saved source.
2. Select **New collection** and name it `Arithmetic`. Add a case named `Answer` with source `20 + 22`, expected kind **Successful formatted value** and value `42`.
3. Add a case named `Type error` with source `1 + true`, expected kind **Expected error** and category **type**. Select **Reload server copy**, then **Run collection**. The summary shows two passes. Each result includes the case ID and the source used for that run.
4. To reproduce a conflict, open **Addition** in two tabs. Save a change in the first tab and try saving a different edit in the second. The second tab keeps its draft and shows the current server revision. **Reload server copy** replaces the draft with the winning edit.

## REST examples and limits

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
Invoke-RestMethod "$api/health"
$body = @{name='Example'; source='20 + 22'} | ConvertTo-Json
Invoke-RestMethod "$api/programs" -Method Post -ContentType 'application/json' -Body $body
Invoke-RestMethod "$api/programs?limit=10"
```

| Resource | Limit |
| --- | --- |
| HTTP request body | 1 MiB |
| Source and description | 65,536 and 4,000 characters, respectively |
| List page | 1–100 items, default 50 |
| Programs and collections | 1,000 of each |
| Cases in one collection | 500 |
| All live programs, collections and cases combined | 2,000 |

The [API contract](API.md) and [OpenAPI description](openapi.json) specify request bodies, representation fields, conditional mutations, errors and cursor lifetimes.

## Architecture

```mermaid
flowchart TD
    UI["Browser studio"] --> Storage["Storage adapter"]
    UI --> Runner["Collection runner"]
    Storage --> API["Flask REST API"]
    API --> Store["In-memory store"]
    API --> Validation["Request validation"]
    Store --> Rules["Record and revision rules"]
    Runner --> RPC["Execution adapter and HTTP relay"]
    RPC --> Lambda["Assignment 7 LAMBDA3"]
```

The UI in `web/app.js` uses the adapters in `web/adapters.js`. The REST routes in `app.py` validate input with `validation.py` and call the `Store` protocol. The in-memory backend in `store.py` checks the current revision, applies the rules in `rules.py`, and publishes the replacement record under one lock. Pages retain the record versions captured on the first read. The relay in `lambda_service.py` sends execution requests to Assignment 7.

## Tests

From `assigns/09`, run the command below. The browser test starts its own local services on unused ports and uses a temporary browser profile. Install Chrome or Chromium, or set `CHROME_BIN` to the browser executable. The test also detects a standard Windows Edge installation. See [TESTING.md](TESTING.md) for the behavior mapping and observed results.

```powershell
python -B -m unittest discover -s MySolution/tests -v
```
