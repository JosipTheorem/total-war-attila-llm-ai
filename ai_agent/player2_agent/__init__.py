"""Player2 (`player2`) wrapper over the Player2 desktop app's localhost HTTP API."""

from __future__ import annotations

from typing import Any

__all__ = ["find_player2", "list_models", "send_message", "Player2Session"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import client

        return getattr(client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
