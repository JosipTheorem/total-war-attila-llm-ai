-- Total War: ATTILA universal state_writer TWASE mod.
-- Strictly JSON-driven (no loadstring/eval/arbitrary Lua execution).
-- Supports immediate and turn-callback execution (FactionTurnStart, CharacterTurnStart, FactionTurnEnd)
-- for Lua campaign_manager orders and validated native state_writer.dll calls.

local json = {}
do
    -- Embedded minimal JSON codec derived from rxi/json.lua (MIT License).
    -- Copyright (c) 2020 rxi - Permission is hereby granted, free of charge, under MIT terms.
    local unpack = table.unpack or unpack
    local escape_char_map = {
        ["\\"] = "\\\\", ["\""] = "\\\"", ["\b"] = "\\b",
        ["\f"] = "\\f", ["\n"] = "\\n", ["\r"] = "\\r", ["\t"] = "\\t",
    }
    local escape_char_map_inv = { ["\\/"] = "/" }
    for k, v in pairs(escape_char_map) do escape_char_map_inv[v] = k end

    local function escape_char(c)
        return escape_char_map[c] or string.format("\\u%04x", c:byte())
    end

    local encode

    local function encode_nil() return "null" end

    local function encode_table(val, stack)
        local res = {}
        stack = stack or {}
        if stack[val] then error("circular reference in json.encode") end
        stack[val] = true
        if rawget(val, 1) ~= nil or next(val) == nil then
            local n = 0
            for k in pairs(val) do
                if type(k) ~= "number" then error("invalid table: mixed or invalid key types") end
                n = n + 1
            end
            if n ~= #val then error("invalid table: sparse array") end
            for _, v in ipairs(val) do table.insert(res, encode(v, stack)) end
            stack[val] = nil
            return "[" .. table.concat(res, ",") .. "]"
        else
            for k, v in pairs(val) do
                if type(k) ~= "string" then error("invalid table: non-string key") end
                table.insert(res, encode(k, stack) .. ":" .. encode(v, stack))
            end
            stack[val] = nil
            return "{" .. table.concat(res, ",") .. "}"
        end
    end

    local function encode_string(val)
        return '"' .. val:gsub('[%z\1-\31\\"]', escape_char) .. '"'
    end

    local function encode_number(val)
        -- Attila's trimmed Lua math library has math.huge == nil; inf - inf is NaN.
        if val ~= val or val - val ~= 0 then
            error("unexpected number value '" .. tostring(val) .. "'")
        end
        return string.format("%.14g", val)
    end

    local type_func_map = {
        ["nil"] = encode_nil,
        ["table"] = encode_table,
        ["string"] = encode_string,
        ["number"] = encode_number,
        ["boolean"] = tostring,
    }

    encode = function(val, stack)
        local t = type(val)
        local f = type_func_map[t]
        if f then return f(val, stack) end
        return encode_string(tostring(val))
    end

    function json.encode(val)
        return encode(val)
    end

    local parse
    local function create_set(...)
        local res = {}
        for i = 1, select("#", ...) do res[select(i, ...)] = true end
        return res
    end
    local space_chars = create_set(" ", "\t", "\r", "\n")
    local delim_chars = create_set(" ", "\t", "\r", "\n", "]", "}", ",")
    local escape_chars = create_set("\\", "/", '"', "b", "f", "n", "r", "t", "u")
    local literals = create_set("true", "false", "null")
    local literal_map = { ["true"] = true, ["false"] = false, ["null"] = nil }

    local function next_char(str, idx, set, negate)
        for i = idx, #str do
            if set[str:sub(i, i)] ~= negate then return i end
        end
        return #str + 1
    end

    local function decode_error(str, idx, msg)
        local line_count, col_count = 1, 1
        for i = 1, idx - 1 do
            col_count = col_count + 1
            if str:sub(i, i) == "\n" then line_count = line_count + 1; col_count = 1 end
        end
        error(string.format("%s at line %d col %d", msg, line_count, col_count))
    end

    local function codepoint_to_utf8(n)
        local f = math.floor
        if n <= 0x7f then return string.char(n)
        elseif n <= 0x7ff then return string.char(f(n / 64) + 192, n % 64 + 128)
        elseif n <= 0xffff then return string.char(f(n / 4096) + 224, f(n % 4096 / 64) + 128, n % 64 + 128)
        elseif n <= 0x10ffff then return string.char(f(n / 262144) + 240, f(n % 262144 / 4096) + 128, f(n % 4096 / 64) + 128, n % 64 + 128)
        end
        error(string.format("invalid unicode codepoint '%x'", n))
    end

    local function parse_unicode_escape(s)
        local n1 = tonumber(s:sub(1, 4), 16)
        local n2 = tonumber(s:sub(7, 10), 16)
        if n2 then
            return codepoint_to_utf8((n1 - 0xd800) * 0x400 + (n2 - 0xdc00) + 0x10000)
        else
            return codepoint_to_utf8(n1)
        end
    end

    local function parse_string(str, i)
        local res, j, k = "", i + 1, i + 1
        while j <= #str do
            local x = str:byte(j)
            if x < 32 then
                decode_error(str, j, "control character in string")
            elseif x == 92 then
                res = res .. str:sub(k, j - 1)
                j = j + 1
                local c = str:sub(j, j)
                if c == "u" then
                    local hex = str:match("^[dD][89aAbB]%x%x\\u%x%x%x%x", j + 1)
                             or str:match("^%x%x%x%x", j + 1)
                             or decode_error(str, j - 1, "invalid unicode escape in string")
                    res = res .. parse_unicode_escape(hex)
                    j = j + #hex
                else
                    if not escape_chars[c] then decode_error(str, j - 1, "invalid escape char '" .. c .. "' in string") end
                    res = res .. escape_char_map_inv["\\" .. c]
                end
                k = j + 1
            elseif x == 34 then
                res = res .. str:sub(k, j - 1)
                return res, j + 1
            end
            j = j + 1
        end
        decode_error(str, i, "expected closing quote for string")
    end

    local function parse_number(str, i)
        local x = next_char(str, i, delim_chars)
        local s = str:sub(i, x - 1)
        local n = tonumber(s)
        if not n then decode_error(str, i, "invalid number '" .. s .. "'") end
        return n, x
    end

    local function parse_literal(str, i)
        local x = next_char(str, i, delim_chars)
        local word = str:sub(i, x - 1)
        if not literals[word] then decode_error(str, i, "invalid literal '" .. word .. "'") end
        return literal_map[word], x
    end

    local function parse_array(str, i)
        local res, n = {}, 1
        i = i + 1
        while 1 do
            local x
            i = next_char(str, i, space_chars, true)
            if str:sub(i, i) == "]" then i = i + 1; break end
            x, i = parse(str, i)
            res[n] = x
            n = n + 1
            i = next_char(str, i, space_chars, true)
            local chr = str:sub(i, i)
            i = i + 1
            if chr == "]" then break end
            if chr ~= "," then decode_error(str, i, "expected ']' or ','") end
        end
        return res, i
    end

    local function parse_object(str, i)
        local res = {}
        i = i + 1
        while 1 do
            local key, val
            i = next_char(str, i, space_chars, true)
            if str:sub(i, i) == "}" then i = i + 1; break end
            if str:sub(i, i) ~= '"' then decode_error(str, i, "expected string for key") end
            key, i = parse(str, i)
            i = next_char(str, i, space_chars, true)
            if str:sub(i, i) ~= ":" then decode_error(str, i, "expected ':' after key") end
            i = next_char(str, i + 1, space_chars, true)
            val, i = parse(str, i)
            res[key] = val
            i = next_char(str, i, space_chars, true)
            local chr = str:sub(i, i)
            i = i + 1
            if chr == "}" then break end
            if chr ~= "," then decode_error(str, i, "expected '}' or ','") end
        end
        return res, i
    end

    local char_func_map = {
        ['"'] = parse_string, ["0"] = parse_number, ["1"] = parse_number, ["2"] = parse_number,
        ["3"] = parse_number, ["4"] = parse_number, ["5"] = parse_number, ["6"] = parse_number,
        ["7"] = parse_number, ["8"] = parse_number, ["9"] = parse_number, ["-"] = parse_number,
        ["t"] = parse_literal, ["f"] = parse_literal, ["n"] = parse_literal,
        ["["] = parse_array, ["{"] = parse_object,
    }

    parse = function(str, idx)
        local chr = str:sub(idx, idx)
        local f = char_func_map[chr]
        if f then return f(str, idx) end
        decode_error(str, idx, "unexpected character '" .. chr .. "'")
    end

    function json.decode(str)
        if type(str) ~= "string" then error("expected argument of type string, got " .. type(str)) end
        local res, idx = parse(str, next_char(str, 1, space_chars, true))
        idx = next_char(str, idx, space_chars, true)
        if idx <= #str then decode_error(str, idx, "trailing garbage") end
        return res
    end
end

local DEFAULT_BASE_DIR = "state_writer"
local POLL_TRIGGER_ID = "state_writer_poll"
local POLL_INTERVAL_SECONDS = 1

local VALID_TURN_PHASES = {
    immediate = true,
    FactionTurnStart = true,
    FactionBeginTurnPhaseNormal = true,
    CharacterTurnStart = true,
    CharacterTurnEnd = true,
    FactionAboutToEndTurn = true,
    FactionTurnEnd = true,
}

local SUPPORTED_ACTIONS = {
    move_to = true,
    attack = true,
    leave_garrison = true,
    join_garrison = true,
    enable_movement_for_character = true,
    disable_movement_for_character = true,
    enable_movement_for_faction = true,
    disable_movement_for_faction = true,
    construct_building = true,
    repair_building = true,
    instantly_dismantle_building = true,
    recruit_unit = true,
    force_change_cai_faction_personality = true,
    force_character_force_into_stance = true,
    replenish_action_points = true,
    zero_action_points = true,
    force_declare_war = true,
    force_make_peace = true,
    faction_offers_peace_to_other_faction = true,
    force_make_trade_agreement = true,
    force_make_vassal = true,
    force_break_non_aggression_pact = true,
    force_break_alliance = true,
    force_break_defensive_alliance = true,
    force_break_military_alliance = true,
    force_diplomacy = true,
    probe_negotiation = true,
    query_treaty = true,
    propose_deal = true,
    enable_diplomacy_hook = true,
    disable_diplomacy_hook = true,
    pop_incoming_offers = true,
    unlock_technology = true,
    set_saved_value = true,
    get_saved_value = true,
    probe_slot = true,
    probe_character_recruit = true,
    probe_siege = true,
    build_siege_equipment = true,
    maintain_siege = true,
    initiate_siege_assault = true,
    probe_force_management = true,
    probe_terrain_map = true,
    disband_unit = true,
    disband_army = true,
    merge_units = true,
    transfer_units = true,
    raise_army = true,
    appoint_general = true,
    inspect = true,
    probe_character_api = true,
    dump_state = true,
    save_experiment_checkpoint = true,
    end_turn = true,
    disable_end_turn = true,
    force_end_turn = true,
    respond_diplomacy = true,
    respond_dilemma = true,
    respond_battle = true,
    clear_pending = true,
    reveal_shroud = true,
    set_camera = true,
    select_strategic_filter = true,
    version = true,
}

local function resolve_base_dir()
    if type(_G.STATE_WRITER_DIR) == "string" and _G.STATE_WRITER_DIR ~= "" then
        return _G.STATE_WRITER_DIR
    end
    local env_dir = os and os.getenv and os.getenv("TW_STATE_WRITER_DIR")
    if type(env_dir) == "string" and env_dir ~= "" then
        return env_dir
    end
    return DEFAULT_BASE_DIR
end

local function join_path(dir, name)
    local clean = tostring(dir):gsub("[/\\]+$", "")
    return clean .. "/" .. name
end

local M = {
    version = "1.0.0",
    session_id = tostring((os and type(os.time) == "function" and os.time()) or 0) .. ":" .. tostring({}),
    base_dir = resolve_base_dir(),
    seen_ids = {},
    pending = {},
    timer_armed = false,
    active_phase = "unknown",
    active_faction = nil,
    active_char_cqi = nil,
    native = nil,
    native_status = nil,
    native_error = nil,
    native_path = nil,
    last_result = nil,
    locked_offer_factions = {},
    turn_start_armies = {},
    turn_start_projects = {},
}

local function log_msg(msg)
    if type(print) == "function" then
        print("[state_writer] " .. tostring(msg))
    end
end

-- Opt-in poll timing probe. Off unless <base_dir>/tick_debug.flag exists; then each poll source
-- (TimeTrigger tick or turn event) appends one line to tick_log.txt. An outside reader stamps
-- wall-clock time, because Lua here has no sub-second wall clock.
M.tick_count = 0
local function tick_debug(kind)
    local flag = io.open(join_path(M.base_dir, "tick_debug.flag"), "rb")
    if not flag then return end
    flag:close()
    M.tick_count = M.tick_count + 1
    local ok_c, cpu = pcall(os.clock)
    local f = io.open(join_path(M.base_dir, "tick_log.txt"), "ab")
    if not f then return end
    f:write(string.format("%d\t%s\t%s\t%s\t%s\n", M.tick_count, tostring(kind), tostring(M.active_phase),
        tostring(M.active_faction), ok_c and string.format("%.3f", cpu) or "nil"))
    f:close()
end

local function read_file(path)
    local f, err = io.open(path, "rb")
    if not f then return nil, err end
    local body = f:read("*a")
    f:close()
    return body
end

local function write_file_atomic(path, content)
    if M.native and type(M.native.write_file_atomic) == "function" then
        local ok_call, ok_nat, nat_msg = pcall(M.native.write_file_atomic, path, content)
        if ok_call and ok_nat then
            return true
        end
    end
    local tmp = path .. ".tmp"
    local f, open_err = io.open(tmp, "wb")
    if not f then
        return false, "open tmp failed: " .. tostring(open_err)
    end
    local ok_w, write_err = f:write(content)
    local ok_c, close_err = f:close()
    if not ok_w or ok_c == false then
        pcall(os.remove, tmp)
        return false, "write failed: " .. tostring(write_err or close_err)
    end
    local ok_r, ren_err = os.rename(tmp, path)
    if not ok_r then
        for _ = 1, 5 do
            pcall(os.remove, path)
            ok_r, ren_err = os.rename(tmp, path)
            if ok_r then break end
        end
    end
    if not ok_r then
        pcall(os.remove, tmp)
        return false, "rename failed: " .. tostring(ren_err)
    end
    return true
end

local function sanitize_id_for_filename(cmd_id)
    if type(cmd_id) ~= "string" or cmd_id == "" then return nil end
    local clean = cmd_id:gsub("[^A-Za-z0-9._-]", "_")
    if clean == "" or clean == "." or clean == ".." then return nil end
    return clean
end

