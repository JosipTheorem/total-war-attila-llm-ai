"""Additive TWASE installer for state_writer (universal across Total War: ATTILA campaigns)."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

_HERE_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_HERE_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_HERE_REPO_ROOT))
import app_paths  # noqa: E402

app_paths.ensure_runtime_sys_paths()
BUNDLE_ROOT = app_paths.bundle_root()
REPO_ROOT = BUNDLE_ROOT
STATE_WRITER_ROOT = BUNDLE_ROOT / "state_writer"

from build import parse_pe_exports  # noqa: E402
from game_controler.start_game_continue.launch_continue import DEFAULT_GAME_ROOT  # noqa: E402
EXPECTED_ENGINE_SHA256 = (
    "8a40cbcff108e1cba14cc7eb6c7f4dfb054c7745b236d1bfc0fde5c85e2a353d"
)
OWNERSHIP_MARKER = "Total War: ATTILA universal state_writer TWASE mod"
READER_OWNERSHIP_MARKER = "Universal, read-only Total War: ATTILA full campaign state dumper"
TWASE_OWNED_MARKER_NAME = "installed_by_attila_llm_ai.txt"

LUA_SOURCE = STATE_WRITER_ROOT / "scripting.lua"
READER_LUA_SOURCE = BUNDLE_ROOT / "state_reader" / "scripting.lua"
DLL_SOURCE = STATE_WRITER_ROOT / "native" / "build" / "state_writer.dll"
_TWASE_CAMPAIGN_RE = re.compile(r"\(folder field:\s*campaigns/([A-Za-z0-9_.-]+)\)")
_VALID_CAMPAIGN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SCRIPT_WORK_DIR_RE = re.compile(
    r'^\s*add_working_directory\s+(?:"([^"]+)"|([^\s;#]+))\s*;?\s*(?:(?:#|--|//).*)?$',
    re.IGNORECASE,
)
_SCRIPT_MOD_RE = re.compile(
    r'^\s*mod\s+(?:"([^"]+)"|([^\s;#]+))\s*;?\s*(?:(?:#|--|//).*)?$',
    re.IGNORECASE,
)
_VANILLA_CAMPAIGNS = frozenset({"main_attila", "bel_attila", "cha_attila", "pro_attila"})
_PACK_CAMPAIGN_CACHE: dict[tuple[str, int, int], tuple[str, ...]] = {}
_MAX_PACK_INDEX_BYTES = 64 * 1024 * 1024
_MAX_PACK_FILES = 500_000
_UNSET: Any = object()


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


def _read_text_auto_encoding(path: Path) -> str:
    """Read Attila script files that may be UTF-8, UTF-8-SIG, or UTF-16LE/BE."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if len(raw) >= 4 and len(raw) % 2 == 0 and raw[1:64:2].count(0) > len(raw[1:64:2]) // 2:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _is_movie_pack(pack_path: Path) -> bool:
    """Return True if pack_path is a Total War Movie-type .pack (auto-loaded from data/)."""
    try:
        with pack_path.open("rb") as fh:
            hdr = fh.read(8)
        if len(hdr) < 8 or hdr[:4] not in (b"PFH4", b"PFH5"):
            return False
        flags = struct.unpack("<I", hdr[4:8])[0]
        return (flags & 0x7) == 4
    except (OSError, struct.error):
        return False


