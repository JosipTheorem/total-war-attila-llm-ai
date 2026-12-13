"""Offline unit tests for state_writer (native PE/exports, scripting.lua under Lupa, write.py, install.py)."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE_WRITER_DIR = REPO_ROOT / "state_writer"
LUA_TEST_DEPS = REPO_ROOT / "gpt_tools" / "runtime" / "lua-test-deps"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(STATE_WRITER_DIR) not in sys.path:
    sys.path.insert(0, str(STATE_WRITER_DIR))
if str(STATE_WRITER_DIR / "native") not in sys.path:
    sys.path.insert(0, str(STATE_WRITER_DIR / "native"))
if LUA_TEST_DEPS.is_dir() and str(LUA_TEST_DEPS) not in sys.path:
    sys.path.insert(0, str(LUA_TEST_DEPS))

try:
    import lupa  # noqa: E402
except ImportError:  # pragma: no cover - optional dev dependency
    lupa = None  # type: ignore[assignment]

import install as sw_install  # noqa: E402
import write as sw_write  # noqa: E402
from build import parse_pe_exports  # noqa: E402


def _strip_lua_comments(src: str) -> str:
    lines = []
    for line in src.splitlines():
        idx = line.find("--")
        if idx >= 0 and "--[[" not in line:
            line = line[:idx]
        lines.append(line)
    return "\n".join(lines)


class TestNativeDllAndStaticSafety(unittest.TestCase):
    def test_compiled_dll_is_x86_and_exports_luaopen(self) -> None:
        dll_path = STATE_WRITER_DIR / "native" / "build" / "state_writer.dll"
        self.assertTrue(dll_path.is_file(), f"Missing built DLL at {dll_path}")
        pe = parse_pe_exports(dll_path)
        self.assertTrue(pe["is_x86"])
        self.assertTrue(pe["is_dll"])
        self.assertEqual(pe["machine_hex"], "0x014C")
        self.assertIn("luaopen_state_writer", pe["exports"])

    def test_scripting_lua_has_no_eval_calls(self) -> None:
        lua_path = STATE_WRITER_DIR / "scripting.lua"
        code = _strip_lua_comments(lua_path.read_text(encoding="utf-8"))
        forbidden = re.findall(r"(?<![A-Za-z0-9_])(loadstring|dofile|dostring|load)\s*\(", code)
        self.assertEqual(forbidden, [], f"Forbidden dynamic code calls in scripting.lua: {forbidden}")


class _MockLuaHarness:
    """Simulated Attila campaign runtime in Lupa for testing state_writer/scripting.lua."""

    def __init__(self, tmp_dir: Path) -> None:
        self.tmp_dir = tmp_dir
        self.lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        posix_dir = tmp_dir.as_posix()
        lua_path = (STATE_WRITER_DIR / "scripting.lua").read_text(encoding="utf-8")

        setup_lua = f"""
STATE_WRITER_DIR = {json.dumps(posix_dir)}
math.huge = nil

events = {{
    TimeTrigger = {{}},
    FactionTurnStart = {{}},
    FactionBeginTurnPhaseNormal = {{}},
    CharacterTurnStart = {{}},
    CharacterTurnEnd = {{}},
    FactionTurnEnd = {{}},
    FirstTickAfterWorldCreated = {{}},
    UICreated = {{}},
}}

_mock = {{
    turn = 4,
    is_player_turn = true,
    active_turn_faction = "mk_fact_england",
    movement_disabled = {{ mk_fact_scotland = true, mk_fact_aragon = false }},
    char_movement_disabled = {{}},
    wars = {{}},
    diplomacy_locks = {{}},
    techs = {{}},
    personalities = {{}},
    time_triggers = {{}},
    pending_battle_active = false,
    end_turn_clicks = 0,
    blocking_popups = {{}},
    button_end_turn = {{ id = "button_end_turn", state = "active", visible = true, interactive = true }},
    factions = {{
        mk_fact_england = {{ name = "mk_fact_england", is_human = true, treasury = 10000 }},
        mk_fact_scotland = {{ name = "mk_fact_scotland", is_human = false, treasury = 7000 }},
        mk_fact_aragon = {{ name = "mk_fact_aragon", is_human = false, treasury = 9000 }},
    }},
    characters = {{
        [38] = {{
            cqi = 38, faction = "mk_fact_scotland", x = 142, y = 617,
            movement_percent = 100, movement_per_turn = 3000,
            in_settlement = true,
            force_cqi = 12, stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 9,
        }},
        [471] = {{
            cqi = 471, faction = "mk_fact_england", x = 148, y = 588,
            movement_percent = 0, movement_per_turn = 2880,
            in_settlement = true,
            force_cqi = 145, stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 7,
        }},
        [667] = {{
            cqi = 667, faction = "mk_fact_aragon", x = 144, y = 360,
            movement_percent = 100, movement_per_turn = 3000,
            in_settlement = false,
            force_cqi = 44, stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 6,
        }},
    }},
    regions = {{
        att_reg_lusitania_pax_augusta = {{
            owner = "mk_fact_scotland",
            slots = {{
                [0] = {{ name = "att_reg_lusitania_pax_augusta:0", type = "primary", has_building = true, building_key = "mk_bld_ibekingdoms_castle_1", chain = "mk_bch_ibekingdoms_castle" }},
                [1] = {{ name = "att_reg_lusitania_pax_augusta:1", type = "secondary", has_building = false, building_key = nil, chain = nil }},
            }},
        }},
        att_reg_britannia_inferior_lindum = {{
            owner = "mk_fact_england",
            defender_cqi = 471,
            under_siege = false,
            slots = {{}},
        }},
    }},
}}

local function wrap_slot(s)
    return {{
        is_null_interface = function() return false end,
        name = function() return s.name end,
        type = function() return s.type end,
        has_building = function() return s.has_building end,
        building = function()
            if not s.has_building then return {{ is_null_interface = function() return true end }} end
            return {{
                is_null_interface = function() return false end,
                name = function() return s.building_key end,
                chain = function() return s.chain or "mock_chain" end,
                percent_health = function() return s.health_pct or 100 end,
            }}
        end,
        _raw = s,
    }}
end

