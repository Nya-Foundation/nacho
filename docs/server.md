# Server

The server holds one or more named configurations, called apps, and gives
them a [REST API](rest-api.md), a WebSocket stream, a web UI, and a revision
history.

Requires `pip install "nacho-python[server]"`.

## Running

```bash
nacho server \
  --config config.yaml \
  --schema schema.json \
  --data-dir .nacho \
  --api-key "$NACHO_KEY"
```

| Flag | Default | Purpose |
|---|---|---|
| `--host` | `127.0.0.1` | Bind address. Use `0.0.0.0` to accept remote connections |
| `--port` | `8000` | Bind port |
| `--config`, `-c` | none | A file to serve as an app |
| `--schema` | none | JSON Schema enforced on that app |
| `--app-name` | `default` | Name of the app backed by `--config` |
| `--data-dir` | none | Where apps created through the API, and all history, are stored |
| `--api-key` | none | Require this key on every API call |
| `--history-limit` | `50` | Revisions kept per app. `0` disables history |
| `--read-only` | off | Refuse every write |
| `--reload` | off | Restart on code changes, for development |

Without `--data-dir`, apps created through the API and all history live in
memory and are lost when the server stops.

Run exactly one server process per data directory. Revisions and WebSocket
subscriptions live in process memory, so multiple workers, or two servers
sharing a data directory, produce inconsistent revisions and missed updates.

## Authentication

`--api-key` protects the whole API with a single key. Clients send it as
`Authorization: Bearer <key>`. A missing or wrong key gets `401 Unauthorized`.

There is one key and it grants full access. Two separate controls cover
read-only use:

- A server started with `--read-only` answers `403 Forbidden` to every write.
- A client constructed with `read_only=True` refuses to write before sending
  anything.

`/`, `/health`, `/ui`, `/docs`, `/redoc`, and `/openapi.json` are always
public; the data behind the API is what the key protects. Cross-origin
browser access is off unless you pass `cors_origins`.

The server binds to loopback by default. Set an API key before binding to
any other address: without one, anyone who can reach the port can read and
rewrite every configuration.

## Web UI

The UI at `/ui` is a single file served by the server itself.

- **Apps.** Create, rename, describe, and delete.
- **Configuration.** Edit as JSON, YAML, or TOML, validate on demand, and save
  with a revision check so a concurrent change is reported, not overwritten.
- **Schema.** View, replace, or clear. The current configuration must satisfy
  a new schema before it is accepted.
- **History.** Browse revisions, see what each one changed, and restore any
  of them.
- **Live.** Changes made elsewhere appear immediately, and unsaved edits are
  preserved when they do.

When the server has an API key, the UI asks for it once.

## Embedding

`NachoOrchestrator` is the server as a FastAPI application. Mount it inside
an existing app, or build a server in code.

```python
from fastapi import FastAPI
from nacho import Nacho, NachoOrchestrator

app = FastAPI()

orchestrator = NachoOrchestrator(
    apps={"my-service": Nacho("config.yaml", schema="schema.json", events=True)},
    api_key="...",
)
app.mount("/config", orchestrator.app)  # UI at /config/ui
```

| Argument | Default | Purpose |
|---|---|---|
| `apps` | `None` | A `Nacho` instance, or a dict of name to instance |
| `api_key` | `None` | Require this key on every API call |
| `read_only` | `False` | Refuse every write |
| `cors_origins` | `None` | Origins allowed to call the API from a browser |
| `data_dir` | `None` | Where API-created apps and history are stored |
| `history_limit` | `50` | Revisions kept per app |
| `logger` | `None` | Logger to use instead of the default |

Standalone, call `orchestrator.run(host="127.0.0.1", port=8000)`.

An embedded `Nacho` instance is the one your application reads, so its
[event handlers](library.md#events) fire when someone saves in the UI, and
its [`validator`](library.md#validation) can refuse the save.

### Signing users in from the host application

When the host application already authenticates its users, it can sign them
in to the embedded UI. The UI reads its key from two same-origin stores, and
these names are a stable contract:

| Store | Name | Used for |
|---|---|---|
| `localStorage` | `nacho_api_key` | The `Authorization` header on REST calls |
| Cookie | `NACHO_api_key` | The WebSocket handshake, which cannot send headers |

Set both before navigating to the UI. The cookie value must be URL-encoded,
and its path must be the mount point: `/config` for a UI at `/config/ui`, and
`/` for a UI at `/ui`.

```js
function signInToNacho(key, mountPath = "/") {
  localStorage.setItem("nacho_api_key", key);
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie =
    "NACHO_api_key=" + encodeURIComponent(key) +
    "; path=" + mountPath + "; SameSite=Strict" + secure;
}
```

Only do this for users allowed to manage configuration, since the key grants
full access. Never put the key in a URL: query strings leak through browser
history, `Referer` headers, and proxy logs.

## Docker

```bash
# Local use: publish on loopback only
docker run -p 127.0.0.1:8000:8000 k3scat/nacho

# Shared use: set a key, mount a config, persist state
docker run -p 8000:8000 \
  -v "$PWD/config.yaml:/app/config.yaml" \
  -v nacho-data:/app/data \
  k3scat/nacho server --host 0.0.0.0 \
    --config config.yaml --data-dir /app/data --api-key "$NACHO_KEY"
```

The image is also published as `ghcr.io/nya-foundation/nacho`. It runs as a
non-root user, listens on port 8000, and reports health through `/health`.
The entrypoint is `nacho`, so anything after the image name is a `nacho`
command; the default is `server --host 0.0.0.0 --config config.yaml`.

`docker compose up` in a checkout starts a server on loopback with state in
a named volume.

## Operating notes

- **Hand edits.** Changes made to a `--config` file while the server runs
  are not detected, and the server's next write replaces them. Change
  configuration through the API, the CLI, or the UI.
- **Request size.** Request bodies are limited to 2 MiB.
- **File permissions.** State and history directories are created with mode
  `0700` and their files with `0600`. Existing permissions are kept.
- **Scale.** State is file-backed and single-process. The built-in key suits
  private and single-tenant deployments; put a gateway in front for scoped
  access, audit logging, or rate limiting.
