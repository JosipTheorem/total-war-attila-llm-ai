"""Simple official Claude Code (`claude`) CLI wrapper."""

from __future__ import annotations

from typing import Any

__all__ = ["build_command", "find_claude", "parse_response", "send_message"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import client

        return getattr(client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
