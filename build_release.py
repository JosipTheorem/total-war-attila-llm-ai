"""Build standalone Windows release (`ATTILA LLM AI.exe`) and all-in-one `.zip`."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parent
APP_NAME = "ATTILA LLM AI"

HIDDEN_IMPORTS = (
    "campaign_data.launcher.app",
    "campaign_data.launcher.web_app",
    "campaign_data.launcher.simple_mode",
    "campaign_data.launcher.campaign_slots",
    "campaign_data.launcher.worker",
    "campaign_data.launcher.profiles",
    "campaign_data.launcher.overlay",
    "ai_agent",
    "ai_agent.doctor",
    "ai_agent.proc_utils",
    "ai_agent.model_catalog",
    "ai_agent.usage_limits",
    "ai_agent.agy_agent",
    "ai_agent.agy_agent.client",
    "ai_agent.codex_agent",
    "ai_agent.codex_agent.client",
    "ai_agent.claude_agent",
    "ai_agent.claude_agent.client",
    "ai_agent.ollama_agent",
    "ai_agent.ollama_agent.client",
    "ai_agent.player2_agent",
    "ai_agent.player2_agent.client",
    "ai_agent.faction_ai",
    "ai_agent.faction_ai.config",
    "ai_agent.faction_ai.briefing",
    "ai_agent.faction_ai.change_filter",
    "ai_agent.faction_ai.draft_timing",
    "ai_agent.faction_ai.early_turn",
    "ai_agent.faction_ai.front_checks",
    "ai_agent.faction_ai.plan_ahead",
    "ai_agent.faction_ai.prompt_format",
    "ai_agent.faction_ai.rolling_session",
    "ai_agent.faction_ai.settle",
    "ai_agent.faction_ai.unfinished_orders",
    "ai_agent.faction_ai.combat",
    "ai_agent.faction_ai.diplomatic_chat",
    "ai_agent.faction_ai.directed_movement",
    "ai_agent.faction_ai.executor",
    "ai_agent.faction_ai.faction_lore",
    "ai_agent.faction_ai.imperial",
    "ai_agent.faction_ai.memory",
    "ai_agent.faction_ai.movement",
    "ai_agent.faction_ai.planner",
    "ai_agent.faction_ai.run_turn",
    "ai_agent.faction_ai.telemetry",
    "ai_agent.faction_ai.terrain_map",
    "ai_agent.faction_ai.topology",
    "ai_agent.faction_ai.watch_turns",
    "game_controler.start_game_continue.launch_continue",
    "game_controler.end_turn.end_turn",
    "state_writer.install",
    "state_writer.write",
    "state_writer.native.build",
    "state_reader.read",
    "write",
    "install",
    "build",
    "launch_continue",
    "end_turn",
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "tkinter.simpledialog",
    "winsound",
    "winreg",
    "msvcrt",
    "ctypes.wintypes",
)


def _find_pyinstaller_python() -> Path:
    venv_py = REPO_ROOT / ".venv_build" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return venv_py
    return Path(sys.executable)


# Known inputs of the reviewed v1.0.0 bundle. Never collect files from a player's installation.
TWASE_HASHES = {
    "winmm.dll": "4da51f3120e7778caa7eeb921c6bf33f52712cbacdaf2a50df1f3363104544da",
    "TWASE/TWASE.dll": "dfd171fdfe0cb87ec2905bcdd18d967fc7a18a31088de0da4be3e563df861aa1",
    "TWASE/config.ini": "73d1ec03e5b0bfdc1c4c3b98b635a9e74f357013a1abe8c6bcd7f54423a9637b",
    "TWASE_LICENSE.txt": "ad0c6d5a4dbce70065297ed050f4d7cc00ccf57a91a0a598774616ab09f7566a",
}
RELEASE_PROMPTS = (
    "archetype_legend_of_total_war.txt",
    "archetype_trickster_schemer.txt",
    "archetype_iron_bastion.txt",
    "archetype_grand_diplomat.txt",
    "archetype_relentless_warlord.txt",
)


def _twase_data(root: Path) -> list[tuple[Path, str]]:
    pairs = []
    for name, digest in TWASE_HASHES.items():
        src = root / name
        if not src.is_file() or hashlib.sha256(src.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Missing or unexpected TWASE input: {src}. See BUILD_COMMANDS.txt.")
        pairs.append((src, (Path("third_party/twase") / name).parent.as_posix()))
    return pairs


def _parse_version_tuple(version: str) -> tuple[int, int, int, int]:
    parts: list[int] = []
    for token in str(version).split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
        if len(parts) == 4:
            break
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def _write_version_file(
    path: Path,
    *,
    version: str,
    file_description: str,
    internal_name: str,
    original_filename: str,
) -> Path:
    ver_tuple = _parse_version_tuple(version)
    ver_str = version
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple!r},
    prodvers={ver_tuple!r},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'Total War: ATTILA LLM AI'),
          StringStruct('FileDescription', {file_description!r}),
          StringStruct('FileVersion', {ver_str!r}),
          StringStruct('InternalName', {internal_name!r}),
          StringStruct('OriginalFilename', {original_filename!r}),
          StringStruct('ProductName', {APP_NAME!r}),
          StringStruct('ProductVersion', {ver_str!r}),
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    path.write_text(text, encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="0.1", help="Release version suffix for zip filename.")
    parser.add_argument("--twase-dir", type=Path, default=None, help="Directory holding winmm.dll and TWASE/.")
    parser.add_argument("--no-twase", action="store_true", help="Build without bundling TWASE binaries.")
    parser.add_argument("--tk-only", action="store_true", help="Build without requiring pywebview in the build Python.")
    args = parser.parse_args(argv)

    py = _find_pyinstaller_python()
    if not args.tk_only:
        subprocess.run([str(py), "-c", "import webview, pythonnet, clr_loader"], check=True)
    build_dir = REPO_ROOT / "build"
    dist_dir = REPO_ROOT / "dist"
    release_dir = REPO_ROOT / "release"
    app_out_dir = dist_dir / APP_NAME
    twase_src = args.twase_dir or REPO_ROOT / "third_party" / "twase"
    twase_data = [] if args.no_twase else _twase_data(twase_src.resolve())
    python_home = Path(subprocess.check_output(
        [str(py), "-c", "import sys; print(sys.base_prefix)"], text=True
    ).strip())
    print(f"[build] Python: {py}")
    print(f"[build] TWASE bundled: {bool(twase_data)}")

    pathex = [
        str(REPO_ROOT),
        str(REPO_ROOT / "state_writer"),
        str(REPO_ROOT / "state_writer" / "native"),
        str(REPO_ROOT / "game_controler" / "start_game_continue"),
        str(REPO_ROOT / "game_controler" / "end_turn"),
    ]
    icon_path = REPO_ROOT / "campaign_data" / "launcher" / "assets" / "app_icon.ico"
    assets_dir = REPO_ROOT / "campaign_data" / "launcher" / "assets"
    web_dir = REPO_ROOT / "campaign_data" / "launcher" / "web"
    icon_arg = str(icon_path) if icon_path.is_file() else None
    data_pairs = [
        (REPO_ROOT / "state_writer" / "scripting.lua", "state_writer"),
        (REPO_ROOT / "state_reader" / "scripting.lua", "state_reader"),
        (REPO_ROOT / "state_writer" / "native" / "build" / "state_writer.dll", "state_writer/native/build"),
        *((REPO_ROOT / "ai_agent/faction_ai/prompts" / name, "ai_agent/faction_ai/prompts") for name in RELEASE_PROMPTS),
        (REPO_ROOT / "docs" / "humans", "docs/humans"),

        (REPO_ROOT / "THIRD_PARTY_NOTICES.txt", "."),
    ]
    if assets_dir.is_dir():
        data_pairs.append((assets_dir, "campaign_data/launcher/assets"))
    if web_dir.is_dir():
        data_pairs.append((web_dir, "campaign_data/launcher/web"))
    data_pairs.extend(twase_data)

    datas_py = [(str(src), dst) for src, dst in data_pairs]
    uninst_hidden = [
        "app_paths",
        "campaign_data.launcher.uninstall_app",
        "game_controler.start_game_continue.launch_continue",
        "state_writer.install",
        "install",
        "write",
        "build",
        "tkinter",
        "tkinter.ttk",
        "tkinter.filedialog",
        "tkinter.messagebox",
        "winreg",
    ]

    build_dir.mkdir(parents=True, exist_ok=True)
    ver_main = _write_version_file(
        build_dir / "version_info_main.txt",
        version=args.version,
        file_description="ATTILA LLM AI Campaign Launcher",
        internal_name="attila_llm_ai",
        original_filename=f"{APP_NAME}.exe",
    )
    ver_uninst = _write_version_file(
        build_dir / "version_info_uninstall.txt",
        version=args.version,
        file_description="ATTILA LLM AI Uninstaller",
        internal_name="uninstall_entry",
        original_filename="Uninstall.exe",
    )
    spec_path = build_dir / "ATTILA_LLM_AI.spec"
    spec_text = f"""# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

