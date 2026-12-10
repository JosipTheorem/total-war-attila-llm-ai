"""Standalone uninstaller dialog for ATTILA LLM AI.

Removes everything the app put on disk:
- bridge files inside every known Attila install (state_writer.dll + loose
  data/campaigns/<camp>/mods/state_writer|state_reader/scripting.lua),
- TWASE (winmm.dll + TWASE/) only when this app installed it (marker file),
- the writable app data folder (%LOCALAPPDATA%\\ATTILA LLM AI),
- the application folder itself (frozen .exe build, after the window closes).

The only choice offered is whether to keep personal data (faction profiles,
custom prompts and AI campaign memory) inside the app data folder.
"""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

import app_paths
from game_controler.start_game_continue.launch_continue import DEFAULT_GAME_ROOT, is_attila_running
from state_writer import install

# Paths (relative to the app data folder) preserved when the player keeps personal data.
PERSONAL_DATA_PATHS: tuple[str, ...] = (
    "launcher/profiles",
    "launcher/sessions",
    "prompts",
    "memory",
)
MAIN_EXE_NAME = f"{app_paths.APP_NAME}.exe"
UNINSTALL_EXE_NAME = "Uninstall.exe"


def _isolated_data_dir() -> Path | None:
    """Return isolated app data dir (%LOCALAPPDATA%\\ATTILA LLM AI) when distinct from bundle root."""
    data = app_paths.data_root().resolve()
    bundle = app_paths.bundle_root().resolve()
    if data == bundle:
        return None
    if not app_paths.is_frozen() and not os.environ.get("ATTILA_AI_DATA_DIR", "").strip():
        return None
    return data


def install_dir() -> Path | None:
    """Return the frozen app folder (holding ATTILA LLM AI.exe + Uninstall.exe), or None in source mode."""
    if not app_paths.is_frozen():
        return None
    folder = Path(sys.executable).resolve().parent
    return folder if is_app_install_dir(folder) else None


def is_app_install_dir(folder: Path) -> bool:
    """Only treat a folder as ours when it holds both executables and the PyInstaller _internal dir."""
    folder = Path(folder)
    if folder.parent == folder or folder == Path.home():
        return False
    return (
        (folder / MAIN_EXE_NAME).is_file()
        and (folder / UNINSTALL_EXE_NAME).is_file()
        and (folder / "_internal").is_dir()
    )


def launcher_running() -> bool:
    """Return True when another ATTILA LLM AI.exe process (not this one) is running."""
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {MAIN_EXE_NAME}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            **install._no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    own_pid = str(os.getpid())
    for row in csv.reader(io.StringIO(proc.stdout)):
        if len(row) >= 2 and row[0].lower() == MAIN_EXE_NAME.lower() and row[1] != own_pid:
            return True
    return False


