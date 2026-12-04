"""Additive TWASE installer for state_writer (universal across Total War: ATTILA campaigns)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

STATE_WRITER_ROOT = Path(__file__).resolve().parent
REPO_ROOT = STATE_WRITER_ROOT.parent
for _path in (REPO_ROOT, STATE_WRITER_ROOT / "native"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from build import parse_pe_exports  # noqa: E402
from game_controler.start_game_continue.launch_continue import DEFAULT_GAME_ROOT  # noqa: E402
EXPECTED_ENGINE_SHA256 = (
    "8a40cbcff108e1cba14cc7eb6c7f4dfb054c7745b236d1bfc0fde5c85e2a353d"
)
OWNERSHIP_MARKER = "Total War: ATTILA universal state_writer TWASE mod"
READER_OWNERSHIP_MARKER = "Universal, read-only Total War: ATTILA full campaign state dumper"

LUA_SOURCE = STATE_WRITER_ROOT / "scripting.lua"
READER_LUA_SOURCE = REPO_ROOT / "state_reader" / "scripting.lua"
DLL_SOURCE = STATE_WRITER_ROOT / "native" / "build" / "state_writer.dll"
_TWASE_CAMPAIGN_RE = re.compile(r"\(folder field:\s*campaigns/([A-Za-z0-9_.-]+)\)")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _no_window_kwargs() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def is_attila_running() -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Attila.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            **_no_window_kwargs(),
        )
        return "attila.exe" in proc.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def discover_twase_log_campaigns(game_root: Path) -> list[str]:
    """Scan TWASE runtime logs inside game_root for mod-defined campaign folders (e.g. main_attila_map)."""
    logs_dir = game_root / "TWASE" / "logs"
    if not logs_dir.is_dir():
        return []
    found: set[str] = set()
    for log_file in sorted(logs_dir.glob("twase-*.log")):
        try:
            text = log_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _TWASE_CAMPAIGN_RE.finditer(text):
            camp = match.group(1).strip()
            if camp and "/" not in camp and "\\" not in camp and camp not in (".", ".."):
                found.add(camp)
    return sorted(found)


def discover_campaigns(
    game_root: Path,
    requested: list[str] | None = None,
    *,
    discover_logs: bool = False,
    create_missing: bool = False,
) -> list[str]:
    campaigns_dir = game_root / "data" / "campaigns"
    found_set: set[str] = (
        {p.name for p in campaigns_dir.iterdir() if p.is_dir()}
        if campaigns_dir.is_dir()
        else set()
    )
    if discover_logs:
        found_set.update(discover_twase_log_campaigns(game_root))
    found = sorted(found_set)
    if not requested:
        return found
    for camp in requested:
        if any(sep in camp for sep in ("/", "\\")) or camp in (".", ".."):
            raise ValueError(f"Unsafe campaign folder name: {camp!r}")
    missing = [c for c in requested if c not in found]
    if missing and not create_missing:
        raise ValueError(f"Unknown campaign folder(s): {missing} (found: {found})")
    return requested


def inspect_environment(game_root: Path) -> dict[str, object]:
    """Read-only inspection of game root, engine SHA-256, TWASE, packs, and loose mods."""
    engine_path = game_root / "empire.retail.dll"
    engine_exists = engine_path.is_file()
    engine_sha = file_sha256(engine_path) if engine_exists else None

    twase_dll = game_root / "TWASE" / "TWASE.dll"
    winmm_dll = game_root / "winmm.dll"
    twase_cfg = game_root / "TWASE" / "config.ini"
    auto_load_enabled = None
    if twase_cfg.is_file():
        cfg_text = twase_cfg.read_text(encoding="utf-8", errors="ignore")
        for line in cfg_text.splitlines():
            s = line.strip().lower().replace(" ", "")
            if s.startswith("auto_load_mods="):
                auto_load_enabled = s.endswith("=true")

    campaigns_dir = game_root / "data" / "campaigns"
    existing_mods: dict[str, list[str]] = {}
    campaign_entry_points: list[str] = []
    if campaigns_dir.is_dir():
        for camp in sorted(campaigns_dir.iterdir()):
            if not camp.is_dir():
                continue
            entry = camp / "scripting.lua"
            if entry.exists():
                campaign_entry_points.append(str(entry))
            mods_dir = camp / "mods"
            if mods_dir.is_dir():
                existing_mods[camp.name] = sorted(
                    m.name for m in mods_dir.iterdir() if m.is_dir()
                )

    appdata = os.environ.get("APPDATA", "")
    scripts_dir = (
        Path(appdata) / "The Creative Assembly" / "Attila" / "scripts"
        if appdata
        else None
    )
    user_scripts: list[str] = []
    if scripts_dir and scripts_dir.is_dir():
        user_scripts = sorted(p.name for p in scripts_dir.iterdir() if p.is_file())

    data_dir = game_root / "data"
    pack_count = (
        len([p for p in data_dir.glob("*.pack") if p.is_file()])
        if data_dir.is_dir()
        else 0
    )

    return {
        "game_root": str(game_root),
        "game_root_exists": game_root.is_dir(),
        "engine_dll": str(engine_path),
        "engine_sha256": engine_sha,
        "engine_sha256_ok": engine_sha == EXPECTED_ENGINE_SHA256,
        "twase_present": twase_dll.is_file() and winmm_dll.is_file(),
        "twase_auto_load_mods": auto_load_enabled,
        "attila_running": is_attila_running(),
        "pack_count_in_data": pack_count,
        "loose_campaign_entry_points": campaign_entry_points,
        "existing_mods_by_campaign": existing_mods,
        "user_scripts": user_scripts,
    }


def _check_safe_destination(dest: Path, expected_suffix: str, marker: str = OWNERSHIP_MARKER) -> None:
    if dest.suffix.lower() != expected_suffix:
        raise ValueError(f"Unsafe destination suffix for {dest}")
    if dest.name == "scripting.lua" and dest.parent.name not in ("state_writer", "state_reader"):
        raise ValueError(f"Refusing to write non-bridge scripting.lua: {dest}")
    if dest.exists():
        content = dest.read_text(encoding="utf-8", errors="ignore")
        if marker not in content:
            raise RuntimeError(
                f"Refusing to overwrite existing foreign file without marker: {dest}"
            )


def plan_install(
    game_root: Path,
    campaigns: list[str] | None = None,
    lua_src: Path = LUA_SOURCE,
    dll_src: Path = DLL_SOURCE,
    check_running: bool = True,
    *,
    discover_logs: bool = False,
    create_missing: bool = False,
    with_state_reader: bool = False,
    reader_lua_src: Path = READER_LUA_SOURCE,
) -> dict[str, object]:
    """Build and validate an additive installation plan without mutating files."""
    if not game_root.is_dir():
        raise FileNotFoundError(f"Game root does not exist: {game_root}")
    if not lua_src.is_file():
        raise FileNotFoundError(f"Missing Lua source: {lua_src}")
    if OWNERSHIP_MARKER not in lua_src.read_text(encoding="utf-8"):
        raise ValueError(f"Ownership marker missing from {lua_src}")
    if with_state_reader:
        if not reader_lua_src.is_file():
            raise FileNotFoundError(f"Missing state_reader Lua source: {reader_lua_src}")
        if READER_OWNERSHIP_MARKER not in reader_lua_src.read_text(encoding="utf-8"):
            raise ValueError(f"Ownership marker missing from {reader_lua_src}")
    if not dll_src.is_file():
        raise FileNotFoundError(
            f"Missing compiled native DLL: {dll_src} (run state_writer/native/build.py)"
        )

    pe_info = parse_pe_exports(dll_src)
    if not pe_info["is_x86"] or "luaopen_state_writer" not in pe_info["exports"]:
        raise RuntimeError(f"Invalid native DLL {dll_src}: {pe_info}")

    env = inspect_environment(game_root)
    if not check_running:
        env["attila_running"] = False

    camp_list = discover_campaigns(
        game_root,
        campaigns,
        discover_logs=discover_logs,
        create_missing=create_missing,
    )
    if not camp_list:
        raise RuntimeError(f"No campaign folders found under {game_root / 'data' / 'campaigns'}")

    copies: list[dict[str, str]] = []
    for camp in camp_list:
        dst_lua = game_root / "data" / "campaigns" / camp / "mods" / "state_writer" / "scripting.lua"
        _check_safe_destination(dst_lua, ".lua", OWNERSHIP_MARKER)
        copies.append({"kind": "lua_mod", "campaign": camp, "src": str(lua_src), "dst": str(dst_lua)})
        if with_state_reader:
            dst_reader = game_root / "data" / "campaigns" / camp / "mods" / "state_reader" / "scripting.lua"
            _check_safe_destination(dst_reader, ".lua", READER_OWNERSHIP_MARKER)
            copies.append({"kind": "reader_lua_mod", "campaign": camp, "src": str(reader_lua_src), "dst": str(dst_reader)})

    dst_dll = game_root / "state_writer.dll"
    copies.append({"kind": "native_dll", "src": str(dll_src), "dst": str(dst_dll)})

    warnings: list[str] = []
    if not env["engine_sha256_ok"]:
        warnings.append(
            f"empire.retail.dll SHA-256 mismatch or missing (got {env['engine_sha256']})"
        )
    if not env["twase_present"]:
        warnings.append("TWASE (TWASE/TWASE.dll + winmm.dll) not detected in game root")
    if env["twase_auto_load_mods"] is False:
        warnings.append("TWASE/config.ini has auto_load_mods=false")
    if env["attila_running"]:
        warnings.append("Attila.exe is currently running; DLL replacement may fail if locked")

    return {
        "mode": "dry_run",
        "environment": env,
        "dll_pe": pe_info,
        "planned_copies": copies,
        "warnings": warnings,
    }


_LUA_BASE_VAR = {
    "lua_mod": ("DEFAULT_BASE_DIR", "state_writer"),
    "reader_lua_mod": ("DEFAULT_DIR", "state_reader"),
}


def render_lua_source(src: Path, kind: str, repo_root: Path = REPO_ROOT) -> str:
    """Render an additive Lua mod script with this workspace's actual IPC path."""
    text = src.read_text(encoding="utf-8")
    spec = _LUA_BASE_VAR.get(kind)
    if spec is None:
        return text
    var_name, folder_name = spec
    target_dir = (repo_root / folder_name).resolve().as_posix()
    pattern = re.compile(rf'^local {re.escape(var_name)} = "[^"]*"', re.MULTILINE)
    rendered, count = pattern.subn(
        lambda _m: f"local {var_name} = {json.dumps(target_dir, ensure_ascii=False)}",
        text,
        count=1,
    )
    if count != 1:
        raise ValueError(f"Expected `local {var_name} = \"...\"` in {src}")
    return rendered


