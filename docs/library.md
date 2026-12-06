# Library

`Nacho` is the whole library surface: one object that holds a configuration,
validates every change, and tells your code when something changed. It works
the same whether the data lives in memory, in a file, or on a
[server](remote-client.md).

## Creating a config

```python
from nacho import Nacho

config = Nacho()  # in memory, empty
config = Nacho({"database": {"port": 5432}})  # in memory, seeded
config = Nacho("config.yaml")  # file-backed: .yaml, .json, or .toml
```

A missing file loads as an empty config and is created on the first `save()`.

| Argument | Default | Purpose |
|---|---|---|
| `storage` | `None` | A file path, a dict, or a `StorageBackend` |
| `schema` | `None` | JSON Schema, as a dict or a file path. Needs the `schema` extra |
| `validator` | `None` | Callable for rules a schema cannot express. See [Validation](#validation) |
| `events` | `False` | Dispatch change events. See [Events](#events) |
| `read_only` | `False` | Make every write raise `PermissionError` |
| `env_prefix` | `None` | Overlay environment variables. See [Environment overrides](#environment-overrides) |
| `env_delimiter` | `"_"` | Separator between nesting levels in variable names |
| `env_include`, `env_exclude` | `None` | Dotted paths that may, or may not, be overridden |
| `allow_empty_on_load_error` | `False` | Start empty instead of raising when storage cannot be read |

## Reading

Keys are dotted paths. A numeric segment indexes a list, so `servers.0.port`
and `servers[0].port` are the same key.

```python
config.get("database.host")  # any value, or None
config.get("database.host", "localhost")  # with a default
config.get()  # the whole config
config.get_int("database.port")
config.get_float("cache.ratio")
config.get_bool("app.debug")  # accepts true/false, yes/no, on/off, 1/0
config.get_str("app.name")
config.get_list("app.tags")
config.get_dict("app.options")
config.json()  # the whole config as a JSON string
```

Reads return copies, so changing a returned dict or list never changes the
config. A typed getter returns its default when the value is missing or cannot
be coerced.

Avoid literal dots in key names and keys that are numeric strings; both are
ambiguous in a dotted path.

## Writing

```python
config.set("database.host", "db.internal")  # one key, creating parents
config.update({"logging": {"level": "DEBUG"}})  # deep merge
config.replace({"database": {"port": 5432}})  # the whole config
config.delete("legacy.setting")
```

Each write returns `True` when it changed something. Writes change memory
only; storage is touched when you ask:

```python
config.save()  # persist to storage
config.load()  # re-read from storage, discarding unsaved changes
```

File saves are atomic: the file is replaced in one step and is never left
half-written.

### Transactions

A transaction groups several writes into one change. It commits when the
block exits normally and is discarded if the block raises.

```python
with config.transaction() as txn:
    txn.set("database.host", "new-host")
    txn.set("database.port", 5433)
# validated once, handlers fire once
```

Commit replays the transaction's operations onto the current config, so an
unrelated write that landed while the block was open is kept.

## Validation

With a schema, an invalid write raises `ValidationError` before anything
changes, so the config is never left in an invalid state.

```python
from nacho import Nacho, ValidationError

config = Nacho("config.yaml", schema="schema.json")

try:
    config.set("database.port", "not-a-number")
except ValidationError as e:
    print(e.errors)  # ["database.port: 'not-a-number' is not of type 'integer'"]

config.validate()  # violations in the current config
config.check({"database": {"port": 80}})  # violations in any dict, nothing applied
```

Both `validate()` and `check()` return a list of messages, empty when valid.

For rules a JSON Schema cannot express, such as a relationship between two
fields, pass a `validator`. It runs after the schema check on every candidate
config, including writes that arrive through the server and the web UI.

```python
def ports_must_differ(data):
    if data["http"]["port"] == data["admin"]["port"]:
        raise ValidationError(["http.port and admin.port must differ"])


config = Nacho("config.yaml", schema="schema.json", validator=ports_must_differ)
```

Raise `ValidationError` with a list of messages. Any other `ValueError` is
reported as a single message.

## Events

With `events=True`, handlers run after every successful change, whether it was
made locally, loaded from storage, or pushed by a server.

```python
from nacho import EventType, Nacho

config = Nacho("config.yaml", events=True)


@config.on_change("database.*")
def on_database_change(path, old_value, new_value, **_):
    print(f"{path}: {old_value} -> {new_value}")


@config.on_change("@global")
def on_any_change(**_):
    print("config changed")


@config.on_event([EventType.CREATE, EventType.DELETE], path_pattern="cache.*")
def on_cache_keys(event_type, path, **_):
    print(event_type.name, path)
```

| Pattern | Fires |
|---|---|
| `"database.*"` | For every changed key under `database` |
| `"*"` | For every changed key |
| `"@global"` | Once per write, however many keys it changed |
| `None` (default) | For every changed key, and once more per write |

A handler receives `event_type`, `path`, `old_value`, `new_value`, and
`config_data` as keyword arguments. `on_change` handles `CHANGE`, which
accompanies every `CREATE`, `UPDATE`, and `DELETE`; `on_event` selects those
types individually, or `RELOAD` for a full `load()`.

Handlers may be `async`. They are scheduled on the running event loop when
there is one, and run to completion otherwise. Handlers run on the thread that
made the change, and an exception in one handler is logged without affecting
the others.

## Environment overrides

`env_prefix` overlays environment variables on the config when it loads.

```bash
export MYAPP_DATABASE_HOST=db.internal
export MYAPP_DATABASE_PORT=5433
export MYAPP_DB__MAX_CONNECTIONS=50
```

```python
config = Nacho("config.yaml", env_prefix="MYAPP")

config.get("database.host")  # "db.internal"
config.get("database.port")  # 5433
config.get("db.max_connections")  # 50
```

- **Names.** `PREFIX_SECTION_KEY` sets `section.key`. When a key itself
  contains the delimiter, double it between levels: `MYAPP_DB__MAX_CONNECTIONS`
  sets `db.max_connections`.
- **Types.** `true`/`false`, `yes`/`no`, and `on`/`off` become booleans.
  Integers and floats become numbers, and text that looks like JSON is parsed.
  A float is only parsed when it round-trips, so `3.10` stays a string. Quote a
  value to keep it a string: `MYAPP_PORT='"8080"'`.
- **Persistence.** Overrides are a runtime overlay. `save()` writes the stored
  config, never the overridden view.
