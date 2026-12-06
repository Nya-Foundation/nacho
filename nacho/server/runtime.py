"""Runtime state for the Nacho API server."""

from __future__ import annotations

import asyncio
import builtins
import copy
import logging
import os
import threading
import uuid
from collections.abc import Callable, Coroutine, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import WebSocket

from nacho.config import Nacho
from nacho.utils.io import load_file, save_file

from .models import validate_app_name


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def safe_child_path(base: Path, name: str) -> Path:
    """Join *name* onto *base*, refusing anything that escapes it.

    App names are validated against a strict regex before they reach the
    filesystem, so this normalize-and-check is defense in depth — and the
    kind of guard static analysis can verify.
    """
    base_str = str(base)
    candidate = os.path.normpath(os.path.join(base_str, name))
    if not candidate.startswith(base_str + os.sep):
        raise ValueError(f"Path component {name!r} escapes {base_str!r}")
    return Path(candidate)


class RevisionConflictError(RuntimeError):
    """Raised when a write targets an older app revision."""

    def __init__(self, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"Revision conflict: expected {expected}, current revision is {actual}")


# A subscriber that cannot accept a frame within this window is dropped so it
# never delays delivery to the other subscribers of the same app.
_WS_SEND_TIMEOUT = 10.0


class WebSocketHub:
    """Tracks WebSocket subscribers for one app."""

    def __init__(self, app_name: str, logger: logging.Logger) -> None:
        self.app_name = app_name
        self.logger = logger
        self._connections: list[WebSocket] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.RLock()

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._connections)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        with self._lock:
            self._loop = asyncio.get_running_loop()
            self._connections.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        with self._lock:
            if websocket in self._connections:
                self._connections.remove(websocket)
            if not self._connections:
                self._loop = None

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Send *message* to every subscriber concurrently.

        Sends are gathered so one slow client cannot delay the others, and
        each send is capped by a timeout so a half-dead connection is
        dropped instead of stalling the broadcast task forever.
        """
        with self._lock:
            connections = list(self._connections)
        if not connections:
            return
        results = await asyncio.gather(
            *(
                asyncio.wait_for(websocket.send_json(message), _WS_SEND_TIMEOUT)
                for websocket in connections
            ),
            return_exceptions=True,
        )
        for websocket, result in zip(connections, results, strict=False):
            if isinstance(result, Exception):
                self.logger.warning("WebSocket send failed for %s: %s", self.app_name, result)
                self.disconnect(websocket)

    def schedule(self, callback: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Schedule async WebSocket work on the connection loop when clients exist."""
        with self._lock:
            loop = self._loop
            has_connections = bool(self._connections)
        if loop is None or not has_connections:
            return
        if loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(callback(), loop)
        except RuntimeError as exc:
            self.logger.warning(
                "WebSocket broadcast scheduling failed for %s: %s", self.app_name, exc
            )

    def close_all(self) -> None:
        with self._lock:
            loop = self._loop
            connections = list(self._connections)
            self._connections.clear()
            self._loop = None

        if loop is None or loop.is_closed():
            return
        for websocket in connections:
            try:
                asyncio.run_coroutine_threadsafe(websocket.close(), loop)
            except RuntimeError:
                pass


