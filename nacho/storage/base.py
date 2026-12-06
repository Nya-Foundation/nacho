"""Abstract base for storage backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


class StorageError(Exception):
    """Raised when a storage operation fails."""


class RemoteError(StorageError):
    """A remote Nacho server operation failed.

    Carries the HTTP status and the server's JSON ``detail`` payload when
    available, so callers see the actual reason (schema violations,
    conflict info) instead of a bare status code.
    """

    def __init__(self, message: str, *, status: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


class AuthError(RemoteError):
    """The server rejected the request's credentials (401/403)."""


class NotFoundError(RemoteError):
    """The requested app, path, or revision does not exist (404)."""


class ConflictError(RemoteError):
    """A revision-checked write lost the race (409)."""

    def __init__(
        self,
        message: str,
        *,
        detail: Any = None,
        expected: int | None = None,
        actual: int | None = None,
    ) -> None:
        super().__init__(message, status=409, detail=detail)
        self.expected = expected
        self.actual = actual


class StorageBackend(ABC):
    """Pluggable persistence layer for Nacho.

    Subclasses implement load() and save(); everything else is optional.
    The on_remote_change callback is set by Nacho to propagate
    externally-triggered changes back into the in-memory config.
    """

    def __init__(self) -> None:
        self.on_remote_change: Callable[[dict[str, Any]], None] | None = None

    @abstractmethod
    def load(self) -> dict[str, Any]:
        """Read and return the full config dict."""

    @abstractmethod
    def save(self, data: dict[str, Any]) -> None:
        """Persist *data*.  Raises StorageError on failure."""

    def cleanup(self) -> None:  # noqa: B027 - optional hook, default no-op
        """Release resources (connections, threads, file handles).  Optional."""