def _scan_pack_for_campaigns(pack_path: Path) -> tuple[str, ...]:
    """Read only the PFH4/PFH5 header+index of a .pack to find campaign folder names."""
    try:
        st = pack_path.stat()
    except OSError:
        return ()
    cache_key = (str(pack_path), st.st_mtime_ns, st.st_size)
    cached = _PACK_CAMPAIGN_CACHE.get(cache_key)
    if cached is not None:
        return cached
    found: set[str] = set()
    try:
        with pack_path.open("rb") as fh:
            magic = fh.read(4)
            if magic not in (b"PFH4", b"PFH5"):
                return ()
            hdr = fh.read(24)
            if len(hdr) < 24:
                return ()
            flags, _dep_cnt, dep_size, file_cnt, idx_size, _ts = struct.unpack("<6I", hdr)
            if (
                bool(flags & 0x80)  # encrypted index
                or dep_size > _MAX_PACK_INDEX_BYTES
                or idx_size == 0
                or idx_size > _MAX_PACK_INDEX_BYTES
                or file_cnt > _MAX_PACK_FILES
            ):
                return ()
            # Extended header (0x100) adds 20 bytes between the 28-byte header and dependency table.
            ext_hdr = 20 if (flags & 0x100) else 0
            fh.seek(28 + ext_hdr + dep_size)
            idx = fh.read(idx_size)
            if len(idx) < idx_size:
                return ()
            pos = 0
            # Real PFH4/PFH5 bitmask: 0x40 = HAS_INDEX_WITH_TIMESTAMPS (4 bytes),
            # PFH5 also adds a 1-byte is_compressed flag immediately before each NUL-terminated path.
            has_ts = bool(flags & 0x40)
            entry_prefix = 4 + (4 if has_ts else 0) + (1 if magic == b"PFH5" else 0)
            for _ in range(file_cnt):
                if pos + entry_prefix > idx_size:
                    break
                pos += entry_prefix
                nul = idx.find(b"\x00", pos)
                if nul == -1:
                    break
                entry = idx[pos:nul].decode("utf-8", errors="replace").replace("\\", "/")
                pos = nul + 1
                low = entry.lower()
                if not low.startswith("campaigns/"):
                    continue
                parts = low.split("/")
                if len(parts) < 3:
                    continue
                camp = parts[1]
                if not _VALID_CAMPAIGN_RE.fullmatch(camp):
                    continue
                is_campaign_file = (
                    (len(parts) == 3 and parts[2] in ("scripting.lua", "startpos.esf"))
                    or (len(parts) >= 4 and parts[2] == "mods" and parts[-1].endswith(".lua"))
                )
                if is_campaign_file:
                    found.add(camp)
    except (OSError, struct.error):
        return ()
    result = tuple(sorted(found))
    if len(_PACK_CAMPAIGN_CACHE) >= 256:
        _PACK_CAMPAIGN_CACHE.clear()
    _PACK_CAMPAIGN_CACHE[cache_key] = result
    return result


def _default_user_script_path() -> Path | None:
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return None
    cand = Path(appdata) / "The Creative Assembly" / "Attila" / "scripts" / "user.script.txt"
    return cand if cand.is_file() else None


def _parse_script_mod_packs(script_path: Path, game_root: Path) -> list[Path]:
    """Resolve active .pack paths listed in used_mods.txt or user.script.txt."""
    if not script_path.is_file():
        return []
    try:
        text = _read_text_auto_encoding(script_path)
    except OSError:
        return []
    working_dirs: list[Path] = []
    mod_names: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "--", "//")):
            continue
        m_dir = _SCRIPT_WORK_DIR_RE.match(line)
        if m_dir:
            raw_dir = Path((m_dir.group(1) or m_dir.group(2) or "").strip())
            resolved_dir = raw_dir if raw_dir.is_absolute() else (game_root / raw_dir)
            working_dirs.append(resolved_dir)
            continue
        m_mod = _SCRIPT_MOD_RE.match(line)
        if m_mod:
            mod_names.append((m_mod.group(1) or m_mod.group(2) or "").strip())
    search_dirs = [game_root / "data", *working_dirs]
    packs: list[Path] = []
    seen: set[str] = set()
    for mod_name in mod_names:
        candidates = [folder / mod_name for folder in search_dirs]
        if mod_name.lower().startswith(("data/", "data\\")):
            candidates.append(game_root / mod_name)
        for cand in candidates:
            if cand.is_file():
                key = str(cand.resolve()).casefold()
                if key not in seen:
                    seen.add(key)
                    packs.append(cand)
                break
    return packs


