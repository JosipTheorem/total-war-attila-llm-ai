-- battle_bridge/campaign_hook.lua
-- Campaign-side hook (installed as data/campaigns/<campaign>/mods/llm_battle/scripting.lua; TWASE
-- auto-loads it like state_writer). Independent of state_reader/state_writer.
--
-- 1. Registers a map-wide custom battlefield whose *script override* is the battle bridge, so every
--    campaign battle that is fought (not autoresolved) loads script/llm_battle/llm_battle.lua.
--    Same call ConsulScriptum uses for its in-battle console (Attila signature, 11 arguments).
-- 2. When the pre-battle popup opens and <runtime>/campaign_fight.txt exists, clicks the first visible
--    button path named in it (default button_set_attack/button_attack) so the battle is fought instead of
--    autoresolved. The click is retried on the next TimeTrigger events while the popup is open.
-- __LLM_BATTLE_DIR__ is replaced with the absolute battle_bridge/runtime folder on install.

local RUNTIME_DIR = "__LLM_BATTLE_DIR__"
local BATTLEFIELD_ID = "llm_battle"
local SCRIPT_OVERRIDE = "script/llm_battle/llm_battle.lua"

local io_open = io and io.open or nil
local ui_root_ptr = nil
local pending_click = nil   -- button paths to try while popup_pre_battle is open
local click_attempts = 0

local function log(msg)
    pcall(print, "[llm_battle_hook] " .. tostring(msg))
end

local function append_result(text)
    if not io_open then return end
    local f = io_open(RUNTIME_DIR .. "/campaign_hook.txt", "ab")
    if f then f:write(text .. "\n"); f:close() end
end

local function read_flag()
    if not io_open then return nil end
    local f = io_open(RUNTIME_DIR .. "/campaign_fight.txt", "rb")
    if not f then return nil end
    local s = f:read("*a") or ""
    f:close()
    -- Button paths (component ids), one per line or "|"-separated; the first one found AND visible is
    -- clicked. The popup has two button_attack (button_set_siege/... and button_set_attack/...): a field
    -- battle shows the attack set, a siege assault the siege set.
    local paths = {}
    for p in string.gmatch(s, "[%w_/]+") do paths[#paths + 1] = p end
    if #paths == 0 then paths[1] = "button_set_attack/button_attack" end
    return paths
end

local function register_battlefield()
    local gi = scripting and scripting.game_interface
    if not gi then
        log("no game_interface yet")
        return false
    end
    pcall(function() gi:remove_custom_battlefield(BATTLEFIELD_ID) end)
    local ok, err = pcall(function()
        gi:add_custom_battlefield(BATTLEFIELD_ID, 0, 0, 1000000, false, "", SCRIPT_OVERRIDE, "", 0, false, false)
    end)
    log("add_custom_battlefield ok=" .. tostring(ok) .. " " .. tostring(err or ""))
    append_result('{"id":"_hook_registered","ok":' .. tostring(ok) .. '}')
    return ok
end

local function ui_comp(ptr)
    if ptr == nil or UIComponent == nil then return nil end
    local ok, c = pcall(UIComponent, ptr)
    return ok and c or nil
end

local function ui_find(comp, id, depth)
    if comp == nil or depth < 0 then return nil end
    local ok_id, cid = pcall(function() return comp:Id() end)
    if ok_id and cid == id then return comp end
    local ok_n, n = pcall(function() return comp:ChildCount() end)
    for i = 0, (ok_n and n or 0) - 1 do
        local ok_c, child = pcall(function() return comp:Find(i) end)
        local found = ok_c and ui_find(ui_comp(child), id, depth - 1) or nil
        if found then return found end
    end
    return nil
end

local function ui_ids(comp, depth, out, prefix)
    if comp == nil or depth < 0 or #out > 120 then return out end
    local ok_id, cid = pcall(function() return comp:Id() end)
    local ok_v, vis = pcall(function() return comp:Visible() end)
    local path = prefix .. "/" .. tostring(ok_id and cid)
    if ok_v and vis then out[#out + 1] = path end
    local ok_n, n = pcall(function() return comp:ChildCount() end)
    for i = 0, (ok_n and n or 0) - 1 do
        local ok_c, child = pcall(function() return comp:Find(i) end)
        if ok_c then ui_ids(ui_comp(child), depth - 1, out, path) end
    end
    return out
end

-- Clicking right when the popup opens does nothing (it is still animating in; live: click returned
-- true but no battle started). So wait 2 TimeTriggers (~2 s), then click once per trigger while the
-- popup is still visible, up to 20 times. Once the battle loads, the campaign scripts stop anyway.
local function try_click()
    if not pending_click then return end
    click_attempts = click_attempts + 1
    if click_attempts < 3 then return end
    local popup = ui_find(ui_comp(ui_root_ptr), "popup_pre_battle", 6)
    local ok_v, visible = pcall(function() return popup and popup:Visible() end)
    if not (ok_v and visible) then
        append_result('{"id":"_hook_click_done","attempts":' .. click_attempts .. '}')
        pending_click = nil
        return
    end
    local btn, path = nil, nil
    for _, p in ipairs(pending_click) do
        local b, shown = popup, true                -- every component on the path must be visible
        for seg in string.gmatch(p, "[^/]+") do
            b = b and ui_find(b, seg, 10)
            local ok_bv, bvis = pcall(function() return b and b:Visible() end)
            shown = shown and ok_bv and bvis == true
        end
        if b and shown then btn, path = b, p; break end
    end
    if btn then
        local ok, res = pcall(function() return btn:SimulateLClick() end)
        log("clicked " .. path .. " attempt=" .. click_attempts .. " ok=" .. tostring(ok) .. " res=" .. tostring(res))
        append_result('{"id":"_hook_click","button":"' .. path .. '","attempt":' .. click_attempts ..
                      ',"ok":' .. tostring(ok) .. '}')
    end
    if click_attempts > 22 then
        append_result('{"id":"_hook_click_done","error":"popup still open"}')
        pending_click = nil
    end
end

local function on_panel_opened(context)
    local name = context and context.string
    if name ~= "popup_pre_battle" then return end
    local tree = ui_ids(ui_find(ui_comp(ui_root_ptr), "popup_pre_battle", 6), 8, {}, "")
    local esc = string.gsub(table.concat(tree, " | "), '"', "'")
    append_result('{"id":"_pre_battle_ui","tree":"' .. esc .. '"}')
    pending_click = read_flag()
    click_attempts = 0
end

local ev = events
if type(ev) == "table" then
    local function attach(name, fn)
        if type(ev[name]) ~= "table" then ev[name] = {} end
        table.insert(ev[name], function(ctx)
            local ok, err = pcall(fn, ctx)
            if not ok then log(name .. " error " .. tostring(err)) end
        end)
    end
    attach("UICreated", function(ctx) ui_root_ptr = ctx and ctx.component; register_battlefield() end)
    attach("FirstTickAfterWorldCreated", function() register_battlefield() end)
    attach("PanelOpenedCampaign", on_panel_opened)
    attach("TimeTrigger", function() try_click() end)
end
log("loaded dir=" .. RUNTIME_DIR)