@dataclass
class ConfigApp:
    """A managed app plus API metadata."""

    name: str
    config: Nacho
    description: str | None = None
    schema: dict[str, Any] | None = None
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger(__name__))
    revision: int = 1
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    generation: str = ""

    def __post_init__(self) -> None:
        self.hub = WebSocketHub(self.name, self.logger)
        # Serializes mutation + persistence of THIS app only, so writes to
        # different apps never block each other. Always acquired after (never
        # while holding, then re-taking) the AppManager lock.
        self.lock = threading.RLock()
        # Tombstone: set by AppManager.delete() so a writer that looked the
        # app up just before deletion cannot resurrect its files on disk.
        self.deleted = False
        self._committed = self.snapshot()

    def broadcast_update(self) -> None:
        self.hub.schedule(self._broadcast_update)

    async def _broadcast_update(self) -> None:
        await self.hub.broadcast(self.event_payload("update"))

    def event_payload(self, event_type: str) -> dict[str, Any]:
        """Return one lock-consistent state frame for WebSocket consumers."""
        with self.lock:
            return {
                "type": event_type,
                "app": self.name,
                "generation": self.generation,
                "revision": self.revision,
                "data": self.config.get_all(),
                "schema": copy.deepcopy(self.schema),
                "description": self.description,
                "updated_at": self.updated_at,
            }

    @property
    def info(self) -> dict[str, Any]:
        with self.lock:
            return {
                "name": self.name,
                "description": self.description,
                "revision": self.revision,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "config_count": len(self.config.get_all()),
                "connections": self.hub.count,
                "schema": self.schema is not None,
            }

    def touch(self) -> None:
        self.revision += 1
        self.updated_at = utc_now()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "name": self.name,
                "description": self.description,
                "revision": self.revision,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "schema": copy.deepcopy(self.schema),
                "config": self.config.get_all(),
            }

    def cleanup(self) -> None:
        self.config.cleanup()
        self.hub.close_all()


class HistoryStore:
    """Ring buffer of per-app revision snapshots.

    Disk-backed when a data directory is configured (one JSON file per
    revision under ``data_dir/history/{app}/``), in-memory otherwise.
    A ``limit`` of 0 disables history entirely.
    """

    def __init__(self, data_dir: Path | None, limit: int = 50) -> None:
        if limit < 0:
            raise ValueError("history_limit must be zero or greater")
        self.limit = limit
        self.dir = Path(data_dir) / "history" if data_dir else None
        self._mem: dict[str, dict[int, dict[str, Any]]] = {}
        if self.enabled and self.dir is not None and not self.dir.exists():
            self.dir.mkdir(parents=True, mode=0o700)

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    def _app_dir(self, name: str) -> Path:
        validate_app_name(name)
        return safe_child_path(self.dir, name)  # type: ignore[arg-type]

    def _snapshot_path(self, name: str, revision: int) -> Path:
        return safe_child_path(self._app_dir(name), f"{revision:08d}.json")

    def record(self, snapshot: dict[str, Any], *, prune: bool = True) -> None:
        """Store *snapshot* under its revision and prune beyond the limit."""
        if not self.enabled:
            return
        name = snapshot["name"]
        revision = int(snapshot["revision"])
        if self.dir is None:
            revisions = self._mem.setdefault(name, {})
            revisions[revision] = copy.deepcopy(snapshot)
            if prune:
                self.prune(name)
            return
        app_dir = self._app_dir(name)
        if not app_dir.exists():
            app_dir.mkdir(parents=True, mode=0o700)
        save_file(self._snapshot_path(name, revision), snapshot, file_mode=0o600)
        if prune:
            self.prune(name)

    def prune(self, name: str) -> None:
        """Apply the retention limit after a revision is fully committed."""
        if not self.enabled:
            return
        if self.dir is None:
            revisions = self._mem.get(name, {})
            for old in sorted(revisions)[: -self.limit]:
                del revisions[old]
            return
        files = sorted(self._app_dir(name).glob("*.json"))
        for stale in files[: -self.limit]:
            stale.unlink(missing_ok=True)

    def list(self, name: str) -> builtins.list[dict[str, Any]]:
        """Return snapshot metadata, newest first (no config payloads)."""
        entries = []
        for snapshot in self._iter_snapshots(name):
            entries.append(
                {
                    "revision": snapshot["revision"],
                    "updated_at": snapshot.get("updated_at"),
                    "config_count": len(snapshot.get("config") or {}),
                    "schema": snapshot.get("schema") is not None,
                }
            )
        return sorted(entries, key=lambda e: e["revision"], reverse=True)

    def get(self, name: str, revision: int) -> dict[str, Any] | None:
        if self.dir is None:
            snapshot = self._mem.get(name, {}).get(revision)
            return copy.deepcopy(snapshot) if snapshot else None
        path = self._snapshot_path(name, revision)
        if not path.exists():
            return None
        return load_file(path) or None

    def remove(self, name: str, revision: int) -> None:
        """Remove one snapshot, used to roll back a failed persistence sequence."""
        if self.dir is None:
            revisions = self._mem.get(name)
            if revisions is not None:
                revisions.pop(revision, None)
            return
        self._snapshot_path(name, revision).unlink(missing_ok=True)

    def delete(self, name: str) -> None:
        self._mem.pop(name, None)
        if self.dir is None:
            return
        app_dir = self._app_dir(name)
        if app_dir.is_dir():
            for path in app_dir.glob("*.json"):
                path.unlink(missing_ok=True)
            try:
                app_dir.rmdir()
            except OSError:
                pass

    def rename(self, old: str, new: str) -> None:
        if old in self._mem:
            self._mem[new] = self._mem.pop(old)
        if self.dir is None:
            return
        old_dir = self._app_dir(old)
        if old_dir.is_dir():
            old_dir.rename(self._app_dir(new))

    def _iter_snapshots(self, name: str):
        if self.dir is None:
            yield from self._mem.get(name, {}).values()
            return
        app_dir = self._app_dir(name)
        if not app_dir.is_dir():
            return
        for path in sorted(app_dir.glob("*.json")):
            data = load_file(path)
            if data:
                yield data


