-- battle_bridge/battle_script.lua
-- In-battle file bridge for Total War: ATTILA (battle Lua env, Lua 5.1).
-- Installed by battle_bridge/launch_battle.py, which replaces __LLM_BATTLE_DIR__
-- with the absolute runtime folder (forward slashes).
--
-- Every tick (1 s):
--   * writes <dir>/battle_state.json  (all alliances / armies / units)
--   * reads  <dir>/command.txt        (one command per line, see client.py)
--   * appends results to <dir>/results.txt
-- Commands are plain tokens, never Lua code.

system.ClearRequiredFiles()

local BRIDGE_DIR = "__LLM_BATTLE_DIR__"
local VERSION = "battle_bridge/0.1"

battle = empire_battle:new()

local tick = 0
local phase = "Loading"
local done_ids = {}
local controllers = {}  -- key "a.r.u" -> unit_controller
local io_ok = (type(io) == "table" and type(io.open) == "function")
-- Capture file functions at load time: callbacks may run with different globals.
local io_open = io_ok and io.open or nil
local os_rename = os and os.rename or nil
local os_remove = os and os.remove or nil

local function log(msg)
    msg = "[llm_battle] " .. tostring(msg)
    pcall(print, msg)
    pcall(function() battle:out(msg) end)
end

local function try(fn, ...)
    local ok, res = pcall(fn, ...)
    if ok then return res end
    return nil
end

local function call(obj, name)
    if obj == nil then return nil end
    local ok, res = pcall(function() return obj[name](obj) end)
    if ok then return res end
    return nil
end

-- ---------- tiny JSON encoder ----------
local function esc(s)
    s = string.gsub(s, '[%c"\\]', function(c)
        if c == '"' then return '\\"' end
        if c == "\\" then return "\\\\" end
        if c == "\n" then return "\\n" end
        return string.format("\\u%04x", string.byte(c))
    end)
    return s
end

