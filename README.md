<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-dark.svg">
  <img src="https://raw.githubusercontent.com/Nya-Foundation/nacho/main/assets/brand/logo-horizontal-light.svg" alt="Nacho" width="300">
</picture>

**Dynamic configuration for Python.**<br>
A library for local files, and a server when changes need to reach running services.

[English](https://github.com/Nya-Foundation/nacho/blob/main/README.md) ·
[中文](https://github.com/Nya-Foundation/nacho/blob/main/README_zh.md) ·
[日本語](https://github.com/Nya-Foundation/nacho/blob/main/README_ja.md)

[![PyPI](https://img.shields.io/pypi/v/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Python](https://img.shields.io/pypi/pyversions/nacho-python.svg)](https://pypi.org/project/nacho-python/)
[![Coverage](https://codecov.io/gh/nya-foundation/nacho/branch/main/graph/badge.svg)](https://codecov.io/gh/nya-foundation/nacho)
[![License](https://img.shields.io/github/license/nya-foundation/nacho.svg)](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)

</div>

Nacho treats configuration as validated, versioned data. Use it as a library
against a local file, or run its server so that every connected service
receives a change the moment it is made, with no redeploy and no restart.

- **Validated.** Every write is checked against a JSON Schema, and optionally
  your own rules, before it is stored.
- **Live.** Services subscribe over WebSocket and react through event handlers.
- **Versioned.** Every revision is kept and can be inspected, compared, and
  restored.
- **Safe under concurrency.** Revision-checked writes turn lost updates into
  explicit conflicts.
- **Format-agnostic.** JSON, YAML, and TOML are interchangeable in files, API
  payloads, and the editor.
- **Self-contained.** The server ships a REST API, a CLI, and a single-file
  web UI with no build step.

## Install

```bash
pip install nacho-python            # library: local files and in-memory configs
pip install "nacho-python[schema]"  # + JSON Schema validation
pip install "nacho-python[server]"  # + configuration server and web UI
pip install "nacho-python[remote]"  # + client for a configuration server
```

Requires Python 3.11 or later. A container image is published as
`k3scat/nacho` and `ghcr.io/nya-foundation/nacho`.

## Use it as a library

```python
from nacho import Nacho

config = Nacho("config.yaml", schema="schema.json", events=True)

port = config.get_int("server.port", default=8000)


@config.on_change("features.*")
def on_flag_change(path, new_value, **_):
    print(f"{path} is now {new_value}")


config.set("features.beta", True)  # validated, then on_flag_change fires
config.save()
```

## Run a server

```bash
nacho server --config config.yaml --schema schema.json --api-key "$NACHO_KEY"
```

The server listens on `http://127.0.0.1:8000` and serves the REST API, the
web UI at `/ui`, and interactive API documentation at `/docs`.

## Connect a service

Swap the file for a `RemoteStorageBackend`. The rest of the code stays the
same, and handlers now fire when anyone changes the configuration on the
server.

```python
from nacho import Nacho, RemoteStorageBackend

config = Nacho(
    storage=RemoteStorageBackend(
        url="http://127.0.0.1:8000",
        app_name="my-service",
        api_key="...",
        watch=True,
    ),
    events=True,
)
```

## Documentation

| Guide | Covers |
|---|---|
| [Library](https://github.com/Nya-Foundation/nacho/blob/main/docs/library.md) | Reading and writing, transactions, validation, events, environment overrides |
| [Remote client](https://github.com/Nya-Foundation/nacho/blob/main/docs/remote-client.md) | Connecting a service to a server, conflicts, reconnection |
| [Server](https://github.com/Nya-Foundation/nacho/blob/main/docs/server.md) | Running and embedding the server, the web UI, authentication, Docker |
| [REST API](https://github.com/Nya-Foundation/nacho/blob/main/docs/rest-api.md) | Endpoints, payloads, revisions, history, the WebSocket stream |
| [CLI](https://github.com/Nya-Foundation/nacho/blob/main/docs/cli.md) | Every `nacho` command and its exit codes |

## Project status

Nacho is feature-complete and in maintenance mode. It receives bug fixes,
security fixes, and dependency updates; new features are not planned. The
public API (the `Nacho` class, the storage backends, the REST API, and the
CLI) is stable under semantic versioning.

## Contributing

See [CONTRIBUTING.md](https://github.com/Nya-Foundation/nacho/blob/main/CONTRIBUTING.md).
Questions and bug reports go to the
[issue tracker](https://github.com/Nya-Foundation/nacho/issues) or the
[Nya Foundation Discord](https://discord.com/invite/pqxuEWEa8h).

## License

[MIT](https://github.com/Nya-Foundation/nacho/blob/main/LICENSE)
