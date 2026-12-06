# CLI

The `nacho` command runs the [server](server.md) and reads and changes
configuration, either in a local file or on a server.

```bash
nacho --help
nacho <command> --help
```

## Conventions

A command works on a local file when given `--config <file>`, and on a
server when given `--remote <url>`. Commands that only make sense against a
server require `--remote`.

| Option | Applies to | Purpose |
|---|---|---|
| `--config <file>` | local | The configuration file |
| `--schema <file>` | local | JSON Schema to enforce on local writes |
| `--remote <url>` | remote | Base URL of the server |
| `--app-name <name>` | remote | The app to use. Default `default` |
| `--api-key <key>` | remote | Key for a server that requires one |
| `--revision <n>` | remote writes | Fail instead of overwriting if the app has moved past revision `n` |
| `--format json\|yaml\|toml` | output | Output format. Default `json` |

The examples below write `$URL` for the server address, such as
`http://127.0.0.1:8000`.

Results go to stdout and errors to stderr. Exit codes distinguish the kinds
of failure, so scripts never need to parse messages:

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Error: validation failure, transport failure, or a missing extra |
| `2` | Usage error |
| `3` | Not found: app, key, or revision |
| `4` | Revision conflict |
| `5` | Authentication failure, or a read-only server |

## Server

```bash
nacho server --config config.yaml --api-key "$NACHO_KEY"
```

See [Running](server.md#running) for every flag.

## Values

```bash
nacho get --config config.yaml                    # the whole config
nacho get database.host --config config.yaml      # one key
nacho get --remote $URL --app-name my-service --show-revision

nacho set cache.ttl 600 --config config.yaml
nacho set cache.ttl 600 --remote $URL --revision 3
nacho delete legacy.setting --remote $URL
```

`nacho get` on a missing key exits with code 3.

`nacho set` infers the type of a value. Override it when the guess would be
wrong:

```bash
nacho set app.version 3.10 --type str --config config.yaml
nacho set app.flags '{"beta": true}' --type json --config config.yaml
```

`--type` accepts `auto`, `str`, `int`, `float`, `bool`, and `json`.

Local writes read the file, change it, and write it back atomically, without
a lock across processes. Two commands racing on one file can lose an update;
point concurrent writers at a server and use `--revision`.

## Validation

```bash
nacho validate --config config.yaml --schema schema.json   # against a local schema
nacho validate --config config.yaml --remote $URL          # against the server's schema
```

## Apps

```bash
nacho apps list --remote $URL
nacho apps create my-service --remote $URL \
  --config config.yaml --schema schema.json --description "Core service"
nacho apps show --remote $URL --app-name my-service
nacho apps rename my-service-v2 --remote $URL --app-name my-service
nacho apps describe "Payments service" --remote $URL --app-name my-service
nacho apps delete my-service --remote $URL
```

## Schemas

```bash
nacho schema get --remote $URL --app-name my-service
nacho schema push schema.json --remote $URL --app-name my-service
```

## History

```bash
nacho history list --remote $URL --app-name my-service
nacho history show 41 --remote $URL --app-name my-service
nacho history diff 41 42 --remote $URL --app-name my-service   # between two revisions
nacho history diff 41 --remote $URL --app-name my-service      # between 41 and now

nacho rollback 41 --remote $URL --app-name my-service --revision-check 42
```

`rollback` restores a revision as a new revision. `--revision-check` makes it
fail if the app is no longer at the revision you expect.

## Watching

```bash
nacho watch --remote $URL --app-name my-service
```

Prints the current configuration, then one JSON line for every change, until
interrupted.

## Scaffolding

```bash
nacho init config.yaml --template web-app
```

Creates a configuration file from a template: `empty`, `default`, `web-app`,
`api-service`, or `microservice`. It refuses to overwrite an existing file.
