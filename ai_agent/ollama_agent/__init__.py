"""Local Ollama (`ollama`) model wrapper over its localhost HTTP API."""

from __future__ import annotations

from typing import Any

__all__ = ["find_ollama", "list_models", "send_message", "OllamaSession"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import client

        return getattr(client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