def apply_install(
    plan: dict[str, object],
    require_engine_sha: bool = True,
    lua_only: bool = False,
    repo_root: Path = REPO_ROOT,
) -> dict[str, object]:
    env = plan["environment"]
    dll_pe = plan["dll_pe"]
    assert isinstance(env, dict) and isinstance(dll_pe, dict)
    if not lua_only and require_engine_sha and not env.get("engine_sha256_ok"):
        raise RuntimeError(
            "Refusing to install native DLL: empire.retail.dll SHA-256 check failed"
        )

    installed: list[str] = []
    skipped_unchanged: list[str] = []
    for item in plan["planned_copies"]:  # type: ignore[index]
        kind = item["kind"]
        if lua_only and kind not in ("lua_mod", "reader_lua_mod"):
            continue
        src = Path(item["src"])
        dst = Path(item["dst"])
        if kind in ("lua_mod", "reader_lua_mod"):
            marker = OWNERSHIP_MARKER if kind == "lua_mod" else READER_OWNERSHIP_MARKER
            _check_safe_destination(dst, ".lua", marker)
            rendered = render_lua_source(src, kind, repo_root=repo_root).encode("utf-8")
            if dst.is_file() and dst.read_bytes() == rendered:
                skipped_unchanged.append(str(dst))
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(rendered)
            installed.append(str(dst))
            continue
        elif kind == "native_dll":
            if dst.is_file() and file_sha256(dst) == dll_pe.get("sha256"):
                skipped_unchanged.append(str(dst))
                continue
            if env.get("attila_running"):
                raise RuntimeError(
                    "Attila.exe is running; close Attila before installing/updating state_writer.dll"
                )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        installed.append(str(dst))

    return {
        **plan,
        "mode": "installed",
        "installed_files": installed,
        "skipped_unchanged": skipped_unchanged,
    }