def discover_pack_campaigns(
    game_root: Path,
    *,
    active_only: bool = False,
    user_script_path: Path | None = _UNSET,
) -> list[str]:
    """Discover campaign folder names from active mod packs (and optionally all data/*.pack files)."""
    packs: list[Path] = []
    seen: set[str] = set()

    def _add_pack(p: Path) -> None:
        try:
            key = str(p.resolve()).casefold()
        except OSError:
            key = str(p).casefold()
        if key not in seen and p.is_file():
            seen.add(key)
            packs.append(p)

    for p in _parse_script_mod_packs(game_root / "used_mods.txt", game_root):
        _add_pack(p)

    # Attila always reads %APPDATA%\The Creative Assembly\Attila\scripts\user.script.txt
    # regardless of where Attila.exe is installed; pass user_script_path=None to skip in isolated tests.
    u_script = _default_user_script_path() if user_script_path is _UNSET else user_script_path
    if u_script is not None:
        for p in _parse_script_mod_packs(u_script, game_root):
            _add_pack(p)

    data_dir = game_root / "data"
    if data_dir.is_dir():
        try:
            for p in sorted(data_dir.glob("*.pack")):
                # Movie-type packs (flags & 7 == 4) in data/ are auto-loaded by Attila unconditionally.
                if not active_only or _is_movie_pack(p):
                    _add_pack(p)
        except OSError:
            pass

    campaigns: set[str] = set()
    for pack in packs:
        campaigns.update(_scan_pack_for_campaigns(pack))
    return sorted(campaigns)


def discover_active_mod_campaigns(
    game_root: Path,
    *,
    user_script_path: Path | None = _UNSET,
) -> list[str]:
    """Return campaign folder names defined by currently active mods (including Movie packs)."""
    return discover_pack_campaigns(game_root, active_only=True, user_script_path=user_script_path)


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
            if _VALID_CAMPAIGN_RE.fullmatch(camp):
                found.add(camp)
    return sorted(found)


def discover_campaigns(
    game_root: Path,
    requested: list[str] | None = None,
    *,
    discover_logs: bool = False,
    discover_packs: bool = False,
    create_missing: bool = False,
) -> list[str]:
    campaigns_dir = game_root / "data" / "campaigns"
    # Map casefolded name -> preferred casing (on-disk folders take precedence over pack/log names).
    by_fold: dict[str, str] = {}
    if campaigns_dir.is_dir():
        for p in sorted(campaigns_dir.iterdir()):
            if p.is_dir():
                by_fold[p.name.casefold()] = p.name
    if discover_logs:
        for camp in discover_twase_log_campaigns(game_root):
            by_fold.setdefault(camp.casefold(), camp)
    if discover_packs:
        for camp in discover_pack_campaigns(game_root, active_only=False):
            by_fold.setdefault(camp.casefold(), camp)
    found = sorted(by_fold.values())
    if not requested:
        return found
    for camp in requested:
        if any(sep in camp for sep in ("/", "\\")) or camp in (".", ".."):
            raise ValueError(f"Unsafe campaign folder name: {camp!r}")
    missing = [c for c in requested if c.casefold() not in by_fold]
    if missing and not create_missing:
        raise ValueError(f"Unknown campaign folder(s): {missing} (found: {found})")
    # Deduplicate requested preserving order & on-disk casing when present.
    out: list[str] = []
    seen_req: set[str] = set()
    for camp in requested:
        fold = camp.casefold()
        if fold not in seen_req:
            seen_req.add(fold)
            out.append(by_fold.get(fold, camp))
    return out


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
            clean = line.split("#", 1)[0].strip().lower().replace(" ", "")
            if clean.startswith("auto_load_mods="):
                auto_load_enabled = clean == "auto_load_mods=true"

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
    discover_packs: bool = False,
    create_missing: bool = False,
    with_state_reader: bool = False,
    reader_lua_src: Path = READER_LUA_SOURCE,
    optional_campaigns: set[str] | None = None,
    report_writer_conflict: bool = False,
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
        discover_packs=discover_packs,
        create_missing=create_missing,
    )
    if not camp_list:
        raise RuntimeError(f"No campaign folders found under {game_root / 'data' / 'campaigns'}")

    optional_fold = {c.casefold() for c in (optional_campaigns or ())}
    copies: list[dict[str, str]] = []
    skipped_foreign: list[str] = []
    for camp in camp_list:
        is_optional = camp.casefold() in optional_fold
        dst_lua = game_root / "data" / "campaigns" / camp / "mods" / "state_writer" / "scripting.lua"
        try:
            _check_safe_destination(dst_lua, ".lua", OWNERSHIP_MARKER)
            copies.append({"kind": "lua_mod", "campaign": camp, "src": str(lua_src), "dst": str(dst_lua)})
        except RuntimeError:
            if not is_optional:
                raise
            skipped_foreign.append(str(dst_lua))
        if with_state_reader:
            dst_reader = game_root / "data" / "campaigns" / camp / "mods" / "state_reader" / "scripting.lua"
            try:
                _check_safe_destination(dst_reader, ".lua", READER_OWNERSHIP_MARKER)
                copies.append({"kind": "reader_lua_mod", "campaign": camp, "src": str(reader_lua_src), "dst": str(dst_reader)})
            except RuntimeError:
                if not is_optional:
                    raise
                skipped_foreign.append(str(dst_reader))

    dst_dll = game_root / "state_writer.dll"
    conflict = None
    if dst_dll.exists() and not _known_writer(dst_dll):
        if report_writer_conflict and not dst_dll.is_symlink() and dst_dll.resolve() == game_root.resolve() / dst_dll.name:
            digest = file_sha256(dst_dll)
            try:
                existing = parse_pe_exports(dst_dll)
            except (ValueError, struct.error, IndexError):
                existing = None
            if existing and existing["is_x86"] and "luaopen_state_writer" in existing["exports"]:
                conflict = digest
        if not conflict:
            raise RuntimeError(
                f"Unrecognized DLL, refusing to overwrite: {dst_dll}. "
                "Check which mod owns this file before moving it. No files changed."
            )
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
        "writer_conflict": conflict,
        "planned_copies": copies,
        "skipped_foreign": skipped_foreign,
        "warnings": warnings,
    }


