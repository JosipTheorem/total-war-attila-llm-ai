-- Universal, read-only Total War: ATTILA full campaign state dumper (for TWASE).
-- Works in vanilla and mods (main_attila, bel_attila, cha_attila, pro_attila).

local DEFAULT_DIR = "state_reader"
local function resolve_dir()
    if type(_G.STATE_READER_DIR) == "string" and _G.STATE_READER_DIR ~= "" then
        return tostring(_G.STATE_READER_DIR):gsub("[/\\]+$", "")
    end
    local env_dir = os and os.getenv and os.getenv("TW_STATE_READER_DIR")
    if type(env_dir) == "string" and env_dir ~= "" then
        return tostring(env_dir):gsub("[/\\]+$", "")
    end
    return DEFAULT_DIR
end
local DIR = resolve_dir()
local TICK_INTERVAL_SECONDS = 1
local last_id = nil
local last_request_raw = nil
local last_request_file_raw = nil
local ARRAY_MT = {}
local function arr(t) return setmetatable(t, ARRAY_MT) end
local function try(fn, ...) local ok, v = pcall(fn, ...); if ok then return v end end

local function _invoke_method(obj, method, ...)
    return obj[method](obj, ...)
end

-- Zero-closure method call helper to avoid allocating thousands of closures per dump.
local function try_m(obj, method, ...)
    if obj == nil then return nil end
    local ok, v = pcall(_invoke_method, obj, method, ...)
    if ok then return v end
    return nil
end

local function log_msg(msg)
    if type(print) == "function" then print("[STATE_READER] " .. tostring(msg)) end
end

local LOC_CACHE = {}
local UNIT_DB_CACHE = {}
local BLD_DB_CACHE = {}
local REGION_STATIC_CACHE = {}

local function loc(key)
    if not key or key == "" or not twase or type(twase.localise) ~= "function" then return nil end
    local cached = LOC_CACHE[key]
    if cached ~= nil then
        if cached == false then return nil end
        return cached
    end
    local v = try(twase.localise, key)
    LOC_CACHE[key] = (v == nil) and false or v
    return v
end

local function esc(s)
    return '"' .. s:gsub('[%z\1-\31\\"]', function(c)
        if c == '"' then return '\\"' end
        if c == '\\' then return '\\\\' end
        if c == '\n' then return '\\n' end
        if c == '\r' then return '\\r' end
        if c == '\t' then return '\\t' end
        return string.format('\\u%04x', c:byte())
    end) .. '"'
end