local function write_result(payload)
    M.last_result = payload
    local path = join_path(M.base_dir, "result.json")
    local ok_enc, encoded = pcall(json.encode, payload)
    if not ok_enc then
        local fallback = json.encode({
            command_id = payload.command_id or "",
            status = "error",
            error = "json.encode failed: " .. tostring(encoded),
        })
        write_file_atomic(path, fallback .. "\n")
        log_msg("encode_error command_id=" .. tostring(payload.command_id) .. " err=" .. tostring(encoded))
        return false, encoded
    end
    local line = encoded .. "\n"
    pcall(tick_debug, "result_encoded:" .. tostring(#line))
    local ok_main, err_main = write_file_atomic(path, line)
    pcall(tick_debug, "result_written:" .. tostring(payload.command_id))
    local sid = sanitize_id_for_filename(payload.command_id)
    if sid then
        pcall(write_file_atomic, join_path(M.base_dir, "results/" .. sid .. ".json"), line)
    end
    if payload.status ~= "queued" then
        local first_msg = ""
        if type(payload.actions) == "table" and type(payload.actions[1]) == "table" then
            first_msg = " action=" .. tostring(payload.actions[1].type) .. " ok=" .. tostring(payload.actions[1].ok) .. " msg=" .. tostring(payload.actions[1].message)
        elseif payload.error then
            first_msg = " error=" .. tostring(payload.error)
        end
        log_msg("result command_id=" .. tostring(payload.command_id) .. " status=" .. tostring(payload.status) .. " trigger=" .. tostring(payload.trigger_event) .. first_msg)
    end
    return ok_main, err_main
end

local function resolve_global(name)
    if type(getfenv) == "function" then
        local ok, env = pcall(getfenv, 1)
        if ok and type(env) == "table" and env[name] ~= nil then
            return env[name]
        end
    end
    if type(_G) == "table" then
        if type(_G.script_env) == "table" and _G.script_env[name] ~= nil then
            return _G.script_env[name]
        end
        if _G[name] ~= nil then
            return _G[name]
        end
    end
    return nil
end

local function get_campaign_manager()
    local gcm = resolve_global("get_cm")
    if type(gcm) == "function" then
        local ok, res = pcall(gcm)
        if ok and res ~= nil then return res end
    end
    local cm_tbl = resolve_global("cm")
    if cm_tbl ~= nil then
        return cm_tbl
    end
    return nil
end

local function ensure_native()
    if M.native ~= nil then
        return M.native, M.native_status
    end
    if type(_G.STATE_WRITER_NATIVE_MOCK) == "table" then
        M.native = _G.STATE_WRITER_NATIVE_MOCK
        M.native_path = "mock"
        if type(M.native.version) == "function" then
            local ok_v, flag, info = pcall(M.native.version)
            if ok_v then
                M.native_status = { ok = flag, info = info }
            end
        end
        return M.native, M.native_status
    end
    if not (package and type(package.loadlib) == "function") then
        M.native_error = "package.loadlib unavailable"
        return nil, nil
    end

    local candidates = {}
    if type(_G.STATE_WRITER_DLL_PATH) == "string" and _G.STATE_WRITER_DLL_PATH ~= "" then
        table.insert(candidates, _G.STATE_WRITER_DLL_PATH)
    end
    table.insert(candidates, "state_writer.dll")
    table.insert(candidates, join_path(M.base_dir, "native/build/state_writer.dll"))

    local errs = {}
    for _, path in ipairs(candidates) do
        local loader, load_err = package.loadlib(path, "luaopen_state_writer")
        if type(loader) == "function" then
            local ok_init, mod_tbl = pcall(loader)
            if ok_init and type(mod_tbl) == "table" then
                M.native = mod_tbl
                M.native_path = path
                M.native_error = nil
                if type(mod_tbl.version) == "function" then
                    local ok_v, v_ok, v_info = pcall(mod_tbl.version)
                    if ok_v then
                        M.native_status = { ok = v_ok, info = v_info }
                    end
                end
                return M.native, M.native_status
            else
                table.insert(errs, path .. ": init failed: " .. tostring(mod_tbl))
            end
        else
            table.insert(errs, path .. ": " .. tostring(load_err))
        end
    end
    M.native_error = table.concat(errs, " | ")
    return nil, nil
end

local ALL_DIPLOMACY_TYPES = {
    "trade agreement",
    "military access",
    "military alliance",
    "cancel military access",
    "alliance",
    "regions",
    "technology",
    "state gift",
    "payments",
    "vassal",
    "peace",
    "war",
    "join war",
    "break trade",
    "break alliance",
    "hostages",
    "marriage",
    "non aggression pact",
    "soft military access",
    "hard military access",
    "cancel soft military access",
    "defensive alliance",
    "client state",
    "form confederation",
    "break non aggression pact",
    "break soft military access",
    "break hard military access",
    "break defensive alliance",
    "break vassal",
    "break client state",
    "state gift unilateral",
}

local DIPLOMACY_UNLOCK_MAP = {
    trade_agreement = { "trade agreement" },
    non_aggression_pact = { "non aggression pact" },
    defensive_alliance = { "defensive alliance", "alliance" },
    military_alliance = { "military alliance", "alliance" },
    alliance = { "alliance", "defensive alliance", "military alliance" },
    military_access = { "military access", "soft military access", "hard military access" },
    soft_military_access = { "soft military access", "military access" },
    hard_military_access = { "hard military access", "military access" },
    vassal = { "vassal", "client state" },
    client_state = { "client state", "vassal" },
    peace = { "peace" },
    war = { "war" },
    payments = { "payments", "state gift", "state gift unilateral" },
    state_gift = { "state gift", "state gift unilateral", "payments" },
}

local function resolve_deal_unlock_types(action, spec)
    local out = {}
    local seen = {}
    local function add(dname)
        if not seen[dname] then
            seen[dname] = true
            out[#out + 1] = dname
        end
    end
    if type(spec) == "string" and spec ~= "" then
        for tok in spec:gmatch("[^,]+") do
            local t = tok:match("^%s*(.-)%s*$"):lower():gsub("[%- ]", "_")
            local mapped = DIPLOMACY_UNLOCK_MAP[t]
            if not mapped then
                return ALL_DIPLOMACY_TYPES
            end
            for _, dname in ipairs(mapped) do
                add(dname)
            end
        end
    end
    if (tonumber(action.offer_gold) or 0) > 0 or (tonumber(action.demand_gold) or 0) > 0 then
        for _, dname in ipairs(DIPLOMACY_UNLOCK_MAP.payments) do
            add(dname)
        end
    end
    if #out == 0 then
        return ALL_DIPLOMACY_TYPES
    end
    return out
end

local BLOCKING_UI_NAMES = {
    "end_turn_warning",
    "dilemma",
    "dilemma_popup",
    "popup_pre_battle",
    "popup_battle_results",
    "diplomacy_dropdown",
    "ally_attacked",
    "dialogue_box",
    "ok_cancel_dialog",
    "event_popup",
}

local STANDARD_HUD_ROOTS = {
    ["3d_ui_parent"] = true,
    ["menu_bar"] = true,
    ["layout"] = true,
    ["tooltip"] = true,
    ["cursor"] = true,
}

local function can_call(v)
    local t = type(v)
    return t == "function" or t == "table" or t == "userdata"
end

local function wrap_ui_component(ui_ctor, ptr)
    if ptr == nil or ptr == 0 then return nil end
    if type(ui_ctor) == "function" or type(ui_ctor) == "table" then
        local ok_u, wrapped = pcall(ui_ctor, ptr)
        if ok_u and wrapped ~= nil then
            return wrapped
        end
    end
    if type(ptr) == "table" then
        return ptr
    end
    if type(ptr) == "userdata" then
        local ok_idx = pcall(function() return ptr.Id end)
        if ok_idx then return ptr end
    end
    return nil
end

local function get_ui_root(cm)
    local root = nil
    if cm ~= nil and type(cm.ui_root) == "function" then
        local ok_r, res = pcall(function() return cm:ui_root() end)
        if ok_r then root = res end
    end
    local core_tbl = resolve_global("core")
    if not root and type(core_tbl) == "table" and type(core_tbl.get_ui_root) == "function" then
        local ok_r, res = pcall(core_tbl.get_ui_root, core_tbl)
        if ok_r then root = res end
    end
    local ui_ctor = resolve_global("UIComponent")
    if root then
        local ok_fn, child_count_fn = pcall(function() return root.ChildCount end)
        if ok_fn and type(child_count_fn) == "function" then
            local ok_c, cnt = pcall(child_count_fn, root)
            if ok_c and cnt == 0 and cm ~= nil and type(cm.scripting) == "table" and cm.scripting.m_root then
                local alt = wrap_ui_component(ui_ctor, cm.scripting.m_root)
                if alt ~= nil then root = alt end
            end
        end
    end
    return root
end

local function find_ui_component(root, name)
    if not root or type(name) ~= "string" or name == "" then return nil end
    local comp = nil
    local find_ui = resolve_global("find_uicomponent")
    if can_call(find_ui) then
        local ok_f, c = pcall(find_ui, root, name)
        if ok_f and c ~= nil then comp = c end
    end
    local ui_ctor = resolve_global("UIComponent")
    if not comp then
        local ok_fn, find_fn = pcall(function() return root.Find end)
        if ok_fn and type(find_fn) == "function" then
            local ok_f, ptr = pcall(find_fn, root, name, true)
            if ok_f then
                comp = wrap_ui_component(ui_ctor, ptr)
            end
        end
    end
    return comp
end

local function safe_ui_call(comp, method_name)
    local ok_fn, fn = pcall(function() return comp[method_name] end)
    if not ok_fn or type(fn) ~= "function" then
        return false, nil
    end
    return pcall(fn, comp)
end

local function read_component_snapshot(comp)
    local out = { found = false }
    if not comp then return out end
    out.found = true
    local ok, v
    ok, v = safe_ui_call(comp, "Id")
    if ok then out.id = v end
    ok, v = safe_ui_call(comp, "CurrentState")
    if ok then out.current_state = v end
    ok, v = safe_ui_call(comp, "Visible")
    if ok then out.visible = v end
    ok, v = safe_ui_call(comp, "IsInteractive")
    if ok then out.interactive = v end
    return out
end

local function snapshot_ui(cm)
    local root = get_ui_root(cm)
    if not root then return { found = false }, nil end
    local comp = find_ui_component(root, "button_end_turn")
    return read_component_snapshot(comp), comp
end

local function inspect_ui_panels(cm)
    local root = get_ui_root(cm)
    local visible_panels = {}
    local blocking_ui = {}
    if not root then return visible_panels, blocking_ui end

    local ui_ctor = resolve_global("UIComponent")
    local ok_cc, count_fn = pcall(function() return root.ChildCount end)
    local ok_fd, find_fn = pcall(function() return root.Find end)
    if ok_cc and ok_fd and type(count_fn) == "function" and type(find_fn) == "function" then
        local ok_n, count = pcall(count_fn, root)
        if ok_n and type(count) == "number" then
            for i = 0, count - 1 do
                local ok_f, cptr = pcall(find_fn, root, i)
                if ok_f then
                    local child = wrap_ui_component(ui_ctor, cptr)
                    if child then
                        local snap = read_component_snapshot(child)
                        if snap.visible == true and type(snap.id) == "string" and snap.id ~= "" and not STANDARD_HUD_ROOTS[snap.id] then
                            table.insert(visible_panels, {
                                id = snap.id,
                                current_state = snap.current_state,
                                interactive = snap.interactive,
                            })
                        end
                    end
                end
            end
        end
    end

local function collect_ui_children(comp, ui_ctor, depth)
    local items = {}
    if depth <= 0 or not comp then return items end
    local ok_cc, cc_val = safe_ui_call(comp, "ChildCount")
    local ok_fd, find_fn = pcall(function() return comp.Find end)
    if ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function" then
        local limit = math.min(cc_val, 24)
        for i = 0, limit - 1 do
            local ok_f, cptr = pcall(find_fn, comp, i)
            if ok_f then
                local child = wrap_ui_component(ui_ctor, cptr)
                if child then
                    local csnap = read_component_snapshot(child)
                    local item = {
                        id = csnap.id,
                        visible = csnap.visible,
                        interactive = csnap.interactive,
                        current_state = csnap.current_state,
                    }
                    if depth > 1 then
                        local grand = collect_ui_children(child, ui_ctor, depth - 1)
                        if #grand > 0 then
                            item.children = grand
                        end
                    end
                    table.insert(items, item)
                end
            end
        end
    end
    return items
end

    for _, name in ipairs(BLOCKING_UI_NAMES) do
        local comp = find_ui_component(root, name)
        if comp then
            local snap = read_component_snapshot(comp)
            if snap.visible == true then
                local entry = {
                    id = snap.id or name,
                    current_state = snap.current_state,
                    interactive = snap.interactive,
                    children = collect_ui_children(comp, ui_ctor, 2),
                }
                table.insert(blocking_ui, entry)
            end
        end
    end
    return visible_panels, blocking_ui
end

local function collect_visible_ui_tree(comp, ui_ctor, depth)
    local items = {}
    if depth <= 0 or not comp then return items end
    local ok_cc, cc_val = safe_ui_call(comp, "ChildCount")
    local ok_fd, find_fn = pcall(function() return comp.Find end)
    if ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function" then
        local limit = math.min(cc_val, 32)
        for i = 0, limit - 1 do
            local ok_f, cptr = pcall(find_fn, comp, i)
            if ok_f then
                local child = wrap_ui_component(ui_ctor, cptr)
                if child then
                    local csnap = read_component_snapshot(child)
                    if csnap.visible == true then
                        local item = {
                            id = csnap.id,
                            interactive = csnap.interactive,
                            current_state = csnap.current_state,
                        }
                        local ok_tx, tx = safe_ui_call(child, "GetStateText")
                        if ok_tx and type(tx) == "string" and tx ~= "" then
                            item.text = tx
                        end
                        local ok_pos, px, py = safe_ui_call(child, "Position")
                        local ok_dim, dw, dh = safe_ui_call(child, "Dimensions")
                        if ok_pos and type(px) == "number" and ok_dim and type(dw) == "number" then
                            item.pos = { x = px, y = py, w = dw, h = dh }
                        end
                        if depth > 1 then
                            local grand = collect_visible_ui_tree(child, ui_ctor, depth - 1)
                            if #grand > 0 then
                                item.children = grand
                            end
                        end
                        table.insert(items, item)
                    end
                end
            end
        end
    end
    return items
end

local function click_ui_component(target_btn, target_snap, label, root)
    local ok_pos, px, py = safe_ui_call(target_btn, "Position")
    local ok_dim, dw, dh = safe_ui_call(target_btn, "Dimensions")
    local rw, rh = nil, nil
    if root then
        local ok_rd, rdw, rdh = safe_ui_call(root, "Dimensions")
        if ok_rd and type(rdw) == "number" and type(rdh) == "number" and rdw > 0 and rdh > 0 then
            rw, rh = rdw, rdh
        end
    end
    local pos_info = nil
    if ok_pos and type(px) == "number" and type(py) == "number" and ok_dim and type(dw) == "number" and type(dh) == "number" then
        pos_info = {
            x = px,
            y = py,
            w = dw,
            h = dh,
            cx = math.floor(px + dw / 2),
            cy = math.floor(py + dh / 2),
            root_w = rw,
            root_h = rh,
        }
    end
    local ok_mo, sim_mo = pcall(function() return target_btn.SimulateMouseOn end)
    if ok_mo and type(sim_mo) == "function" then
        pcall(sim_mo, target_btn)
    end
    local ok_sl, sim_lclick = pcall(function() return target_btn.SimulateLClick end)
    local ok_sc, sim_click = pcall(function() return target_btn.SimulateClick end)
    local click_method = nil
    local ok_c, ret_c = false, nil
    if ok_sl and type(sim_lclick) == "function" then
        click_method = "SimulateLClick"
        ok_c, ret_c = pcall(sim_lclick, target_btn)
        if ok_sc and type(sim_click) == "function" and (not ok_c or ret_c == false) then
            click_method = "SimulateClick"
            ok_c, ret_c = pcall(sim_click, target_btn)
        end
    elseif ok_sc and type(sim_click) == "function" then
        click_method = "SimulateClick"
        ok_c, ret_c = pcall(sim_click, target_btn)
    end
    if not click_method then
        return false, label .. ": SimulateLClick/SimulateClick unavailable on " .. tostring(target_snap and target_snap.id), nil
    elseif not ok_c then
        return false, label .. " " .. click_method .. " error: " .. tostring(ret_c), nil
    elseif ret_c == false then
        return false, label .. " " .. click_method .. " returned false", {
            clicked = false,
            method = click_method,
            button = target_snap,
            pos = pos_info,
            ret = ret_c,
        }
    end
    return true, label .. ": clicked " .. tostring(target_snap and target_snap.id) .. " via " .. click_method, {
        clicked = true,
        method = click_method,
        button = target_snap,
        pos = pos_info,
        ret = ret_c,
    }
end

local function find_ui_descendant_by_id(comp, ui_ctor, want_id, depth)
    if depth <= 0 or not comp then return nil end
    local ok_cc, cc_val = safe_ui_call(comp, "ChildCount")
    local ok_fd, find_fn = pcall(function() return comp.Find end)
    if not (ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function") then
        return nil
    end
    local limit = math.min(cc_val, 48)
    for i = 0, limit - 1 do
        local ok_f, cptr = pcall(find_fn, comp, i)
        if ok_f then
            local child = wrap_ui_component(ui_ctor, cptr)
            if child then
                local ok_id, cid = safe_ui_call(child, "Id")
                if ok_id and cid == want_id then
                    return child
                end
                if depth > 1 then
                    local hit = find_ui_descendant_by_id(child, ui_ctor, want_id, depth - 1)
                    if hit then return hit end
                end
            end
        end
    end
    return nil
end

local function find_visible_clickable_in_tree(comp, ui_ctor, candidates, skip_ids, depth)
    if depth <= 0 or not comp then return nil, nil end
    local found_by_id = {}
    local function walk(node, d)
        if d <= 0 or not node then return end
        local snap = read_component_snapshot(node)
        if not snap.found or snap.visible ~= true then return end
        if skip_ids and snap.id and skip_ids[snap.id] then return end
        local ok_cc, cc_val = safe_ui_call(node, "ChildCount")
        local ok_fd, find_fn = pcall(function() return node.Find end)
        if not (ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function") then return end
        local limit = math.min(cc_val, 48)
        for i = 0, limit - 1 do
            local ok_f, cptr = pcall(find_fn, node, i)
            if ok_f then
                local child = wrap_ui_component(ui_ctor, cptr)
                if child then
                    local cs = read_component_snapshot(child)
                    if cs.found and cs.visible == true and not (skip_ids and cs.id and skip_ids[cs.id]) then
                        if cs.id and cs.interactive == true and cs.current_state ~= "inactive" and not found_by_id[cs.id] then
                            found_by_id[cs.id] = { comp = child, snap = cs }
                        end
                        if d > 1 then
                            walk(child, d - 1)
                        end
                    end
                end
            end
        end
    end
    walk(comp, depth)
    for _, bname in ipairs(candidates) do
        local hit = found_by_id[bname]
        if hit then
            return hit.comp, hit.snap
        end
    end
    return nil, nil
end

local function describe_visible_tree(comp, ui_ctor, skip_ids, depth)
    local items = {}
    local function walk(node, d)
        if d <= 0 or not node or #items >= 24 then return end
        local ok_cc, cc_val = safe_ui_call(node, "ChildCount")
        local ok_fd, find_fn = pcall(function() return node.Find end)
        if not (ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function") then return end
        local limit = math.min(cc_val, 32)
        for i = 0, limit - 1 do
            if #items >= 24 then break end
            local ok_f, cptr = pcall(find_fn, node, i)
            if ok_f then
                local child = wrap_ui_component(ui_ctor, cptr)
                if child then
                    local cs = read_component_snapshot(child)
                    if cs.found and cs.visible == true and not (skip_ids and cs.id and skip_ids[cs.id]) then
                        if cs.interactive == true or (cs.id and (cs.id:find("button") or cs.id:find("war") or cs.id:find("subpanel"))) then
                            table.insert(items, tostring(cs.id) .. ":" .. tostring(cs.current_state) .. ":" .. tostring(cs.interactive))
                        end
                        if d > 1 then
                            walk(child, d - 1)
                        end
                    end
                end
            end
        end
    end
    walk(comp, depth)
    return table.concat(items, ",")
end

local function has_requires_response_notification(comp, ui_ctor, depth)
    if depth <= 0 or not comp then return false end
    local snap = read_component_snapshot(comp)
    if snap.visible == true and snap.id == "notification" and snap.current_state == "requires_response" then
        return true
    end
    if depth <= 1 then return false end
    local ok_cc, cc_val = safe_ui_call(comp, "ChildCount")
    local ok_fd, find_fn = pcall(function() return comp.Find end)
    if not (ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function") then
        return false
    end
    for i = 0, math.min(cc_val, 16) - 1 do
        local ok_f, cptr = pcall(find_fn, comp, i)
        if ok_f then
            local child = wrap_ui_component(ui_ctor, cptr)
            if child and has_requires_response_notification(child, ui_ctor, depth - 1) then
                return true
            end
        end
    end
    return false
end

local function collect_required_event_rows(root, ui_ctor)
    local out = {}
    local ev_dd = find_ui_component(root, "events_dropdown")
    local ev_snap = read_component_snapshot(ev_dd)
    if not (ev_dd and ev_snap.found and ev_snap.visible == true) then
        return out
    end
    local list_box = find_ui_descendant_by_id(ev_dd, ui_ctor, "list_box", 7)
    if not list_box then return out end
    local ok_cc, cc_val = safe_ui_call(list_box, "ChildCount")
    local ok_fd, find_fn = pcall(function() return list_box.Find end)
    if not (ok_cc and type(cc_val) == "number" and ok_fd and type(find_fn) == "function") then
        return out
    end
    for i = 0, math.min(cc_val, 32) - 1 do
        local ok_f, cptr = pcall(find_fn, list_box, i)
        if ok_f then
            local row = wrap_ui_component(ui_ctor, cptr)
            local rsnap = row and read_component_snapshot(row) or nil
            if rsnap and rsnap.visible == true and has_requires_response_notification(row, ui_ctor, 5) then
                table.insert(out, { comp = row, snap = rsnap })
            end
        end
    end
    return out
end

local function safe_interface_exists(obj)
    if obj == nil then return false end
    if type(obj.is_null_interface) == "function" then
        local ok, is_null = pcall(obj.is_null_interface, obj)
        if ok and is_null then return false end
    end
    return true
end

local function snapshot_pending_battle(model)
    if not model or type(model.pending_battle) ~= "function" then return nil end
    local ok_pb, pb = pcall(model.pending_battle, model)
    if not ok_pb or not safe_interface_exists(pb) then return nil end
    local active = false
    if type(pb.is_active) == "function" then
        local ok_a, res = pcall(pb.is_active, pb)
        if ok_a then active = (res == true) end
    end
    return { is_active = active }
end

local function snapshot_faction(world, faction_key, war_target_key)
    if not world or type(faction_key) ~= "string" or faction_key == "" then return nil end
    local ok_f, faction = pcall(world.faction_by_key, world, faction_key)
    if not ok_f or not safe_interface_exists(faction) then
        return { key = faction_key, exists = false }
    end
    local snap = { key = faction_key, exists = true }
    if type(faction.is_human) == "function" then
        local ok, v = pcall(faction.is_human, faction)
        if ok then snap.is_human = v end
    end
    if type(faction.treasury) == "function" then
        local ok, v = pcall(faction.treasury, faction)
        if ok then snap.treasury = v end
    end
    if type(war_target_key) == "string" and war_target_key ~= "" and type(faction.at_war_with) == "function" then
        local ok_t, target = pcall(world.faction_by_key, world, war_target_key)
        if ok_t and safe_interface_exists(target) then
            local ok_w, w = pcall(faction.at_war_with, faction, target)
            if ok_w then snap.at_war_with_target = w end
            if type(faction.allied_with) == "function" then
                local ok_a, a = pcall(faction.allied_with, faction, target)
                if ok_a then snap.allied_with_target = a end
            end
            if type(faction.is_trading_with) == "function" then
                local ok_tr, tr = pcall(faction.is_trading_with, faction, target)
                if ok_tr then snap.trading_with_target = tr end
            end
        end
    end
    return snap
end

local function snapshot_character(model, cqi)
    if not model or type(cqi) ~= "number" then return nil end
    local ok_c, ch = pcall(model.character_for_command_queue_index, model, cqi)
    if not ok_c or not safe_interface_exists(ch) then
        return { cqi = cqi, exists = false }
    end
    local snap = { cqi = cqi, exists = true }
    if type(ch.faction) == "function" then
        local ok_f, fac = pcall(ch.faction, ch)
        if ok_f and safe_interface_exists(fac) and type(fac.name) == "function" then
            local ok_n, fname = pcall(fac.name, fac)
            if ok_n then snap.faction = fname end
        end
    end
    local function read_num(method, field)
        if type(ch[method]) == "function" then
            local ok, v = pcall(ch[method], ch)
            if ok then snap[field] = v end
        end
    end
    read_num("logical_position_x", "x")
    read_num("logical_position_y", "y")
    read_num("display_position_x", "display_x")
    read_num("display_position_y", "display_y")
    read_num("action_points_remaining_percent", "movement_percent")
    read_num("action_points_per_turn", "movement_per_turn")
    if type(ch.in_settlement) == "function" then
        local ok_is, in_s = pcall(ch.in_settlement, ch)
        if ok_is then snap.in_settlement = in_s end
    end

    if type(ch.has_military_force) == "function" then
        local ok_hf, hf = pcall(ch.has_military_force, ch)
        if ok_hf then
            snap.has_force = hf
            if hf and type(ch.military_force) == "function" then
                local ok_mf, force = pcall(ch.military_force, ch)
                if ok_mf and safe_interface_exists(force) then
                    if type(force.command_queue_index) == "function" then
                        local ok, v = pcall(force.command_queue_index, force)
                        if ok then snap.force_cqi = v end
                    end
                    if type(force.active_stance) == "function" then
                        local ok, v = pcall(force.active_stance, force)
                        if ok then snap.stance = v end
                    end
                    if type(force.unit_list) == "function" then
                        local ok_u, ulist = pcall(force.unit_list, force)
                        if ok_u and safe_interface_exists(ulist) and type(ulist.num_items) == "function" then
                            local ok_n, n = pcall(ulist.num_items, ulist)
                            if ok_n then snap.unit_count = n end
                        end
                    end
                end
            end
        end
    end
    return snap
end

local function find_region_slot(world, region_key, slot_index, slot_name)
    if not world or type(region_key) ~= "string" or region_key == "" then
        return nil, nil, nil, "missing region_key"
    end
    local ok_rm, rm = pcall(world.region_manager, world)
    if not ok_rm or not rm then return nil, nil, nil, "region_manager unavailable" end
    local ok_r, region = pcall(rm.region_by_key, rm, region_key)
    if not ok_r or not safe_interface_exists(region) then
        return nil, nil, nil, "region not found: " .. tostring(region_key)
    end
    local ok_sl, slots = pcall(region.slot_list, region)
    if not ok_sl or not slots then return region, nil, nil, "slot_list unavailable" end
    local count = slots:num_items()
    if type(slot_name) == "string" and slot_name ~= "" then
        for i = 0, count - 1 do
            local s = slots:item_at(i)
            if safe_interface_exists(s) and type(s.name) == "function" and s:name() == slot_name then
                return region, s, i, nil
            end
        end
        return region, nil, nil, "slot_name not found: " .. slot_name
    end
    if type(slot_index) == "number" then
        if slot_index >= 0 and slot_index < count then
            local s = slots:item_at(slot_index)
            if safe_interface_exists(s) then
                return region, s, slot_index, nil
            end
        end
        return region, nil, nil, "slot_index out of range: " .. tostring(slot_index)
    end
    return region, nil, nil, "must specify slot_index or slot_name"
end

local function snapshot_slot(world, region_key, slot_index, slot_name)
    local region, slot, resolved_idx, find_err = find_region_slot(world, region_key, slot_index, slot_name)
    if not region then
        return { region_key = region_key, exists = false, error = find_err }
    end
    local snap = { region_key = region_key, exists = true }
    if type(region.owning_faction) == "function" then
        local ok_o, owner = pcall(region.owning_faction, region)
        if ok_o and safe_interface_exists(owner) and type(owner.name) == "function" then
            local ok_n, oname = pcall(owner.name, owner)
            if ok_n then snap.owner = oname end
        end
    end
    if not slot then
        snap.slot_found = false
        snap.slot_error = find_err
        return snap
    end
    snap.slot_found = true
    snap.slot_index = resolved_idx
    if type(slot.name) == "function" then snap.slot_name = slot:name() end
    if type(slot.type) == "function" then snap.slot_type = slot:type() end
    if type(slot.has_building) == "function" then
        local has_b = slot:has_building()
        snap.has_building = has_b
        if has_b and type(slot.building) == "function" then
            local b = slot:building()
            if safe_interface_exists(b) then
                if type(b.name) == "function" then snap.building_key = b:name() end
                if type(b.chain) == "function" then snap.building_chain = b:chain() end
                if type(b.percent_health) == "function" then
                    local ok_hp, hp = pcall(b.percent_health, b)
                    if ok_hp and type(hp) == "number" then snap.health_pct = hp end
                end
            end
        end
    end
    return snap
end

local function resolve_char_lookup(action, ch_snap)
    local cqi = action.character_cqi
    local fkey = action.faction_key or (ch_snap and ch_snap.faction)
    if type(fkey) == "string" and fkey ~= "" then
        return "faction:" .. fkey .. ",character_cqi:" .. tostring(cqi), fkey
    end
    return "character_cqi:" .. tostring(cqi), fkey
end

local function resolve_region_defender(world, region_key, prefer_navy)
    if not world or type(region_key) ~= "string" or region_key == "" then
        return nil, nil, "missing region_key"
    end
    local ok_rm, rm = pcall(world.region_manager, world)
    if not ok_rm or not rm then return nil, nil, "region_manager unavailable" end
    local ok_r, region = pcall(rm.region_by_key, rm, region_key)
    if not ok_r or not safe_interface_exists(region) then
        return nil, nil, "region not found: " .. tostring(region_key)
    end
    local owner_key = nil
    local owner = nil
    if type(region.owning_faction) == "function" then
        local ok_o, ow = pcall(region.owning_faction, region)
        if ok_o and safe_interface_exists(ow) then
            owner = ow
            if type(ow.name) == "function" then
                local ok_n, oname = pcall(ow.name, ow)
                if ok_n then owner_key = oname end
            end
        end
    end
    local function extract_general_cqi(force)
        if safe_interface_exists(force) and type(force.has_general) == "function" then
            local ok_hg, hg = pcall(force.has_general, force)
            if ok_hg and hg and type(force.general_character) == "function" then
                local ok_gc, gc = pcall(force.general_character, force)
                if ok_gc and safe_interface_exists(gc) and type(gc.cqi) == "function" then
                    local ok_c, dcqi = pcall(gc.cqi, gc)
                    if ok_c and type(dcqi) == "number" then return dcqi end
                end
            end
        end
        return nil
    end
    if type(region.garrison_residence) == "function" then
        local ok_g, gar = pcall(region.garrison_residence, region)
        if ok_g and safe_interface_exists(gar) then
            local order = prefer_navy and { { "has_navy", "navy" }, { "has_army", "army" } }
                or { { "has_army", "army" }, { "has_navy", "navy" } }
            for _, pair in ipairs(order) do
                local chk, getter = pair[1], pair[2]
                if type(gar[chk]) == "function" and type(gar[getter]) == "function" then
                    local ok_h, hv = pcall(gar[chk], gar)
                    if ok_h and hv then
                        local ok_f, fobj = pcall(gar[getter], gar)
                        if ok_f then
                            local dcqi = extract_general_cqi(fobj)
                            if dcqi then return dcqi, owner_key, nil end
                        end
                    end
                end
            end
        end
    end
    if type(region.settlement) == "function" then
        local ok_s, settle = pcall(region.settlement, region)
        if ok_s and safe_interface_exists(settle) and type(settle.has_commander) == "function" then
            local ok_hc, hc = pcall(settle.has_commander, settle)
            if ok_hc and hc and type(settle.commander) == "function" then
                local ok_cm, cmdr = pcall(settle.commander, settle)
                if ok_cm and safe_interface_exists(cmdr) and type(cmdr.cqi) == "function" then
                    local ok_c, dcqi = pcall(cmdr.cqi, cmdr)
                    if ok_c and type(dcqi) == "number" then return dcqi, owner_key, nil end
                end
            end
        end
    end
    if owner and type(owner.military_force_list) == "function" then
        local ok_fl, flist = pcall(owner.military_force_list, owner)
        if ok_fl and safe_interface_exists(flist) and type(flist.num_items) == "function" then
            for i = 0, flist:num_items() - 1 do
                local mf = flist:item_at(i)
                if safe_interface_exists(mf) and type(mf.has_garrison_residence) == "function" and mf:has_garrison_residence() then
                    local ok_gr, gr = pcall(mf.garrison_residence, mf)
                    if ok_gr and safe_interface_exists(gr) and type(gr.region) == "function" then
                        local ok_rg, rg = pcall(gr.region, gr)
                        if ok_rg and safe_interface_exists(rg) and type(rg.name) == "function" and rg:name() == region_key then
                            local dcqi = extract_general_cqi(mf)
                            if dcqi then return dcqi, owner_key, nil end
                        end
                    end
                end
            end
        end
    end
    return nil, owner_key, "no garrison defender character found in region: " .. tostring(region_key)
end

local function toggle_movement_around_order(cm, action, lookup, resolved_fkey, is_before)
    if is_before then
        if action.enable_movement == false then return end
        if action.enable_character_movement ~= false and type(cm.enable_movement_for_character) == "function" then
            pcall(cm.enable_movement_for_character, cm, lookup)
        end
        if action.enable_faction_movement ~= false and resolved_fkey and type(cm.enable_movement_for_faction) == "function" then
            pcall(cm.enable_movement_for_faction, cm, resolved_fkey)
        end
    else
        if action.re_disable_character_movement == true and type(cm.disable_movement_for_character) == "function" then
            pcall(cm.disable_movement_for_character, cm, lookup)
        end
        if action.re_disable_movement == true and resolved_fkey and type(cm.disable_movement_for_faction) == "function" then
            pcall(cm.disable_movement_for_faction, cm, resolved_fkey)
        end
    end
end

local function decode_native_json(raw)
    local ok_j, dec = pcall(json.decode, tostring(raw))
    if ok_j and type(dec) == "table" then return dec end
    return nil
end

local function resolve_cand_arg(model, action)
    if type(action.candidate_cqi) == "number" and action.candidate_cqi > 0 then
        local ccqi = math.floor(action.candidate_cqi)
        local ok_c, cand_ch = pcall(model.character_for_command_queue_index, model, ccqi)
        if not ok_c or not safe_interface_exists(cand_ch) then
            return nil, "candidate character not found: " .. tostring(ccqi)
        end
        return cand_ch, nil
    end
    if type(action.candidate_index) == "number" and action.candidate_index >= 0 then
        return "index:" .. tostring(math.floor(action.candidate_index)), nil
    end
    return nil, nil
end

local function resolve_force_units(ch_obj, action)
    if not safe_interface_exists(ch_obj) or type(ch_obj.military_force) ~= "function" then
        return nil, "character has no military_force"
    end
    local ok_mf, mf = pcall(ch_obj.military_force, ch_obj)
    if not ok_mf or not safe_interface_exists(mf) or type(mf.unit_list) ~= "function" then
        return nil, "military_force unit_list unavailable"
    end
    local ok_ul, ulist = pcall(mf.unit_list, mf)
    if not ok_ul or not safe_interface_exists(ulist) or type(ulist.num_items) ~= "function" then
        return nil, "unit_list unavailable"
    end

    local items = {}
    local n = ulist:num_items()
    for i = 0, n - 1 do
        local u = ulist:item_at(i)
        if safe_interface_exists(u) then
            local ucqi = nil
            if type(u.command_queue_index) == "function" then
                local ok_ci, v = pcall(u.command_queue_index, u)
                if ok_ci and type(v) == "number" then ucqi = v end
            end
            if not ucqi and type(u.cqi) == "function" then
                local ok_ci, v = pcall(u.cqi, u)
                if ok_ci and type(v) == "number" then ucqi = v end
            end
            local ukey = type(u.unit_key) == "function" and u:unit_key() or nil
            local is_cmd = type(u.has_force_commander) == "function" and u:has_force_commander() == true
            local pct = type(u.percentage_proportion_of_full_strength) == "function" and u:percentage_proportion_of_full_strength() or 100
            table.insert(items, { idx = i, cqi = ucqi, key = ukey, is_cmd = is_cmd, pct = pct, ud = u })
        end
    end

    local selected = {}
    local used = {}
    local req_cqis = action.unit_cqis or (type(action.unit_cqi) == "number" and { action.unit_cqi } or nil)
    if type(req_cqis) == "table" and #req_cqis > 0 then
        for _, tcqi in ipairs(req_cqis) do
            if type(tcqi) ~= "number" then return nil, "unit_cqis entries must be numeric" end
            local found = nil
            for _, it in ipairs(items) do
                if it.cqi == math.floor(tcqi) and not used[it.idx] then found = it; break end
            end
            if not found then return nil, "unit_cqi not found in force: " .. tostring(tcqi) end
            used[found.idx] = true
            table.insert(selected, found.ud)
        end
        return selected, nil
    end

    local req_idxs = action.unit_indices or (type(action.unit_index) == "number" and { action.unit_index } or nil)
    if type(req_idxs) == "table" and #req_idxs > 0 then
        for _, tidx in ipairs(req_idxs) do
            if type(tidx) ~= "number" then return nil, "unit_indices entries must be numeric" end
            local found = nil
            for _, it in ipairs(items) do
                if it.idx == math.floor(tidx) and not used[it.idx] then found = it; break end
            end
            if not found then return nil, "unit_index out of range: " .. tostring(tidx) end
            used[found.idx] = true
            table.insert(selected, found.ud)
        end
        return selected, nil
    end

    local req_keys = action.unit_keys or (type(action.unit_key) == "string" and action.unit_key ~= "" and { action.unit_key } or nil)
    if type(req_keys) == "table" and #req_keys > 0 then
        local sorted = {}
        for _, it in ipairs(items) do table.insert(sorted, it) end
        table.sort(sorted, function(a, b)
            if a.is_cmd ~= b.is_cmd then return not a.is_cmd end
            if a.pct ~= b.pct then return a.pct < b.pct end
            return a.idx < b.idx
        end)
        for _, tkey in ipairs(req_keys) do
            local found = nil
            for _, it in ipairs(sorted) do
                if it.key == tostring(tkey) and not used[it.idx] and not it.is_cmd then found = it; break end
            end
            if not found then return nil, "matching non-commander unit_key not found: " .. tostring(tkey) end
            used[found.idx] = true
            table.insert(selected, found.ud)
        end
        return selected, nil
    end
    return nil, "requires unit_cqis, unit_indices, or unit_keys"
end

local function contains_dotdot(s)
    if type(s) ~= "string" then return false end
    for i = 1, #s - 1 do
        if s:byte(i) == 46 and s:byte(i + 1) == 46 then
            return true
        end
    end
    return false
end

local function movement_remaining_percent(character)
    if type(character.action_points_remaining_percent) ~= "function" then return nil end
    local ok, spent = pcall(character.action_points_remaining_percent, character)
    if ok and type(spent) == "number" then
        -- Attila reports 0 with full action points and 100 when exhausted.
        return math.max(0, math.min(100, 100 - spent))
    end
    return nil
end

local function is_stationary_stance(s)
    return s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER"
        or s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_LAND_RAID"
        or s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_RAIDING"
        or s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SET_CAMP"
        or s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_SETTLE"
        or s == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_AMBUSH"
end

local function mark_acted_this_turn(tnum, cqi)
    if type(cqi) ~= "number" then return end
    local tn = (type(tnum) == "number") and tnum or 0
    M.acted_this_turn = M.acted_this_turn or {}
    M.acted_this_turn[tn] = M.acted_this_turn[tn] or {}
    M.acted_this_turn[tn][cqi] = true
end

local function has_acted_this_turn(tnum, cqi)
    if type(cqi) ~= "number" or type(M.acted_this_turn) ~= "table" then return false end
    local tn = (type(tnum) == "number") and tnum or 0
    local bucket = M.acted_this_turn[tn]
    return type(bucket) == "table" and bucket[cqi] == true
end

local function run_single_action(cm, model, world, action)
    local res = { type = action.type, ok = false }
    local fkey = action.faction_key
    local war_target = action.target_faction_key
    local cqi = action.character_cqi

    local ch_before = cqi and snapshot_character(model, cqi) or nil
    if not fkey and ch_before and ch_before.faction then fkey = ch_before.faction end
    local fac_before = fkey and snapshot_faction(world, fkey, war_target) or nil
    local slot_before = action.region_key and snapshot_slot(world, action.region_key, action.slot_index, action.slot_name) or nil

    res.before = {
        faction = fac_before,
        character = ch_before,
        slot = slot_before,
    }

    local ok_call, detail = false, nil
    if action.type == "move_to" then
        if type(cqi) ~= "number" or type(action.x) ~= "number" or type(action.y) ~= "number" then
            detail = "move_to requires numeric character_cqi, x, y"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        else
            local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
            local queued = action.queued == true
            local ok_m, ret = pcall(cm.move_to, cm, lookup, math.floor(action.x), math.floor(action.y), queued)
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
            if not ok_m then
                detail = "cm:move_to error: " .. tostring(ret)
            elseif ret == false then
                detail = "cm:move_to returned false (check CurrentTurnFaction and movement suppression)"
            else
                ok_call = true
                detail = "queued=" .. tostring(queued) .. " ret=" .. tostring(ret)
            end
            res.return_value = ret
        end

    elseif action.type == "attack" then
        if type(cqi) ~= "number" then
            detail = "attack requires numeric character_cqi"
        elseif not ch_before or not ch_before.exists then
            detail = "attacker character not found: " .. tostring(cqi)
        else
            local target_lookup = action.target_lookup
            local resolved_target_cqi = action.target_character_cqi
            local resolved_target_owner = nil
            local target_resolve_err = nil
            if action.prefer_native_garrison ~= true and (type(target_lookup) ~= "string" or target_lookup == "") and type(resolved_target_cqi) ~= "number" and type(action.target_region_key) == "string" and action.target_region_key ~= "" then
                resolved_target_cqi, resolved_target_owner, target_resolve_err = resolve_region_defender(world, action.target_region_key, action.prefer_naval_garrison == true)
            end
            if type(target_lookup) ~= "string" or target_lookup == "" then
                if type(resolved_target_cqi) == "number" then
                    local tch = snapshot_character(model, resolved_target_cqi)
                    local tfac = (tch and tch.faction) or resolved_target_owner
                    if tfac then
                        target_lookup = "faction:" .. tfac .. ",character_cqi:" .. tostring(resolved_target_cqi)
                    else
                        target_lookup = "character_cqi:" .. tostring(resolved_target_cqi)
                    end
                end
            end
            if resolved_target_owner and resolved_target_owner == ch_before.faction then
                -- Two armies had the same target and the first one took it: never attack our own army inside.
                detail = "target already belongs to this faction: " .. tostring(action.target_region_key)
            elseif type(target_lookup) ~= "string" or target_lookup == "" then
                local native_attack_done = false
                local nat = ensure_native()
                if type(action.target_region_key) == "string" and action.target_region_key ~= ""
                    and nat and type(nat.attack_garrison) == "function"
                    and (not resolved_target_owner or resolved_target_owner ~= ch_before.faction) then
                    local ok_rm, rm = pcall(world.region_manager, world)
                    if ok_rm and safe_interface_exists(rm) and type(rm.region_by_key) == "function" then
                        local ok_rg, reg = pcall(rm.region_by_key, rm, action.target_region_key)
                        if ok_rg and safe_interface_exists(reg) and type(reg.garrison_residence) == "function" then
                            local ok_gr, gar = pcall(reg.garrison_residence, reg)
                            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
                            if ok_gr and safe_interface_exists(gar) and ok_c and safe_interface_exists(ch_obj) then
                                local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
                                toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
                                local ok_ag, ag_ok, ag_msg = pcall(nat.attack_garrison, model, ch_obj, gar)
                                toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
                                if ok_ag and ag_ok == true then
                                    ok_call = true
                                    native_attack_done = true
                                    detail = "undefended_settlement_attack_garrison=" .. tostring(action.target_region_key) .. " (" .. tostring(ag_msg) .. ")"
                                    res.return_value = ag_msg
                                end
                            end
                        end
                    end
                end
                if not native_attack_done then
                local fallback_sx, fallback_sy = nil, nil
                if type(action.target_region_key) == "string" and action.target_region_key ~= "" and type(cm.move_to) == "function" then
                    local ok_rm, rm = pcall(world.region_manager, world)
                    if ok_rm and safe_interface_exists(rm) and type(rm.region_by_key) == "function" then
                        local ok_rg, reg = pcall(rm.region_by_key, rm, action.target_region_key)
                        if ok_rg and safe_interface_exists(reg) and type(reg.settlement) == "function" then
                            local ok_st, settle = pcall(reg.settlement, reg)
                            if ok_st and safe_interface_exists(settle) and type(settle.logical_position_x) == "function" then
                                local ok_x, sx = pcall(settle.logical_position_x, settle)
                                local ok_y, sy = pcall(settle.logical_position_y, settle)
                                if ok_x and ok_y and type(sx) == "number" and type(sy) == "number" then
                                    fallback_sx, fallback_sy = math.floor(sx), math.floor(sy)
                                end
                            end
                        end
                    end
                end
                if fallback_sx and fallback_sy and (not resolved_target_owner or resolved_target_owner ~= ch_before.faction) then
                    local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
                    toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
                    local queued = action.queued == true
                    local ok_m, ret = pcall(cm.move_to, cm, lookup, fallback_sx, fallback_sy, queued)
                    toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
                    if not ok_m then
                        detail = "cm:move_to error (undefended settlement): " .. tostring(ret)
                    elseif ret == false then
                        detail = "cm:move_to returned false (undefended settlement " .. tostring(action.target_region_key) .. ")"
                    else
                        ok_call = true
                        detail = "undefended_settlement_move_to=" .. tostring(fallback_sx) .. "," .. tostring(fallback_sy) .. " queued=" .. tostring(queued) .. " ret=" .. tostring(ret)
                    end
                    res.return_value = ret
                else
                    detail = target_resolve_err or "attack requires target_character_cqi, target_region_key, or target_lookup"
                end
                end
            else
                local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
                toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
                local queued = action.queued == true
                local ok_a, ret = pcall(cm.attack, cm, lookup, target_lookup, queued)
                toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
                if not ok_a then
                    detail = "cm:attack error: " .. tostring(ret)
                elseif ret == false then
                    detail = "cm:attack returned false (check CurrentTurnFaction and movement suppression)"
                else
                    ok_call = true
                    detail = "target=" .. target_lookup .. " queued=" .. tostring(queued) .. " ret=" .. tostring(ret)
                end
                res.return_value = ret
            end
        end

    elseif action.type == "leave_garrison" then
        if type(cqi) ~= "number" or type(action.x) ~= "number" or type(action.y) ~= "number" then
            detail = "leave_garrison requires numeric character_cqi, x, y"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        elseif type(cm.leave_garrison) ~= "function" then
            detail = "cm.leave_garrison unavailable"
        else
            local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
            local ok_lg, ret = pcall(cm.leave_garrison, cm, lookup, math.floor(action.x), math.floor(action.y))
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
            if not ok_lg then
                detail = "cm:leave_garrison error: " .. tostring(ret)
            elseif ret == false then
                detail = "cm:leave_garrison returned false"
            else
                ok_call = true
                detail = "x=" .. tostring(math.floor(action.x)) .. " y=" .. tostring(math.floor(action.y)) .. " ret=" .. tostring(ret)
            end
            res.return_value = ret
        end

    elseif action.type == "join_garrison" then
        local skey = action.settlement_key or action.region_key
        if type(cqi) ~= "number" or type(skey) ~= "string" or skey == "" then
            detail = "join_garrison requires numeric character_cqi and region_key or settlement_key"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        elseif type(cm.join_garrison) ~= "function" then
            detail = "cm.join_garrison unavailable"
        else
            if skey:sub(1, 11) ~= "settlement:" then
                skey = "settlement:" .. skey
            end
            local lookup, resolved_fkey = resolve_char_lookup(action, ch_before)
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, true)
            local ok_jg, ret = pcall(cm.join_garrison, cm, lookup, skey)
            toggle_movement_around_order(cm, action, lookup, resolved_fkey, false)
            if not ok_jg then
                detail = "cm:join_garrison error: " .. tostring(ret)
            elseif ret == false then
                detail = "cm:join_garrison returned false"
            else
                ok_call = true
                detail = "settlement=" .. skey .. " ret=" .. tostring(ret)
            end
            res.return_value = ret
        end

    elseif action.type == "enable_movement_for_character" or action.type == "disable_movement_for_character" then
        if type(cqi) ~= "number" then
            detail = action.type .. " requires numeric character_cqi"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        elseif type(cm[action.type]) ~= "function" then
            detail = "cm." .. action.type .. " unavailable"
        else
            local lookup = resolve_char_lookup(action, ch_before)
            local ok_mc, ret = pcall(cm[action.type], cm, lookup)
            ok_call = ok_mc and (ret ~= false)
            detail = ok_mc and (lookup .. " ret=" .. tostring(ret)) or ("cm:" .. action.type .. " error: " .. tostring(ret))
            res.return_value = ret
        end

    elseif action.type == "enable_movement_for_faction" or action.type == "disable_movement_for_faction" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" then
            detail = action.type .. " requires faction_key"
        elseif not fac_before or not fac_before.exists then
            detail = "faction not found: " .. tostring(action.faction_key)
        elseif type(cm[action.type]) ~= "function" then
            detail = "cm." .. action.type .. " unavailable"
        else
            local ok_mf, ret = pcall(cm[action.type], cm, action.faction_key)
            ok_call = ok_mf and (ret ~= false)
            detail = ok_mf and (action.faction_key .. " ret=" .. tostring(ret)) or ("cm:" .. action.type .. " error: " .. tostring(ret))
            res.return_value = ret
            if ok_call and action.type == "disable_movement_for_faction" and type(world.faction_by_key) == "function" then
                pcall(M.snapshot_turn_start_projects, model, world, action.faction_key)
                local ok_f, fac_obj = pcall(world.faction_by_key, world, action.faction_key)
                if ok_f and safe_interface_exists(fac_obj) and type(fac_obj.military_force_list) == "function" then
                    local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
                    if ok_ml and safe_interface_exists(mlist) then
                        local tnum = model:turn_number()
                        local snap_map = {}
                        for i = 0, mlist:num_items() - 1 do
                            local mf = mlist:item_at(i)
                            if safe_interface_exists(mf) then
                                local ok_gen, has_gen = pcall(mf.has_general, mf)
                                if ok_gen and has_gen then
                                    local ok_g, ch = pcall(mf.general_character, mf)
                                    if ok_g and safe_interface_exists(ch) then
                                        local ok_hg, is_gar = pcall(mf.has_garrison_residence, mf)
                                        local ok_upk, upk = pcall(mf.upkeep, mf)
                                        local ok_tg, is_gen = pcall(ch.character_type, ch, "general")
                                        local ok_ta, is_adm = pcall(ch.character_type, ch, "admiral")
                                        local is_static = (ok_hg and is_gar == true)
                                            and (not (ok_tg and is_gen == true))
                                            and (not (ok_ta and is_adm == true))
                                            and (ok_upk and type(upk) == "number" and upk == 0)
                                        if not is_static then
                                            local ok_c, ccqi = pcall(ch.cqi, ch)
                                            if ok_c and type(ccqi) == "number" then
                                                local st_val = nil
                                                if type(mf.active_stance) == "function" then
                                                    local ok_st, sv = pcall(mf.active_stance, mf)
                                                    if ok_st then st_val = sv end
                                                end
                                                snap_map[ccqi] = {
                                                    stance = st_val,
                                                    mp = movement_remaining_percent(ch),
                                                    turn = tnum,
                                                }
                                            end
                                        end
                                    end
                                end
                            end
                        end
                        M.turn_start_armies[action.faction_key] = snap_map
                        if type(M.acted_this_turn) == "table" and type(tnum) == "number" then
                            for tk in pairs(M.acted_this_turn) do
                                if type(tk) == "number" and (tk < tnum - 1 or tk > tnum) then
                                    M.acted_this_turn[tk] = nil
                                end
                            end
                            local cur_bucket = M.acted_this_turn[tnum]
                            if type(cur_bucket) == "table" then
                                for ccqi in pairs(snap_map) do
                                    cur_bucket[ccqi] = nil
                                end
                            end
                        end
                    end
                end
            end
        end

    elseif action.type == "construct_building" then
        if type(action.region_key) ~= "string" or type(action.building_key) ~= "string" or action.building_key == "" then
            detail = "construct_building requires region_key, slot_index/slot_name, and building_key"
        else
            local nat = ensure_native()
            if not nat or type(nat.construct_building) ~= "function" then
                detail = "native state_writer.dll unavailable: " .. tostring(M.native_error)
            else
                local _, slot_obj, _, find_err = find_region_slot(world, action.region_key, action.slot_index, action.slot_name)
                if not slot_obj then
                    detail = find_err or "slot not found"
                else
                    local ok_p, n_ok, n_msg = pcall(nat.construct_building, model, slot_obj, action.building_key)
                    if not ok_p then
                        detail = "native construct_building exception: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        detail = tostring(n_msg)
                        res.return_value = n_ok
                    end
                end
            end
        end

    elseif action.type == "repair_building" then
        if type(action.region_key) ~= "string" or action.region_key == "" then
            detail = "repair_building requires region_key and slot_index/slot_name"
        else
            local nat = ensure_native()
            if not nat or type(nat.repair_building) ~= "function" then
                detail = "native repair_building unavailable: " .. tostring(M.native_error)
            else
                local reg_obj, slot_obj, _, find_err = find_region_slot(world, action.region_key, action.slot_index, action.slot_name)
                if not slot_obj then
                    detail = find_err or "slot not found"
                elseif type(slot_obj.has_building) ~= "function" or not slot_obj:has_building() then
                    detail = "slot has no building to repair"
                else
                    local bld_before = type(slot_obj.building) == "function" and slot_obj:building() or nil
                    local hp_before = (safe_interface_exists(bld_before) and type(bld_before.percent_health) == "function")
                        and select(2, pcall(bld_before.percent_health, bld_before)) or nil
                    if type(hp_before) == "number" and hp_before >= 100 then
                        detail = "building is already at 100% health"
                    else
                        local fac_obj = (safe_interface_exists(reg_obj) and type(reg_obj.owning_faction) == "function")
                            and select(2, pcall(reg_obj.owning_faction, reg_obj)) or nil
                        local tr_before = (safe_interface_exists(fac_obj) and type(fac_obj.treasury) == "function")
                            and select(2, pcall(fac_obj.treasury, fac_obj)) or nil
                        local ok_p, n_ok, n_msg = pcall(nat.repair_building, model, slot_obj)
                        if not ok_p then
                            detail = "native repair_building exception: " .. tostring(n_ok)
                        elseif n_ok ~= true then
                            detail = tostring(n_msg)
                            res.return_value = false
                        else
                            local msg_str = tostring(n_msg or "")
                            local hp_after = (safe_interface_exists(bld_before) and type(bld_before.percent_health) == "function")
                                and select(2, pcall(bld_before.percent_health, bld_before)) or nil
                            local tr_after = (safe_interface_exists(fac_obj) and type(fac_obj.treasury) == "function")
                                and select(2, pcall(fac_obj.treasury, fac_obj)) or nil
                            local proj_started = msg_str:find("started repair project") ~= nil
                            local hp_improved = type(hp_before) == "number" and type(hp_after) == "number" and hp_after > hp_before
                            local spent = type(tr_before) == "number" and type(tr_after) == "number" and tr_after < tr_before
                            if proj_started or hp_improved or spent then
                                ok_call = true
                                detail = msg_str
                                res.return_value = true
                            else
                                ok_call = false
                                detail = "engine rejected repair (check treasury, siege status, or repairability): " .. msg_str
                                res.return_value = false
                            end
                        end
                    end
                end
            end
        end

    elseif action.type == "recruit_unit" then
        if type(cqi) ~= "number" or type(action.unit_key) ~= "string" or action.unit_key == "" then
            detail = "recruit_unit requires numeric character_cqi and unit_key"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        else
            local nat = ensure_native()
            if not nat or type(nat.recruit_unit) ~= "function" then
                detail = "native state_writer.dll unavailable: " .. tostring(M.native_error)
            else
                local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
                if not ok_c or not safe_interface_exists(ch_obj) then
                    detail = "character interface lookup failed"
                else
                    local lookup = resolve_char_lookup(action, ch_before)
                    local prev_stance = ch_before.stance
                    local forced_muster = false
                    if action.force_muster_stance ~= false and prev_stance ~= "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER" then
                        if type(cm.force_character_force_into_stance) == "function" then
                            local ok_m = pcall(cm.force_character_force_into_stance, cm, lookup, "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER")
                            forced_muster = (ok_m == true)
                        end
                    end
                    local ok_p, n_ok, n_msg = pcall(nat.recruit_unit, model, ch_obj, action.unit_key)
                    if not ok_p then
                        detail = "native recruit_unit exception: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        detail = tostring(n_msg)
                        res.return_value = n_ok
                    end
                    if forced_muster and ok_call ~= true then
                        local restore_st = (type(prev_stance) == "string" and prev_stance ~= "")
                            and prev_stance or "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
                        if type(cm.force_character_force_into_stance) == "function" then
                            pcall(cm.force_character_force_into_stance, cm, lookup, restore_st)
                        end
                        local ok_tn, tnum_rec = pcall(model.turn_number, model)
                        local acted_rec = has_acted_this_turn(ok_tn and tnum_rec or 0, cqi)
                        if not is_stationary_stance(restore_st) and not acted_rec
                            and type(ch_before.movement_percent) == "number" and ch_before.movement_percent <= 5
                            and type(cm.replenish_action_points) == "function" then
                            pcall(cm.replenish_action_points, cm, lookup)
                        end
                    end
                end
            end
        end

    elseif action.type == "force_change_cai_faction_personality" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.personality_key) ~= "string" or action.personality_key == "" then
            detail = "force_change_cai_faction_personality requires faction_key and personality_key"
        else
            local ok_p, ret = pcall(cm.force_change_cai_faction_personality, cm, action.faction_key, action.personality_key)
            ok_call = ok_p
            detail = ok_p and ("personality=" .. action.personality_key) or tostring(ret)
            res.return_value = ret
        end

    elseif action.type == "force_character_force_into_stance" then
        if type(cqi) ~= "number" or type(action.stance_key) ~= "string" or action.stance_key == "" then
            detail = "force_character_force_into_stance requires numeric character_cqi and stance_key"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        else
            local lookup = resolve_char_lookup(action, ch_before)
            local ok_p, ret = pcall(cm.force_character_force_into_stance, cm, lookup, action.stance_key)
            ok_call = ok_p
            local ap_restored = false
            -- Leaving a prior-turn stationary stance (MUSTER/RAIDING/SET_CAMP/AMBUSH) into DEFAULT
            -- restores action points in Attila's UI when the army has not acted this turn.
            if ok_p and action.stance_key == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
                and action.restore_ap ~= false then
                local prev_st = ch_before.stance
                local ok_tn, tnum_now = pcall(model.turn_number, model)
                local acted = has_acted_this_turn(ok_tn and tnum_now or 0, cqi)
                local before_mp_spent = ch_before.movement_percent
                if is_stationary_stance(prev_st) and not acted
                    and type(before_mp_spent) == "number" and before_mp_spent >= 95
                    and type(cm.replenish_action_points) == "function" then
                    local ok_ap = pcall(cm.replenish_action_points, cm, lookup)
                    ap_restored = (ok_ap == true)
                end
            end
            detail = ok_p and ("stance=" .. action.stance_key .. (ap_restored and " ap_restored=true" or "")) or tostring(ret)
            res.return_value = ret
        end

    elseif action.type == "force_declare_war"
        or action.type == "force_make_peace"
        or action.type == "faction_offers_peace_to_other_faction"
        or action.type == "force_make_trade_agreement"
        or action.type == "force_make_vassal"
        or action.type == "force_break_non_aggression_pact"
        or action.type == "force_break_alliance"
        or action.type == "force_break_defensive_alliance"
        or action.type == "force_break_military_alliance" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.target_faction_key) ~= "string" or action.target_faction_key == "" then
            detail = action.type .. " requires faction_key and target_faction_key"
        elseif not fac_before or not fac_before.exists then
            detail = "faction not found: " .. tostring(action.faction_key)
        else
            local target_snap = snapshot_faction(world, action.target_faction_key)
            if not target_snap or not target_snap.exists then
                detail = "target faction not found: " .. tostring(action.target_faction_key)
            elseif (action.type == "force_make_peace" or action.type == "faction_offers_peace_to_other_faction") and fac_before.at_war_with_target ~= true then
                detail = action.type .. " requires factions to be at war"
            elseif action.type == "faction_offers_peace_to_other_faction" and target_snap.is_human ~= true then
                detail = "faction_offers_peace_to_other_faction requires a human target_faction_key"
            elseif type(cm[action.type]) ~= "function" then
                detail = "cm." .. action.type .. " unavailable"
            else
                local ok_p, ret = pcall(cm[action.type], cm, action.faction_key, action.target_faction_key)
                ok_call = ok_p
                detail = ok_p and (action.faction_key .. " -> " .. action.target_faction_key) or tostring(ret)
                res.return_value = ret
            end
        end

    elseif action.type == "probe_negotiation" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.target_faction_key) ~= "string" or action.target_faction_key == "" then
            detail = "probe_negotiation requires faction_key and target_faction_key"
        else
            local nat, ver_info = ensure_native()
            if not nat or type(nat.probe_negotiation) ~= "function" then
                detail = "native probe_negotiation unavailable: " .. tostring(M.native_error)
            else
                local ok_a, fac_a = pcall(world.faction_by_key, world, action.faction_key)
                local ok_b, fac_b = pcall(world.faction_by_key, world, action.target_faction_key)
                if not ok_a or not safe_interface_exists(fac_a) then
                    detail = "faction not found: " .. tostring(action.faction_key)
                elseif not ok_b or not safe_interface_exists(fac_b) then
                    detail = "target faction not found: " .. tostring(action.target_faction_key)
                else
                    -- The watcher locks this faction's outgoing offers; locked actions read as blocked (b1),
                    -- so open trade for this pair during the probe exactly as propose_deal does.
                    local relock_trade = M.locked_offer_factions[action.faction_key] == true
                        and type(cm.force_diplomacy) == "function"
                    if relock_trade then
                        pcall(cm.force_diplomacy, cm, action.faction_key, action.target_faction_key, "trade agreement", true, true)
                    end
                    local ok_pn, ret_ok, ret_msg = pcall(nat.probe_negotiation, model, fac_a, fac_b)
                    if relock_trade then
                        pcall(cm.force_diplomacy, cm, action.faction_key, action.target_faction_key, "trade agreement", false, true)
                    end
                    if not ok_pn then
                        detail = "native probe_negotiation error: " .. tostring(ret_ok)
                    else
                        ok_call = (ret_ok == true)
                        detail = tostring(ret_msg)
                        local td_info = nil
                        if type(nat.query_treaty) == "function" then
                            local ok_qt, q_ok, q_msg = pcall(nat.query_treaty, fac_a, fac_b)
                            if ok_qt and q_ok == true and type(q_msg) == "string" then
                                td_info = q_msg
                            end
                        end
                        res.return_value = { raw = ret_msg, treaty_details = td_info }
                    end
                end
            end
        end

    elseif action.type == "query_treaty" then
        local target_arg = (type(action.target_faction_key) == "string" and action.target_faction_key ~= "") and action.target_faction_key or "all"
        if type(action.faction_key) ~= "string" or action.faction_key == "" then
            detail = "query_treaty requires faction_key"
        else
            local nat, _ = ensure_native()
            if not nat or type(nat.query_treaty) ~= "function" then
                detail = "native query_treaty unavailable: " .. tostring(M.native_error)
            else
                local ok_a, fac_a = pcall(world.faction_by_key, world, action.faction_key)
                if not ok_a or not safe_interface_exists(fac_a) then
                    detail = "faction not found: " .. tostring(action.faction_key)
                elseif target_arg == "all" then
                    local ok_qt, ret_ok, ret_msg = pcall(nat.query_treaty, fac_a)
                    if not ok_qt then
                        detail = "native query_treaty(all) error: " .. tostring(ret_ok)
                    else
                        ok_call = (ret_ok == true)
                        detail = tostring(ret_msg)
                        local parsed_all = nil
                        local ok_j, dec = pcall(json.decode, tostring(ret_msg))
                        if ok_j and type(dec) == "table" then parsed_all = dec end
                        res.return_value = parsed_all or tostring(ret_msg)
                    end
                else
                    local ok_b, fac_b = pcall(world.faction_by_key, world, target_arg)
                    if not ok_b or not safe_interface_exists(fac_b) then
                        detail = "target faction not found: " .. tostring(target_arg)
                    else
                        local ok_qt, ret_ok, ret_msg = pcall(nat.query_treaty, fac_a, fac_b)
                        if not ok_qt then
                            detail = "native query_treaty error: " .. tostring(ret_ok)
                        else
                            ok_call = (ret_ok == true)
                            detail = tostring(ret_msg)
                            local parsed = {}
                            for k, v in tostring(ret_msg):gmatch("([%w_]+)=([^;]+)") do
                                parsed[k] = tonumber(v) or v
                            end
                            res.return_value = { raw = ret_msg, parsed = parsed }
                        end
                    end
                end
            end
        end

    elseif action.type == "propose_deal" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.target_faction_key) ~= "string" or action.target_faction_key == "" then
            detail = "propose_deal requires faction_key and target_faction_key"
        elseif action.expected_held_turn ~= nil and (
            model:turn_number() ~= action.expected_held_turn or model:is_player_turn() ~= false
            or M.active_faction ~= action.faction_key or M.active_phase ~= "FactionAboutToEndTurn"
        ) then
            detail = "early diplomacy's held faction or turn changed"
        else
            local nat, _ = ensure_native()
            if not nat or type(nat.propose_deal) ~= "function" then
                detail = "native propose_deal unavailable: " .. tostring(M.native_error)
            else
                local ok_a, fac_a = pcall(world.faction_by_key, world, action.faction_key)
                local ok_b, fac_b = pcall(world.faction_by_key, world, action.target_faction_key)
                if not ok_a or not safe_interface_exists(fac_a) then
                    detail = "faction not found: " .. tostring(action.faction_key)
                elseif not ok_b or not safe_interface_exists(fac_b) then
                    detail = "target faction not found: " .. tostring(action.target_faction_key)
                elseif action.expected_held_turn ~= nil and fac_b:is_human() ~= false then
                    detail = "early diplomacy requires a non-human target"
                else
                    local spec = ""
                    if type(action.actions) == "table" then
                        local parts = {}
                        for _, v in ipairs(action.actions) do
                            table.insert(parts, tostring(v))
                        end
                        spec = table.concat(parts, ",")
                    elseif type(action.actions) == "string" then
                        spec = action.actions
                    elseif type(action.diplomacy) == "string" then
                        spec = action.diplomacy
                    end
                    local offer_g = tostring(math.floor(tonumber(action.offer_gold) or 0))
                    local demand_g = tostring(math.floor(tonumber(action.demand_gold) or 0))
                    local relock_types = nil
                    if M.locked_offer_factions[action.faction_key] == true and type(cm.force_diplomacy) == "function" then
                        relock_types = resolve_deal_unlock_types(action, spec)
                        for _, dname in ipairs(relock_types) do
                            pcall(cm.force_diplomacy, cm, action.faction_key, action.target_faction_key, dname, true, true)
                        end
                    end
                    local ok_pd, ret_ok, ret_msg = pcall(nat.propose_deal, model, fac_a, fac_b, spec, offer_g, demand_g)
                    if relock_types then
                        for _, dname in ipairs(relock_types) do
                            pcall(cm.force_diplomacy, cm, action.faction_key, action.target_faction_key, dname, false, true)
                        end
                    end
                    if not ok_pd then
                        detail = "native propose_deal error: " .. tostring(ret_ok)
                    else
                        ok_call = (ret_ok == true)
                        detail = tostring(ret_msg)
                        res.return_value = {
                            accepted = (ret_ok == true),
                            message = tostring(ret_msg),
                            faction_key = action.faction_key,
                            target_faction_key = action.target_faction_key,
                            actions = spec,
                            offer_gold = tonumber(offer_g) or 0,
                            demand_gold = tonumber(demand_g) or 0,
                        }
                    end
                end
            end
        end

    elseif action.type == "enable_diplomacy_hook" then
        local fkey_watch = action.faction_key
        if type(action.faction_keys) == "table" and #action.faction_keys > 0 then
            local parts = {}
            for _, k in ipairs(action.faction_keys) do
                if type(k) == "string" and k ~= "" then
                    parts[#parts + 1] = k
                end
            end
            if #parts > 0 then
                fkey_watch = table.concat(parts, ",")
            end
        end
        if type(fkey_watch) ~= "string" or fkey_watch == "" then
            detail = "enable_diplomacy_hook requires faction_key or faction_keys"
        else
            local nat, _ = ensure_native()
            if not nat or type(nat.enable_diplomacy_hook) ~= "function" then
                detail = "native enable_diplomacy_hook unavailable: " .. tostring(M.native_error)
            else
                local rpc_dir = (type(action.rpc_dir) == "string" and action.rpc_dir ~= "") and action.rpc_dir or M.base_dir
                local wait_ms = tostring(math.floor(tonumber(action.wait_ms) or 45000))
                local ok_eh, ret_ok, ret_msg = pcall(nat.enable_diplomacy_hook, fkey_watch, rpc_dir, wait_ms)
                if not ok_eh then
                    detail = "native enable_diplomacy_hook error: " .. tostring(ret_ok)
                else
                    ok_call = (ret_ok == true)
                    detail = tostring(ret_msg)
                end
            end
        end

    elseif action.type == "disable_diplomacy_hook" then
        local nat, _ = ensure_native()
        if not nat or type(nat.disable_diplomacy_hook) ~= "function" then
            detail = "native disable_diplomacy_hook unavailable: " .. tostring(M.native_error)
        else
            local ok_dh, ret_ok, ret_msg = pcall(nat.disable_diplomacy_hook)
            if not ok_dh then
                detail = "native disable_diplomacy_hook error: " .. tostring(ret_ok)
            else
                ok_call = (ret_ok == true)
                detail = tostring(ret_msg)
            end
        end

    elseif action.type == "pop_incoming_offers" then
        local nat, _ = ensure_native()
        if not nat or type(nat.pop_incoming_offers) ~= "function" then
            detail = "native pop_incoming_offers unavailable: " .. tostring(M.native_error)
        else
            local ok_po, ret_ok, ret_json = pcall(nat.pop_incoming_offers)
            if not ok_po then
                detail = "native pop_incoming_offers error: " .. tostring(ret_ok)
            else
                ok_call = (ret_ok == true)
                detail = tostring(ret_json)
                local parsed = nil
                local ok_j, dec = pcall(json.decode, tostring(ret_json))
                if ok_j and type(dec) == "table" then parsed = dec end
                res.return_value = parsed or tostring(ret_json)
            end
        end

    elseif action.type == "instantly_dismantle_building" then
        if type(action.region_key) ~= "string" or action.region_key == "" then
            detail = "instantly_dismantle_building requires region_key and slot_index/slot_name"
        elseif type(cm.instantly_dismantle_building) ~= "function" then
            detail = "cm.instantly_dismantle_building unavailable"
        else
            local _, slot_obj, _, find_err = find_region_slot(world, action.region_key, action.slot_index, action.slot_name)
            if not slot_obj then
                detail = find_err or "slot not found"
            else
                local sname = (slot_before and slot_before.slot_name) or action.slot_name
                if (not sname or sname == "") and type(slot_obj.name) == "function" then
                    local ok_n, n = pcall(slot_obj.name, slot_obj)
                    if ok_n then sname = n end
                end
                if type(sname) ~= "string" or sname == "" then
                    detail = "unable to resolve slot_name"
                elseif slot_before and slot_before.has_building == false then
                    detail = "slot has no building to dismantle: " .. sname
                else
                    local ok_d, ret = pcall(cm.instantly_dismantle_building, cm, sname)
                    if not ok_d then
                        detail = "cm:instantly_dismantle_building error: " .. tostring(ret)
                    else
                        local has_after = nil
                        local key_after = nil
                        if type(slot_obj.has_building) == "function" then
                            local ok_hb, hb = pcall(slot_obj.has_building, slot_obj)
                            if ok_hb then has_after = hb end
                        end
                        if has_after == true and type(slot_obj.building) == "function" then
                            local ok_b, b = pcall(slot_obj.building, slot_obj)
                            if ok_b and safe_interface_exists(b) and type(b.name) == "function" then
                                local ok_bn, bn = pcall(b.name, b)
                                if ok_bn then key_after = bn end
                            end
                        end
                        local key_before = slot_before and slot_before.building_key or nil
                        local downgraded = (
                            type(key_before) == "string" and key_before ~= ""
                            and type(key_after) == "string" and key_after ~= ""
                            and key_after ~= key_before
                        )
                        ok_call = (has_after ~= true) or downgraded
                        detail = sname .. " has_building=" .. tostring(has_after)
                        if downgraded then
                            detail = detail .. " building=" .. tostring(key_before) .. "->" .. tostring(key_after)
                        end
                        res.return_value = {
                            ret = ret,
                            slot_name = sname,
                            has_building = has_after,
                            building_before = key_before,
                            building_after = key_after,
                            downgraded = downgraded,
                        }
                    end
                end
            end
        end

    elseif action.type == "replenish_action_points" or action.type == "zero_action_points" then
        if type(cqi) ~= "number" then
            detail = action.type .. " requires numeric character_cqi"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        elseif type(cm[action.type]) ~= "function" then
            detail = "cm." .. action.type .. " unavailable"
        else
            local lookup = resolve_char_lookup(action, ch_before)
            local ok_ap, ret = pcall(cm[action.type], cm, lookup)
            if not ok_ap then
                detail = "cm:" .. action.type .. " error: " .. tostring(ret)
            else
                local mp_after = nil
                local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
                if ok_c and safe_interface_exists(ch_obj) and type(ch_obj.action_points_remaining_percent) == "function" then
                    local ok_m, mp = pcall(ch_obj.action_points_remaining_percent, ch_obj)
                    if ok_m then mp_after = mp end
                end
                ok_call = true
                detail = lookup .. " mp=" .. tostring(ch_before.movement_percent) .. "->" .. tostring(mp_after)
                res.return_value = { ret = ret, movement_percent = mp_after }
            end
        end

    elseif action.type == "unlock_technology" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.tech_key) ~= "string" or action.tech_key == "" then
            detail = "unlock_technology requires faction_key and tech_key"
        elseif not fac_before or not fac_before.exists then
            detail = "faction not found: " .. tostring(action.faction_key)
        elseif type(cm.unlock_technology) ~= "function" then
            detail = "cm.unlock_technology unavailable"
        else
            local ok_u, ret = pcall(cm.unlock_technology, cm, action.faction_key, action.tech_key)
            if not ok_u then
                detail = "cm:unlock_technology error: " .. tostring(ret)
            else
                local has_tech = nil
                local ok_f, faction = pcall(world.faction_by_key, world, action.faction_key)
                if ok_f and safe_interface_exists(faction) and type(faction.has_technology) == "function" then
                    local ok_h, h = pcall(faction.has_technology, faction, action.tech_key)
                    if ok_h then has_tech = h end
                end
                ok_call = (has_tech ~= false)
                detail = action.faction_key .. " tech=" .. action.tech_key .. " has_technology=" .. tostring(has_tech)
                res.return_value = { ret = ret, has_technology = has_tech }
            end
        end

    elseif action.type == "set_saved_value" or action.type == "get_saved_value" then
        -- Saved values are stored by the game inside the save file (used for the LLM campaign ID).
        if type(action.key) ~= "string" or action.key == "" or #action.key > 64 then
            detail = action.type .. " requires a short string key"
        elseif action.type == "set_saved_value" and type(action.value) ~= "string" then
            detail = "set_saved_value requires a string value"
        elseif type(cm.set_saved_value) ~= "function" or type(cm.get_saved_value) ~= "function" then
            detail = "cm saved values unavailable"
        else
            if action.type == "set_saved_value" then
                local ok_s, err_s = pcall(cm.set_saved_value, cm, action.key, action.value)
                if not ok_s then detail = "cm:set_saved_value error: " .. tostring(err_s) end
            end
            if detail == nil or detail == "" then
                local ok_g, value = pcall(cm.get_saved_value, cm, action.key)
                if not ok_g then
                    detail = "cm:get_saved_value error: " .. tostring(value)
                else
                    ok_call = (action.type == "get_saved_value") or (value == action.value)
                    detail = action.key .. "=" .. tostring(value)
                    res.return_value = { key = action.key, value = value }
                end
            end
        end

    elseif action.type == "probe_slot" then
        local nat = ensure_native()
        if not nat or type(nat.probe_slot) ~= "function" then
            detail = "native state_writer.dll unavailable: " .. tostring(M.native_error)
        else
            local _, slot_obj, _, find_err = find_region_slot(world, action.region_key, action.slot_index, action.slot_name)
            if not slot_obj then
                detail = find_err or "slot not found"
            else
                local ok_p, n_ok, n_info = pcall(nat.probe_slot, model, slot_obj, action.building_key)
                if ok_p then
                    ok_call = (n_ok == true)
                    res.return_value = n_info
                    detail = type(n_info) == "table" and (n_info.status or "probed") or tostring(n_info)
                else
                    detail = tostring(n_ok)
                end
            end
        end

    elseif action.type == "probe_character_recruit" then
        local nat = ensure_native()
        if not nat or type(nat.probe_character_recruit) ~= "function" then
            detail = "native state_writer.dll unavailable: " .. tostring(M.native_error)
        elseif type(cqi) ~= "number" then
            detail = "probe_character_recruit requires numeric character_cqi"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local ok_p, n_ok, n_info = pcall(nat.probe_character_recruit, model, ch_obj, action.unit_key)
                if ok_p then
                    ok_call = (n_ok == true)
                    if type(n_info) == "table" and type(n_info.pool_json) == "string" then
                        local ok_pj, pj = pcall(json.decode, n_info.pool_json)
                        if ok_pj and type(pj) == "table" then
                            n_info.pool = pj
                            local db = resolve_global("twase")
                            if type(db) == "table" and type(db.unit) == "function" then
                                for _, option in ipairs(pj) do
                                    local ok_u, unit = pcall(db.unit, option.key)
                                    if ok_u and type(unit) == "table" then
                                        option.upkeep_cost, option.create_time = unit.upkeep_cost, unit.create_time
                                    end
                                end
                            end
                        end
                        n_info.pool_json = nil
                    end
                    res.return_value = n_info
                    detail = type(n_info) == "table" and (n_info.status or "probed") or tostring(n_info)
                else
                    detail = tostring(n_ok)
                end
            end
        end

    elseif action.type == "save_experiment_checkpoint" then
        local expected = action.expected_turn
        local pending = snapshot_pending_battle(model)
        if cm.name ~= "main_attila" or type(cm.get_local_faction) ~= "function"
            or cm:get_local_faction() ~= "att_fact_axum" then
            detail = "checkpoint requires the main Attila campaign and Aksum observer"
        elseif type(expected) ~= "number" or expected < 1 or expected > 101
            or expected ~= model:turn_number() then
            detail = "checkpoint expected_turn does not match the current campaign turn"
        elseif model:is_player_turn() ~= true or not pending or pending.is_active ~= false then
            detail = "checkpoint requires an idle observer turn without a battle"
        else
            local nat = ensure_native()
            if not nat or type(nat.save_experiment_checkpoint) ~= "function" then
                detail = "experiment checkpoint function is unavailable"
            else
                local called, saved, name = pcall(nat.save_experiment_checkpoint, model)
                ok_call = called and saved == true
                detail = tostring(called and name or saved)
                if ok_call then
                    res.return_value = { turn = expected, filename = name }
                end
            end
        end

    elseif action.type == "end_turn" then
        local is_player = false
        if type(model.is_player_turn) == "function" then
            local ok_pt, pt = pcall(model.is_player_turn, model)
            if ok_pt then is_player = (pt == true) end
        end
        local pb_snap = snapshot_pending_battle(model)
        local btn_snap, btn_comp = snapshot_ui(cm)
        local visible_panels, blocking_ui = inspect_ui_panels(cm)
        local confirm_warning = (action.confirm_warning == true)

        local only_end_turn_warning = (#blocking_ui == 1 and blocking_ui[1].id == "end_turn_warning")

        if not is_player then
            detail = "cannot end turn: is_player_turn is false"
        elseif pb_snap and pb_snap.is_active == true then
            detail = "cannot end turn: pending battle is active"
        elseif #blocking_ui > 0 and not (confirm_warning and only_end_turn_warning) then
            local ids = {}
            for _, b in ipairs(blocking_ui) do table.insert(ids, tostring(b.id)) end
            detail = "cannot end turn: blocking UI visible: " .. table.concat(ids, ", ")
        elseif #blocking_ui > 0 and confirm_warning and only_end_turn_warning then
            local root = get_ui_root(cm)
            local warn_comp = find_ui_component(root, "end_turn_warning")
            local tick_comp = warn_comp and find_ui_component(warn_comp, "button_tick") or nil
            local tick_snap = read_component_snapshot(tick_comp)
            if not tick_snap.found or tick_snap.visible ~= true or tick_snap.interactive ~= true or tick_snap.current_state ~= "active" then
                detail = "cannot confirm end_turn_warning: button_tick unavailable (state=" .. tostring(tick_snap.current_state) .. ")"
            else
                local ok_tf, tick_fn = pcall(function() return tick_comp.SimulateLClick end)
                if not ok_tf or type(tick_fn) ~= "function" then
                    detail = "cannot confirm end_turn_warning: button_tick.SimulateLClick unavailable"
                else
                    local ok_c, ret_c = pcall(tick_fn, tick_comp)
                    if not ok_c then
                        detail = "end_turn_warning button_tick SimulateLClick error: " .. tostring(ret_c)
                    elseif ret_c == false then
                        detail = "end_turn_warning button_tick SimulateLClick returned false"
                    else
                        ok_call = true
                        detail = "confirmed end_turn_warning via button_tick:SimulateLClick"
                        res.return_value = {
                            clicked = true,
                            method = "end_turn_warning.button_tick.SimulateLClick",
                            ret = ret_c,
                            button_tick = tick_snap,
                            button_end_turn = btn_snap,
                            visible_root_panels = visible_panels,
                        }
                    end
                end
            end
        elseif not btn_snap.found then
            detail = "cannot end turn: button_end_turn not found"
        elseif btn_snap.visible ~= true then
            detail = "cannot end turn: button_end_turn is not visible"
        elseif btn_snap.interactive ~= true then
            detail = "cannot end turn: button_end_turn is not interactive"
        elseif btn_snap.current_state ~= "active" and btn_snap.current_state ~= "hover" then
            detail = "cannot end turn: button_end_turn current_state=" .. tostring(btn_snap.current_state)
        else
            local ok_sf, click_fn = pcall(function() return btn_comp.SimulateLClick end)
            if not ok_sf or type(click_fn) ~= "function" then
                detail = "cannot end turn: button_end_turn.SimulateLClick unavailable"
            else
                local ok_c, ret_c = pcall(click_fn, btn_comp)
                if not ok_c then
                    detail = "SimulateLClick error: " .. tostring(ret_c)
                elseif ret_c == false then
                    detail = "SimulateLClick returned false"
                else
                    ok_call = true
                    detail = "clicked button_end_turn via SimulateLClick"
                    res.return_value = {
                        clicked = true,
                        method = "SimulateLClick",
                        ret = ret_c,
                        button_end_turn = btn_snap,
                        visible_root_panels = visible_panels,
                    }
                end
            end
        end
        if not ok_call then
            res.return_value = {
                clicked = false,
                button_end_turn = btn_snap,
                blocking_ui = blocking_ui,
                visible_root_panels = visible_panels,
                pending_battle = pb_snap,
            }
        end

    elseif action.type == "disable_end_turn" then
        if type(cm.disable_end_turn) ~= "function" then
            detail = "cm.disable_end_turn unavailable"
        else
            local flag = (action.disable == true)
            local ok_d, ret = pcall(cm.disable_end_turn, cm, flag)
            ok_call = ok_d and (ret ~= false)
            detail = ok_d and ("disable_end_turn=" .. tostring(flag)) or ("cm:disable_end_turn error: " .. tostring(ret))
            res.return_value = ret
        end

    elseif action.type == "force_end_turn" then
        if type(cm.end_turn) ~= "function" then
            detail = "cm.end_turn unavailable"
        else
            local flag = (action.force ~= false)
            local ok_e, ret = pcall(cm.end_turn, cm, flag)
            ok_call = ok_e and (ret ~= false)
            detail = ok_e and ("cm:end_turn(" .. tostring(flag) .. ")") or ("cm:end_turn error: " .. tostring(ret))
            res.return_value = ret
        end

    elseif action.type == "force_diplomacy" then
        if type(action.faction_key) ~= "string" or action.faction_key == "" or type(action.target_faction_key) ~= "string" or action.target_faction_key == "" then
            detail = "force_diplomacy requires faction_key and target_faction_key"
        elseif type(cm.force_diplomacy) ~= "function" then
            detail = "cm.force_diplomacy unavailable"
        else
            local dip = (type(action.diplomacy) == "string" and action.diplomacy ~= "") and action.diplomacy or "all"
            local dip_list = (dip == "all") and ALL_DIPLOMACY_TYPES or { dip }
            local can_offer = action.can_offer ~= false
            local can_accept = action.can_accept ~= false
            local rev_offer = (action.reverse_can_offer ~= nil) and (action.reverse_can_offer == true) or can_offer
            local rev_accept = (action.reverse_can_accept ~= nil) and (action.reverse_can_accept == true) or can_accept
            if action.target_faction_key == "all" and dip == "all" then
                M.locked_offer_factions[action.faction_key] = (can_offer == false)
            end
            local function apply_pair(f_a, f_b)
                local pair_ok = true
                for _, dname in ipairs(dip_list) do
                    local ok_fd, ret = pcall(cm.force_diplomacy, cm, f_a, f_b, dname, can_offer, can_accept)
                    if not ok_fd or ret == false then
                        pair_ok = false
                    end
                end
                if action.bidirectional == true then
                    for _, dname in ipairs(dip_list) do
                        pcall(cm.force_diplomacy, cm, f_b, f_a, dname, rev_offer, rev_accept)
                    end
                end
                return pair_ok
            end
            if action.target_faction_key == "all" then
                local flist = world:faction_list()
                local applied = 0
                local failed = 0
                for i = 0, flist:num_items() - 1 do
                    local f = flist:item_at(i)
                    if safe_interface_exists(f) and type(f.name) == "function" then
                        local okey = f:name()
                        if type(okey) == "string" and okey ~= "" and okey ~= action.faction_key then
                            if apply_pair(action.faction_key, okey) then
                                applied = applied + 1
                            else
                                failed = failed + 1
                            end
                        end
                    end
                end
                ok_call = (applied > 0 and failed == 0)
                detail = action.faction_key .. " <-> all (" .. dip .. ", types=" .. tostring(#dip_list) .. ") offer=" .. tostring(can_offer) .. " accept=" .. tostring(can_accept) .. " applied=" .. tostring(applied) .. " failed=" .. tostring(failed)
                res.return_value = { applied = applied, failed = failed, types_count = #dip_list }
            else
                local pair_ok = apply_pair(action.faction_key, action.target_faction_key)
                ok_call = pair_ok
                detail = pair_ok and (action.faction_key .. " <-> " .. action.target_faction_key .. " (" .. dip .. ") offer=" .. tostring(can_offer) .. " accept=" .. tostring(can_accept)) or "cm:force_diplomacy error"
                res.return_value = pair_ok
            end
        end

    elseif action.type == "respond_diplomacy" then
        local raw_choice = type(action.choice) == "string" and action.choice:lower() or "decline"
        local choice = (raw_choice == "accept") and "accept" or ((raw_choice == "decline" or raw_choice == "refuse") and "decline" or nil)
        if not choice then
            detail = "respond_diplomacy choice must be 'accept' or 'decline' (got " .. tostring(action.choice) .. ")"
        else
            local root = get_ui_root(cm)
            if not root then
                detail = "cannot respond to diplomacy: ui_root unavailable"
            else
                local ally_comp = find_ui_component(root, "ally_attacked")
                local ally_snap = read_component_snapshot(ally_comp)
                local dip_comp = find_ui_component(root, "diplomacy_dropdown")
                local dip_snap = read_component_snapshot(dip_comp)

                local panel_name = nil
                local matched_container = nil
                local target_btn = nil
                local target_snap = nil

                local function try_buttons(parent, candidates)
                    if not parent then return nil, nil end
                    for _, bname in ipairs(candidates) do
                        local bc = find_ui_component(parent, bname)
                        local bs = read_component_snapshot(bc)
                        if bs.found and bs.visible == true and bs.interactive == true and bs.current_state ~= "inactive" then
                            return bc, bs
                        end
                    end
                    return nil, nil
                end

                if ally_snap.found and ally_snap.visible == true then
                    panel_name = "ally_attacked"
                    local parent = find_ui_component(ally_comp, "button_parent") or ally_comp
                    local cands = (choice == "accept") and { "button_join_defender", "button_join_attacker", "button_join" } or { "decline_button" }
                    target_btn, target_snap = try_buttons(parent, cands)
                elseif dip_snap.found and dip_snap.visible == true then
                    panel_name = "diplomacy_dropdown"
                    local offers_panel = find_ui_component(dip_comp, "offers_panel")
                    local offers_snap = read_component_snapshot(offers_panel)
                    local cands = (choice == "accept") and { "button_accept", "button_ok", "button_tick" } or { "button_cancel", "button_decline", "button_ok", "button_tick", "button_close" }
                    if offers_snap.found and offers_snap.visible == true then
                        local or_comp = find_ui_component(offers_panel, "offer_response")
                        local or_snap = read_component_snapshot(or_comp)
                        local ack_mode = (or_comp and or_snap.found and or_snap.visible == true)
                        local offers_cands = (choice == "accept" or ack_mode) and { "button_accept", "button_ok", "button_tick" } or { "button_cancel", "button_decline" }
                        local list_panel = find_ui_component(offers_panel, "offers_list_panel") or offers_panel
                        local any_visible_set = false
                        -- Child buttons inside hidden button_set* containers still report visible=true in Attila,
                        -- so pick the active visible button_set container first.
                        for _, set_name in ipairs({ "button_set3", "button_set2", "button_set4", "button_set1" }) do
                            local set_comp = find_ui_component(list_panel, set_name)
                            local set_snap = read_component_snapshot(set_comp)
                            if set_snap.found and set_snap.visible == true then
                                any_visible_set = true
                                target_btn, target_snap = try_buttons(set_comp, offers_cands)
                                if target_btn then
                                    matched_container = set_name
                                    break
                                end
                            end
                        end
                        if not target_btn and not any_visible_set then
                            target_btn, target_snap = try_buttons(list_panel, offers_cands)
                        end
                    else
                        local ack_cands = {
                            "button_ok_war_declared", "button_ok", "button_tick", "button_accept",
                            "button_close", "button_cancel", "button_decline", "button_confirm",
                            "button_continue", "button_dismiss", "button_yes", "ok_button",
                        }
                        local ui_ctor = resolve_global("UIComponent")
                        local skip_panels = { offers_panel = true, faction_panel = true }
                        local sp_comp = find_ui_component(dip_comp, "subpanel_group")
                        local sp_snap = read_component_snapshot(sp_comp)
                        if sp_comp and sp_snap.found and sp_snap.visible == true then
                            -- Walk visible subtree first so hidden sibling panels (e.g. end_trade) never shadow war_declared buttons.
                            target_btn, target_snap = find_visible_clickable_in_tree(sp_comp, ui_ctor, ack_cands, skip_panels, 8)
                            if not target_btn then
                                target_btn, target_snap = try_buttons(sp_comp, ack_cands)
                            end
                        end
                        if not target_btn then
                            target_btn, target_snap = find_visible_clickable_in_tree(dip_comp, ui_ctor, ack_cands, skip_panels, 8)
                        end
                        if not target_btn then
                            -- Search only visible children of diplomacy_dropdown so hidden offers_panel/faction_panel
                            -- buttons are never matched via recursive find_uicomponent.
                            local ok_cc, n_ch = safe_ui_call(dip_comp, "ChildCount")
                            local ok_fd, find_fn = pcall(function() return dip_comp.Find end)
                            if ok_cc and type(n_ch) == "number" and ok_fd and type(find_fn) == "function" then
                                for _, bname in ipairs(ack_cands) do
                                    for i = 0, math.min(n_ch, 32) - 1 do
                                        local ok_f, p = pcall(find_fn, dip_comp, i)
                                        if ok_f then
                                            local ch = wrap_ui_component(ui_ctor, p)
                                            local cs = ch and read_component_snapshot(ch) or nil
                                            if ch and cs and cs.found and cs.visible == true and cs.id ~= "offers_panel" and cs.id ~= "faction_panel" then
                                                if cs.id == bname and cs.interactive == true and cs.current_state ~= "inactive" then
                                                    target_btn, target_snap = ch, cs
                                                    break
                                                end
                                                local sub_b, sub_s = try_buttons(ch, { bname })
                                                if sub_b then
                                                    target_btn, target_snap = sub_b, sub_s
                                                    break
                                                end
                                            end
                                        end
                                    end
                                    if target_btn then break end
                                end
                            end
                        end
                    end
                else
                    detail = "no active diplomacy popup (diplomacy_dropdown or ally_attacked)"
                end

                if panel_name then
                    if not target_btn or not target_snap or not target_snap.found then
                        local vis_info = ""
                        if panel_name == "diplomacy_dropdown" and dip_comp then
                            vis_info = describe_visible_tree(dip_comp, resolve_global("UIComponent"), { offers_panel = true, faction_panel = true }, 6)
                        end
                        detail = panel_name .. ": matching clickable button not found for choice=" .. choice .. (vis_info ~= "" and (" [" .. vis_info .. "]") or "")
                    else
                        local c_ok, c_msg, c_ret = click_ui_component(target_btn, target_snap, panel_name, root)
                        ok_call = c_ok
                        if type(c_ret) == "table" then
                            detail = c_ok and (c_msg .. " (" .. choice .. ")") or c_msg
                            c_ret.panel = panel_name
                            c_ret.container = matched_container
                            c_ret.choice = choice
                            res.return_value = c_ret
                        else
                            detail = c_msg
                        end
                    end
                end
            end
        end

    elseif action.type == "respond_dilemma" then
        local root = get_ui_root(cm)
        local ui_ctor = resolve_global("UIComponent")
        if not root then
            detail = "cannot respond to dilemma: ui_root unavailable"
        else
            local choice_spec = action.choice
            local choice_norm = type(choice_spec) == "string" and choice_spec:lower() or nil
            local pm = find_ui_component(root, "panel_manager")
            local events_comp = pm and find_ui_descendant_by_id(pm, ui_ctor, "events", 2) or find_ui_component(root, "events")
            local ev_snap = read_component_snapshot(events_comp)
            local ed_comp = (events_comp and ev_snap.found and ev_snap.visible == true) and find_ui_descendant_by_id(events_comp, ui_ctor, "event_dilemma", 3) or nil
            local ed_snap = read_component_snapshot(ed_comp)
            if ed_comp and ed_snap.found and ed_snap.visible == true then
                local choices = {}
                for i = 1, 4 do
                    local tmpl = find_ui_descendant_by_id(ed_comp, ui_ctor, "dilemma" .. tostring(i) .. "_template", 3)
                    local tsnap = read_component_snapshot(tmpl)
                    if tmpl and tsnap.found and tsnap.visible == true then
                        local btn = find_ui_descendant_by_id(tmpl, ui_ctor, "choice_button", 2)
                        local bsnap = read_component_snapshot(btn)
                        if btn and bsnap.found and bsnap.visible == true and bsnap.interactive == true and bsnap.current_state ~= "inactive" then
                            table.insert(choices, { index = i, comp = btn, snap = bsnap })
                        end
                    end
                end
                if #choices == 0 then
                    detail = "event_dilemma visible but no interactive choice_button found"
                else
                    local pick_idx = #choices
                    if type(choice_spec) == "number" then
                        pick_idx = math.max(1, math.min(#choices, math.floor(choice_spec)))
                    elseif choice_norm == "first" or choice_norm == "1" then
                        pick_idx = 1
                    elseif choice_norm == "second" or choice_norm == "2" then
                        pick_idx = math.min(2, #choices)
                    end
                    local chosen = choices[pick_idx]
                    local c_ok, c_msg, c_ret = click_ui_component(chosen.comp, chosen.snap, "event_dilemma", root)
                    ok_call = c_ok
                    detail = c_msg .. " (option=" .. tostring(chosen.index) .. "/" .. tostring(#choices) .. ")"
                    if c_ok and type(c_ret) == "table" then
                        c_ret.panel = "event_dilemma"
                        c_ret.option_index = chosen.index
                        c_ret.option_count = #choices
                        res.return_value = c_ret
                    end
                end
            else
                local ang_comp = (pm and find_ui_descendant_by_id(pm, ui_ctor, "appoint_new_general", 3))
                    or find_ui_component(root, "appoint_new_general")
                local ang_snap = read_component_snapshot(ang_comp)
                if ang_comp and ang_snap.found and ang_snap.visible == true then
                    -- Prefer button_hire first (Attila's appoint_new_general primary confirm button);
                    -- only click a candidate row inside list_box if the hire/confirm button is inactive.
                    local picked_btn, picked_snap = nil, nil
                    for _, bid in ipairs({
                        "button_hire", "button_appoint", "button_recruit", "button_tick",
                        "button_ok", "button_accept", "button_confirm", "button_close",
                    }) do
                        local b = find_ui_descendant_by_id(ang_comp, ui_ctor, bid, 6)
                        local bs = b and read_component_snapshot(b) or nil
                        if b and bs and bs.found and bs.visible == true and bs.interactive == true and bs.current_state ~= "inactive" then
                            picked_btn, picked_snap = b, bs
                            break
                        end
                    end
                    local clicked_cand = nil
                    if not picked_btn then
                        local lb = find_ui_descendant_by_id(ang_comp, ui_ctor, "list_box", 8)
                        if lb then
                            local ok_cc, n_ch = safe_ui_call(lb, "ChildCount")
                            local ok_fd, find_fn = pcall(function() return lb.Find end)
                            if ok_cc and type(n_ch) == "number" and ok_fd and type(find_fn) == "function" then
                                for i = 0, math.min(n_ch, 16) - 1 do
                                    local ok_f, p = pcall(find_fn, lb, i)
                                    if ok_f then
                                        local cand = wrap_ui_component(ui_ctor, p)
                                        local cs = cand and read_component_snapshot(cand) or nil
                                        if cand and cs and cs.found and cs.visible == true and cs.current_state ~= "inactive" then
                                            picked_btn, picked_snap = cand, cs
                                            clicked_cand = tostring(cs.id or i)
                                            break
                                        end
                                    end
                                end
                            end
                        end
                    end
                    if picked_btn and picked_snap then
                        local c_ok, c_msg, c_ret = click_ui_component(picked_btn, picked_snap, "appoint_new_general", root)
                        ok_call = c_ok
                        detail = c_msg .. " (appoint_new_general:" .. tostring(picked_snap.id) .. (clicked_cand and (" cand=" .. clicked_cand) or "") .. ")"
                        if c_ok and type(c_ret) == "table" then
                            c_ret.panel = "appoint_new_general"
                            c_ret.clicked_candidate = clicked_cand
                            c_ret.opened_required_event = (clicked_cand ~= nil)
                            c_ret.ui_tree = describe_visible_tree(ang_comp, ui_ctor, nil, 4)
                            res.return_value = c_ret
                        end
                    else
                        detail = "appoint_new_general visible but no clickable confirm button found; tree=" .. describe_visible_tree(ang_comp, ui_ctor, nil, 4)
                    end
                else
                    local pope_comp = find_ui_component(root, "pope_conclave_holder")
                    local pope_snap = read_component_snapshot(pope_comp)
                    local handled_pope = false
                    if pope_comp and pope_snap.found and pope_snap.visible == true then
                        local pbtn, psnap = find_visible_clickable_in_tree(
                            pope_comp,
                            ui_ctor,
                            { "button_vote", "button_confirm", "button_ok", "button_tick", "button_accept", "button_close", "choice_button" },
                            nil,
                            6
                        )
                        if pbtn and psnap then
                            local c_ok, c_msg, c_ret = click_ui_component(pbtn, psnap, "pope_conclave_holder", root)
                            ok_call = c_ok
                            detail = c_msg .. " (pope_conclave_holder:" .. tostring(psnap.id) .. ")"
                            if c_ok and type(c_ret) == "table" then
                                c_ret.panel = "pope_conclave_holder"
                                c_ret.opened_required_event = true
                                res.return_value = c_ret
                            end
                            handled_pope = c_ok
                        end
                    end
                    if not handled_pope then
                        local req_rows = collect_required_event_rows(root, ui_ctor)
                        if #req_rows > 0 then
                            local row = req_rows[1]
                            local c_ok, c_msg, c_ret = click_ui_component(row.comp, row.snap, "events_dropdown", root)
                            if not c_ok then
                                -- Try clicking the first interactive child inside the required event row
                                local rbtn, rsnap = find_visible_clickable_in_tree(
                                    row.comp,
                                    ui_ctor,
                                    { "button", "icon", "button_open", "button_ok", "choice_button", "event_button" },
                                    nil,
                                    4
                                )
                                if rbtn and rsnap then
                                    c_ok, c_msg, c_ret = click_ui_component(rbtn, rsnap, "events_dropdown_child", root)
                                end
                            end
                            ok_call = c_ok
                            local extra = ""
                            if not c_ok then
                                extra = "; row_tree=" .. describe_visible_tree(row.comp, ui_ctor, nil, 3)
                                if pope_comp and pope_snap.found and pope_snap.visible == true then
                                    extra = extra .. "; pope_tree=" .. describe_visible_tree(pope_comp, ui_ctor, nil, 4)
                                end
                            end
                            detail = c_msg .. " (opened_required_event)" .. extra
                            if c_ok and type(c_ret) == "table" then
                                c_ret.panel = "events_dropdown"
                                c_ret.opened_required_event = true
                                res.return_value = c_ret
                            end
                        else
                            local ptree = (pope_comp and pope_snap.found and pope_snap.visible == true)
                                and ("; pope_tree=" .. describe_visible_tree(pope_comp, ui_ctor, nil, 4)) or ""
                            detail = "no open event_dilemma, appoint_new_general, or pending requires_response event row" .. ptree
                        end
                    end
                end
            end
        end

    elseif action.type == "respond_battle" then
        local raw_choice = type(action.choice) == "string" and action.choice:lower() or "autoresolve"
        local root = get_ui_root(cm)
        local ui_ctor = resolve_global("UIComponent")
        if not root then
            detail = "cannot respond to battle: ui_root unavailable"
        else
            local pb_comp = find_ui_component(root, "popup_pre_battle")
            local pb_snap = read_component_snapshot(pb_comp)
            local res_comp = find_ui_component(root, "popup_battle_results")
            local res_snap = read_component_snapshot(res_comp)
            local _, root_w, root_h = safe_ui_call(root, "Dimensions")
            local max_y = (type(root_h) == "number" and root_h > 0) and (root_h + 100) or 1500
            if res_comp and res_snap.found and res_snap.visible == true then
                local br_panel = find_ui_descendant_by_id(res_comp, ui_ctor, "battle_results", 4) or res_comp
                local tx_br = find_ui_descendant_by_id(br_panel, ui_ctor, "tx_battle_results", 4)
                local tx_snap = read_component_snapshot(tx_br)
                local tx_state = type(tx_snap.current_state) == "string" and tx_snap.current_state:lower() or ""
                local set_order = { "button_set_win", "button_set_lose", "button_set_draw" }
                if tx_state:find("defeat") or tx_state:find("lose") or tx_state:find("loss") then
                    set_order = { "button_set_lose", "button_set_draw", "button_set_win" }
                elseif tx_state:find("draw") or tx_state:find("stalemate") then
                    set_order = { "button_set_draw", "button_set_lose", "button_set_win" }
                end
                local candidates = {}
                local seen_cand = {}
                local function add_cand(b, bs)
                    if not (b and bs and bs.found and bs.visible == true and bs.interactive == true and bs.current_state ~= "inactive") then
                        return
                    end
                    local ok_bp, _, bpy = safe_ui_call(b, "Position")
                    if ok_bp and type(bpy) == "number" and (bpy < -50 or bpy > max_y) then
                        return
                    end
                    local bid = tostring(bs.id or "")
                    if not seen_cand[bid] then
                        seen_cand[bid] = true
                        table.insert(candidates, { comp = b, snap = bs })
                    end
                end
                for _, cname in ipairs(set_order) do
                    local cset = find_ui_descendant_by_id(br_panel, ui_ctor, cname, 3)
                    local csnap = read_component_snapshot(cset)
                    if cset and csnap.found and csnap.visible == true then
                        local ok_cc, n_ch = safe_ui_call(cset, "ChildCount")
                        local ok_fd, find_fn = pcall(function() return cset.Find end)
                        if ok_cc and type(n_ch) == "number" and ok_fd and type(find_fn) == "function" then
                            for i = 0, math.min(n_ch, 16) - 1 do
                                local ok_f, p = pcall(find_fn, cset, i)
                                if ok_f then
                                    local b = wrap_ui_component(ui_ctor, p)
                                    local bs = b and read_component_snapshot(b) or nil
                                    add_cand(b, bs)
                                end
                            end
                        end
                    end
                end
                for _, bid in ipairs({
                    "button_dismiss_results", "button_ok", "button_tick", "button_close",
                    "button_release", "button_ransom", "button_kill", "button_enslave",
                    "button_occupy", "button_loot", "button_sack", "button_raze", "button_subjugate",
                }) do
                    local b = find_ui_descendant_by_id(res_comp, ui_ctor, bid, 5)
                    local bs = b and read_component_snapshot(b) or nil
                    add_cand(b, bs)
                end
                local chosen_btn, chosen_snap = nil, nil
                if #candidates > 0 then
                    local att = (type(action.attempt) == "number" and action.attempt >= 1) and math.floor(action.attempt) or 1
                    local pick = ((att - 1) % #candidates) + 1
                    chosen_btn = candidates[pick].comp
                    chosen_snap = candidates[pick].snap
                end
                if not chosen_btn then
                    detail = "popup_battle_results visible but no interactive button found"
                else
                    local ok_bp, _, bpy = safe_ui_call(chosen_btn, "Position")
                    if ok_bp and type(bpy) == "number" and (bpy < -50 or bpy > max_y) then
                        detail = "popup_battle_results button off-screen/animating (y=" .. tostring(bpy) .. ")"
                    else
                        local c_ok, c_msg, c_ret = click_ui_component(chosen_btn, chosen_snap, "popup_battle_results", root)
                        ok_call = c_ok
                        detail = c_msg .. " (dismiss_results)"
                        if c_ok and type(c_ret) == "table" then
                            c_ret.panel = "popup_battle_results"
                            c_ret.choice = "dismiss_results"
                            c_ret.battle_outcome = tx_snap.current_state
                            res.return_value = c_ret
                        end
                    end
                end
            elseif pb_comp and pb_snap.found and pb_snap.visible == true then
                local btn, bsnap = nil, nil
                local target_id = (raw_choice == "retreat") and "button_retreat" or "button_autoresolve"
                local siege_hold_mode = (raw_choice == "maintain_siege" or raw_choice == "continue_siege")
                if not siege_hold_mode then
                    local ar_panel = find_ui_descendant_by_id(pb_comp, ui_ctor, "autoresolve_panel", 6)
                    local ar_snap = read_component_snapshot(ar_panel)
                    if ar_panel and ar_snap.found and ar_snap.visible == true then
                        local ar_cands = (raw_choice == "retreat")
                            and { "button_cancel_autoresolve" }
                            or { "button_balanced", "button_aggressive", "button_defensive" }
                        for _, bid in ipairs(ar_cands) do
                            local ab = find_ui_descendant_by_id(ar_panel, ui_ctor, bid, 3)
                            local abs = read_component_snapshot(ab)
                            if ab and abs.found and abs.visible == true and abs.interactive == true and abs.current_state ~= "inactive" then
                                local ok_abp, _, abpy = safe_ui_call(ab, "Position")
                                if not ok_abp or type(abpy) ~= "number" or (abpy >= -50 and abpy <= max_y) then
                                    btn, bsnap = ab, abs
                                    target_id = bid
                                    break
                                end
                            end
                        end
                    end
                end
                if not btn then
                    if not siege_hold_mode then
                        local bsa = find_ui_descendant_by_id(pb_comp, ui_ctor, "button_set_attack", 6) or pb_comp
                        btn = find_ui_descendant_by_id(bsa, ui_ctor, target_id, 3)
                        bsnap = read_component_snapshot(btn)
                    end
                    local siege_panel = find_ui_descendant_by_id(pb_comp, ui_ctor, "siege_information_panel", 5)
                    local bss = find_ui_descendant_by_id(pb_comp, ui_ctor, "button_set_siege", 6)
                    if not (btn and bsnap and bsnap.found and bsnap.visible == true and bsnap.interactive == true and bsnap.current_state ~= "inactive") and (siege_panel or bss or siege_hold_mode) then
                        local siege_cands = (raw_choice == "retreat")
                            and { "button_retreat" }
                            or { "button_continue_siege", "button_surround", "button_maintain_siege", "button_maintain_blockade" }
                        target_id = siege_cands[1]
                        local search_roots = {}
                        if bss then table.insert(search_roots, bss) end
                        if siege_panel then table.insert(search_roots, siege_panel) end
                        table.insert(search_roots, pb_comp)
                        for _, sroot in ipairs(search_roots) do
                            for _, sid in ipairs(siege_cands) do
                                local sbtn = find_ui_descendant_by_id(sroot, ui_ctor, sid, 4)
                                local ssnap = read_component_snapshot(sbtn)
                                if sbtn and ssnap.found and ssnap.visible == true and ssnap.interactive == true and ssnap.current_state ~= "inactive" then
                                    btn, bsnap = sbtn, ssnap
                                    target_id = sid
                                    break
                                end
                            end
                            if btn and bsnap and bsnap.found and bsnap.current_state ~= "inactive" then break end
                        end
                    end
                end
                if not (btn and bsnap.found and bsnap.visible == true and bsnap.interactive == true and bsnap.current_state ~= "inactive") then
                    detail = "popup_pre_battle: " .. target_id .. " unavailable (state=" .. tostring(bsnap and bsnap.current_state) .. ")"
                else
                    local ok_bp, _, bpy = safe_ui_call(btn, "Position")
                    if ok_bp and type(bpy) == "number" and (bpy < -50 or bpy > max_y) then
                        detail = "popup_pre_battle: " .. tostring(bsnap.id) .. " off-screen/animating (y=" .. tostring(bpy) .. ")"
                    else
                        local c_ok, c_msg, c_ret = click_ui_component(btn, bsnap, "popup_pre_battle", root)
                        ok_call = c_ok
                        detail = c_msg .. " (" .. raw_choice .. ")"
                        if c_ok and type(c_ret) == "table" then
                            c_ret.panel = "popup_pre_battle"
                            c_ret.choice = raw_choice
                            res.return_value = c_ret
                        end
                    end
                end
            else
                detail = "no visible popup_pre_battle or popup_battle_results panel"
            end
        end

    elseif action.type == "probe_siege" then
        local nat = ensure_native()
        if not nat or type(nat.probe_siege) ~= "function" then
            detail = "native state_writer.dll unavailable (probe_siege): " .. tostring(M.native_error)
        elseif type(cqi) == "number" then
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local ok_p, n_ok, n_json = pcall(nat.probe_siege, model, ch_obj, "character")
                if not ok_p then
                    detail = "native probe_siege error: " .. tostring(n_ok)
                else
                    ok_call = (n_ok == true)
                    local ok_j, dec = pcall(json.decode, tostring(n_json))
                    if ok_j and type(dec) == "table" then
                        res.return_value = dec
                        detail = "has_siege=" .. tostring(dec.has_siege) .. " can_assault=" .. tostring(dec.can_assault)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        elseif type(action.region_key) == "string" and action.region_key ~= "" then
            local ok_rm, rm = pcall(world.region_manager, world)
            local ok_r, region = false, nil
            if ok_rm and safe_interface_exists(rm) then
                ok_r, region = pcall(rm.region_by_key, rm, action.region_key)
            end
            local gar_obj = nil
            if ok_r and safe_interface_exists(region) and type(region.garrison_residence) == "function" then
                local ok_g, g = pcall(region.garrison_residence, region)
                if ok_g and safe_interface_exists(g) then gar_obj = g end
            end
            if not gar_obj then
                detail = "region garrison_residence not found: " .. tostring(action.region_key)
            else
                local ok_p, n_ok, n_json = pcall(nat.probe_siege, model, gar_obj, "garrison")
                if not ok_p then
                    detail = "native probe_siege(garrison) error: " .. tostring(n_ok)
                else
                    ok_call = (n_ok == true)
                    local ok_j, dec = pcall(json.decode, tostring(n_json))
                    if ok_j and type(dec) == "table" then
                        res.return_value = dec
                        detail = "has_siege=" .. tostring(dec.has_siege) .. " can_assault=" .. tostring(dec.can_assault)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        else
            detail = "probe_siege requires character_cqi or region_key"
        end

    elseif action.type == "build_siege_equipment" then
        local nat = ensure_native()
        if not nat or type(nat.build_siege_equipment) ~= "function" then
            detail = "native state_writer.dll unavailable (build_siege_equipment): " .. tostring(M.native_error)
        else
            local ok_c, ch_obj = false, nil
            if type(cqi) == "number" then
                ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            elseif type(fkey) == "string" and fkey ~= "" and type(world.faction_by_key) == "function" then
                local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
                if ok_f and safe_interface_exists(fac_obj) and type(fac_obj.military_force_list) == "function" then
                    local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
                    if ok_ml and safe_interface_exists(mlist) then
                        for i = 0, mlist:num_items() - 1 do
                            local mf = mlist:item_at(i)
                            if safe_interface_exists(mf) then
                                local ok_hg, has_g = pcall(mf.has_general, mf)
                                if ok_hg and has_g == true then
                                    local ok_g, gch = pcall(mf.general_character, mf)
                                    if ok_g and safe_interface_exists(gch) and type(gch.is_besieging) == "function" then
                                        local ok_bs, is_bs = pcall(gch.is_besieging, gch)
                                        if ok_bs and is_bs == true then
                                            ok_c, ch_obj = true, gch
                                            break
                                        end
                                    end
                                end
                            end
                        end
                    end
                end
            end
            if not ok_c or not safe_interface_exists(ch_obj) then
                if action.only_if_besieging == true and type(cqi) ~= "number" then
                    ok_call = true
                    res.skipped = true
                    detail = "skipped auto siege follow-up (no besieging army found for " .. tostring(fkey) .. ")"
                else
                    detail = (type(cqi) == "number") and ("character not found: " .. tostring(cqi)) or "build_siege_equipment requires numeric character_cqi or besieging faction_key"
                end
            elseif action.only_if_besieging == true and type(ch_obj.is_besieging) == "function" and not (select(2, pcall(ch_obj.is_besieging, ch_obj)) == true) then
                ok_call = true
                res.skipped = true
                detail = "skipped auto siege follow-up (character force is not besieging)"
            else
                local spec = "auto"
                if type(action.item_key) == "string" and action.item_key ~= "" then
                    spec = action.item_key
                elseif type(action.equipment) == "string" and action.equipment ~= "" then
                    spec = action.equipment
                end
                local ok_p, n_ok, n_json = pcall(nat.build_siege_equipment, model, ch_obj, spec)
                if not ok_p then
                    detail = "native build_siege_equipment error: " .. tostring(n_ok)
                elseif action.only_if_besieging == true and n_ok ~= true and tostring(n_json):lower():find("not besieging") then
                    ok_call = true
                    res.skipped = true
                    detail = "skipped auto siege follow-up (" .. tostring(n_json) .. ")"
                else
                    ok_call = (n_ok == true)
                    local ok_j, dec = pcall(json.decode, tostring(n_json))
                    if ok_j and type(dec) == "table" then
                        res.return_value = dec
                        detail = "added_count=" .. tostring(dec.added_count) .. " queued_count=" .. tostring(dec.queued_count)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "maintain_siege" then
        local nat = ensure_native()
        if not nat or type(nat.maintain_siege) ~= "function" then
            detail = "native state_writer.dll unavailable (maintain_siege): " .. tostring(M.native_error)
        else
            local ok_c, ch_obj = false, nil
            if type(cqi) == "number" then
                ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            elseif type(fkey) == "string" and fkey ~= "" and type(world.faction_by_key) == "function" then
                local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
                if ok_f and safe_interface_exists(fac_obj) and type(fac_obj.military_force_list) == "function" then
                    local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
                    if ok_ml and safe_interface_exists(mlist) then
                        for i = 0, mlist:num_items() - 1 do
                            local mf = mlist:item_at(i)
                            if safe_interface_exists(mf) then
                                local ok_hg, has_g = pcall(mf.has_general, mf)
                                if ok_hg and has_g == true then
                                    local ok_g, gch = pcall(mf.general_character, mf)
                                    if ok_g and safe_interface_exists(gch) and type(gch.is_besieging) == "function" then
                                        local ok_bs, is_bs = pcall(gch.is_besieging, gch)
                                        if ok_bs and is_bs == true then
                                            ok_c, ch_obj = true, gch
                                            break
                                        end
                                    end
                                end
                            end
                        end
                    end
                end
            end
            if not ok_c or not safe_interface_exists(ch_obj) then
                if action.only_if_besieging == true and type(cqi) ~= "number" then
                    ok_call = true
                    res.skipped = true
                    detail = "skipped auto siege follow-up (no besieging army found for " .. tostring(fkey) .. ")"
                else
                    detail = (type(cqi) == "number") and ("character not found: " .. tostring(cqi)) or "maintain_siege requires numeric character_cqi or besieging faction_key"
                end
            elseif action.only_if_besieging == true and type(ch_obj.is_besieging) == "function" and not (select(2, pcall(ch_obj.is_besieging, ch_obj)) == true) then
                ok_call = true
                res.skipped = true
                detail = "skipped auto siege follow-up (character force is not besieging)"
            else
                local ok_p, n_ok, n_json = pcall(nat.maintain_siege, model, ch_obj)
                if not ok_p then
                    detail = "native maintain_siege error: " .. tostring(n_ok)
                elseif action.only_if_besieging == true and n_ok ~= true and tostring(n_json):lower():find("not besieging") then
                    ok_call = true
                    res.skipped = true
                    detail = "skipped auto siege follow-up (" .. tostring(n_json) .. ")"
                else
                    ok_call = (n_ok == true)
                    local ok_j, dec = pcall(json.decode, tostring(n_json))
                    if ok_j and type(dec) == "table" then
                        res.return_value = dec
                        detail = "maintained=" .. tostring(dec.maintained) .. " after_state=" .. tostring(dec.after_state)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "initiate_siege_assault" then
        local nat = ensure_native()
        if not nat or type(nat.initiate_siege_assault) ~= "function" then
            detail = "native state_writer.dll unavailable (initiate_siege_assault): " .. tostring(M.native_error)
        elseif type(cqi) ~= "number" then
            detail = "initiate_siege_assault requires numeric character_cqi"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local ok_p, n_ok, n_json = pcall(nat.initiate_siege_assault, model, ch_obj)
                if not ok_p then
                    detail = "native initiate_siege_assault error: " .. tostring(n_ok)
                else
                    ok_call = (n_ok == true)
                    local dec = decode_native_json(n_json)
                    if dec then
                        res.return_value = dec
                        detail = "assault_initiated=" .. tostring(dec.assault_initiated) .. " pre_battle_state=" .. tostring(dec.pre_battle_state)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "probe_force_management" then
        local nat = ensure_native()
        if not nat or type(nat.probe_force_management) ~= "function" then
            detail = "native state_writer.dll unavailable (probe_force_management): " .. tostring(M.native_error)
        elseif type(fkey) ~= "string" or fkey == "" then
            detail = "probe_force_management requires faction_key"
        else
            local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
            if not ok_f or not safe_interface_exists(fac_obj) then
                detail = "faction not found: " .. tostring(fkey)
            else
                local stl_obj = nil
                local rlist = fac_obj.region_list and select(2, pcall(fac_obj.region_list, fac_obj)) or nil
                if safe_interface_exists(rlist) and rlist:num_items() > 0 then
                    local reg0 = rlist:item_at(0)
                    local ok_s, s_obj = pcall(reg0.settlement, reg0)
                    if ok_s and safe_interface_exists(s_obj) then
                        stl_obj = s_obj
                    end
                end
                local ok_p, n_ok, n_json = pcall(nat.probe_force_management, model, fac_obj, stl_obj)
                if not ok_p then
                    detail = "native probe_force_management error: " .. tostring(n_ok)
                else
                    ok_call = (n_ok == true)
                    local dec = decode_native_json(n_json)
                    if dec then
                        res.return_value = dec
                        detail = "armies=" .. tostring(dec.army_count) .. "/" .. tostring(dec.army_cap) .. " candidates=" .. tostring(dec.candidate_count)
                    else
                        res.return_value = tostring(n_json)
                        detail = tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "disband_unit" then
        local nat = ensure_native()
        if not nat or type(nat.disband_unit) ~= "function" then
            detail = "native state_writer.dll unavailable (disband_unit): " .. tostring(M.native_error)
        elseif type(cqi) ~= "number" then
            detail = "disband_unit requires numeric character_cqi"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local unit_uds, u_err = resolve_force_units(ch_obj, action)
                if not unit_uds then
                    detail = u_err
                else
                    local unpack_fn = unpack or table.unpack
                    local ok_p, n_ok, n_json = pcall(nat.disband_unit, model, ch_obj, unpack_fn(unit_uds))
                    if not ok_p then
                        detail = "native disband_unit error: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        local dec = decode_native_json(n_json)
                        res.return_value = dec or tostring(n_json)
                        detail = dec and ("disbanded=" .. tostring(dec.disbanded) .. " " .. tostring(dec.units_before) .. "->" .. tostring(dec.units_after)) or tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "disband_army" then
        if type(cqi) ~= "number" then
            detail = "disband_army requires numeric character_cqi"
        elseif not ch_before or not ch_before.exists then
            detail = "character not found: " .. tostring(cqi)
        elseif type(cm.kill_character) ~= "function" then
            detail = "cm:kill_character unavailable"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character interface unavailable: " .. tostring(cqi)
            else
                local ok_b, is_bes = pcall(ch_obj.is_besieging, ch_obj)
                local ok_hmf, has_mf = pcall(ch_obj.has_military_force, ch_obj)
                local ok_mf, mf = false, nil
                if ok_hmf and has_mf then
                    ok_mf, mf = pcall(ch_obj.military_force, ch_obj)
                end
                local ok_ul, ulist = false, nil
                if ok_mf and safe_interface_exists(mf) then
                    ok_ul, ulist = pcall(mf.unit_list, mf)
                end
                local ucnt = 0
                if ok_ul and safe_interface_exists(ulist) then
                    local ok_ni, ni = pcall(ulist.num_items, ulist)
                    if ok_ni and type(ni) == "number" then ucnt = ni end
                end
                local max_u = (type(action.max_units) == "number" and action.max_units > 0) and action.max_units or 2
                local is_leader = false
                local mobile_count = 0
                if type(fkey) == "string" and fkey ~= "" and type(world.faction_by_key) == "function" then
                    local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
                    if ok_f and safe_interface_exists(fac_obj) then
                        local ok_hl, has_l = pcall(fac_obj.has_faction_leader, fac_obj)
                        if ok_hl and has_l == true then
                            local ok_fl, fl_obj = pcall(fac_obj.faction_leader, fac_obj)
                            if ok_fl and safe_interface_exists(fl_obj) then
                                local ok_lc, lcqi = pcall(fl_obj.cqi, fl_obj)
                                if ok_lc and lcqi == cqi then is_leader = true end
                            end
                        end
                        local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
                        if ok_ml and safe_interface_exists(mlist) then
                            for i = 0, mlist:num_items() - 1 do
                                local mfi = mlist:item_at(i)
                                if safe_interface_exists(mfi) then
                                    local ok_hg, is_gar = pcall(mfi.has_garrison_residence, mfi)
                                    local ok_up, upk = pcall(mfi.upkeep, mfi)
                                    local is_static = (ok_hg and is_gar == true) and (ok_up and type(upk) == "number" and upk == 0)
                                    if not is_static then
                                        mobile_count = mobile_count + 1
                                    end
                                end
                            end
                        end
                    end
                end
                if ok_b and is_bes == true then
                    detail = "cannot disband_army while besieging"
                elseif is_leader then
                    detail = "cannot disband_army on faction leader"
                elseif not (ok_mf and safe_interface_exists(mf)) or ucnt <= 0 then
                    detail = "character has no military force to disband"
                elseif ucnt > max_u then
                    detail = "disband_army refused: force has " .. tostring(ucnt) .. " units (max " .. tostring(max_u) .. ")"
                elseif mobile_count > 0 and mobile_count < 2 then
                    detail = "disband_army refused: faction has fewer than 2 mobile forces"
                else
                    local lookup = resolve_char_lookup(action, ch_before)
                    local ok_k, k_ret = pcall(cm.kill_character, cm, lookup, true, false)
                    ok_call = (ok_k == true)
                    res.return_value = k_ret
                    detail = ok_call and ("disbanded army cqi=" .. tostring(cqi) .. " units=" .. tostring(ucnt)) or tostring(k_ret)
                end
            end
        end

    elseif action.type == "merge_units" then
        local nat = ensure_native()
        if not nat or type(nat.merge_units) ~= "function" then
            detail = "native state_writer.dll unavailable (merge_units): " .. tostring(M.native_error)
        elseif type(cqi) ~= "number" then
            detail = "merge_units requires numeric character_cqi"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local unit_uds, u_err = resolve_force_units(ch_obj, action)
                if not unit_uds then
                    detail = u_err
                elseif #unit_uds < 2 then
                    detail = "merge_units requires at least 2 units"
                else
                    local unpack_fn = unpack or table.unpack
                    local ok_p, n_ok, n_json = pcall(nat.merge_units, model, ch_obj, unpack_fn(unit_uds))
                    if not ok_p then
                        detail = "native merge_units error: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        local dec = decode_native_json(n_json)
                        res.return_value = dec or tostring(n_json)
                        detail = dec and ("merged " .. tostring(dec.units_before) .. "->" .. tostring(dec.units_after)) or tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "transfer_units" then
        local nat = ensure_native()
        local src_cqi = type(action.source_character_cqi) == "number" and action.source_character_cqi or cqi
        local dst_cqi = action.target_character_cqi
        if not nat or type(nat.transfer_units) ~= "function" then
            detail = "native state_writer.dll unavailable (transfer_units): " .. tostring(M.native_error)
        elseif type(src_cqi) ~= "number" or type(dst_cqi) ~= "number" then
            detail = "transfer_units requires numeric character_cqi and target_character_cqi"
        else
            local ok_s, src_ch = pcall(model.character_for_command_queue_index, model, math.floor(src_cqi))
            local ok_d, dst_ch = pcall(model.character_for_command_queue_index, model, math.floor(dst_cqi))
            if not ok_s or not safe_interface_exists(src_ch) then
                detail = "source character not found: " .. tostring(src_cqi)
            elseif not ok_d or not safe_interface_exists(dst_ch) then
                detail = "target character not found: " .. tostring(dst_cqi)
            else
                local unit_uds, u_err = resolve_force_units(src_ch, action)
                if not unit_uds then
                    detail = u_err
                else
                    local unpack_fn = unpack or table.unpack
                    local ok_p, n_ok, n_json = pcall(nat.transfer_units, model, src_ch, dst_ch, unpack_fn(unit_uds))
                    if not ok_p then
                        detail = "native transfer_units error: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        local dec = decode_native_json(n_json)
                        res.return_value = dec or tostring(n_json)
                        detail = dec and ("transferred=" .. tostring(dec.transferred) .. " src=" .. tostring(dec.src_units_before) .. "->" .. tostring(dec.src_units_after) .. " dst=" .. tostring(dec.dst_units_before) .. "->" .. tostring(dec.dst_units_after)) or tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "raise_army" then
        local nat = ensure_native()
        local rkey = action.region_key or action.settlement_key
        if not nat or type(nat.raise_army) ~= "function" then
            detail = "native state_writer.dll unavailable (raise_army): " .. tostring(M.native_error)
        elseif type(fkey) ~= "string" or fkey == "" or type(rkey) ~= "string" or rkey == "" then
            detail = "raise_army requires faction_key and region_key"
        else
            local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
            local ok_rm, rm = pcall(world.region_manager, world)
            local ok_r, reg_obj = false, nil
            if ok_rm and safe_interface_exists(rm) and type(rm.region_by_key) == "function" then
                ok_r, reg_obj = pcall(rm.region_by_key, rm, rkey)
            end
            local ok_s, settle_obj = false, nil
            if ok_r and safe_interface_exists(reg_obj) and type(reg_obj.settlement) == "function" then
                ok_s, settle_obj = pcall(reg_obj.settlement, reg_obj)
            end
            if not ok_f or not safe_interface_exists(fac_obj) then
                detail = "faction not found: " .. tostring(fkey)
            elseif not ok_s or not safe_interface_exists(settle_obj) then
                detail = "settlement not found for region: " .. tostring(rkey)
            else
                local cand_arg, cerr = resolve_cand_arg(model, action)
                if cerr then
                    detail = cerr
                else
                    local ok_p, n_ok, n_json = pcall(nat.raise_army, model, fac_obj, settle_obj, cand_arg)
                    if not ok_p then
                        detail = "native raise_army error: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        local dec = decode_native_json(n_json)
                        if ok_call and type(dec) == "table" and type(dec.force_cqi) == "number" and type(model.military_force_for_command_queue_index) == "function" then
                            local ok_mf, mf_obj = pcall(model.military_force_for_command_queue_index, model, dec.force_cqi)
                            if ok_mf and safe_interface_exists(mf_obj) and type(mf_obj.general_character) == "function" then
                                local ok_gc, gc_obj = pcall(mf_obj.general_character, mf_obj)
                                if ok_gc and safe_interface_exists(gc_obj) and type(gc_obj.command_queue_index) == "function" then
                                    local ok_qi, qi = pcall(gc_obj.command_queue_index, gc_obj)
                                    if ok_qi and type(qi) == "number" then
                                        dec.character_cqi = qi
                                    end
                                end
                            end
                        end
                        if ok_call and type(dec) == "table" and type(dec.character_cqi) == "number"
                            and type(action.recruit_units) == "table" and #action.recruit_units > 0
                            and type(nat.recruit_unit) == "function" then
                            local ok_rc, rch_obj = pcall(model.character_for_command_queue_index, model, dec.character_cqi)
                            if ok_rc and safe_interface_exists(rch_obj) then
                                local rlookup = (type(fkey) == "string" and fkey ~= "")
                                    and ("faction:" .. fkey .. ",character_cqi:" .. tostring(dec.character_cqi))
                                    or ("character_cqi:" .. tostring(dec.character_cqi))
                                if type(cm.force_character_force_into_stance) == "function" then
                                    pcall(cm.force_character_force_into_stance, cm, rlookup, "MILITARY_FORCE_ACTIVE_STANCE_TYPE_MUSTER")
                                end
                                local recruited = {}
                                for _, ukey in ipairs(action.recruit_units) do
                                    if type(ukey) == "string" and ukey ~= "" then
                                        local ok_ru, r_ok, r_msg = pcall(nat.recruit_unit, model, rch_obj, ukey)
                                        recruited[#recruited + 1] = {
                                            unit_key = ukey,
                                            ok = (ok_ru and r_ok == true),
                                            message = ok_ru and tostring(r_msg) or ("native recruit_unit exception: " .. tostring(r_ok)),
                                        }
                                    end
                                end
                                dec.recruited = recruited
                            end
                        end
                        res.return_value = dec or tostring(n_json)
                        detail = dec and ("raised force_cqi=" .. tostring(dec.force_cqi) .. " cqi=" .. tostring(dec.character_cqi) .. " cost=" .. tostring(dec.cost)) or tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "appoint_general" then
        local nat = ensure_native()
        if not nat or type(nat.appoint_general) ~= "function" then
            detail = "native state_writer.dll unavailable (appoint_general): " .. tostring(M.native_error)
        elseif type(cqi) ~= "number" then
            detail = "appoint_general requires numeric character_cqi"
        else
            local ok_c, ch_obj = pcall(model.character_for_command_queue_index, model, cqi)
            if not ok_c or not safe_interface_exists(ch_obj) then
                detail = "character not found: " .. tostring(cqi)
            else
                local mf_cqi = nil
                local ok_mf0, mf0 = pcall(ch_obj.military_force, ch_obj)
                if ok_mf0 and safe_interface_exists(mf0) and type(mf0.command_queue_index) == "function" then
                    local ok_q0, q0 = pcall(mf0.command_queue_index, mf0)
                    if ok_q0 and type(q0) == "number" then mf_cqi = q0 end
                end
                local cand_arg, cerr = resolve_cand_arg(model, action)
                if cerr then
                    detail = cerr
                else
                    local ok_p, n_ok, n_json = pcall(nat.appoint_general, model, ch_obj, cand_arg)
                    if not ok_p then
                        detail = "native appoint_general error: " .. tostring(n_ok)
                    else
                        ok_call = (n_ok == true)
                        local dec = decode_native_json(n_json)
                        if ok_call and type(dec) == "table" and type(mf_cqi) == "number" and type(model.military_force_for_command_queue_index) == "function" then
                            local ok_mf, mf_obj = pcall(model.military_force_for_command_queue_index, model, mf_cqi)
                            if ok_mf and safe_interface_exists(mf_obj) and type(mf_obj.general_character) == "function" then
                                local ok_gc, gc_obj = pcall(mf_obj.general_character, mf_obj)
                                if ok_gc and safe_interface_exists(gc_obj) and type(gc_obj.command_queue_index) == "function" then
                                    local ok_qi, qi = pcall(gc_obj.command_queue_index, gc_obj)
                                    if ok_qi and type(qi) == "number" then
                                        dec.force_cqi = mf_cqi
                                        dec.character_cqi = qi
                                    end
                                end
                            end
                        end
                        res.return_value = dec or tostring(n_json)
                        detail = dec and ("appointed cqi=" .. tostring(dec.character_cqi) .. " cost=" .. tostring(dec.cost)) or tostring(n_json)
                    end
                end
            end
        end

    elseif action.type == "probe_terrain_map" then
        local nat = ensure_native()
        if not nat or type(nat.probe_terrain_map) ~= "function" then
            detail = "native state_writer.dll unavailable (probe_terrain_map): " .. tostring(M.native_error)
        else
            local out_path = action.output_path
            if type(out_path) ~= "string" or out_path == "" or contains_dotdot(out_path) then
                out_path = join_path(M.base_dir, "terrain_map.twmap")
            end
            local ok_p, n_ok, n_json = pcall(nat.probe_terrain_map, model, out_path)
            if not ok_p then
                detail = "native probe_terrain_map error: " .. tostring(n_ok)
            else
                ok_call = (n_ok == true)
                local dec = decode_native_json(n_json)
                if dec then
                    res.return_value = dec
                    detail = "terrain " .. tostring(dec.width) .. "x" .. tostring(dec.height) .. " bridges=" .. tostring(dec.landbridges)
                else
                    res.return_value = tostring(n_json)
                    detail = tostring(n_json)
                end
            end
        end

    elseif action.type == "probe_character_api" then
        -- Read-only discovery: list interface method names and read zero-argument movement getters.
        local guesses = {
            "action_points_remaining_percent", "action_points_per_turn", "action_points_remaining",
            "action_points", "movement_points", "movement_points_remaining", "movement_points_per_turn",
            "has_moved", "turns_in_own_regions", "turns_in_enemy_regions", "is_embarked", "in_settlement",
            "has_garrison_residence", "logical_position_x", "logical_position_y", "display_position_x",
            "display_position_y", "is_besieging", "is_in_ambush",
        }
        local function method_names(obj)
            local names = {}
            local mt = type(getmetatable) == "function" and getmetatable(obj) or nil
            local idx = type(mt) == "table" and (type(mt.__index) == "table" and mt.__index or mt) or nil
            if type(idx) == "table" then
                for k, _ in pairs(idx) do
                    if type(k) == "string" then names[#names + 1] = k end
                end
            end
            table.sort(names)
            return names
        end
        local function read_getters(obj, names)
            local out, seen = {}, {}
            local function try(n)
                if seen[n] then return end
                seen[n] = true
                local ok_f, fn = pcall(function() return obj[n] end)
                if not ok_f or type(fn) ~= "function" then return end
                local ok_v, v = pcall(fn, obj)
                if ok_v and (type(v) == "number" or type(v) == "boolean" or type(v) == "string") then
                    out[n] = v
                elseif not ok_v then
                    out[n] = "error"
                end
            end
            for _, n in ipairs(guesses) do try(n) end
            for _, n in ipairs(names) do
                local l = string.lower(n)
                if l:find("action") or l:find("point") or l:find("move") or l:find("march") then try(n) end
            end
            return out
        end
        local ok_c, ch = pcall(model.character_for_command_queue_index, model, cqi)
        if type(cqi) ~= "number" or not ok_c or not safe_interface_exists(ch) then
            detail = "character not found: " .. tostring(cqi)
        else
            local payload = { character_methods = method_names(ch) }
            payload.character_values = read_getters(ch, payload.character_methods)
            if type(ch.military_force) == "function" then
                local ok_m, mf = pcall(ch.military_force, ch)
                if ok_m and safe_interface_exists(mf) then
                    payload.force_methods = method_names(mf)
                    payload.force_values = read_getters(mf, payload.force_methods)
                end
            end
            res.return_value = payload
            ok_call = true
            detail = "character_methods=" .. tostring(#payload.character_methods)
        end

    elseif action.type == "inspect" then
        local payload = {}
        if type(action.faction_key) == "string" and action.faction_key ~= "" then
            local ok_f, fac_obj = pcall(world.faction_by_key, world, action.faction_key)
            if ok_f and safe_interface_exists(fac_obj) then
                local chars = {}
                if type(fac_obj.character_list) == "function" then
                    local ok_cl, clist = pcall(fac_obj.character_list, fac_obj)
                    if ok_cl and safe_interface_exists(clist) and type(clist.num_items) == "function" then
                        for i = 0, clist:num_items() - 1 do
                            local ch = clist:item_at(i)
                            if safe_interface_exists(ch) and type(ch.cqi) == "function" then
                                local ok_c, ccqi = pcall(ch.cqi, ch)
                                if ok_c and type(ccqi) == "number" then
                                    table.insert(chars, snapshot_character(model, ccqi))
                                end
                            end
                        end
                    end
                end
                local regs = {}
                if type(fac_obj.region_list) == "function" then
                    local ok_rl, rlist = pcall(fac_obj.region_list, fac_obj)
                    if ok_rl and safe_interface_exists(rlist) and type(rlist.num_items) == "function" then
                        for i = 0, rlist:num_items() - 1 do
                            local r = rlist:item_at(i)
                            if safe_interface_exists(r) and type(r.name) == "function" then
                                local rkey = r:name()
                                local dcqi = resolve_region_defender(world, rkey)
                                table.insert(regs, { region_key = rkey, defender_cqi = dcqi })
                            end
                        end
                    end
                end
                payload.faction = fac_before
                payload.characters = chars
                payload.regions = regs
            end
        end
        if type(action.region_key) == "string" and action.region_key ~= "" then
            local dcqi, owner_key, rerr = resolve_region_defender(world, action.region_key)
            local under_siege = nil
            local ok_rm, rm = pcall(world.region_manager, world)
            if ok_rm and rm then
                local ok_r, region = pcall(rm.region_by_key, rm, action.region_key)
                if ok_r and safe_interface_exists(region) and type(region.garrison_residence) == "function" then
                    local ok_g, gar = pcall(region.garrison_residence, region)
                    if ok_g and safe_interface_exists(gar) and type(gar.is_under_siege) == "function" then
                        local ok_u, us = pcall(gar.is_under_siege, gar)
                        if ok_u then under_siege = us end
                    end
                end
            end
            payload.region = {
                region_key = action.region_key,
                owner = owner_key,
                defender_cqi = dcqi,
                under_siege = under_siege,
                error = rerr,
            }
        end
        if cqi and ch_before then
            payload.character = ch_before
        end
        if action.include_ui == true then
            local root = get_ui_root(cm)
            local ui_ctor = resolve_global("UIComponent")
            local target_comp = root
            if type(action.ui_component_id) == "string" and action.ui_component_id ~= "" and root then
                target_comp = find_ui_component(root, action.ui_component_id)
            end
            if target_comp then
                local max_d = type(action.ui_depth) == "number" and math.max(1, math.min(12, math.floor(action.ui_depth))) or 4
                payload.ui_children = collect_visible_ui_tree(target_comp, ui_ctor, max_d)
            end
        end
        ok_call = true
        detail = "inspected"
        res.return_value = payload

    elseif action.type == "clear_pending" then
        local target_cid = action.target_command_id or action.command_id
        local target_fac = action.faction_key
        local kept = {}
        local cleared = 0
        for _, pending_cmd in ipairs(M.pending) do
            local should_remove = false
            if type(target_cid) == "string" and target_cid ~= "" then
                should_remove = (pending_cmd.command_id == target_cid)
            elseif type(target_fac) == "string" and target_fac ~= "" then
                should_remove = (pending_cmd.faction_key == target_fac)
            else
                should_remove = true
            end
            if should_remove then
                cleared = cleared + 1
            else
                table.insert(kept, pending_cmd)
            end
        end
        M.pending = kept
        ok_call = true
        detail = "cleared=" .. tostring(cleared) .. " remaining=" .. tostring(#M.pending)
        res.return_value = { cleared = cleared, remaining = #M.pending }

    elseif action.type == "dump_state" then
        local sr = resolve_global("state_reader")
        if type(sr) ~= "table" or (type(sr.dump_state) ~= "function" and type(sr.dump_state) ~= "userdata") then
            detail = "_G.state_reader.dump_state unavailable"
        else
            local req_id = (type(action.request_id) == "string" and action.request_id ~= "")
                and action.request_id or ("sw-" .. tostring(model:turn_number()))
            local spec = req_id
            if type(action.focus_factions) == "table" and #action.focus_factions > 0 then
                local parts = {}
                for _, k in ipairs(action.focus_factions) do
                    if type(k) == "string" and k ~= "" then parts[#parts + 1] = k end
                end
                if #parts > 0 then spec = spec .. "|focus=" .. table.concat(parts, ",") end
            elseif type(action.focus) == "string" and action.focus ~= "" then
                spec = spec .. "|focus=" .. action.focus
            end
            if action.full == true then spec = spec .. "|full=1" end
            local ok_ds, err_ds = pcall(sr.dump_state, req_id, spec)
            ok_call = ok_ds
            detail = ok_ds and ("dumped request_id=" .. req_id) or ("dump_state error: " .. tostring(err_ds))
            res.return_value = { request_id = req_id }
        end

    elseif action.type == "reveal_shroud" then
        local gi = cm and cm.game_interface
        if not gi then
            detail = "game_interface unavailable"
        else
            local fkey = (type(action.faction_key) == "string" and action.faction_key ~= "") and action.faction_key or nil
            if not fkey then
                local fl = world:faction_list()
                for fi = 0, fl:num_items() - 1 do
                    local fobj = fl:item_at(fi)
                    if fobj and fobj:is_human() then
                        fkey = fobj:name()
                        break
                    end
                end
            end
            local rl = world:region_manager():region_list()
            local revealed = 0
            local visible = 0
            if fkey and rl then
                for ri = 0, rl:num_items() - 1 do
                    local robj = rl:item_at(ri)
                    if robj then
                        local ok_r = pcall(gi.make_region_seen_in_shroud, gi, fkey, robj:name())
                        if ok_r then revealed = revealed + 1 end
                        -- "seen" alone left unmet factions' regions uncoloured on the
                        -- Faction Ownership map (MK1212, England observer, 2026-12-19);
                        -- live vision is what the user's working console snippet added.
                        local ok_v = pcall(function() gi:make_region_visible_in_shroud(fkey, robj:name()) end)
                        if ok_v then visible = visible + 1 end
                    end
                end
            end
            local show_flag = (action.show_shroud == true)
            local ok_sh, err_sh = pcall(gi.show_shroud, gi, show_flag)
            ok_call = ok_sh
            detail = ok_sh and ("revealed=" .. tostring(revealed) .. " visible=" .. tostring(visible) .. " faction=" .. tostring(fkey) .. " show_shroud=" .. tostring(show_flag)) or ("show_shroud error: " .. tostring(err_sh))
            res.return_value = { faction_key = fkey, revealed = revealed, visible = visible, show_shroud = show_flag }
        end

    elseif action.type == "set_camera" then
        local cui = resolve_global("CampaignUI")
        local gi = cm and cm.game_interface
        local before_pos = nil
        if cui and type(cui.GetCameraPosition) == "function" then
            local ok_gp, x0, y0, d0, b0, h0 = pcall(cui.GetCameraPosition)
            if ok_gp then before_pos = { x = x0, y = y0, d = d0, b = b0, h = h0 } end
        end
        local tx = tonumber(action.x)
        local ty = tonumber(action.y)
        if (not tx or not ty) and type(action.region_key) == "string" and action.region_key ~= "" then
            local reg = world:region_manager():region_by_key(action.region_key)
            if reg and not reg:is_null_interface() then
                local sett = reg:settlement()
                if sett and not sett:is_null_interface() then
                    tx = sett:display_position_x()
                    ty = sett:display_position_y()
                end
            end
        end
        if action.get_only == true then
            ok_call = (before_pos ~= nil)
            detail = ok_call and "camera position read" or "GetCameraPosition unavailable"
            res.return_value = { camera = before_pos }
        elseif type(action.region_waypoints) == "table" and #action.region_waypoints > 0 and gi and type(gi.scroll_camera) == "function" then
            local dur = tonumber(action.duration) or 14.0
            local d_val = tonumber(action.d) or (before_pos and before_pos.d) or 0.55
            local b_val = tonumber(action.b) or (before_pos and before_pos.b) or 0.0
            local h_val = tonumber(action.h) or (before_pos and before_pos.h) or 0.5
            local coords = {}
            for _, rkey in ipairs(action.region_waypoints) do
                if type(rkey) == "string" and rkey ~= "" then
                    local reg = world:region_manager():region_by_key(rkey)
                    if reg and not reg:is_null_interface() then
                        local sett = reg:settlement()
                        if sett and not sett:is_null_interface() then
                            coords[#coords + 1] = {
                                sett:display_position_x(),
                                sett:display_position_y(),
                                d_val,
                                b_val,
                                h_val,
                            }
                        end
                    end
                end
            end
            if #coords > 0 then
                local ok_sc, err_sc = pcall(gi.scroll_camera, gi, dur, unpack(coords))
                ok_call = ok_sc
                detail = ok_sc and ("scroll_camera region_waypoints dur=" .. tostring(dur) .. " pts=" .. tostring(#coords)) or ("scroll_camera error: " .. tostring(err_sc))
                res.return_value = { before = before_pos, waypoints = #coords, duration = dur }
            else
                detail = "region_waypoints resolved 0 valid regions"
            end
        elseif type(action.waypoints) == "table" and #action.waypoints > 0 and gi and type(gi.scroll_camera) == "function" then
            local dur = tonumber(action.duration) or 8.0
            local coords = {}
            for _, wp in ipairs(action.waypoints) do
                if type(wp) == "table" then
                    coords[#coords + 1] = {
                        tonumber(wp.x) or (before_pos and before_pos.x) or 0,
                        tonumber(wp.y) or (before_pos and before_pos.y) or 0,
                        tonumber(wp.d) or (before_pos and before_pos.d) or 0.5,
                        tonumber(wp.b) or (before_pos and before_pos.b) or 0.0,
                        tonumber(wp.h) or (before_pos and before_pos.h) or 0.5,
                    }
                end
            end
            local ok_sc, err_sc = pcall(gi.scroll_camera, gi, dur, unpack(coords))
            ok_call = ok_sc
            detail = ok_sc and ("scroll_camera dur=" .. tostring(dur) .. " pts=" .. tostring(#coords)) or ("scroll_camera error: " .. tostring(err_sc))
            res.return_value = { before = before_pos, waypoints = #coords, duration = dur }
        elseif tx and ty and cui then
            local instant = (action.instant ~= false)
            local fn = instant and cui.SetCameraTargetInstant or cui.SetCameraTarget
            local ok_mv, err_mv = pcall(fn, tx, ty)
            if ok_mv and tonumber(action.zoom) and type(cui.SetCameraZoom) == "function" then
                pcall(cui.SetCameraZoom, tonumber(action.zoom))
            end
            if ok_mv and tonumber(action.heading) and type(cui.SetCameraHeading) == "function" then
                pcall(cui.SetCameraHeading, tonumber(action.heading))
            end
            local after_pos = nil
            if type(cui.GetCameraPosition) == "function" then
                local ok_gp2, x1, y1, d1, b1, h1 = pcall(cui.GetCameraPosition)
                if ok_gp2 then after_pos = { x = x1, y = y1, d = d1, b = b1, h = h1 } end
            end
            ok_call = ok_mv
            detail = ok_mv and ("moved camera to " .. tostring(tx) .. "," .. tostring(ty)) or ("set_camera error: " .. tostring(err_mv))
            res.return_value = { before = before_pos, after = after_pos, x = tx, y = ty }
        else
            detail = "set_camera requires x/y, valid region_key, waypoints, or get_only=true"
        end

    elseif action.type == "select_strategic_filter" then
        -- Walk the UI tree with the same wrapper the rest of the bridge uses
        -- (a bare global UIComponent() call failed silently and found 0 nodes).
        -- filter: case-insensitive substring of component id, tooltip or text.
        -- click_id: exact component id to click instead of the first substring match.
        -- list_only: report matches without clicking. include_hidden: also walk hidden nodes.
        local root = get_ui_root(cm)
        local ui_ctor = resolve_global("UIComponent")
        local target_filter = string.lower(tostring(action.filter or "ownership"))
        -- find_id: preferred path. One native lookup by component id, no Lua tree walk.
        -- Live 2026-12-14: long Lua walks (2406 nodes) or a walk after a filter click
        -- stopped the bridge poll timer. Strategic Map ids: radar = "Faction Ownership",
        -- diplomacy_status, diplomacy_attitude_faction, region_happiness ("Control").
        -- expect_tooltip guards against a different component sharing the id.
        local find_id = (type(action.find_id) == "string" and action.find_id ~= "") and action.find_id or nil
        if find_id then
            local comp = nil
            -- sibling_of: resolve find_id among the children of this unique component's parent
            -- (Strategic Map: "radar" also names a minimap component elsewhere in the tree).
            local sibling_of = (type(action.sibling_of) == "string" and action.sibling_of ~= "") and action.sibling_of or nil
            if root and sibling_of then
                local anchor = find_ui_component(root, sibling_of)
                local ok_p, parent_ptr = false, nil
                if anchor then ok_p, parent_ptr = safe_ui_call(anchor, "Parent") end
                local parent = ok_p and wrap_ui_component(ui_ctor, parent_ptr) or nil
                if parent then comp = find_ui_descendant_by_id(parent, ui_ctor, find_id, 1) end
            elseif root then
                comp = find_ui_component(root, find_id)
            end
            if not comp then
                detail = "find_id not found: " .. find_id
            else
                local _, tt = safe_ui_call(comp, "GetTooltipText")
                tt = type(tt) == "string" and tt or ""
                local _, st_before = safe_ui_call(comp, "CurrentState")
                local _, vis = safe_ui_call(comp, "Visible")
                -- shown: the component and every ancestor are visible (Visible() alone stays
                -- true for the legend button while the Strategic Map is closed).
                local shown = (vis == true)
                local hidden_ancestor = nil
                local node = comp
                for _ = 1, 16 do
                    if not shown then break end
                    local ok_p, pptr = safe_ui_call(node, "Parent")
                    local parent = ok_p and wrap_ui_component(ui_ctor, pptr) or nil
                    if not parent then break end
                    local ok_v2, v2 = safe_ui_call(parent, "Visible")
                    if ok_v2 and v2 == false then
                        shown = false
                        local _, pid = safe_ui_call(parent, "Id")
                        hidden_ancestor = tostring(pid)
                    end
                    node = parent
                end
                local want_tt = type(action.expect_tooltip) == "string" and action.expect_tooltip or nil
                local want_prefix = type(action.expect_tooltip_prefix) == "string" and string.lower(action.expect_tooltip_prefix) or nil
                if want_tt and string.lower(tt) ~= string.lower(want_tt) then
                    detail = "find_id " .. find_id .. " tooltip mismatch (got '" .. string.sub(tt, 1, 40) .. "')"
                elseif want_prefix and string.sub(string.lower(tt), 1, #want_prefix) ~= want_prefix then
                    detail = "find_id " .. find_id .. " tooltip prefix mismatch (got '" .. string.sub(tt, 1, 40) .. "')"
                elseif action.list_only == true then
                    ok_call = true
                    detail = "found " .. find_id .. " state=" .. tostring(st_before)
                elseif tostring(st_before) == "selected" and action.force_click ~= true then
                    ok_call = true
                    detail = "already selected: " .. find_id
                else
                    local ok_sl, sim = pcall(function() return comp.SimulateLClick end)
                    if ok_sl and type(sim) == "function" then
                        local ok_c, err_c = pcall(sim, comp)
                        ok_call = ok_c
                        detail = ok_c and ("clicked strategic filter: " .. find_id) or ("click error: " .. tostring(err_c))
                    else
                        detail = "SimulateLClick unavailable on " .. find_id
                    end
                end
                res.return_value = { find_id = find_id, tooltip = string.gsub(string.sub(tt, 1, 60), "[^%w%s%p]", "?"), tooltip_ok = (want_tt == nil) or (string.lower(tt) == string.lower(want_tt)), state_before = tostring(st_before), visible = vis, shown = shown, hidden_ancestor = hidden_ancestor }
            end
        end
        local click_id = (type(action.click_id) == "string" and action.click_id ~= "") and action.click_id or nil
        -- tooltip_exact: click the node whose tooltip equals this text (case-insensitive).
        -- Strategic Map legend options seen in Dawnless Days: "Diplomatic status", "Attitude", "Control".
        local tooltip_exact = (type(action.tooltip_exact) == "string" and action.tooltip_exact ~= "") and string.lower(action.tooltip_exact) or nil
        local max_depth = tonumber(action.max_depth) or 18
        local max_matches = tonumber(action.max_matches) or 300
        local include_hidden = action.include_hidden == true
        if find_id then
            -- handled above
        elseif action.allow_walk ~= true then
            -- Live 2026-12-14: walks from a stale UI root (after map/filter changes) visited 1
            -- node and the bridge poll timer never fired again. Only allowed on explicit opt-in,
            -- e.g. once right after loading a save.
            detail = "UI tree walk refused: pass find_id, or allow_walk=true right after load"
        elseif not root then
            detail = "ui_root unavailable"
        else
            local matches = {}
            local clicked_id, click_err = nil, nil
            local visited = 0
            local function try_click(comp, cid)
                local ok_sl, sim = pcall(function() return comp.SimulateLClick end)
                if ok_sl and type(sim) == "function" then
                    local ok_c, err_c = pcall(sim, comp)
                    if ok_c then clicked_id = cid else click_err = tostring(err_c) end
                else
                    click_err = "SimulateLClick unavailable on " .. tostring(cid)
                end
            end
            local function walk_ui(comp, depth, path)
                if not comp or depth > max_depth then return end
                visited = visited + 1
                local ok_v, vis = safe_ui_call(comp, "Visible")
                if depth > 0 and not include_hidden and ok_v and vis == false then return end
                local ok_id, cid = safe_ui_call(comp, "Id")
                cid = ok_id and tostring(cid or "") or ""
                local ok_tt, ctt = safe_ui_call(comp, "GetTooltipText")
                ctt = (ok_tt and type(ctt) == "string") and ctt or ""
                local ok_tx, ctx = safe_ui_call(comp, "GetStateText")
                ctx = (ok_tx and type(ctx) == "string") and ctx or ""
                local here = (path == "" and cid) or (path .. "/" .. cid)
                local hit
                if tooltip_exact then
                    hit = (string.lower(ctt) == tooltip_exact)
                elseif click_id then
                    hit = (cid == click_id)
                else
                    hit = target_filter == ""
                        or string.find(string.lower(cid), target_filter, 1, true) ~= nil
                        or string.find(string.lower(ctt), target_filter, 1, true) ~= nil
                        or string.find(string.lower(ctx), target_filter, 1, true) ~= nil
                end
                if hit and #matches < max_matches then
                    -- UI text uses the game's codepage, not UTF-8: keep result.json ASCII.
                    local function ascii(v)
                        local out = {}
                        for bi = 1, #v do
                            local byte = string.byte(v, bi)
                            out[#out + 1] = (byte >= 32 and byte < 127) and string.char(byte) or "?"
                        end
                        return table.concat(out)
                    end
                    local ok_st, st = safe_ui_call(comp, "CurrentState")
                    matches[#matches + 1] = {
                        id = ascii(cid),
                        tooltip = ascii(string.sub(ctt, 1, 80)),
                        text = ascii(string.sub(ctx, 1, 60)),
                        state = ok_st and ascii(tostring(st)) or nil,
                        visible = ok_v and vis or nil,
                        depth = depth,
                        path = ascii(string.sub(here, -160)),
                    }
                end
                if hit and not clicked_id and action.list_only ~= true then
                    try_click(comp, cid)
                end
                local ok_cc, cnt = safe_ui_call(comp, "ChildCount")
                local ok_fd, find_fn = pcall(function() return comp.Find end)
                if ok_cc and type(cnt) == "number" and cnt > 0 and ok_fd and type(find_fn) == "function" then
                    for ci = 0, math.min(cnt, 200) - 1 do
                        local ok_ch, cptr = pcall(find_fn, comp, ci)
                        if ok_ch then
                            local child = wrap_ui_component(ui_ctor, cptr)
                            if child then walk_ui(child, depth + 1, here) end
                        end
                    end
                end
            end
            local ok_walk, walk_err = pcall(walk_ui, root, 0, "")
            if not ok_walk then
                detail = "ui walk error: " .. tostring(walk_err)
            elseif action.list_only == true then
                ok_call = true
                detail = "found " .. tostring(#matches) .. " matching UI nodes (visited " .. tostring(visited) .. ")"
            elseif clicked_id then
                ok_call = true
                detail = "clicked strategic filter: " .. tostring(clicked_id)
            else
                detail = "no UI node clicked for filter='" .. target_filter .. "' click_id=" .. tostring(click_id)
                    .. " (found=" .. tostring(#matches) .. ", visited=" .. tostring(visited)
                    .. (click_err and (", click_err=" .. click_err) or "") .. ")"
            end
            res.return_value = { filter = target_filter, tooltip_exact = tooltip_exact, click_id = click_id, clicked = clicked_id, visited = visited, matches = matches }
        end

    elseif action.type == "version" then
        local nat, ver_info = ensure_native()
        if nat then
            local st = ver_info or M.native_status
            ok_call = (type(st) == "table" and st.ok == true)
            res.return_value = st
            if ok_call then
                detail = "loaded from " .. tostring(M.native_path)
            else
                local n_status = (type(st) == "table" and type(st.info) == "table" and st.info.status) or M.native_error
                detail = "native check failed (" .. tostring(M.native_path) .. "): " .. tostring(n_status)
            end
        else
            detail = "native unavailable: " .. tostring(M.native_error)
        end
    end

    res.ok = ok_call
    res.message = detail
    if ok_call == true then
        if type(cqi) == "number" and (
            action.type == "move_to"
            or action.type == "attack"
            or action.type == "recruit_unit"
            or action.type == "initiate_siege_assault"
            or action.type == "leave_garrison"
            or action.type == "join_garrison"
            or action.type == "zero_action_points"
            or (action.type == "force_character_force_into_stance" and is_stationary_stance(action.stance_key))
        ) then
            local ok_tn, tnum_act = pcall(model.turn_number, model)
            mark_acted_this_turn(ok_tn and tnum_act or 0, cqi)
        elseif action.type == "raise_army"
            and type(action.recruit_units) == "table" and #action.recruit_units > 0
            and type(res.return_value) == "table" and type(res.return_value.character_cqi) == "number" then
            local ok_tn, tnum_act = pcall(model.turn_number, model)
            mark_acted_this_turn(ok_tn and tnum_act or 0, res.return_value.character_cqi)
        end
    end

    local fac_after = fkey and snapshot_faction(world, fkey, war_target) or nil
    local ch_after = cqi and snapshot_character(model, cqi) or nil
    local slot_after = action.region_key and snapshot_slot(world, action.region_key, action.slot_index, action.slot_name) or nil
    res.after = {
        faction = fac_after,
        character = ch_after,
        slot = slot_after,
    }
    return res
end

local function collect_faction_prep_data(cm, model, world, target_fk, prep)
    local p = {}

    if prep.query_treaty ~= false then
        local ok_qt, qt_res = pcall(run_single_action, cm, model, world, {
            type = "query_treaty", faction_key = target_fk, target_faction_key = "all",
        })
        if ok_qt and type(qt_res) == "table" and qt_res.ok and type(qt_res.return_value) == "table" then
            p.treaty = qt_res.return_value
        end
    end

    if prep.probe_force_management ~= false then
        local ok_fm, fm_res = pcall(run_single_action, cm, model, world, {
            type = "probe_force_management", faction_key = target_fk,
        })
        if ok_fm and type(fm_res) == "table" and fm_res.ok and type(fm_res.return_value) == "table" then
            p.force_management = fm_res.return_value
        end
    end

    local recruit_by_cqi = {}
    local siege_by_cqi = {}
    local constructing_slots = {}
    local unbuilt_locked_slots = {}
    local buildable_by_slot = {}
    local buildable_cost_by_slot = {}
    local buildable_meta = {}
    local has_recruit = false
    local has_siege_cqi = false
    local has_constructing = false
    local has_locked_slots = false
    local has_buildables = false
    local has_buildable_meta = false
    local twase_tbl = resolve_global("twase")
    local has_twase_bld = type(twase_tbl) == "table" and type(twase_tbl.building_level) == "function"
    M.bld_level_cache = M.bld_level_cache or {}
    local nat = ensure_native()
    local has_probe_slot = nat and type(nat.probe_slot) == "function"
    local has_probe_finance = nat and type(nat.probe_faction_finance) == "function"
    if prep.probe_forces ~= false and type(world.faction_by_key) == "function" then
        local ok_f, fac_obj = pcall(world.faction_by_key, world, target_fk)
        if ok_f and safe_interface_exists(fac_obj) then
            if prep.probe_finance ~= false and has_probe_finance then
                local ok_fn, fn_ok, fn_json = pcall(nat.probe_faction_finance, model, fac_obj)
                if ok_fn and fn_ok == true and type(fn_json) == "string" then
                    local ok_j, dec = pcall(json.decode, fn_json)
                    if ok_j and type(dec) == "table" then
                        p.finance = dec
                    end
                end
            end
            local own_regs = {}
            local ok_rl, rlist = pcall(fac_obj.region_list, fac_obj)
            if ok_rl and safe_interface_exists(rlist) then
                for i = 0, rlist:num_items() - 1 do
                    local r = rlist:item_at(i)
                    if safe_interface_exists(r) and type(r.name) == "function" then
                        local rname = r:name()
                        own_regs[rname] = true
                        if prep.probe_slots ~= false and has_probe_slot and type(r.slot_list) == "function" then
                            local ok_sl, slist = pcall(r.slot_list, r)
                            if ok_sl and safe_interface_exists(slist) then
                                for s = 0, slist:num_items() - 1 do
                                    local slot_obj = slist:item_at(s)
                                    if safe_interface_exists(slot_obj) then
                                        local ok_ps, n_ok, n_info = pcall(nat.probe_slot, model, slot_obj, nil, "buildables")
                                        if ok_ps and n_ok == true and type(n_info) == "table" then
                                            local skey = rname .. ":" .. tostring(s)
                                            if n_info.is_constructing == true then
                                                constructing_slots[skey] = true
                                                has_constructing = true
                                            elseif n_info.has_site == false then
                                                unbuilt_locked_slots[skey] = true
                                                has_locked_slots = true
                                            elseif n_info.probed_buildables == true and type(n_info.buildable_json) == "string" then
                                                local ok_bj, blist = pcall(json.decode, n_info.buildable_json)
                                                if ok_bj and type(blist) == "table" then
                                                    buildable_by_slot[skey] = blist
                                                    has_buildables = true
                                                    if type(n_info.buildable_cost_json) == "string" then
                                                        local ok_bc, costs = pcall(json.decode, n_info.buildable_cost_json)
                                                        if ok_bc and type(costs) == "table" and next(costs) ~= nil then
                                                            buildable_cost_by_slot[skey] = costs
                                                        end
                                                    end
                                                    if has_twase_bld then
                                                        for _, bk in ipairs(blist) do
                                                            if type(bk) == "string" and bk ~= "" and buildable_meta[bk] == nil then
                                                                local cached = M.bld_level_cache[bk]
                                                                if cached == nil then
                                                                    local ok_bl, brec = pcall(twase_tbl.building_level, bk)
                                                                    if ok_bl and type(brec) == "table" then
                                                                        cached = {
                                                                            create_cost = brec.create_cost,
                                                                            create_time = brec.create_time,
                                                                            upkeep_cost = brec.upkeep_cost,
                                                                            chain = brec.chain,
                                                                            level = brec.level,
                                                                        }
                                                                    else
                                                                        cached = false
                                                                    end
                                                                    M.bld_level_cache[bk] = cached
                                                                end
                                                                if type(cached) == "table" then
                                                                    buildable_meta[bk] = cached
                                                                    has_buildable_meta = true
                                                                end
                                                            end
                                                        end
                                                    end
                                                end
                                            end
                                        end
                                    end
                                end
                            end
                        end
                    end
                end
            end
            local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
            if ok_ml and safe_interface_exists(mlist) then
                for i = 0, mlist:num_items() - 1 do
                    local mf = mlist:item_at(i)
                    if safe_interface_exists(mf) then
                        local ok_hg, is_gar = pcall(mf.has_garrison_residence, mf)
                        local ok_upk, upk = pcall(mf.upkeep, mf)
                        local ok_gen, has_gen = pcall(mf.has_general, mf)
                        if ok_gen and has_gen then
                            local ok_g, ch = pcall(mf.general_character, mf)
                            if ok_g and safe_interface_exists(ch) then
                                local ok_tg, is_gen = pcall(ch.character_type, ch, "general")
                                local ok_ta, is_adm = pcall(ch.character_type, ch, "admiral")
                                local is_static_garrison = (ok_hg and is_gar == true)
                                    and (not (ok_tg and is_gen == true))
                                    and (not (ok_ta and is_adm == true))
                                    and (ok_upk and type(upk) == "number" and upk == 0)
                                local ok_c, ccqi = pcall(ch.cqi, ch)
                                if (not is_static_garrison) and ok_c and type(ccqi) == "number" then
                                    local ok_b, is_bes = pcall(ch.is_besieging, ch)
                                    if ok_b and is_bes == true then
                                        local ok_ps, ps_res = pcall(run_single_action, cm, model, world, {
                                            type = "probe_siege", faction_key = target_fk, character_cqi = ccqi,
                                        })
                                        if ok_ps and type(ps_res) == "table" and ps_res.ok and type(ps_res.return_value) == "table" and ps_res.return_value.has_siege then
                                            siege_by_cqi[tostring(ccqi)] = ps_res.return_value
                                            has_siege_cqi = true
                                        end
                                    end
                                    local unit_cnt = 0
                                    local ok_ul, ulist = pcall(mf.unit_list, mf)
                                    if ok_ul and safe_interface_exists(ulist) then unit_cnt = ulist:num_items() end
                                    local reg_name = nil
                                    if pcall(ch.has_region, ch) then
                                        local ok_r, r_obj = pcall(ch.region, ch)
                                        if ok_r and safe_interface_exists(r_obj) then reg_name = r_obj:name() end
                                    end
                                    if (not reg_name) and ok_hg and is_gar == true then
                                        local ok_gr, gr_obj = pcall(mf.garrison_residence, mf)
                                        if ok_gr and safe_interface_exists(gr_obj) then
                                            local ok_grr, gr_reg = pcall(gr_obj.region, gr_obj)
                                            if ok_grr and safe_interface_exists(gr_reg) then reg_name = gr_reg:name() end
                                        end
                                    end
                                    local ok_nv, is_nv = pcall(mf.is_navy, mf)
                                    local in_port = false
                                    if ok_nv and is_nv == true then
                                        local ok_ip, ip = pcall(ch.in_port, ch)
                                        in_port = (ok_ip and ip == true)
                                    end
                                    local ok_hr, is_horde = pcall(mf.is_horde, mf)
                                    local can_recruit_here = (reg_name and own_regs[reg_name]) or (ok_hr and is_horde == true) or (next(own_regs) == nil and reg_name ~= nil)
                                    if can_recruit_here and unit_cnt < 20 and ((not ok_nv or not is_nv) or in_port) then
                                        local ok_pr, pr_res = pcall(run_single_action, cm, model, world, {
                                            type = "probe_character_recruit", faction_key = target_fk, character_cqi = ccqi,
                                        })
                                        if ok_pr and type(pr_res) == "table" and pr_res.ok and type(pr_res.return_value) == "table" and type(pr_res.return_value.pool) == "table" then
                                            recruit_by_cqi[tostring(ccqi)] = pr_res.return_value.pool
                                            has_recruit = true
                                        end
                                    end
                                end
                            end
                        end
                    end
                end
            end
        end
    end
    if has_recruit then p.recruit_by_cqi = recruit_by_cqi end
    if has_siege_cqi then p.siege_by_cqi = siege_by_cqi end
    if has_constructing then p.constructing_slots = constructing_slots end
    if has_locked_slots then p.unbuilt_locked_slots = unbuilt_locked_slots end
    if has_buildables then p.buildable_by_slot = buildable_by_slot end
    if next(buildable_cost_by_slot) ~= nil then p.buildable_cost_by_slot = buildable_cost_by_slot end
    if has_buildable_meta then p.buildable_meta = buildable_meta end
    return p
end

-- Call fn(region_name, slot_index, slot, probe_info) for every slot of the faction that is being worked on.
local function each_slot_project(model, world, fkey, fn)
    local nat = ensure_native()
    if not nat or type(nat.probe_slot) ~= "function" then return end
    local rlist = world:faction_by_key(fkey):region_list()
    for i = 0, rlist:num_items() - 1 do
        local region = rlist:item_at(i)
        local slots = region:slot_list()
        for j = 0, slots:num_items() - 1 do
            local slot = slots:item_at(j)
            local ok_p, ok, info = pcall(nat.probe_slot, model, slot)
            if ok_p and ok == true and type(info) == "table" and info.project_kind then
                fn(region:name(), j, slot, info)
            end
        end
    end
end

local function project_id(info)
    return tostring(info.project_ptr) .. "|" .. info.project_kind .. "|" .. tostring(info.project_key)
end

function M.snapshot_turn_start_projects(model, world, fkey)
    local ids = {}
    each_slot_project(model, world, fkey, function(rname, idx, _, info)
        ids[rname .. ":" .. idx] = project_id(info)
    end)
    M.turn_start_projects[fkey] = { turn = model:turn_number(), ids = ids }
end

local function building_level(key)  -- Dawnless Days keys can end in a word: rom_gon_military_cavalry_3_major
    return tonumber(string.match(key, "_(%d+)$") or string.match(key, "_(%d+)_%a+$"))
end

-- Attila's own AI plays before the LLM and likes to dismantle buildings or swap them for others of the same or a
-- lower level, also ones the LLM just paid for. Cancel (with refund) such work it ordered this turn. Its upgrades,
-- new buildings and repairs stay, and so does work that was already running when the turn started.
local function cancel_cai_downgrades(model, world, fkey)
    local start = M.turn_start_projects[fkey]
    M.turn_start_projects[fkey] = nil
    local nat = ensure_native()
    if not start or start.turn ~= model:turn_number() or not nat or type(nat.cancel_construction) ~= "function" then
        return nil
    end
    local cancelled = {}
    each_slot_project(model, world, fkey, function(rname, idx, slot, info)
        if start.ids[rname .. ":" .. idx] == project_id(info) or not slot:has_building() then return end
        local current = slot:building():name()
        local target = tostring(info.project_key)
        local level, target_level = building_level(current), building_level(target)
        local is_loss = info.project_kind == "dismantle"
            or (info.project_kind == "construct" and level and target_level and target_level <= level
                and not string.match(current, "generic"))  -- 4-arg string.find corrupts Attila's Lua stack
        if is_loss then
            local ok_c, ok, msg = pcall(nat.cancel_construction, model, slot)
            cancelled[#cancelled + 1] = {
                region_key = rname, slot_index = idx, building_key = current, ordered = info.project_kind .. " " .. target,
                ok = ok_c and ok == true, message = tostring(ok_c and msg or ok),
            }
        end
    end)
    return #cancelled > 0 and cancelled or nil
end

local function restore_stolen_cai_muster(cm, model, world, fkey)
    local start_map = M.turn_start_armies and M.turn_start_armies[fkey]
    local audit = { start_snapshot_present = type(start_map) == "table", eligible_armies = 0,
        qualifying_flips = 0, restored_with_movement = 0 }
    if type(start_map) ~= "table" or type(world.faction_by_key) ~= "function" then
        return nil, audit
    end
    local ok_f, fac_obj = pcall(world.faction_by_key, world, fkey)
    if not ok_f or not safe_interface_exists(fac_obj) or type(fac_obj.military_force_list) ~= "function" then
        return nil, audit
    end
    local ok_ml, mlist = pcall(fac_obj.military_force_list, fac_obj)
    if not ok_ml or not safe_interface_exists(mlist) then
        return nil, audit
    end
    local tnum = model:turn_number()
    local restored = {}
    for i = 0, mlist:num_items() - 1 do
        local mf = mlist:item_at(i)
        if safe_interface_exists(mf) then
            local ok_gen, has_gen = pcall(mf.has_general, mf)
            if ok_gen and has_gen then
                local ok_g, ch = pcall(mf.general_character, mf)
                if ok_g and safe_interface_exists(ch) then
                    local ok_c, ccqi = pcall(ch.cqi, ch)
                    local rec = (ok_c and type(ccqi) == "number") and start_map[ccqi] or nil
                    if type(rec) == "table" and rec.turn == tnum then
                        start_map[ccqi] = nil
                        if not has_acted_this_turn(tnum, ccqi)
                            and not is_stationary_stance(rec.stance)
                            and type(rec.mp) == "number" and rec.mp >= 50 then
                            audit.eligible_armies = audit.eligible_armies + 1
                            local now_st = nil
                            if type(mf.active_stance) == "function" then
                                local ok_st, sv = pcall(mf.active_stance, mf)
                                if ok_st then now_st = sv end
                            end
                            local now_mp = movement_remaining_percent(ch)
                            if is_stationary_stance(now_st)
                                and type(now_mp) == "number" and now_mp < rec.mp then
                                audit.qualifying_flips = audit.qualifying_flips + 1
                                local lookup = "character_cqi:" .. tostring(ccqi)
                                if type(cm.force_character_force_into_stance) == "function" then
                                    pcall(cm.force_character_force_into_stance, cm, lookup, "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT")
                                end
                                if type(cm.replenish_action_points) == "function" then
                                    pcall(cm.replenish_action_points, cm, lookup)
                                end
                                local after_mp = movement_remaining_percent(ch)
                                local after_stance = nil
                                if type(mf.active_stance) == "function" then
                                    local ok_s2, s2 = pcall(mf.active_stance, mf)
                                    if ok_s2 then after_stance = s2 end
                                end
                                if after_stance == "MILITARY_FORCE_ACTIVE_STANCE_TYPE_DEFAULT"
                                    and type(after_mp) == "number" and after_mp >= rec.mp then
                                    audit.restored_with_movement = audit.restored_with_movement + 1
                                end
                                restored[#restored + 1] = {
                                    cqi = ccqi,
                                    start_stance = rec.stance,
                                    from_stance = now_st,
                                    after_stance = after_stance,
                                    start_mp = rec.mp,
                                    mp_before = now_mp,
                                    mp_after = after_mp,
                                }
                            end
                        end
                    end
                end
            end
        end
    end
    if next(start_map) == nil then
        M.turn_start_armies[fkey] = nil
    end
    if #restored > 0 then
        return restored, audit
    end
    return nil, audit
end

local function build_prepared_briefing(cm, model, world, fkey, prep, cmd_id)
    local out = { faction_key = fkey, early_diplomacy_held_guard = true }

    if prep.prevent_cai_muster ~= false then
        local ok_rm, restored, audit = pcall(restore_stolen_cai_muster, cm, model, world, fkey)
        if ok_rm then out.muster_guard_audit = audit end
        if ok_rm and type(restored) == "table" and #restored > 0 then
            out.restored_cai_muster = restored
        end
    end

    if prep.prevent_cai_downgrades == true then
        local ok_cd, cancelled = pcall(cancel_cai_downgrades, model, world, fkey)
        if ok_cd then
            out.cancelled_cai_downgrades = cancelled
        else
            log_msg("cancel_cai_downgrades failed: " .. tostring(cancelled))
        end
    end

    if prep.dump_state ~= false then
        local sr = resolve_global("state_reader")
        if type(sr) == "table" and (type(sr.dump_state) == "function" or type(sr.dump_state) == "userdata") then
            local req_id = (type(prep.request_id) == "string" and prep.request_id ~= "")
                and prep.request_id or ("prep-" .. tostring(cmd_id))
            local spec = req_id
            local parts, seen_f = { fkey }, { [fkey] = true }
            if type(prep.focus_factions) == "table" then
                for _, fk in ipairs(prep.focus_factions) do
                    if type(fk) == "string" and fk ~= "" and not seen_f[fk] then
                        seen_f[fk] = true
                        parts[#parts + 1] = fk
                    end
                end
            end
            spec = spec .. "|focus=" .. table.concat(parts, ",")
            local ok_ds = pcall(sr.dump_state, req_id, spec)
            if ok_ds then
                out.state_request_id = req_id
            end
        end
    end

    if prep.pop_incoming_offers ~= false then
        local ok_po, po_res = pcall(run_single_action, cm, model, world, { type = "pop_incoming_offers" })
        if ok_po and type(po_res) == "table" and po_res.ok and type(po_res.return_value) == "table" then
            out.incoming_offers = po_res.return_value
        end
    end

    local ok_self, self_data = pcall(collect_faction_prep_data, cm, model, world, fkey, prep)
    if ok_self and type(self_data) == "table" then
        out.treaty = self_data.treaty
        out.force_management = self_data.force_management
        out.finance = self_data.finance
        out.recruit_by_cqi = self_data.recruit_by_cqi
        out.siege_by_cqi = self_data.siege_by_cqi
        out.constructing_slots = self_data.constructing_slots
        out.unbuilt_locked_slots = self_data.unbuilt_locked_slots
        out.buildable_by_slot = self_data.buildable_by_slot
        out.buildable_cost_by_slot = self_data.buildable_cost_by_slot
        out.buildable_meta = self_data.buildable_meta
    end

    -- Collect puppet-state / overlord relationships across active factions so AI sees vassals before declaring war.
    if prep.probe_world_vassals ~= false and type(world.faction_list) == "function" then
        pcall(function()
            local nat_wv = ensure_native()
            if not nat_wv or type(nat_wv.query_treaty) ~= "function" then return end
            local ok_fl, flist = pcall(world.faction_list, world)
            if not ok_fl or not safe_interface_exists(flist) then return end
            local ok_fn_cnt, fcnt = pcall(flist.num_items, flist)
            if not ok_fn_cnt or type(fcnt) ~= "number" or fcnt <= 0 then return end
            local world_vassals = {}
            local has_wv = false
            for i = 0, fcnt - 1 do
                local ok_fi, fo = pcall(flist.item_at, flist, i)
                if ok_fi and safe_interface_exists(fo) then
                    local ok_rl, rlist = pcall(fo.region_list, fo)
                    local ok_ml, mlist = pcall(fo.military_force_list, fo)
                    local ok_rc, rc = false, 0
                    if ok_rl and safe_interface_exists(rlist) then
                        ok_rc, rc = pcall(rlist.num_items, rlist)
                    end
                    local ok_mc, mc = false, 0
                    if ok_ml and safe_interface_exists(mlist) then
                        ok_mc, mc = pcall(mlist.num_items, mlist)
                    end
                    if (ok_rc and type(rc) == "number" and rc > 0) or (ok_mc and type(mc) == "number" and mc > 0) then
                        local ok_qt, q_ok, q_msg = pcall(nat_wv.query_treaty, fo)
                        if ok_qt and q_ok == true and type(q_msg) == "string" then
                            local ok_jd, parsed_qt = pcall(json.decode, q_msg)
                            if ok_jd and type(parsed_qt) == "table" then
                                local v = type(parsed_qt.vassals) == "table" and #parsed_qt.vassals > 0 and parsed_qt.vassals or nil
                                local vo = type(parsed_qt.vassal_of) == "table" and #parsed_qt.vassal_of > 0 and parsed_qt.vassal_of or nil
                                if v or vo then
                                    local ok_fn, fk_i = pcall(fo.name, fo)
                                    if ok_fn and type(fk_i) == "string" and fk_i ~= "" then
                                        world_vassals[fk_i] = { vassals = v, vassal_of = vo }
                                        has_wv = true
                                    end
                                end
                            end
                        end
                    end
                end
            end
            if has_wv then
                out.world_vassals = world_vassals
            end
        end)
    end

    if type(prep.peer_factions) == "table" and #prep.peer_factions > 0 then
        local peers = {}
        local has_peers = false
        for _, pf in ipairs(prep.peer_factions) do
            if type(pf) == "string" and pf ~= "" and pf ~= fkey then
                local ok_peer, peer_data = pcall(collect_faction_prep_data, cm, model, world, pf, prep)
                if ok_peer and type(peer_data) == "table" then
                    peers[pf] = peer_data
                    has_peers = true
                end
            end
        end
        if has_peers then
            out.peers = peers
        end
    end

    local siege_by_region = {}
    local has_siege_reg = false
    if prep.probe_siege_regions ~= false and type(world.region_manager) == "function" then
        local ok_rm, rm = pcall(world.region_manager, world)
        if ok_rm and safe_interface_exists(rm) and type(rm.region_list) == "function" then
            local ok_rl, rlist = pcall(rm.region_list, rm)
            if ok_rl and safe_interface_exists(rlist) then
                for i = 0, rlist:num_items() - 1 do
                    local r = rlist:item_at(i)
                    if safe_interface_exists(r) and type(r.garrison_residence) == "function" then
                        local ok_gr, gar = pcall(r.garrison_residence, r)
                        if ok_gr and safe_interface_exists(gar) and type(gar.is_under_siege) == "function" then
                            local ok_us, us = pcall(gar.is_under_siege, gar)
                            if ok_us and us == true then
                                local rkey = r:name()
                                local ok_ps, ps_res = pcall(run_single_action, cm, model, world, {
                                    type = "probe_siege", region_key = rkey,
                                })
                                if ok_ps and type(ps_res) == "table" and ps_res.ok and type(ps_res.return_value) == "table" and ps_res.return_value.has_siege then
                                    siege_by_region[rkey] = ps_res.return_value
                                    has_siege_reg = true
                                end
                            end
                        end
                    end
                end
            end
        end
    end
    if has_siege_reg then out.siege_by_region = siege_by_region end
    return out
end

local function execute_command(cmd, trigger_event, trigger_meta, suppress_write)
    local cm = get_campaign_manager()
    if not cm then
        local payload = {
            command_id = cmd.command_id,
            status = "error",
            turn_phase = cmd.turn_phase or "immediate",
            trigger_event = trigger_event,
            error = "campaign_manager not initialized",
        }
        if not suppress_write then write_result(payload) end
        return payload
    end

    local ok_m, model = pcall(function() return cm:model() end)
    if not ok_m or not model then
        local payload = {
            command_id = cmd.command_id,
            status = "error",
            turn_phase = cmd.turn_phase or "immediate",
            trigger_event = trigger_event,
            error = "cm:model() unavailable: " .. tostring(model),
        }
        if not suppress_write then write_result(payload) end
        return payload
    end
    local world = model:world()
    local lite_snap = (cmd.lite_snap == true)

    local function capture_global_snap(skip_ui)
        local btn_snap, visible_panels, blocking_ui, pan_err = nil, nil, nil, nil
        if not skip_ui then
            local ok_ui
            ok_ui, btn_snap = pcall(snapshot_ui, cm)
            if not ok_ui or type(btn_snap) ~= "table" then
                btn_snap = { found = false, error = tostring(btn_snap) }
            end
            local ok_pan
            ok_pan, visible_panels, blocking_ui = pcall(inspect_ui_panels, cm)
            if not ok_pan then
                pan_err = tostring(visible_panels)
                visible_panels = {}
                blocking_ui = {}
            end
        end
        local ok_pb, pb_snap = pcall(snapshot_pending_battle, model)
        if not ok_pb then
            pb_snap = { error = tostring(pb_snap) }
        end
        local pending_ids = {}
        for _, pcmd in ipairs(M.pending) do
            if type(pcmd) == "table" and type(pcmd.command_id) == "string" then
                table.insert(pending_ids, pcmd.command_id)
            end
        end
        local s = {
            turn_number = model:turn_number(),
            is_player_turn = model:is_player_turn(),
            active_phase = M.active_phase,
            active_faction = M.active_faction,
            pending_battle = pb_snap,
            lua_session_id = M.session_id,
            pending_command_ids = pending_ids,
        }
        if not skip_ui then
            s.button_end_turn = btn_snap
            s.visible_root_panels = visible_panels
            s.blocking_ui = blocking_ui
        end
        if pan_err ~= nil then
            s.ui_panel_error = pan_err
        end
        if type(cmd.faction_key) == "string" and cmd.faction_key ~= "" then
            s.faction = snapshot_faction(world, cmd.faction_key, cmd.target_faction_key)
        end
        if type(cmd.character_cqi) == "number" then
            s.character = snapshot_character(model, cmd.character_cqi)
        end
        if type(cmd.region_key) == "string" and cmd.region_key ~= "" then
            s.slot = snapshot_slot(world, cmd.region_key, cmd.slot_index, cmd.slot_name)
        end
        return s
    end

    local before_global = (not cmd.skip_before) and capture_global_snap(lite_snap) or nil
    local action_results = {}
    local all_ok = true
    local any_ok = false

    for idx, action in ipairs(cmd.actions) do
        local a_res = run_single_action(cm, model, world, action)
        a_res.index = idx
        table.insert(action_results, a_res)
        if a_res.ok then any_ok = true else all_ok = false end
    end

    local prepared = nil
    if all_ok and type(cmd.prepare_briefing) == "table" then
        local prep_fkey = cmd.faction_key or (cmd.prepare_briefing.faction_key)
        if type(prep_fkey) == "string" and prep_fkey ~= "" then
            local ok_p, p_data = pcall(build_prepared_briefing, cm, model, world, prep_fkey, cmd.prepare_briefing, cmd.command_id)
            if ok_p and type(p_data) == "table" then
                prepared = p_data
            end
        end
    end

    local after_global = capture_global_snap(lite_snap)
    local status = all_ok and "executed" or (any_ok and "partial_error" or "error")

    local payload = {
        command_id = cmd.command_id,
        status = status,
        turn_phase = cmd.turn_phase or "immediate",
        trigger_event = trigger_event,
        trigger_meta = trigger_meta,
        native = {
            loaded = M.native ~= nil,
            path = M.native_path,
            status = M.native_status,
            error = M.native_error,
        },
        before = before_global,
        after = after_global,
        actions = action_results,
        prepared = prepared,
    }
    if not suppress_write then
        write_result(payload)
    end
    return payload
end

local function validate_command(raw_tbl)
    if type(raw_tbl) ~= "table" then
        return nil, "command root must be a JSON object"
    end
    if type(raw_tbl.command_id) ~= "string" or raw_tbl.command_id == "" then
        return nil, "command_id must be a non-empty string"
    end
    local phase = raw_tbl.turn_phase or "immediate"
    if not VALID_TURN_PHASES[phase] then
        return nil, "unsupported turn_phase: " .. tostring(phase)
    end
    local actions = raw_tbl.actions
    if actions == nil and type(raw_tbl.action) == "table" then
        actions = { raw_tbl.action }
    end
    if type(actions) ~= "table" or #actions == 0 then
        return nil, "actions must be a non-empty JSON array"
    end
    for i, act in ipairs(actions) do
        if type(act) ~= "table" or type(act.type) ~= "string" then
            return nil, "action #" .. tostring(i) .. " must be an object with string type"
        end
        if not SUPPORTED_ACTIONS[act.type] then
            return nil, "unsupported action type: " .. tostring(act.type)
        end
        if act.type == "save_experiment_checkpoint" and (phase ~= "immediate" or #actions ~= 1) then
            return nil, "experiment checkpoint must be a standalone immediate action"
        end
    end
    local first = actions[1]
    return {
        command_id = raw_tbl.command_id,
        turn_phase = phase,
        faction_key = raw_tbl.faction_key or first.faction_key,
        target_faction_key = raw_tbl.target_faction_key or first.target_faction_key,
        character_cqi = raw_tbl.character_cqi or first.character_cqi,
        region_key = raw_tbl.region_key or first.region_key,
        slot_index = raw_tbl.slot_index or first.slot_index,
        slot_name = raw_tbl.slot_name or first.slot_name,
        min_turn = raw_tbl.min_turn,
        lite_snap = (raw_tbl.lite_snap == true),
        skip_before = (raw_tbl.skip_before == true),
        prepare_briefing = (type(raw_tbl.prepare_briefing) == "table") and raw_tbl.prepare_briefing or nil,
        actions = actions,
    }, nil
end

local function is_completed_on_disk(cmd_id)
    local sid = sanitize_id_for_filename(cmd_id)
    local candidates = {}
    if sid then
        table.insert(candidates, join_path(M.base_dir, "results/" .. sid .. ".json"))
    end
    table.insert(candidates, join_path(M.base_dir, "result.json"))
    for _, rpath in ipairs(candidates) do
        local raw = read_file(rpath)
        pcall(tick_debug, "completed_read:" .. tostring(raw and #raw or "nil"))
        if raw and not raw:match("^%s*$") then
            local ok_d, prev = pcall(json.decode, raw)
            if ok_d and type(prev) == "table" and prev.command_id == cmd_id and type(prev.status) == "string" then
                return true
            end
        end
    end
    return false
end

function M.poll()
    M.last_poll_clock = os.clock()
    local cmd_path = join_path(M.base_dir, "command.json")
    local raw = read_file(cmd_path)
    if raw and raw:sub(1, 3) == "\239\187\191" then
        raw = raw:sub(4)
    end
    if not raw or raw:match("^%s*$") then
        M.last_raw_command = nil
        M.last_raw_reason = nil
        return false, "no_command"
    end
    if raw == M.last_raw_command then
        return false, M.last_raw_reason or "already_seen"
    end
    pcall(tick_debug, "read_new:" .. tostring(#raw))

    local ok_dec, parsed = pcall(json.decode, raw)
    if not ok_dec then
        local fp = "decode_error:" .. tostring(#raw) .. ":" .. tostring(parsed)
        if not M.seen_ids[fp] then
            M.seen_ids[fp] = true
            write_result({
                command_id = "",
                status = "rejected",
                error = "invalid JSON in command.json: " .. tostring(parsed),
            })
        end
        M.last_raw_command = raw
        M.last_raw_reason = "invalid_json"
        return false, "invalid_json"
    end

    if type(parsed) == "table" and type(parsed.command_id) == "string" then
        if M.seen_ids[parsed.command_id] then
            M.last_raw_command = raw
            M.last_raw_reason = "already_seen"
            return false, "already_seen"
        end
        pcall(tick_debug, "decoded")
        if is_completed_on_disk(parsed.command_id) then
            M.seen_ids[parsed.command_id] = true
            M.last_raw_command = raw
            M.last_raw_reason = "already_completed"
            return false, "already_completed"
        end
        pcall(tick_debug, "pickup:" .. parsed.command_id)
    end

    if type(parsed) == "table" and type(parsed.commands) == "table" then
        if type(parsed.command_id) ~= "string" or parsed.command_id == "" or #parsed.commands == 0 then
            local cid = (type(parsed.command_id) == "string") and parsed.command_id or ("invalid_bundle:" .. tostring(#raw))
            if not M.seen_ids[cid] then
                M.seen_ids[cid] = true
                write_result({
                    command_id = (type(parsed.command_id) == "string") and parsed.command_id or "",
                    status = "rejected",
                    error = "commands bundle must have non-empty command_id and commands array",
                })
            end
            M.last_raw_command = raw
            M.last_raw_reason = "invalid_bundle"
            return false, "invalid_bundle"
        end
        local validated = {}
        for idx, sub_raw in ipairs(parsed.commands) do
            if type(sub_raw) == "table" and sub_raw.lite_snap == nil and parsed.lite_snap == true then
                sub_raw.lite_snap = true
            end
            local sub_cmd, sub_err = validate_command(sub_raw)
            if not sub_cmd then
                M.seen_ids[parsed.command_id] = true
                write_result({
                    command_id = parsed.command_id,
                    status = "rejected",
                    error = "commands[" .. tostring(idx) .. "] invalid: " .. tostring(sub_err),
                })
                M.last_raw_command = raw
                M.last_raw_reason = "already_seen"
                return false, sub_err
            end
            validated[idx] = sub_cmd
        end
        M.seen_ids[parsed.command_id] = true
        local bundle_results = {}
        local any_err = false
        local any_ok = false
        for idx, sub_cmd in ipairs(validated) do
            if not M.seen_ids[sub_cmd.command_id] then
                M.seen_ids[sub_cmd.command_id] = true
                if sub_cmd.turn_phase == "immediate" then
                    local ok_exec, payload = pcall(execute_command, sub_cmd, "TimeTrigger", { poll = true }, true)
                    if not ok_exec then
                        any_err = true
                        bundle_results[idx] = {
                            command_id = sub_cmd.command_id,
                            status = "error",
                            turn_phase = sub_cmd.turn_phase,
                            error = "unhandled execution error: " .. tostring(payload),
                        }
                    else
                        if payload.status == "executed" then any_ok = true else any_err = true end
                        bundle_results[idx] = payload
                    end
                else
                    table.insert(M.pending, sub_cmd)
                    any_ok = true
                    bundle_results[idx] = {
                        command_id = sub_cmd.command_id,
                        status = "queued",
                        turn_phase = sub_cmd.turn_phase,
                    }
                end
            else
                any_ok = true
                bundle_results[idx] = {
                    command_id = sub_cmd.command_id,
                    status = "already_completed",
                    turn_phase = sub_cmd.turn_phase,
                }
            end
        end
        local b_status = any_err and (any_ok and "partial_error" or "error") or "executed"
        write_result({
            command_id = parsed.command_id,
            status = b_status,
            turn_phase = "bundle",
            trigger_event = "TimeTrigger",
            results = bundle_results,
        })
        M.last_raw_command = raw
        M.last_raw_reason = "already_seen"
        return not any_err, b_status
    end

    local cmd, val_err = validate_command(parsed)
    if not cmd then
        local cid = (type(parsed) == "table" and type(parsed.command_id) == "string") and parsed.command_id or ("invalid:" .. tostring(#raw))
        if not M.seen_ids[cid] then
            M.seen_ids[cid] = true
            write_result({
                command_id = (type(parsed) == "table" and parsed.command_id) or "",
                status = "rejected",
                error = val_err,
            })
        end
        M.last_raw_command = raw
        M.last_raw_reason = "already_seen"
        return false, val_err
    end

    M.seen_ids[cmd.command_id] = true
    M.last_raw_command = raw
    M.last_raw_reason = "already_seen"

    if cmd.turn_phase == "immediate" then
        local ok_exec, exec_err = pcall(execute_command, cmd, "TimeTrigger", { poll = true })
        if not ok_exec then
            log_msg("execute_command error for " .. tostring(cmd.command_id) .. ": " .. tostring(exec_err))
            write_result({
                command_id = cmd.command_id,
                status = "error",
                turn_phase = cmd.turn_phase,
                trigger_event = "TimeTrigger",
                error = "unhandled execution error: " .. tostring(exec_err),
            })
            return false, tostring(exec_err)
        end
        return true, "executed"
    end

    table.insert(M.pending, cmd)
    local cm = get_campaign_manager()
    local cur_turn = nil
    if cm ~= nil then
        local ok_m, model = pcall(function() return cm:model() end)
        if ok_m and model then cur_turn = model:turn_number() end
    end
    write_result({
        command_id = cmd.command_id,
        status = "queued",
        turn_phase = cmd.turn_phase,
        waiting_for = {
            turn_phase = cmd.turn_phase,
            faction_key = cmd.faction_key,
            character_cqi = cmd.character_cqi,
            min_turn = cmd.min_turn,
        },
        current_turn = cur_turn,
        active_phase = M.active_phase,
        active_faction = M.active_faction,
    })
    return true, "queued"
end

local function matches_pending(cmd, event_name, faction_key, char_cqi, turn_num)
    if cmd.turn_phase ~= event_name then return false end
    if type(cmd.min_turn) == "number" and type(turn_num) == "number" and turn_num < cmd.min_turn then
        return false
    end
    if type(cmd.faction_key) == "string" and cmd.faction_key ~= "" and cmd.faction_key ~= faction_key then
        return false
    end
    if (event_name == "CharacterTurnStart" or event_name == "CharacterTurnEnd") and type(cmd.character_cqi) == "number" and cmd.character_cqi ~= char_cqi then
        return false
    end
    return true
end

-- Character events come hundreds at a time within a few milliseconds. They still have to read
-- command.json, because the timer can pause for seconds while the AI plays, but not each of them.
local CHARACTER_POLL_GAP_SECONDS = 0.01
local CHARACTER_EVENTS = { CharacterTurnStart = true, CharacterTurnEnd = true }

local function polled_just_now()
    local since = os.clock() - (M.last_poll_clock or -1)
    return since >= 0 and since < CHARACTER_POLL_GAP_SECONDS
end

local function dispatch_turn_event(event_name, faction_key, char_cqi)
    M.active_phase = event_name
    M.active_faction = faction_key
    if char_cqi ~= nil then M.active_char_cqi = char_cqi end

    -- Check for a fresh command.json before matching pending turn triggers.
    if not (CHARACTER_EVENTS[event_name] and polled_just_now()) then
        pcall(tick_debug, event_name)
        pcall(M.poll)
    end

    if #M.pending == 0 then return 0 end

    local cm = get_campaign_manager()
    local turn_num = nil
    if cm ~= nil then
        local ok_m, model = pcall(function() return cm:model() end)
        if ok_m and model then turn_num = model:turn_number() end
    end

    local matched = {}
    local remaining = {}
    for _, cmd in ipairs(M.pending) do
        if matches_pending(cmd, event_name, faction_key, char_cqi, turn_num) then
            table.insert(matched, cmd)
        else
            table.insert(remaining, cmd)
        end
    end
    M.pending = remaining

    for _, cmd in ipairs(matched) do
        local ok_exec, exec_err = pcall(execute_command, cmd, event_name, {
            faction_key = faction_key,
            character_cqi = char_cqi,
            turn_number = turn_num,
        })
        if not ok_exec then
            write_result({
                command_id = cmd.command_id,
                status = "error",
                turn_phase = cmd.turn_phase,
                trigger_event = event_name,
                error = "unhandled execution error: " .. tostring(exec_err),
            })
        end
    end
    return #matched
end

local function arm_poll_timer()
    local cm = get_campaign_manager()
    if cm ~= nil then
        local ok = pcall(function() cm:add_time_trigger(POLL_TRIGGER_ID, POLL_INTERVAL_SECONDS) end)
        if ok then M.timer_armed = true end
        return ok
    end
    return false
end

function M.on_time_trigger(context)
    local str = context and context.string
    if str ~= nil and str ~= POLL_TRIGGER_ID then return end
    pcall(tick_debug, "timer")
    local ok_p, p_res, p_err = pcall(M.poll)
    if not ok_p then
        log_msg("poll error in TimeTrigger: " .. tostring(p_res))
    end
    arm_poll_timer()
end

local function extract_context_faction_key(context)
    if context and type(context.faction) == "function" then
        local ok, f = pcall(context.faction, context)
        if ok and safe_interface_exists(f) and type(f.name) == "function" then
            local ok_n, n = pcall(f.name, f)
            if ok_n then return n end
        end
    end
    return nil
end

function M.on_faction_turn_start(context)
    return dispatch_turn_event("FactionTurnStart", extract_context_faction_key(context), nil)
end

function M.on_character_turn_start(context)
    local faction_key, char_cqi = nil, nil
    if context and type(context.character) == "function" then
        local ok, ch = pcall(context.character, context)
        if ok and safe_interface_exists(ch) then
            if type(ch.cqi) == "function" then
                local ok_c, c = pcall(ch.cqi, ch)
                if ok_c then char_cqi = c end
            elseif type(ch.command_queue_index) == "function" then
                local ok_c, c = pcall(ch.command_queue_index, ch)
                if ok_c then char_cqi = c end
            end
            if type(ch.faction) == "function" then
                local ok_f, f = pcall(ch.faction, ch)
                if ok_f and safe_interface_exists(f) and type(f.name) == "function" then
                    local ok_n, n = pcall(f.name, f)
                    if ok_n then faction_key = n end
                end
            end
        end
    end
    return dispatch_turn_event("CharacterTurnStart", faction_key, char_cqi)
end

function M.on_faction_turn_end(context)
    return dispatch_turn_event("FactionTurnEnd", extract_context_faction_key(context), nil)
end

function M.on_faction_about_to_end_turn(context)
    return dispatch_turn_event("FactionAboutToEndTurn", extract_context_faction_key(context), nil)
end

function M.on_faction_begin_turn_phase_normal(context)
    return dispatch_turn_event("FactionBeginTurnPhaseNormal", extract_context_faction_key(context), nil)
end

function M.on_character_turn_end(context)
    local faction_key, char_cqi = nil, nil
    if context and type(context.character) == "function" then
        local ok, ch = pcall(context.character, context)
        if ok and safe_interface_exists(ch) then
            if type(ch.cqi) == "function" then
                local ok_c, c = pcall(ch.cqi, ch)
                if ok_c then char_cqi = c end
            elseif type(ch.command_queue_index) == "function" then
                local ok_c, c = pcall(ch.command_queue_index, ch)
                if ok_c then char_cqi = c end
            end
            if type(ch.faction) == "function" then
                local ok_f, f = pcall(ch.faction, ch)
                if ok_f and safe_interface_exists(f) and type(f.name) == "function" then
                    local ok_n, n = pcall(f.name, f)
                    if ok_n then faction_key = n end
                end
            end
        end
    end
    return dispatch_turn_event("CharacterTurnEnd", faction_key, char_cqi)
end

function M.on_first_tick()
    ensure_native()
    pcall(write_file_atomic, join_path(M.base_dir, "session_id.txt"), tostring(M.session_id) .. "\n")
    if not M.timer_armed then arm_poll_timer() end
    log_msg("first_tick timer_armed=" .. tostring(M.timer_armed) .. " native_loaded=" .. tostring(M.native ~= nil))
    local ok_p, p_res = pcall(M.poll)
    if not ok_p then
        log_msg("poll error in first_tick: " .. tostring(p_res))
    end
end

function M.status()
    return {
        version = M.version,
        base_dir = M.base_dir,
        timer_armed = M.timer_armed,
        pending_count = #M.pending,
        active_phase = M.active_phase,
        active_faction = M.active_faction,
        native_loaded = M.native ~= nil,
        native_path = M.native_path,
        native_status = M.native_status,
        native_error = M.native_error,
    }
end

function M.install_hooks()
    local ev_tbl = resolve_global("events")
    if type(ev_tbl) == "table" then
        local function attach(ev_name, fn)
            if type(ev_tbl[ev_name]) ~= "table" then ev_tbl[ev_name] = {} end
            table.insert(ev_tbl[ev_name], fn)
        end
        attach("TimeTrigger", M.on_time_trigger)
        attach("FactionTurnStart", M.on_faction_turn_start)
        attach("FactionBeginTurnPhaseNormal", M.on_faction_begin_turn_phase_normal)
        attach("CharacterTurnStart", M.on_character_turn_start)
        attach("CharacterTurnEnd", M.on_character_turn_end)
        attach("FactionAboutToEndTurn", M.on_faction_about_to_end_turn)
        attach("FactionTurnEnd", M.on_faction_turn_end)
        attach("FirstTickAfterWorldCreated", M.on_first_tick)
        attach("UICreated", M.on_first_tick)
    end
    local cm = get_campaign_manager()
    if cm ~= nil and type(cm.register_first_tick_callback) == "function" then
        pcall(cm.register_first_tick_callback, cm, M.on_first_tick)
    end
end

M.json = json
M.install_hooks()
_G.state_writer = M
log_msg("loaded v" .. M.version .. " dir=" .. M.base_dir)
return M