_LUA_BASE_VAR = {
    "lua_mod": ("DEFAULT_BASE_DIR", "state_writer"),
    "reader_lua_mod": ("DEFAULT_DIR", "state_reader"),
}


def twase_bundle_dir(root: Path | None = None) -> Path | None:
    """Return bundled TWASE directory if winmm.dll, TWASE.dll, and config.ini are present."""
    base = BUNDLE_ROOT if root is None else root
    candidate = base / "third_party" / "twase"
    if (
        (candidate / "winmm.dll").is_file()
        and (candidate / "TWASE" / "TWASE.dll").is_file()
        and (candidate / "TWASE" / "config.ini").is_file()
    ):
        return candidate
    return None


def _enable_twase_auto_load(cfg_path: Path) -> bool:
    """Set auto_load_mods = true inside TWASE config.ini while preserving valid TOML and other settings."""
    text = cfg_path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines(keepends=True)
    changed = False
    found = False
    scripting_header_idx: int | None = None
    new_lines: list[str] = []
    for line in lines:
        code_part = line.split("#", 1)[0]
        stripped = code_part.strip().lower().replace(" ", "")
        if stripped == "[scripting]" and scripting_header_idx is None:
            scripting_header_idx = len(new_lines)
        if stripped.startswith("auto_load_mods="):
            found = True
            if stripped != "auto_load_mods=true":
                ending = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
                new_lines.append(f"auto_load_mods = true{ending}")
                changed = True
                continue
        new_lines.append(line)
    if not found:
        if scripting_header_idx is not None:
            hdr_line = new_lines[scripting_header_idx]
            ending = "\r\n" if hdr_line.endswith("\r\n") else "\n"
            if not hdr_line.endswith(("\n", "\r")):
                new_lines[scripting_header_idx] = hdr_line + ending
            new_lines.insert(scripting_header_idx + 1, f"auto_load_mods = true{ending}")
        else:
            if new_lines and not new_lines[-1].endswith(("\n", "\r")):
                new_lines.append("\n")
            new_lines.append("[scripting]\nauto_load_mods = true\n")
        changed = True
    if changed:
        cfg_path.write_text("".join(new_lines), encoding="utf-8")
    return changed