local function encode_to_buf(v, buf)
    local t = type(v)
    if v == nil then
        buf[#buf + 1] = "null"
        return
    end
    if t == "boolean" then
        buf[#buf + 1] = (v and "true" or "false")
        return
    end
    if t == "number" then
        if v ~= v or v >= 1e38 or v <= -1e38 then
            buf[#buf + 1] = "null"
        else
            buf[#buf + 1] = tostring(v)
        end
        return
    end
    if t == "string" then
        buf[#buf + 1] = esc(v)
        return
    end
    if t == "table" then
        local is_arr = (getmetatable(v) == ARRAY_MT)
        if not is_arr and #v > 0 then
            is_arr = true
            for k in pairs(v) do
                if type(k) ~= "number" then is_arr = false; break end
            end
        end
        if is_arr then
            local n = #v
            if n == 0 then
                buf[#buf + 1] = "[]"
                return
            end
            buf[#buf + 1] = "["
            for i = 1, n do
                if i > 1 then buf[#buf + 1] = "," end
                encode_to_buf(v[i], buf)
            end
            buf[#buf + 1] = "]"
            return
        end
        buf[#buf + 1] = "{"
        local first = true
        for k, val in pairs(v) do
            if type(k) == "string" and val ~= nil then
                if not first then buf[#buf + 1] = "," else first = false end
                buf[#buf + 1] = esc(k)
                buf[#buf + 1] = ":"
                encode_to_buf(val, buf)
            end
        end
        buf[#buf + 1] = "}"
        return
    end
    buf[#buf + 1] = "null"
end

-- Always write request_id first in byte 0..80 so Python header-prefix polls avoid reading multi-MB files.
local function encode_state_fast(req_id, state)
    local buf = { '{"request_id": ', esc(tostring(req_id)) }
    for k, val in pairs(state) do
        if type(k) == "string" and k ~= "request_id" and val ~= nil then
            buf[#buf + 1] = ","
            buf[#buf + 1] = esc(k)
            buf[#buf + 1] = ":"
            encode_to_buf(val, buf)
        end
    end
    buf[#buf + 1] = "}\n"
    return table.concat(buf)
end

local function not_null(iface)
    if iface == nil then return false end
    local ok, is_null = pcall(_invoke_method, iface, "is_null_interface")
    if ok then return not is_null end
    return true
end

local function collect_characters(faction, full, is_focus)
    local out = arr({})
    local clist = try_m(faction, "character_list")
    if not not_null(clist) then return out end
    for i = 0, clist:num_items() - 1 do
        local ch = clist:item_at(i)
        if not_null(ch) then
            local forename_key = try_m(ch, "get_forename")
            local surname_key = try_m(ch, "get_surname")
            local reg_key = nil
            if try_m(ch, "has_region") then
                local r = try_m(ch, "region")
                if not_null(r) then reg_key = try_m(r, "name") end
            end
            local force_cqi = nil
            if try_m(ch, "has_military_force") then
                local mf = try_m(ch, "military_force")
                if not_null(mf) then force_cqi = try_m(mf, "command_queue_index") end
            end
            local gar_reg = nil
            if try_m(ch, "has_garrison_residence") then
                local gr = try_m(ch, "garrison_residence")
                if not_null(gr) then
                    local r = try_m(gr, "region")
                    if not_null(r) then gar_reg = try_m(r, "name") end
                end
            end
            local is_leader = (full or is_focus) and try_m(ch, "is_faction_leader") or nil
            local rec = {
                cqi = ch:cqi(),
                forename = loc(forename_key),
                surname = loc(surname_key),
                rank = try_m(ch, "rank"),
                is_faction_leader = is_leader,
                is_general = try_m(ch, "character_type", "general"),
                is_colonel = try_m(ch, "character_type", "colonel"),
                is_admiral = try_m(ch, "character_type", "admiral"),
                x = try_m(ch, "logical_position_x"),
                y = try_m(ch, "logical_position_y"),
                region = reg_key,
                force_cqi = force_cqi,
                garrison_region = gar_reg,
                in_settlement = try_m(ch, "in_settlement"),
                in_port = try_m(ch, "in_port"),
                is_besieging = try_m(ch, "is_besieging"),
                is_ambushing = try_m(ch, "is_ambushing"),
                is_blockading = try_m(ch, "is_blockading"),
                is_hidden = try_m(ch, "is_hidden"),
                movement_percent = try_m(ch, "action_points_remaining_percent"),
                turns_at_sea = try_m(ch, "turns_at_sea"),
                turns_in_enemy_regions = try_m(ch, "turns_in_enemy_regions"),
            }
            if is_leader == true and not full then
                rec.age = try_m(ch, "age")
                rec.loyalty = try_m(ch, "loyalty")
                rec.gravitas = try_m(ch, "gravitas")
                rec.is_male = try_m(ch, "is_male")
                rec.is_politician = try_m(ch, "is_politician")
                rec.battles_fought = try_m(ch, "battles_fought")
                rec.battles_won = try_m(ch, "battles_won")
                rec.offensive_battles_fought = try_m(ch, "offensive_battles_fought")
                rec.offensive_battles_won = try_m(ch, "offensive_battles_won")
                rec.defensive_battles_fought = try_m(ch, "defensive_battles_fought")
                rec.defensive_battles_won = try_m(ch, "defensive_battles_won")
                rec.offensive_sieges_fought = try_m(ch, "offensive_sieges_fought")
                rec.offensive_sieges_won = try_m(ch, "offensive_sieges_won")
                rec.defensive_sieges_fought = try_m(ch, "defensive_sieges_fought")
                rec.defensive_sieges_won = try_m(ch, "defensive_sieges_won")
                rec.offensive_naval_battles_fought = try_m(ch, "offensive_naval_battles_fought")
                rec.offensive_naval_battles_won = try_m(ch, "offensive_naval_battles_won")
                rec.defensive_naval_battles_fought = try_m(ch, "defensive_naval_battles_fought")
                rec.defensive_naval_battles_won = try_m(ch, "defensive_naval_battles_won")
                rec.offensive_ambush_battles_fought = try_m(ch, "offensive_ambush_battles_fought")
                rec.offensive_ambush_battles_won = try_m(ch, "offensive_ambush_battles_won")
                rec.defensive_ambush_battles_fought = try_m(ch, "defensive_ambush_battles_fought")
                rec.defensive_ambush_battles_won = try_m(ch, "defensive_ambush_battles_won")
                rec.number_of_traits = try_m(ch, "number_of_traits")
            end
            if full then
                local fm = try_m(ch, "family_member")
                rec.forename_key = forename_key
                rec.surname_key = surname_key
                rec.age = try_m(ch, "age")
                rec.loyalty = try_m(ch, "loyalty")
                rec.gravitas = try_m(ch, "gravitas")
                rec.is_male = try_m(ch, "is_male")
                rec.is_faction_leader = try_m(ch, "is_faction_leader")
                rec.is_politician = try_m(ch, "is_politician")
                rec.is_spy = try_m(ch, "character_type", "spy")
                rec.is_dignitary = try_m(ch, "character_type", "dignitary")
                rec.is_champion = try_m(ch, "character_type", "champion")
                rec.display_x = try_m(ch, "display_position_x")
                rec.display_y = try_m(ch, "display_position_y")
                rec.is_deployed = try_m(ch, "is_deployed")
                rec.is_embedded_in_force = try_m(ch, "is_embedded_in_military_force")
                rec.has_recruited_mercenaries = try_m(ch, "has_recruited_mercenaries")
                rec.performed_action_this_turn = try_m(ch, "performed_action_this_turn")
                rec.fought_in_battle = try_m(ch, "fought_in_battle")
                rec.won_battle = try_m(ch, "won_battle")
                -- Omit ch:routed_in_battle() & ch:body_guard_casulties(): NULL dereference crash risk in Empire.Retail.dll.
                rec.movement_per_turn = try_m(ch, "action_points_per_turn")
                rec.turns_in_own_regions = try_m(ch, "turns_in_own_regions")
                rec.battles_fought = try_m(ch, "battles_fought")
                rec.battles_won = try_m(ch, "battles_won")
                rec.offensive_battles_fought = try_m(ch, "offensive_battles_fought")
                rec.offensive_battles_won = try_m(ch, "offensive_battles_won")
                rec.defensive_battles_fought = try_m(ch, "defensive_battles_fought")
                rec.defensive_battles_won = try_m(ch, "defensive_battles_won")
                rec.offensive_sieges_fought = try_m(ch, "offensive_sieges_fought")
                rec.offensive_sieges_won = try_m(ch, "offensive_sieges_won")
                rec.defensive_sieges_fought = try_m(ch, "defensive_sieges_fought")
                rec.defensive_sieges_won = try_m(ch, "defensive_sieges_won")
                rec.offensive_naval_battles_fought = try_m(ch, "offensive_naval_battles_fought")
                rec.offensive_naval_battles_won = try_m(ch, "offensive_naval_battles_won")
                rec.defensive_naval_battles_fought = try_m(ch, "defensive_naval_battles_fought")
                rec.defensive_naval_battles_won = try_m(ch, "defensive_naval_battles_won")
                rec.offensive_ambush_battles_fought = try_m(ch, "offensive_ambush_battles_fought")
                rec.offensive_ambush_battles_won = try_m(ch, "offensive_ambush_battles_won")
                rec.defensive_ambush_battles_fought = try_m(ch, "defensive_ambush_battles_fought")
                rec.defensive_ambush_battles_won = try_m(ch, "defensive_ambush_battles_won")
                rec.percentage_of_own_alliance_killed = try_m(ch, "percentage_of_own_alliance_killed")
                rec.number_of_traits = try_m(ch, "number_of_traits")
                rec.come_of_age = not_null(fm) and try_m(fm, "come_of_age") or nil
                rec.has_father = not_null(fm) and try_m(fm, "has_father") or nil
                rec.has_mother = not_null(fm) and try_m(fm, "has_mother") or nil
            end
            out[#out + 1] = rec
        end
    end
    return out
end

local function collect_forces(faction, seen_units, seen_buildings, full)
    local out = arr({})
    local mlist = try_m(faction, "military_force_list")
    if not not_null(mlist) then return out end
    for i = 0, mlist:num_items() - 1 do
        local mf = mlist:item_at(i)
        if not_null(mf) then
            local general_cqi = nil
            if try_m(mf, "has_general") then
                local ch = try_m(mf, "general_character")
                if not_null(ch) then general_cqi = try_m(ch, "cqi") end
            end

            local gar_reg = nil
            local is_garrison = try_m(mf, "has_garrison_residence")
            if is_garrison then
                local gr = try_m(mf, "garrison_residence")
                if not_null(gr) then
                    local r = try_m(gr, "region")
                    if not_null(r) then gar_reg = try_m(r, "name") end
                end
            end

            local embedded = nil
            if full then
                embedded = arr({})
                local eclist = try_m(mf, "character_list")
                if not_null(eclist) then
                    for c = 0, eclist:num_items() - 1 do
                        local ec = eclist:item_at(c)
                        if not_null(ec) then embedded[#embedded + 1] = try_m(ec, "cqi") end
                    end
                end
            end

            local units = arr({})
            local ulist = try_m(mf, "unit_list")
            if not_null(ulist) then
                for u = 0, ulist:num_items() - 1 do
                    local unit = ulist:item_at(u)
                    if not_null(unit) then
                        local ukey = try_m(unit, "unit_key")
                        if ukey then seen_units[ukey] = true end
                        local fc = try_m(unit, "has_force_commander") and try_m(unit, "force_commander") or nil
                        local uc = try_m(unit, "has_unit_commander") and try_m(unit, "unit_commander") or nil
                        local urec = {
                            index = u,
                            cqi = try_m(unit, "command_queue_index"),
                            key = ukey,
                            class = try_m(unit, "unit_class"),
                            category = try_m(unit, "unit_category"),
                            strength_pct = try_m(unit, "percentage_proportion_of_full_strength"),
                            is_naval = try_m(unit, "is_naval_unit"),
                            force_commander_cqi = not_null(fc) and try_m(fc, "cqi") or nil,
                            unit_commander_cqi = not_null(uc) and try_m(uc, "cqi") or nil,
                        }
                        if full then
                            urec.is_land = try_m(unit, "is_land_unit")
                            urec.can_upgrade = try_m(unit, "can_upgrade_unit")
                            urec.can_upgrade_equipment = try_m(unit, "can_upgrade_unit_equipment")
                        end
                        units[#units + 1] = urec
                    end
                end
            end

            local rec = {
                force_cqi = mf:command_queue_index(),
                is_army = try_m(mf, "is_army"),
                is_navy = try_m(mf, "is_navy"),
                general_cqi = general_cqi,
                is_garrison = is_garrison,
                garrison_region = gar_reg,
                stance = try_m(mf, "active_stance"),
                upkeep = try_m(mf, "upkeep"),
                units = units,
            }
            if full then
                local is_horde = try_m(mf, "is_horde")
                local horde_buildings = arr({})
                if is_horde then
                    local mblist = try_m(mf, "buildings")
                    if not_null(mblist) then
                        local n = try_m(mblist, "num_items")
                        if type(n) == "number" then
                            for b = 0, n - 1 do
                                local bld = try_m(mblist, "item_at", b)
                                if not_null(bld) then
                                    local bname = try_m(bld, "name")
                                    if bname then
                                        seen_buildings[bname] = true
                                        horde_buildings[#horde_buildings + 1] = bname
                                    end
                                end
                            end
                        end
                    end
                end
                rec.is_horde = is_horde
                rec.contains_mercenaries = try_m(mf, "contains_mercenaries")
                rec.embedded_character_cqis = embedded
                rec.horde_buildings = #horde_buildings > 0 and horde_buildings or nil
            end
            out[#out + 1] = rec
        end
    end
    return out
end

local function collect_regions(world, seen_buildings, full)
    local out = arr({})
    local rm = try_m(world, "region_manager")
    local rlist = not_null(rm) and try_m(rm, "region_list") or nil
    if not not_null(rlist) then return out end
    local has_rw = twase and type(twase.region_wealth) == "function"
    local has_rp = full and twase and type(twase.region_province) == "function"
    for i = 0, rlist:num_items() - 1 do
        local r = rlist:item_at(i)
        if not_null(r) then
            local key = r:name()
            local static = REGION_STATIC_CACHE[key]
            local owner = try_m(r, "owning_faction")
            local settle = try_m(r, "settlement")
            local gov_cqi = try_m(r, "has_governor")
                and try_m(try_m(r, "governor"), "cqi") or nil

            local gar = try_m(r, "garrison_residence")
            local gar_army = (not_null(gar) and try_m(gar, "has_army"))
                and try_m(try_m(gar, "army"), "command_queue_index") or nil
            local gar_navy = (not_null(gar) and try_m(gar, "has_navy"))
                and try_m(try_m(gar, "navy"), "command_queue_index") or nil

            if static == nil then
                local adj = arr({})
                local alist = try_m(r, "adjacent_region_list")
                if not_null(alist) then
                    for j = 0, alist:num_items() - 1 do
                        adj[#adj + 1] = alist:item_at(j):name()
                    end
                end
                static = {
                    name = loc("regions_onscreen_" .. key),
                    x = not_null(settle) and try_m(settle, "logical_position_x") or nil,
                    y = not_null(settle) and try_m(settle, "logical_position_y") or nil,
                    adjacent = adj,
                    slot_meta = nil,
                }
                REGION_STATIC_CACHE[key] = static
            end
            if full and static.display_x == nil and not_null(settle) then
                static.display_x = try_m(settle, "display_position_x")
                static.display_y = try_m(settle, "display_position_y")
            end
            if full and has_rp and static.province == nil then
                static.province = try(twase.region_province, r) or false
            end

            local slots = arr({})
            local slist = try_m(r, "slot_list")
            if not_null(slist) then
                local n_slots = slist:num_items()
                local slot_meta = static.slot_meta
                if slot_meta == nil or #slot_meta ~= n_slots then
                    slot_meta = {}
                    for s = 0, n_slots - 1 do
                        local slot = slist:item_at(s)
                        slot_meta[s + 1] = not_null(slot)
                            and { name = try_m(slot, "name"), type = try_m(slot, "type") }
                            or false
                    end
                    static.slot_meta = slot_meta
                end
                for s = 0, n_slots - 1 do
                    local slot = slist:item_at(s)
                    if not_null(slot) then
                        local has_b = try_m(slot, "has_building")
                        local b_info = nil
                        if has_b then
                            local bld = try_m(slot, "building")
                            if not_null(bld) then
                                local bname = try_m(bld, "name")
                                if bname then seen_buildings[bname] = true end
                                b_info = {
                                    key = bname,
                                    chain = try_m(bld, "chain"),
                                    health_pct = try_m(bld, "percent_health"),
                                }
                                if full then
                                    b_info.superchain = try_m(bld, "superchain")
                                end
                            end
                        end
                        local sm = slot_meta[s + 1]
                        slots[#slots + 1] = {
                            name = (type(sm) == "table") and sm.name or try_m(slot, "name"),
                            type = (type(sm) == "table") and sm.type or try_m(slot, "type"),
                            has_building = has_b,
                            building = b_info,
                        }
                    end
                end
            end

            local wealth, wealth_breakdown = nil, nil
            if has_rw then
                local ok, w, wb = pcall(twase.region_wealth, r)
                if ok then wealth, wealth_breakdown = w, wb end
            end

            local under_siege, can_assault = nil, nil
            if not_null(gar) then
                local us = try_m(gar, "is_under_siege")
                if type(us) == "boolean" then under_siege = us end
                local ca = try_m(gar, "can_assault")
                if type(ca) == "boolean" then can_assault = ca end
            end

            local rec = {
                key = key,
                name = static.name,
                owner = not_null(owner) and try_m(owner, "name") or nil,
                x = static.x,
                y = static.y,
                governor_cqi = gov_cqi,
                public_order = try_m(r, "public_order"),
                sanitation = try_m(r, "sanitation"),
                squalor = try_m(r, "squalor"),
                town_wealth_growth = try_m(r, "town_wealth_growth"),
                wealth = wealth,
                under_siege = under_siege,
                can_assault = can_assault,
                garrison_unit_count = not_null(gar) and try_m(gar, "unit_count") or nil,
                garrison_army_cqi = gar_army,
                garrison_navy_cqi = gar_navy,
                slots = slots,
                adjacent = static.adjacent,
            }
            if full then
                local settle_cmd = (not_null(settle) and try_m(settle, "has_commander"))
                    and try_m(try_m(settle, "commander"), "cqi") or nil
                local gar_buildings = arr({})
                if not_null(gar) then
                    local gblist = try_m(gar, "buildings")
                    if not_null(gblist) then
                        local gn = try_m(gblist, "num_items")
                        if type(gn) == "number" then
                            for gb = 0, gn - 1 do
                                local bld = try_m(gblist, "item_at", gb)
                                if not_null(bld) then
                                    local bname = try_m(bld, "name")
                                    if bname then
                                        seen_buildings[bname] = true
                                        gar_buildings[#gar_buildings + 1] = bname
                                    end
                                end
                            end
                        end
                    end
                end
                rec.province = (static.province ~= false) and static.province or nil
                rec.display_x = static.display_x
                rec.display_y = static.display_y
                rec.settlement_commander_cqi = settle_cmd
                rec.wealth_change_percent = try_m(r, "region_wealth_change_percent")
                rec.majority_religion = try_m(r, "majority_religion")
                rec.majority_religion_percentage = try_m(r, "majority_religion_percentage")
                rec.last_building_constructed = try_m(r, "last_building_constructed_key")
                rec.num_buildings = try_m(r, "num_buildings")
                rec.wealth_breakdown = wealth_breakdown
                rec.garrison_buildings = #gar_buildings > 0 and gar_buildings or nil
            end
            out[#out + 1] = rec
        end
    end
    return out
end

local function collect_pending_battle(model, event_battle)
    local pb = not_null(event_battle) and event_battle or try(function() return model:pending_battle() end)
    if not not_null(pb) then return nil end
    local active = try(function() return pb:is_active() end)
    if not active and not not_null(event_battle) then return { is_active = false } end
    local garrison = try(function() return pb:contested_garrison() end)
    return {
        is_active = active,
        contested_region = not_null(garrison) and try(function() return garrison:region():name() end) or nil,
        battle_type = try(function() return pb:battle_type() end),
        siege_battle = try(function() return pb:seige_battle() end),
        naval_battle = try(function() return pb:naval_battle() end),
        ambush_battle = try(function() return pb:ambush_battle() end),
        failed_ambush_battle = try(function() return pb:failed_ambush_battle() end),
        night_battle = try(function() return pb:night_battle() end),
        has_contested_garrison = try(function() return pb:has_contested_garrison() end),
        attacker_cqi = try(function() return pb:has_attacker() end) and try(function() return pb:attacker():cqi() end) or nil,
        defender_cqi = try(function() return pb:has_defender() end) and try(function() return pb:defender():cqi() end) or nil,
        attacker_strength = try(function() return pb:attacker_strength() end),
        defender_strength = try(function() return pb:defender_strength() end),
        attacker_is_stronger = try(function() return pb:attacker_is_stronger() end),
        attacker_battle_result = try(function() return pb:attacker_battle_result() end),
        defender_battle_result = try(function() return pb:defender_battle_result() end),
        pct_attacker_killed = try(function() return pb:percentage_of_attacker_killed() end),
        pct_defender_killed = try(function() return pb:percentage_of_defender_killed() end),
        pct_attacker_routed = try(function() return pb:percentage_of_attacker_routed() end),
        pct_defender_routed = try(function() return pb:percentage_of_defender_routed() end),
    }
end

local function list_methods(obj)
    if obj == nil then return nil end
    local seen = {}
    local function scan(tbl)
        if type(tbl) ~= "table" then return end
        for k in pairs(tbl) do
            if type(k) == "string" then seen[k] = true end
        end
    end
    scan(obj)
    local ok, mt = pcall(getmetatable, obj)
    if ok and type(mt) == "table" then
        scan(mt)
        scan(mt.__index)
    end
    local out = arr({})
    for k in pairs(seen) do out[#out + 1] = k end
    table.sort(out)
    return out
end

local recent_events = arr({})
local MAX_RECENT_EVENTS = 200
local completed_battle_sequence = 0
local audit_events = arr({})
local MAX_AUDIT_EVENTS = 256
local audit_event_sequence = 0
local audit_event_stream = tostring(try(os.time) or "") .. ":" .. tostring(audit_events)
local AUDIT_EVENTS = {
    CharacterCompletedBattle = true,
    CharacterConvalescedOrKilled = true,
    CharacterBesiegesSettlement = true,
    RegionFactionChangeEvent = true,
    SettlementOccupied = true,
    GarrisonOccupiedEvent = true,
    FactionLeaderDeclaresWar = true,
    FactionLeaderSignsPeaceTreaty = true,
}

local function collect_globals()
    local g = {}
    if type(_G) ~= "table" then return g end
    for k, v in pairs(_G) do
        if type(k) == "string" then
            g[k] = type(v)
        end
    end
    return g
end

local function collect_table_keys(tbl)
    if type(tbl) ~= "table" then return nil end
    local out = arr({})
    for k in pairs(tbl) do
        if type(k) == "string" then out[#out + 1] = k end
    end
    table.sort(out)
    return out
end

local function read_state_text(uic)
    local ok, a, b = pcall(function() return uic:GetStateText() end)
    if not ok then return nil end
    if type(b) == "string" and b ~= "" then return b end
    if type(a) == "string" and a ~= "" then return a end
    return nil
end

local function get_ui_root(cm)
    local root = nil
    if type(cm.ui_root) == "function" then root = try(function() return cm:ui_root() end) end
    if root and (try(function() return root:ChildCount() end) or 0) > 0 then return root end
    if cm.scripting and cm.scripting.m_root and UIComponent ~= nil then
        local alt = try(UIComponent, cm.scripting.m_root)
        if alt then return alt end
    end
    return root
end

local function collect_ui_visible(cm)
    local root = get_ui_root(cm)
    if not root then return nil end

    local root_id = try(function() return root:Id() end)
    local root_children = try(function() return root:ChildCount() end)
    local root_visible = try(function() return root:Visible() end)

    local out = arr({})
    local visited = 0
    local max_nodes = 4000
    local max_depth = 12

    local function walk(node, path, depth)
        if visited >= max_nodes or depth > max_depth or node == nil then return end
        visited = visited + 1
        local vis = try(function() return node:Visible() end)
        if depth > 0 and vis == false then return end

        local id = try(function() return node:Id() end) or ""
        local cur_path = path == "" and id or (id ~= "" and (path .. "/" .. id) or (path .. "/?"))
        local txt = read_state_text(node)
        local tip = try(function() return node:GetTooltipText() end)
        if tip == "" then tip = nil end
        local state = try(function() return node:CurrentState() end)
        if txt or tip then
            out[#out + 1] = {
                path = cur_path,
                id = id ~= "" and id or nil,
                state = (type(state) == "string" and state ~= "") and state or nil,
                text = txt,
                tooltip = tip,
            }
        end

        local n = try(function() return node:ChildCount() end)
        if type(n) == "number" and n > 0 and UIComponent ~= nil then
            for i = 0, n - 1 do
                if visited >= max_nodes then break end
                local cptr = try(function() return node:Find(i) end)
                if cptr ~= nil and cptr ~= 0 then
                    local child = try(UIComponent, cptr)
                    if child ~= nil then
                        walk(child, cur_path, depth + 1)
                    end
                end
            end
        end
    end

    walk(root, "", 0)
    return {
        uic_type = type(UIComponent),
        root_id = root_id,
        root_children = root_children,
        root_visible = root_visible,
        visited = visited,
        items = out,
    }
end

local function collect_live_api(cm, model, world, cai, sample_faction, sample_region, sample_ui)
    local api = {
        cm = list_methods(cm),
        model = list_methods(model),
        world = list_methods(world),
        cai = list_methods(cai),
        pending_battle = list_methods(try(function() return model:pending_battle() end)),
        twase = list_methods(twase),
        CampaignUI = list_methods(CampaignUI),
        UIComponent = list_methods(sample_ui),
    }
    if not_null(sample_faction) then
        api.faction = list_methods(sample_faction)
        local clist = try(function() return sample_faction:character_list() end)
        if not_null(clist) and clist:num_items() > 0 then
            local ch = clist:item_at(0)
            api.character = list_methods(ch)
            local fm = try(function() return ch:family_member() end)
            if not_null(fm) then api.family_member = list_methods(fm) end
        end
        local mlist = try(function() return sample_faction:military_force_list() end)
        if not_null(mlist) and mlist:num_items() > 0 then
            local mf = mlist:item_at(0)
            api.military_force = list_methods(mf)
            local ulist = try(function() return mf:unit_list() end)
            if not_null(ulist) and ulist:num_items() > 0 then
                api.unit = list_methods(ulist:item_at(0))
            end
        end
    end
    if not_null(sample_region) then
        api.region = list_methods(sample_region)
        api.settlement = list_methods(try(function() return sample_region:settlement() end))
        api.garrison_residence = list_methods(try(function() return sample_region:garrison_residence() end))
        local slist = try(function() return sample_region:slot_list() end)
        if not_null(slist) and slist:num_items() > 0 then
            api.slot = list_methods(slist:item_at(0))
            for s = 0, slist:num_items() - 1 do
                local sl = slist:item_at(s)
                if try(function() return sl:has_building() end) then
                    api.building = list_methods(try(function() return sl:building() end))
                    break
                end
            end
        end
    end
    return api
end

local known_attitudes = {}  -- "faction>other" -> last non-zero attitude

local function dump_state(req_id, opts)
    local t0 = os and type(os.clock) == "function" and os.clock() or 0
    opts = opts or {}
    local full = (opts.full == true)
    local focus_set = opts.focus

    local cm = get_cm()
    local model = cm:model()
    local world = model:world()
    local cai = full and try_m(model, "campaign_ai") or nil
    local player_key = try_m(cm, "get_local_faction")

    local seen_units = {}
    local seen_buildings = {}
    local active_ifaces = {}
    local inactive_factions = full and arr({}) or nil

    local seen_faction_keys = {}
    local flist = world:faction_list()
    for i = 0, flist:num_items() - 1 do
        local f = flist:item_at(i)
        if not_null(f) then
            local fname = f:name()
            seen_faction_keys[fname] = true
            local rlist = f:region_list()
            local mlist = f:military_force_list()
            if rlist:num_items() > 0 or mlist:num_items() > 0 then
                active_ifaces[#active_ifaces + 1] = f
            elseif full then
                inactive_factions[#inactive_factions + 1] = fname
            end
        end
    end

    local has_faction_attitude = twase and type(twase.faction_attitude) == "function"
    local has_levy_pool = twase and type(twase.levy_pool) == "function"

    local factions = arr({})
    for i = 1, #active_ifaces do
        local f = active_ifaces[i]
        local key = f:name()
        local is_focus = full or (not focus_set) or (focus_set[key] == true) or (key == player_key)

        local regs = arr({})
        local rlist = f:region_list()
        for j = 0, rlist:num_items() - 1 do regs[#regs + 1] = rlist:item_at(j):name() end

        local war_list, ally_list = arr({}), arr({})
        local trade_list = is_focus and arr({}) or nil
        local attitudes = is_focus and {} or nil
        local cai_stances = full and {} or nil
        for j = 1, #active_ifaces do
            if i ~= j then
                local other = active_ifaces[j]
                local okey = other:name()
                if try_m(f, "at_war_with", other) then war_list[#war_list + 1] = okey end
                if try_m(f, "allied_with", other) then ally_list[#ally_list + 1] = okey end
                if is_focus then
                    if try_m(f, "is_trading_with", other) then trade_list[#trade_list + 1] = okey end
                    if has_faction_attitude then
                        local att = try(twase.faction_attitude, f, other)
                        -- During AI turns the game answers 0 for many pairs; then keep the last real value.
                        local pair = key .. ">" .. okey
                        if att ~= nil and att ~= 0 then known_attitudes[pair] = att end
                        if att ~= nil then attitudes[okey] = known_attitudes[pair] or att end
                    end
                    if full and not_null(cai) then
                        local st = try_m(cai, "strategic_stance_between_factions", key, okey)
                        if st ~= nil and st ~= 0 then cai_stances[okey] = st end
                    end
                end
            end
        end

        local levy = (is_focus and has_levy_pool) and try(twase.levy_pool, key) or nil
        if type(levy) == "table" then
            for _, entry in pairs(levy) do
                if type(entry) == "table" and type(entry.unit) == "string" then
                    seen_units[entry.unit] = true
                end
            end
        end

        local characters = collect_characters(f, full, is_focus)
        local forces = collect_forces(f, seen_units, seen_buildings, full)

        local leader_cqi = nil
        if (full or is_focus) and try_m(f, "has_faction_leader") then
            local fl = try_m(f, "faction_leader")
            if not_null(fl) then leader_cqi = try_m(fl, "cqi") end
        end
        local home_reg = nil
        if (full or is_focus) and try_m(f, "has_home_region") then
            local hr = try_m(f, "home_region")
            if not_null(hr) then home_reg = try_m(hr, "name") end
        end

        local fac_rec = {
            key = key,
            name = loc("factions_screen_name_" .. key),
            cqi = try_m(f, "command_queue_index"),
            is_human = try_m(f, "is_human") or false,
            culture = is_focus and try_m(f, "culture") or nil,
            subculture = is_focus and try_m(f, "subculture") or nil,
            is_horde = is_focus and try_m(f, "is_horde") or nil,
            home_region = home_reg,
            leader_cqi = leader_cqi,
            state_religion = try_m(f, "state_religion"),
            treasury = try_m(f, "treasury") or 0,
            trade_value = try_m(f, "trade_value"),
            tax_level = try_m(f, "tax_level"),
            imperium_level = try_m(f, "imperium_level"),
            at_war = try_m(f, "at_war") or false,
            losing_money = try_m(f, "losing_money"),
            has_food_shortage = try_m(f, "has_food_shortage"),
            trade_route_limit_reached = try_m(f, "trade_route_limit_reached"),
            at_war_with = war_list,
            allied_with = ally_list,
            trading_with = trade_list,
            attitudes = attitudes,
            levy_pool = levy,
            regions = regs,
            characters = characters,
            forces = forces,
        }
        if full then
            fac_rec.is_horde = try_m(f, "is_horde")
            fac_rec.culture = try_m(f, "culture")
            fac_rec.subculture = try_m(f, "subculture")
            fac_rec.state_religion_percentage = try_m(f, "state_religion_percentage")
            fac_rec.treasury_percent = try_m(f, "treasury_percent")
            fac_rec.trade_value_percent = try_m(f, "trade_value_percent")
            fac_rec.upkeep_expenditure_percent = try_m(f, "upkeep_expenditure_percent")
            fac_rec.num_allies = try_m(f, "num_allies")
            fac_rec.num_generals = try_m(f, "num_generals")
            fac_rec.started_war_this_turn = try_m(f, "started_war_this_turn")
            fac_rec.ended_war_this_turn = try_m(f, "ended_war_this_turn")
            fac_rec.research_queue_idle = try_m(f, "research_queue_idle")
            fac_rec.sea_trade_route_raided = try_m(f, "sea_trade_route_raided")
            fac_rec.trade_ship_not_in_trade_node = try_m(f, "trade_ship_not_in_trade_node")
            fac_rec.unused_international_trade_route = try_m(f, "unused_international_trade_route")
            fac_rec.cai_stance_to_player = (not_null(cai) and player_key and key ~= player_key)
                and try_m(cai, "strategic_stance_between_factions", key, player_key) or nil
            fac_rec.cai_stances_nonzero = cai_stances
        end
        factions[#factions + 1] = fac_rec
    end

    -- Export the special "rebels" pseudo-faction safely (it is omitted from world:faction_list()
    -- and crashes Attila if queried for diplomacy/attitudes/CAI metadata, so only read its
    -- regions, characters, and military forces).
    if not seen_faction_keys["rebels"] then
        local reb = nil
        local rm = try_m(world, "region_manager")
        local all_regs = not_null(rm) and try_m(rm, "region_list") or nil
        if not_null(all_regs) then
            for i = 0, all_regs:num_items() - 1 do
                local r = all_regs:item_at(i)
                if not_null(r) then
                    local ow = try_m(r, "owning_faction")
                    if not_null(ow) and try_m(ow, "name") == "rebels" then
                        reb = ow
                        break
                    end
                end
            end
        end
        if not_null(reb) then
            local reb_regs = arr({})
            local rlist = try_m(reb, "region_list")
            if not_null(rlist) then
                for j = 0, rlist:num_items() - 1 do
                    local rr = rlist:item_at(j)
                    if not_null(rr) then reb_regs[#reb_regs + 1] = rr:name() end
                end
            end
            local reb_chars = collect_characters(reb, false, false)
            local reb_forces = collect_forces(reb, seen_units, seen_buildings, false)
            if #reb_regs > 0 or #reb_forces > 0 or #reb_chars > 0 then
                factions[#factions + 1] = {
                    key = "rebels",
                    name = loc("factions_screen_name_rebels") or "Rebels",
                    cqi = try_m(reb, "command_queue_index"),
                    is_human = false,
                    treasury = 0,
                    at_war = true,
                    at_war_with = arr({}),
                    allied_with = arr({}),
                    regions = reb_regs,
                    characters = reb_chars,
                    forces = reb_forces,
                }
            end
        end
    end

    local regions = collect_regions(world, seen_buildings, full)

    local db_units = {}
    if twase and type(twase.unit) == "function" then
        for ukey in pairs(seen_units) do
            local rec = UNIT_DB_CACHE[ukey]
            if rec == nil then
                rec = try(twase.unit, ukey)
                UNIT_DB_CACHE[ukey] = (rec == nil) and false or rec
            end
            if rec then db_units[ukey] = rec end
        end
    end

    local db_buildings = {}
    if twase and type(twase.building_level) == "function" then
        for bkey in pairs(seen_buildings) do
            local rec = BLD_DB_CACHE[bkey]
            if rec == nil then
                rec = try(twase.building_level, bkey)
                BLD_DB_CACHE[bkey] = (rec == nil) and false or rec
            end
            if rec then db_buildings[bkey] = rec end
        end
    end

    local elapsed_ms = os and type(os.clock) == "function" and math.floor((os.clock() - t0) * 1000) or nil

    local state = {
        request_id = req_id,
        elapsed_ms = elapsed_ms,
        campaign_name = cm.name or try_m(model, "campaign_name"),
        turn = model:turn_number(),
        season = model:season(),
        is_player_turn = model:is_player_turn(),
        difficulty_level = try_m(model, "difficulty_level"),
        climate_phase_index = try_m(world, "climate_phase_index"),
        player_faction = player_key,
        pending_battle = collect_pending_battle(model),
        factions = factions,
        regions = regions,
        db_units = db_units,
        db_buildings = db_buildings,
        recent_events = recent_events,
        audit_event_window = {
            stream = audit_event_stream,
            dropped = audit_event_sequence - #audit_events,
            events = audit_events,
        },
    }

    if full then
        local cam_x, cam_y, cam_h, cam_r = nil, nil, nil, nil
        if CampaignUI and type(CampaignUI.GetCameraPosition) == "function" then
            local ok, cx, cy, ch, cr = pcall(CampaignUI.GetCameraPosition)
            if ok then cam_x, cam_y, cam_h, cam_r = cx, cy, ch, cr end
        end
        local sample_region = nil
        local rm = try_m(world, "region_manager")
        local rlist_all = not_null(rm) and try_m(rm, "region_list") or nil
        if not_null(rlist_all) and rlist_all:num_items() > 0 then
            sample_region = rlist_all:item_at(0)
        end
        local sample_ui = type(cm.ui_root) == "function" and try_m(cm, "ui_root") or nil
        state.twase_version = twase and twase.version or nil
        state.is_multiplayer = try_m(model, "is_multiplayer")
        state.campaign_type = try_m(model, "campaign_type")
        state.camera = cam_x and { x = cam_x, y = cam_y, h = cam_h, r = cam_r } or nil
        state.current_ui_tab = (CampaignUI and type(CampaignUI.CurrentTabTypename) == "function")
            and try(CampaignUI.CurrentTabTypename) or nil
        state.saved_values = try_m(cm, "saved_values_to_string")
        state.inactive_factions = inactive_factions
        state.ui_visible = try(collect_ui_visible, cm)
        state.globals = collect_globals()
        state.events_keys = collect_table_keys(events)
        state.main_env_keys = collect_table_keys(main_env)
        state.script_env_keys = collect_table_keys(script_env)
        state.live_api_methods = collect_live_api(cm, model, world, cai, active_ifaces[1], sample_region, sample_ui)
    end

    local payload = encode_state_fast(req_id, state)
    local tmp = DIR .. "/state.json.tmp"
    local dst = DIR .. "/state.json"
    local f = assert(io.open(tmp, "wb"))
    f:write(payload)
    f:close()
    local ok_ren, ren_err = os.rename(tmp, dst)
    if not ok_ren then
        for _ = 1, 5 do
            pcall(os.remove, dst)
            ok_ren, ren_err = os.rename(tmp, dst)
            if ok_ren then break end
        end
    end
    if not ok_ren then
        -- Fallback direct overwrite if Windows reader temporarily held delete lock on dst
        local df = io.open(dst, "wb")
        if df then
            df:write(payload)
            df:close()
            pcall(os.remove, tmp)
            ok_ren = true
        end
    end
    assert(ok_ren, ren_err or "state.json replace failed")
    log_msg("dumped " .. tostring(req_id) .. " (" .. tostring(#payload) .. " bytes, " .. tostring(elapsed_ms) .. "ms)")
end

local function record_event(ev_name, ctx)
    if #recent_events >= MAX_RECENT_EVENTS then
        table.remove(recent_events, 1)
    end
    local cm = try(get_cm)
    local model = cm and try_m(cm, "model") or nil
    local f = ctx and try_m(ctx, "faction") or nil
    local of = ctx and try_m(ctx, "other_faction") or nil
    local r = ctx and try_m(ctx, "region") or nil
    local ch = ctx and try_m(ctx, "character") or nil
    local bld = ctx and try_m(ctx, "building") or nil
    local tech = ctx and try_m(ctx, "technology") or nil
    local char_type = nil
    if not_null(ch) then
        if try_m(ch, "character_type", "spy") then char_type = "spy"
        elseif try_m(ch, "character_type", "dignitary") then char_type = "dignitary"
        elseif try_m(ch, "character_type", "champion") then char_type = "champion"
        elseif try_m(ch, "character_type", "admiral") then char_type = "admiral"
        elseif try_m(ch, "character_type", "general") then char_type = "general"
        end
    end
    local battle = nil
    if ev_name == "CharacterCompletedBattle" then
        local event_battle = ctx and try_m(ctx, "pending_battle") or nil
        if not not_null(event_battle) then
            event_battle = model and try_m(model, "pending_battle") or nil
        end
        if not_null(event_battle) then
            battle = collect_pending_battle(model, event_battle)
            completed_battle_sequence = completed_battle_sequence + 1
            battle.sequence = completed_battle_sequence
        end
    end
    local event = {
        battle = battle,
        turn = model and try_m(model, "turn_number") or nil,
        event = ev_name,
        faction = not_null(f) and try_m(f, "name") or nil,
        other_faction = not_null(of) and try_m(of, "name") or nil,
        region = not_null(r) and try_m(r, "name") or nil,
        char_cqi = not_null(ch) and try_m(ch, "cqi") or nil,
        char_type = char_type,
        building = not_null(bld) and try_m(bld, "name") or nil,
        tech = type(tech) == "string" and tech or nil,
        str = ctx and ctx.string or nil,
    }
    recent_events[#recent_events + 1] = event
    if AUDIT_EVENTS[ev_name] then
        audit_event_sequence = audit_event_sequence + 1
        local audit_event = { audit_sequence = audit_event_sequence }
        for key, value in pairs(event) do
            audit_event[key] = value
        end
        if not_null(ch) then
            local char_faction = try_m(ch, "faction")
            local force = try_m(ch, "military_force")
            audit_event.char_faction = not_null(char_faction) and try_m(char_faction, "name") or nil
            audit_event.force_cqi = not_null(force) and try_m(force, "command_queue_index") or nil
            audit_event.x = try_m(ch, "logical_position_x")
            audit_event.y = try_m(ch, "logical_position_y")
        end
        if #audit_events >= MAX_AUDIT_EVENTS then
            table.remove(audit_events, 1)
        end
        audit_events[#audit_events + 1] = audit_event
    end
end

local function parse_request_spec(raw)
    if type(raw) ~= "string" then return nil, nil end
    local trimmed = raw:match("^%s*(.-)%s*$")
    if not trimmed or trimmed == "" then return nil, nil end
    local req_id = trimmed:match("^([%w%-_]+)")
    if not req_id then return nil, nil end
    -- Avoid string.find(..., 1, true) in Attila's Lua 5.1 build: 4-arg find corrupts the Lua VM stack.
    local has_full = (trimmed:match("%|full=1$") ~= nil or trimmed:match("%|full=1%|") ~= nil)
    local opts = {
        raw = trimmed,
        full = has_full,
        focus = nil,
    }
    local focus_csv = trimmed:match("|focus=([^|%s]+)")
    if focus_csv and focus_csv ~= "" then
        local fset = {}
        for fk in focus_csv:gmatch("([^,]+)") do
            if fk ~= "" then fset[fk] = true end
        end
        if next(fset) ~= nil then
            opts.focus = fset
        end
    end
    return req_id, opts
end

local function check_request()
    local f = io.open(DIR .. "/request.txt", "rb")
    if not f then return end
    local raw = f:read(1024) or ""
    f:close()
    if raw == last_request_file_raw then return end
    local req_id, opts = parse_request_spec(raw)
    if req_id and (opts.raw ~= last_request_raw or req_id ~= last_id) then
        dump_state(req_id, opts)
        last_id = req_id
        last_request_raw = opts.raw
    end
    last_request_file_raw = raw
end

_G.state_reader = {
    dump_state = function(req_id, opts)
        if type(opts) == "string" then
            local parsed_id, parsed_opts = parse_request_spec(opts)
            req_id = parsed_id or req_id
            opts = parsed_opts
        elseif type(req_id) == "string" and req_id:match("%|") ~= nil and opts == nil then
            local parsed_id, parsed_opts = parse_request_spec(req_id)
            if parsed_id then
                req_id = parsed_id
                opts = parsed_opts
            end
        end
        dump_state(req_id or "manual", opts)
    end,
    check_request = check_request,
    parse_request_spec = parse_request_spec,
}

local WATCH_EVENTS = {
    "FactionTurnStart",
    "FactionTurnEnd",
    "RegionFactionChangeEvent",
    "SettlementOccupied",
    "GarrisonOccupiedEvent",
    "CharacterCompletedBattle",
    "PositiveDiplomaticEvent",
    "NegativeDiplomaticEvent",
    "DiplomacyNegotiationStarted",
    "FactionLeaderDeclaresWar",
    "FactionLeaderSignsPeaceTreaty",
    "FactionBecomesVassal",
    "BuildingCompleted",
    "BuildingConstructionIssuedByPlayer",
    "RecruitmentItemIssuedByPlayer",
    "ResearchStarted",
    "ResearchCompleted",
    "GovernorshipTaxRateChanged",
    "CharacterCreated",
    "CharacterConvalescedOrKilled",
    "CharacterCharacterTargetAction",
    "CharacterGarrisonTargetAction",
    "CharacterPerformsActionAgainstFriendlyTarget",
    "CharacterSuccessfulArmyBribe",
    "CharacterSuccessfulConvert",
    "CharacterSuccessfulDemoralise",
    "CharacterSuccessfulInciteRevolt",
    "CharacterEmbarksNavy",
    "CharacterDisembarksNavy",
    "CharacterBesiegesSettlement",
    "GovernorAssignedCharacterEvent",
    "PanelOpenedCampaign",
}

local first_tick_started = false
local function on_first_tick()
    if first_tick_started then return end
    first_tick_started = true
    local cm = get_cm()
    log_msg("first_tick starting")
    local ok, err = pcall(dump_state, "first_tick")
    if not ok then log_msg("FIRST_TICK_ERROR " .. tostring(err)) end
    if cm ~= nil then
        pcall(cm.add_time_trigger, cm, "state_reader_tick", TICK_INTERVAL_SECONDS)
    end
end

local reg_ok, reg_err = pcall(function()
    local cm = get_cm()
    pcall(cm.register_first_tick_callback, cm, on_first_tick)
    cm:add_listener("state_reader_first_tick", "FirstTickAfterWorldCreated", true, on_first_tick, false)
    cm:add_listener("state_reader_ui_created", "UICreated", true, on_first_tick, false)
    cm:add_listener("state_reader_poll", "TimeTrigger",
        function(ctx) return ctx.string == "state_reader_tick" end,
        function()
            local ok, err = xpcall(check_request, function(e)
                local tb = (type(debug) == "table" and type(debug.traceback) == "function") and debug.traceback("", 2) or ""
                return tostring(e) .. " | " .. tostring(tb)
            end)
            if not ok then log_msg("POLL_ERROR " .. tostring(err)) end
            cm:add_time_trigger("state_reader_tick", TICK_INTERVAL_SECONDS)
        end, true)
    for _, ev_name in ipairs(WATCH_EVENTS) do
        pcall(function()
            cm:add_listener("state_reader_ev_" .. ev_name, ev_name, true,
                function(ctx) pcall(record_event, ev_name, ctx) end, true)
        end)
    end
end)
if not reg_ok then log_msg("REGISTER_ERROR " .. tostring(reg_err)) end
