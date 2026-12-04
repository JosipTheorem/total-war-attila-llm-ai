"""Build x86 state_writer.dll using VS Build Tools and validate its PE exports."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "build"
SOURCE_PATH = ROOT / "state_writer.cpp"
DEF_PATH = ROOT / "state_writer.def"
DEFAULT_OUT = BUILD_DIR / "state_writer.dll"
META_PATH = BUILD_DIR / "build_meta.json"

IMAGE_FILE_MACHINE_I386 = 0x014C


def find_vs_vcvars() -> Path:
    vswhere = Path(
        r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe"
    )
    if not vswhere.exists():
        raise FileNotFoundError(f"vswhere.exe not found at {vswhere}")
    install_dir = subprocess.check_output(
        [
            str(vswhere),
            "-latest",
            "-products",
            "*",
            "-property",
            "installationPath",
        ],
        text=True,
    ).strip()
    if not install_dir:
        raise RuntimeError("No Visual Studio installation found by vswhere.exe")
    vcvars = Path(install_dir) / "VC" / "Auxiliary" / "Build" / "vcvarsall.bat"
    if not vcvars.exists():
        raise FileNotFoundError(f"vcvarsall.bat not found at {vcvars}")
    return vcvars


def parse_pe_exports(dll_path: Path) -> dict[str, object]:
    """Read basic PE32 header and exported symbol names cleanly with stdlib struct."""
    data = dll_path.read_bytes()
    if len(data) < 0x100 or data[:2] != b"MZ":
        raise ValueError(f"Invalid DOS header in {dll_path}")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
        raise ValueError(f"Invalid PE signature in {dll_path}")

    machine, num_sections, _, _, _, opt_size, characteristics = struct.unpack_from(
        "<HHIIIHH", data, e_lfanew + 4
    )
    opt_off = e_lfanew + 24
    opt_magic = struct.unpack_from("<H", data, opt_off)[0]
    if opt_magic != 0x010B:
        raise ValueError(f"Expected PE32 optional header (0x10B), got 0x{opt_magic:X}")

    export_rva, export_size = struct.unpack_from("<II", data, opt_off + 96)
    sec_off = opt_off + opt_size
    sections: list[tuple[int, int, int, int]] = []
    for i in range(num_sections):
        vsize, va, rsize, pa = struct.unpack_from("<IIII", data, sec_off + i * 40 + 8)
        sections.append((vsize, va, rsize, pa))

    def rva_to_off(rva: int) -> int:
        for vsize, va, rsize, pa in sections:
            span = max(vsize, rsize)
            if va <= rva < va + span:
                return rva - va + pa
        raise ValueError(f"RVA 0x{rva:X} outside sections")

    exports: list[str] = []
    if export_rva and export_size:
        exp_off = rva_to_off(export_rva)
        _, _, _, _, _, _, num_names, _, names_rva, _ = struct.unpack_from(
            "<10I", data, exp_off
        )
        names_off = rva_to_off(names_rva)
        for i in range(num_names):
            name_rva = struct.unpack_from("<I", data, names_off + i * 4)[0]
            s_off = rva_to_off(name_rva)
            end = data.index(b"\x00", s_off)
            exports.append(data[s_off:end].decode("ascii", errors="replace"))

    return {
        "machine": machine,
        "machine_hex": f"0x{machine:04X}",
        "is_x86": machine == IMAGE_FILE_MACHINE_I386,
        "is_dll": bool(characteristics & 0x2000),
        "exports": exports,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def build_dll(out_path: Path = DEFAULT_OUT) -> dict[str, object]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    vcvars = find_vs_vcvars()
    obj_path = out_path.with_suffix(".obj")
    bat_path = BUILD_DIR / "_build_x86.bat"
    bat_path.write_text(
        "@echo off\r\n"
        f'call "{vcvars}" x86 >nul || exit /b 1\r\n'
        f'cl /nologo /LD /O2 /W4 /MT /EHsc /Fo"{obj_path}" '
        f'"{SOURCE_PATH}" bcrypt.lib /Fe:"{out_path}" /link /DEF:"{DEF_PATH}"\r\n',
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["cmd.exe", "/c", str(bat_path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"cl.exe failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )
    if not out_path.exists():
        raise FileNotFoundError(f"Expected output DLL not created: {out_path}")

    pe_info = parse_pe_exports(out_path)
    if not pe_info["is_x86"]:
        raise RuntimeError(f"Built DLL is not x86 (machine={pe_info['machine_hex']})")
    if "luaopen_state_writer" not in pe_info["exports"]:
        raise RuntimeError(f"Missing luaopen_state_writer export: {pe_info['exports']}")

    meta = {
        "dll_path": str(out_path),
        "source_path": str(SOURCE_PATH),
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        **pe_info,
    }
    META_PATH.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Output DLL path (defaults to state_writer/native/build/state_writer.dll)",
    )
    args = parser.parse_args()
    meta = build_dll(args.out.resolve())
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