TWASE_FILES = ("winmm.dll", "TWASE/TWASE.dll", "TWASE/config.ini", "TWASE/TWASE_LICENSE.txt")
TWASE_MARKER = "TWASE/" + TWASE_OWNED_MARKER_NAME


def _known_writer(path: Path) -> bool:
    # Also recognize our earlier builds, so an update can replace them.
    digest = file_sha256(path)
    return digest in {
        "d0aa7b8d889645e3c6c2fd5ffe535a699ccb3c06ce5c983984464ce207fe1747",
        "3f209c6ccd4b9dd7665f540a1fbc72862a1504ab412c759d635512255cc50bd5",
        "6c3a67622788bb2a120031c0fc06e277c6eca6c66b563c219e627c0992239525",  # public build until 26 Dec 2026
        "02cf18cd0ffbddfa9a60e5829319757af556b68832cdbb0e2c3bcc86e60aea59",  # test build of 27 Dec 2026
        "0e63bea9d69354f08338f45b67ca009a2726cc4a6efcf4befa0088eefb8919cd",  # public build until 28 Dec 2026
    } or (DLL_SOURCE.is_file() and digest == file_sha256(DLL_SOURCE))


@contextmanager
def install_transaction(root: Path, plan: dict):
    """Restore bridge files on a failed launcher install, including partial loader setup."""
    paths = [Path(item["dst"]) for item in plan["planned_copies"]]
    paths.extend(root / name for name in (*TWASE_FILES, TWASE_MARKER))
    original = {}
    missing_dirs = set()
    for path in paths:
        if path.resolve() != root.resolve() / path.relative_to(root) or path.is_symlink():
            raise RuntimeError(f"Refusing redirected install path: {path}")
        original[path] = path.read_bytes() if path.exists() else None
        for parent in path.parents:
            if parent.exists():
                break
            missing_dirs.add(parent)
    try:
        yield
    except BaseException as exc:
        failures = []
        for path, data in reversed(list(original.items())):
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != data:
                    path.write_bytes(data)
            except OSError as error:
                failures.append(f"{path}: {error}")
        for folder in sorted(missing_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass  # Only remove empty directories created during this install.
        if failures:
            raise RuntimeError(f"{exc}. Failed to restore " + ", ".join(failures)) from exc
        raise


def _twase_record(root: Path) -> dict:
    marker = root / TWASE_MARKER
    if marker.is_file():
        try:
            record = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(record, dict) and isinstance(record.get("files"), dict):
                return record
        except ValueError:
            pass  # Older directory markers do not prove ownership of individual files.
    return {"files": {}}


def install_twase(
    game_root: Path,
    bundle_dir: Path | None = None,
    *,
    check_running: bool = True,
) -> dict[str, object]:
    """Record only new files and preserve the original bytes of any changed config."""
    src_root = twase_bundle_dir() if bundle_dir is None else bundle_dir
    if check_running and is_attila_running():
        raise RuntimeError("Attila.exe is running; close Attila before installing TWASE.")
    record = _twase_record(game_root)
    files = record["files"]
    installed = []
    for name in TWASE_FILES:
        dst = game_root / name
        if not dst.exists():
            if src_root is None:
                if name.endswith("LICENSE.txt"):
                    continue
                raise FileNotFoundError("Bundled TWASE files are not present in this build.")
            src = src_root / name
            if name.endswith("LICENSE.txt"):
                src = src_root / "TWASE_LICENSE.txt"
                if not src.exists():
                    src = src_root / "LICENSE"
                if not src.exists():
                    continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            if name.endswith("config.ini"):
                record.pop("original_config", None)
                _enable_twase_auto_load(dst)
        elif name.endswith("config.ini"):
            before = dst.read_bytes()
            if not _enable_twase_auto_load(dst):
                continue
            if files.get(name) != hashlib.sha256(before).hexdigest():
                record["original_config"] = before.hex()
        else:
            continue
        files[name] = file_sha256(dst)
        installed.append(str(dst))
    if installed:
        marker = game_root / TWASE_MARKER
        marker.write_text(json.dumps(record, indent=2), encoding="utf-8")
        installed.append(str(marker))
    return {"installed_files": installed, "bundle_dir": str(src_root)}


def _extract_lua_dir_var(text: str, var_name: str) -> str | None:
    pattern = re.compile(rf'^local {re.escape(var_name)} = ("(?:[^"\\]|\\.)*")', re.MULTILINE)
    m = pattern.search(text)
    if not m:
        return None
    try:
        val = json.loads(m.group(1))
        return val if isinstance(val, str) else None
    except ValueError:
        return m.group(1).strip('"')


def _norm_ipc_path(path_str: str) -> str:
    p = Path(path_str)
    if p.is_absolute():
        try:
            p = p.resolve()
        except OSError:
            p = Path(os.path.normpath(str(p)))
    norm = p.as_posix().rstrip("/")
    return norm.casefold() if os.name == "nt" else norm


def _strip_lua_dir_var(content: str, var_name: str) -> str:
    pattern = re.compile(rf'^local {re.escape(var_name)} = "[^"]*"', re.MULTILINE)
    return pattern.sub(f'local {var_name} = "<IPC>"', content.replace("\r\n", "\n"), count=1)


def inspect_campaign_bridge(
    game_root: Path,
    campaigns: list[str],
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Verify state_reader & state_writer scripts exist, match this release, and point to this app's IPC dir."""
    data_base = app_paths.data_root() if repo_root is None else repo_root
    expected_reader = _norm_ipc_path(str((data_base / "state_reader").resolve()))
    expected_writer = _norm_ipc_path(str((data_base / "state_writer").resolve()))
    expected_bodies: dict[str, str | None] = {}
    for mod_name, src_path, var_name in (
        ("state_reader", READER_LUA_SOURCE, "DEFAULT_DIR"),
        ("state_writer", LUA_SOURCE, "DEFAULT_BASE_DIR"),
    ):
        try:
            expected_bodies[mod_name] = _strip_lua_dir_var(src_path.read_text(encoding="utf-8"), var_name)
        except OSError:
            expected_bodies[mod_name] = None

    issues: list[str] = []
    checked: list[str] = []
    seen: set[str] = set()
    for camp in campaigns:
        fold = camp.casefold()
        if not camp or fold in seen:
            continue
        seen.add(fold)
        checked.append(camp)
        camp_issues: list[str] = []
        for mod_name, marker, var_name, expected in (
            ("state_reader", READER_OWNERSHIP_MARKER, "DEFAULT_DIR", expected_reader),
            ("state_writer", OWNERSHIP_MARKER, "DEFAULT_BASE_DIR", expected_writer),
        ):
            script_path = game_root / "data" / "campaigns" / camp / "mods" / mod_name / "scripting.lua"
            if not script_path.is_file():
                camp_issues.append(f"{mod_name} missing")
                continue
            try:
                content = script_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                camp_issues.append(f"{mod_name} unreadable")
                continue
            if marker not in content:
                camp_issues.append(f"{mod_name} foreign/outdated")
                continue
            embedded = _extract_lua_dir_var(content, var_name)
            if embedded is None or _norm_ipc_path(embedded) != expected:
                camp_issues.append(f"{mod_name} path mismatch")
                continue
            exp_body = expected_bodies.get(mod_name)
            if exp_body is not None and _strip_lua_dir_var(content, var_name) != exp_body:
                camp_issues.append(f"{mod_name} outdated")
        if camp_issues:
            issues.append(f"{camp} ({', '.join(camp_issues)})")

    ok = bool(checked) and not issues
    if ok:
        detail = ", ".join(checked)
    elif not checked:
        detail = "No campaigns configured"
    else:
        detail = "Needs install/sync: " + "; ".join(issues)
    return {"ok": ok, "campaigns": checked, "issues": issues, "detail": detail}


def _ansi_safe_ipc_dir(target: Path) -> str:
    """Return an ASCII-safe POSIX path for 32-bit Lua 5.1 io.open on Windows.

    Lua 5.1 inside Attila.exe uses the legacy Windows ANSI codepage (not UTF-8), so raw
    UTF-8 non-ASCII characters (e.g. accented/Cyrillic/CJK usernames) fail every io.open().
    Tries Windows 8.3 GetShortPathNameW first, falling back to a non-admin NTFS junction
    under %PUBLIC%\\ATTILA_LLM_AI_IPC when 8.3 short names are disabled on the volume.
    """
    resolved = target.resolve()
    posix = resolved.as_posix()
    if os.name != "nt" or posix.isascii():
        return posix
    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError:
        return posix
    # 1. Try Windows 8.3 short path (zero extra directories, resolves back to exact long path).
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(resolved), buf, len(buf))
        if n and n < len(buf) and buf.value.isascii():
            return Path(buf.value).as_posix()
    except Exception:  # noqa: BLE001
        pass
    # 2. Fallback when 8.3 names are disabled: non-admin NTFS junction under %PUBLIC%.
    try:
        public_root = Path(os.environ.get("PUBLIC") or r"C:\Users\Public")
        if public_root.is_dir() and str(public_root).isascii():
            digest = hashlib.sha256(str(resolved).casefold().encode("utf-8")).hexdigest()[:12]
            junc_parent = public_root / "ATTILA_LLM_AI_IPC"
            junc_parent.mkdir(parents=True, exist_ok=True)
            junc = junc_parent / f"{target.name}_{digest}"
            if junc.exists():
                try:
                    if junc.resolve() == resolved:
                        return junc.as_posix()
                except OSError:
                    pass
            else:
                subprocess.run(
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc), str(resolved)],
                    capture_output=True,
                    timeout=5,
                    shell=False,
                    **_no_window_kwargs(),
                )
                if junc.exists() and junc.as_posix().isascii():
                    return junc.as_posix()
    except Exception:  # noqa: BLE001
        pass
    return posix