class AppStore:
    """Simple durable app store backed by one JSON file per app."""

    def __init__(self, data_dir: Path | None) -> None:
        self.data_dir = Path(data_dir) if data_dir else None
        self.load_errors: list[str] = []
        if self.data_dir and not self.data_dir.exists():
            self.data_dir.mkdir(parents=True, mode=0o700)

    def _path(self, name: str) -> Path:
        if self.data_dir is None:
            raise RuntimeError("AppStore has no data directory")
        validate_app_name(name)
        return safe_child_path(self.data_dir, f"{name}.json")

    def load(self) -> Iterable[dict[str, Any]]:
        if self.data_dir is None:
            return []
        apps = []
        for path in sorted(self.data_dir.glob("*.json")):
            try:
                data = load_file(path)
            except (OSError, ValueError) as exc:
                # One corrupt file must not take the whole service down or be
                # overwritten by a subsequently auto-created app. Quarantine
                # it beside the state directory for operator recovery.
                message = f"Skipping unreadable app file {path}: {exc}"
                self.load_errors.append(message)
                logging.getLogger(__name__).error(message)
                quarantine = path.with_suffix(path.suffix + ".corrupt")
                counter = 1
                while quarantine.exists():
                    quarantine = path.with_suffix(path.suffix + f".corrupt.{counter}")
                    counter += 1
                try:
                    path.replace(quarantine)
                except OSError:
                    logging.getLogger(__name__).error(
                        "Failed to quarantine unreadable app file %s", path, exc_info=True
                    )
                continue
            if data:
                apps.append(data)
        return apps

    def save(self, app: ConfigApp) -> None:
        if self.data_dir is None:
            return
        save_file(self._path(app.name), app.snapshot(), file_mode=0o600)

    def delete(self, name: str) -> None:
        if self.data_dir is None:
            return
        self._path(name).unlink(missing_ok=True)


