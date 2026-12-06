"""Nacho — schema-first dynamic configuration manager."""

from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .env import FALSY_STRINGS, TRUTHY_STRINGS, EnvOverrideHandler
from .event import (
    Change,
    EventPipeline,
    EventType,
    Transaction,
    detect_changes,
    on_change,
    on_event,
)
from .schema import SchemaValidator
from .storage.base import StorageBackend, StorageError
from .storage.file import FileStorageBackend
from .utils.path import deep_merge, delete_nested_value, get_nested_value, set_nested_value

logger = logging.getLogger(__name__)

_UNCHANGED = object()


class Nacho:
    """Dynamic configuration manager with optional schema enforcement.

    Construction shortcuts::

        Nacho()                            # in-memory only
        Nacho({"key": "value"})            # in-memory with initial data
        Nacho("config.yaml")               # file-backed
        Nacho(storage=FileStorageBackend("config.yaml"))   # explicit backend
        Nacho(storage=RemoteStorageBackend("http://…"))    # remote

    Schema-first (raises ValidationError on invalid writes)::

        Nacho("config.yaml", schema="schema.json")
    """

    def __init__(
        self,
        storage: StorageBackend | str | Path | dict[str, Any] | None = None,
        *,
        schema: str | Path | dict[str, Any] | None = None,
        env_prefix: str | None = None,
        env_delimiter: str = "_",
        env_include: list[str] | None = None,
        env_exclude: list[str] | None = None,
        read_only: bool = False,
        events: bool = False,
        allow_empty_on_load_error: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        # Acquired before _lock is released on a write, so events are always
        # dispatched in the order the state swaps happened (and saves persist
        # in snapshot order) without holding the write lock during handlers.
        self._emit_lock = threading.RLock()
        self._save_lock = threading.RLock()
        self._read_only = read_only
        self._events_disabled = not events
        self._allow_empty_on_load_error = allow_empty_on_load_error
        self._pipeline = EventPipeline()

        self._validator: SchemaValidator | None = self._init_validator(schema)
        self._env: EnvOverrideHandler | None = self._init_env(
            env_prefix, env_delimiter, env_include, env_exclude
        )

        # _stored_data is the persistable config. _data is the effective view
        # after runtime overlays such as environment variables are applied.
        self._stored_data: dict[str, Any] = {}
        self._data: dict[str, Any] = {}
        self._storage: StorageBackend | None = self._init_storage(storage)

        if self._storage is not None:
            self._storage.on_remote_change = self._on_remote_push

        self._load_initial()

    # ------------------------------------------------------------------
    # Construction helpers (private)
    # ------------------------------------------------------------------

    def _init_storage(
        self, raw: StorageBackend | str | Path | dict[str, Any] | None
    ) -> StorageBackend | None:
        if raw is None:
            return None
        if isinstance(raw, StorageBackend):
            return raw
        if isinstance(raw, (str, Path)):
            return FileStorageBackend(raw)
        if isinstance(raw, dict):
            self._stored_data = copy.deepcopy(raw)
            return None
        raise TypeError(
            f"storage must be a StorageBackend, file path, or dict — got {type(raw).__name__!r}"
        )

    def _init_validator(self, schema: str | Path | dict[str, Any] | None) -> SchemaValidator | None:
        if schema is None:
            return None
        return SchemaValidator(schema)

    def _init_env(
        self,
        prefix: str | None,
        delimiter: str,
        include: list[str] | None,
        exclude: list[str] | None,
    ) -> EnvOverrideHandler | None:
        if prefix is None:
            return None
        return EnvOverrideHandler(
            prefix=prefix,
            nested_delimiter=delimiter,
            include_paths=include,
            exclude_paths=exclude,
        )

    def _load_initial(self) -> None:
        if self._storage is None:
            # In-memory seed: still apply env overrides if configured.
            self._data = self._effective_from_stored(self._stored_data)
            self._validate(self._data)
            return
        try:
            raw = self._storage.load()
        except StorageError as exc:
            if not self._allow_empty_on_load_error:
                raise
            logger.error("Failed to load initial config; starting empty: %s", exc)
            raw = {}
        if not isinstance(raw, dict):
            raise StorageError(f"Storage backend returned {type(raw).__name__}, expected dict")
        self._stored_data = copy.deepcopy(raw)
        self._data = self._effective_from_stored(self._stored_data)
        self._validate(self._data)

    def _apply_env(self, raw: dict[str, Any]) -> dict[str, Any]:
        if self._env is None:
            return copy.deepcopy(raw)
        return self._env.apply(raw)

    def _effective_from_stored(self, stored: dict[str, Any]) -> dict[str, Any]:
        return self._apply_env(stored)

    # ------------------------------------------------------------------
    # Remote push handler
    # ------------------------------------------------------------------

    def _on_remote_push(self, incoming: dict[str, Any]) -> None:
        """Called by the remote storage backend when the server pushes a change."""
        self._force_replace(incoming)

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> Nacho:
        return self

    def __exit__(self, *_: Any) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        if self._storage:
            self._storage.cleanup()

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def get(self, key: str | None = None, default: Any = None) -> Any:
        """Return the value at dot-notation *key*, or *default* if absent."""
        with self._lock:
            if key is None:
                return copy.deepcopy(self._data)
            return copy.deepcopy(get_nested_value(self._data, key, default))

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def get_int(self, key: str, default: int | None = None) -> int | None:
        value = self.get(key, default)
        if value is None:
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            logger.warning("Cannot coerce %r to int for key %r", value, key)
            return default

    def get_float(self, key: str, default: float | None = None) -> float | None:
        value = self.get(key, default)
        if value is None:
            return default
        try:
            return float(value)
        except (ValueError, TypeError):
            logger.warning("Cannot coerce %r to float for key %r", value, key)
            return default

    def get_bool(self, key: str, default: bool | None = None) -> bool | None:
        value = self.get(key, default)
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            # "1"/"0" fall through to the int() coercion below.
            if value.lower() in TRUTHY_STRINGS:
                return True
            if value.lower() in FALSY_STRINGS:
                return False
        try:
            return bool(int(value))
        except (ValueError, TypeError):
            logger.warning("Cannot coerce %r to bool for key %r", value, key)
            return default

    def get_str(self, key: str, default: str | None = None) -> str | None:
        value = self.get(key, default)
        return str(value) if value is not None else default

    def get_list(self, key: str, default: list | None = None) -> list | None:
        value = self.get(key, default)
        if value is None:
            return default
        if isinstance(value, list):
            return value
        logger.warning("Value for %r is not a list", key)
        return default

    def get_dict(self, key: str, default: dict | None = None) -> dict | None:
        value = self.get(key, default)
        if value is None:
            return default
        if isinstance(value, dict):
            return value
        logger.warning("Value for %r is not a dict", key)
        return default

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def set(self, key: str, value: Any) -> bool:
        """Set *key* to *value*.

        Returns True when something actually changed.
        Validates against schema before applying when a schema is configured.
        Raises ValidationError if the resulting config would be invalid.
        Raises ValueError when the path cannot be written (an intermediate
        segment holds a scalar).
        Raises PermissionError when the instance is read-only.
        """
        self._check_writable()
        with self._lock:
            candidate_stored = copy.deepcopy(self._stored_data)
            if not set_nested_value(candidate_stored, key, value):
                return False
            candidate = self._effective_from_stored(candidate_stored)
            self._validate(candidate)
            old = self._data
            if self._env is not None and candidate == old:
                logger.warning(
                    "set(%r): stored value updated, but the effective value is "
                    "unchanged because an environment override masks it",
                    key,
                )
            self._stored_data = candidate_stored
            self._data = candidate
            self._emit_lock.acquire()
        try:
            self._emit(old, candidate)
        finally:
            self._emit_lock.release()
        return True

    def delete(self, key: str) -> bool:
        """Remove *key* from the config.  Returns True if the key existed."""
        self._check_writable()
        with self._lock:
            _MISSING = object()
            if get_nested_value(self._stored_data, key, _MISSING) is _MISSING:
                return False
            old = self._data
            candidate_stored = copy.deepcopy(self._stored_data)
            delete_nested_value(candidate_stored, key)
            candidate = self._effective_from_stored(candidate_stored)
            self._validate(candidate)
            self._stored_data = candidate_stored
            self._data = candidate
            self._emit_lock.acquire()
        try:
            self._emit(old, candidate)
        finally:
            self._emit_lock.release()
        return True

    def update(self, data: dict[str, Any]) -> bool:
        """Deep-merge *data* into the current config.

        Returns True when something actually changed.
        """
        self._check_writable()
        if not data:
            return False
        with self._lock:
            candidate_stored = deep_merge(data, self._stored_data)
            candidate = self._effective_from_stored(candidate_stored)
            if candidate_stored == self._stored_data and candidate == self._data:
                return False
            self._validate(candidate)
            old = self._data
            self._stored_data = candidate_stored
            self._data = candidate
            self._emit_lock.acquire()
        try:
            self._emit(old, candidate)
        finally:
            self._emit_lock.release()
        return True

    def replace(
        self,
        data: dict[str, Any],
        *,
        schema: object = _UNCHANGED,
    ) -> bool:
        """Replace the entire config with *data*.

        Returns True when something actually changed.
        Raises PermissionError for read-only instances.
        """
        self._check_writable()
        return self._force_replace(data, schema=schema)

    def _force_replace(self, data: dict[str, Any], *, schema: object = _UNCHANGED) -> bool:
        """Replace without the read-only check (used by remote push)."""
        if not isinstance(data, dict):
            raise TypeError(f"replace() expects a dict, got {type(data).__name__!r}")
        if schema is _UNCHANGED:
            validator = self._validator
        else:
            validator = self._init_validator(schema)  # type: ignore[arg-type]

        with self._lock:
            candidate_stored = copy.deepcopy(data)
            candidate = self._effective_from_stored(candidate_stored)
            self._validate_with(candidate, validator)
            schema_changed = schema is not _UNCHANGED
            if (
                candidate_stored == self._stored_data
                and candidate == self._data
                and not schema_changed
            ):
                return False
            old = self._data
            self._validator = validator
            self._stored_data = candidate_stored
            self._data = candidate
            self._emit_lock.acquire()
        try:
            self._emit(old, candidate)
        finally:
            self._emit_lock.release()
        return True

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def load(self) -> dict[str, Any]:
        """Reload from storage and apply env overrides.  Emits RELOAD event."""
        if self._storage is None:
            with self._lock:
                return copy.deepcopy(self._data)
        try:
            raw = self._storage.load()
        except StorageError as exc:
            if not self._allow_empty_on_load_error:
                raise
            logger.error("Reload failed; keeping current config: %s", exc)
            with self._lock:
                return copy.deepcopy(self._data)

        with self._lock:
            old = self._data
            if not isinstance(raw, dict):
                raise StorageError(f"Storage backend returned {type(raw).__name__}, expected dict")
            candidate_stored = copy.deepcopy(raw)
            candidate = self._effective_from_stored(candidate_stored)
            self._validate(candidate)
            self._stored_data = candidate_stored
            self._data = candidate
            self._emit_lock.acquire()
        try:
            if not self._events_disabled:
                reload_change = Change(EventType.RELOAD, None, old, candidate)
                self._pipeline.dispatch([reload_change], candidate)
                changes = detect_changes(old, candidate)
                if changes:
                    self._pipeline.dispatch(changes, candidate)
        finally:
            self._emit_lock.release()
        return copy.deepcopy(candidate)

    def save(self) -> None:
        """Persist current in-memory config to storage.

        Raises PermissionError for read-only instances.
        Raises StorageError on backend failure.
        """
        self._check_writable()
        if self._storage is None:
            return
        with self._lock:
            data = copy.deepcopy(self._stored_data)
            self._save_lock.acquire()
        try:
            self._storage.save(data)
        finally:
            self._save_lock.release()
        logger.debug("Config saved via %s", self._storage)

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def validate(self) -> list[str]:
        """Return a list of schema violation strings (empty = valid).

        Does not raise — use this when you want to inspect errors without
        catching an exception.
        """
        if self._validator is None:
            return []
        with self._lock:
            data = copy.deepcopy(self._data)
        return self._validator.check(data)

    @property
    def schema(self) -> dict[str, Any] | None:
        """The currently enforced JSON Schema, or ``None`` when validation is off."""
        if self._validator is None:
            return None
        return self._validator.schema

    # ------------------------------------------------------------------
    # Transactions
    # ------------------------------------------------------------------

    def transaction(self) -> _TransactionContext:
        """Return a context manager for atomic multi-key updates.

        Example::
            with config.transaction() as txn:
                txn.set("db.host", "localhost")
                txn.set("db.port", 5432)
            config.save()
        """
        return _TransactionContext(self)

    # ------------------------------------------------------------------
    # Event decorators
    # ------------------------------------------------------------------

    def on_change(self, path_pattern: str | None = None, priority: int = 100) -> Callable:
        """Decorator: register a handler for CHANGE events matching *path_pattern*.

        ``path_pattern=None`` (default) — fires for any CHANGE at any path.
        ``path_pattern="@global"``       — fires exactly once per mutation (aggregate event).
        ``path_pattern="*"``             — fires for every per-path CHANGE (not aggregate).
        ``path_pattern="database.*"``    — fires for any key under ``database``.
        """
        self._warn_if_events_disabled()
        return on_change(self._pipeline, path_pattern, priority)

    def on_event(
        self,
        event_type: EventType | list[EventType],
        path_pattern: str | None = None,
        priority: int = 100,
    ) -> Callable:
        """Decorator: register a handler for specific *event_type*(s)."""
        self._warn_if_events_disabled()
        return on_event(self._pipeline, event_type, path_pattern, priority)

    def _warn_if_events_disabled(self) -> None:
        if self._events_disabled:
            logger.warning(
                "Registering an event handler on a Nacho instance created with "
                "events=False — the handler will never fire. Pass events=True to enable."
            )

    # ------------------------------------------------------------------
    # Schema helpers
    # ------------------------------------------------------------------

    def check(self, data: dict[str, Any]) -> list[str]:
        """Return schema violation strings for *data* without applying it."""
        if self._validator is None:
            return []
        return self._validator.check(data)

    # ------------------------------------------------------------------
    # json helper
    # ------------------------------------------------------------------

    def json(self) -> str:
        import json as _json

        with self._lock:
            return _json.dumps(self._data, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _check_writable(self) -> None:
        if self._read_only:
            raise PermissionError("This Nacho instance is read-only.")

    def _validate(self, data: dict[str, Any]) -> None:
        self._validate_with(data, self._validator)

    def _validate_with(
        self,
        data: dict[str, Any],
        validator: SchemaValidator | None,
    ) -> None:
        if validator is not None:
            validator.validate(data)  # raises ValidationError

    def _emit(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        """Diff *old* → *new* and dispatch events.

        Both arguments are the snapshots swapped under the write lock, so events
        always describe exactly the transition the writer performed. Callers
        acquire _emit_lock before releasing the write lock, so concurrent
        writers deliver their events in swap order. The diff is skipped
        entirely when events are disabled (the default).
        """
        if self._events_disabled:
            return
        changes = detect_changes(old, new)
        if changes:
            self._pipeline.dispatch(changes, new)


# ---------------------------------------------------------------------------
# Transaction context manager
# ---------------------------------------------------------------------------


class _TransactionContext:
    def __init__(self, config: Nacho) -> None:
        self._config = config

    def __enter__(self) -> Transaction:
        self._config._check_writable()
        self._txn = Transaction(self._config)
        return self._txn

    def __exit__(self, exc_type: Any, *_: Any) -> bool:
        if exc_type is None:
            self._txn.commit()
        return False  # never suppress exceptions
