# Database REST API

The service is HTTP/JSON, versioned under `/api/v1`, and implemented locally
by Flask. Records live only in process memory. Restarting the server discards
all programs, collections, cases, and pagination snapshots.

## Limits

- HTTP body: 1 MiB
- Source text: 65,536 characters
- Description text: 4,000 characters
- Programs: 1,000
- Collections: 1,000
- Cases per collection: 500
- Total live programs, collections, and cases combined: 2,000
- List page size: 1–100 (`50` default)

Names are trimmed before storage and must remain nonempty. They are unique
exactly by trimmed string within programs, within collections, and within
one collection's cases.

## Transport

- JSON writes require `Content-Type: application/json`.
- Successful writes and reads use JSON. Program and collection DELETE return `204`. Case DELETE returns the updated collection.
- Existing-resource mutations require the last returned ETag in `If-Match`. A missing
  record (including a missing child case) returns 404. For an existing target, a
  missing header returns 428, a stale tag returns 409, and a malformed tag returns
  400. Both 428 and stale 409 include the current revision and its ETag.
- After transport-level checks (including body-size and route-parameter limits),
  target lookup and `If-Match` validation happen before checking the request
  content type or parsing/validating its JSON body. Therefore, for an existing
  target, a missing or stale precondition takes precedence over an unsupported
  media type, malformed JSON, or invalid fields. With a current precondition,
  those request-body errors return 415 or 400 as applicable.
- ETags are strong and quoted, for example `ETag: "3"`.
- Cursors are opaque. The first list call captures a deep representation
  snapshot in memory. Later cursor calls return only that snapshot, in the
  original deterministic `(created_at, id)` order, regardless of subsequent
  mutations. Each continuation is a server-issued random token for a particular
  resource kind, captured list and next position. A token can be retried, including
  with another valid page size. Tokens and their snapshots remain valid until the
  process stops. Empty lists and single-page results need no token.

GET (also available as HEAD) and DELETE take no body. Only the two list routes
accept query parameters. Each parameter may occur once. Unknown paths return 404,
and 405 responses identify the supported methods in `Allow`.

## Route table

| Method | Route | Success |
|---|---|---|
| GET | `/api/v1/health` | `200 {"status":"ok","version":"1.0"}` |
| POST | `/api/v1/programs` | `201 {"program":...}` |
| GET | `/api/v1/programs?limit=50&cursor=...` | `200 {"items":[...],"next_cursor":...}` |
| GET | `/api/v1/programs/{id}` | `200 {"program":...}`, ETag |
| PUT | `/api/v1/programs/{id}` | `200 {"program":...}`, updated ETag |
| DELETE | `/api/v1/programs/{id}` | `204`, last ETag |
| POST | `/api/v1/collections` | `201 {"collection":...}` |
| GET | `/api/v1/collections?limit=50&cursor=...` | `200 {"items":[...],"next_cursor":...}` |
| GET | `/api/v1/collections/{id}` | `200 {"collection":...}`, ETag |
| PUT | `/api/v1/collections/{id}` | `200 {"collection":...}`, updated ETag |
| DELETE | `/api/v1/collections/{id}` | `204`, last ETag |
| POST | `/api/v1/collections/{id}/cases` | `201 {"collection":...}`, updated ETag |
| PUT | `/api/v1/collections/{id}/cases/{case_id}` | `200 {"collection":...}`, updated ETag |
| DELETE | `/api/v1/collections/{id}/cases/{case_id}` | `200 {"collection":...}`, updated ETag |

## Payloads

Program create/update:

```json
{"name":"Factorial","source":"let fact...","description":"Demo"}
```

Allowed fields are exactly `name`, `source`, and optional `description`.
Descriptions default to `""`.

Programs contain the submitted fields plus a server-generated opaque string
`id`, UTC ISO 8601 `created_at` and `updated_at`, and a positive integer
`revision`. Collections have the same metadata and an ordered `cases` array.
Cases contain their submitted fields and a server-generated ID unique in the
collection. New programs and collections start at revision 1. Each successful
PUT or case mutation advances the parent/resource revision once. List items are
the complete records, including case snapshots. Deleting a collection releases
its cases and their capacity. Source text must contain a non-whitespace character
and is stored verbatim. Formatted expected values can be any string, including
an empty one. The exact request and response schemas are in [openapi.json](openapi.json).

Collection create/update:

```json
{"name":"Arithmetic","description":"Smoke tests"}
```

Allowed fields are exactly `name` and optional `description`. Collection
updates leave the ordered `cases` array unchanged.

Case create/update:

```json
{
  "name":"Factorial six",
  "source":"let fact... in fact(6) end",
  "expected":{"kind":"value","value":"720"},
  "description":"Success example"
}
```

Error expectations use exactly one of:

```json
{"kind":"error","category":"syntax"}
{"kind":"error","category":"type"}
```

Unknown fields are rejected. Case source snapshots do not link to a program.
Adding/appending or updating/deleting a case increments the parent collection
revision exactly once.

## Examples

Create:

```powershell
curl.exe -H "Content-Type: application/json" -d '{"name":"Factorial","source":"1","description":""}' http://127.0.0.1:8000/api/v1/programs
```

Update:

```powershell
curl.exe -X PUT -H "Content-Type: application/json" -H 'If-Match: "1"' -d '{"name":"Factorial","source":"720","description":""}' http://127.0.0.1:8000/api/v1/programs/<id>
```

For example, suppose the create response returns ID `p1` and the following program at revision 1.

```json
{"program":{"id":"p1","name":"Factorial","source":"1","description":"","created_at":"2026-11-28T00:00:00.000Z","updated_at":"2026-11-28T00:00:00.000Z","revision":1}}
```

`GET /api/v1/programs/p1` returns the same body with ETag `"1"`.
`GET /api/v1/programs?limit=50` returns that program in the `items` array
with `next_cursor: null` when it is the only record. The PUT above returns
the program with source `720`, revision 2, an updated timestamp and ETag
`"2"`. A subsequent `DELETE /api/v1/programs/p1` with `If-Match: "2"`
returns 204 with an empty body.

Stale conflict:

```json
{"error":{"code":"revision_conflict","message":"The record was modified by another request","current_revision":3}}
```

Invalid parameter:

```json
{"error":{"code":"invalid_request","message":"limit must be between 1 and 100"}}
```

## Statuses and error codes

- `400 invalid_request`: malformed JSON, invalid fields/parameters, or
  malformed If-Match.
- `404 record_not_found`: missing record or route.
- `405 invalid_request`: known route, unsupported method.
- `409 duplicate_name`, `revision_conflict`, or `capacity_limit`.
- `413 capacity_limit`: request body exceeds 1 MiB.
- `415 invalid_request`: unsupported media type.
- `428 revision_conflict`: missing If-Match.
- `500 internal_error`: unexpected failure with no internal details.

All errors use:

```json
{"error":{"code":"stable_code","message":"Human-readable detail","current_revision":3}}
```

`current_revision` is present only in revision conflicts against an existing
record.

## LAMBDA execution

The same server exposes `POST /rpc` with JSON-RPC 2.0 and the
`lambda.interpret` and `service.health` methods. This route forwards HTTP requests to the independent Assignment 7 service; the database never parses or executes source.
It is used by the studio collection runner.