def profile_game_roots(data_dir: Path | None) -> list[Path]:
    """Return Attila folders referenced by saved launcher profiles (so no install is missed)."""
    if data_dir is None:
        return []
    roots: list[Path] = []
    for profile_file in sorted((data_dir / "launcher" / "profiles").glob("*.json")):
        try:
            raw = json.loads(profile_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        value = raw.get("game_root") if isinstance(raw, dict) else None
        if isinstance(value, str) and value.strip():
            roots.append(Path(value).expanduser())
    return roots


# Top-level entries app_paths creates inside the app data folder.
DATA_ENTRIES: tuple[str, ...] = ("launcher", "prompts", "memory", "cache", "state_reader", "state_writer")


def _remove_data_dir(target: Path, keep_personal: bool, protect: Path | None = None) -> list[str]:
    """Delete the app data folder, optionally preserving personal data paths. Returns kept paths.

    `protect` is the running program folder: if the player extracted it inside (or as) the data
    folder, it is left for the post-exit cleanup instead of failing halfway on locked executables.
    """
    target = target.resolve()
    keep = {(target / rel).resolve() for rel in PERSONAL_DATA_PATHS} if keep_personal else set()
    skip: set[Path] = set()
    roots = [target]
    if protect is not None:
        prot = Path(protect).resolve()
        if prot == target:
            # Program and data share one folder: remove only the data entries, never the executables.
            roots = [target / name for name in DATA_ENTRIES if (target / name).exists()]
        elif prot.is_relative_to(target):
            skip.add(prot)
    if not keep and not skip and roots == [target]:
        shutil.rmtree(target)
        return []
    kept: list[str] = []
    guarded = keep | skip

    def prune(folder: Path) -> None:
        for child in list(folder.iterdir()):
            resolved = child.resolve()
            if resolved in guarded:
                if resolved in keep:
                    kept.append(str(child))
                continue
            if child.is_dir() and not child.is_symlink():
                if any(k.is_relative_to(resolved) for k in guarded):
                    prune(child)
                else:
                    shutil.rmtree(child)
            else:
                child.unlink()

    for root in roots:
        if root == target:
            prune(target)
        elif root.resolve() in keep:
            kept.append(str(root))
        elif root.is_dir() and any(k.is_relative_to(root.resolve()) for k in guarded):
            prune(root)
        elif root.is_dir():
            shutil.rmtree(root)
        else:
            root.unlink()
    return sorted(kept)


def perform_uninstall(
    game_root: Path,
    *,
    keep_personal: bool = False,
    data_dir: Path | None = None,
    check_running: bool = True,
    allow_missing_game: bool = False,
) -> dict[str, Any]:
    """Remove all ATTILA LLM AI files from Attila and app data (optionally keeping personal data)."""
    if check_running and is_attila_running():
        raise RuntimeError("Total War: ATTILA is running. Close Attila before uninstalling.")
    if check_running and launcher_running():
        raise RuntimeError("ATTILA LLM AI is still running. Close it before uninstalling.")

    target_data = _isolated_data_dir() if data_dir is None else data_dir

    game_roots: list[Path] = []
    for candidate in [Path(game_root), *profile_game_roots(target_data)]:
        resolved = candidate.expanduser().resolve()
        if resolved.is_dir() and resolved not in game_roots:
            game_roots.append(resolved)
    valid_game_roots = [
        root for root in game_roots if (root / "Attila.exe").is_file() or (root / "data").is_dir()
    ]
    if not valid_game_roots and not allow_missing_game:
        # Never delete app data / the program while the bridge may still sit in an unknown Attila folder,
        # unless the user explicitly confirmed Attila is already uninstalled.
        raise RuntimeError(
            f"Total War: ATTILA was not found at {game_root}. Choose your Attila folder (Browse…) and try again."
        )

    removed_bridge: list[str] = []
    removed_twase: list[str] = []
    twase_kept: list[str] = []
    for root in valid_game_roots:
        bridge_res = install.uninstall(root, dry_run=False, check_running=check_running, discover_logs=True)
        removed_bridge.extend(bridge_res.get("removed") or [])
        twase_res = install.uninstall_twase(root, dry_run=False, check_running=check_running, only_if_owned=True)
        removed_twase.extend(twase_res.get("removed") or [])
        if not twase_res.get("removed") and (root / "TWASE" / "TWASE.dll").is_file():
            twase_kept.append(str(root))

    removed_data: str | None = None
    kept_personal: list[str] = []
    if target_data is not None and target_data.is_dir():
        kept_personal = _remove_data_dir(target_data, keep_personal, protect=install_dir())
        removed_data = str(target_data)

    return {
        "game_roots": [str(r) for r in valid_game_roots],
        "attila_missing_skipped": not valid_game_roots,
        "removed_bridge": removed_bridge,
        "removed_twase": removed_twase,
        "twase_kept": twase_kept,
        "removed_appdata": removed_data,
        "kept_personal": kept_personal,
    }


APP_MANIFEST_FILES: tuple[str, ...] = (
    MAIN_EXE_NAME,
    UNINSTALL_EXE_NAME,
    "README.md",
    "THIRD_PARTY_NOTICES.txt",
)


def schedule_install_dir_removal(folder: Path, wait_pid: int | None = None) -> bool:
    """Delete ONLY our app's bundled files after exit, then remove the folder only if empty (no .bat file)."""
    folder = Path(folder).resolve()
    if os.name != "nt" or not is_app_install_dir(folder):
        return False
    pid = wait_pid if wait_pid is not None else os.getpid()
    quoted = str(folder).replace('"', "")
    # Never run `rmdir /s /q` on `folder` itself: if the player extracted into Desktop, Downloads,
    # Games, Attila, or alongside kept personal data, only our manifest entries are removed and the
    # containing directory is removed with plain `rmdir` only when completely empty.
    del_files = " & ".join(f'del /f /q "{quoted}\\{name}" 2>nul' for name in APP_MANIFEST_FILES)
    cleanup = (
        f'{del_files}'
        f' & rmdir /s /q "{quoted}\\_internal" 2>nul'
        f' & rmdir /s /q "{quoted}\\docs\\humans" 2>nul'
        f' & rmdir "{quoted}\\docs" 2>nul'
        f' & rmdir "{quoted}" 2>nul'
        f' & if not exist "{quoted}\\{UNINSTALL_EXE_NAME}" if not exist "{quoted}\\_internal" exit /b 0'
    )
    # Retry for ~30 s: wait until this process has released its executables, then remove manifest entries.
    script = (
        f'for /l %i in (1,1,30) do ('
        f'tasklist /FI "PID eq {pid}" /NH | %SystemRoot%\\System32\\find.exe "{pid}" >nul || ('
        f'{cleanup}'
        f') & ping -n 2 127.0.0.1 >nul)'
    )
    # CREATE_NO_WINDOW (not DETACHED_PROCESS): tasklist/find need a (hidden) console to work.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    subprocess.Popen(
        f'cmd.exe /d /q /c "{script}"',
        cwd=str(folder.parent),
        creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return True


class UninstallApp:
    """Dark-themed Tkinter window for removing ATTILA LLM AI completely."""

    def __init__(self, root: tk.Tk, *, headless: bool = False) -> None:
        self.root = root
        self.headless = headless
        self.done = False
        self.root.title("Uninstall ATTILA LLM AI")
        self.root.geometry("580x330")
        self.root.resizable(False, False)
        self.root.configure(background="#181e25")
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background="#181e25", foreground="#f3ede0", font=("Segoe UI", 10))
        style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"), foreground="#f3ede0")
        style.configure("Muted.TLabel", foreground="#b6c1ca", font=("Segoe UI", 9))
        style.configure("Card.TFrame", background="#222a33", borderwidth=1, relief="solid")
        style.configure("Card.TLabel", background="#222a33", foreground="#b6c1ca", font=("Segoe UI", 9))
        style.configure("TCheckbutton", background="#222a33", foreground="#f3ede0")
        style.map("TCheckbutton", background=[("active", "#222a33")])
        style.configure("Danger.TButton", background="#7a2c32", foreground="#ffffff", padding=(14, 7))
        style.map("Danger.TButton", background=[("active", "#95363e"), ("disabled", "#3a3f45")])

        self.game_var = tk.StringVar(value=str(DEFAULT_GAME_ROOT))
        self.keep_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="")

        outer = ttk.Frame(root, padding=18)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Uninstall ATTILA LLM AI", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Removes the mod bridge from Total War: ATTILA, all app data and this program. "
            "Your Attila saves are never touched.",
            style="Muted.TLabel",
            wraplength=540,
        ).pack(anchor="w", pady=(2, 12))

        path_row = ttk.Frame(outer)
        path_row.pack(fill="x", pady=(0, 12))
        ttk.Label(path_row, text="Attila folder:").pack(side="left", padx=(0, 8))
        self.path_entry = ttk.Entry(path_row, textvariable=self.game_var)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.browse_btn = ttk.Button(path_row, text="Browse…", command=self._browse)
        self.browse_btn.pack(side="right")

        card = ttk.Frame(outer, style="Card.TFrame", padding=12)
        card.pack(fill="x", pady=(0, 14))
        self.keep_chk = ttk.Checkbutton(
            card,
            text="Keep my faction profiles, custom prompts and AI campaign memory",
            variable=self.keep_var,
        )
        self.keep_chk.pack(anchor="w", pady=2)
        ttk.Label(
            card,
            text="Everything else is always removed. TWASE is removed only if ATTILA LLM AI installed it.",
            style="Card.TLabel",
            wraplength=520,
        ).pack(anchor="w", pady=(4, 0))
        if _isolated_data_dir() is None:
            self.keep_chk.state(["disabled"])

        ttk.Label(outer, textvariable=self.status_var, style="Muted.TLabel", wraplength=540).pack(
            anchor="w", pady=(0, 10)
        )

        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", side="bottom")
        self.close_btn = ttk.Button(btn_row, text="Close", command=self._close)
        self.close_btn.pack(side="right")
        self.uninstall_btn = ttk.Button(
            btn_row,
            text="Uninstall",
            style="Danger.TButton",
            command=self._run_uninstall,
        )
        self.uninstall_btn.pack(side="right", padx=(0, 8))

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.game_var.get() or None, parent=self.root)
        if chosen:
            self.game_var.set(chosen)

    def _set_controls(self, enabled: bool) -> None:
        state = ["!disabled"] if enabled else ["disabled"]
        for widget in (self.uninstall_btn, self.browse_btn, self.path_entry, self.keep_chk):
            widget.state(state)
        if enabled and _isolated_data_dir() is None:
            self.keep_chk.state(["disabled"])

    def _run_uninstall(self) -> None:
        if self.done:
            return
        if not self.headless:
            keep_note = (
                "Your faction profiles, custom prompts and AI memory will be kept."
                if self.keep_var.get()
                else "ALL data, including faction profiles, custom prompts and AI memory, will be deleted."
            )
            ok = messagebox.askyesno(
                "Confirm Uninstall",
                "Remove ATTILA LLM AI completely?\n\n"
                f"{keep_note}\n\n"
                "Make sure Total War: ATTILA and ATTILA LLM AI are closed first.",
                parent=self.root,
            )
            if not ok:
                return
        self._set_controls(False)
        self.root.update_idletasks()
        try:
            result = perform_uninstall(Path(self.game_var.get()), keep_personal=self.keep_var.get())
        except Exception as exc:  # noqa: BLE001
            if not self.headless and "was not found at" in str(exc):
                proceed = messagebox.askyesno(
                    "Total War: ATTILA not found",
                    f"{exc}\n\n"
                    "If you already uninstalled Total War: ATTILA, click Yes to still remove "
                    "ATTILA LLM AI's app data and program files.",
                    parent=self.root,
                )
                if proceed:
                    try:
                        result = perform_uninstall(
                            Path(self.game_var.get()),
                            keep_personal=self.keep_var.get(),
                            allow_missing_game=True,
                        )
                    except Exception as exc2:  # noqa: BLE001
                        self._set_controls(True)
                        self.status_var.set(str(exc2))
                        messagebox.showerror("Uninstall Failed", str(exc2), parent=self.root)
                        return
                else:
                    self._set_controls(True)
                    self.status_var.set(str(exc))
                    return
            else:
                self._set_controls(True)
                self.status_var.set(str(exc))
                if not self.headless:
                    messagebox.showerror("Uninstall Failed", str(exc), parent=self.root)
                return

        self.done = True
        self.uninstall_btn.configure(text="Uninstalled")
        self.close_btn.configure(text="Finish")
        parts = [f"{len(result['removed_bridge'])} bridge file(s)"]
        if result["removed_twase"]:
            parts.append("TWASE")
        if result["removed_appdata"]:
            parts.append("app data" + (" (personal data kept)" if result["kept_personal"] else ""))
        summary = "Removed " + ", ".join(parts) + "."
        if result["twase_kept"]:
            summary += " TWASE was left in place because it was not installed by ATTILA LLM AI (other mods may need it)."
        summary += (
            " The program folder will be deleted when you click Finish."
            if install_dir() is not None
            else ""
        )
        self.status_var.set(summary)
        if not self.headless:
            messagebox.showinfo("Uninstall Complete", summary, parent=self.root)

    def _close(self) -> None:
        folder = install_dir() if self.done else None
        self.root.destroy()
        if folder is not None:
            schedule_install_dir_removal(folder)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--silent" in args:
        perform_uninstall(
            DEFAULT_GAME_ROOT,
            keep_personal="--keep-personal" in args,
            allow_missing_game="--allow-missing-game" in args,
        )
        folder = install_dir()
        if folder is not None:
            schedule_install_dir_removal(folder)
        return 0
    root = tk.Tk()
    icon_path = app_paths.bundle_root() / "campaign_data" / "launcher" / "assets" / "app_icon.ico"
    if icon_path.is_file():
        try:
            root.iconbitmap(default=str(icon_path))
        except tk.TclError:
            pass
    UninstallApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
