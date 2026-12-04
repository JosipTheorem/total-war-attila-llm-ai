"""Launch Total War: ATTILA with active mods and continue the latest save."""

__all__ = [
    "DEFAULT_GAME_ROOT",
    "EXPECTED_STEAM_APPID",
    "build_launch_command",
    "default_save_dir",
    "find_latest_save",
    "inspect_launch_environment",
    "is_attila_running",
    "parse_used_mods",
    "read_campaign_state",
    "start_game_continue",
    "wait_for_campaign_ready",
]


def __getattr__(name: str):
    if name in __all__:
        from . import launch_continue

        return getattr(launch_continue, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