local function enc(v)
    local t = type(v)
    if t == "nil" then return "null" end
    if t == "boolean" then return v and "true" or "false" end
    if t == "number" then
        -- Attila Lua has no math.huge; NaN fails v == v, +/-inf fails the range check
        if v ~= v or v > 1e30 or v < -1e30 then return "null" end
        return string.format("%.3f", v)
    end
    if t == "string" then return '"' .. esc(v) .. '"' end
    if t == "table" then
        local parts = {}
        if #v > 0 or next(v) == nil then  -- arrays (and empty tables) encode as lists
            for i = 1, #v do parts[#parts + 1] = enc(v[i]) end
            return "[" .. table.concat(parts, ",") .. "]"
        end
        for k, val in pairs(v) do
            parts[#parts + 1] = '"' .. esc(tostring(k)) .. '":' .. enc(val)
        end
        return "{" .. table.concat(parts, ",") .. "}"
    end
    return '"' .. esc(tostring(v)) .. '"'
end

local function write_file(name, text)
    if not io_ok then return false end
    local path = BRIDGE_DIR .. "/" .. name
    local tmp = path .. ".tmp"
    local f = io_open(tmp, "wb")
    if not f then return false end
    f:write(text)
    f:close()
    pcall(os_remove, path)
    local ok = pcall(os_rename, tmp, path)
    return ok
end

local function append_file(name, text)
    if not io_ok then return false end
    local f, err = io_open(BRIDGE_DIR .. "/" .. name, "ab")
    if not f then log("append failed " .. name .. ": " .. tostring(err)); return false end
    f:write(text)
    f:close()
    return true
end

local function read_file(name)
    if not io_ok then return nil end
    local f = io_open(BRIDGE_DIR .. "/" .. name, "rb")
    if not f then return nil end
    local s = f:read("*a")
    f:close()
    return s
end

-- ---------- state ----------
local function vec_xz(vec)
    if vec == nil then return nil end
    return { x = call(vec, "get_x"), z = call(vec, "get_z") }
end

local function unit_at(a, r, u)
    local alliances = call(battle, "alliances")
    local alliance = alliances and try(function() return alliances:item(a) end)
    local armies = call(alliance, "armies")
    local army = armies and try(function() return armies:item(r) end)
    local units = call(army, "units")
    local unit = units and try(function() return units:item(u) end)
    return unit, army
end

local function snapshot()
    local out = {
        version = VERSION, tick = tick, phase = phase,
        game_time = call(battle, "game_time") or try(function() return battle:game_time() end),
        remaining_conflict_time = call(battle, "remaining_conflict_time"),
        is_battle_over = call(battle, "is_battle_over"),
        alliances = {},
    }
    local local_alliance = call(battle, "local_alliance")
    out.local_alliance = local_alliance
    local alliances = call(battle, "alliances")
    local na = alliances and call(alliances, "count") or 0
    for a = 1, na do
        local alliance = alliances:item(a)
        local arec = { index = a, armies = {} }
        local armies = call(alliance, "armies")
        local nr = armies and call(armies, "count") or 0
        for r = 1, nr do
            local army = armies:item(r)
            local rrec = {
                index = r,
                commander_alive = call(army, "is_commander_alive"),
                units = {},
            }
            local units = call(army, "units")
            local nu = units and call(units, "count") or 0
            for u = 1, nu do
                local unit = units:item(u)
                rrec.units[#rrec.units + 1] = {
                    id = a .. "." .. r .. "." .. u,
                    name = call(unit, "name"),
                    type = call(unit, "type"),
                    pos = vec_xz(call(unit, "position")),
                    bearing = call(unit, "bearing"),
                    men = call(unit, "number_of_men_alive"),
                    men_start = call(unit, "initial_number_of_men"),
                    routing = call(unit, "is_routing"),
                    shattered = call(unit, "is_shattered"),
                    moving = call(unit, "is_moving"),
                    idle = call(unit, "is_idle"),
                    under_missile = call(unit, "is_under_missile_attack"),
                    ammo = call(unit, "ammo_left"),
                    kills = call(unit, "number_of_enemies_killed"),
                    cav = call(unit, "is_cavalry"),
                    inf = call(unit, "is_infantry"),
                    art = call(unit, "is_artillery"),
                }
            end
            arec.armies[#arec.armies + 1] = rrec
        end
        out.alliances[#out.alliances + 1] = arec
    end
    return out
end

-- ---------- commands ----------
local function make_vec(x, z)
    local v = battle_vector:new()
    v:set(tonumber(x), 0, tonumber(z))
    return v
end

local function controller_for(id)
    local a, r, u = string.match(id or "", "^(%d+)%.(%d+)%.(%d+)$")
    if not a then return nil, nil, "bad unit id " .. tostring(id) end
    a, r, u = tonumber(a), tonumber(r), tonumber(u)
    local unit, army = unit_at(a, r, u)
    if not unit then return nil, nil, "no unit " .. id end
    local uc = controllers[id]
    if not uc then
        uc = army:create_unit_controller()
        uc:add_units(unit)
        controllers[id] = uc
    end
    return uc, unit, nil
end

local function bool(s) return s == "1" or s == "true" end

-- returns ok, detail
local function run_command(tok)
    local verb = tok[2]
    if verb == "ping" then return true, "pong" end
    if verb == "speed" then
        battle:modify_battle_speed(tonumber(tok[3]) or 1.0)
        return true, "speed " .. tostring(tok[3])
    end
    if verb == "end_phase" then
        battle:end_current_battle_phase()
        return true, "end_current_battle_phase"
    end
    local uc, unit, err = controller_for(tok[3])
    if not uc then return false, err end
    uc:take_control()
    if verb == "move" then           -- move <id> <x> <z> [run]
        uc:goto_location(make_vec(tok[4], tok[5]), bool(tok[6]))
    elseif verb == "attack" then     -- attack <id> <target_id> [run]
        local ta, tr, tu = string.match(tok[4] or "", "^(%d+)%.(%d+)%.(%d+)$")
        local target = ta and unit_at(tonumber(ta), tonumber(tr), tonumber(tu))
        if not target then return false, "no target " .. tostring(tok[4]) end
        uc:attack_unit(target, true, bool(tok[5]))
    elseif verb == "halt" then
        uc:halt()
    elseif verb == "withdraw" then
        uc:withdraw()
    elseif verb == "fire_at_will" then
        uc:fire_at_will(bool(tok[4]))
    elseif verb == "rotate" then
        uc:rotate(tonumber(tok[4]) or 0, bool(tok[5]))
    elseif verb == "release" then
        uc:release_control()
    else
        return false, "unknown verb " .. tostring(verb)
    end
    return true, verb .. " " .. tostring(tok[3])
end

local function poll_commands()
    local text = read_file("command.txt")
    if not text or text == "" then return end
    for line in string.gmatch(text, "[^\r\n]+") do
        local tok = {}
        for w in string.gmatch(line, "%S+") do tok[#tok + 1] = w end
        local id = tok[1]
        if id and tok[2] and not done_ids[id] then
            done_ids[id] = true
            local ok, ok2, detail = pcall(run_command, tok)
            if not ok then ok2, detail = false, tostring(ok2) end
            local rec = enc({ id = id, ok = ok2 and true or false, detail = detail, tick = tick,
                              game_time = call(battle, "game_time") })
            append_file("results.txt", rec .. "\n")
            log("cmd " .. line .. " -> " .. tostring(ok2) .. " " .. tostring(detail))
        end
    end
end

-- ---------- timer & phases ----------
function llm_battle_tick()
    tick = tick + 1
    local ok, err = pcall(poll_commands)
    if not ok then log("poll error " .. tostring(err)) end
    local ok2, snap = pcall(snapshot)
    if not ok2 then log("snapshot error " .. tostring(snap)); return end
    local ok3, text = pcall(enc, snap)
    if not ok3 then log("encode error " .. tostring(text)); return end
    local ok4, written = pcall(write_file, "battle_state.json", text)
    if not (ok4 and written) and (tick <= 3 or tick % 30 == 0) then
        log("state write failed: " .. tostring(written))
    end
end

function llm_battle_phase(event)
    phase = try(function() return event:get_name() end) or "?"
    log("phase " .. tostring(phase))
    local ok, err = pcall(function()
        append_file("results.txt", enc({ id = "_phase", phase = phase, tick = tick }) .. "\n")
    end)
    if not ok then log("phase append error " .. tostring(err)) end
end

battle:register_battle_phase_handler("llm_battle_phase")
battle:register_repeating_timer("llm_battle_tick", 1000)
append_file("results.txt", enc({ id = "_loaded", version = VERSION, io = io_ok }) .. "\n")
log("loaded " .. VERSION .. " io=" .. tostring(io_ok) .. " dir=" .. BRIDGE_DIR)