class AppManager:
    """Owns managed apps and persistence."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        logger: logging.Logger | None = None,
        history_limit: int = 50,
    ) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self.store = AppStore(data_dir)
        self.history = HistoryStore(data_dir, limit=history_limit)
        self.generation = uuid.uuid4().hex
        self._apps: dict[str, ConfigApp] = {}
        # Guards the _apps dict and cross-app operations (create/rename/
        # delete). Per-app work runs under ConfigApp.lock — see _locked_app.
        self._lock = threading.RLock()

    @contextmanager
    def _locked_app(self, name: str):
        """Yield the named app with its per-app lock held.

        The manager lock is held only for the lookup, so operations on
        different apps proceed in parallel while revision check, mutation,
        and persistence of one app stay atomic. An app deleted while we
        waited for its lock surfaces as KeyError, exactly like a miss.
        """
        with self._lock:
            app = self._require_app(name)
        with app.lock:
            if app.deleted:
                raise KeyError(name)
            yield app

    @property
    def apps(self) -> dict[str, ConfigApp]:
        with self._lock:
            return dict(self._apps)

    def load_persisted(self) -> None:
        for raw in self.store.load():
            name = raw.get("name")
            if not isinstance(name, str):
                continue
            config_data = raw.get("config") or {}
            schema = raw.get("schema")
            try:
                app = ConfigApp(
                    name=name,
                    config=Nacho(config_data, schema=schema),
                    description=raw.get("description"),
                    schema=schema,
                    logger=self.logger,
                    revision=int(raw.get("revision") or 1),
                    created_at=raw.get("created_at") or utc_now(),
                    updated_at=raw.get("updated_at") or utc_now(),
                    generation=self.generation,
                )
            except Exception as exc:
                # An app whose persisted config no longer satisfies its
                # schema (or is otherwise broken) is skipped with a loud
                # log — a config service must not refuse to start over one
                # bad app and take every other app down with it.
                self.logger.error("Skipping unloadable app %r: %s", name, exc)
                continue
            self._apps[name] = app

    def create(
        self,
        name: str,
        *,
        config_data: dict[str, Any] | None = None,
        config: Nacho | None = None,
        description: str | None = None,
        schema: dict[str, Any] | None = None,
        replace: bool = False,
    ) -> ConfigApp:
        validate_app_name(name)
        with self._lock:
            if name in self._apps and not replace:
                raise ValueError(f"App {name!r} already exists")
            old = self._apps.get(name)
            app_config = config or Nacho(config_data or {}, schema=schema)
            target_schema = copy.deepcopy(schema if schema is not None else app_config.schema)
            target_description = description
            revision = 1
            created_at = utc_now()
            updated_at = created_at

            if old is not None:
                # Startup seeds (notably --config + --data-dir) replace the
                # storage backend, not the revision timeline. Preserve durable
                # metadata and treat changed file content as a normal new
                # revision instead of rewinding the app to r1.
                with old.lock:
                    old_snapshot = old.snapshot()
                    if target_schema is None:
                        target_schema = copy.deepcopy(old.schema)
                    if app_config.schema != target_schema:
                        app_config._force_replace(app_config.get_all(), schema=target_schema)
                    if target_description is None:
                        target_description = old.description
                    revision = old.revision
                    created_at = old.created_at
                    updated_at = old.updated_at
                    old.deleted = True
                    old.cleanup()

            app = ConfigApp(
                name=name,
                config=app_config,
                description=target_description,
                schema=target_schema,
                logger=self.logger,
                revision=revision,
                created_at=created_at,
                updated_at=updated_at,
                generation=self.generation,
            )
            self._apps[name] = app
            if old is None:
                self.store.save(app)
                self.history.record(app.snapshot())
                app._committed = app.snapshot()
            else:
                changed = (
                    app.config.get_all() != old_snapshot["config"]
                    or app.schema != old_snapshot["schema"]
                    or app.description != old_snapshot["description"]
                )
                self.persist(app, changed=changed)
            return app

    def replace(
        self,
        name: str,
        *,
        config_data: dict[str, Any],
        description: str | None = None,
        schema: dict[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> ConfigApp:
        """Replace an app's config/schema/description. Renaming is rename()'s job.

        PUT semantics: an omitted description clears the stored one.
        Identical payloads are no-ops — the revision does not bump, so a
        reconciliation loop re-PUTting the same config cannot flush the
        history ring.
        """
        with self._locked_app(name) as current:
            self._check_revision(current, expected_revision)

            target_schema = schema if schema is not None else current.schema
            schema_changed = target_schema != current.schema
            if schema_changed:
                config_changed = current.config.replace(config_data, schema=target_schema)
            else:
                config_changed = current.config.replace(config_data)
            metadata_changed = description != current.description or schema_changed

            current.description = description
            current.schema = copy.deepcopy(target_schema)
            self.persist(current, changed=config_changed or metadata_changed, notify=True)
            return current

    def get(self, name: str) -> ConfigApp | None:
        with self._lock:
            return self._apps.get(name)

    def list_info(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {name: app.info for name, app in self._apps.items()}

    def rename(
        self,
        current_name: str,
        *,
        new_name: str | None = None,
        description: str | None = None,
        expected_revision: int | None = None,
    ) -> ConfigApp:
        with self._lock:
            app = self._apps.get(current_name)
            if app is None:
                raise KeyError(current_name)
            with app.lock:
                self._check_revision(app, expected_revision)
                changed = False
                if description is not None and description != app.description:
                    app.description = description
                    changed = True

                renamed_to = new_name if new_name and new_name != current_name else None
                if renamed_to is not None:
                    validate_app_name(renamed_to)
                    if renamed_to in self._apps:
                        raise ValueError(f"App {renamed_to!r} already exists")
                    del self._apps[current_name]
                    self.store.delete(current_name)
                    self.history.rename(current_name, renamed_to)
                    app.name = renamed_to
                    app.hub.app_name = renamed_to
                    self._apps[renamed_to] = app
                    changed = True

                try:
                    self.persist(app, changed=changed, notify=changed)
                except Exception:
                    if renamed_to is not None:
                        # persist() restored config/metadata/revision; restore
                        # the cross-app indexes and paths handled here as well.
                        del self._apps[renamed_to]
                        self.store.delete(renamed_to)
                        self.history.rename(renamed_to, current_name)
                        app.name = current_name
                        app.hub.app_name = current_name
                        self._apps[current_name] = app
                        self.store.save(app)
                    raise
            if renamed_to is not None:
                # Disconnect subscribers of the old name: their /ws/{old}
                # endpoint is dead, and a reconnect surfaces a clear
                # "app not found" instead of silently mirroring the renamed
                # app while REST writes target the old name.
                app.hub.close_all()
            return app

    def persist(self, app: ConfigApp, *, changed: bool = True, notify: bool = False) -> None:
        should_notify = False
        with app.lock:
            before = copy.deepcopy(app._committed)
            recorded_revision: int | None = None
            try:
                if changed:
                    app.config.save()
                    app.touch()
                    recorded_revision = app.revision
                    self.history.record(app.snapshot(), prune=False)
                    should_notify = notify
                self.store.save(app)
            except Exception:
                # A failed write must not leave memory claiming a value that the
                # API reported as rejected. Restore the last fully committed
                # snapshot and make a best effort to repair any files already
                # written earlier in this persistence sequence.
                app.config._force_replace(before["config"], schema=before["schema"])
                app.description = before["description"]
                app.schema = copy.deepcopy(before["schema"])
                app.revision = before["revision"]
                app.created_at = before["created_at"]
                app.updated_at = before["updated_at"]
                if recorded_revision is not None:
                    try:
                        self.history.remove(app.name, recorded_revision)
                    except Exception:
                        self.logger.error(
                            "Failed to remove uncommitted history snapshot", exc_info=True
                        )
                try:
                    app.config.save()
                    self.store.save(app)
                except Exception:
                    self.logger.error("Failed to restore persisted app state", exc_info=True)
                raise
            app._committed = app.snapshot()
            if changed:
                try:
                    self.history.prune(app.name)
                except Exception:
                    # Retention is housekeeping; a failed unlink must not turn
                    # an otherwise durable config write into a false failure.
                    self.logger.error("Failed to prune app history", exc_info=True)
        if should_notify:
            app.broadcast_update()

    def replace_config(
        self,
        name: str,
        data: dict[str, Any],
        *,
        expected_revision: int | None = None,
    ) -> ConfigApp:
        with self._locked_app(name) as app:
            self._check_revision(app, expected_revision)
            changed = app.config.replace(data)
            self.persist(app, changed=changed, notify=True)
            return app

    def update_schema(
        self,
        name: str,
        schema: dict[str, Any] | None,
        *,
        expected_revision: int | None = None,
    ) -> ConfigApp:
        """Replace an app's schema; *schema* of ``None`` clears it.

        Re-validates the current configuration against the new schema —
        ``replace()`` raises ValidationError if the config would become invalid.
        """
        with self._locked_app(name) as app:
            self._check_revision(app, expected_revision)
            schema_changed = schema != app.schema
            if schema_changed:
                app.config.replace(app.config.get_all(), schema=schema)
                app.schema = copy.deepcopy(schema)
            self.persist(app, changed=schema_changed, notify=schema_changed)
            return app

    def set_config_path(
        self,
        name: str,
        path: str,
        value: Any,
        *,
        expected_revision: int | None = None,
    ) -> bool:
        with self._locked_app(name) as app:
            self._check_revision(app, expected_revision)
            changed = app.config.set(path, value)
            self.persist(app, changed=changed, notify=True)
            return changed

    def delete_config_path(
        self,
        name: str,
        path: str,
        *,
        expected_revision: int | None = None,
    ) -> bool:
        with self._locked_app(name) as app:
            self._check_revision(app, expected_revision)
            deleted = app.config.delete(path)
            if deleted:
                self.persist(app, changed=True, notify=True)
            return deleted

    def list_history(self, name: str) -> list[dict[str, Any]]:
        with self._lock:
            self._require_app(name)
        # Snapshot files are written atomically, so reading outside the app
        # lock is safe — a concurrent write just isn't in this listing yet.
        return self.history.list(name)

    def get_history_snapshot(self, name: str, revision: int) -> dict[str, Any] | None:
        with self._lock:
            self._require_app(name)
        return self.history.get(name, revision)

    def rollback(
        self,
        name: str,
        revision: int,
        *,
        expected_revision: int | None = None,
    ) -> ConfigApp:
        """Restore config and schema from a history snapshot as a NEW revision.

        History is never rewritten: rolling back to revision 41 creates a
        revision whose content equals snapshot 41, so the counter stays
        monotonic and the rollback itself is undoable.
        """
        with self._locked_app(name) as app:
            self._check_revision(app, expected_revision)
            snapshot = self.history.get(name, revision)
            if snapshot is None:
                raise LookupError(f"Revision {revision} of app {name!r} is not in history")
            target_config = snapshot.get("config") or {}
            target_schema = snapshot.get("schema")
            if target_config == app.config.get_all() and target_schema == app.schema:
                return app  # already identical — no new revision
            app.config.replace(target_config, schema=target_schema)
            app.schema = copy.deepcopy(target_schema)
            self.persist(app, changed=True, notify=True)
            return app

    def delete(self, name: str) -> bool:
        with self._lock:
            app = self._apps.pop(name, None)
        if app is None:
            return False
        # Take the app lock so an in-flight write finishes (or sees the
        # tombstone) before the files disappear.
        with app.lock:
            app.deleted = True
            app.cleanup()
            self.store.delete(name)
            self.history.delete(name)
        return True

    def cleanup(self) -> None:
        with self._lock:
            apps = list(self._apps.values())
            self._apps.clear()
        for app in apps:
            with app.lock:
                app.deleted = True
                app.cleanup()

    def _require_app(self, name: str) -> ConfigApp:
        app = self._apps.get(name)
        if app is None:
            raise KeyError(name)
        return app

    def _check_revision(self, app: ConfigApp, expected_revision: int | None) -> None:
        if expected_revision is None:
            return
        if expected_revision != app.revision:
            raise RevisionConflictError(expected_revision, app.revision)
