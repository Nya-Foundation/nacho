# Remote client

`RemoteStorageBackend` connects a `Nacho` instance to a [server](server.md).
Reads and writes go over the REST API, and changes made by anyone else arrive
over a WebSocket. Everything in the [library guide](library.md) applies
unchanged.

Requires `pip install "nacho-python[remote]"`.

```python
from nacho import Nacho, RemoteStorageBackend

storage = RemoteStorageBackend(
    url="https://config.example.com",
    app_name="my-service",
    api_key="...",
    watch=True,
)
config = Nacho(storage=storage, events=True)

host = config.get("database.host")


@config.on_change("features.*")
def on_feature_change(path, new_value, **_):
    print(f"{path} = {new_value}")
```

| Argument | Default | Purpose |
|---|---|---|
| `url` | required | Base URL of the server |
| `app_name` | `"default"` | The app to read and write |
| `api_key` | `None` | Key for a server that requires one |
| `watch` | `False` | Receive live updates over WebSocket |
| `timeout` | `10.0` | Seconds allowed for each REST request |
| `reconnect` | `0` | Consecutive reconnection attempts before giving up; `0` retries forever |
| `auto_connect` | `True` | Verify the server and credentials at construction |

## Connecting

Connecting never changes the server, and problems surface immediately rather
than later:

- A rejected key raises `AuthError`.
- An unreachable server raises `StorageError`.
- An app that does not exist raises `StorageError` on the first read, so a
  typo in `app_name` cannot quietly produce an empty config.

To create an app from a client, allow the empty start and save:

```python
config = Nacho(storage=storage, allow_empty_on_load_error=True)
config.update({"database": {"host": "localhost"}})
config.save()  # creates the app
```

A service that must never write should pass `read_only=True` to `Nacho`.
Every write then raises `PermissionError` locally, without a request.

## Concurrent writes

The backend remembers the last revision it saw and sends it with every
`save()`. If another client wrote in between, `save()` raises `ConflictError`
instead of overwriting that change. Reload, reapply, and save again:

```python
from nacho import ConflictError

try:
    config.save()
except ConflictError as e:
    print(f"expected revision {e.expected}, server is at {e.actual}")
    config.load()
    config.set("my.key", value)
    config.save()
```

## Live updates

With `watch=True`, each change on the server replaces the local config and
fires the matching [event handlers](library.md#events).

- **Reconnection.** A dropped connection is retried automatically, and the
  attempt counter resets after every successful connection. Keepalive pings
  detect connections that have gone silent.
- **Permanent failures.** A rejected key or a deleted app stops the retry loop
  and logs why.
- **Ordering.** Stale and out-of-order updates are dropped, so the local
  config never moves backwards.

Expose the watcher's state in your own health checks rather than relying on
logs:

| Attribute | Meaning |
|---|---|
| `storage.watching` | Whether the WebSocket is currently connected |
| `storage.last_watch_error` | The most recent watcher error, or `None` |
| `storage.revision` | The last server revision seen |
| `storage.generation` | Identifier of the server process last seen |

Call `config.cleanup()` to close the connection when the service shuts down.

## Errors

| Exception | Raised when |
|---|---|
| `StorageError` | The server is unreachable, or the app does not exist |
| `RemoteError` | The server rejected a request; carries `status` and `detail` |
| `AuthError` | The key is missing or wrong, or the server is read-only |
| `NotFoundError` | The app, path, or revision does not exist |
| `ConflictError` | A revision-checked write lost the race; carries `expected` and `actual` |

`AuthError`, `NotFoundError`, and `ConflictError` are subclasses of
`RemoteError`, which is a subclass of `StorageError`.
