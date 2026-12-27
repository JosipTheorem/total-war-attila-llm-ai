-- battle_bridge/battle_script.lua - in-battle file bridge for Total War: ATTILA (battle Lua 5.1).
-- Installed by launch_battle.py, which replaces __LLM_BATTLE_DIR__ with the runtime folder.
-- Every tick (~1 real second): run new lines of command.txt (results -> results.txt), then write
-- battle_state.json. Commands are plain tokens, never Lua. Verbs: see ORDERS / GLOBAL below and
-- battle_bridge/client.py. Engine facts behind each choice: docs/agents/battle_bridge_technical.md.
--
-- Attila battle-Lua rules learned the hard way (live):
--   * no math.huge; errors inside timer/event callbacks vanish silently -> pcall + log everything
--   * timers run on game time: speed < 0.1 stops them for good; after Complete they never fire again
--   * keep big loops to plain calls (4-arg string.find / string.lower / per-item closures in a
--     30k-item loop broke the whole Lua state)

system.ClearRequiredFiles()

local DIR = "__LLM_BATTLE_DIR__"
local VERSION = "battle_bridge/0.4"
battle = empire_battle:new()

local io_open, os_rename, os_remove = io and io.open, os and os.rename, os and os.remove
local unpack = unpack or table.unpack               -- Lua 5.1 global (Attila) / 5.2+ (offline tests)
local tick, phase, speed, tick_ms = 0, "Loading", 1.0, 1000
local done_ids, controllers, panels = {}, {}, {}   -- controllers[sel] = { uc = ..., ids = {["a.r.u"]=true} }
local via = {}                                       -- unit name -> attack_via order still on its first leg
local last_snap = nil                               -- battle objects are torn down at Complete

-- ---------- helpers ----------
local function log(msg) pcall(print, "[llm_battle] " .. tostring(msg)) end

-- Keep both lookup and invocation protected without allocating a table and closure per call.
local function invoke(obj, name, ...) return obj[name](obj, ...) end

local function call(obj, name, ...)                  -- obj:name(...) or nil, never raises
    if obj == nil then return nil end
    local ok, res = pcall(invoke, obj, name, ...)
    if ok then return res end
    return nil
end

local function esc(s)
    return (string.gsub(s, '[%c"\\]', function(c)
        if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" elseif c == "\n" then return "\\n" end
        return string.format("\\u%04x", string.byte(c))
    end))
end