def uninstall(
    game_root: Path,
    campaigns: list[str] | None = None,
    dry_run: bool = True,
    check_running: bool = True,
) -> dict[str, object]:
    camp_list = discover_campaigns(game_root, campaigns)
    targets: list[Path] = []
    for camp in camp_list:
        lua_path = game_root / "data" / "campaigns" / camp / "mods" / "state_writer" / "scripting.lua"
        if lua_path.is_file():
            content = lua_path.read_text(encoding="utf-8", errors="ignore")
            if OWNERSHIP_MARKER not in content:
                raise RuntimeError(f"Refusing to remove foreign file: {lua_path}")
            targets.append(lua_path)
    dll_path = game_root / "state_writer.dll"
    if dll_path.is_file():
        targets.append(dll_path)

    removed: list[str] = []
    if not dry_run:
        if check_running and is_attila_running() and dll_path in targets:
            raise RuntimeError("Attila.exe is running; close Attila before removing state_writer.dll")
        for t in targets:
            t.unlink()
            removed.append(str(t))
            if t.name == "scripting.lua" and t.parent.name == "state_writer":
                try:
                    t.parent.rmdir()
                except OSError:
                    pass

    return {
        "mode": "dry_run_uninstall" if dry_run else "uninstalled",
        "targets": [str(t) for t in targets],
        "removed": removed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-root", type=Path, default=DEFAULT_GAME_ROOT)
    parser.add_argument("--campaigns", nargs="*", help="Limit install to specific campaign folder(s)")
    parser.add_argument("--install", action="store_true", help="Perform additive install (default is dry-run)")
    parser.add_argument("--uninstall", action="store_true", help="Remove state_writer files (respects --install/--dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Preview plan without modifying files")
    parser.add_argument("--lua-only", action="store_true", help="Install/update scripting.lua only (leaves state_writer.dll untouched)")
    parser.add_argument("--discover-logs", action="store_true", help="Also discover mod campaign folders (e.g. main_attila_map) from TWASE logs")
    parser.add_argument("--create-campaigns", action="store_true", help="Allow creating mods/ folders for mod-pack campaigns passed via --campaigns")
    parser.add_argument("--with-state-reader", action="store_true", help="Also sync additive state_reader/scripting.lua alongside state_writer")
    parser.add_argument("--allow-sha-mismatch", action="store_true", help="Allow install even if empire.retail.dll SHA differs")
    args = parser.parse_args()

    if args.uninstall:
        out = uninstall(args.game_root, args.campaigns, dry_run=(not args.install or args.dry_run))
        print(json.dumps(out, indent=2))
        return 0

    plan = plan_install(
        args.game_root,
        args.campaigns,
        discover_logs=args.discover_logs,
        create_missing=args.create_campaigns,
        with_state_reader=args.with_state_reader,
    )
    if args.install and not args.dry_run:
        out = apply_install(
            plan,
            require_engine_sha=not args.allow_sha_mismatch,
            lua_only=args.lua_only,
        )
    else:
        out = plan
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