def render_lua_source(src: Path, kind: str, repo_root: Path | None = None) -> str:
    """Render an additive Lua mod script with this workspace's writable IPC path."""
    text = src.read_text(encoding="utf-8")
    spec = _LUA_BASE_VAR.get(kind)
    if spec is None:
        return text
    var_name, folder_name = spec
    data_base = app_paths.data_root() if repo_root is None else repo_root
    target_dir = _ansi_safe_ipc_dir(data_base / folder_name)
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
    repo_root: Path | None = None,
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
    data_base = app_paths.data_root() if repo_root is None else repo_root
    (data_base / "state_reader").mkdir(parents=True, exist_ok=True)
    (data_base / "state_writer" / "results").mkdir(parents=True, exist_ok=True)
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
            if dst.exists() and not _known_writer(dst):
                raise RuntimeError(f"Unrecognized DLL, refusing to overwrite: {dst}")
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
    *,
    discover_logs: bool = False,
) -> dict[str, object]:
    camp_list = discover_campaigns(game_root, campaigns, discover_logs=discover_logs)
    targets: list[Path] = []
    skipped_foreign: list[str] = []
    for camp in camp_list:
        writer_lua = game_root / "data" / "campaigns" / camp / "mods" / "state_writer" / "scripting.lua"
        if writer_lua.is_file():
            content = writer_lua.read_text(encoding="utf-8", errors="ignore")
            if OWNERSHIP_MARKER in content:
                targets.append(writer_lua)
            else:
                skipped_foreign.append(str(writer_lua))
        reader_lua = game_root / "data" / "campaigns" / camp / "mods" / "state_reader" / "scripting.lua"
        if reader_lua.is_file():
            content = reader_lua.read_text(encoding="utf-8", errors="ignore")
            # Only remove state_reader if it carries our ownership marker; preserve third-party readers.
            if READER_OWNERSHIP_MARKER in content:
                targets.append(reader_lua)
            else:
                skipped_foreign.append(str(reader_lua))
    dll_path = game_root / "state_writer.dll"
    if dll_path.is_file():
        if _known_writer(dll_path):
            targets.append(dll_path)
        else:
            skipped_foreign.append(str(dll_path))

    removed: list[str] = []
    if not dry_run:
        if check_running and is_attila_running() and dll_path in targets:
            raise RuntimeError("Attila.exe is running; close Attila before removing state_writer.dll")
        for t in targets:
            if t.is_symlink() or t.resolve() != game_root.resolve() / t.relative_to(game_root):
                skipped_foreign.append(str(t))
                continue
            t.unlink()
            removed.append(str(t))
            if t.name == "scripting.lua" and t.parent.name.casefold() in ("state_writer", "state_reader"):
                try:
                    t.parent.rmdir()
                    mods_dir = t.parent.parent
                    if mods_dir.name.casefold() == "mods":
                        mods_dir.rmdir()
                        camp_dir = mods_dir.parent
                        if (
                            camp_dir.parent.name.casefold() == "campaigns"
                            and camp_dir.name.casefold() not in _VANILLA_CAMPAIGNS
                            and not camp_dir.is_symlink()
                        ):
                            camp_dir.rmdir()
                except OSError:
                    pass

    return {
        "mode": "dry_run_uninstall" if dry_run else "uninstalled",
        "targets": [str(t) for t in targets],
        "removed": removed,
        "skipped_foreign": skipped_foreign,
    }