local function enc(v)                               -- minimal JSON encoder
    local t = type(v)
    if t == "nil" then return "null" end
    if t == "boolean" then return v and "true" or "false" end
    if t == "number" then
        if v ~= v or v > 1e30 or v < -1e30 then return "null" end
        return string.format("%.3f", v)
    end
    if t == "string" then return '"' .. esc(v) .. '"' end
    if t ~= "table" then return '"' .. esc(tostring(v)) .. '"' end
    local parts = {}
    if #v > 0 or next(v) == nil then
        for i = 1, #v do parts[#parts + 1] = enc(v[i]) end
        return "[" .. table.concat(parts, ",") .. "]"
    end
    for k, val in pairs(v) do parts[#parts + 1] = '"' .. esc(tostring(k)) .. '":' .. enc(val) end
    return "{" .. table.concat(parts, ",") .. "}"
end

local function read_file(name)
    local f = io_open and io_open(DIR .. "/" .. name, "rb")
    if not f then return nil end
    local s = f:read("*a"); f:close(); return s
end

local function append_file(name, text)
    local f = io_open and io_open(DIR .. "/" .. name, "ab")
    if f then f:write(text); f:close() end
end

local function write_file(name, text)               -- atomic: tmp + rename
    local f = io_open and io_open(DIR .. "/" .. name .. ".tmp", "wb")
    if not f then return end
    f:write(text); f:close()
    pcall(os_remove, DIR .. "/" .. name)
    pcall(os_rename, DIR .. "/" .. name .. ".tmp", DIR .. "/" .. name)
end

local function record(rec) pcall(append_file, "results.txt", enc(rec) .. "\n") end

local function xz(vec) return vec and { x = call(vec, "get_x"), y = call(vec, "get_y"), z = call(vec, "get_z") } or nil end

local function vec(x, z)
    local xn, zn = tonumber(x), tonumber(z)
    if not xn or not zn then error("bad coordinates " .. tostring(x) .. "," .. tostring(z)) end
    local v = battle_vector:new(); v:set(xn, 0, zn); return v
end

local function bool(s) return s == "1" or s == "true" end

local function key(s, what)                          -- db keys are [A-Za-z0-9_]
    if not s or not string.match(s, "^[%w_]+$") then error("bad " .. what .. " " .. tostring(s)) end
    return s
end

-- ---------- engine objects ----------
local function army_at(a, r)
    return call(call(call(call(battle, "alliances"), "item", a), "armies"), "item", r)
end

local function parse_id(id)
    local a, r, u = string.match(id or "", "^(%d+)%.(%d+)%.(%d+)$")
    if a then return tonumber(a), tonumber(r), tonumber(u) end
end

local function unit_by_id(id)
    local a, r, u = parse_id(id)
    return a and call(call(army_at(a, r), "units"), "item", u)
end

local function building(i) return call(call(battle, "buildings"), "item", tonumber(i)) end
local function vehicle(i) return call(call(battle, "assault_equipment"), "vehicle_item", tonumber(i)) end

-- Fortifications on a siege map: ~30k "buildings", mostly props (Londinium: 30,517). Live names:
-- western_fort_small_wall_* (straight / gateway_a = gate / bastion / curves) and tower_western.
local FORT_NAMES = { "_fort_", "fort_", "tower_", "_gate" }
local PROP_NAMES = { "villa", "display", "fountain", "agora", "barricade", "scaffold", "ruin", "rubble",
                     "dead_body", "tent", "street", "screen" }
local fort_index, fort_count = nil, -1               -- rebuilt while empty and the building count changes

local function index_forts(buildings, n)
    local idx = {}
    for i = 1, n do
        local name = call(buildings:item(i), "name")
        if type(name) == "string" and #idx < 300 then
            local keep = false
            for _, p in ipairs(FORT_NAMES) do if string.find(name, p) then keep = true end end
            for _, p in ipairs(PROP_NAMES) do if string.find(name, p) then keep = false end end
            if keep then idx[#idx + 1] = i end
        end
    end
    log("indexed " .. #idx .. " fortification pieces of " .. n)
    return idx
end

-- ---------- state ----------
local function unit_rec(unit, id, alliances, na, a)
    local seen_by = {}                               -- other alliances that can see it (attack needs it)
    for oa = 1, na do
        if oa ~= a and call(unit, "is_visible_to_alliance", alliances:item(oa)) then seen_by[#seen_by + 1] = oa end
    end
    return {
        via = via[call(unit, "name") or ""] ~= nil,  -- still on the way to its attack_via point
        id = id, name = call(unit, "name"), type = call(unit, "type"), pos = xz(call(unit, "position")),
        officer = xz(call(unit, "position_of_officer")), ordered = xz(call(unit, "ordered_position")),
        bearing = call(unit, "bearing"), men = call(unit, "number_of_men_alive"),
        men_start = call(unit, "initial_number_of_men"), routing = call(unit, "is_routing"),
        shattered = call(unit, "is_shattered"), moving = call(unit, "is_moving"), idle = call(unit, "is_idle"),
        under_missile = call(unit, "is_under_missile_attack"), ammo = call(unit, "ammo_left"), range = call(unit, "missile_range"),
        kills = call(unit, "number_of_enemies_killed"), cav = call(unit, "is_cavalry"),
        inf = call(unit, "is_infantry"), art = call(unit, "is_artillery"),
        garrisoned = call(unit, "is_currently_garrisoned"), hidden = call(unit, "is_hidden"),
        leaving = call(unit, "is_leaving_battle"), width = call(unit, "ordered_width"), seen_by = seen_by,
    }
end

local function snapshot()
    local out = { version = VERSION, tick = tick, phase = phase, speed = speed, tick_interval_ms = tick_ms,
                  remaining_conflict_time = call(battle, "remaining_conflict_time"),
                  local_alliance = call(battle, "local_alliance"), panels = panels, alliances = {} }
    local alliances = call(battle, "alliances")
    local na = tonumber(call(alliances, "count")) or 0
    for a = 1, na do
        local armies = call(alliances:item(a), "armies")
        local arec = { index = a, armies = {} }
        for r = 1, tonumber(call(armies, "count")) or 0 do
            local army = armies:item(r)
            local rrec = { index = r, commander_alive = call(army, "is_commander_alive"),
                           handicap = call(army, "army_handicap"), units = {} }  -- difficulty: 1 easy .. -2 very hard
            local units = call(army, "units")
            for u = 1, tonumber(call(units, "count")) or 0 do
                rrec.units[#rrec.units + 1] = unit_rec(units:item(u), a .. "." .. r .. "." .. u, alliances, na, a)
            end
            local reinf = call(army, "get_reinforcement_units")   -- id "a.r.R<i>"
            for i = 1, tonumber(call(reinf, "count")) or 0 do
                local ru = reinf:item(i)
                rrec.reinforcements = rrec.reinforcements or {}
                rrec.reinforcements[i] = { id = a .. "." .. r .. ".R" .. i, type = call(ru, "type"),
                                           men = call(ru, "number_of_men_alive"), pos = xz(call(ru, "position")) }
            end
            arec.armies[#arec.armies + 1] = rrec
        end
        out.alliances[#out.alliances + 1] = arec
    end
    local buildings = call(battle, "buildings")
    local nb = tonumber(call(buildings, "count")) or 0
    if fort_index == nil or (#fort_index == 0 and nb ~= fort_count) then
        fort_index, fort_count = index_forts(buildings, nb), nb
    end
    out.buildings_total = nb
    for _, i in ipairs(fort_index) do                -- i = engine index for attack_building / climb
        local b = buildings:item(i)
        out.buildings = out.buildings or {}
        out.buildings[#out.buildings + 1] = { i = i, name = call(b, "name"), health = call(b, "health"),
            owner = call(b, "alliance_owner_id"), anchor = xz(call(b, "position")),
            pos = xz(call(b, "central_position") or call(b, "position")) }
    end
    local eq = call(battle, "assault_equipment")
    for i = 1, tonumber(call(eq, "vehicle_count")) or 0 do
        out.vehicles = out.vehicles or {}
        out.vehicles[i] = { i = i, pos = xz(call(call(eq, "vehicle_item", i), "position")) }
    end
    return out
end

-- ---------- unit controllers ----------
-- Selector: "1.1.3" (one unit), "1.1.2+1.1.3" (group, one army), "1.1.*" (whole army, any alliance).
-- Taking control stops the native AI from steering those units until they are released.
local function army_count(key)                       -- units in army "a.r" now (ids are slot indices)
    local a, r = string.match(key or "", "^(%d+)%.(%d+)$")
    return a and tonumber(call(call(army_at(tonumber(a), tonumber(r)), "units"), "count")) or -1
end

local stale = {}                                     -- controllers whose ids went stale (roster changed)

local function controller(sel)
    local c = controllers[sel]
    if c then
        -- A unit leaving shifts every later slot (live, Alexandria tick 313): "1.1.11" then names the
        -- old 1.1.12. A cached controller would keep ordering the old unit, so rebuild it.
        if army_count(c.army) == c.count then return c.uc end
        stale[#stale + 1] = c; controllers[sel] = nil
        log("roster of " .. c.army .. " changed; controller for " .. sel .. " rebuilt")
    end
    local army_key, units, ids = nil, {}, {}
    local wa, wr = string.match(sel or "", "^(%d+)%.(%d+)%.%*$")
    if wa then
        army_key = wa .. "." .. wr
        local list = call(army_at(tonumber(wa), tonumber(wr)), "units")
        for i = 1, tonumber(call(list, "count")) or 0 do
            units[#units + 1] = list:item(i); ids[army_key .. "." .. i] = true
        end
    else
        for id in string.gmatch(sel or "", "[^+]+") do
            local a, r = parse_id(id)
            if not a then error("bad unit id " .. id) end
            if army_key and army_key ~= a .. "." .. r then error("a group must be one army: " .. sel) end
            army_key = a .. "." .. r
            units[#units + 1] = unit_by_id(id) or error("no unit " .. id); ids[id] = true
        end
    end
    if #units == 0 then error("no units for " .. tostring(sel)) end
    local a, r = string.match(army_key, "^(%d+)%.(%d+)$")
    local uc = army_at(tonumber(a), tonumber(r)):create_unit_controller()
    for _, u in ipairs(units) do uc:add_units(u) end
    controllers[sel] = { uc = uc, ids = ids, army = army_key, count = army_count(army_key) }
    return uc
end

local function release(sel)                          -- free every controller sharing a unit with sel
    local mine, n = controllers[sel] and controllers[sel].ids or {}, 0
    if not controllers[sel] then                     -- not cached (yet): match by the ids in sel
        local wa, wr = string.match(sel or "", "^(%d+)%.(%d+)%.%*$")
        if wa then
            for i = 1, army_count(wa .. "." .. wr) do mine[wa .. "." .. wr .. "." .. i] = true end
        else
            for id in string.gmatch(sel or "", "[^+]+") do mine[id] = true end
        end
    end
    for s, c in pairs(controllers) do
        local shared = false
        for id in pairs(mine) do if c.ids[id] then shared = true; break end end
        if shared then pcall(function() c.uc:release_control() end); controllers[s] = nil; n = n + 1 end
    end
    local army = string.match(sel or "", "^(%d+%.%d+)%.")
    for i = #stale, 1, -1 do                         -- stale ids can't be matched: free the army's
        if stale[i].army == army then pcall(function() stale[i].uc:release_control() end); table.remove(stale, i); n = n + 1 end
    end
    return n
end

-- Units ordered to `charge` stay in melee mode (no shooting); their next attack/move/place/halt ends it.
-- Keyed by unit name, because ids shift when a unit leaves; groups by their selector.
local in_melee_mode = {}
local ENDS_MELEE_MODE = { attack = true, attack_via = true, move = true, place = true, halt = true }
local KEEPS_VIA = { fire_at_will = true, run = true, shot = true, ability = true, morale = true }
local VIA_M = 30                                     -- this close to the via point the attack starts
local function mode_key(sel)
    local unit = parse_id(sel) and unit_by_id(sel)
    return unit and call(unit, "name") or sel
end

-- Unit orders: t = tokens {id, verb, sel, args...}; every order takes script control first.
local ORDERS = {
    move = function(uc, t) uc:goto_location(vec(t[4], t[5]), bool(t[6])) end,                -- x z [run]
    attack = function(uc, t)                                                                   -- target [run]
        uc:attack_unit(unit_by_id(t[4]) or error("no target " .. tostring(t[4])), true, bool(t[5]))
    end,
    charge = function(uc, t)                                                                   -- target [run]: hand to hand
        local target = unit_by_id(t[4]) or error("no target " .. tostring(t[4]))
        uc:melee(true); in_melee_mode[mode_key(t[3])] = true
        uc:attack_unit(target, true, bool(t[5]))
    end,
    attack_via = function(uc, t)                     -- target x z [run] [charge]: go there first, then attack (via_tick)
        local target = unit_by_id(t[4]) or error("no target " .. tostring(t[4]))
        local unit = unit_by_id(t[3]) or error("attack_via needs one unit id")
        uc:goto_location(vec(t[5], t[6]), bool(t[7]))
        via[call(unit, "name")] = { target = call(target, "name"), x = tonumber(t[5]), z = tonumber(t[6]),
                                    run = t[7] or "1", verb = bool(t[8]) and "charge" or "attack" }
    end,
    attack_location = function(uc, t) uc:attack_location(vec(t[4], t[5]), bool(t[6])) end,   -- x z [run]
    halt = function(uc) uc:halt() end,
    withdraw = function(uc, t) uc:withdraw(t[4] == nil or bool(t[4])) end,                    -- needs the bool
    fire_at_will = function(uc, t) uc:fire_at_will(bool(t[4])) end,
    rotate = function(uc, t) uc:rotate(tonumber(t[4]) or 0, bool(t[5])) end,                  -- degrees [run]
    formation = function(uc, t) uc:change_group_formation(key(t[4], "formation")) end,
    melee = function(uc, t) uc:melee(bool(t[4])) end,
    run = function(uc, t) uc:change_move_speed(bool(t[4])) end,
    ability = function(uc, t) uc:perform_special_ability(key(t[4], "ability")) end,
    shot = function(uc, t) uc:change_shot_type(key(t[4], "shot type")) end,
    morale = function(uc, t)                                                   -- default|fearless|rout
        local m = ({ default = "morale_behavior_default", fearless = "morale_behavior_fearless",
                     rout = "morale_behavior_rout" })[t[4]] or error("morale must be default/fearless/rout")
        uc[m](uc)
    end,
    teleport = function(uc, t) uc:teleport_to_location(vec(t[4], t[5]), tonumber(t[6]) or 0, tonumber(t[7]) or 40) end,
    place = function(uc, t)                          -- place <id> <x|.> <z|.> <deg> [width] [run]; "." = stay
        local unit = unit_by_id(t[3]) or error("place needs one unit id")
        local pos = unit:position()
        local x = t[4] == "." and pos:get_x() or t[4]
        local z = t[5] == "." and pos:get_z() or t[5]
        uc:goto_location_angle_width(vec(x, z), tonumber(t[6]) or 0, tonumber(t[7]) or call(unit, "ordered_width") or 30,
                                     bool(t[8]))
    end,
    -- attack_building <sel> <building> [run] [piece]. Alexandria: ram -> gate piece 2,
    -- ladder -> straight wall piece 1. Keep the old default for artillery.
    attack_building = function(uc, t)
        local piece = tonumber(t[6] or "1")
        if not piece or piece < 1 or piece % 1 ~= 0 then error("expected positive building piece index") end
        uc:attack_building(building(t[4]) or error("no building"), piece, bool(t[5]))
    end,
    climb = function(uc, t) uc:climb_building(building(t[4]) or error("no building"), 1, bool(t[5])) end,
    occupy_vehicle = function(uc, t) uc:occupy_vehicle(vehicle(t[4]) or error("no vehicle"), bool(t[5])) end,
}

local function set_speed(f)                          -- keep ~1 real second per tick (timers count game ms)
    battle:modify_battle_speed(f)
    speed = f
    local ms = math.floor(math.max(100, math.min(1000, 1000 * f)) + 0.5)
    if ms ~= tick_ms then
        pcall(function() battle:unregister_timer("llm_battle_tick") end)
        battle:register_repeating_timer("llm_battle_tick", ms)
        tick_ms = ms
    end
end

-- ---------- battle UI ----------
local function ui(ptr)                                -- UIComponent is a callable table in battle
    if ptr == nil or UIComponent == nil then return nil end
    local ok, c = pcall(UIComponent, ptr)
    return ok and c or nil
end

local function ui_root()
    local layout = ui(call(battle, "ui_component", "layout"))
    return layout and (ui(call(layout, "Parent")) or layout)
end

local function ui_find(comp, id, depth)
    if comp == nil or depth < 0 then return nil end
    if call(comp, "Id") == id then return comp end
    for i = 0, (tonumber(call(comp, "ChildCount")) or 0) - 1 do
        local found = ui_find(ui(call(comp, "Find", i)), id, depth - 1)
        if found then return found end
    end
end

local function ui_list(comp, depth, out, prefix)     -- visible components: "path [state]"
    if comp == nil or depth < 0 or #out >= 200 then return out end
    local path = prefix .. "/" .. tostring(call(comp, "Id"))
    if call(comp, "Visible") then out[#out + 1] = path .. " [" .. tostring(call(comp, "CurrentState")) .. "]" end
    for i = 0, (tonumber(call(comp, "ChildCount")) or 0) - 1 do ui_list(ui(call(comp, "Find", i)), depth - 1, out, path) end
    return out
end

local ui_lookup
function ui_lookup(name)                      -- "component" or "component/child id" (unit cards share ids)
    local parent, child = string.match(name or "", "^([^/]+)/(.+)$")
    if parent then return ui_find(ui_lookup(parent), child, 6) end
    return ui(call(battle, "ui_component", name)) or ui_find(ui_root(), name, 12)
end

-- Typed tokens for `try`/`try_unit` from t[first] on: b:<i>|v:<i>|n:<num>|s:<key>|u:<id>|p:<x>:<z>|t|f
local function typed_args(t, first)
    local args = {}
    for i = first, #t do
        local kind, val = string.match(t[i], "^(%a):(.+)$")
        local px, pz = string.match(val or "", "^([%-%d%.]+):([%-%d%.]+)$")
        args[#args + 1] = (kind == "b" and building(val)) or (kind == "v" and vehicle(val))
                          or (kind == "n" and tonumber(val)) or (kind == "s" and val)
                          or (kind == "u" and unit_by_id(val)) or (kind == "p" and px and vec(px, pz))
                          or (t[i] == "t") or false
    end
    return args
end

-- Verbs that are not unit orders.
local GLOBAL = {
    ping = function() return "pong" end,
    speed = function(t)                              -- 0.1..4; lower freezes the timer for good
        local f = tonumber(t[3])
        if not f or f < 0.1 or f > 4 then error("speed must be 0.1..4 (lower freezes the bridge)") end
        set_speed(f); return "speed " .. f
    end,
    end_phase = function() battle:end_current_battle_phase(); return "end_current_battle_phase" end,
    release = function(t) return "release " .. t[3] .. " (" .. release(t[3]) .. " controllers)" end,
    reinforce = function(t)                          -- reinforce <a.r.R<i>> [0|1]
        local a, r, i = string.match(t[3] or "", "^(%d+)%.(%d+)%.R(%d+)$")
        local ru = a and call(call(army_at(tonumber(a), tonumber(r)), "get_reinforcement_units"), "item", tonumber(i))
        if not ru then error("no reinforcement " .. tostring(t[3])) end
        ru:deploy_reinforcement(t[4] == nil or bool(t[4])); return "deploy_reinforcement " .. t[3]
    end,
    can_ability = function(t)                        -- can_ability <id> <k1+k2..>
        local unit = unit_by_id(t[3]) or error("can_ability needs one unit id")
        local yes = {}
        for k in string.gmatch(t[4] or "", "[^+]+") do
            if call(unit, "can_perform_special_ability", k) then yes[#yes + 1] = k end
        end
        return "can:" .. table.concat(yes, "+")
    end,
    ability_state = function(t)                      -- ability_state <id> <k1+k2..>: per key can 1/0 + current
        local unit = unit_by_id(t[3]) or error("ability_state needs one unit id")
        local parts = {}
        for k in string.gmatch(t[4] or "", "[^+]+") do
            local ok, can = pcall(invoke, unit, "can_perform_special_ability", k)
            parts[#parts + 1] = k .. "=" .. (ok and (can and "1" or "0") or "err")
        end
        return table.concat(parts, ",") .. ";current=" .. tostring(call(unit, "current_special_ability"))
    end,
    methods = function(t)                            -- methods unit <id> | uc <sel> | vehicle <i> | equipment | building <i> | battle
        local k, v = t[3], t[4]
        local obj = (k == "unit" and unit_by_id(v)) or (k == "uc" and controller(v)) or (k == "vehicle" and vehicle(v))
                    or (k == "equipment" and call(battle, "assault_equipment")) or (k == "building" and building(v))
                    or (k == "battle" and battle)
        if not obj then error("methods: nothing for " .. tostring(k) .. " " .. tostring(v)) end
        local names, seen = {}, {}
        local function add(tbl)
            if type(tbl) ~= "table" then return end
            for name in pairs(tbl) do
                if type(name) == "string" and not seen[name] then seen[name] = true; names[#names + 1] = name end
            end
        end
        local mt = getmetatable(obj)
        if type(obj) == "table" then add(obj) end
        if type(mt) == "table" then add(mt); add(mt.__index) end
        table.sort(names)
        return type(obj) .. ": " .. table.concat(names, " ")
    end,
    try = function(t)                                -- try <sel> <uc method> [b:<i>|v:<i>|n:<num>|s:<key>|u:<id>|p:<x>:<z>|t|f ...]
        local uc = controller(t[3])
        local fn = uc[t[4]] or error("no unit_controller method " .. tostring(t[4]))
        local ok, err = pcall(fn, uc, unpack(typed_args(t, 5)))
        return t[4] .. (ok and " ok" or (" error: " .. tostring(err)))
    end,
    try_unit = function(t)                           -- try_unit <id> <unit method> [typed args]: returns its value
        local unit = unit_by_id(t[3]) or error("try_unit needs one unit id")
        local ok, value = pcall(invoke, unit, t[4], unpack(typed_args(t, 5)))
        return t[4] .. (ok and "=" or " error: ") .. tostring(value)
    end,
    building_names = function()                      -- distinct building names on the map (diagnostics)
        local b = call(battle, "buildings")
        local counts, order = {}, {}
        for i = 1, tonumber(call(b, "count")) or 0 do
            local name = call(b:item(i), "name")
            if type(name) == "string" then
                if not counts[name] then counts[name] = 0; order[#order + 1] = name end
                counts[name] = counts[name] + 1
            end
        end
        local parts = {}
        for _, n in ipairs(order) do parts[#parts + 1] = n .. "=" .. counts[n] end
        return table.concat(parts, " ")
    end,
    ui_dump = function(t)                            -- ui_dump <component|root> [depth]
        local comp = (t[3] == nil or t[3] == "root") and ui_root() or ui_lookup(t[3])
        if not comp then error("ui component not found " .. tostring(t[3])) end
        return table.concat(ui_list(comp, tonumber(t[4]) or 6, {}, ""), " | ")
    end,
    ui_click = function(t)
        local comp = ui_lookup(t[3] or "") or error("ui component not found " .. tostring(t[3]))
        return "clicked " .. t[3] .. " -> " .. tostring(call(comp, "SimulateLClick"))
    end,
}

local function run_command(t)
    local verb = t[2]
    if GLOBAL[verb] then return GLOBAL[verb](t) end
    local order = ORDERS[verb] or error("unknown verb " .. tostring(verb))
    local uc = controller(t[3])
    uc:take_control()
    if ENDS_MELEE_MODE[verb] and in_melee_mode[mode_key(t[3])] then
        uc:melee(false); in_melee_mode[mode_key(t[3])] = nil
    end
    if not KEEPS_VIA[verb] then via[mode_key(t[3])] = nil end   -- a new order replaces the whole attack_via
    order(uc, t)
    return verb .. " " .. t[3]
end

local function find_unit(name)                       -- unit, id, alliance index by script name (ids shift)
    local alliances = call(battle, "alliances")
    for a = 1, tonumber(call(alliances, "count")) or 0 do
        local armies = call(alliances:item(a), "armies")
        for r = 1, tonumber(call(armies, "count")) or 0 do
            local units = call(armies:item(r), "units")
            for u = 1, tonumber(call(units, "count")) or 0 do
                if call(units:item(u), "name") == name then return units:item(u), a .. "." .. r .. "." .. u, a end
            end
        end
    end
end

-- Second leg of attack_via: at the point, attack as soon as the target can be seen (orders on unseen units do nothing).
local function via_tick()
    local names = {}
    for name in pairs(via) do names[#names + 1] = name end
    for _, name in ipairs(names) do
        local v = via[name]
        local unit, id, side = find_unit(name)
        local target, target_id = find_unit(v.target)
        if not unit or not target or call(unit, "is_routing") or (tonumber(call(target, "number_of_men_alive")) or 0) <= 0 then
            via[name] = nil
        else
            local p = xz(call(unit, "position"))
            local near = (p.x - v.x) ^ 2 + (p.z - v.z) ^ 2 <= VIA_M ^ 2
            if near and call(target, "is_visible_to_alliance", call(call(battle, "alliances"), "item", side)) then
                local ok, detail = pcall(run_command, { "_via", v.verb, id, target_id, v.run })   -- also clears via[name]
                if not ok then via[name] = nil end
                record({ id = "_via", ok = ok, detail = tostring(detail), unit = name, target = v.target, tick = tick })
            end
        end
    end
end

local function poll_commands()
    for line in string.gmatch(read_file("command.txt") or "", "[^\r\n]+") do
        local id = string.match(line, "^%s*(%S+)%s+%S")
        if id and not done_ids[id] then
            local t = {}
            for w in string.gmatch(line, "%S+") do t[#t + 1] = w end
            done_ids[id] = true
            local ok, detail = pcall(run_command, t)
            record({ id = id, ok = ok, detail = tostring(detail), tick = tick })
            log("cmd " .. line .. " -> " .. tostring(ok) .. " " .. tostring(detail))
        end
    end
end

-- ---------- timer, phases, results screen ----------
function llm_battle_tick()
    tick = tick + 1
    local ok, err = pcall(poll_commands)
    if not ok then log("poll error " .. tostring(err)) end
    local okv, errv = pcall(via_tick)
    if not okv then log("via error " .. tostring(errv)) end
    local ok2, snap = pcall(snapshot)
    if not ok2 then log("snapshot error " .. tostring(snap)); return end
    if #snap.alliances > 0 then last_snap = snap end
    local ok3, err3 = pcall(function() write_file("battle_state.json", enc(snap)) end)
    if not ok3 then log("state write error " .. tostring(err3)) end
end

function llm_battle_phase(event)
    phase = call(event, "get_name") or "?"
    log("phase " .. phase)
    record({ id = "_phase", phase = phase, tick = tick })
end

-- Winner: the alliance with the most standing (not routing) men in the last snapshot. The
-- "Battle Results" command event never fired in our runs; the results screen's faction_flag
-- ("loser" when alliance 1 lost) is recorded as a second signal.
local function battle_end_record(snap)
    local men, winner, best = {}, nil, -1
    for _, a in ipairs(snap.alliances) do
        local alive, standing = 0, 0
        for _, r in ipairs(a.armies) do
            for _, u in ipairs(r.units) do
                alive = alive + (u.men or 0)
                if not u.routing and not u.shattered then standing = standing + (u.men or 0) end
            end
        end
        men[#men + 1] = { alliance = a.index, men = alive, standing = standing }
        if standing > best then winner, best = a.index, standing end
    end
    return { id = "_battle_end", tick = tick, men = men, winner = winner }
end

-- The timer is dead once the battle reaches Complete, so the results screen is handled inside
-- the PanelOpenedBattle event: final state + winner, the screen's buttons, optional click.
local function on_results_popup(context)
    if last_snap then
        last_snap.phase = "Complete"; last_snap.panels = panels
        write_file("battle_state.json", enc(last_snap))
        record(battle_end_record(last_snap))
    end
    local comp = ui(context and context.component) or ui_lookup("in_battle_results_popup")
    if not comp then return record({ id = "_results_ui", error = "results popup not available" }) end
    record({ id = "_results_flag", state = call(ui_find(comp, "faction_flag", 6), "CurrentState") })
    record({ id = "_results_ui", tree = table.concat(ui_list(comp, 10, {}, ""), " | ") })
    local target = string.match(read_file("results_click.txt") or "", "^%s*([%w_]+)")
    if target then                                   -- e.g. button_dismiss_results (back to map / exit)
        local btn = ui_find(comp, target, 12)
        record({ id = "_results_click", target = target, found = btn ~= nil, result = tostring(call(btn, "SimulateLClick")) })
    end
end

local function on_panel_opened(context)
    local name = tostring(context and context.string)
    panels[#panels + 1] = name
    log("panel opened " .. name)
    record({ id = "_panel", panel = name, tick = tick })
    if name == "in_battle_results_popup" then
        local ok, err = pcall(on_results_popup, context)
        if not ok then log("results popup error " .. tostring(err)) end
    end
end

-- Recording (record.py): engine command events and unit selection, e.g. orders a human gives by hand,
-- so a working order sequence can be read back. Capped so a long battle can't flood results.txt.
local events_logged = 0
local function log_event(rec)
    if events_logged >= 5000 then return end
    events_logged = events_logged + 1
    rec.tick = tick
    record(rec)
end

function llm_battle_command(event)
    local name = call(event, "get_name")
    if name == "Entity Hit" then return end           -- combat noise: ~30 per second in a siege (live)
    local u, b = call(event, "get_unit"), call(event, "get_building")
    log_event({ id = "_cmd_event", name = name, string1 = call(event, "get_string1"),
                bool1 = call(event, "get_bool1"), unit = u and call(u, "name"), unit_type = u and call(u, "type"),
                pos = xz(call(event, "get_position")), building = b and call(b, "name"),
                building_pos = b and xz(call(b, "position")) })
end

function llm_battle_selection(unit, selected)
    log_event({ id = "_selection", unit = call(unit, "name"), unit_type = call(unit, "type"), selected = selected })
end

pcall(function() battle:register_command_handler("llm_battle_command") end)
pcall(function() battle:register_unit_selection_handler("llm_battle_selection") end)
battle:register_battle_phase_handler("llm_battle_phase")
if type(AddEventCallBack) == "function" then pcall(AddEventCallBack, "PanelOpenedBattle", on_panel_opened) end
battle:register_repeating_timer("llm_battle_tick", 1000)
record({ id = "_loaded", version = VERSION, io = io_open ~= nil })
log("loaded " .. VERSION .. " dir=" .. DIR)
