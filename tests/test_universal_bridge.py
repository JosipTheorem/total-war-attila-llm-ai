"""Rigorous tests for universal mod campaign discovery, IPC path verification, and worker install/preflight."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

import app_paths
from campaign_data.launcher import profiles
from campaign_data.launcher import worker
from state_writer import install as sw_install


def _build_pack(
    path: Path,
    entries: list[str],
    *,
    magic: bytes = b"PFH4",
    flags: int = 0,
    dep_bytes: bytes = b"",
    ts_value: int = 0x6489C700,  # includes a 0x00 byte to catch wrong timestamp parsing!
    pfh5_compressed: tuple[int, ...] = (),
) -> Path:
    """Create a real-spec PFH4/PFH5 .pack archive matching Total War: ATTILA binary layout."""
    has_ts = bool(flags & 0x40)
    has_ext_hdr = bool(flags & 0x100)
    idx = bytearray()
    payload = bytearray()
    for i, name in enumerate(entries):
        data = b"x"
        idx += struct.pack("<I", len(data))
        if has_ts:
            idx += struct.pack("<I", ts_value)
        if magic == b"PFH5":
            comp_byte = pfh5_compressed[i] if i < len(pfh5_compressed) else (i % 2)
            idx += bytes([comp_byte])
        idx += name.encode("utf-8") + b"\x00"
        payload += data
    hdr = magic + struct.pack("<6I", flags, 0, len(dep_bytes), len(entries), len(idx), 0)
    ext = (b"\x00" * 20) if has_ext_hdr else b""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hdr + ext + dep_bytes + bytes(idx) + bytes(payload))
    return path


class PackCampaignDiscoveryTests(unittest.TestCase):
    """Test PFH4/PFH5 pack scanning, encodings, workshop paths, Movie packs, and corrupt inputs."""

    def setUp(self) -> None:
        sw_install._PACK_CAMPAIGN_CACHE.clear()
        self._user_script_patch = mock.patch.object(sw_install, "_default_user_script_path", return_value=None)
        self._user_script_patch.start()

    def tearDown(self) -> None:
        self._user_script_patch.stop()

    def test_scans_real_pfh4_flags_0x40_0x11_0x100_and_pfh5_compression_byte(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # PFH4 with HAS_INDEX_WITH_TIMESTAMPS (0x40) containing a 0x00 byte in the timestamp
            p_ts = _build_pack(
                root / "with_ts.pack",
                [
                    r"campaigns\Main_Attila_Map\scripting.lua",
                    r"campaigns\common\banner.png",
                    r"campaigns\images\icon.dds",
                    r"campaigns\..\escape\scripting.lua",
                    r"campaigns\bad name\scripting.lua",
                ],
                magic=b"PFH4",
                flags=0x40,
            )
            self.assertEqual(sw_install._scan_pack_for_campaigns(p_ts), ("main_attila_map",))

            # PFH4 with flags=0x11 (0x10 set, NO timestamps — like real Attila music.pack)
            p_11 = _build_pack(
                root / "release_0x11.pack",
                [r"campaigns\no_ts_camp\startpos.esf"],
                magic=b"PFH4",
                flags=0x11,
            )
            self.assertEqual(sw_install._scan_pack_for_campaigns(p_11), ("no_ts_camp",))

            # PFH4 with HAS_EXTENDED_HEADER (0x100, +20 bytes before dep/index)
            p_ext = _build_pack(
                root / "ext_hdr.pack",
                [r"campaigns\ext_camp\scripting.lua"],
                magic=b"PFH4",
                flags=0x100 | 0x40,
                dep_bytes=b"dep.pack\x00",
            )
            self.assertEqual(sw_install._scan_pack_for_campaigns(p_ext), ("ext_camp",))

            # PFH5 with both uncompressed (0x00) and compressed (0x01) per-entry byte + timestamps
            p5 = _build_pack(
                root / "pfh5_mod.pack",
                [
                    "campaigns/age_of_rings/startpos.esf",
                    "campaigns/submod_world/mods/extra_helper.lua",
                    "campaigns/non_lua_mod/mods/readme.txt",
                ],
                magic=b"PFH5",
                flags=0x40,
                dep_bytes=b"dep.pack\x00",
                pfh5_compressed=(0, 1, 0),
            )
            self.assertEqual(
                sw_install._scan_pack_for_campaigns(p5),
                ("age_of_rings", "submod_world"),
            )

    def test_corrupt_encrypted_or_oversized_packs_fail_safely(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad1 = root / "garbage.pack"
            bad1.write_bytes(b"NOT_A_PACK_FILE_AT_ALL")
            self.assertEqual(sw_install._scan_pack_for_campaigns(bad1), ())

            enc = _build_pack(root / "enc.pack", ["campaigns/secret/scripting.lua"], flags=0x80)
            self.assertEqual(sw_install._scan_pack_for_campaigns(enc), ())

            huge = root / "huge.pack"
            huge.write_bytes(b"PFH4" + struct.pack("<6I", 0, 0, 0, 10, 200 * 1024 * 1024, 0))
            self.assertEqual(sw_install._scan_pack_for_campaigns(huge), ())

            trunc = root / "trunc.pack"
            trunc.write_bytes(b"PFH4\x00\x01")
            self.assertEqual(sw_install._scan_pack_for_campaigns(trunc), ())

    def test_workshop_movie_packs_utf16_user_script_and_inline_comments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "custom_install_attila"  # non-default game_root!
            (game / "data").mkdir(parents=True)
            workshop_dir = root / "steam_workshop" / "325610" / "99999"
            rel_dir = game / "local_mods"
            _build_pack(workshop_dir / "workshop_mod.pack", ["campaigns/custom_workshop_map/scripting.lua"])
            _build_pack(rel_dir / "rel_mod.pack", ["campaigns/relative_dir_map/scripting.lua"])
            _build_pack(game / "data" / "charlemagne.pack", ["campaigns/cha_attila/startpos.esf"])
            # Movie-type pack (flags & 7 == 4) in data/ is auto-loaded by Attila without used_mods.txt
            _build_pack(game / "data" / "auto_movie_mod.pack", ["campaigns/movie_auto_map/scripting.lua"], flags=4)
            # Non-movie inactive mod pack in data/
            _build_pack(game / "data" / "inactive_mod.pack", ["campaigns/unused_mod_map/scripting.lua"], flags=3)
            _build_pack(game / "data" / "utf16_mod.pack", ["campaigns/from_user_script/scripting.lua"])
            _build_pack(game / "data" / "data_prefixed.pack", ["campaigns/data_prefix_map/scripting.lua"])

            # used_mods.txt with UTF-8 BOM, inline comments, unquoted mod, relative dir, and data/ prefix
            (game / "used_mods.txt").write_text(
                "\ufeff# header comment\n"
                f'add_working_directory "{workshop_dir}"; // workshop\n'
                'add_working_directory "local_mods";\n'
                'mod "workshop_mod.pack"; # inline comment\n'
                "mod rel_mod.pack; -- unquoted syntax\n"
                'mod "data/data_prefixed.pack";\n',
                encoding="utf-8",
            )
            # UTF-16LE user.script.txt read automatically even on non-default game_root!
            user_script = root / "user.script.txt"
            user_script.write_bytes('mod "utf16_mod.pack";\r\n'.encode("utf-16"))

            with mock.patch.object(sw_install, "_default_user_script_path", return_value=user_script):
                active = sw_install.discover_active_mod_campaigns(game)
                self.assertEqual(
                    active,
                    [
                        "custom_workshop_map",
                        "data_prefix_map",
                        "from_user_script",
                        "movie_auto_map",
                        "relative_dir_map",
                    ],
                )
                all_packs = sw_install.discover_pack_campaigns(game, active_only=False)
                self.assertEqual(
                    all_packs,
                    [
                        "cha_attila",
                        "custom_workshop_map",
                        "data_prefix_map",
                        "from_user_script",
                        "movie_auto_map",
                        "relative_dir_map",
                        "unused_mod_map",
                    ],
                )


class UniversalBridgeInstallAndPreflightTests(unittest.TestCase):
    """End-to-end tests for universal multi-campaign install, IPC verification, foreign safety, and uninstall."""

    def setUp(self) -> None:
        sw_install._PACK_CAMPAIGN_CACHE.clear()
        self._user_script_patch = mock.patch.object(sw_install, "_default_user_script_path", return_value=None)
        self._user_script_patch.start()

    def tearDown(self) -> None:
        self._user_script_patch.stop()

    def _make_game_env(self, root: Path) -> tuple[Path, Path]:
        game = root / "attila"
        (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
        (game / "Attila.exe").write_bytes(b"MZ")
        (game / "steam_appid.txt").write_text("325610\n", encoding="utf-8")
        (game / "empire.retail.dll").write_bytes(b"FAKE_ENGINE")
        (game / "winmm.dll").write_bytes(b"TWASE")
        (game / "TWASE").mkdir()
        (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
        (game / "TWASE" / "config.ini").write_text("[scripting]\nauto_load_mods = true\n", encoding="utf-8")
        saves = root / "saves"
        saves.mkdir()
        return game, saves

    def test_preflight_install_ipc_mismatch_and_foreign_optional_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            game, saves = self._make_game_env(root)
            dev_ipc = root / "dev_ipc"
            exe_ipc = root / "exe_ipc"

            # Foreign third-party state_reader AND state_writer in an inactive DLC (bel_attila)
            foreign_sr = game / "data" / "campaigns" / "bel_attila" / "mods" / "state_reader" / "scripting.lua"
            foreign_sw = game / "data" / "campaigns" / "bel_attila" / "mods" / "state_writer" / "scripting.lua"
            foreign_sr.parent.mkdir(parents=True)
            foreign_sw.parent.mkdir(parents=True)
            foreign_sr.write_text("-- third-party reader\n", encoding="utf-8")
            foreign_sw.write_text("-- third-party writer\n", encoding="utf-8")

            # Active Dawnless Days mod pack (main_attila_map does NOT exist on disk yet!)
            _build_pack(
                game / "data" / "tdd_pack1.pack",
                [r"campaigns\main_attila_map\scripting.lua", r"campaigns\main_attila_map\startpos.esf"],
            )
            _build_pack(game / "data" / "charlemagne.pack", [r"campaigns\cha_attila\startpos.esf"])
            (game / "used_mods.txt").write_text('mod "tdd_pack1.pack";\n', encoding="utf-8")

            raw = {
                **profiles.builtin_profile("custom"),
                "game_root": str(game),
                "save_dir": str(saves),
                "campaign_folder": "main_attila",
                "allow_vanilla": True,
                "watched": ["att_fact_western_roman_empire"],
            }
            prof = profiles.resolve_profile(raw)

            # 1. Before install: preflight flags BOTH main_attila and main_attila_map
            with mock.patch.object(app_paths, "data_root", return_value=exe_ipc), \
                 mock.patch.object(sw_install, "EXPECTED_ENGINE_SHA256", sw_install.file_sha256(game / "empire.retail.dll")), \
                 mock.patch.object(worker, "find_agy", return_value="agy"):
                _, checks = worker.preflight(prof, starting=False)
            by_label = {c["label"]: c for c in checks}
            self.assertFalse(by_label["Reader and writer campaign scripts"]["ok"])
            self.assertIn("main_attila_map", by_label["Reader and writer campaign scripts"]["detail"])

            # 2. Install Bridge installs ALL safe campaigns AND skips foreign bel_attila without aborting!
            events: list[tuple[str, dict]] = []
            sw = worker.SessionWorker(lambda ev, **kw: events.append((ev, kw)), data_dir=root / "launcher")  # type: ignore[arg-type]
            with mock.patch.object(app_paths, "data_root", return_value=exe_ipc), \
                 mock.patch.object(sw_install, "EXPECTED_ENGINE_SHA256", sw_install.file_sha256(game / "empire.retail.dll")), \
                 mock.patch.object(sw_install, "is_attila_running", return_value=False), \
                 mock.patch.object(worker, "find_agy", return_value="agy"):
                sw._setup_action("install", prof)

            for camp in ("main_attila", "cha_attila", "main_attila_map"):
                self.assertTrue((game / "data" / "campaigns" / camp / "mods" / "state_reader" / "scripting.lua").is_file(), camp)
                self.assertTrue((game / "data" / "campaigns" / camp / "mods" / "state_writer" / "scripting.lua").is_file(), camp)
            # Foreign files untouched
            self.assertEqual(foreign_sr.read_text(encoding="utf-8"), "-- third-party reader\n")
            self.assertEqual(foreign_sw.read_text(encoding="utf-8"), "-- third-party writer\n")

            last_preflight = [kw for ev, kw in events if ev == "preflight"][-1]
            by_label2 = {c["label"]: c for c in last_preflight["checks"]}
            self.assertTrue(by_label2["Reader and writer campaign scripts"]["ok"], by_label2["Reader and writer campaign scripts"])

            # 3. Switching data_root -> preflight catches IPC path mismatch immediately!
            with mock.patch.object(app_paths, "data_root", return_value=dev_ipc), \
                 mock.patch.object(sw_install, "EXPECTED_ENGINE_SHA256", sw_install.file_sha256(game / "empire.retail.dll")), \
                 mock.patch.object(worker, "find_agy", return_value="agy"):
                _, checks_mismatch = worker.preflight(prof, starting=False)
            chk_m = {c["label"]: c for c in checks_mismatch}["Reader and writer campaign scripts"]
            self.assertFalse(chk_m["ok"])
            self.assertIn("path mismatch", chk_m["detail"])

            # 4. Uninstall preserves foreign files in bel_attila, removes all owned files,
            #    and cleans empty mod dir main_attila_map while keeping vanilla main_attila dir.
            #    Also add a loose file inside another non-vanilla campaign to prove non-empty dirs are kept.
            keep_mod_camp = game / "data" / "campaigns" / "custom_keep"
            (keep_mod_camp / "other_mod.txt").parent.mkdir(parents=True)
            (keep_mod_camp / "other_mod.txt").write_text("keep me", encoding="utf-8")
            with mock.patch.object(sw_install, "is_attila_running", return_value=False):
                uninst = sw_install.uninstall(game, dry_run=False, check_running=False, discover_logs=True)
            self.assertEqual(len(uninst["removed"]), 7)  # 3 campaigns * 2 lua + 1 dll
            self.assertEqual(len(uninst["skipped_foreign"]), 2)
            self.assertTrue(foreign_sr.is_file())
            self.assertTrue(foreign_sw.is_file())
            self.assertFalse((game / "data" / "campaigns" / "main_attila_map").exists())
            self.assertTrue((game / "data" / "campaigns" / "main_attila").is_dir())
            self.assertTrue((keep_mod_camp / "other_mod.txt").is_file())

    def test_inspect_campaign_bridge_path_normalization_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            game, _ = self._make_game_env(root)
            ipc_dir = root / "čćž_user" / "ipc_dir"
            plan = sw_install.plan_install(game, ["main_attila"], check_running=False, with_state_reader=True)
            sw_install.apply_install(plan, require_engine_sha=False, repo_root=ipc_dir)

            # Non-ASCII path round-trip passes
            ok = sw_install.inspect_campaign_bridge(game, ["main_attila"], repo_root=ipc_dir)
            self.assertTrue(ok["ok"], ok)

            # Escaped backslashes + trailing slash + redundant '..' segment resolve to same dir -> passes
            sr = game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua"
            raw_text = sr.read_text(encoding="utf-8")
            win_equiv = str(ipc_dir / "state_reader" / ".").replace("/", "\\") + "\\"
            import json as _json
            sr.write_text(
                raw_text.replace(
                    f'local DEFAULT_DIR = {_json.dumps((ipc_dir / "state_reader").resolve().as_posix(), ensure_ascii=False)}',
                    f'local DEFAULT_DIR = {_json.dumps(win_equiv, ensure_ascii=False)}',
                ),
                encoding="utf-8",
            )
            ok2 = sw_install.inspect_campaign_bridge(game, ["main_attila"], repo_root=ipc_dir)
            self.assertTrue(ok2["ok"], ok2)

            # Unrendered relative "state_reader" must NEVER match even if CWD == ipc_dir
            sr.write_text(
                f'-- {sw_install.READER_OWNERSHIP_MARKER}\nlocal DEFAULT_DIR = "state_reader"\n',
                encoding="utf-8",
            )
            bad = sw_install.inspect_campaign_bridge(game, ["main_attila"], repo_root=ipc_dir)
            self.assertFalse(bad["ok"])
            self.assertIn("path mismatch", bad["detail"])

    def test_scan_timeout_checks_active_mods_twase_logs_and_main_attila(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            game, _ = self._make_game_env(root)
            _build_pack(game / "data" / "tdd_pack1.pack", [r"campaigns\main_attila_map\scripting.lua"])
            (game / "used_mods.txt").write_text('mod "tdd_pack1.pack";\n', encoding="utf-8")
            (game / "TWASE" / "logs").mkdir(parents=True)
            (game / "TWASE" / "logs" / "twase-1.log").write_text(
                "loaded (folder field: campaigns/from_twase_log)\n", encoding="utf-8"
            )

            sw = worker.SessionWorker(lambda _ev, **_kw: None, data_dir=root / "launcher")  # type: ignore[arg-type]
            with mock.patch.object(sw, "_attach_snapshot", side_effect=TimeoutError("Timed out after 15.0s")), \
                 mock.patch.object(worker, "GameProcess"):
                with self.assertRaises(TimeoutError) as ctx:
                    sw._scan_factions(str(game))
            msg = str(ctx.exception)
            self.assertIn("main_attila_map", msg)
            self.assertIn("from_twase_log", msg)
            self.assertIn("main_attila", msg)
            self.assertIn("Fix / Install Bridge", msg)


if __name__ == "__main__":
    unittest.main()