def twase_installed_by_app(game_root: Path) -> bool:
    """Return True when <game>/TWASE carries the marker written by install_twase()."""
    return (game_root / "TWASE" / TWASE_OWNED_MARKER_NAME).is_file()


def uninstall_twase(
    game_root: Path,
    dry_run: bool = True,
    check_running: bool = True,
    *,
    only_if_owned: bool = False,
) -> dict[str, object]:
    """Even explicit CLI removal is limited to unchanged files in the ownership record."""
    record = _twase_record(game_root)
    targets = []
    removed = []
    marker = game_root / TWASE_MARKER
    if marker.resolve() != game_root.resolve() / TWASE_MARKER:
        raise RuntimeError("Refusing redirected TWASE folder")
    for name in TWASE_FILES:
        path = game_root / name
        digest = record["files"].get(name)
        if digest and path.is_file() and not path.is_symlink() and file_sha256(path) == digest:
            targets.append(path)
    if not dry_run and record["files"]:
        if check_running and is_attila_running():
            raise RuntimeError("Attila.exe is running; close Attila before removing TWASE.")
        for path in targets:
            if path.name == "config.ini" and "original_config" in record:
                path.write_bytes(bytes.fromhex(record["original_config"]))
            else:
                path.unlink()
                removed.append(str(path))
        marker.unlink()
        try:
            marker.parent.rmdir()
        except OSError:
            pass

    return {
        "mode": "dry_run_uninstall_twase" if dry_run else "uninstalled_twase",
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
    parser.add_argument("--with-twase", action="store_true", help="With --uninstall, also remove TWASE (winmm.dll and TWASE/)")
    args = parser.parse_args()

    if args.uninstall:
        dry = not args.install or args.dry_run
        out = uninstall(
            args.game_root,
            args.campaigns,
            dry_run=dry,
            discover_logs=args.discover_logs,
        )
        if args.with_twase:
            out["twase"] = uninstall_twase(args.game_root, dry_run=dry)
        print(json.dumps(out, indent=2))
        return 0

    plan = plan_install(
        args.game_root,
        args.campaigns,
        discover_logs=args.discover_logs,
        discover_packs=args.campaigns is None,
        create_missing=args.create_campaigns or args.campaigns is None,
        with_state_reader=args.with_state_reader,
    )
    if args.install and not args.dry_run:
        with install_transaction(args.game_root, plan):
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
