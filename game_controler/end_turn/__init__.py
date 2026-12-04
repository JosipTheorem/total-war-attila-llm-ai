"""Safe End Turn controller for Total War: ATTILA."""

__all__ = [
    "evaluate_end_turn_readiness",
    "probe_live_snapshot",
    "run_end_turn",
    "wait_for_next_turn",
]


def __getattr__(name: str):
    if name in __all__:
        from . import end_turn

        return getattr(end_turn, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
