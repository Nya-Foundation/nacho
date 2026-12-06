# REST API

Every operation the [server](server.md) supports is available over HTTP. A
running server documents its own API interactively at `/docs` and `/redoc`.

When the server has an API key, send it on every `/api` and `/ws` request:

```http
Authorization: Bearer <key>
```

## Payloads

Configurations and schemas are sent as JSON objects:

```bash
curl -X POST http://127.0.0.1:8000/api/apps \
  -H "Authorization: Bearer $NACHO_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "my-service",
    "data": {"database": {"host": "localhost", "port": 5432}},
    "schema": {"type": "object", "required": ["database"]}
  }'
```

They may also be sent as text in YAML or TOML by naming the format:

```json
{"data": "database:\n  host: localhost\n", "format": "yaml"}
```

## Errors

Errors are JSON objects with a `detail` field.

| Status | Meaning |
|---|---|
| `400` | The payload could not be parsed, or the change fails validation |
| `401` | The API key is missing or wrong |
| `403` | The server is read-only |
| `404` | The app, path, or revision does not exist |
| `409` | A revision-checked write lost the race |
| `413` | The request body exceeds 2 MiB |
| `422` | The request does not match the endpoint's expected shape |

## Revisions

Every app has a revision number that increases by one on each successful
write. Reads return it in the `X-Nacho-Revision` header.

A write may include the `revision` the client last saw. If the app has
changed since, the write fails with `409 Conflict` and nothing is stored.
Omit `revision` for an unconditional write.

```bash
curl -X PUT http://127.0.0.1:8000/api/apps/my-service/config/cache.ttl \
  -H "Content-Type: application/json" \
  -d '{"value": 600, "revision": 3}'
```

Reads also return an `ETag`. Send it back as `If-None-Match` and the server
answers `304 Not Modified`, with no body, until the app changes:

```bash
curl -H 'If-None-Match: "<etag>"' http://127.0.0.1:8000/api/apps/my-service/config
```

`X-Nacho-Generation` identifies the server process. A server without a data
directory restarts its revisions from 1, and the generation is how clients
tell that apart from an old revision.

## History

Each revision's configuration, schema, and description is kept, up to the
server's history limit.

```bash
curl http://127.0.0.1:8000/api/apps/my-service/history
curl http://127.0.0.1:8000/api/apps/my-service/history/41
curl -X POST http://127.0.0.1:8000/api/apps/my-service/rollback \
  -H "Content-Type: application/json" \
  -d '{"revision": 41, "expected_revision": 42}'
```

A rollback does not rewrite history. It creates a new revision with the
content of the old one, so revisions keep increasing, connected clients are
notified as for any other write, and a rollback can itself be rolled back.
Configuration and schema are restored together.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Status, version, and whether a key is required |
| `GET` | `/ui` | Web UI |
| `GET` | `/docs`, `/redoc` | Interactive API documentation |
| `POST` | `/api/convert` | Convert a payload between JSON, YAML, and TOML |
| | **Apps** | |
| `GET` | `/api/apps` | List apps |
| `POST` | `/api/apps` | Create an app |
| `GET` | `/api/apps/{app}` | Get an app's metadata |
| `PUT` | `/api/apps/{app}` | Replace an app's configuration, schema, and description |
| `PATCH` | `/api/apps/{app}/metadata` | Rename an app or change its description |
| `DELETE` | `/api/apps/{app}` | Delete an app |
| | **Configuration** | |
| `GET` | `/api/apps/{app}/config` | Get the configuration |
| `PUT` | `/api/apps/{app}/config` | Replace the configuration |
| `GET` | `/api/apps/{app}/config/{path}` | Get the value at a dotted path |
| `PUT` | `/api/apps/{app}/config/{path}` | Set the value at a dotted path |
| `DELETE` | `/api/apps/{app}/config/{path}` | Delete the key at a dotted path |
| `POST` | `/api/apps/{app}/validate` | Check a payload without storing it |
| | **Schema** | |
| `GET` | `/api/apps/{app}/schema` | Get the schema |
| `PUT` | `/api/apps/{app}/schema` | Replace or clear the schema |
| | **History** | |
| `GET` | `/api/apps/{app}/history` | List revisions, newest first |
| `GET` | `/api/apps/{app}/history/{revision}` | Get one revision |
| `POST` | `/api/apps/{app}/rollback` | Restore a revision as a new revision |

## WebSocket

`/ws/{app}` streams an app's state. The server sends one `initial_config`
message on connect and an `update` message after every change:

```json
{
  "type": "update",
  "app": "my-service",
  "generation": "53e218c16aeb416196b3d396e7570379",
  "revision": 42,
  "data": {"database": {"host": "localhost", "port": 5432}},
  "schema": null,
  "description": null,
  "updated_at": "2026-01-01T00:00:00+00:00"
}
```

Each message carries the complete state, so a client never has to apply
deltas. The stream is receive-only: writes always go through REST.

Browsers cannot set headers on a WebSocket, so the handshake also accepts the
key in a `NACHO_api_key` cookie.