pathex = {pathex!r}
extra_datas = []
extra_binaries = []
extra_hidden = []
if not {bool(args.tk_only)!r}:
    for _pkg in ("webview", "pythonnet", "clr_loader", "bottle", "proxy_tools"):
        _d, _b, _h = collect_all(_pkg)
        extra_datas += _d
        extra_binaries += _b
        extra_hidden += _h
    extra_hidden += ["clr", "webview.platforms.winforms", "webview.platforms.edgechromium"]

a_main = Analysis(
    [{str(REPO_ROOT / 'attila_llm_ai.py')!r}],
    pathex=pathex,
    binaries=extra_binaries,
    datas={datas_py!r} + extra_datas,
    hiddenimports={list(HIDDEN_IMPORTS)!r} + extra_hidden,
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

a_uninst = Analysis(
    [{str(REPO_ROOT / 'uninstall_entry.py')!r}],
    pathex=pathex,
    binaries=[],
    datas={[(src, dst) for src, dst in datas_py if dst.startswith("state_writer") or dst.endswith("/assets")]!r},
    hiddenimports={uninst_hidden!r},
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

# Keep the managed WebView assemblies inside the launcher. Downloaded loose
# assemblies can be refused by .NET Framework before the UI starts.
pyz_main = PYZ(a_main.pure)
exe_main = EXE(
    pyz_main,
    a_main.scripts,
    a_main.binaries,
    a_main.datas,
    [],
    exclude_binaries=False,
    name={APP_NAME!r},
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon={icon_arg!r},
    version={str(ver_main)!r},
)

pyz_uninst = PYZ(a_uninst.pure)
exe_uninst = EXE(
    pyz_uninst,
    a_uninst.scripts,
    [],
    exclude_binaries=True,
    name="Uninstall",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon={icon_arg!r},
    version={str(ver_uninst)!r},
)

coll = COLLECT(
    exe_main,
    exe_uninst,
    a_uninst.binaries,
    a_uninst.datas,
    strip=False,
    upx=False,
    name={APP_NAME!r},
)
"""
    spec_path.write_text(spec_text, encoding="utf-8")

    cmd = [
        str(py),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir / "pyinstaller_work"),
        str(spec_path),
    ]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)

    # Copy top-level readable docs next to ATTILA LLM AI.exe for players.
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    readme = readme.replace("\n", f" v{args.version}\n", 1)
    player = readme.split("## For Developers")[0] + "## License" + readme.split("## License", 1)[1]
    player = "\n".join(line for line in player.splitlines() if "docs/examples/" not in line)
    (app_out_dir / "README.md").write_text(player + "\n", encoding="utf-8")
    shutil.copy2(REPO_ROOT / "LICENSE", app_out_dir / "LICENSE")
    shutil.copy2(python_home / "LICENSE.txt", app_out_dir / "PYTHON_LICENSE.txt")
    shutil.copy2(REPO_ROOT / "THIRD_PARTY_NOTICES.txt", app_out_dir / "THIRD_PARTY_NOTICES.txt")
    docs_out = app_out_dir / "docs" / "humans"
    if (app_out_dir / "docs").exists():
        shutil.rmtree(app_out_dir / "docs")
    shutil.copytree(REPO_ROOT / "docs" / "humans", docs_out)

    release_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"ATTILA_LLM_AI_v{args.version}.zip"
    zip_path = release_dir / zip_name
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(app_out_dir.rglob("*")):
            if item.is_file():
                arcname = Path(APP_NAME) / item.relative_to(app_out_dir)
                zf.write(item, arcname.as_posix())

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"[build] EXE ready: {app_out_dir / (APP_NAME + '.exe')}")
    print(f"[build] Zip ready: {zip_path} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