local function wrap_region(r, rkey)
    return {{
        is_null_interface = function() return false end,
        name = function() return rkey or r.name end,
        owning_faction = function()
            return {{
                is_null_interface = function() return false end,
                name = function() return r.owner end,
            }}
        end,
        garrison_residence = function()
            return {{
                is_null_interface = function() return false end,
                is_under_siege = function() return r.under_siege == true end,
                has_army = function() return r.defender_cqi ~= nil end,
                army = function()
                    local dcqi = r.defender_cqi
                    if not dcqi then return {{ is_null_interface = function() return true end }} end
                    return {{
                        is_null_interface = function() return false end,
                        has_general = function() return true end,
                        general_character = function()
                            return {{
                                is_null_interface = function() return false end,
                                cqi = function() return dcqi end,
                            }}
                        end,
                    }}
                end,
                has_navy = function() return r.naval_defender_cqi ~= nil end,
                navy = function()
                    local ncqi = r.naval_defender_cqi
                    if not ncqi then return {{ is_null_interface = function() return true end }} end
                    return {{
                        is_null_interface = function() return false end,
                        has_general = function() return true end,
                        general_character = function()
                            return {{
                                is_null_interface = function() return false end,
                                cqi = function() return ncqi end,
                            }}
                        end,
                    }}
                end,
            }}
        end,
        settlement = function()
            return {{
                is_null_interface = function() return false end,
                has_commander = function() return false end,
                logical_position_x = function() return r.settlement_x or 0 end,
                logical_position_y = function() return r.settlement_y or 0 end,
            }}
        end,
        slot_list = function()
            return {{
                num_items = function() return r.slots and (#r.slots + 1) or 0 end,
                item_at = function(_, idx) return wrap_slot(r.slots[idx]) end,
            }}
        end,
    }}
end

local function wrap_char(c)
    return {{
        is_null_interface = function() return false end,
        cqi = function() return c.cqi end,
        faction = function()
            return {{ is_null_interface = function() return false end, name = function() return c.faction end }}
        end,
        logical_position_x = function() return c.x end,
        logical_position_y = function() return c.y end,
        display_position_x = function() return c.x + 0.25 end,
        display_position_y = function() return c.y + 0.5 end,
        action_points_remaining_percent = function() return c.movement_percent end,
        action_points_per_turn = function() return c.movement_per_turn end,
        in_settlement = function() return c.in_settlement == true end,
        is_besieging = function() return c.is_besieging == true end,
        has_military_force = function() return c.force_cqi ~= nil end,
        military_force = function()
            return {{
                is_null_interface = function() return false end,
                command_queue_index = function() return c.force_cqi end,
                active_stance = function() return c.stance end,
                unit_list = function()
                    return {{
                        is_null_interface = function() return false end,
                        num_items = function() return c.unit_count end,
                        item_at = function(_, idx)
                            local list = c.units
                            if list and list[idx + 1] then
                                local u = list[idx + 1]
                                return {{
                                    command_queue_index = function() return u.cqi end,
                                    unit_key = function() return u.key end,
                                    has_force_commander = function() return u.cmd == true end,
                                    percentage_proportion_of_full_strength = function() return u.pct or 100 end,
                                }}
                            end
                            return {{
                                command_queue_index = function() return c.cqi * 100 + idx end,
                                unit_key = function() return idx == 0 and "mk_sco_t1_king" or "mk_sco_t1_highlanders" end,
                                has_force_commander = function() return idx == 0 end,
                                percentage_proportion_of_full_strength = function() return idx == 0 and 100 or 45 end,
                            }}
                        end,
                    }}
                end,
            }}
        end,
        _raw = c,
    }}
end

local function wrap_faction(f)
    return {{
        is_null_interface = function() return false end,
        name = function() return f.name end,
        is_human = function() return f.is_human end,
        treasury = function() return f.treasury end,
        at_war_with = function(_, other)
            local oname = other:name()
            return _mock.wars[f.name .. "->" .. oname] == true
        end,
        has_technology = function(_, tkey)
            return _mock.techs[f.name .. ":" .. tostring(tkey)] == true
        end,
        character_list = function()
            local list = {{}}
            for _, ch in pairs(_mock.characters) do
                if ch.faction == f.name then table.insert(list, wrap_char(ch)) end
            end
            return {{
                num_items = function() return #list end,
                item_at = function(_, i) return list[i + 1] end,
            }}
        end,
        military_force_list = function()
            local list = {{}}
            for _, ch in pairs(_mock.characters) do
                if ch.faction == f.name and ch.force_cqi ~= nil then
                    local c = ch
                    table.insert(list, {{
                        is_null_interface = function() return false end,
                        command_queue_index = function() return c.force_cqi end,
                        has_garrison_residence = function() return c.in_settlement == true end,
                        upkeep = function() return c.upkeep or 500 end,
                        active_stance = function() return c.stance end,
                        has_general = function() return true end,
                        general_character = function()
                            local wc = wrap_char(c)
                            wc.character_type = function(_, t) return t == "general" end
                            return wc
                        end,
                    }})
                end
            end
            return {{
                num_items = function() return #list end,
                item_at = function(_, i) return list[i + 1] end,
            }}
        end,
        region_list = function()
            local list = {{}}
            for rkey, reg in pairs(_mock.regions) do
                if reg.owner == f.name then table.insert(list, wrap_region(reg, rkey)) end
            end
            return {{
                num_items = function() return #list end,
                item_at = function(_, i) return list[i + 1] end,
            }}
        end,
    }}
end

local world_obj = {{
    faction_list = function()
        local list = {{}}
        for _, f in pairs(_mock.factions) do
            table.insert(list, wrap_faction(f))
        end
        return {{
            num_items = function() return #list end,
            item_at = function(_, i) return list[i + 1] end,
        }}
    end,
    faction_by_key = function(_, k)
        local f = _mock.factions[k]
        if not f then return {{ is_null_interface = function() return true end }} end
        return wrap_faction(f)
    end,
    region_manager = function()
        return {{
            region_by_key = function(_, rk)
                local r = _mock.regions[rk]
                if not r then return {{ is_null_interface = function() return true end }} end
                return wrap_region(r, rk)
            end,
        }}
    end,
}}

local model_obj = {{
    turn_number = function() return _mock.turn end,
    is_player_turn = function() return _mock.is_player_turn end,
    world = function() return world_obj end,
    pending_battle = function()
        return {{
            is_null_interface = function() return false end,
            is_active = function() return _mock.pending_battle_active == true end,
        }}
    end,
    character_for_command_queue_index = function(_, cqi)
        local c = _mock.characters[cqi]
        if not c then return {{ is_null_interface = function() return true end }} end
        return wrap_char(c)
    end,
}}

local function parse_cqi(lookup)
    local m = tostring(lookup):match("character_cqi:(%d+)")
    return m and tonumber(m) or nil
end

function find_uicomponent(_, name)
    if name == "button_end_turn" then
        local b = _mock.button_end_turn
        return {{
            Id = function() return b.id end,
            CurrentState = function() return b.state end,
            Visible = function() return b.visible end,
            IsInteractive = function() return b.interactive end,
            SimulateLClick = function()
                _mock.end_turn_clicks = _mock.end_turn_clicks + 1
                return true
            end,
        }}
    end
    local popup = _mock.blocking_popups[name]
    if popup then
        return {{
            Id = function() return name end,
            CurrentState = function() return popup.state or "active" end,
            Visible = function() return popup.visible == true end,
            IsInteractive = function() return true end,
        }}
    end
    return nil
end

cm = {{
    model = function() return model_obj end,
    ui_root = function() return {{}} end,
    add_time_trigger = function(_, id, sec) table.insert(_mock.time_triggers, {{ id = id, sec = sec }}) end,
    register_first_tick_callback = function(_, fn) _mock.first_tick_cb = fn end,
    enable_movement_for_faction = function(_, fk) _mock.movement_disabled[fk] = false end,
    disable_movement_for_faction = function(_, fk) _mock.movement_disabled[fk] = true end,
    enable_movement_for_character = function(_, lookup)
        local cqi = parse_cqi(lookup)
        if cqi then _mock.char_movement_disabled[cqi] = false end
    end,
    disable_movement_for_character = function(_, lookup)
        local cqi = parse_cqi(lookup)
        if cqi then _mock.char_movement_disabled[cqi] = true end
    end,
    leave_garrison = function(_, lookup, x, y)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if not c then return false end
        c.in_settlement = false
        c.x = x
        c.y = y
        return true
    end,
    join_garrison = function(_, lookup, skey)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if not c or not tostring(skey):match("^settlement:") then return false end
        c.in_settlement = true
        return true
    end,
    force_diplomacy = function(_, a, b, dip, can_offer, can_accept)
        _mock.diplomacy_locks[a .. "->" .. b .. ":" .. tostring(dip)] = {{
            can_offer = can_offer, can_accept = can_accept
        }}
        return true
    end,
    move_to = function(_, lookup, x, y, queued)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if not c then return false end
        -- Enforces 0x107bc260: CurrentTurnFaction == character->faction and movement suppression
        if c.faction ~= _mock.active_turn_faction then return false end
        if _mock.movement_disabled[c.faction] and _mock.char_movement_disabled[cqi] ~= false then return false end
        if _mock.char_movement_disabled[cqi] == true then return false end
        c.x = x
        c.y = y
        c.movement_percent = math.max(0, c.movement_percent - 15)
        return true
    end,
    attack = function(_, attacker_lookup, target_lookup, queued)
        local acqi = parse_cqi(attacker_lookup)
        local tcqi = parse_cqi(target_lookup)
        local a = _mock.characters[acqi]
        local t = _mock.characters[tcqi]
        if not a or not t then return false end
        if a.faction ~= _mock.active_turn_faction then return false end
        if _mock.movement_disabled[a.faction] and _mock.char_movement_disabled[acqi] ~= false then return false end
        if _mock.char_movement_disabled[acqi] == true then return false end
        a.movement_percent = math.max(0, a.movement_percent - 25)
        _mock.last_attack = {{ attacker = acqi, target = tcqi, target_lookup = target_lookup, queued = queued }}
        return true
    end,
    force_change_cai_faction_personality = function(_, fk, pkey)
        _mock.personalities[fk] = pkey
        return true
    end,
    force_character_force_into_stance = function(_, lookup, skey)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if c then c.stance = skey end
        return true
    end,
    force_declare_war = function(_, a, b)
        _mock.wars[a .. "->" .. b] = true
        _mock.wars[b .. "->" .. a] = true
        return true
    end,
    force_make_peace = function(_, a, b)
        _mock.wars[a .. "->" .. b] = nil
        _mock.wars[b .. "->" .. a] = nil
        return true
    end,
    faction_offers_peace_to_other_faction = function(_, offering, receiver)
        _mock.peace_offers = _mock.peace_offers or {{}}
        table.insert(_mock.peace_offers, {{ offering = offering, receiver = receiver }})
    end,
    unlock_technology = function(_, fk, tkey)
        _mock.techs[fk .. ":" .. tostring(tkey)] = true
        return true
    end,
    instantly_dismantle_building = function(_, slot_name)
        for _, reg in pairs(_mock.regions) do
            for _, s in pairs(reg.slots) do
                if s.name == slot_name then
                    s.has_building = false
                    s.building_key = nil
                    s.chain = nil
                    return
                end
            end
        end
    end,
    replenish_action_points = function(_, lookup)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if c then c.movement_percent = 100 end
    end,
    zero_action_points = function(_, lookup)
        local cqi = parse_cqi(lookup)
        local c = _mock.characters[cqi]
        if c then c.movement_percent = 0 end
    end,
    force_make_trade_agreement = function(_, a, b)
        _mock.trades = _mock.trades or {{}}
        _mock.trades[a .. "->" .. b] = true
        return true
    end,
    force_make_vassal = function(_, master, vassal)
        _mock.vassals = _mock.vassals or {{}}
        _mock.vassals[master .. "->" .. vassal] = true
        return true
    end,
    force_break_non_aggression_pact = function(_, a, b)
        _mock.broken = _mock.broken or {{}}
        table.insert(_mock.broken, "nap:" .. a .. "->" .. b)
        return true
    end,
    force_break_alliance = function(_, a, b)
        _mock.broken = _mock.broken or {{}}
        table.insert(_mock.broken, "ally:" .. a .. "->" .. b)
        return true
    end,
    force_break_defensive_alliance = function(_, a, b)
        _mock.broken = _mock.broken or {{}}
        table.insert(_mock.broken, "def_ally:" .. a .. "->" .. b)
        return true
    end,
    force_break_military_alliance = function(_, a, b)
        _mock.broken = _mock.broken or {{}}
        table.insert(_mock.broken, "mil_ally:" .. a .. "->" .. b)
        return true
    end,
}}

STATE_WRITER_NATIVE_MOCK = {{
    version = function()
        return true, {{ abi_version = "1.0", engine_sha256_ok = true, status = "ready" }}
    end,
    probe_slot = function(_, slot_obj, bkey)
        local s = slot_obj._raw
        return true, {{ has_site = true, has_building = s.has_building, is_constructing = false, status = "ok" }}
    end,
    construct_building = function(_, slot_obj, bkey)
        local s = slot_obj._raw
        local fac = _mock.factions["mk_fact_scotland"]
        if fac.treasury < 1500 then return false, "insufficient treasury" end
        fac.treasury = fac.treasury - 1500
        s.has_building = true
        s.building_key = bkey
        return true, "started building=" .. bkey
    end,
    repair_building = function(_, slot_obj)
        local s = slot_obj._raw
        if not s.has_building then return false, "slot has no building to repair" end
        local hp = s.health_pct or 100
        if hp >= 100 then return false, "building is not damaged" end
        local fac = _mock.factions["mk_fact_scotland"]
        if fac.treasury < 300 then return false, "insufficient treasury" end
        fac.treasury = fac.treasury - 300
        s.health_pct = 100
        return true, "started repair project=0x12345678"
    end,
    probe_character_recruit = function(_, ch_obj, ukey)
        return true, {{ has_force = true, can_init_recruit = true, has_obj8b = true, status = "ok" }}
    end,
    recruit_unit = function(_, ch_obj, ukey)
        local c = ch_obj._raw
        if c.stance ~= "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER" then
            return false, "not in muster stance"
        end
        local fac = _mock.factions[c.faction]
        if fac.treasury < 400 then return false, "insufficient treasury" end
        fac.treasury = fac.treasury - 400
        c.unit_count = c.unit_count + 1
        return true, "queued unit=" .. ukey
    end,
    query_treaty = function(_fa, fb)
        if fb == nil then
            return true, '{{"non_aggression_pacts_with":["mk_fact_england"],"trading_with":["mk_fact_england"],"defensive_allies_with":[],"military_allies_with":[],"military_access_with":[],"vassals":[],"vassal_of":[]}}'
        end
        return true, "war=0;nap=1;trade=1;def_ally=0;mil_ally=0;mil_access=0;is_vassal=0;target_vassal=0"
    end,
    propose_deal = function(_, _m, _fa, _fb, actions, offer_g, demand_g)
        return true, "ai_evaluated outcome=1 accepted=true actions=" .. tostring(actions) .. " offer=" .. tostring(offer_g) .. " demand=" .. tostring(demand_g)
    end,
    enable_diplomacy_hook = function(_, fkey, rpc_dir, wait_ms)
        return true, "diplomacy hook active for " .. tostring(fkey)
    end,
    disable_diplomacy_hook = function()
        return true, "diplomacy hook disabled"
    end,
    pop_incoming_offers = function()
        return true, '[{{"proposer":"mk_fact_england","recipient":"mk_fact_scotland","actions":"non_aggression_pact"}}]'
    end,
    probe_siege = function(_, target, mode)
        return true, '{{"has_siege":true,"can_assault":false,"turns_besieged":0,"remaining_build_points":8,"completed":[],"queued":[],"available":[{{"key":"battering_ram_light","cost":1}}]}}'
    end,
    build_siege_equipment = function(_, ch, spec)
        return true, '{{"added":["battering_ram_light"],"added_count":1,"queued_count":1,"remaining_build_points":7}}'
    end,
    maintain_siege = function(_, ch)
        return true, '{{"maintained":true,"before_state":1,"after_state":12}}'
    end,
    initiate_siege_assault = function(_, ch)
        return true, '{{"assault_initiated":true,"pre_battle_state":1}}'
    end,
    probe_force_management = function(_, fac)
        return true, '{{"army_count":2,"army_cap":4,"navy_count":0,"navy_cap":2,"can_raise_army":true,"treasury":5000,"default_bodyguard_key":"mk_sco_t1_general_bodyguard","candidate_count":1,"candidates":[{{"index":0,"character_cqi":0,"cost":500,"flags":0,"affordable":true}}]}}'
    end,
    disband_unit = function(_, ch, ...)
        local cnt = select('#', ...)
        return true, '{{"disbanded":' .. tostring(cnt) .. ',"units_before":4,"units_after":' .. tostring(4 - cnt) .. '}}'
    end,
    merge_units = function(_, ch, ...)
        return true, '{{"units_before":4,"units_after":3,"merged_cards":1}}'
    end,
    transfer_units = function(_, src, dst, ...)
        local cnt = select('#', ...)
        return true, '{{"transferred":' .. tostring(cnt) .. ',"src_units_before":4,"src_units_after":' .. tostring(4 - cnt) .. ',"dst_units_before":2,"dst_units_after":' .. tostring(2 + cnt) .. '}}'
    end,
    raise_army = function(_, fac, settle, cand)
        return true, '{{"raised":true,"character_cqi":777,"cost":500,"army_count_after":3,"army_cap":4,"cand":"' .. tostring(cand) .. '"}}'
    end,
    appoint_general = function(_, ch, cand)
        return true, '{{"appointed":true,"character_cqi":888,"cost":250,"cand":"' .. tostring(cand) .. '"}}'
    end,
    probe_terrain_map = function(_, out_path)
        local p = tostring(out_path):gsub("\\\\", "/")
        return true, '{{"width":64,"height":32,"pf_width":64,"pf_height":32,"gt_count":16,"landbridges":2,"passable":1200,"sea":500,"forest":150,"mountain":80,"river":0,"impassable":348,"flags":3,"bin_path":"' .. p .. '","sample_landbridges":[[10,12],[11,12]]}}'
    end,
}}
"""
        self.lua.execute(setup_lua)
        self.mod = self.lua.execute(lua_path)

    def fire_event(self, event_name: str, ctx_lua: str) -> None:
        self.lua.execute(
            f"for _, fn in ipairs(events.{event_name}) do fn({ctx_lua}) end"
        )

    def write_cmd(self, cmd: dict) -> None:
        sw_write.write_command(cmd, self.tmp_dir / "command.json")

    def read_result(self) -> dict:
        return json.loads((self.tmp_dir / "result.json").read_text(encoding="utf-8"))


@unittest.skipIf(lupa is None, "lupa unavailable (install via `pip install lupa`)")
class TestScriptingLuaWithLupa(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.harness = _MockLuaHarness(self.tmp_dir)
        self.harness.fire_event("FirstTickAfterWorldCreated", "{}")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_tick_debug_probe_is_opt_in(self) -> None:
        tick_log = self.tmp_dir / "tick_log.txt"
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.assertFalse(tick_log.exists())
        (self.tmp_dir / "tick_debug.flag").write_text("on", encoding="utf-8")
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.write_cmd(sw_write.build_command([{"type": "version"}], command_id="cmd-tick-1", turn_phase="immediate"))
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        kinds = [line.split("\t")[1] for line in tick_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([k.split(":")[0] for k in kinds if not k.startswith(("result_", "completed_read"))], ["timer", "timer", "read_new", "decoded", "pickup"])
        self.assertEqual(self.harness.read_result()["status"], "executed")

    def test_first_tick_arms_time_trigger_and_loads_native(self) -> None:
        status = self.harness.mod.status()
        self.assertTrue(status["timer_armed"])
        self.assertTrue(status["native_loaded"])
        self.assertEqual(self.harness.lua.eval("#_mock.time_triggers"), 1)

    def test_immediate_diplomacy_and_idempotency(self) -> None:
        cmd = sw_write.build_command(
            [
                {"type": "version"},
                {
                    "type": "force_change_cai_faction_personality",
                    "faction_key": "mk_fact_scotland",
                    "personality_key": "cai_aggressive",
                },
                {
                    "type": "force_declare_war",
                    "faction_key": "mk_fact_scotland",
                    "target_faction_key": "mk_fact_aragon",
                },
            ],
            command_id="cmd-imm-1",
            turn_phase="immediate",
            faction_key="mk_fact_scotland",
            target_faction_key="mk_fact_aragon",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')

        res = self.harness.read_result()
        self.assertEqual(res["command_id"], "cmd-imm-1")
        self.assertEqual(res["status"], "executed")
        self.assertEqual(res["before"]["faction"]["at_war_with_target"], False)
        self.assertEqual(res["after"]["faction"]["at_war_with_target"], True)
        self.assertEqual(res["after"]["button_end_turn"]["current_state"], "active")
        self.assertEqual(self.harness.lua.eval('_mock.personalities["mk_fact_scotland"]'), "cai_aggressive")

        # Polling again with identical command_id must not re-execute
        ok_second, reason = self.harness.mod.poll()
        self.assertFalse(ok_second)
        self.assertEqual(reason, "already_seen")

    def test_campaign_saved_value_nil_round_trip_and_bridge_error(self) -> None:
        key = "llm_ai_campaign_id"

        def execute(command_id, *actions):
            cmd = sw_write.build_command(list(actions), command_id=command_id, turn_phase="immediate")
            self.harness.write_cmd(cmd)
            self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
            return self.harness.read_result()["actions"]

        get = {"type": "get_saved_value", "key": key}
        set_value = {"type": "set_saved_value", "key": key, "value": "a1b2c3"}
        self.assertFalse(execute("no-saved-value-methods", get)[0]["ok"])
        self.harness.lua.execute("""
            local saved = {}
            cm.get_saved_value = function(self, key) return saved[key] end
            cm.set_saved_value = function(self, key, value) saved[key] = value end
        """)
        before, written, after = execute("saved-value-round-trip", get, set_value, get)
        self.assertEqual(before["return_value"], {"key": key})
        self.assertEqual(written["return_value"], {"key": key, "value": "a1b2c3"})
        self.assertEqual(after["return_value"], written["return_value"])
        self.assertTrue(all(result["ok"] for result in (before, written, after)))

        invalid, unchanged = execute("saved-value-invalid-key", {**set_value, "key": ""}, get)
        self.assertFalse(invalid["ok"])
        self.assertEqual(unchanged["return_value"], written["return_value"])
        self.harness.lua.execute('cm.set_saved_value = function() error("write failed") end')
        failure = execute("saved-value-write-error", set_value)[0]
        self.assertFalse(failure["ok"])
        self.assertIn("write failed", failure["message"])

    def test_peace_offer_and_force_make_peace_preconditions(self) -> None:
        # Must fail when factions are not at war or target is not human
        bad_offer = sw_write.build_command(
            [
                {
                    "type": "faction_offers_peace_to_other_faction",
                    "faction_key": "mk_fact_scotland",
                    "target_faction_key": "mk_fact_aragon",
                }
            ],
            command_id="cmd-peace-bad-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(bad_offer)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        bad_res = self.harness.read_result()
        self.assertEqual(bad_res["status"], "error")
        self.assertFalse(bad_res["actions"][0]["ok"])

        # Scotland declares war on England, then offers peace (to human England), then force_make_peace ends war
        self.harness.lua.execute('_mock.wars["mk_fact_scotland->mk_fact_england"] = true; _mock.wars["mk_fact_england->mk_fact_scotland"] = true')
        offer_cmd = sw_write.build_command(
            [
                {
                    "type": "faction_offers_peace_to_other_faction",
                    "faction_key": "mk_fact_scotland",
                    "target_faction_key": "mk_fact_england",
                }
            ],
            command_id="cmd-peace-offer-1",
            turn_phase="FactionTurnStart",
            faction_key="mk_fact_scotland",
            target_faction_key="mk_fact_england",
        )
        self.harness.write_cmd(offer_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_scotland"; _mock.is_player_turn = false')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')
        offer_res = self.harness.read_result()
        self.assertEqual(offer_res["status"], "executed")
        self.assertTrue(offer_res["actions"][0]["ok"])
        self.assertEqual(self.harness.lua.eval("#_mock.peace_offers"), 1)
        self.assertEqual(self.harness.lua.eval("_mock.peace_offers[1].offering"), "mk_fact_scotland")
        self.assertEqual(self.harness.lua.eval("_mock.peace_offers[1].receiver"), "mk_fact_england")

        peace_cmd = sw_write.build_command(
            [
                {
                    "type": "force_make_peace",
                    "faction_key": "mk_fact_scotland",
                    "target_faction_key": "mk_fact_england",
                }
            ],
            command_id="cmd-make-peace-1",
            turn_phase="immediate",
            faction_key="mk_fact_scotland",
            target_faction_key="mk_fact_england",
        )
        self.harness.write_cmd(peace_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        peace_res = self.harness.read_result()
        self.assertEqual(peace_res["status"], "executed")
        self.assertTrue(peace_res["before"]["faction"]["at_war_with_target"])
        self.assertFalse(peace_res["after"]["faction"]["at_war_with_target"])

    def test_unlock_technology_action(self) -> None:
        bad_cmd = sw_write.build_command(
            [{"type": "unlock_technology", "faction_key": "mk_fact_scotland"}],
            command_id="cmd-tech-bad-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(bad_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        bad_res = self.harness.read_result()
        self.assertEqual(bad_res["status"], "error")
        self.assertFalse(bad_res["actions"][0]["ok"])

        good_cmd = sw_write.build_command(
            [
                {
                    "type": "unlock_technology",
                    "faction_key": "mk_fact_scotland",
                    "tech_key": "mk_west_civil_mendicant_orders",
                }
            ],
            command_id="cmd-tech-good-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(good_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        good_res = self.harness.read_result()
        self.assertEqual(good_res["status"], "executed")
        self.assertTrue(good_res["actions"][0]["ok"])
        self.assertTrue(good_res["actions"][0]["return_value"]["has_technology"])
        self.assertTrue(self.harness.lua.eval('_mock.techs["mk_fact_scotland:mk_west_civil_mendicant_orders"]'))

    def test_instantly_dismantle_and_action_points(self) -> None:
        ap_cmd = sw_write.build_command(
            [
                {"type": "zero_action_points", "character_cqi": 38, "faction_key": "mk_fact_scotland"},
                {"type": "replenish_action_points", "character_cqi": 38, "faction_key": "mk_fact_scotland"},
            ],
            command_id="cmd-ap-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(ap_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        ap_res = self.harness.read_result()
        self.assertEqual(ap_res["status"], "executed")
        self.assertEqual(ap_res["actions"][0]["after"]["character"]["movement_percent"], 0)
        self.assertEqual(ap_res["actions"][1]["after"]["character"]["movement_percent"], 100)

        empty_dismantle = sw_write.build_command(
            [
                {
                    "type": "instantly_dismantle_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 1,
                }
            ],
            command_id="cmd-dismantle-empty",
            turn_phase="immediate",
        )
        self.harness.write_cmd(empty_dismantle)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        empty_res = self.harness.read_result()
        self.assertEqual(empty_res["status"], "error")
        self.assertFalse(empty_res["actions"][0]["ok"])

        dismantle_and_build = sw_write.build_command(
            [
                {
                    "type": "instantly_dismantle_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 0,
                },
                {
                    "type": "construct_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 0,
                    "building_key": "mk_bld_ibekingdoms_agriculture_generic_1",
                },
            ],
            command_id="cmd-dismantle-build",
            turn_phase="FactionTurnEnd",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(dismantle_and_build)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.fire_event("FactionTurnEnd", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')
        db_res = self.harness.read_result()
        self.assertEqual(db_res["status"], "executed")
        self.assertTrue(db_res["actions"][0]["before"]["slot"]["has_building"])
        self.assertFalse(db_res["actions"][0]["after"]["slot"]["has_building"])
        self.assertTrue(db_res["actions"][1]["after"]["slot"]["has_building"])
        self.assertEqual(db_res["actions"][1]["after"]["slot"]["building_key"], "mk_bld_ibekingdoms_agriculture_generic_1")

    def test_repair_building_in_lupa_damaged_and_healthy_guard(self) -> None:
        self.harness.lua.execute("_mock.regions.att_reg_lusitania_pax_augusta.slots[0].health_pct = 100")
        healthy_cmd = sw_write.build_command(
            [
                {
                    "type": "repair_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 0,
                }
            ],
            command_id="cmd-repair-healthy",
            turn_phase="immediate",
        )
        self.harness.write_cmd(healthy_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_h = self.harness.read_result()
        self.assertEqual(res_h["status"], "error")
        self.assertIn("100% health", res_h["actions"][0]["message"])

        self.harness.lua.execute("_mock.regions.att_reg_lusitania_pax_augusta.slots[0].health_pct = 45")
        damaged_cmd = sw_write.build_command(
            [
                {
                    "type": "repair_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 0,
                }
            ],
            command_id="cmd-repair-damaged",
            turn_phase="immediate",
        )
        self.harness.write_cmd(damaged_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_d = self.harness.read_result()
        self.assertEqual(res_d["status"], "executed")
        self.assertEqual(res_d["actions"][0]["before"]["slot"]["health_pct"], 45)
        self.assertEqual(res_d["actions"][0]["after"]["slot"]["health_pct"], 100)
        self.assertEqual(res_d["actions"][0]["after"]["faction"]["treasury"], 6700)

    def test_faction_turn_start_move_handles_movement_suppression_and_attack(self) -> None:
        cmd = sw_write.build_command(
            [
                {
                    "type": "move_to",
                    "faction_key": "mk_fact_scotland",
                    "character_cqi": 38,
                    "x": 143,
                    "y": 618,
                    "queued": True,
                },
                {
                    "type": "attack",
                    "faction_key": "mk_fact_scotland",
                    "character_cqi": 38,
                    "target_character_cqi": 667,
                    "queued": False,
                },
            ],
            command_id="cmd-fts-1",
            turn_phase="FactionTurnStart",
            faction_key="mk_fact_scotland",
            character_cqi=38,
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')

        queued_res = self.harness.read_result()
        self.assertEqual(queued_res["status"], "queued")

        # Wrong faction turn must NOT execute pending Scotland command
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_aragon"; _mock.is_player_turn = false')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_aragon") end }')
        self.assertEqual(self.harness.read_result()["status"], "queued")

        # Scotland turn arrives: movement was suppressed before, now auto-enabled and executed
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_scotland"')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')

        done_res = self.harness.read_result()
        self.assertEqual(done_res["status"], "executed")
        self.assertEqual(done_res["trigger_event"], "FactionTurnStart")
        self.assertEqual(done_res["before"]["character"]["x"], 142)
        self.assertEqual(done_res["after"]["character"]["x"], 143)
        self.assertEqual(done_res["after"]["character"]["y"], 618)
        self.assertLess(done_res["after"]["character"]["movement_percent"], 100)

    def test_move_blocked_when_movement_remains_disabled(self) -> None:
        cmd = sw_write.build_command(
            [
                {
                    "type": "move_to",
                    "faction_key": "mk_fact_scotland",
                    "character_cqi": 38,
                    "x": 143,
                    "y": 617,
                    "enable_movement": False,
                }
            ],
            command_id="cmd-blocked",
            turn_phase="FactionTurnStart",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_scotland"')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')

        res = self.harness.read_result()
        self.assertEqual(res["status"], "error")
        self.assertFalse(res["actions"][0]["ok"])
        self.assertFalse(res["actions"][0]["return_value"])
        self.assertEqual(res["after"]["character"]["x"], 142)

    def test_character_turn_recruit_and_faction_turn_end_build(self) -> None:
        recruit_cmd = sw_write.build_command(
            [
                {
                    "type": "recruit_unit",
                    "faction_key": "mk_fact_aragon",
                    "character_cqi": 667,
                    "unit_key": "mk_ara_t1_militia_spearmen",
                    "force_muster_stance": True,
                }
            ],
            command_id="cmd-rec-1",
            turn_phase="CharacterTurnStart",
            faction_key="mk_fact_aragon",
            character_cqi=667,
        )
        self.harness.write_cmd(recruit_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_aragon"')
        # Different character (38) must not trigger Aragon CQI 667 command
        self.harness.fire_event("CharacterTurnStart", '{ character = function() return cm:model():character_for_command_queue_index(38) end }')
        self.assertEqual(self.harness.read_result()["status"], "queued")

        self.harness.fire_event("CharacterTurnStart", '{ character = function() return cm:model():character_for_command_queue_index(667) end }')
        rec_res = self.harness.read_result()
        self.assertEqual(rec_res["status"], "executed")
        self.assertEqual(rec_res["before"]["faction"]["treasury"], 9000)
        self.assertEqual(rec_res["after"]["faction"]["treasury"], 8600)
        self.assertEqual(rec_res["before"]["character"]["unit_count"], 6)
        self.assertEqual(rec_res["after"]["character"]["unit_count"], 7)
        self.assertEqual(rec_res["after"]["character"]["stance"], "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER")

        build_cmd = sw_write.build_command(
            [
                {
                    "type": "construct_building",
                    "faction_key": "mk_fact_scotland",
                    "region_key": "att_reg_lusitania_pax_augusta",
                    "slot_index": 1,
                    "building_key": "mk_bld_ibekingdoms_agriculture_generic_1",
                }
            ],
            command_id="cmd-bld-1",
            turn_phase="FactionTurnEnd",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(build_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.fire_event("FactionTurnEnd", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')

        bld_res = self.harness.read_result()
        self.assertEqual(bld_res["status"], "executed")
        self.assertEqual(bld_res["before"]["slot"]["has_building"], False)
        self.assertEqual(bld_res["after"]["slot"]["has_building"], True)
        self.assertEqual(bld_res["after"]["slot"]["building_key"], "mk_bld_ibekingdoms_agriculture_generic_1")
        self.assertEqual(bld_res["after"]["faction"]["treasury"], 5500)

    def test_rejects_malformed_json_and_unknown_action(self) -> None:
        (self.tmp_dir / "command.json").write_text("{not valid json", encoding="utf-8")
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.assertEqual(self.harness.read_result()["status"], "rejected")

        (self.tmp_dir / "command.json").write_text(
            json.dumps({
                "command_id": "cmd-bad-action",
                "turn_phase": "immediate",
                "actions": [{"type": "arbitrary_lua_eval"}],
            }),
            encoding="utf-8",
        )
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        bad = self.harness.read_result()
        self.assertEqual(bad["command_id"], "cmd-bad-action")
        self.assertEqual(bad["status"], "rejected")

    def test_resolves_get_cm_and_ui_from_script_env(self) -> None:
        self.harness.lua.execute(
            """
            local saved_cm = cm
            local saved_find = find_uicomponent
            script_env = {
                get_cm = function() return saved_cm end,
                find_uicomponent = saved_find,
            }
            cm = nil
            get_cm = nil
            find_uicomponent = nil
            state_writer.timer_armed = false
            state_writer.on_first_tick()
            """
        )
        status = self.harness.mod.status()
        self.assertTrue(status["timer_armed"])
        cmd = sw_write.build_command(
            [{"type": "version"}],
            command_id="cmd-script-env-1",
            turn_phase="immediate",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertTrue(res["after"]["button_end_turn"]["found"])

    def test_version_fails_when_native_status_not_ok(self) -> None:
        self.harness.lua.execute(
            """
            STATE_WRITER_NATIVE_MOCK.version = function()
                return false, {
                    abi_version = "1.0",
                    engine_sha256_ok = false,
                    status = "prologue mismatch",
                }
            end
            state_writer.native = nil
            state_writer.native_status = nil
            """
        )
        cmd = sw_write.build_command(
            [{"type": "version"}],
            command_id="cmd-ver-fail",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "error")
        self.assertFalse(res["actions"][0]["ok"])
        self.assertIn("prologue mismatch", res["actions"][0]["message"])

    def test_restart_ignores_already_completed_command_on_disk(self) -> None:
        cmd = sw_write.build_command(
            [{"type": "move_to", "faction_key": "mk_fact_scotland", "character_cqi": 38, "x": 143, "y": 617}],
            command_id="cmd-done-before",
            turn_phase="FactionTurnStart",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_scotland"')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')
        self.assertEqual(self.harness.read_result()["status"], "executed")

        # Simulate reloading campaign / restarting Attila with stale command.json still on disk
        restarted = _MockLuaHarness(self.tmp_dir)
        restarted.fire_event("FirstTickAfterWorldCreated", "{}")
        ok_poll, reason = restarted.mod.poll()
        self.assertFalse(ok_poll)
        self.assertIn(reason, ("already_completed", "already_seen"))
        self.assertEqual(restarted.mod.status()["pending_count"], 0)

    def test_end_turn_clicks_only_when_safe_and_active(self) -> None:
        # Inactive button must refuse without clicking
        self.harness.lua.execute('_mock.button_end_turn.state = "inactive"')
        cmd_inactive = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-inactive", turn_phase="immediate")
        self.harness.write_cmd(cmd_inactive)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_inactive = self.harness.read_result()
        self.assertEqual(res_inactive["status"], "error")
        self.assertIn("current_state=inactive", res_inactive["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.end_turn_clicks"), 0)

        # Active button but blocking popup visible must refuse
        self.harness.lua.execute('_mock.button_end_turn.state = "active"; _mock.blocking_popups["dilemma"] = { visible = true }')
        cmd_popup = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-popup", turn_phase="immediate")
        self.harness.write_cmd(cmd_popup)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_popup = self.harness.read_result()
        self.assertEqual(res_popup["status"], "error")
        self.assertIn("blocking UI visible: dilemma", res_popup["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.end_turn_clicks"), 0)

        # Pending battle active must refuse
        self.harness.lua.execute('_mock.blocking_popups = {}; _mock.pending_battle_active = true')
        cmd_battle = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-battle", turn_phase="immediate")
        self.harness.write_cmd(cmd_battle)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_battle = self.harness.read_result()
        self.assertEqual(res_battle["status"], "error")
        self.assertIn("pending battle is active", res_battle["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.end_turn_clicks"), 0)

        # Non-player turn must refuse
        self.harness.lua.execute('_mock.pending_battle_active = false; _mock.is_player_turn = false')
        cmd_ai = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-ai", turn_phase="immediate")
        self.harness.write_cmd(cmd_ai)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_ai = self.harness.read_result()
        self.assertEqual(res_ai["status"], "error")
        self.assertIn("is_player_turn is false", res_ai["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.end_turn_clicks"), 0)

        # Safe active player turn must click via SimulateLClick
        self.harness.lua.execute('_mock.is_player_turn = true')
        cmd_ok = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-ok", turn_phase="immediate")
        self.harness.write_cmd(cmd_ok)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_ok = self.harness.read_result()
        self.assertEqual(res_ok["status"], "executed")
        self.assertTrue(res_ok["actions"][0]["ok"])
        self.assertTrue(res_ok["actions"][0]["return_value"]["clicked"])
        self.assertEqual(self.harness.lua.eval("_mock.end_turn_clicks"), 1)

    def test_callable_table_ui_component_and_root_panel_inspection(self) -> None:
        self.harness.lua.execute(
            """
            local ptr_map = {
                [101] = { Id = function() return "menu_bar" end, Visible = function() return true end, CurrentState = function() return "active" end, IsInteractive = function() return true end },
                [102] = { Id = function() return "events_dropdown" end, Visible = function() return true end, CurrentState = function() return "active" end, IsInteractive = function() return true end },
            }
            UIComponent = setmetatable({}, {
                __call = function(_, ptr) return ptr_map[ptr] end
            })
            cm.ui_root = function()
                return {
                    ChildCount = function() return 2 end,
                    Find = function(_, idxOrName)
                        if idxOrName == 0 then return 101 end
                        if idxOrName == 1 then return 102 end
                        return nil
                    end,
                }
            end
            """
        )
        cmd = sw_write.build_command([{"type": "version"}], command_id="cmd-ui-table-ctor", turn_phase="immediate")
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["command_id"], "cmd-ui-table-ctor")
        self.assertIn("events_dropdown", [p["id"] for p in res["after"]["visible_root_panels"]])
        self.assertNotIn("menu_bar", [p["id"] for p in res["after"]["visible_root_panels"]])

    def test_end_turn_confirm_warning_clicks_tick_only_when_sole_warning(self) -> None:
        self.harness.lua.execute(
            """
            _mock.tick_clicks = 0
            _mock.is_player_turn = true
            _mock.blocking_popups = {
                end_turn_warning = { visible = true },
                button_tick = { visible = true, state = "active" },
            }
            local orig_find = find_uicomponent
            find_uicomponent = function(parent, name)
                if name == "button_tick" and _mock.blocking_popups["button_tick"] then
                    return {
                        Id = function() return "button_tick" end,
                        CurrentState = function() return "active" end,
                        Visible = function() return true end,
                        IsInteractive = function() return true end,
                        SimulateLClick = function()
                            _mock.tick_clicks = _mock.tick_clicks + 1
                            return true
                        end,
                    }
                end
                return orig_find(parent, name)
            end
            """
        )
        # Default end_turn without confirm_warning still refuses
        cmd_no = sw_write.build_command([{"type": "end_turn"}], command_id="cmd-et-warn-no", turn_phase="immediate")
        self.harness.write_cmd(cmd_no)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_no = self.harness.read_result()
        self.assertEqual(res_no["status"], "error")
        self.assertEqual(self.harness.lua.eval("_mock.tick_clicks"), 0)

        # Explicit confirm_warning=true clicks button_tick when only end_turn_warning is visible
        cmd_yes = sw_write.build_command(
            [{"type": "end_turn", "confirm_warning": True}],
            command_id="cmd-et-warn-yes",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_yes)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_yes = self.harness.read_result()
        self.assertEqual(res_yes["status"], "executed")
        self.assertEqual(self.harness.lua.eval("_mock.tick_clicks"), 1)

        # If a dilemma is also visible alongside end_turn_warning, confirm_warning must STILL refuse
        self.harness.lua.execute('_mock.blocking_popups["dilemma"] = { visible = true }')
        cmd_both = sw_write.build_command(
            [{"type": "end_turn", "confirm_warning": True}],
            command_id="cmd-et-warn-both",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_both)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_both = self.harness.read_result()
        self.assertEqual(res_both["status"], "error")
        self.assertEqual(self.harness.lua.eval("_mock.tick_clicks"), 1)

    def test_garrison_character_movement_diplomacy_region_attack_and_inspect(self) -> None:
        # 1. Inspect Lindum & Scotland before AI turn
        cmd_insp = sw_write.build_command(
            [
                {"type": "inspect", "faction_key": "mk_fact_scotland", "region_key": "att_reg_britannia_inferior_lindum"},
                {"type": "force_diplomacy", "faction_key": "mk_fact_scotland", "target_faction_key": "mk_fact_england", "diplomacy": "peace", "can_offer": False, "can_accept": False},
                {"type": "disable_movement_for_faction", "faction_key": "mk_fact_scotland"},
            ],
            command_id="cmd-insp-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_insp)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_insp = self.harness.read_result()
        self.assertEqual(res_insp["status"], "executed")
        rv = res_insp["actions"][0]["return_value"]
        self.assertEqual(rv["region"]["defender_cqi"], 471)
        self.assertEqual(rv["region"]["owner"], "mk_fact_england")
        self.assertEqual(rv["characters"][0]["cqi"], 38)
        self.assertTrue(rv["characters"][0]["in_settlement"])
        self.assertTrue(self.harness.lua.eval("_mock.movement_disabled.mk_fact_scotland"))

        # 2. On FactionBeginTurnPhaseNormal for Scotland: leave_garrison, move with character-only enable, then attack Lindum by target_region_key
        cmd_act = sw_write.build_command(
            [
                {"type": "leave_garrison", "faction_key": "mk_fact_scotland", "character_cqi": 38, "x": 144, "y": 600, "enable_faction_movement": False},
                {"type": "move_to", "faction_key": "mk_fact_scotland", "character_cqi": 38, "x": 146, "y": 592, "queued": True, "enable_faction_movement": False},
                {"type": "attack", "faction_key": "mk_fact_scotland", "character_cqi": 38, "target_region_key": "att_reg_britannia_inferior_lindum", "queued": True, "enable_faction_movement": False, "re_disable_character_movement": True},
            ],
            command_id="cmd-ai-city-atk",
            turn_phase="FactionBeginTurnPhaseNormal",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(cmd_act)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.assertEqual(self.harness.read_result()["status"], "queued")

        self.harness.lua.execute('_mock.active_turn_faction = "mk_fact_scotland"; _mock.is_player_turn = false')
        self.harness.fire_event("FactionBeginTurnPhaseNormal", '{ faction = function() return cm:model():world():faction_by_key("mk_fact_scotland") end }')
        res_act = self.harness.read_result()
        self.assertEqual(res_act["status"], "executed")
        self.assertFalse(res_act["actions"][0]["after"]["character"]["in_settlement"])
        self.assertEqual(res_act["actions"][1]["after"]["character"]["x"], 146)
        self.assertEqual(self.harness.lua.eval("_mock.last_attack.target"), 471)
        self.assertTrue(self.harness.lua.eval("_mock.movement_disabled.mk_fact_scotland"))
        self.assertTrue(self.harness.lua.eval("_mock.char_movement_disabled[38]"))

        # 3. CharacterTurnEnd join_garrison and re-enable faction movement
        cmd_end = sw_write.build_command(
            [
                {"type": "join_garrison", "faction_key": "mk_fact_scotland", "character_cqi": 38, "region_key": "att_reg_lusitania_pax_augusta"},
                {"type": "enable_movement_for_faction", "faction_key": "mk_fact_scotland"},
            ],
            command_id="cmd-cte-1",
            turn_phase="CharacterTurnEnd",
            faction_key="mk_fact_scotland",
            character_cqi=38,
        )
        self.harness.write_cmd(cmd_end)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.fire_event("CharacterTurnEnd", '{ character = function() return cm:model():character_for_command_queue_index(38) end }')
        res_end = self.harness.read_result()
        self.assertEqual(res_end["status"], "executed")
        self.assertTrue(res_end["actions"][0]["after"]["character"]["in_settlement"])
        self.assertFalse(self.harness.lua.eval("_mock.movement_disabled.mk_fact_scotland"))

    def test_faction_about_to_end_turn_and_disable_force_end_turn(self) -> None:
        self.harness.lua.execute(
            """
            _mock.disable_end_turn_val = nil
            _mock.force_end_turn_val = nil
            cm.disable_end_turn = function(_, flag) _mock.disable_end_turn_val = flag end
            cm.end_turn = function(_, flag) _mock.force_end_turn_val = flag end
            """
        )
        cmd = sw_write.build_command(
            [
                {"type": "disable_end_turn", "disable": True},
                {"type": "force_end_turn", "force": True},
            ],
            command_id="cmd-about-end-1",
            turn_phase="FactionAboutToEndTurn",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        queued = self.harness.read_result()
        self.assertEqual(queued["status"], "queued")

        self.harness.fire_event(
            "FactionAboutToEndTurn",
            '{ faction = function() return { is_null_interface = function() return false end, name = function() return "mk_fact_scotland" end } end }',
        )
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertEqual(res["trigger_event"], "FactionAboutToEndTurn")
        self.assertTrue(res["actions"][0]["ok"])
        self.assertTrue(res["actions"][1]["ok"])
        self.assertEqual(self.harness.lua.eval("_mock.disable_end_turn_val"), True)
        self.assertEqual(self.harness.lua.eval("_mock.force_end_turn_val"), True)

    def test_clear_pending_action(self) -> None:
        cmd1 = sw_write.build_command(
            [{"type": "disable_end_turn", "disable": True}],
            command_id="cmd-pend-1",
            turn_phase="FactionTurnStart",
            faction_key="mk_fact_scotland",
        )
        cmd2 = sw_write.build_command(
            [{"type": "disable_end_turn", "disable": True}],
            command_id="cmd-pend-2",
            turn_phase="FactionTurnStart",
            faction_key="mk_fact_wales",
        )
        self.harness.write_cmd(cmd1)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.write_cmd(cmd2)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.assertEqual(self.harness.lua.eval("#_G.state_writer.pending"), 2)

        clr = sw_write.build_command(
            [{"type": "clear_pending", "target_command_id": "cmd-pend-1"}],
            command_id="cmd-clr-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(clr)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertEqual(res["actions"][0]["return_value"], {"cleared": 1, "remaining": 1})
        self.assertEqual(self.harness.lua.eval("#_G.state_writer.pending"), 1)
        self.assertEqual(self.harness.lua.eval("_G.state_writer.pending[1].command_id"), "cmd-pend-2")

    def test_force_diplomacy_all_and_respond_diplomacy_ui(self) -> None:
        self.harness.lua.execute(
            """
            _mock.fd_calls = {}
            cm.force_diplomacy = function(_, f1, f2, dip, offer, accept)
                table.insert(_mock.fd_calls, { f1 = f1, f2 = f2, dip = dip, offer = offer, accept = accept })
                return true
            end
            _mock.clicked = {}
            local function make_btn(id, visible, interactive, state)
                return {
                    Id = function() return id end,
                    Visible = function() return visible end,
                    IsInteractive = function() return interactive end,
                    CurrentState = function() return state end,
                    ChildCount = function() return 0 end,
                    Find = function() return nil end,
                    SimulateLClick = function() table.insert(_mock.clicked, id); return true end,
                }
            end
            local ally_decline = make_btn("decline_button", true, true, "normal")
            local ally_join = make_btn("button_join_defender", true, true, "normal")
            local ally_parent = {
                Id = function() return "button_parent" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 0 end,
                Find = function(_, name)
                    if name == "button_join_defender" then return ally_join end
                    if name == "decline_button" then return ally_decline end
                    return nil
                end,
            }
            _mock.ally_visible = true
            _mock.dip_visible = false
            local ally_panel = {
                Id = function() return "ally_attacked" end,
                Visible = function() return _mock.ally_visible end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 0 end,
                Find = function(_, name)
                    if name == "button_parent" then return ally_parent end
                    return nil
                end,
            }
            local dip_accept = make_btn("button_accept", true, true, "active")
            local dip_cancel = make_btn("button_cancel", true, true, "active")
            local dip_offers_list = {
                Id = function() return "offers_list_panel" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 0 end,
                Find = function(_, name)
                    if name == "button_accept" then return dip_accept end
                    if name == "button_cancel" then return dip_cancel end
                    return nil
                end,
            }
            local dip_offers = {
                Id = function() return "offers_panel" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 0 end,
                Find = function(_, name)
                    if name == "offers_list_panel" then return dip_offers_list end
                    return nil
                end,
            }
            local dip_panel = {
                Id = function() return "diplomacy_dropdown" end,
                Visible = function() return _mock.dip_visible end,
                IsInteractive = function() return false end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 0 end,
                Find = function(_, name)
                    if name == "offers_panel" then return dip_offers end
                    return nil
                end,
            }
            local orig_find = _G.find_uicomponent
            _G.find_uicomponent = function(root, name)
                if name == "ally_attacked" then return ally_panel end
                if name == "diplomacy_dropdown" then return dip_panel end
                if type(root) == "table" and type(root.Find) == "function" then
                    return root:Find(name, true)
                end
                return orig_find(root, name)
            end
            """
        )

        # 1. force_diplomacy target_faction_key='all', bidirectional=True
        cmd_fd = sw_write.build_command(
            [{
                "type": "force_diplomacy",
                "faction_key": "mk_fact_scotland",
                "target_faction_key": "all",
                "diplomacy": "all",
                "can_offer": False,
                "can_accept": False,
                "bidirectional": True,
            }],
            command_id="cmd-fd-all",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_fd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_fd = self.harness.read_result()
        self.assertEqual(res_fd["status"], "executed")
        self.assertEqual(res_fd["actions"][0]["return_value"]["applied"], 2)
        self.assertEqual(res_fd["actions"][0]["return_value"]["types_count"], 31)
        self.assertEqual(self.harness.lua.eval("#_mock.fd_calls"), 124)

        # 2. respond_diplomacy on ally_attacked (accept -> button_join_defender)
        cmd_ally = sw_write.build_command(
            [{"type": "respond_diplomacy", "choice": "accept"}],
            command_id="cmd-resp-ally",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_ally)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_ally = self.harness.read_result()
        self.assertEqual(res_ally["status"], "executed")
        self.assertEqual(res_ally["actions"][0]["return_value"]["panel"], "ally_attacked")
        self.assertEqual(self.harness.lua.eval("_mock.clicked[1]"), "button_join_defender")

        # 3. respond_diplomacy on diplomacy_dropdown (decline -> button_cancel)
        self.harness.lua.execute("_mock.ally_visible = false; _mock.dip_visible = true")
        cmd_dip = sw_write.build_command(
            [{"type": "respond_diplomacy", "choice": "decline"}],
            command_id="cmd-resp-dip",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_dip)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_dip = self.harness.read_result()
        self.assertEqual(res_dip["status"], "executed")
        self.assertEqual(res_dip["actions"][0]["return_value"]["panel"], "diplomacy_dropdown")
        self.assertEqual(self.harness.lua.eval("_mock.clicked[2]"), "button_cancel")

    def test_extended_diplomacy_and_native_hook_actions(self) -> None:
        cmd = sw_write.build_command(
            [
                {"type": "force_make_trade_agreement", "faction_key": "mk_fact_scotland", "target_faction_key": "mk_fact_england"},
                {"type": "force_break_non_aggression_pact", "faction_key": "mk_fact_scotland", "target_faction_key": "mk_fact_england"},
                {"type": "enable_diplomacy_hook", "faction_key": "mk_fact_scotland"},
                {"type": "propose_deal", "faction_key": "mk_fact_scotland", "target_faction_key": "mk_fact_england", "actions": "non_aggression_pact", "offer_gold": 500},
                {"type": "query_treaty", "faction_key": "mk_fact_scotland", "target_faction_key": "mk_fact_england"},
                {"type": "query_treaty", "faction_key": "mk_fact_scotland", "target_faction_key": "all"},
                {"type": "pop_incoming_offers"},
                {"type": "disable_diplomacy_hook"},
            ],
            command_id="cmd-ext-dip-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertEqual(len(res["actions"]), 8)
        self.assertEqual(res["actions"][3]["return_value"]["accepted"], True)
        self.assertEqual(res["actions"][4]["return_value"]["parsed"]["nap"], 1)
        self.assertEqual(res["actions"][5]["return_value"]["non_aggression_pacts_with"], ["mk_fact_england"])
        self.assertEqual(res["actions"][6]["return_value"][0]["proposer"], "mk_fact_england")

    def test_early_deals_require_matching_held_turn_and_nonhuman_target(self) -> None:
        self.harness.lua.execute('_mock.is_player_turn = false')
        self.harness.mod["active_faction"] = "mk_fact_scotland"
        self.harness.mod["active_phase"] = "FactionAboutToEndTurn"
        base = {"type": "propose_deal", "actions": ["military_access"], "faction_key": "mk_fact_scotland",
                "target_faction_key": "mk_fact_aragon", "expected_held_turn": 4}
        for index, (action, error) in enumerate((
            (base, None),
            ({**base, "expected_held_turn": 5}, "held faction or turn changed"),
            ({**base, "faction_key": "mk_fact_aragon"}, "held faction or turn changed"),
            ({**base, "target_faction_key": "mk_fact_england"}, "non-human target"),
        )):
            with self.subTest(action=action):
                self.harness.write_cmd(sw_write.build_command(
                    [action], command_id=f"cmd-early-dip-{index}", turn_phase="immediate",
                ))
                self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
                result = self.harness.read_result()["actions"][0]
                self.assertEqual(result["ok"], error is None)
                if error is not None:
                    self.assertIn(error, result["message"])

    def test_respond_battle_autoresolve_panel_and_subpanel_diplomacy(self) -> None:
        self.harness.lua.execute(
            """
            _mock.ui_clicks = {}
            _mock.ar_visible = false
            local function make_btn(bid, is_vis, py)
                return {
                    Id = function() return bid end,
                    Visible = function() return is_vis end,
                    IsInteractive = function() return true end,
                    CurrentState = function() return "active" end,
                    Position = function() return 800, py or 900 end,
                    Bounds = function() return 50, 50 end,
                    SimulateLClick = function() table.insert(_mock.ui_clicks, bid) return true end,
                    ChildCount = function() return 0 end,
                    Find = function() return nil end,
                }
            end
            _mock.make_btn = make_btn
            local btn_ar = make_btn("button_autoresolve", true, 1000)
            local btn_bal = make_btn("button_balanced", true, 980)
            local btn_war_ok = make_btn("button_ok_war_declared", true, 900)
            local war_declared = {
                Id = function() return "war_declared" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name)
                    if name == "button_ok_war_declared" or name == 0 then return btn_war_ok end
                    return nil
                end,
            }
            local ar_panel = {
                Id = function() return "autoresolve_panel" end,
                Visible = function() return _mock.ar_visible end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, idx_or_name)
                    if idx_or_name == "button_balanced" or idx_or_name == 0 then return btn_bal end
                    return nil
                end,
            }
            local bsa = {
                Id = function() return "button_set_attack" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, idx_or_name)
                    if idx_or_name == "button_autoresolve" or idx_or_name == 0 then return btn_ar end
                    return nil
                end,
            }
            local pb = {
                Id = function() return "popup_pre_battle" end,
                Visible = function() return _mock.pb_visible == true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 2 end,
                Find = function(_, name)
                    if name == "autoresolve_panel" or name == 0 then return ar_panel end
                    if name == "button_set_attack" or name == 1 then return bsa end
                    return nil
                end,
            }
            local sp = {
                Id = function() return "subpanel_group" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name)
                    if name == "war_declared" or name == 0 then return war_declared end
                    return nil
                end,
            }
            local dip = {
                Id = function() return "diplomacy_dropdown" end,
                Visible = function() return _mock.dip2_visible == true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name)
                    if name == "subpanel_group" then return sp end
                    return nil
                end,
            }
            _mock.pb_visible = true
            _mock.dip2_visible = false
            _G.find_uicomponent = function(root, name)
                if name == "popup_pre_battle" then return pb end
                if name == "diplomacy_dropdown" then return dip end
                if type(root) == "table" and type(root.Find) == "function" then
                    return root:Find(name)
                end
                return nil
            end
            """
        )

        # Stage 1: button_autoresolve clicked when autoresolve_panel not yet visible
        c1 = sw_write.build_command([{"type": "respond_battle", "choice": "autoresolve"}], command_id="cmd-ar-1", turn_phase="immediate")
        self.harness.write_cmd(c1)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r1 = self.harness.read_result()
        self.assertEqual(r1["actions"][0]["return_value"]["button"]["id"], "button_autoresolve")

        # Stage 2: autoresolve_panel visible -> clicks button_balanced even if button_autoresolve exists
        self.harness.lua.execute("_mock.ar_visible = true")
        c2 = sw_write.build_command([{"type": "respond_battle", "choice": "autoresolve"}], command_id="cmd-ar-2", turn_phase="immediate")
        self.harness.write_cmd(c2)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r2 = self.harness.read_result()
        self.assertEqual(r2["actions"][0]["return_value"]["button"]["id"], "button_balanced")

        # Stage 3: subpanel_group -> war_declared clicks button_ok_war_declared even on decline
        self.harness.lua.execute("_mock.pb_visible = false; _mock.dip2_visible = true")
        c3 = sw_write.build_command([{"type": "respond_diplomacy", "choice": "decline"}], command_id="cmd-sp-1", turn_phase="immediate")
        self.harness.write_cmd(c3)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r3 = self.harness.read_result()
        self.assertEqual(r3["actions"][0]["return_value"]["button"]["id"], "button_ok_war_declared")

        # Stage 4: popup_battle_results on Defeat picks button_set_lose before button_set_win and rotates on attempt
        self.harness.lua.execute(
            """
            _mock.dip2_visible = false
            local btn_rel = _mock.make_btn("button_release", true, 900)
            local btn_ok = _mock.make_btn("button_ok", true, 900)
            local bs_win = {
                Id = function() return "button_set_win" end,
                Visible = function() return true end,
                IsInteractive = function() return false end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, idx) if idx == 0 then return btn_rel end return nil end,
            }
            local bs_lose = {
                Id = function() return "button_set_lose" end,
                Visible = function() return true end,
                IsInteractive = function() return false end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, idx) if idx == 0 then return btn_ok end return nil end,
            }
            local tx_br = {
                Id = function() return "tx_battle_results" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "Defeat" end,
                ChildCount = function() return 0 end,
                Find = function() return nil end,
            }
            local br_panel = {
                Id = function() return "battle_results" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 3 end,
                Find = function(_, name)
                    if name == "tx_battle_results" or name == 0 then return tx_br end
                    if name == "button_set_win" or name == 1 then return bs_win end
                    if name == "button_set_lose" or name == 2 then return bs_lose end
                    return nil
                end,
            }
            local pbr = {
                Id = function() return "popup_battle_results" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name)
                    if name == "battle_results" or name == 0 then return br_panel end
                    return nil
                end,
            }
            _G.find_uicomponent = function(root, name)
                if name == "popup_battle_results" then return pbr end
                if type(root) == "table" and type(root.Find) == "function" then
                    return root:Find(name)
                end
                return nil
            end
            """
        )
        c4 = sw_write.build_command([{"type": "respond_battle", "choice": "autoresolve", "attempt": 1}], command_id="cmd-pbr-1", turn_phase="immediate")
        self.harness.write_cmd(c4)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r4 = self.harness.read_result()
        self.assertEqual(r4["actions"][0]["return_value"]["button"]["id"], "button_ok")

        c5 = sw_write.build_command([{"type": "respond_battle", "choice": "autoresolve", "attempt": 2}], command_id="cmd-pbr-2", turn_phase="immediate")
        self.harness.write_cmd(c5)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r5 = self.harness.read_result()
        self.assertEqual(r5["actions"][0]["return_value"]["button"]["id"], "button_release")

    def test_siege_native_actions_and_continue_siege_ui(self) -> None:
        cmd = sw_write.build_command(
            [
                {"type": "probe_siege", "character_cqi": 38},
                {"type": "build_siege_equipment", "character_cqi": 38, "item_key": "auto"},
                {"type": "maintain_siege", "character_cqi": 38},
                {"type": "initiate_siege_assault", "character_cqi": 38},
            ],
            command_id="cmd-siege-nat-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertEqual([a["ok"] for a in res["actions"]], [True, True, True, True])
        self.assertEqual(res["actions"][0]["return_value"]["has_siege"], True)
        self.assertEqual(res["actions"][1]["return_value"]["added_count"], 1)
        self.assertEqual(res["actions"][2]["return_value"]["after_state"], 12)
        self.assertTrue(res["actions"][3]["return_value"]["assault_initiated"])

        # continue_siege choice on popup_pre_battle picks button_continue_siege over button_autoresolve
        self.harness.lua.execute(
            """
            local function mk_btn(id, active, y_pos)
                return {
                    Id = function() return id end,
                    Visible = function() return true end,
                    IsInteractive = function() return active end,
                    CurrentState = function() return active and "active" or "inactive" end,
                    Position = function() return 400, y_pos end,
                    Dimensions = function() return 80, 40 end,
                    ChildCount = function() return 0 end,
                    Find = function() return nil end,
                    SimulateLClick = function() return true end,
                }
            end
            local btn_ar = mk_btn("button_autoresolve", true, 900)
            local btn_cs = mk_btn("button_continue_siege", true, 920)
            local bsa = {
                Id = function() return "button_set_attack" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name) if name == "button_autoresolve" or name == 0 then return btn_ar end return nil end,
            }
            local bss = {
                Id = function() return "button_set_siege" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 1 end,
                Find = function(_, name) if name == "button_continue_siege" or name == 0 then return btn_cs end return nil end,
            }
            local pb = {
                Id = function() return "popup_pre_battle" end,
                Visible = function() return true end,
                IsInteractive = function() return true end,
                CurrentState = function() return "NewState" end,
                ChildCount = function() return 2 end,
                Find = function(_, name)
                    if name == "button_set_attack" or name == 0 then return bsa end
                    if name == "button_set_siege" or name == 1 then return bss end
                    return nil
                end,
            }
            _G.find_uicomponent = function(root, name)
                if name == "popup_pre_battle" then return pb end
                if type(root) == "table" and type(root.Find) == "function" then
                    return root:Find(name)
                end
                return nil
            end
            """
        )
        c_cs = sw_write.build_command(
            [{"type": "respond_battle", "choice": "continue_siege"}],
            command_id="cmd-cs-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(c_cs)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        r_cs = self.harness.read_result()
        self.assertEqual(r_cs["status"], "executed")
        self.assertEqual(r_cs["actions"][0]["return_value"]["button"]["id"], "button_continue_siege")

    def test_force_management_native_actions_and_naval_garrison(self) -> None:
        self.harness.lua.execute(
            """
            _mock.active_turn_faction = "mk_fact_scotland"
            _mock.movement_disabled.mk_fact_scotland = false
            _mock.wars["mk_fact_scotland->mk_fact_england"] = true
            _mock.characters[38].movement_percent = 0
            _mock.characters[41] = {
                cqi = 41, faction = "mk_fact_scotland", x = 143, y = 617,
                movement_percent = 0, movement_per_turn = 3000,
                in_settlement = false, force_cqi = 13, stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 4,
            }
            _mock.characters[990] = {
                cqi = 990, faction = "mk_fact_england", x = 148, y = 588,
                movement_percent = 0, movement_per_turn = 2880, in_settlement = false,
                force_cqi = 199, stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 3,
            }
            _mock.regions.att_reg_britannia_inferior_lindum.naval_defender_cqi = 990
            """
        )
        cmd = sw_write.build_command(
            [
                {"type": "probe_force_management", "faction_key": "mk_fact_scotland"},
                {"type": "raise_army", "faction_key": "mk_fact_scotland", "region_key": "att_reg_lusitania_pax_augusta", "candidate_index": 0},
                {"type": "appoint_general", "character_cqi": 38, "candidate_index": 0},
                {"type": "disband_unit", "character_cqi": 38, "unit_indices": [1]},
                {"type": "merge_units", "character_cqi": 38, "unit_keys": ["mk_sco_t1_highlanders", "mk_sco_t1_highlanders"]},
                {"type": "transfer_units", "character_cqi": 38, "target_character_cqi": 41, "unit_cqis": [3801]},
                {"type": "attack", "faction_key": "mk_fact_scotland", "character_cqi": 38, "target_region_key": "att_reg_britannia_inferior_lindum", "prefer_naval_garrison": True, "queued": True},
            ],
            command_id="cmd-fm-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertEqual([a["ok"] for a in res["actions"]], [True, True, True, True, True, True, True])
        self.assertEqual(res["actions"][0]["return_value"]["army_cap"], 4)
        self.assertEqual(res["actions"][1]["return_value"]["character_cqi"], 777)
        self.assertEqual(res["actions"][1]["return_value"]["cand"], "index:0")
        self.assertEqual(res["actions"][2]["return_value"]["character_cqi"], 888)
        self.assertEqual(res["actions"][3]["return_value"]["disbanded"], 1)
        self.assertEqual(res["actions"][4]["return_value"]["merged_cards"], 1)
        self.assertEqual(res["actions"][5]["return_value"]["transferred"], 1)
        self.assertIn("character_cqi:990", res["actions"][6]["message"])

    def test_probe_terrain_map_native_action(self) -> None:
        cmd = sw_write.build_command(
            [{"type": "probe_terrain_map", "output_path": str(self.tmp_dir / "map.twmap")}],
            command_id="cmd-terr-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        act = res["actions"][0]
        self.assertTrue(act["ok"])
        self.assertEqual(act["return_value"]["width"], 64)
        self.assertEqual(act["return_value"]["height"], 32)
        self.assertEqual(act["return_value"]["landbridges"], 2)
        self.assertEqual(act["return_value"]["sample_landbridges"], [[10, 12], [11, 12]])

    def test_attack_undefended_settlement_falls_back_to_move_to(self) -> None:
        self.harness.lua.execute(
            """
            _mock.active_turn_faction = "mk_fact_scotland"
            _mock.is_player_turn = false
            _mock.regions["att_reg_empty_pisa"] = {
                name = "att_reg_empty_pisa",
                owner = "mk_fact_trier",
                defender_cqi = nil,
                naval_defender_cqi = nil,
                under_siege = false,
                settlement_x = 297,
                settlement_y = 408,
            }
            """
        )
        cmd = sw_write.build_command(
            [{"type": "attack", "faction_key": "mk_fact_scotland", "character_cqi": 38, "target_region_key": "att_reg_empty_pisa", "queued": True}],
            command_id="cmd-empty-city-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        act = res["actions"][0]
        self.assertTrue(act["ok"])
        self.assertIn("undefended_settlement_move_to=297,408", act["message"])
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].x"), 297)
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].y"), 408)

    def test_restore_stolen_cai_muster_in_prepare_briefing(self) -> None:
        # Attila reports full movement as 0 and exhausted movement as 100.
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            _mock.characters[38].movement_percent = 0
            cm.replenish_action_points = function(_, lookup)
                assert(lookup == "character_cqi:38")
                _mock.characters[38].movement_percent = 0
            end
            """
        )
        hold_cmd = sw_write.build_command(
            [{"type": "disable_movement_for_faction", "faction_key": "mk_fact_scotland"}],
            command_id="cmd-muster-guard-start",
            turn_phase="FactionTurnStart",
            faction_key="mk_fact_scotland",
        )
        self.harness.write_cmd(hold_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.fire_event("FactionTurnStart", '{ faction = function() return { name = function() return "mk_fact_scotland" end } end }')

        # Native CAI flips the army into MUSTER and consumes its action points.
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
            _mock.characters[38].movement_percent = 100
            """
        )
        prep_cmd = sw_write.build_command(
            [{"type": "version"}],
            command_id="cmd-muster-guard-prep",
            turn_phase="FactionAboutToEndTurn",
            faction_key="mk_fact_scotland",
            prepare_briefing={"dump_state": False, "query_treaty": False, "probe_force_management": False, "probe_forces": False, "probe_siege_regions": False, "pop_incoming_offers": False},
        )
        self.harness.write_cmd(prep_cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.fire_event("FactionAboutToEndTurn", '{ faction = function() return { name = function() return "mk_fact_scotland" end } end }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        restored = (res.get("prepared") or {}).get("restored_cai_muster") or []
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["cqi"], 38)
        self.assertEqual(restored[0]["start_mp"], 100)
        self.assertEqual(restored[0]["mp_before"], 0)
        self.assertEqual(restored[0]["mp_after"], 100)
        self.assertEqual(restored[0]["after_stance"], "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")
        audit = res["prepared"]["muster_guard_audit"]
        self.assertTrue(audit["start_snapshot_present"])
        self.assertGreaterEqual(audit["eligible_armies"], 1)
        self.assertEqual(audit["qualifying_flips"], 1)
        self.assertEqual(audit["restored_with_movement"], 1)
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].stance"), "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].movement_percent"), 0)

    def test_muster_and_raid_to_default_restore_ap_unless_acted_this_turn(self) -> None:
        # Army starts the turn in MUSTER (finished recruiting last turn) with 0% MP left (movement_percent=100 spent).
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
            _mock.characters[38].movement_percent = 100
            cm.replenish_action_points = function(_, lookup)
                _mock.characters[38].movement_percent = 0
            end
            """
        )
        cmd1 = sw_write.build_command(
            [{
                "type": "force_character_force_into_stance",
                "faction_key": "mk_fact_scotland",
                "character_cqi": 38,
                "stance_key": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
            }],
            command_id="cmd-muster-exit-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd1)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res1 = self.harness.read_result()
        self.assertEqual(res1["status"], "executed")
        self.assertIn("ap_restored=true", res1["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].stance"), "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].movement_percent"), 0)

        # If the army recruits THIS turn and then tries to switch MUSTER -> DEFAULT on the same turn,
        # AP must NOT be restored (prevents infinite-MP exploit).
        cmd_rec = sw_write.build_command(
            [{
                "type": "recruit_unit",
                "faction_key": "mk_fact_scotland",
                "character_cqi": 38,
                "unit_key": "mk_sco_t1_pikemen",
            }],
            command_id="cmd-muster-rec-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_rec)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
            _mock.characters[38].movement_percent = 100
            """
        )
        cmd2 = sw_write.build_command(
            [{
                "type": "force_character_force_into_stance",
                "faction_key": "mk_fact_scotland",
                "character_cqi": 38,
                "stance_key": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
            }],
            command_id="cmd-muster-exit-2",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd2)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res2 = self.harness.read_result()
        self.assertEqual(res2["status"], "executed")
        self.assertNotIn("ap_restored=true", res2["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].movement_percent"), 100)

    def test_disband_army_lua_guards_and_kill_character(self) -> None:
        self.harness.lua.execute(
            """
            _mock.killed = {}
            cm.kill_character = function(_, lookup, kill_army, through_action)
                table.insert(_mock.killed, { lookup = lookup, kill_army = kill_army, through_action = through_action })
                return true
            end
            _mock.characters[38].unit_count = 1
            _mock.characters[99] = {
                cqi = 99, faction = "mk_fact_scotland", force_cqi = 990,
                x = 120, y = 630, unit_count = 10, upkeep = 1500,
                stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT",
                movement_percent = 0, in_settlement = false, is_besieging = false,
            }
            """
        )
        # 1. Refuses army with > 2 units (cqi 99 has 10 units)
        cmd_big = sw_write.build_command(
            [{"type": "disband_army", "faction_key": "mk_fact_scotland", "character_cqi": 99}],
            command_id="cmd-disband-big",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_big)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_big = self.harness.read_result()
        self.assertEqual(res_big["status"], "error")
        self.assertIn("max 2", res_big["actions"][0]["message"])

        # 2. Disbands 1-unit non-leader shell army (cqi 38) via cm:kill_character(lookup, true, false)
        cmd_ok = sw_write.build_command(
            [{"type": "disband_army", "faction_key": "mk_fact_scotland", "character_cqi": 38}],
            command_id="cmd-disband-ok",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_ok)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_ok = self.harness.read_result()
        self.assertEqual(res_ok["status"], "executed")
        self.assertIn("disbanded army cqi=38", res_ok["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("#_mock.killed"), 1)
        self.assertTrue(self.harness.lua.eval("_mock.killed[1].kill_army"))
        self.assertFalse(self.harness.lua.eval("_mock.killed[1].through_action"))

    def test_faction_level_maintain_siege_resolves_besieging_army(self) -> None:
        self.harness.lua.execute(
            """
            _mock.characters[38].is_besieging = true
            STATE_WRITER_NATIVE_MOCK.maintain_siege = function(_model, ch_obj)
                return true, '{"maintained":true,"after_state":12,"cqi":' .. tostring(ch_obj:cqi()) .. '}'
            end
            """
        )
        cmd = sw_write.build_command(
            [{"type": "maintain_siege", "faction_key": "mk_fact_scotland", "only_if_besieging": True}],
            command_id="cmd-ms-fac-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res = self.harness.read_result()
        self.assertEqual(res["status"], "executed")
        self.assertTrue(res["actions"][0]["ok"])
        self.assertIn("maintained=true", res["actions"][0]["message"])

    def test_same_turn_raid_exploit_blocked_failed_recruit_restores_and_muster_guard_oneshot(self) -> None:
        # 1. Flipping DEFAULT -> RAIDING -> DEFAULT in the SAME turn must NOT restore AP.
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            _mock.characters[38].movement_percent = 50
            cm.replenish_action_points = function(_, lookup)
                _mock.characters[38].movement_percent = 0
            end
            """
        )
        cmd_raid = sw_write.build_command(
            [{"type": "force_character_force_into_stance", "faction_key": "mk_fact_scotland", "character_cqi": 38, "stance_key": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID"}],
            command_id="cmd-raid-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_raid)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.harness.lua.execute('_mock.characters[38].movement_percent = 100')
        cmd_back = sw_write.build_command(
            [{"type": "force_character_force_into_stance", "faction_key": "mk_fact_scotland", "character_cqi": 38, "stance_key": "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"}],
            command_id="cmd-raid-back-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_back)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_back = self.harness.read_result()
        self.assertNotIn("ap_restored=true", res_back["actions"][0]["message"])
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].movement_percent"), 100)

        # 2. Failed recruit_unit restores prior DEFAULT stance instead of stranding army in MUSTER.
        self.harness.lua.execute(
            """
            _mock.turn_number = 2
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            _mock.characters[38].movement_percent = 0
            STATE_WRITER_NATIVE_MOCK.recruit_unit = function()
                return false, "unit not in pool"
            end
            """
        )
        cmd_fail_rec = sw_write.build_command(
            [{"type": "recruit_unit", "faction_key": "mk_fact_scotland", "character_cqi": 38, "unit_key": "bad_unit"}],
            command_id="cmd-rec-fail-1",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_fail_rec)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        res_fail = self.harness.read_result()
        self.assertFalse(res_fail["actions"][0]["ok"])
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].stance"), "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")

        # 3. restore_stolen_cai_muster is one-shot per turn so a second prepare_briefing cannot undo deliberate mid-turn MUSTER.
        self.harness.lua.execute(
            """
            _mock.turn_number = 3
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
            _mock.characters[38].movement_percent = 0
            """
        )
        cmd_lock = sw_write.build_command(
            [{"type": "disable_movement_for_faction", "faction_key": "mk_fact_scotland"}],
            command_id="cmd-oneshot-lock",
            turn_phase="immediate",
        )
        self.harness.write_cmd(cmd_lock)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        cmd_prep1 = sw_write.build_command(
            [{"type": "version"}],
            command_id="cmd-oneshot-prep1",
            turn_phase="immediate",
            prepare_briefing={"faction_key": "mk_fact_scotland", "dump_state": False, "query_treaty": False, "probe_force_management": False, "probe_forces": False},
        )
        self.harness.write_cmd(cmd_prep1)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        # Now LLM deliberately switches to MUSTER mid-turn
        self.harness.lua.execute(
            """
            _mock.characters[38].stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
            _mock.characters[38].movement_percent = 100
            """
        )
        cmd_prep2 = sw_write.build_command(
            [{"type": "version"}],
            command_id="cmd-oneshot-prep2",
            turn_phase="immediate",
            prepare_briefing={"faction_key": "mk_fact_scotland", "dump_state": False, "query_treaty": False, "probe_force_management": False, "probe_forces": False},
        )
        self.harness.write_cmd(cmd_prep2)
        self.harness.fire_event("TimeTrigger", '{ string = "state_writer_poll" }')
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].stance"), "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER")
        self.assertEqual(self.harness.lua.eval("_mock.characters[38].movement_percent"), 100)


class TestWritePresetsAndWaiter(unittest.TestCase):
    def _sample_state(self) -> dict:
        return {
            "db_buildings": {
                "mk_bld_agri_1": {"chain": "mk_bch_agri", "level": 0, "create_cost": 1500, "create_time": 1},
                "mk_bld_agri_2": {"chain": "mk_bch_agri", "level": 1, "create_cost": 3000, "create_time": 2},
            },
            "db_units": {
                "mk_sco_t1_pikemen": {"recruitment_cost": 400, "create_time": 1, "upkeep_cost": 100},
            },
            "factions": [
                {"key": "mk_fact_england", "is_human": True, "treasury": 5000, "regions": [], "characters": [], "forces": []},
                {
                    "key": "mk_fact_scotland",
                    "is_human": False,
                    "treasury": 6000,
                    "at_war_with": ["mk_fact_england_ai_rival"],
                    "regions": ["att_reg_edinburgh"],
                    "characters": [
                        {
                            "cqi": 38, "is_general": True, "is_colonel": False, "force_cqi": 10,
                            "x": 140, "y": 610, "region": "att_reg_edinburgh", "is_besieging": False,
                        }
                    ],
                    "forces": [
                        {
                            "force_cqi": 10, "is_army": True, "is_navy": False, "is_garrison": False,
                            "units": [
                                {"key": "mk_sco_t1_king", "class": "com"},
                                {"key": "mk_sco_t1_pikemen", "class": "inf_pik"},
                            ],
                        }
                    ],
                },
                {
                    "key": "mk_fact_england_ai_rival",
                    "is_human": False,
                    "treasury": 3000,
                    "at_war_with": ["mk_fact_scotland"],
                    "regions": [],
                    "characters": [
                        {"cqi": 99, "is_general": True, "is_colonel": False, "force_cqi": 50, "x": 145, "y": 612}
                    ],
                    "forces": [
                        {"force_cqi": 50, "is_army": True, "is_navy": False, "is_garrison": False, "units": []}
                    ],
                },
            ],
            "regions": [
                {
                    "key": "att_reg_edinburgh",
                    "owner": "mk_fact_scotland",
                    "slots": [
                        {"name": "att_reg_edinburgh:0", "type": "primary", "has_building": True, "building": {"key": "castle_1", "chain": "castle"}},
                        {"name": "att_reg_edinburgh:1", "type": "secondary", "has_building": True, "building": {"key": "mk_bld_agri_1", "chain": "mk_bch_agri"}},
                        {"name": "att_reg_edinburgh:2", "type": "secondary", "has_building": False},
                    ],
                }
            ],
        }

    def test_presets_on_synthetic_state(self) -> None:
        st = self._sample_state()
        mv = sw_write.preset_move(st)
        self.assertEqual(mv["actions"][0]["type"], "move_to")
        self.assertEqual(mv["actions"][0]["x"], 141)

        atk = sw_write.preset_attack(st)
        self.assertEqual(atk["actions"][0]["type"], "attack")
        self.assertEqual(atk["actions"][0]["target_character_cqi"], 99)
        self.assertEqual(atk["actions"][0]["target_faction_key"], "mk_fact_england_ai_rival")

        bld = sw_write.preset_build(st)
        self.assertEqual(bld["actions"][0]["type"], "construct_building")
        self.assertEqual(bld["actions"][0]["slot_index"], 1)
        self.assertEqual(bld["actions"][0]["building_key"], "mk_bld_agri_2")

        rec = sw_write.preset_recruit(st)
        self.assertEqual(rec["actions"][0]["type"], "recruit_unit")
        self.assertEqual(rec["actions"][0]["unit_key"], "mk_sco_t1_pikemen")

    def test_preset_build_empty_slot_avoids_duplicate_and_prefers_low_slot(self) -> None:
        st = {
            "db_buildings": {
                "mk_bld_civic_1": {"chain": "mk_bch_civic", "level": 0, "create_cost": 1200},
                "att_bld_all_resources_gold_1": {"chain": "att_bch_resources_gold", "level": 0, "create_cost": 500},
                "mk_bld_agri_1": {"chain": "mk_bch_agri", "level": 0, "create_cost": 1500},
            },
            "factions": [
                {
                    "key": "mk_fact_scotland",
                    "is_human": False,
                    "treasury": 5000,
                    "regions": ["att_reg_capital", "att_reg_edinburgh"],
                }
            ],
            "regions": [
                {
                    "key": "att_reg_capital",
                    "owner": "mk_fact_scotland",
                    "slots": [
                        {"name": "att_reg_capital:0", "type": "primary", "has_building": True, "building": {"key": "castle_1", "chain": "castle"}},
                        {"name": "att_reg_capital:1", "type": "secondary", "has_building": True, "building": {"key": "mk_bld_civic_1", "chain": "mk_bch_civic"}},
                        {"name": "att_reg_capital:2", "type": "secondary", "has_building": True, "building": {"key": "att_bld_all_resources_gold_1", "chain": "att_bch_resources_gold"}},
                    ],
                },
                {
                    "key": "att_reg_edinburgh",
                    "owner": "mk_fact_scotland",
                    "slots": [
                        {"name": "att_reg_edinburgh:0", "type": "primary", "has_building": True, "building": {"key": "castle_1", "chain": "castle"}},
                        {"name": "att_reg_edinburgh:1", "type": "secondary", "has_building": True, "building": {"key": "mk_bld_agri_1", "chain": "mk_bch_agri"}},
                        {"name": "att_reg_edinburgh:2", "type": "secondary", "has_building": False},
                    ],
                },
            ],
        }
        bld = sw_write.preset_build(st)
        act = bld["actions"][0]
        self.assertEqual(act["region_key"], "att_reg_edinburgh")
        self.assertEqual(act["slot_index"], 2)
        self.assertEqual(act["building_key"], "mk_bld_civic_1")

    def test_preset_build_single_region_culture_prefix_fallback(self) -> None:
        st = {
            "db_buildings": {
                "mk_bld_weskingdoms_castle_1": {"chain": "mk_bch_weskingdoms_castle", "level": 1, "create_cost": 4500},
                "mk_bld_weskingdoms_castle_2": {"chain": "mk_bch_weskingdoms_castle", "level": 2, "create_cost": 9000},
                "att_bld_religion_catholic_major_monestary_2": {"chain": "att_bch_religion_catholic_major", "level": 1, "create_cost": 3000},
                "mk_bld_weskingdoms_water_major_1": {"chain": "mk_bch_weskingdoms_water_major", "level": 0, "create_cost": 1500},
                "mk_bld_weskingdoms_industry_major_1": {"chain": "mk_bch_weskingdoms_industry_major", "level": 0, "create_cost": 2000},
            },
            "factions": [
                {
                    "key": "mk_fact_wales",
                    "is_human": False,
                    "treasury": 6719,
                    "regions": ["att_reg_segontium"],
                }
            ],
            "regions": [
                {
                    "key": "att_reg_segontium",
                    "owner": "mk_fact_wales",
                    "slots": [
                        {"name": "att_reg_segontium:0", "type": "primary", "has_building": True, "building": {"key": "mk_bld_weskingdoms_castle_1", "chain": "mk_bch_weskingdoms_castle"}},
                        {"name": "att_reg_segontium:1", "type": "secondary", "has_building": True, "building": {"key": "att_bld_religion_catholic_major_monestary_2", "chain": "att_bch_religion_catholic_major"}},
                        {"name": "att_reg_segontium:2", "type": "secondary", "has_building": False},
                    ],
                }
            ],
        }
        bld = sw_write.preset_build(st, faction_key="mk_fact_wales")
        act = bld["actions"][0]
        self.assertEqual(act["slot_index"], 2)
        self.assertEqual(act["building_key"], "mk_bld_weskingdoms_water_major_1")

    def test_presets_on_live_state_json_if_present(self) -> None:
        if not sw_write.DEFAULT_STATE_PATH.is_file():
            self.skipTest("state_reader/state.json not present")
        st = sw_write.load_state(sw_write.DEFAULT_STATE_PATH)
        for fn in (sw_write.preset_move, sw_write.preset_attack, sw_write.preset_build, sw_write.preset_recruit):
            cmd = fn(st)
            self.assertIn("command_id", cmd)
            self.assertEqual(cmd["turn_phase"], "FactionTurnStart")

    def test_wait_for_result_skips_queued_until_executed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res_path = Path(td) / "result.json"
            res_path.write_text(json.dumps({"command_id": "c1", "status": "queued"}), encoding="utf-8")
            with self.assertRaises(TimeoutError):
                sw_write.wait_for_result("c1", res_path, timeout_s=0.15, poll_interval_s=0.05)

            res_path.write_text(json.dumps({"command_id": "c1", "status": "executed"}), encoding="utf-8")
            got = sw_write.wait_for_result("c1", res_path, timeout_s=0.5, poll_interval_s=0.05)
            self.assertEqual(got["status"], "executed")

    def test_wait_for_result_reads_per_command_file_after_result_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res_dir = Path(td) / "results"
            res_dir.mkdir()
            res_path = Path(td) / "result.json"
            (res_dir / "c1.json").write_text(json.dumps({"command_id": "c1", "status": "executed", "tag": "first"}), encoding="utf-8")
            res_path.write_text(json.dumps({"command_id": "c2", "status": "executed", "tag": "second"}), encoding="utf-8")
            got = sw_write.wait_for_result("c1", res_path, timeout_s=0.5, poll_interval_s=0.05)
            self.assertEqual(got["command_id"], "c1")
            self.assertEqual(got["tag"], "first")


class TestInstallSafety(unittest.TestCase):
    def test_additive_install_preserves_third_party_files_and_refuses_foreign_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "empire.retail.dll").write_bytes(b"FAKE_DLL")
            (game / "winmm.dll").write_bytes(b"TWASE_LOADER")
            (game / "TWASE").mkdir()
            (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (game / "TWASE" / "config.ini").write_text("[scripting]\nauto_load_mods = true\n", encoding="utf-8")
            (game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader").mkdir(parents=True)
            (game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua").write_text("-- reader", encoding="utf-8")
            (game / "data" / "thirdparty.pack").write_bytes(b"PFH4")
            (game / "data" / "campaigns" / "main_attila" / "scripting.lua").write_text("-- vanilla entry", encoding="utf-8")

            plan = sw_install.plan_install(game, check_running=False)
            self.assertFalse(plan["environment"]["engine_sha256_ok"])
            with self.assertRaises(RuntimeError):
                sw_install.apply_install(plan, require_engine_sha=True)

            out = sw_install.apply_install(plan, require_engine_sha=False)
            self.assertEqual(out["mode"], "installed")
            installed_lua = game / "data" / "campaigns" / "main_attila" / "mods" / "state_writer" / "scripting.lua"
            self.assertTrue(installed_lua.is_file())
            self.assertTrue((game / "state_writer.dll").is_file())
            # Third-party files completely untouched
            self.assertEqual((game / "data" / "thirdparty.pack").read_bytes(), b"PFH4")
            self.assertEqual((game / "data" / "campaigns" / "main_attila" / "scripting.lua").read_text(encoding="utf-8"), "-- vanilla entry")
            self.assertEqual((game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua").read_text(encoding="utf-8"), "-- reader")

            # Foreign scripting.lua inside mods/state_writer without marker refuses overwrite
            installed_lua.write_text("-- foreign file", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                sw_install.plan_install(game, check_running=False)

            # Restore marker and test uninstall
            shutil.copy2(STATE_WRITER_DIR / "scripting.lua", installed_lua)
            uninstalled = sw_install.uninstall(game, dry_run=False, check_running=False)
            self.assertFalse(installed_lua.exists())
            self.assertFalse((game / "state_writer.dll").exists())
            self.assertEqual(len(uninstalled["removed"]), 2)

    def test_real_game_root_dry_run_if_installed(self) -> None:
        if not sw_install.DEFAULT_GAME_ROOT.is_dir():
            self.skipTest("Attila game root not present on this machine")
        plan = sw_install.plan_install(sw_install.DEFAULT_GAME_ROOT)
        self.assertTrue(plan["environment"]["engine_sha256_ok"])
        self.assertTrue(plan["environment"]["twase_present"])

    def test_discover_twase_log_campaigns_and_create_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "empire.retail.dll").write_bytes(b"FAKE_DLL")
            (game / "winmm.dll").write_bytes(b"TWASE_LOADER")
            (game / "TWASE" / "logs").mkdir(parents=True)
            (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (game / "TWASE" / "logs" / "twase-2026-11-22-12-57-15.log").write_text(
                "[ModLoader] Campaign script: campaigns/main_attila_map/scripting.lua (folder field: campaigns/main_attila_map)\n",
                encoding="utf-8",
            )
            (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
            found = sw_install.discover_campaigns(game, discover_logs=True)
            self.assertEqual(found, ["main_attila", "main_attila_map"])
            plan = sw_install.plan_install(
                game,
                campaigns=["main_attila_map"],
                check_running=False,
                create_missing=True,
                with_state_reader=True,
            )
            out = sw_install.apply_install(plan, require_engine_sha=False)
            self.assertEqual(out["mode"], "installed")
            self.assertTrue((game / "data" / "campaigns" / "main_attila_map" / "mods" / "state_writer" / "scripting.lua").is_file())
            self.assertTrue((game / "data" / "campaigns" / "main_attila_map" / "mods" / "state_reader" / "scripting.lua").is_file())

    def test_apply_install_renders_portable_lua_paths(self) -> None:
        self.assertIn('local DEFAULT_BASE_DIR = "state_writer"', sw_install.LUA_SOURCE.read_text(encoding="utf-8"))
        self.assertIn('local DEFAULT_DIR = "state_reader"', sw_install.READER_LUA_SOURCE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            custom_repo = root / "portable_José_repo"
            (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)
            (game / "empire.retail.dll").write_bytes(b"FAKE_DLL")
            plan = sw_install.plan_install(game, check_running=False, with_state_reader=True)
            first = sw_install.apply_install(plan, require_engine_sha=False, repo_root=custom_repo)
            self.assertEqual(len(first["installed_files"]), 3)

            writer_lua = (game / "data" / "campaigns" / "main_attila" / "mods" / "state_writer" / "scripting.lua").read_text(encoding="utf-8")
            reader_lua = (game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua").read_text(encoding="utf-8")
            expected_writer = (custom_repo / "state_writer").resolve()
            expected_reader = (custom_repo / "state_reader").resolve()
            embedded_writer = sw_install._extract_lua_dir_var(writer_lua, "DEFAULT_BASE_DIR")
            embedded_reader = sw_install._extract_lua_dir_var(reader_lua, "DEFAULT_DIR")
            self.assertIsNotNone(embedded_writer)
            self.assertIsNotNone(embedded_reader)
            self.assertEqual(Path(embedded_writer).resolve(), expected_writer)
            self.assertEqual(Path(embedded_reader).resolve(), expected_reader)
            self.assertNotIn("\\u00e9", writer_lua)
            self.assertNotIn("\\u00e9", reader_lua)
            inspected = sw_install.inspect_campaign_bridge(game, ["main_attila"], repo_root=custom_repo)
            self.assertTrue(inspected["ok"], inspected)

            second = sw_install.apply_install(plan, require_engine_sha=False, repo_root=custom_repo)
            self.assertEqual(second["installed_files"], [])
            self.assertEqual(len(second["skipped_unchanged"]), 3)


@unittest.skipIf(lupa is None, "lupa unavailable (install via `pip install lupa`)")
class TestOptimizedReaderAndWriterBundles(unittest.TestCase):
    def test_lua_commands_bundle_prepare_briefing_and_dump_state(self) -> None:
        lua_src = (STATE_WRITER_DIR / "scripting.lua").read_text(encoding="utf-8")
        lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "results").mkdir()
            g = lua.globals()
            g.STATE_WRITER_DIR = td.replace("\\", "/")

            def _py_make_list(items: list):
                return lua.table_from({
                    "num_items": lambda _self=None: len(items),
                    "item_at": lambda _self, i: items[i],
                })

            dumped: list[tuple[str, str]] = []

            def _dump_state(req_id, spec=None):
                dumped.append((str(req_id), str(spec or "")))

            g.state_reader = lua.table_from({"dump_state": _dump_state})
            lua.execute("""
            local function make_iface(t)
                t.is_null_interface = function() return false end
                return t
            end
            local function mk_list(items)
                return { num_items = function() return #items end, item_at = function(_, i) return items[i + 1] end }
            end
            local u_list = mk_list({})
            local reg_a = make_iface({ name = function() return "att_reg_a" end })
            local ch_a = make_iface({
                cqi = function() return 101 end,
                is_besieging = function() return false end,
                has_region = function() return true end,
                region = function() return reg_a end,
            })
            local mf_a = make_iface({
                has_garrison_residence = function() return false end,
                has_general = function() return true end,
                general_character = function() return ch_a end,
                unit_list = function() return u_list end,
                is_navy = function() return false end,
            })
            local f_a = make_iface({
                name = function() return "fac_a" end,
                treasury = function() return 2000 end,
                region_list = function() return mk_list({ reg_a }) end,
                military_force_list = function() return mk_list({ mf_a }) end,
                at_war_with = function() return false end,
                allied_with = function() return false end,
                is_trading_with = function() return false end,
            })
            local f_b = make_iface({
                name = function() return "fac_b" end,
                treasury = function() return 3000 end,
                region_list = function() return mk_list({}) end,
                military_force_list = function() return mk_list({}) end,
                at_war_with = function() return false end,
                allied_with = function() return false end,
                is_trading_with = function() return false end,
            })
            local world_obj = make_iface({
                faction_list = function() return mk_list({ f_a, f_b }) end,
                faction_by_key = function(_, k) return k == "fac_a" and f_a or (k == "fac_b" and f_b or nil) end,
                region_manager = function() return make_iface({ region_list = function() return mk_list({}) end }) end,
            })
            cm = {
                disable_movement_for_faction = function() return true end,
                enable_movement_for_faction = function() return true end,
                disable_end_turn = function() return true end,
                end_turn = function() return true end,
                add_time_trigger = function() end,
                register_first_tick_callback = function() end,
                model = function()
                    return make_iface({
                        turn_number = function() return 2 end,
                        is_player_turn = function() return false end,
                        world = function() return world_obj end,
                        pending_battle = function() return nil end,
                        character_for_command_queue_index = function(_, c) return c == 101 and ch_a or nil end,
                    })
                end,
            }
            function get_cm() return cm end
            events = {}
            STATE_WRITER_NATIVE_MOCK = {
                version = function() return true, { status = "ok", engine_sha256_ok = true } end,
                pop_incoming_offers = function() return true, "[]" end,
                query_treaty = function() return true, '{"non_aggression_pacts_with":["fac_b"]}' end,
                probe_force_management = function() return true, '{"army_count":1,"army_cap":3,"can_raise_army":true}' end,
                probe_character_recruit = function() return true, { status = "ok", pool_json = '[{"unit":"mk_spear","cost":400}]' } end,
            }
            """)
            mod = lua.execute(lua_src)
            hold = {
                "command_id": "h-1", "turn_phase": "FactionTurnStart", "faction_key": "fac_a", "min_turn": 2,
                "actions": [{"type": "disable_movement_for_faction", "faction_key": "fac_a"}, {"type": "disable_end_turn", "disable": True}],
            }
            prep = {
                "command_id": "p-1", "turn_phase": "FactionAboutToEndTurn", "faction_key": "fac_a", "min_turn": 2,
                "prepare_briefing": {"focus_factions": ["fac_a", "fac_b"], "peer_factions": ["fac_b"]},
                "actions": [{"type": "version"}],
            }
            imm = {
                "command_id": "d-1", "turn_phase": "immediate",
                "actions": [{"type": "dump_state", "request_id": "imm-req", "focus_factions": ["fac_a"]}],
            }
            bundle = sw_write.build_command_bundle([hold, prep, imm], command_id="b-1", lite_snap=True)
            (td_path / "command.json").write_text(json.dumps(bundle), encoding="utf-8")
            ok_poll, st_poll = mod.poll()
            self.assertTrue(ok_poll, st_poll)
            res_b = json.loads((td_path / "results" / "b-1.json").read_text(encoding="utf-8"))
            self.assertEqual(res_b["status"], "executed")
            self.assertEqual(len(res_b["results"]), 3)
            self.assertEqual(res_b["results"][0]["status"], "queued")
            self.assertEqual(res_b["results"][1]["status"], "queued")
            self.assertEqual(res_b["results"][2]["status"], "executed")
            self.assertEqual(dumped[0], ("imm-req", "imm-req|focus=fac_a"))

            ctx = lua.eval('({ faction = function() return get_cm():model():world():faction_by_key("fac_a") end })')
            mod.on_faction_turn_start(ctx)
            mod.on_faction_about_to_end_turn(ctx)
            p_res = json.loads((td_path / "results" / "p-1.json").read_text(encoding="utf-8"))
            self.assertEqual(p_res["status"], "executed")
            prepared = p_res["prepared"]
            self.assertEqual(prepared["state_request_id"], "prep-p-1")
            self.assertEqual(prepared["treaty"]["non_aggression_pacts_with"], ["fac_b"])
            self.assertEqual(prepared["force_management"]["army_cap"], 3)
            self.assertEqual(prepared["recruit_by_cqi"]["101"][0]["unit"], "mk_spear")
            self.assertIn("fac_b", prepared["peers"])

    def test_state_reader_compact_focus_and_full_modes(self) -> None:
        lua_src = (REPO_ROOT / "state_reader" / "scripting.lua").read_text(encoding="utf-8")
        lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            lua.globals().STATE_READER_DIR = td.replace("\\", "/")
            lua.execute("""
            twase = {
                localise = function(k) return "L:" .. k end,
                faction_attitude = function() return 15 end,
                levy_pool = function() return {{ unit = "u1", count = 1 }} end,
                unit = function() return { recruitment_cost = 300, num_men = 100 } end,
            }
            local function mk_iface(t) t.is_null_interface = function() return false end; return t end
            local function mk_list(items) return { num_items = function() return #items end, item_at = function(_, i) return items[i+1] end } end
            local function fac(k, human)
                return mk_iface({
                    name = function() return k end,
                    command_queue_index = function() return 1 end,
                    is_human = function() return human end,
                    state_religion = function() return "rel" end,
                    treasury = function() return 1000 end,
                    trade_value = function() return 100 end,
                    tax_level = function() return 2 end,
                    imperium_level = function() return 1 end,
                    at_war = function() return false end,
                    losing_money = function() return false end,
                    has_food_shortage = function() return false end,
                    trade_route_limit_reached = function() return false end,
                    at_war_with = function(_, o) return false end,
                    allied_with = function(_, o) return false end,
                    is_trading_with = function(_, o) return false end,
                    region_list = function() return mk_list({}) end,
                    character_list = function() return mk_list({}) end,
                    military_force_list = function() return mk_list({ mk_iface({
                        command_queue_index = function() return 5 end,
                        has_general = function() return false end,
                        has_garrison_residence = function() return false end,
                        unit_list = function() return mk_list({}) end,
                        is_army = function() return true end,
                        is_navy = function() return false end,
                    }) }) end,
                })
            end
            local f1, f2, f3 = fac("f1", true), fac("f2", false), fac("f3", false)
            reader_listeners = {}
            cm = {
                name = "main_attila",
                register_first_tick_callback = function() end,
                add_listener = function(_, name, _, _, callback) reader_listeners[name] = callback end,
                add_time_trigger = function() end,
                get_local_faction = function() return "f1" end,
                model = function() return mk_iface({
                    turn_number = function() return 1 end,
                    season = function() return 0 end,
                    is_player_turn = function() return true end,
                    world = function() return mk_iface({
                        faction_list = function() return mk_list({ f1, f2, f3 }) end,
                        region_manager = function() return mk_iface({ region_list = function() return mk_list({}) end }) end,
                    }) end,
                }) end,
            }
            function get_cm() return cm end
            """)
            lua.execute(lua_src)
            lua.execute("""
            reader_listeners.state_reader_ev_CharacterConvalescedOrKilled({})
            for _ = 1, 201 do reader_listeners.state_reader_ev_GovernorshipTaxRateChanged({}) end
            """)
            (td_path / "request.txt").write_text("tok-c|focus=f2", encoding="utf-8")
            lua.globals().state_reader.check_request()
            raw_c = (td_path / "state.json").read_text(encoding="utf-8")
            self.assertTrue(raw_c.startswith('{"request_id": "tok-c"'))
            dc = json.loads(raw_c)
            self.assertFalse(any(e["event"] == "CharacterConvalescedOrKilled" for e in dc["recent_events"]))
            window = dc["audit_event_window"]
            self.assertEqual(window["dropped"], 0)
            self.assertEqual([(e["event"], e["audit_sequence"]) for e in window["events"]],
                             [("CharacterConvalescedOrKilled", 1)])
            self.assertNotIn("live_api_methods", dc)
            by_k = {f["key"]: f for f in dc["factions"]}
            self.assertIn("attitudes", by_k["f2"])
            self.assertIn("attitudes", by_k["f1"])
            self.assertNotIn("attitudes", by_k["f3"])

            (td_path / "request.txt").write_text("tok-f|full=1", encoding="utf-8")
            lua.globals().state_reader.check_request()
            df = json.loads((td_path / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(df["audit_event_window"], window)
            self.assertIn("live_api_methods", df)
            self.assertIn("attitudes", {f["key"]: f for f in df["factions"]}["f3"])

    def test_serialized_writes_wait_for_disk_pending_command(self) -> None:
        import threading
        import time

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cmd_path = td_path / "command.json"
            results_dir = td_path / "results"
            results_dir.mkdir(parents=True, exist_ok=True)
            prev_cfg = sw_write.serialized_writes_config()
            try:
                cmd1 = sw_write.build_command([{"type": "version"}], command_id="disk-1")
                cmd_path.write_text(json.dumps(cmd1), encoding="utf-8")
                self.assertEqual(sw_write.is_command_pending_on_disk(cmd_path), "disk-1")

                def _consume() -> None:
                    time.sleep(0.06)
                    (results_dir / "disk-1.json").write_text(
                        json.dumps({"command_id": "disk-1", "status": "executed"}),
                        encoding="utf-8",
                    )

                t = threading.Thread(target=_consume)
                t.start()
                sw_write.enable_serialized_writes(True, ack_timeout_s=2.0)
                t0 = time.monotonic()
                cmd2 = sw_write.build_command([{"type": "version"}], command_id="disk-2")
                sw_write.write_command(cmd2, cmd_path)
                elapsed = time.monotonic() - t0
                t.join(timeout=1.0)
                self.assertGreaterEqual(elapsed, 0.04)
                self.assertEqual(json.loads(cmd_path.read_text(encoding="utf-8"))["command_id"], "disk-2")
                self.assertEqual(sw_write.is_command_pending_on_disk(cmd_path), "disk-2")
            finally:
                sw_write.enable_serialized_writes(prev_cfg[0], ack_timeout_s=prev_cfg[1])

    def test_compact_last_result_shrinks_only_large_matching_result(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = Path(td) / "result.json"
            big = {"command_id": "probe-1", "status": "executed", "actions": [{"raw": "x" * 400}] * 100}
            res.write_text(json.dumps(big), encoding="utf-8")
            self.assertFalse(sw_write.compact_last_result("other-1", res))
            self.assertTrue(sw_write.compact_last_result("probe-1", res))
            self.assertEqual(json.loads(res.read_text(encoding="utf-8")),
                             {"command_id": "probe-1", "status": "executed", "compacted": True})
            self.assertFalse(sw_write.compact_last_result("probe-1", res))  # already small

    def test_poll_fast_skip_and_prep_slots_raise_inline_and_scoped_diplomacy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            harness = _MockLuaHarness(td_path)
            # 1. Raw fast-skip avoids re-decoding unchanged command.json while keeping 'already_seen'
            cmd1 = sw_write.build_command([{"type": "version"}], command_id="fast-1", turn_phase="immediate")
            harness.write_cmd(cmd1)
            ok1, st1 = harness.mod.poll()
            self.assertTrue(ok1)
            self.assertEqual(st1, "executed")

            harness.lua.execute("""
            local sw = _G.state_writer
            _decode_calls = 0
            local orig = sw.json.decode
            sw.json.decode = function(s)
                _decode_calls = _decode_calls + 1
                return orig(s)
            end
            """)
            ok2, reason2 = harness.mod.poll()
            self.assertFalse(ok2)
            self.assertEqual(reason2, "already_seen")
            self.assertEqual(harness.lua.eval("_decode_calls"), 0)

            # 2. Bundle ignores is_completed_on_disk when result.json is unrelated & tracks seen_ids
            (td_path / "result.json").write_text('{"command_id":"unrelated","status":"executed"}', encoding="utf-8")
            bundle = sw_write.build_command_bundle([
                sw_write.build_command([{"type": "version"}], command_id="sub-1", turn_phase="immediate"),
                sw_write.build_command([{"type": "version"}], command_id="sub-2", turn_phase="immediate"),
            ], command_id="bun-fast-1")
            harness.write_cmd(bundle)
            okb, stb = harness.mod.poll()
            self.assertTrue(okb)
            self.assertEqual(stb, "executed")
            bres = json.loads((td_path / "results" / "bun-fast-1.json").read_text(encoding="utf-8"))
            self.assertEqual([r["command_id"] for r in bres["results"]], ["sub-1", "sub-2"])

            # 3. Scoped diplomacy unlock, inline raise_army.recruit_units, and prep constructing/locked slot probes
            harness.lua.execute("""
            _dip_calls = {}
            local orig_fd = cm.force_diplomacy
            cm.force_diplomacy = function(self_cm, a, b, dname, allow_o, allow_a)
                _dip_calls[#_dip_calls + 1] = {a, b, dname, allow_o, allow_a}
                if orig_fd then return orig_fd(self_cm, a, b, dname, allow_o, allow_a) end
            end
            local orig_fcs = cm.force_character_force_into_stance
            cm.force_character_force_into_stance = function(self_cm, lookup, st)
                local c = _mock.characters[777]
                if c then c.stance = st end
                if orig_fcs then return orig_fcs(self_cm, lookup, st) end
            end
            _mock.characters[777] = {
                cqi = 777, faction = "mk_fact_scotland", x = 10, y = 20,
                movement_percent = 100, movement_per_turn = 100,
                in_settlement = true, force_cqi = 777,
                stance = "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT", unit_count = 1,
            }
            _mock.regions.att_reg_lusitania_pax_augusta.slots[2] = {
                name = "att_reg_lusitania_pax_augusta:2", type = "secondary",
                has_building = false, building_key = nil, chain = nil,
            }
            local orig_probe_slot = STATE_WRITER_NATIVE_MOCK.probe_slot
            STATE_WRITER_NATIVE_MOCK.probe_slot = function(model, slot_obj, bkey)
                local sname = slot_obj:name()
                if sname == "att_reg_lusitania_pax_augusta:1" then
                    return true, { status = "ok", has_site = true, has_building = false, is_constructing = true }
                elseif sname == "att_reg_lusitania_pax_augusta:2" then
                    return true, { status = "ok", has_site = false, has_building = false, is_constructing = false }
                end
                return orig_probe_slot(model, slot_obj, bkey)
            end
            _G.state_writer.locked_offer_factions["mk_fact_scotland"] = true
            """)

            deal_cmd = sw_write.build_command([{
                "type": "propose_deal",
                "faction_key": "mk_fact_scotland",
                "target_faction_key": "mk_fact_england",
                "actions": "non_aggression_pact",
                "offer_gold": 0,
                "demand_gold": 0,
            }], command_id="scoped-dip-1", turn_phase="immediate")
            harness.write_cmd(deal_cmd)
            okd, std = harness.mod.poll()
            self.assertTrue(okd)
            self.assertEqual(std, "executed")
            dip_log = list(harness.lua.eval("_dip_calls").values())
            # 1 type unlocked + 1 type re-locked = 2 calls (not 62!)
            self.assertEqual(len(dip_log), 2)
            self.assertEqual(dip_log[1][3], "non aggression pact")

            raise_cmd = sw_write.build_command([{
                "type": "raise_army",
                "faction_key": "mk_fact_scotland",
                "region_key": "att_reg_lusitania_pax_augusta",
                "recruit_units": ["mk_sco_t1_spearmen", "mk_sco_t1_archers"],
            }], command_id="raise-inc-1", turn_phase="immediate")
            harness.write_cmd(raise_cmd)
            okr, str_ = harness.mod.poll()
            self.assertTrue(okr)
            self.assertEqual(str_, "executed")
            rres = json.loads((td_path / "results" / "raise-inc-1.json").read_text(encoding="utf-8"))
            rec_rv = rres["actions"][0]["return_value"]["recruited"]
            self.assertEqual([x["unit_key"] for x in rec_rv], ["mk_sco_t1_spearmen", "mk_sco_t1_archers"])
            self.assertTrue(all(x["ok"] for x in rec_rv))

            prep_cmd = sw_write.build_command(
                [{"type": "version"}],
                command_id="prep-slot-check-1",
                turn_phase="immediate",
                faction_key="mk_fact_scotland",
                lite_snap=True,
                skip_before=True,
                prepare_briefing={"dump_state": False, "pop_incoming_offers": False, "probe_siege_regions": False},
            )
            harness.write_cmd(prep_cmd)
            okp, stp = harness.mod.poll()
            self.assertTrue(okp)
            self.assertEqual(stp, "executed")
            pres = json.loads((td_path / "results" / "prep-slot-check-1.json").read_text(encoding="utf-8"))
            self.assertTrue(pres["prepared"]["constructing_slots"]["att_reg_lusitania_pax_augusta:1"])
            self.assertTrue(pres["prepared"]["unbuilt_locked_slots"]["att_reg_lusitania_pax_augusta:2"])

    def test_state_reader_request_fast_skip_and_region_static_cache(self) -> None:
        if lupa is None:
            self.skipTest("lupa unavailable")
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            lua = lupa.LuaRuntime(unpack_returned_tuples=True)
            sr_text = (REPO_ROOT / "state_reader" / "scripting.lua").read_text(encoding="utf-8")
            sr_dir = str(td_path).replace("\\", "/")
            lua.globals().STATE_READER_DIR = sr_dir
            lua.execute("""
            local function mk_iface(t) t.is_null_interface = function() return false end; return t end
            local _empty = { num_items = function() return 0 end }
            local _slots = {
                mk_iface({ name = function() return "r1:0" end, type = function() return "primary" end, has_building = function() return true end, building = function() return mk_iface({ name = function() return "b_city_1" end, chain = function() return "ch_city" end, percent_health = function() return 100 end }) end }),
                mk_iface({ name = function() return "r1:1" end, type = function() return "secondary" end, has_building = function() return false end }),
            }
            _owner_name = "f1"
            _coord_reads = 0
            local _settle = mk_iface({
                logical_position_x = function() _coord_reads = _coord_reads + 1; return 10 end,
                logical_position_y = function() return 20 end,
            })
            local _r1 = mk_iface({
                name = function() return "r1" end,
                owning_faction = function() return mk_iface({ name = function() return _owner_name end }) end,
                settlement = function() return _settle end,
                has_governor = function() return false end,
                garrison_residence = function() return mk_iface({ is_under_siege = function() return false end, has_army = function() return false end, has_navy = function() return false end, unit_count = function() return 2 end }) end,
                slot_list = function() return { num_items = function() return #_slots end, item_at = function(_, i) return _slots[i + 1] end } end,
                adjacent_region_list = function() return { num_items = function() return 0 end } end,
                public_order = function() return 50 end, sanitation = function() return 5 end, squalor = function() return 1 end, town_wealth_growth = function() return 10 end,
            })
            local _f1 = mk_iface({
                name = function() return "f1" end, is_human = function() return true end, command_queue_index = function() return 1 end, treasury = function() return 1000 end, at_war = function() return false end,
                region_list = function() return { num_items = function() return 1 end, item_at = function(_, i) return _r1 end } end,
                character_list = function() return _empty end, military_force_list = function() return _empty end,
                factions_at_war_with = function() return _empty end, factions_allied_with = function() return _empty end, factions_trading_with = function() return _empty end,
                factions_met = function() return _empty end,
            })
            local _world = mk_iface({
                faction_list = function() return { num_items = function() return 1 end, item_at = function(_, i) return _f1 end } end,
                region_manager = function() return mk_iface({ region_list = function() return { num_items = function() return 1 end, item_at = function(_, i) return _r1 end } end }) end,
                whose_turn_is_it = function() return _f1 end,
            })
            local _model = mk_iface({ world = function() return _world end, turn_number = function() return 1 end, season = function() return "spring" end, is_player_turn = function() return true end })
            cm = { model = function() return _model end, register_first_tick_callback = function() end, add_time_trigger = function() end, add_listener = function() end }
            function get_cm() return cm end
            twase = { localise = function(k) return k end }
            """)
            lua.execute(sr_text)
            (td_path / "request.txt").write_text("req-cache-1|focus=f1", encoding="utf-8")
            lua.globals().state_reader.check_request()
            reads_after_first = lua.eval("_coord_reads")
            self.assertEqual(reads_after_first, 1)

            # Unchanged request.txt must fast-skip without re-dumping
            lua.globals().state_reader.check_request()
            self.assertEqual(lua.eval("_coord_reads"), 1)

            # Changed request_id updates owner dynamically while reusing cached coords/slots
            lua.execute('_owner_name = "f2"')
            (td_path / "request.txt").write_text("req-cache-2|focus=f1", encoding="utf-8")
            lua.globals().state_reader.check_request()
            d2 = json.loads((td_path / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(d2["regions"][0]["owner"], "f2")
            self.assertEqual(d2["regions"][0]["x"], 10)
            self.assertEqual(lua.eval("_coord_reads"), 1)

    def test_attack_garrison_only_if_besieging_buildables_and_finance_prep(self) -> None:
        if lupa is None:
            self.skipTest("lupa unavailable")
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            harness = _MockLuaHarness(td_path)
            harness.lua.execute("""
            _attack_garrison_calls = {}
            _move_to_calls = {}
            local orig_move = cm.move_to
            cm.move_to = function(self_cm, lookup, x, y, queued)
                _move_to_calls[#_move_to_calls + 1] = {lookup, x, y}
                if orig_move then return orig_move(self_cm, lookup, x, y, queued) end
            end
            _mock.regions.att_reg_britannia_inferior_lindum.owner = "mk_fact_england"
            _mock.regions.att_reg_britannia_inferior_lindum.defender_cqi = nil
            _mock.characters[38].is_besieging = false
            STATE_WRITER_NATIVE_MOCK.attack_garrison = function(model, ch, gr)
                _attack_garrison_calls[#_attack_garrison_calls + 1] = { ch:cqi(), gr ~= nil }
                return true, "ok"
            end
            STATE_WRITER_NATIVE_MOCK.build_siege_equipment = function(model, ch, spec)
                return false, "character force is not besieging"
            end
            STATE_WRITER_NATIVE_MOCK.maintain_siege = function(model, ch)
                return false, "character force is not besieging"
            end
            STATE_WRITER_NATIVE_MOCK.probe_faction_finance = function(model, fac)
                return true, '{"income":3500,"expenses":2100,"net_income":1400}'
            end
            STATE_WRITER_NATIVE_MOCK.probe_slot = function(model, slot_obj, bkey, mode)
                local sname = slot_obj:name()
                if mode == "buildables" then
                    if sname == "att_reg_lusitania_pax_augusta:0" then
                        return true, { status = "ok", has_site = true, has_building = true, is_constructing = false, probed_buildables = true, buildable_json = '["mk_bld_city_2"]' }
                    end
                    return true, { status = "ok", has_site = true, has_building = false, is_constructing = false, probed_buildables = true, buildable_json = '["mk_bld_farm_1","mk_bld_market_1"]' }
                end
                return true, { status = "ok", has_site = true, has_building = false, is_constructing = false }
            end
            """)

            # 1. Undefended enemy region attack dispatches native attack_garrison instead of cm:move_to
            atk_cmd = sw_write.build_command([{
                "type": "attack",
                "faction_key": "mk_fact_scotland",
                "character_cqi": 38,
                "target_region_key": "att_reg_britannia_inferior_lindum",
            }], command_id="atk-gar-1", turn_phase="immediate")
            harness.write_cmd(atk_cmd)
            oka, sta = harness.mod.poll()
            self.assertTrue(oka, sta)
            self.assertEqual(sta, "executed")
            ares = json.loads((td_path / "results" / "atk-gar-1.json").read_text(encoding="utf-8"))
            self.assertTrue(ares["actions"][0]["ok"])
            self.assertIn("undefended_settlement_attack_garrison", ares["actions"][0]["message"])
            self.assertEqual(len(list(harness.lua.eval("_attack_garrison_calls").values())), 1)
            self.assertEqual(len(list(harness.lua.eval("_move_to_calls").values())), 0)

            # 2. only_if_besieging=True skips cleanly when not besieging; explicit (false/nil) still errors
            skip_cmd = sw_write.build_command([
                {"type": "build_siege_equipment", "faction_key": "mk_fact_scotland", "character_cqi": 38, "equipment": "auto", "only_if_besieging": True},
                {"type": "maintain_siege", "faction_key": "mk_fact_scotland", "character_cqi": 38, "only_if_besieging": True},
            ], command_id="siege-skip-1", turn_phase="immediate")
            harness.write_cmd(skip_cmd)
            oks, sts = harness.mod.poll()
            self.assertTrue(oks, sts)
            self.assertEqual(sts, "executed")
            sres = json.loads((td_path / "results" / "siege-skip-1.json").read_text(encoding="utf-8"))
            self.assertTrue(all(a["ok"] and a.get("skipped") for a in sres["actions"]))

            # 3. prepare_briefing collects finance and buildable_by_slot
            prep_cmd = sw_write.build_command(
                [{"type": "version"}],
                command_id="prep-fin-bld-1",
                turn_phase="immediate",
                faction_key="mk_fact_scotland",
                lite_snap=True,
                skip_before=True,
                prepare_briefing={"dump_state": False, "pop_incoming_offers": False, "probe_siege_regions": False},
            )
            harness.write_cmd(prep_cmd)
            okp, stp = harness.mod.poll()
            self.assertTrue(okp, stp)
            pres = json.loads((td_path / "results" / "prep-fin-bld-1.json").read_text(encoding="utf-8"))
            self.assertEqual(pres["prepared"]["finance"], {"income": 3500, "expenses": 2100, "net_income": 1400})
            self.assertEqual(
                pres["prepared"]["buildable_by_slot"]["att_reg_lusitania_pax_augusta:0"],
                ["mk_bld_city_2"],
            )
            self.assertEqual(
                pres["prepared"]["buildable_by_slot"]["att_reg_lusitania_pax_augusta:1"],
                ["mk_bld_farm_1", "mk_bld_market_1"],
            )



class PruneStaleResultsTests(unittest.TestCase):
    def test_removes_only_old_result_files(self) -> None:
        import os
        import time

        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            results.mkdir()
            old = results / "old.json"
            fresh = results / "fresh.json"
            other = results / "notes.txt"
            for f in (old, fresh, other):
                f.write_text("{}", encoding="utf-8")
            past = time.time() - 3600
            os.utime(old, (past, past))
            os.utime(other, (past, past))

            removed = sw_write.prune_stale_results(results, max_age_s=600)

            self.assertEqual(removed, 1)
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(other.exists())

    def test_missing_results_dir_is_a_no_op(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(sw_write.prune_stale_results(Path(tmp) / "nope"), 0)


class TestReleaseInstallAndUninstall(unittest.TestCase):
    def test_uninstall_removes_owned_state_reader_and_cleans_empty_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            custom_repo = Path(td) / "ipc"
            (game / "empire.retail.dll").write_bytes(b"FAKE_DLL")
            (game / "winmm.dll").write_bytes(b"TWASE_LOADER")
            (game / "TWASE").mkdir()
            (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (game / "TWASE" / "config.ini").write_text("[scripting]\nauto_load_mods = true\n", encoding="utf-8")
            (game / "data" / "campaigns" / "main_attila").mkdir(parents=True)

            plan = sw_install.plan_install(game, check_running=False, with_state_reader=True)
            sw_install.apply_install(plan, require_engine_sha=False, repo_root=custom_repo)

            reader_lua = game / "data" / "campaigns" / "main_attila" / "mods" / "state_reader" / "scripting.lua"
            writer_lua = game / "data" / "campaigns" / "main_attila" / "mods" / "state_writer" / "scripting.lua"
            self.assertTrue(reader_lua.is_file())
            self.assertTrue(writer_lua.is_file())
            self.assertTrue((game / "state_writer.dll").is_file())

            uninstalled = sw_install.uninstall(game, dry_run=False, check_running=False, discover_logs=True)
            self.assertEqual(len(uninstalled["removed"]), 3)
            self.assertFalse(reader_lua.exists())
            self.assertFalse(writer_lua.exists())
            self.assertFalse((game / "state_writer.dll").exists())
            self.assertFalse((game / "data" / "campaigns" / "main_attila" / "mods").exists())

    def test_foreign_dll_is_neither_replaced_nor_deleted(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "data/campaigns/main_attila").mkdir(parents=True)
            dll = game / "state_writer.dll"
            dll.write_bytes(b"other")
            with self.assertRaisesRegex(RuntimeError, "Unrecognized DLL"):
                sw_install.plan_install(game, check_running=False)
            result = sw_install.uninstall(game, dry_run=False, check_running=False)
            self.assertIn(str(dll), result["skipped_foreign"])
            self.assertEqual(dll.read_bytes(), b"other")

    def test_twase_additions_and_replacements_survive_repair_and_removal(self):
        with tempfile.TemporaryDirectory() as td:
            game, bundle = Path(td) / "game", Path(td) / "bundle"
            game.mkdir()
            (bundle / "TWASE").mkdir(parents=True)
            for name in ("winmm.dll", "TWASE/TWASE.dll", "TWASE/config.ini"):
                (bundle / name).write_bytes(b"")
            sw_install.install_twase(game, bundle, check_running=False)
            changed = ("winmm.dll", "TWASE/other.txt", "TWASE/config.ini")
            for name in changed:
                (game / name).write_bytes(b"auto_load_mods = true\n# mine")
            sw_install.install_twase(game, bundle, check_running=False)
            sw_install.uninstall_twase(game, dry_run=False, check_running=False)
            for name in changed:
                self.assertEqual((game / name).read_bytes(), b"auto_load_mods = true\n# mine")
            self.assertFalse((game / "TWASE/TWASE.dll").exists())

    def test_install_twase_copies_missing_and_enables_autoload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "bundle"
            (bundle / "TWASE").mkdir(parents=True)
            (bundle / "winmm.dll").write_bytes(b"NEW_WINMM")
            (bundle / "TWASE" / "TWASE.dll").write_bytes(b"NEW_TWASE")
            (bundle / "TWASE" / "config.ini").write_text("[scripting]\nauto_load_mods = true\n", encoding="utf-8")
            (bundle / "LICENSE").write_text("MIT License\n", encoding="utf-8")

            game = root / "game"
            (game / "TWASE").mkdir(parents=True)
            (game / "TWASE" / "config.ini").write_text(
                "[logging]\nlevel = \"info\"\n[scripting]\nauto_load_mods = false\n",
                encoding="utf-8",
            )

            out = sw_install.install_twase(game, bundle_dir=bundle, check_running=False)
            self.assertTrue((game / "winmm.dll").is_file())
            self.assertTrue((game / "TWASE" / "TWASE.dll").is_file())
            self.assertTrue((game / "TWASE" / "TWASE_LICENSE.txt").is_file())
            cfg = (game / "TWASE" / "config.ini").read_text(encoding="utf-8")
            self.assertIn('level = "info"', cfg)
            self.assertIn("auto_load_mods = true", cfg)
            self.assertGreaterEqual(len(out["installed_files"]), 3)

            self.assertTrue(sw_install.twase_installed_by_app(game))
            rem = sw_install.uninstall_twase(game, dry_run=False, check_running=False, only_if_owned=True)
            self.assertEqual(len(rem["removed"]), 3)
            self.assertFalse((game / "winmm.dll").exists())
            self.assertEqual((game / "TWASE" / "config.ini").read_text(),
                             '[logging]\nlevel = "info"\n[scripting]\nauto_load_mods = false\n')

    def test_uninstall_twase_keeps_foreign_winmm_when_only_twase_dir_was_ours(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "bundle"
            (bundle / "TWASE").mkdir(parents=True)
            (bundle / "winmm.dll").write_bytes(b"TWASE_WINMM")
            (bundle / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            (bundle / "TWASE" / "config.ini").write_text("auto_load_mods = true\n", encoding="utf-8")
            game = root / "game"
            game.mkdir()
            (game / "winmm.dll").write_bytes(b"FOREIGN_ASI_LOADER")
            sw_install.install_twase(game, bundle_dir=bundle, check_running=False)
            self.assertEqual((game / "winmm.dll").read_bytes(), b"FOREIGN_ASI_LOADER")
            rem = sw_install.uninstall_twase(game, dry_run=False, check_running=False, only_if_owned=True)
            self.assertCountEqual(rem["removed"], [str(game / "TWASE" / f) for f in ("TWASE.dll", "config.ini")])
            self.assertEqual((game / "winmm.dll").read_bytes(), b"FOREIGN_ASI_LOADER")

    def test_uninstall_twase_only_if_owned_keeps_foreign_twase(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "TWASE").mkdir()
            (game / "winmm.dll").write_bytes(b"TWASE")
            (game / "TWASE" / "TWASE.dll").write_bytes(b"TWASE")
            self.assertFalse(sw_install.twase_installed_by_app(game))
            rem = sw_install.uninstall_twase(game, dry_run=False, check_running=False, only_if_owned=True)
            self.assertEqual(rem["removed"], [])
            self.assertTrue((game / "winmm.dll").is_file())
            self.assertTrue((game / "TWASE" / "TWASE.dll").is_file())


if __name__ == "__main__":
    unittest.main()
