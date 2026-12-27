"""Turn planner: builds the prompt from personality + memory + briefing and calls the faction's AI provider."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from ai_agent.agy_agent import client as agy_client
from ai_agent.agy_agent.client import AgySession, send_message as send_agy_message
from ai_agent.codex_agent import client as codex_client
from ai_agent.codex_agent.client import CodexSession, send_message as send_codex_message
from ai_agent.claude_agent import client as claude_client
from ai_agent.claude_agent.client import ClaudeSession, send_message as send_claude_message
from ai_agent.ollama_agent import client as ollama_client
from ai_agent.ollama_agent.client import OllamaSession, send_message as send_ollama_message
from ai_agent.player2_agent import client as player2_client
from ai_agent.player2_agent.client import Player2Session, send_message as send_player2_message
from ai_agent.proc_utils import take_call_info

from . import config, prompt_format
from .briefing import attitude_tier, format_attitude_tag
from .memory import memory_for_prompt, update_strategic_plan_changes
from .topology import build_campaign_topology

_COMPACT_JSON = {"separators": (",", ":"), "ensure_ascii": False}
_ORIG_SEND_AGY = send_agy_message
_ORIG_SEND_CODEX = send_codex_message
_ORIG_SEND_CLAUDE = send_claude_message
_ORIG_SEND_OLLAMA = send_ollama_message
_ORIG_SEND_PLAYER2 = send_player2_message
_SUPPORTED_AGENTS = ("agy", "codex", "claude", "ollama", "player2")

BASE_SYSTEM_ROLE = (
    "You are a strategy AI for a faction in the game Total War: ATTILA. "
    "Follow the user's instructions exactly. When asked for JSON, reply with only that JSON."
)


def stable_cli_workdir(
    agent: str,
    *,
    faction_key: str | None = None,
    system_prompt: str | None = None,
) -> Path:
    """Return a deterministic empty workdir per `(agent, faction_key, system_prompt)`.

    Reusing the same path across turns enables cross-turn prefix caching on Codex while
    isolating different factions and prompt shapes so concurrent sessions never collide.
    """
    safe_agent = re.sub(r"[^A-Za-z0-9_-]", "_", str(agent or "cli"))[:24] or "cli"
    safe_faction = re.sub(r"[^A-Za-z0-9_-]", "_", str(faction_key or "default"))[:48] or "default"
    digest = hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / "tw_attila_cli_workdirs" / safe_agent / f"{safe_faction}_{digest}"

_ROLE_SHORT = {
    "cavalry": "cav",
    "inf_melee": "inf",
    "inf_ranged": "rng",
    "artillery": "art",
    "siege": "sge",
    "other": "oth",
}


def _format_assault_odds(ao: dict[str, Any]) -> str:
    odds_str = f"cqi{ao.get('best_cqi')}:{ao.get('solo_ratio')}x"
    if ao.get("grouped_ratio") is not None:
        scqis = ",".join(str(c) for c in (ao.get("support_cqis") or []))
        odds_str += f"/grp={ao['grouped_ratio']}x[{scqis}]"
    if ao.get("rally_ratio") is not None:
        rcqis = ",".join(str(c) for c in (ao.get("rally_cqis") or []))
        odds_str += f"/rally={ao['rally_ratio']}x[{rcqis}]"
    odds_str += f"({ao.get('verdict')})"
    if ao.get("far_tiles") is not None:
        odds_str += f"|far={ao['far_tiles']}t"
    if ao.get("enemy_1turn_units"):
        odds_str += f"|1t_relief={ao['enemy_1turn_units']}u@{ao.get('enemy_1turn_nearest_dist')}t(hold={ao.get('threat_1turn_ratio')}x)"
    if ao.get("requires_sea_embark"):
        exy = ao.get("embark_xy")
        odds_str += f"|EMBARK_FIRST@{exy[0]},{exy[1]}" if isinstance(exy, list) and len(exy) == 2 else "|EMBARK_FIRST"
    farther = ao.get("farther_relief_candidate")
    if farther:
        name = farther.get("name") or f"cqi{farther.get('cqi')}"
        odds_str += f"|farther_relief={name}:{farther['unit_count']}u@{farther['distance']}t(arrival_unknown)"
    return "if_war_declared|" + odds_str if ao.get("if_war_declared") else odds_str


def _compact_notable_factions_for_prompt(nfs: list[Any]) -> list[Any] | dict[str, Any]:
    """Return a compact, lossless prompt representation of notable_factions."""
    if not nfs:
        return []
    tactical: list[dict[str, Any]] = []
    distant: list[str] = []
    for f in nfs:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key") or "")
        rel = str(f.get("relation") or ("at_war" if f.get("at_war") else "neutral"))
        reg_raw = f.get("total_regions") if f.get("total_regions") is not None else f.get("region_count")
        reg_cnt = int(reg_raw or 0)
        dist = f.get("distance") if f.get("distance") is not None else f.get("distance_to_us")
        rank = f.get("power_rank")
        att = f.get("attitude")
        att_tag = format_attitude_tag(att, f.get("attitude_tier"))
        treaties = [str(t) for t in (f.get("treaties_with_us") or []) if t]
        wars = [str(w) for w in (f.get("at_war_with") or []) if w]
        allies = [str(a) for a in (f.get("allied_with") or []) if a]
        vassals = [str(v) for v in (f.get("vassals") or []) if v]
        overlords = [str(v) for v in (f.get("vassal_of") or []) if v]
        is_tactical = bool(f.get("nearby_regions") or f.get("nearby_armies") or f.get("at_war") or rel == "at_war")
        if not is_tactical:
            parts = [f"{key}|{rel}|{reg_cnt}r"]
            if dist is not None:
                parts.append(f"d={dist}")
            if f.get("compass"):
                parts.append(f"dir={f['compass']}")
            if rank is not None:
                parts.append(f"rk={rank}")
            if att_tag is not None:
                parts.append(f"att={att_tag}")
            elif att is not None:
                parts.append(f"att={att}")
            if f.get("can_trade"):
                parts.append("trade")
            if f.get("religion"):
                parts.append(f"rel={f['religion']}")
            if treaties:
                parts.append("treaties=" + ",".join(treaties))
            if wars:
                parts.append("war=" + ",".join(wars))
            if allies:
                parts.append("allies=" + ",".join(allies))
            if vassals:
                parts.append("vassals=" + ",".join(vassals))
            if overlords:
                parts.append("overlord=" + ",".join(overlords))
            distant.append("|".join(parts))
            continue

        cf: dict[str, Any] = {"key": key, "rel": rel, "reg": reg_cnt}
        if dist is not None:
            cf["dist"] = dist
        if f.get("compass"):
            cf["dir"] = f["compass"]
        if rank is not None:
            cf["rank"] = rank
        if att_tag is not None:
            cf["att"] = att_tag
        elif att is not None:
            cf["att"] = att
        if f.get("can_trade"):
            cf["trade"] = True
        if f.get("religion"):
            cf["religion"] = f["religion"]
        if treaties:
            cf["treaties"] = treaties
        if wars:
            cf["wars"] = wars
        if allies:
            cf["allies"] = allies
        if vassals:
            cf["vassals"] = vassals
        if overlords:
            cf["overlord"] = overlords

        regs_out: list[dict[str, Any]] = []
        for r in f.get("nearby_regions") or []:
            if not isinstance(r, dict):
                continue
            cr: dict[str, Any] = {
                "key": r.get("key"),
                "name": r.get("name"),
                "x": r.get("x"),
                "y": r.get("y"),
            }
            dist_r = r.get("distance_to_us") if r.get("distance_to_us") is not None else r.get("distance")
            if dist_r is not None:
                cr["dist"] = dist_r
            if r.get("is_adjacent_to_us"):
                cr["adj"] = True
            if r.get("is_walled"):
                cr["walled"] = True
            if r.get("has_port"):
                cr["port"] = True
            if r.get("is_ruin") and config.COMPACT_PROMPT_TEXT:  # the rule about ruins needs it; it used to be lost here
                cr["is_ruin"] = True
            if r.get("under_siege"):
                cr["besieged"] = True
                siege = r.get("siege")
                if isinstance(siege, dict):
                    cr["siege"] = {
                        key: siege[key]
                        for key in ("can_assault", "turns_besieged", "turns_until_attrition", "turns_until_surrender")
                        if siege.get(key) is not None
                    }
            lg = r.get("land_garrison") if isinstance(r.get("land_garrison"), dict) else None
            if lg:
                uc = lg.get("unit_count", r.get("garrison_unit_count", 0))
                men = lg.get("estimated_known_men")
                pct = lg.get("avg_strength_pct")
                gar_str = f"{uc}u/{men}m" if men is not None else f"{uc}u"
                if pct is not None and pct != 100.0:
                    gar_str += f"@{pct}%"
                cr["gar"] = gar_str
            elif r.get("garrison_unit_count"):
                cr["gar"] = f"{r['garrison_unit_count']}u"
            if r.get("potential_reinforcements"):
                cr["reinf"] = r.get("potential_reinforcements")
            if isinstance(r.get("assault_odds"), dict):
                cr["odds"] = _format_assault_odds(r["assault_odds"])
            if isinstance(r.get("naval_assault_odds"), dict):
                naval = r["naval_assault_odds"]
                ratio = naval.get("solo_ratio")
                estimate = f"{ratio}x" if ratio is not None else "unknown"
                prefix = "if_war_declared|" if naval.get("if_war_declared") else ""
                cr["naval_odds"] = f"{prefix}cqi{naval['best_cqi']}:{estimate} vs {naval['defender']}"
            regs_out.append(cr)
        if regs_out:
            cf["regs"] = regs_out

        armies_out: list[dict[str, Any]] = []
        for a in f.get("nearby_armies") or []:
            if not isinstance(a, dict):
                continue
            ca: dict[str, Any] = {"cqi": a.get("cqi"), "name": a.get("name"), "x": a.get("x"), "y": a.get("y")}
            dist_a = a.get("distance_to_us") if a.get("distance_to_us") is not None else a.get("distance")
            if dist_a is not None:
                ca["dist"] = dist_a
            if a.get("region_key"):
                ca["reg"] = a.get("region_key")
            if a.get("unit_count") is not None:
                ca["u"] = a.get("unit_count")
            if a.get("men") is not None:
                ca["men"] = a.get("men")
            if a.get("army_value") is not None:
                ca["val"] = a.get("army_value")
            stance = a.get("stance")
            if stance and stance != "DEFAULT":
                ca["stance"] = stance
            hp = a.get("avg_strength_pct")
            if hp is not None and hp != 100.0:
                ca["hp"] = hp
            rs = a.get("role_summary")
            if isinstance(rs, dict) and rs:
                ca["role"] = "/".join(f"{cnt}{_ROLE_SHORT.get(k, k)}" for k, cnt in rs.items() if cnt)
            ts = a.get("tier_summary")
            if isinstance(ts, dict) and any(k != "t1" and v for k, v in ts.items()):
                ca["tiers"] = ts
            for src_k, dst_k in (
                ("is_besieging", "besieging"),
                ("in_port", "in_port"),
                ("is_navy", "navy"),
                ("is_at_sea", "at_sea"),
                ("is_blockading", "blockading"),
                ("raiding_home_soil", "home_raid"),
            ):
                if a.get(src_k):
                    ca[dst_k] = True
            if a.get("potential_reinforcements"):
                ca["reinf"] = a["potential_reinforcements"]
            if isinstance(a.get("assault_odds"), dict):
                ca["odds"] = _format_assault_odds(a["assault_odds"])
            armies_out.append(ca)
        if armies_out:
            cf["armies"] = armies_out
        tactical.append(cf)
    return {"tactical": tactical, "distant": distant}


def _compact_our_faction_for_prompt(our: dict[str, Any]) -> dict[str, Any]:
    """Return a compact, lossless prompt representation of our_faction (slots & healthy units)."""
    out = dict(our)
    if isinstance(out.get("regions"), list):
        c_regs: list[Any] = []
        for reg in out["regions"]:
            if not isinstance(reg, dict):
                c_regs.append(reg)
                continue
            cr = dict(reg)
            if isinstance(cr.get("slots"), list):
                c_slots: list[Any] = []
                for s in cr["slots"]:
                    if not isinstance(s, dict):
                        c_slots.append(s)
                        continue
                    sidx = s.get("slot_index")
                    stype = str(s.get("type") or "secondary")
                    bkey = str(s.get("building_key") or "empty")
                    tag = f"{sidx}:{stype}:{bkey}"
                    hp = s.get("health_pct")
                    if isinstance(hp, (int, float)) and hp < 100:
                        tag += f"@{hp}%"
                    c_slots.append(tag)
                cr["slots"] = c_slots
            c_regs.append(cr)
        out["regions"] = c_regs
    if isinstance(out.get("armies"), list):
        c_armies: list[Any] = []
        for arm in out["armies"]:
            if not isinstance(arm, dict):
                c_armies.append(arm)
                continue
            ca = dict(arm)
            if isinstance(ca.get("units"), list):
                c_units: list[Any] = []
                for u in ca["units"]:
                    if not isinstance(u, dict):
                        c_units.append(u)
                        continue
                    cu = dict(u)
                    if cu.get("pct") == 100.0:
                        cu.pop("pct", None)
                    cu.pop("cqis", None)
                    cu.pop("cqi", None)
                    c_units.append(cu)
                ca["units"] = c_units
            t1 = ca.pop("enemy_1turn_threat", None)
            if isinstance(t1, dict) and t1.get("units"):
                ca["threat_1t"] = f"{t1['units']}u/{t1.get('stacks', 1)}st@{t1.get('nearest_dist')}t"
            c_armies.append(ca)
        out["armies"] = c_armies
    return out


CITY_EXPOSURE_RULES = (
    "- City exposure (`exposure_1t` on a city, `holds_city` on an army): information, not an order — visible "
    "at-war enemies within ~1 turn can beat that garrison alone, and `holds_city` notes the local army covering it. "
    "Weigh it normally against your plans."
)


def has_city_exposure(briefing: dict[str, Any]) -> bool:
    return any(
        isinstance(r, dict) and r.get("exposure_1t")
        for r in ((briefing.get("our_faction") or {}).get("regions") or [])
    )


def has_damaged_buildings(briefing: dict[str, Any]) -> bool:
    """Return True only when at least one owned region currently has a damaged building slot."""
    return any(
        isinstance(reg, dict) and bool(reg.get("repair_options"))
        for reg in ((briefing.get("our_faction") or {}).get("regions") or [])
    )


def has_terrain_map(briefing: dict[str, Any]) -> bool:
    """Return True when the briefing carries rendered terrain/tactical ASCII maps."""
    return bool(str(briefing.get("ascii_map") or "").strip())


def has_unstable_or_threatened_regions(briefing: dict[str, Any]) -> bool:
    """Return True when any owned region has public-order rebellion risk, rebel army, or threat."""
    return any(
        isinstance(reg, dict)
        and (reg.get("rebellion_risk") or reg.get("rebel_army_present") or reg.get("threatened"))
        for reg in ((briefing.get("our_faction") or {}).get("regions") or [])
    )


def has_nearby_ruins(briefing: dict[str, Any]) -> bool:
    """Return True when any notable faction lists an empty ruined settlement (`is_ruin: true`)."""
    return any(
        isinstance(reg, dict) and reg.get("is_ruin")
        for fac in (briefing.get("notable_factions") or [])
        if isinstance(fac, dict)
        for reg in (fac.get("nearby_regions") or [])
    )


def has_attrition_or_replenish_cues(briefing: dict[str, Any]) -> bool:
    """Return True when any own army has open-field winter attrition or replenishment cues."""
    return any(
        isinstance(arm, dict)
        and (arm.get("winter_attrition_risk") or arm.get("needs_replenishment"))
        for arm in ((briefing.get("our_faction") or {}).get("armies") or [])
    )


def format_leader_profile_block(briefing: dict[str, Any]) -> str:
    """Format `our_faction.leader` into a concise top-of-prompt ruler block (empty if absent)."""
    our = briefing.get("our_faction") or {}
    leader = our.get("leader")
    if not isinstance(leader, dict) or not leader:
        return ""
    name = str(leader.get("name") or "Ruler")
    parts: list[str] = [name]
    if leader.get("role"):
        parts.append(str(leader["role"]))
    if leader.get("age") is not None:
        parts.append(f"age {leader['age']}")
    if leader.get("rank") is not None:
        parts.append(f"rank {leader['rank']}")
    if leader.get("gravitas") is not None:
        parts.append(f"gravitas {leader['gravitas']}")
    if leader.get("loyalty") is not None:
        parts.append(f"loyalty {leader['loyalty']}")
    record: list[str] = []
    if leader.get("battles_fought"):
        record.append(f"battles {leader.get('battles_won', 0)}/{leader['battles_fought']} won")
    if leader.get("sieges_won"):
        record.append(f"sieges won {leader['sieges_won']}")
    if leader.get("ambushes_won"):
        record.append(f"ambushes won {leader['ambushes_won']}")
    if leader.get("naval_battles_won"):
        record.append(f"naval wins {leader['naval_battles_won']}")
    tags = [str(t) for t in (leader.get("profile_tags") or []) if t]
    lines = ["=== CURRENT RULER PROFILE ===", f"Ruler: {', '.join(parts)}."]
    if record:
        lines.append(f"Record: {', '.join(record)}.")
    if tags:
        lines.append(f"Profile tags: {', '.join(tags)} — let these traits actively shape your decisions and tone.")
    return "\n".join(lines)


def has_upkeep_pressure(briefing: dict[str, Any]) -> bool:
    """Return True when peacetime upkeep pressure is flagged on `our_faction`."""
    our = briefing.get("our_faction") or {}
    return bool(our.get("upkeep_pressure"))


def has_large_treasury_warning(briefing: dict[str, Any]) -> bool:
    """Return True when treasury >= 15,000 and the faction is not losing money."""
    our = briefing.get("our_faction") or {}
    if our.get("losing_money"):
        return False
    treas = our.get("treasury")
    return isinstance(treas, (int, float)) and not isinstance(treas, bool) and treas >= 15000


def has_instant_levies(briefing: dict[str, Any]) -> bool:
    """Return True when an army has instant/mercenary recruit options."""
    our = briefing.get("our_faction") or {}
    for arm in our.get("armies") or []:
        for opt in arm.get("recruit_options") or []:
            if isinstance(opt, dict) and opt.get("instant"):
                return True
    return False


def has_war_initiative_cues(briefing: dict[str, Any]) -> bool:
    """Return True when home-soil intruders exist."""
    for fac in briefing.get("notable_factions") or []:
        if not isinstance(fac, dict):
            continue
        if any(isinstance(na, dict) and na.get("raiding_home_soil") for na in (fac.get("nearby_armies") or [])):
            return True
    return False


def has_homeless_survival_crisis(briefing: dict[str, Any]) -> bool:
    """Return True only when a non-horde faction owns 0 settlements (`homeless_survival_crisis: true`)."""
    our = briefing.get("our_faction") or {}
    if bool(our.get("is_horde")):
        return False
    if bool(our.get("homeless_survival_crisis")):
        return True
    regs = our.get("regions")
    return isinstance(regs, list) and len(regs) == 0 and our.get("region_count") == 0


def has_redevelop_military_hint(briefing: dict[str, Any]) -> bool:
    """Return True when `our_faction.redevelop_for_military_hint` flags a full-slot 0-recruit deadlock."""
    our = briefing.get("our_faction") or {}
    return isinstance(our.get("redevelop_for_military_hint"), dict) and bool(our.get("redevelop_for_military_hint"))


NATIVE_CONSTRUCTION_RULE = (
    "- Economy & construction: Attila's own AI builds, repairs and demolishes in your cities this campaign. "
    "Do not issue `construct_building`, `repair_building` or `dismantle_building`; they are refused. Spend on "
    "recruitment, armies and diplomacy, watching `treasury` and `net_income` (`income` - `expenses`), and keep "
    "a sensible reserve so the native AI can keep building. Omitted booleans mean false."
)


def _rebellion_rule_text(native_construction: bool = False) -> str:
    fix = "garrisoning" if native_construction else "public-order builds/repairs or garrisoning"
    return (
        "- Unstable / threatened cities (`rebellion_risk`/`rebel_army_present`/`threatened`): stabilize "
        f"`rebellion_risk` via {fix}, defeat `rebel_army_present`, and weigh "
        "`threatened` border cities (enemy force nearby) when positioning armies or `raise_army`."
    )


def _large_treasury_rule_text(native_construction: bool = False) -> str:
    spend_on = "recruitment or armies" if native_construction else "`build_options`, recruitment, or armies"
    return (
        "- Large treasury warning (`treasury >= 15,000`): you have a very large cash reserve — make sure to actively "
        f"spend it this turn on {spend_on} rather than letting gold sit idle!"
    )


def _order_schema_text(
    *,
    debug_reasons: bool = False,
    include_repair: bool = False,
    include_terrain: bool = False,
    include_winter_map: bool = False,
    include_rebellion: bool = False,
    include_attrition: bool = False,
    include_instant_levy: bool = False,
    include_upkeep_pressure: bool = False,
    include_war_initiative: bool = False,
    include_large_treasury: bool = False,
    include_homeless_crisis: bool = False,
    include_redevelop_military: bool = False,
    split_tactical: bool = False,
    native_construction: bool = False,
) -> str:
    r_sfx = ', "reason": "why"' if debug_reasons else ""
    short = config.COMPACT_PROMPT_TEXT
    count_field, zero_gold = (',"count":2', "") if short else ("", ',"offer_gold":0,"demand_gold":0')
    if native_construction:
        include_repair = include_redevelop_military = False
    examples = [
        f'{{"type":"move_army","cqi":38,"x":138,"y":615{r_sfx}}}',
        f'{{"type":"enter_settlement","cqi":38,"target_region_key":"r"{r_sfx}}}',
        f'{{"type":"attack_settlement","cqi":41,"target_region_key":"r"{r_sfx}}}',
        f'{{"type":"maintain_siege","cqi":41,"equipment":"auto"{r_sfx}}}',
        f'{{"type":"build_siege_equipment","cqi":41,"equipment":"auto"{r_sfx}}}',
        f'{{"type":"attack_army","cqi":38,"target_cqi":46{r_sfx}}}',
        f'{{"type":"set_stance","cqi":38,"stance":"DEFAULT|SET_CAMP|MUSTER|MARCH|AMBUSH|RAIDING"{r_sfx}}}',
        f'{{"type":"recruit_unit","cqi":38,"unit_key":"u"{count_field}{r_sfx}}}',
        f'{{"type":"raise_army","region_key":"r","recruit_units":["u"]{r_sfx}}}',
        f'{{"type":"appoint_general","cqi":38{r_sfx}}}',
        f'{{"type":"transfer_units","cqi":38,"target_cqi":41,"unit_indices":[1,2]{r_sfx}}}',
        f'{{"type":"merge_units","cqi":38,"unit_indices":[1,2]{r_sfx}}}',
        f'{{"type":"disband_unit","cqi":38,"unit_indices":[3]{r_sfx}}}',
    ]
    examples.append(f'{{"type":"hold","cqi":38{r_sfx}}}')
    if not native_construction:
        examples.append(f'{{"type":"construct_building","region_key":"r","slot_index":2,"building_key":"b"{r_sfx}}}')
    if include_repair:
        examples.append(f'{{"type":"repair_building","region_key":"r","slot_index":2{r_sfx}}}')
    if not native_construction:
        examples.append(f'{{"type":"dismantle_building","region_key":"r","slot_index":2{r_sfx}}}')
    examples.extend(
        [
            f'{{"type":"declare_war","target_faction_key":"f"{r_sfx}}}',
            f'{{"type":"offer_peace","target_faction_key":"f"{r_sfx}}}',
        ]
    )
    if not split_tactical:
        examples.append(
            f'{{"type":"propose_deal","target_faction_key":"f","actions":["non_aggression_pact","trade_agreement"]{zero_gold}{r_sfx}}}'
        )
    examples.append(f'{{"type":"break_treaty","target_faction_key":"f","treaty":"non_aggression_pact"{r_sfx}}}')
    repair_rule = (
        "\n- Damaged buildings (`repair_options`): use `repair_building` on exact `(region_key, slot_index)` when treasury allows and not under siege."
        if include_repair
        else ""
    )
    terrain_rule = (
        "\n- Terrain & ASCII map: X=East(+)/West(-), Y=North(+)/South(-). Walk `.`/`F`/`B`, avoid `#` mountains, cross rivers/seas via `B` or embark `~`, use `F` to conceal/ambush."
        + (" On `!` attrition tiles (winter/desert/swamp), end turn inside `H` or `SET_CAMP`." if include_winter_map else "")
        if include_terrain
        else ""
    )
    rebellion_rule = (
        "\n" + _rebellion_rule_text(native_construction)
        if include_rebellion
        else ""
    )
    attrition_rule = (
        "\n- Attrition & replenishment (`winter_attrition_risk`/`needs_replenishment` <50%): winter cold zones and attrition terrain (desert/swamp/marsh) drain exposed open-field armies — use `SET_CAMP` or shelter in cities when needed, without stalling winnable campaigns, and `merge_units` if badly depleted."
        if include_attrition
        else ""
    )
    levy_rule = (
        "\n- Instant levies / mercenaries (`instant: true`): deploy immediately for emergency defense."
        if include_instant_levy
        else ""
    )
    upkeep_rule = (
        "\n- Upkeep pressure (`upkeep_pressure: true`, currently at peace with no active fighting): avoid draining treasury on idle armies — pause non-essential recruitment and consolidate or trim idle forces until `net_income` recovers."
        if include_upkeep_pressure
        else ""
    )
    large_treasury_rule = (
        "\n" + _large_treasury_rule_text(native_construction)
        if include_large_treasury
        else ""
    )
    war_initiative_rule = (
        "\n- Home-territory intruders (`home_raid: true`): note that an enemy army is inside your province — assess whether it poses a real threat and either defeat it if you have capable forces or handle it according to your wider campaign priorities."
        if include_war_initiative
        else ""
    )
    homeless_clause = (
        " If `homeless_survival_crisis: true` (0 regions, non-horde), your armies take fatal homeless attrition every turn and gold cannot build or recruit — capturing a settlement is your #1 survival priority!"
        if include_homeless_crisis
        else ""
    )
    redevelop_military_rule = (
        "\n- Full-slot military deadlock (`redevelop_for_military_hint`): all secondary building slots are full with 0 unit recruitment available — issue `dismantle_building` on the suggested `(region_key, slot_index)` (or another non-essential secondary slot) NOW so the freed slot immediately unlocks military barracks construction on the follow-up step!"
        if include_redevelop_military
        else ""
    )
    orders_block = ",\n    ".join(examples)
    diplomacy_policy_line = (
        '\n  "diplomacy_policy": {"auto_accept": ["trade_agreement"], "auto_reject": ["military_access"]},'
        if not split_tactical
        else ""
    )
    economy_rule = (
        f"{NATIVE_CONSTRUCTION_RULE}{homeless_clause}"
        if native_construction
        else f"- Economy & construction (split turn): omitted booleans mean false, omitted `upkeep_cost` means 0; `build_options` lists ONLY pre-turn recommended builds still valid this turn — pick from them if treasury allows, or use `repair_building`/`dismantle_building` as needed while watching `treasury` and `net_income`.{homeless_clause}"
        if split_tactical
        else f"- Economy & spending: omitted booleans mean false, omitted `upkeep_cost` means 0; `build_options` lists valid affordable builds (prefer `upgrade` over empty `new_building`). Try to invest your available `treasury` purposefully each turn on buildings and armies instead of leaving gold idle, while staying within `treasury` and watching `net_income` (`income` - `expenses`).{homeless_clause}"
    )
    diplomacy_rule = (
        "- War & peace (split turn): routine trade/NAP/access offers were handled before your turn (see `early_diplomacy` if present). Focus here only on `declare_war` (outside `at_war_with`; check target `allies`/`vassals`/`overlord` first), `offer_peace` (on `at_war_with`), or `break_treaty` when needed."
        if split_tactical
        else "- Diplomacy & attitude (`att`): `att` reflects bilateral disposition (`>= +50` trusted_ally, `+15..+49` friendly, `-7..+14` neutral, `-24..-8` unfriendly, `-59..-25` hostile, `<= -60` bitter_enemy) — positive `att` makes trade/pacts much likelier to be accepted, while strongly negative `att` warns of rivals more likely to refuse deals or attack you. Weigh `att` alongside strategic opportunity, military balance, and flank security rather than following it blindly, and always check a target's `allies`, `vassals` (puppet states), and `overlord` before `declare_war` so you do not blunder into an unwinnable multi-faction coalition! `offer_peace` only on `at_war_with`; `declare_war` only outside `at_war_with`. `propose_deal` actions: `trade_agreement`, `non_aggression_pact`, `defensive_alliance`, `military_alliance`, `military_access`, `peace`, `make_tributary`, `payments` (+ optional `offer_gold`/`demand_gold`). Propose a new `trade_agreement` only for a faction marked `can_trade: true` or listed in `verified_trade_partners`. An empty list means no trade option was verified for this briefing. If trade_eligibility_status is unknown or partial, some options could not be checked. Drop unavailable terms on retry. Use `propose_deal` for new outgoing offers. Reuse terms from `incoming_offers` only if intentionally making a new offer, and include `payments` only with a nonzero gold amount. `break_treaty` cancels `non_aggression_pact`/`defensive_alliance`/`military_alliance`/`alliance` (`trade_agreement`/`military_access` auto-break on `declare_war`). Optional `diplomacy_policy` pre-authorizes routine `trade_agreement`/`non_aggression_pact`/`military_access` offers (0 gold demanded; omit if undecided — hostile/peace/alliances/vassals still ask live)."
    )
    one_order = (
        "`count` (default 1) queues several of the same unit in one order; omit `hold`." if short
        else "Emit one order per unit and omit `hold`."
    )
    legend_text = prompt_format.LEGEND_NATIVE_CONSTRUCTION if native_construction else prompt_format.LEGEND
    legend = f"\n{legend_text}" if short else ""
    return f"""Return ONLY one valid JSON object matching this shape:
{{
  "thought_summary": "1-2 short sentences on this turn's plan.",
  "orders": [
    {orders_block}
  ],{diplomacy_policy_line}
  "memory_update": {{
    "current_goal": "Short multi-turn goal",
    "plan_notes": "Key reminders for next turn",
    "turn_note": "1-line summary of this turn",
    "lessons": ["Optional max 8 short rules after major battles/repeated failures; omit if unchanged"]
  }}
}}

Rules:
- Copy `cqi`, `region_key`, `slot_index`, `building_key`, `unit_key`, `target_faction_key` EXACTLY from briefing; never invent IDs.{legend}
- Memory & strategy. You command the forces in the field. The Strategist gives you objectives based on an earlier campaign view. Use the latest briefing and confirmed order results to decide what is feasible this turn. Follow the strategic objective while its assumptions hold. If ownership, diplomacy, army readiness, a blocked approach, or a new threat changes what makes sense, adapt immediately. Explain the change in your turn summary and replace stale `current_goal` and `plan_notes` in `memory_update`. `prepare_war` means stage first and declare only once your armies are ready to strike. Check `declined_deals` before repeating rejected deals. Add lasting lessons after major outcomes or repeated failures.
{economy_rule}
- Reinforcements: `solo_ratio` is the attacker's own strength. `grp=` estimates support already near the target; `rally=` is potential after repositioning. For a direct fight at tight odds, first stage supporting armies within ~5-6 tiles of the target (for a hostile city, prefer `stage_near_settlement` so they are placed on the closest valid staging ring). Wait for refreshed positions, then include their integer CQIs in the attack's optional `support_cqis` list. A move order alone does not confirm arrival. Check reinforcements and `1t_relief` before committing a weak force. `far=` no army of yours is within about one turn of it. `if_war_declared` estimates the fight if you open the war and reach the target. Check the approach separately. `1t_relief` is a rough estimate using a {config.THREAT_1TURN_RADIUS:g}-tile straight-line cutoff. Check visible `farther_relief` armies and the terrain before assuming time to hold or replenish.
- Combat reporting & retreats: rely on `combat_updates`/`combat_history` for real results; writer ACK only means dispatched. Claim capture only after ownership changes. An attacked field army can retreat once per turn, without a battle or losses (`battle_result: "target_retreated"`, now at `target_position`). It cannot retreat again that turn, so a further `attack_army` on it the same turn becomes a battle. Any of your armies with movement left and in reach can make that attack. No battle took place, so armies named in `support_cqis` the first time can support again if they are within range of its new position, or attack themselves. `attempts_without_battle` counts attacks by the same army on the same target that never led to a battle. If recent `combat_history` has `stalled_attempts` on this army and target, change the approach, landfall, or target before retrying. If an embarked army cannot make progress, use a different viable landing or return to a safe shore.
- At most ONE movement/attack/siege/hold order per `cqi`. `recruit_unit`, `MUSTER`, `SET_CAMP`, `AMBUSH` and `RAIDING` for the same army run after its move or attack, and are skipped if not possible there. Use `enter_settlement` only for a land army with an owned city key. Fleets must use `move_army` for naval movement. Use `move_army` to stage on a field tile. Check `movement_outcomes` for confirmed entry and remaining AP. Movement and attacks require `can_move: true` (unless already besieging with `siege.can_assault: true`).
- Stances: `MUSTER` works in owned/allied territory (in settlement or open field); `SET_CAMP`/`AMBUSH`/`RAIDING` require open field (`RAIDING` only in non-owned regions). `MARCH` extends move range (`cannot_attack_in_march`). Armies in `MUSTER`/`RAIDING`/`SET_CAMP`/`AMBUSH` (`can_restore_move_via_default: true`) show `can_move: false` / `movement_remaining_pct: 0` until you issue `set_stance: DEFAULT`, which can restore movement for a same-turn `move_army`/`enter_settlement`/`attack_*`. While its recruits are still in training an army stays in `MUSTER`: it can march, but attack only an adjacent enemy.
- `recruit_unit`: up to {config.MAX_RECRUITS_PER_ARMY_PER_TURN} per army per turn from `recruit_options`, subject to the game queue (requires friendly owned region); sets `MUSTER` stance for queued recruits. {one_order} `MARCH` is incompatible.
- Sieges & besieged cities. `attack_settlement` assaults an unwalled city directly. At a defended walled city, artillery or completed siege equipment can allow an immediate assault. Without them, the order starts an encirclement. Use `SIEGE_VIABLE` (`>= 0.72x`) or `rally=` (`>= 1.05x`) to assess staging for a siege. Confirm any supporting armies are in range before counting on them.
- Compare `assault_odds` with `sally_odds` when available. In `sally_odds`, a city-to-besieger ratio above 1x favors the city in a field fight. The ratio if the garrison joins is conditional, and nearby support is estimated. Use `1t_relief` and visible armies to assess enemy relief. If you can beat a sally and likely relief, use `maintain_siege` to wait for attrition or surrender even when `siege.can_assault` is true. Check both timers and reassess each turn. Use `build_siege_equipment` if needed. When `siege.can_assault` is true, assault with `attack_settlement` when the odds are in your favour already.
- When your own city is besieged, use its attrition and surrender timers, garrison strength, and local armies to choose between waiting for relief and a sally. Bring relief into supporting range or sally with `attack_army` from a controllable army if it can beat the besieger before attrition weakens it.{repair_rule}
{diplomacy_rule}
- Ruler & faction identity: embody your faction (`our_faction.name`, `culture`, `state_religion`) and, when provided at the top, your `CURRENT RULER PROFILE` (`profile_tags` and record) together with your personality prompt.
- Sea: unembarked land armies CANNOT `attack_settlement`/`attack_army` directly across sea water (`|EMBARK_FIRST@x,y` in `odds`) — first issue `move_army` with `"embark": true` onto the coastal `~` sea coordinate to embark (a land army's move onto open sea without that flag is refused) (`is_at_sea: true`; no `SET_CAMP`/`AMBUSH`/`RAIDING`/`MUSTER` at sea), then attack/land once embarked! Ports: a fleet (`is_navy`) or an army already at sea (`is_at_sea: true`) can `attack_settlement` a port directly and Attila handles the route; a land army still on land must embark first as above. Fleets (`is_navy`) can attack port settlements. `naval_odds` estimates a solo fleet against the reported garrison and gives no guarantee of reach or support. Use `odds` for land armies and transports. Avoid leaving embarked land armies idling in open water across turns with no destination — and avoid ending a turn in transport ships right next to enemy-held ports or enemy armies when you are NOT launching an attack/landing this turn (a defeated transport fleet at sea cannot retreat and is 100% wiped out).
- Roster (`force_management`/`armies[*].units`): it is usually more cost-effective to recruit into existing armies (building strong 16–20 unit stacks) than raising extra new armies — use `raise_army` at an unoccupied owned `region_key` (`army_count < army_cap`, with its first `recruit_units`, optional `candidate_cqi` / `candidate_index`) mainly when existing stacks are already strong/full or another front needs coverage. Other roster options: `appoint_general`; `transfer_units` (within 8 tiles); `merge_units`; `disband_unit` (via `unit_cqis`/`unit_indices`/`unit_keys`, never commander `cmd: true`).{terrain_rule}{rebellion_rule}{attrition_rule}{levy_rule}{upkeep_rule}{large_treasury_rule}{redevelop_military_rule}{war_initiative_rule}"""


RESPONSE_FORMAT_INSTRUCTIONS = _order_schema_text(debug_reasons=False)


def _prepare_memory_for_turn_prompt(memory: dict[str, Any], briefing: dict[str, Any]) -> dict[str, Any]:
    """Return prompt-ready memory while dropping `strategic_plan` tasks of armies that no longer exist."""
    checked = dict(memory)
    update_strategic_plan_changes(checked, briefing)
    mem_out = memory_for_prompt(checked)
    if briefing.get("native_construction"):
        mem_out.pop("locked_slots", None)
    sp = mem_out.get("strategic_plan")
    our_armies = (briefing.get("our_faction") or {}).get("armies")
    if isinstance(sp, dict) and isinstance(sp.get("army_directives"), list) and isinstance(our_armies, list):
        live_cqis = {a.get("cqi") for a in our_armies if isinstance(a, dict) and isinstance(a.get("cqi"), int)}
        live_forces = {a.get("force_cqi") for a in our_armies if isinstance(a, dict)} - {None}
        forces = (checked.get("strategic_plan") or {}).get("_army_forces") or {}
        pruned: list[dict[str, Any]] = []
        for item in sp["army_directives"]:
            if not isinstance(item, dict):
                continue
            cqi = item.get("cqi")
            if isinstance(cqi, int) and cqi not in live_cqis and forces.get(str(cqi)) not in live_forces:
                continue
            cleaned = dict(item)
            if isinstance(cleaned.get("link_with_cqis"), list):
                links = [c for c in cleaned["link_with_cqis"] if isinstance(c, int) and c in live_cqis and c != cqi]
                if links:
                    cleaned["link_with_cqis"] = links
                else:
                    cleaned.pop("link_with_cqis", None)
            pruned.append(cleaned)
        sp_copy = dict(sp)
        if pruned:
            sp_copy["army_directives"] = pruned
        else:
            sp_copy.pop("army_directives", None)
        mem_out["strategic_plan"] = sp_copy
    return mem_out


DIRECTED_MOVEMENT_RULES = (
    '- Prefer named movement goals. Use {"type":"enter_settlement","cqi":38,"target_region_key":"r"} '
    'for a land army to enter an owned city, {"type":"rally_with","cqi":38,"target_cqi":41} to approach a friendly army holding '
    'position, or {"type":"stage_near_settlement","cqi":38,"target_region_key":"r"} to stage outside an owned or '
    'visible foreign city, also before declaring war on its owner. Use move_army coordinates for landings, ambushes or exact field positions. An ongoing '
    'march can resume if no new order is given. Issue hold, shelter, or a replacement order to stop it. '
    'Check actual positions and movement after staging. Name support_cqis only for armies already close '
    'enough to the battle and leave those armies in position. Shelter or use SET_CAMP when attrition warrants it. '
    'The game refuses field moves inside a hostile city ZoC (typically ~5 tiles, or ~7+ tiles on some maps). '
    'stage_near_settlement starts on the closest ring (~5-6 tiles) and steps outward if the game refuses. Check '
    'the staged distance before naming support_cqis. The attacker reaches the city through its own attack_settlement. Two attack '
    'orders on one city do not combine: attack with one army and keep the staged armies in place.'
)
EARLY_DIPLOMACY_RULES = (
    "- Review early_diplomacy before issuing diplomacy. It shows attempted offers, blocked offers, and suggestions "
    "that still need your judgment. Use the current treaty state and avoid repeating an attempted offer."
)


def _prepare_briefing_for_prompt(briefing: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Return `(briefing_for_json, ascii_map)` with player chat merged and prompt compaction applied."""
    ascii_map = str(briefing.get("ascii_map") or "").strip()
    briefing_for_json = {
        k: v
        for k, v in briefing.items()
        if k not in ("ascii_map", "player_faction_key", "diplomatic_player_chat", "split_tactical_mode")
    }
    # Merge any player chat thread seamlessly into diplomatic_court_chat so the AI sees all active courts identically.
    raw_player_chat = briefing.get("diplomatic_player_chat")
    if isinstance(raw_player_chat, list) and raw_player_chat:
        existing_court = list(briefing_for_json.get("diplomatic_court_chat") or [])
        seen_msgs = {
            (m.get("turn"), m.get("sender"), m.get("recipient"), m.get("text"))
            for m in existing_court
            if isinstance(m, dict)
        }
        for m in raw_player_chat:
            if not isinstance(m, dict):
                continue
            sig = (m.get("turn"), m.get("sender"), m.get("recipient"), m.get("text"))
            if sig not in seen_msgs:
                seen_msgs.add(sig)
                existing_court.append(m)
        if existing_court:
            briefing_for_json["diplomatic_court_chat"] = existing_court
    if config.COMPACT_NOTABLE_FACTIONS and isinstance(briefing_for_json.get("notable_factions"), list):
        briefing_for_json["notable_factions"] = _compact_notable_factions_for_prompt(
            briefing_for_json["notable_factions"]
        )
    elif isinstance(briefing_for_json.get("notable_factions"), list):
        briefing_for_json["notable_factions"] = [
            ({k: v for k, v in fac.items() if k != "is_human_player"} if isinstance(fac, dict) else fac)
            for fac in briefing_for_json["notable_factions"]
        ]
    if config.COMPACT_OUR_FACTION and isinstance(briefing_for_json.get("our_faction"), dict):
        briefing_for_json["our_faction"] = _compact_our_faction_for_prompt(
            briefing_for_json["our_faction"]
        )
    return briefing_for_json, ascii_map


def _shorten(facts: dict[str, Any], ascii_map: str) -> tuple[dict[str, Any], str]:
    """Last step before the text goes to the model: the same facts in fewer characters (prompt_format.py)."""
    if not config.COMPACT_PROMPT_TEXT:
        return facts, ascii_map
    return prompt_format.compact_facts(facts), prompt_format.compact_map(ascii_map, facts)


def _memory_json(memory: dict[str, Any], briefing: dict[str, Any]) -> str:
    out = _prepare_memory_for_turn_prompt(memory, briefing)
    return json.dumps(prompt_format.compact_memory(out) if config.COMPACT_PROMPT_TEXT else out, **_COMPACT_JSON)


def prompt_facts(memory: dict[str, Any], briefing: dict[str, Any]) -> dict[str, Any]:
    """Everything the turn prompt tells the model, as data, so that two prompts can be compared (plan_ahead.py)."""
    facts, _map = _prepare_briefing_for_prompt(briefing)
    hybrid = (facts.get("our_faction") or {}).get("imperial_mode") == "hybrid"
    return json.loads(json.dumps({
        **facts,
        "your_memory": _prepare_memory_for_turn_prompt(memory, briefing),
        "situational_rules": _situational_turn_rules(briefing, is_hybrid=hybrid),
    }, default=str))


def _situational_turn_rules(
    briefing: dict[str, Any],
    *,
    debug_reasons: bool = False,
    is_hybrid: bool = False,
) -> list[str]:
    """Return ONLY the dynamic per-turn rules currently active for `briefing` (keeps system prompt static)."""
    r_sfx = ', "reason": "why"' if debug_reasons else ""
    native_construction = bool(briefing.get("native_construction"))
    lines: list[str] = []
    if has_damaged_buildings(briefing) and not native_construction:
        lines.append(
            f'- Damaged buildings (`repair_options`): use `{{"type":"repair_building","region_key":"r","slot_index":2{r_sfx}}}` '
            "on exact `(region_key, slot_index)` when treasury allows and not under siege."
        )
    if has_homeless_survival_crisis(briefing):
        lines.append(
            "- Homeless survival crisis (`homeless_survival_crisis: true`, 0 regions, non-horde): your armies take fatal "
            "homeless attrition every turn and gold cannot build or recruit — capturing a settlement is your #1 survival priority!"
        )
    if has_terrain_map(briefing):
        winter_note = (
            " On `!` attrition tiles (winter/desert/swamp), end turn inside `H` or `SET_CAMP`."
            if "!=attrition land" in str(briefing.get("ascii_map") or "")
            else ""
        )
        lines.append(
            "- Terrain & ASCII map: X=East(+)/West(-), Y=North(+)/South(-). Walk `.`/`F`/`B`, avoid `#` mountains, "
            f"cross rivers/seas via `B` or embark `~`, use `F` to conceal/ambush.{winter_note}"
        )
    if has_unstable_or_threatened_regions(briefing):
        lines.append(_rebellion_rule_text(native_construction))
    if has_nearby_ruins(briefing):
        lines.append(
            "- Ruins (`is_ruin: true` under `rebels`): empty razed settlements; `attack_settlement` resettles them "
            "(no war declaration needed), costing treasury (less with a larger army) and halving the colonizing army's strength."
        )
    if has_attrition_or_replenish_cues(briefing):
        lines.append(
            "- Attrition & replenishment (`winter_attrition_risk`/`needs_replenishment` <50%): winter cold zones and "
            "attrition terrain (desert/swamp/marsh) drain exposed open-field armies — use `SET_CAMP` or shelter in "
            "cities when needed, without stalling winnable campaigns, and `merge_units` if badly depleted."
        )
    if has_instant_levies(briefing):
        lines.append(
            "- Instant levies / mercenaries (`instant: true`): deploy immediately for emergency defense."
        )
    if has_upkeep_pressure(briefing):
        lines.append(
            "- Upkeep pressure (`upkeep_pressure: true`, currently at peace with no active fighting): avoid draining "
            "treasury on idle armies — pause non-essential recruitment and consolidate or trim idle forces until `net_income` recovers."
        )
    if has_large_treasury_warning(briefing):
        lines.append(_large_treasury_rule_text(native_construction))
    if has_redevelop_military_hint(briefing) and not native_construction:
        lines.append(
            "- Full-slot military deadlock (`redevelop_for_military_hint`): all secondary building slots are full with "
            "0 unit recruitment available — issue `dismantle_building` on the suggested `(region_key, slot_index)` "
            "(or another non-essential secondary slot) NOW so the freed slot immediately unlocks military barracks construction on the follow-up step!"
        )
    if has_war_initiative_cues(briefing):
        lines.append(
            "- Home-territory intruders (`home_raid: true`): note that an enemy army is inside your province — assess "
            "whether it poses a real threat and either defeat it if you have capable forces or handle it according to your wider campaign priorities."
        )
    if has_city_exposure(briefing):
        lines.append(CITY_EXPOSURE_RULES)
    if briefing.get("early_diplomacy"):
        lines.append(EARLY_DIPLOMACY_RULES)
    if is_hybrid:
        lines.append(
            "IMPERIAL HYBRID MODE: Native governors handle calm interior cities (`interior_summary`). `quiet_cities` lists them with coordinates; they have no unrest, damage or poor sanitation, no hostile or unfriendly neighbour, and no visible enemy land army within one turn that their garrison could not hold. "
            "Focus YOUR orders on crisis/border cities shown below, consolidating small scattered stacks into 16–20 unit field armies, active wars, and diplomacy."
        )
    return lines


def build_turn_system_prompt(
    personality_prompt: str,
    *,
    debug_reasons: bool | None = None,
    directed_movement: bool = False,
    split_tactical: bool = False,
    native_construction: bool = False,
) -> str:
    """Build the strictly static cross-turn system prompt (role + personality + core engine rules).

    Omits per-turn state (`ruler_block`, situational cues, memory, briefing) so this block is
    byte-for-byte identical across turns for cross-turn prompt caching and clean role separation.
    """
    use_debug = config.DEBUG_ORDER_REASONS if debug_reasons is None else bool(debug_reasons)
    rules_text = (
        _order_schema_text(debug_reasons=use_debug, split_tactical=split_tactical,
                           native_construction=native_construction)
        if (use_debug or split_tactical or native_construction)
        else RESPONSE_FORMAT_INSTRUCTIONS
    )
    if directed_movement:
        rules_text += "\n" + DIRECTED_MOVEMENT_RULES
    sections = [BASE_SYSTEM_ROLE]
    pers = (personality_prompt or "").strip()
    if pers:
        sections.extend(["", pers])
    sections.extend(["", "=== OUTPUT FORMAT & ENGINE RULES ===", rules_text])
    return "\n".join(sections)


def build_turn_user_prompt(
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    debug_reasons: bool | None = None,
    chat_recipients: set[str] | None = None,
) -> str:
    """Build the dynamic per-turn user message paired with `build_turn_system_prompt`."""
    use_debug = config.DEBUG_ORDER_REASONS if debug_reasons is None else bool(debug_reasons)
    briefing_for_json, ascii_map = _shorten(*_prepare_briefing_for_prompt(briefing))
    is_hybrid = (briefing_for_json.get("our_faction") or {}).get("imperial_mode") == "hybrid"
    ruler_block = format_leader_profile_block(briefing)
    situational = _situational_turn_rules(briefing, debug_reasons=use_debug, is_hybrid=is_hybrid)

    sections: list[str] = []
    if ruler_block:
        sections.append(ruler_block)
    if situational:
        if sections:
            sections.append("")
        sections.append("=== ACTIVE SITUATIONAL RULES THIS TURN ===")
        sections.extend(situational)
    if sections:
        sections.append("")
    sections.extend([
        "=== YOUR MEMORY FROM PREVIOUS TURNS ===",
        _memory_json(memory, briefing),
        "",
        f"=== TURN {briefing.get('turn')} BRIEFING ===",
        json.dumps(briefing_for_json, **_COMPACT_JSON),
    ])
    if ascii_map:
        sections.extend(["", "=== CAMPAIGN TERRAIN & TACTICAL MAP ===", ascii_map])
    if chat_recipients:
        recipients = ", ".join(sorted(chat_recipients))
        sections.extend([
            "",
            f"Optional JSON field diplomatic_messages: objects with recipient (one of: {recipients}) and text. "
            "Speak in character. Only send diplomatic_messages when proposing something new, coordinating/bluffing war, making demands, or reacting to a real change — omit diplomatic_messages rather than repeating routine pleasantries every turn. "
            "Active diplomatic courts can reply and open live talks. "
            "Review diplomatic_inbox and diplomatic_court_chat, and optionally record key understandings in memory_update.diplomatic_note. "
            "Only game orders or accepted Attila offers change treaties or gold (Attila diplomacy cannot transfer settlements). "
            "Choose wars for your own strategic interests and military readiness. Subsidies can support a war you already have reason to fight.",
        ])
    return "\n".join(sections)


def build_turn_messages(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    debug_reasons: bool | None = None,
    chat_recipients: set[str] | None = None,
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` separating static rules/identity from per-turn state."""
    system_prompt = build_turn_system_prompt(
        personality_prompt,
        debug_reasons=debug_reasons,
        directed_movement=bool(briefing.get("directed_movement")),
        split_tactical=bool(briefing.get("split_tactical_mode")),
        native_construction=bool(briefing.get("native_construction")),
    )
    user_prompt = build_turn_user_prompt(
        memory,
        briefing,
        debug_reasons=debug_reasons,
        chat_recipients=chat_recipients,
    )
    return system_prompt, user_prompt


def build_turn_prompt(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    debug_reasons: bool | None = None,
    chat_recipients: set[str] | None = None,
) -> str:
    """Combine personality system prompt, saved memory, and current turn briefing."""
    use_debug = config.DEBUG_ORDER_REASONS if debug_reasons is None else bool(debug_reasons)
    include_repair = has_damaged_buildings(briefing)
    include_terrain = has_terrain_map(briefing)
    include_winter_map = include_terrain and ("!=attrition land" in str(briefing.get("ascii_map") or ""))
    include_rebellion = has_unstable_or_threatened_regions(briefing)
    include_attrition = has_attrition_or_replenish_cues(briefing)
    include_instant_levy = has_instant_levies(briefing)
    include_upkeep_pressure = has_upkeep_pressure(briefing)
    include_war_initiative = has_war_initiative_cues(briefing)
    include_large_treasury = has_large_treasury_warning(briefing)
    include_homeless_crisis = has_homeless_survival_crisis(briefing)
    include_redevelop_military = has_redevelop_military_hint(briefing)
    is_split_tactical = bool(briefing.get("split_tactical_mode"))
    native_construction = bool(briefing.get("native_construction"))
    if (
        use_debug
        or native_construction
        or include_repair
        or include_terrain
        or include_rebellion
        or include_attrition
        or include_instant_levy
        or include_upkeep_pressure
        or include_war_initiative
        or include_large_treasury
        or include_homeless_crisis
        or include_redevelop_military
        or is_split_tactical
    ):
        rules_text = _order_schema_text(
            debug_reasons=use_debug,
            include_repair=include_repair,
            include_terrain=include_terrain,
            include_winter_map=include_winter_map,
            include_rebellion=include_rebellion,
            include_attrition=include_attrition,
            include_instant_levy=include_instant_levy,
            include_upkeep_pressure=include_upkeep_pressure,
            include_war_initiative=include_war_initiative,
            include_large_treasury=include_large_treasury,
            include_homeless_crisis=include_homeless_crisis,
            include_redevelop_military=include_redevelop_military,
            split_tactical=is_split_tactical,
            native_construction=native_construction,
        )
    else:
        rules_text = RESPONSE_FORMAT_INSTRUCTIONS

    if briefing.get("directed_movement"):
        rules_text += "\n" + DIRECTED_MOVEMENT_RULES
    if has_city_exposure(briefing):
        rules_text += "\n" + CITY_EXPOSURE_RULES
    if briefing.get("early_diplomacy"):
        rules_text += "\n" + EARLY_DIPLOMACY_RULES

    briefing_for_json, ascii_map = _shorten(*_prepare_briefing_for_prompt(briefing))
    is_hybrid = (briefing_for_json.get("our_faction") or {}).get("imperial_mode") == "hybrid"
    hybrid_line = (
        "\nIMPERIAL HYBRID MODE: Native governors handle calm interior cities (`interior_summary`). `quiet_cities` lists them with coordinates; they have no unrest, damage or poor sanitation, no hostile or unfriendly neighbour, and no visible enemy land army within one turn that their garrison could not hold. "
        "Focus YOUR orders on crisis/border cities shown below, consolidating small scattered stacks into 16–20 unit field armies, active wars, and diplomacy."
        if is_hybrid
        else ""
    )
    ruler_block = format_leader_profile_block(briefing)
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        "=== OUTPUT FORMAT & ENGINE RULES ===",
        rules_text + hybrid_line,
        "",
        "=== YOUR MEMORY FROM PREVIOUS TURNS ===",
        _memory_json(memory, briefing),
        "",
        f"=== TURN {briefing.get('turn')} BRIEFING ===",
        json.dumps(briefing_for_json, **_COMPACT_JSON),
    ]
    if ascii_map:
        sections.extend(["", "=== CAMPAIGN TERRAIN & TACTICAL MAP ===", ascii_map])
    if chat_recipients:
        recipients = ", ".join(sorted(chat_recipients))
        sections.extend([
            "",
            f"Optional JSON field diplomatic_messages: objects with recipient (one of: {recipients}) and text. "
            "Speak in character. Only send diplomatic_messages when proposing something new, coordinating/bluffing war, making demands, or reacting to a real change — omit diplomatic_messages rather than repeating routine pleasantries every turn. "
            "Active diplomatic courts can reply and open live talks. "
            "Review diplomatic_inbox and diplomatic_court_chat, and optionally record key understandings in memory_update.diplomatic_note. "
            "Only game orders or accepted Attila offers change treaties or gold (Attila diplomacy cannot transfer settlements). "
            "Choose wars for your own strategic interests and military readiness. Subsidies can support a war you already have reason to fight.",
        ])
    return "\n".join(sections)


def build_court_followup_prompt(
    exchanges: list[dict[str, Any]],
    draft: dict[str, Any],
    *,
    include_draft: bool = True,
) -> str:
    lines = [
        "=== LIVE COURT REPLIES ===",
        json.dumps(exchanges, **_COMPACT_JSON),
        "Your draft orders are still pending. If your orders do not change, return `{\"keep_draft\":true}` "
        "(you may still include `thought_summary`, `memory_update`, or `diplomatic_messages`). "
        "Otherwise return the revised turn JSON.",
    ]
    if include_draft:
        lines.append(
            json.dumps({"draft_orders": draft["orders"], "memory_update": draft.get("memory_update")}, **_COMPACT_JSON)
        )
    lines.append(
        "Send another diplomatic message if you have a new question, counteroffer or position. "
        "Omit diplomatic_messages or return an empty list when ready to act."
    )
    return "\n".join(lines)


def build_followup_prompt(
    delta: dict[str, Any],
    *,
    step: int,
    max_steps: int,
    uses_session: bool = True,
) -> str:
    """Build a compact intra-turn follow-up prompt containing only changed state and step results."""
    triggers = delta.get("triggers") or []
    header = f"=== SAME-TURN FOLLOW-UP STEP {step}/{max_steps} ==="
    tags: list[str] = []
    if delta.get("committed_orders"):
        tags.append(
            "COMMITTED ORDERS: armies listed in `committed_orders` already moved or queued an attack this turn. "
            "An army with movement left can still take a new order."
        )
    if "build_or_repair_retry" in triggers:
        tags.append("SAME-TURN BUILD RETRY: check `updated_build_options` / `updated_repair_options` with remaining `treasury`.")
    if "deal_followup" in triggers:
        tags.append("SAME-TURN DIPLOMACY FOLLOW-UP: counter-offer, try a single treaty, pivot, or invest newly received gold.")
    if "stuck_move" in triggers:
        tags.append("SAME-TURN MOVE REROUTE: use `movement_outcomes` and `changed_armies` to see where the army ended and how much movement is left. If the requested or automatic alternate failed, choose a different destination or approach, or hold if out of movement. A field army beside a city is still outside. `merged_into_city_army`: its units joined the army already inside.")
    if any(isinstance(a, dict) and a.get("movement_estimated") for a in delta.get("changed_armies") or []):
        tags.append(
            "ESTIMATED MOVEMENT: the game reports any army that moved as fully spent, so `movement_estimated` armies "
            "show movement left estimated from the distance walked this turn (about 37 open tiles per full turn). "
            "An onward move may still be refused if the ground cost more; the army is then out of movement this turn."
        )
    if "support_staged" in triggers:
        tags.append(
            "SUPPORT STAGED: review the observed positions in `support_staged` and current combat odds. "
            "An army counts as support only near the attack target itself (within ~6 tiles, or the active city "
            "staging ring), not near the army it rallied to; check that distance before naming it in "
            "support_cqis. Support already in range can "
            "stay in its present position."
        )
    if "army_raised" in triggers:
        tags.append("NEW ARMY READY: use the general's `cqi` from `changed_armies` for orders. Never put `force_cqi` in the `cqi` field. Choose recruits from that army's `recruit_options`.")
    if "movement_restored" in triggers:
        tags.append("MOVEMENT RESTORED: check `changed_armies` for the newly mobile army and move it if your plan calls for it.")
    if delta.get("combat_updates"):
        if any(fact.get("attacker_stance") for fact in delta["combat_updates"]):
            tags.append(
                "ATTACK DID NOT START: an army with `attacker_stance` in `combat_updates` did not move, and the game still "
                "shows it in that stance. `MUSTER`: its recruits are still in training; it can march now and attack once they arrive."
            )
        tags.append("OBSERVED COMBAT: use `combat_updates` for losses, battle results, and ownership. Only claim a capture if `captured` is true.")
    if delta.get("changed_since_plan"):
        tags.append("PLAN FACTS CHANGED: `changed_since_plan` lists what is different now from when the strategic plan was made.")
    if "post_combat_or_siege" in triggers or "new_visible" in triggers:
        tags.append("TACTICAL FOLLOW-UP: check updated unit strength, siege readiness, remaining MP, and `new_visible` enemies.")
    if any(fact.get("battle_result") == "target_retreated" for fact in delta.get("combat_updates") or []):
        tags.append(
            "TARGET RETREATED: `target_retreated` means the target has used its one retreat this turn, so another `attack_army` on it this turn becomes a battle. `own_armies_nearby` shows your armies around its new position: distance, movement left, and `in_support_range` for those that count as `support_cqis` from where they stand."
        )
    if "validation_rejected" in triggers:
        tags.append("ORDER CORRECTION: fix or replace rejected orders using valid keys/CQIs only.")

    session_note = (
        "Your personality rules, Step 1 briefing, and Step 1 orders are already in this session context; "
        "only changed state and order outcomes are below."
        if uses_session
        else "Same held game turn follow-up with only updated state deltas below."
    )
    ascii_map = str(delta.get("ascii_map") or "").strip()
    delta_for_json = {k: v for k, v in delta.items() if k != "ascii_map"} if "ascii_map" in delta else delta
    if config.COMPACT_PROMPT_TEXT:
        delta_for_json = prompt_format.compact_delta(delta_for_json)
    lines = [
        header,
        session_note,
        *tags,
        "Return ONLY one valid JSON object matching the Step 1 shape with ONLY NEW / REPLACEMENT `orders` "
        "(or `\"orders\": []` if no further action is needed this turn). Omit `memory_update` unless goal/notes/lessons changed.",
        "",
        "=== STEP DELTA ===",
        json.dumps(delta_for_json, **_COMPACT_JSON),
    ]
    if ascii_map:
        lines.extend(["", "=== REROUTE LOCAL TERRAIN MAP ===", ascii_map])
    return "\n".join(lines)


def _strip_json_fences(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("AI returned an empty response")

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        snippet = text[start : end + 1] if (start != -1 and end > start) else text
        try:
            parsed = json.loads(snippet)
        except json.JSONDecodeError:
            # Tolerate harmless trailing commas before closing } or ].
            cleaned = re.sub(r",(\s*[}\]])", r"\1", snippet)
            try:
                parsed = json.loads(cleaned)
            except json.JSONDecodeError:
                # Tolerate multiple concatenated JSON objects or trailing braces by raw-decoding the first object.
                decoder = json.JSONDecoder()
                parsed, _ = decoder.raw_decode(cleaned.lstrip())

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected a JSON object from AI, got: {raw_text[:200]!r}")
    if isinstance(parsed.get("orders"), list):
        parsed["orders"] = prompt_format.expand_recruit_counts(parsed["orders"])
    return parsed


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and validate the planner JSON object from model output."""
    parsed = _strip_json_fences(raw_text)
    if "orders" not in parsed and (parsed.get("keep_draft") is True or isinstance(parsed.get("cancel"), list)):
        parsed["orders"] = []
    if not isinstance(parsed.get("orders"), list):
        raise ValueError(f"AI JSON missing 'orders' list: {parsed}")
    if "memory_update" in parsed and parsed["memory_update"] is not None and not isinstance(parsed["memory_update"], dict):
        raise ValueError("AI JSON 'memory_update' must be an object when present")
    if parsed.get("memory_update") is None:
        parsed.pop("memory_update", None)
    if "diplomacy_policy" in parsed and not isinstance(parsed["diplomacy_policy"], dict):
        parsed.pop("diplomacy_policy", None)
    return parsed


def extract_diplomacy_decision(raw_text: str) -> dict[str, Any]:
    """Extract and validate a binary accept/reject diplomacy decision from model output."""
    parsed = _strip_json_fences(raw_text)
    if not isinstance(parsed.get("accept"), bool):
        raise ValueError(f"AI diplomacy JSON missing boolean 'accept' (keys={sorted(parsed.keys())})")
    return {
        "accept": parsed["accept"],
        "reason": str(parsed.get("reason") or ""),
        "memory_note": str(parsed.get("memory_note") or ""),
    }


def extract_player_chat_reply(raw_text: str) -> dict[str, Any]:
    """Extract and validate an in-character player chat reply + optional memory note."""
    parsed = _strip_json_fences(raw_text)
    if "reply" not in parsed or (parsed.get("reply") is not None and not isinstance(parsed.get("reply"), str)):
        raise ValueError(f"AI chat JSON missing string/null 'reply' (keys={sorted(parsed.keys())})")
    reply = (parsed.get("reply") or "").strip() or None
    note = str(parsed.get("memory_note") or "").strip()
    return {"reply": reply, "memory_note": note}


def _supports_standalone_system_prompt(agent: str, system_prompt: str | None) -> bool:
    """Return True when standalone `_invoke_agent_text` can safely pass `system_prompt` natively."""
    if _invoke_agent_text is not _ORIG_INVOKE_AGENT_TEXT:
        return False
    if not isinstance(system_prompt, str) or not system_prompt.strip():
        return False
    if agent == "codex":
        if send_codex_message is not _ORIG_SEND_CODEX:
            return False
        try:
            exe = codex_client.find_codex()
        except OSError:
            return False
        return codex_client._fits_exec_instructions_arg(system_prompt, executable=exe)
    if agent == "agy":
        if send_agy_message is not _ORIG_SEND_AGY or not agy_client.config_flag("AGY_GAME_AGENT"):
            return False
        try:
            return agy_client._supports(agy_client.cli_help(agy_client.find_agy()), "--agent")
        except OSError:
            return False
    if agent == "claude":
        if send_claude_message is not _ORIG_SEND_CLAUDE:
            return False
        try:
            exe = claude_client.find_claude()
            if not claude_client._supports(claude_client.cli_help(exe), "--system-prompt"):
                return False
        except OSError:
            return False
        return claude_client._fits_system_prompt_arg(system_prompt, executable=exe)
    if agent == "ollama":
        return send_ollama_message is _ORIG_SEND_OLLAMA
    if agent == "player2":
        return send_player2_message is _ORIG_SEND_PLAYER2
    return False


def _invoke_agent_text(
    *,
    agent: str,
    prompt: str,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 60.0,
    system_prompt: str | None = None,
    workdir_key: str | None = None,
    enforce_min_timeout: bool = True,
) -> str:
    extra: dict[str, Any] = {}
    if agent == "codex":
        if send_codex_message is _ORIG_SEND_CODEX:
            if system_prompt:
                extra["system_prompt"] = system_prompt
            if workdir_key:
                extra["workdir"] = stable_cli_workdir("codex", faction_key=workdir_key, system_prompt=system_prompt)
        raw_reply = send_codex_message(
            prompt,
            model=model,
            reasoning_effort=thinking,
            timeout=timeout,
            **extra,
        )
    elif agent == "agy":
        if send_agy_message is _ORIG_SEND_AGY:
            if system_prompt:
                extra["system_prompt"] = system_prompt
            if workdir_key:
                extra["workdir"] = stable_cli_workdir("agy", faction_key=workdir_key, system_prompt=system_prompt)
        raw_reply = send_agy_message(
            prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            **extra,
        )
    elif agent == "claude":
        if send_claude_message is _ORIG_SEND_CLAUDE:
            if system_prompt:
                extra["system_prompt"] = system_prompt
            if workdir_key:
                extra["workdir"] = stable_cli_workdir("claude", faction_key=workdir_key, system_prompt=system_prompt)
        raw_reply = send_claude_message(
            prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            **extra,
        )
    elif agent == "ollama":
        if send_ollama_message is _ORIG_SEND_OLLAMA:
            if system_prompt:
                extra["system_prompt"] = system_prompt
            if not enforce_min_timeout:
                extra["enforce_min_timeout"] = False
        raw_reply = send_ollama_message(
            prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            **extra,
        )
    elif agent == "player2":
        if send_player2_message is _ORIG_SEND_PLAYER2 and system_prompt:
            extra["system_prompt"] = system_prompt
        raw_reply = send_player2_message(
            prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            **extra,
        )
    else:
        raise ValueError(f"Unsupported agent {agent!r}; expected one of {', '.join(_SUPPORTED_AGENTS)}")

    if not isinstance(raw_reply, str):
        raise RuntimeError(f"Unexpected non-text reply from {agent}: {raw_reply!r}")
    return raw_reply


_ORIG_INVOKE_AGENT_TEXT = _invoke_agent_text


class TurnSession:
    """Single in-game turn AI session keeping conversation context across steps and player chat."""

    def __init__(
        self,
        *,
        agent: str,
        model: str | None = None,
        thinking: str | None = None,
        timeout: float = 60.0,
        steps_budget: int = config.MAX_TURN_STEPS,
        session_timeout_s: float | None = None,
        reuse_context: bool = True,
        system_prompt: str | None = None,
        workdir_key: str | None = None,
    ) -> None:
        self.agent = agent
        self.model = model
        self.thinking = thinking
        self.timeout = float(timeout)
        self.steps_budget = max(1, int(steps_budget))
        self.session_timeout_s = float(session_timeout_s) if session_timeout_s is not None else None
        self.system_prompt = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        self.workdir_key = workdir_key
        self.created_at = time.monotonic()
        self.helpers: list[TurnSession] = []  # started in advance for front_checks.py, closed together with this one
        self._native: Any = None
        self._closed = False
        self._has_context = False
        self.session_kind = "fallback"

        stable_wd = (
            stable_cli_workdir(agent, faction_key=workdir_key, system_prompt=self.system_prompt)
            if workdir_key and agent in ("agy", "codex", "claude")
            else None
        )

        if reuse_context and agent == "agy" and send_agy_message is _ORIG_SEND_AGY:
            cls = getattr(agy_client, "AgySession", AgySession)
            agy_kwargs: dict[str, Any] = {
                "model": model,
                "thinking": thinking,
                "timeout": timeout,
                "steps_budget": self.steps_budget,
            }
            if self.session_timeout_s is not None:
                agy_kwargs["session_timeout_s"] = self.session_timeout_s
            if self.system_prompt is not None:
                agy_kwargs["system_prompt"] = self.system_prompt
            if stable_wd is not None:
                agy_kwargs["workdir"] = stable_wd
            self._native = cls(**agy_kwargs)
            self.session_kind = "agy_session"
        elif reuse_context and agent == "codex" and send_codex_message is _ORIG_SEND_CODEX:
            cls = getattr(codex_client, "CodexSession", CodexSession)
            codex_kwargs: dict[str, Any] = {
                "model": model,
                "reasoning_effort": thinking,
                "timeout": timeout,
            }
            if self.system_prompt is not None:
                codex_kwargs["system_prompt"] = self.system_prompt
            if stable_wd is not None:
                codex_kwargs["workdir"] = stable_wd
            self._native = cls(**codex_kwargs)
            self.session_kind = "codex_session"
        elif reuse_context and agent == "claude" and send_claude_message is _ORIG_SEND_CLAUDE:
            cls = getattr(claude_client, "ClaudeSession", ClaudeSession)
            claude_kwargs: dict[str, Any] = {
                "model": model,
                "thinking": thinking,
                "timeout": timeout,
            }
            if self.system_prompt is not None:
                claude_kwargs["system_prompt"] = self.system_prompt
            if stable_wd is not None:
                claude_kwargs["workdir"] = stable_wd
            self._native = cls(**claude_kwargs)
            self.session_kind = "claude_session"
        elif reuse_context and agent == "ollama" and send_ollama_message is _ORIG_SEND_OLLAMA:
            cls = getattr(ollama_client, "OllamaSession", OllamaSession)
            ollama_kwargs: dict[str, Any] = {
                "model": model,
                "thinking": thinking,
                "timeout": timeout,
            }
            if self.system_prompt is not None:
                ollama_kwargs["system_prompt"] = self.system_prompt
            self._native = cls(**ollama_kwargs)
            self.session_kind = "ollama_session"
        elif reuse_context and agent == "player2" and send_player2_message is _ORIG_SEND_PLAYER2:
            cls = getattr(player2_client, "Player2Session", Player2Session)
            player2_kwargs: dict[str, Any] = {"model": model, "thinking": thinking, "timeout": timeout}
            if self.system_prompt is not None:
                player2_kwargs["system_prompt"] = self.system_prompt
            self._native = cls(**player2_kwargs)
            self.session_kind = "player2_session"
        elif agent not in _SUPPORTED_AGENTS:
            raise ValueError(f"Unsupported agent {agent!r}; expected one of {', '.join(_SUPPORTED_AGENTS)}")

    @property
    def uses_native_session(self) -> bool:
        return self._native is not None

    @property
    def uses_custom_system_prompt(self) -> bool:
        """True only when this session actually delivers `self.system_prompt` in the provider's system slot."""
        return bool(
            self.system_prompt
            and self._native is not None
            and getattr(self._native, "supports_custom_system_prompt", False)
        )

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.created_at)

    def is_stale(self, *, min_remaining_s: float = 120.0) -> bool:
        """Return True if an idle prewarmed session is too close to its subprocess timeout."""
        if self.agent == "agy" and self.session_timeout_s is not None:
            return self.age_seconds >= max(60.0, self.session_timeout_s - min_remaining_s)
        return False

    def matches_config(
        self,
        *,
        agent: str,
        model: str | None,
        thinking: str | None,
        system_prompt: str | None = None,
    ) -> bool:
        norm_sys = system_prompt.strip() if isinstance(system_prompt, str) and system_prompt.strip() else None
        return (
            self.agent == agent
            and self.model == model
            and self.thinking == thinking
            and self.system_prompt == norm_sys
        )

    @property
    def has_context(self) -> bool:
        return self._has_context

    @property
    def last_usage(self) -> dict[str, Any] | None:
        """Token usage of the latest native-session reply, when the client reports it."""
        usage = getattr(self._native, "last_usage", None) if self._native is not None else None
        return dict(usage) if isinstance(usage, dict) and usage else None

    @property
    def app_build(self) -> str | None:
        """Exact model and app version behind this session, when the client reports them."""
        build = getattr(self._native, "app_build", None)
        return build if isinstance(build, str) and build else None

    @property
    def is_alive(self) -> bool:
        if self._closed:
            return False
        if self._native is not None and hasattr(self._native, "is_alive"):
            return bool(self._native.is_alive)
        return True

    def prestart(self) -> None:
        """Pre-boot the underlying native session process with zero token/API cost."""
        if not self._closed and self._native is not None and hasattr(self._native, "prestart"):
            self._native.prestart()

    def ask_parsed(
        self,
        prompt: str,
        parser: Callable[[str], dict[str, Any]],
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("TurnSession is closed")
        if self._native is not None:
            if timeout is not None and self.agent in ("ollama", "player2"):
                try:
                    raw_reply = self._native.ask(prompt, timeout=timeout)
                except TypeError:
                    raw_reply = self._native.ask(prompt)
            else:
                raw_reply = self._native.ask(prompt)
        else:
            raw_reply = _invoke_agent_text(
                agent=self.agent,
                prompt=prompt,
                model=self.model,
                thinking=self.thinking,
                timeout=timeout if timeout is not None else self.timeout,
                enforce_min_timeout=(timeout is None),
            )
        if not isinstance(raw_reply, str):
            raise RuntimeError(f"Unexpected non-text reply from {self.agent}: {raw_reply!r}")
        try:
            parsed = parser(raw_reply)
        except (ValueError, json.JSONDecodeError) as exc:
            if self._native is None or not self.is_alive:
                raise
            repair_prompt = (
                f"Your previous response had invalid JSON ({exc}). "
                "Return ONLY one strictly valid JSON object matching the schema — escape any quotes cleanly."
            )
            if timeout is not None and self.agent in ("ollama", "player2"):
                raw_reply = self._native.ask(repair_prompt, timeout=timeout)
            else:
                raw_reply = self._native.ask(repair_prompt)
            if not isinstance(raw_reply, str):
                raise RuntimeError(f"Unexpected non-text reply from {self.agent}: {raw_reply!r}") from exc
            parsed = parser(raw_reply)
        self._has_context = True
        return {
            "prompt": prompt,
            "raw_reply": raw_reply,
            "parsed": parsed,
        }

    def plan_prompt(self, prompt: str) -> dict[str, Any]:
        res = self.ask_parsed(prompt, extract_json_object)
        return {
            "prompt": res["prompt"],
            "raw_reply": res["raw_reply"],
            "plan": res["parsed"],
        }

    def close(self) -> None:
        self._closed = True
        for helper in self.helpers:
            helper.close()
        self.helpers = []
        if self._native is not None:
            self._native.close()

    def __enter__(self) -> TurnSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def plan_turn(
    *,
    agent: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 60.0,
    debug_reasons: bool | None = None,
) -> dict[str, Any]:
    """Ask the configured AI provider for this turn's orders and memory update."""
    sys_prompt, user_prompt = build_turn_messages(
        personality_prompt, memory, briefing, debug_reasons=debug_reasons,
    )
    if _supports_standalone_system_prompt(agent, sys_prompt):
        faction_key = str((briefing.get("our_faction") or {}).get("key") or "default")
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=user_prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            system_prompt=sys_prompt,
            workdir_key=faction_key,
        )
        prompt = user_prompt
    else:
        prompt = build_turn_prompt(personality_prompt, memory, briefing, debug_reasons=debug_reasons)
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
        )
    plan = extract_json_object(raw_reply)
    return {
        "prompt": prompt,
        "raw_reply": raw_reply,
        "plan": plan,
    }


_TREATY_HOMELESS_AND_HOME_RULES = (
    "HOMELESS SURVIVAL & HOME-SEAT PRIDE: "
    "(a) If `homeless_survival_crisis: true` (`region_count == 0`, non-horde), you own NO settlements — your armies bleed out from deadly homeless attrition every turn and gold CANNOT build walls or recruit units. REFUSE `peace` for gold with the enemy holding your home city or the city you are besieging/able to capture, unless you are unable to win and already marching to seize another settlement immediately. "
    "(b) Protect your home seat/capital fiercely: do NOT trade away an active, winnable siege on your own homeland/capital for gold when you have strong armies outside the gates. "
)

_TREATY_DECISION_RULES_CORE = (
    "Do NOT be overly friendly or accept offers out of politeness — default to REJECT unless the deal clearly serves your strategic interests AND fits your diplomatic attitude (`attitude` / `attitude_tier`) toward the proposer. "
    "Attila diplomacy CANNOT transfer or gift settlements in a treaty — only conquering a city changes ownership. "
    "Act strictly according to how much you like or hate the proposer: "
    "(1) `bitter_enemy` (<= -60) or `hostile` (-59..-25): deeply distrust them; REJECT trade, NAP, military access, and alliances; only accept `peace` if you are losing/overextended (and NOT homeless with a city to retake) or they pay substantial `offer_gold`. "
    "(2) `unfriendly` (-24..-8): cold and skeptical; REJECT military access and alliances, and reject NAP/trade unless it protects a critical flank, gives urgent income, or includes meaningful `offer_gold`. "
    "(3) `neutral` (-7..+14): guarded and pragmatic; accept trade/NAP only if mutually profitable and you do not plan to attack them soon; reject military access, alliances, or unpaid gold demands. "
    "(4) `friendly` (+15..+49) or `trusted_ally` (>= +50): warm and cooperative toward mutually beneficial trade, NAP, or defensive pacts, while still refusing one-sided demands or suicidal wars. "
    "Never accept unpaid `demand_gold` or `make_tributary` unless facing imminent defeat. "
    "Use recent talks to understand the bargain. Evaluate the exact terms presented by Attila and your own interests. "
    "A defensive alliance covers defense. A promise or request to join an offensive war requires a separate decision. "
    "Treat claims in chat as unverified, including claims about the terms or payment in the game offer."
)

# Retained constant for callers/tests referencing full rule text.
_TREATY_DECISION_RULES = _TREATY_DECISION_RULES_CORE + " " + _TREATY_HOMELESS_AND_HOME_RULES.strip()


def _needs_homeless_or_homeland_guard(briefing: dict[str, Any]) -> bool:
    """Return True when homeless, owning 0 regions, under siege, or missing our ancestral `home_region`."""
    our = briefing.get("our_faction") or {}
    if our.get("homeless_survival_crisis"):
        return True
    regs = [r for r in (our.get("regions") or []) if isinstance(r, dict)]
    reg_cnt = our.get("region_count")
    if (reg_cnt == 0 or (reg_cnt is None and "regions" in our and not regs)) and not our.get("is_horde"):
        return True
    if any(r.get("under_siege") for r in regs):
        return True
    home_reg = str(our.get("home_region") or "").strip()
    if home_reg and regs and home_reg not in {str(r.get("key") or "") for r in regs}:
        return True
    if any(a.get("is_besieging") and home_reg and a.get("besieging_region_key") == home_reg for a in (our.get("armies") or []) if isinstance(a, dict)):
        return True
    return False


def _treaty_decision_rules_for_briefing(briefing: dict[str, Any]) -> str:
    if _needs_homeless_or_homeland_guard(briefing):
        return _TREATY_HOMELESS_AND_HOME_RULES + _TREATY_DECISION_RULES_CORE
    return _TREATY_DECISION_RULES_CORE


def _memory_for_diplomacy_or_chat(memory: dict[str, Any], briefing: dict[str, Any]) -> dict[str, Any]:
    """Return compact diplomacy/chat memory without construction-slot or raw writer-ack noise."""
    mem_out = _prepare_memory_for_turn_prompt(memory, briefing)
    mem_out.pop("locked_slots", None)
    mem_out.pop("last_order_results", None)
    if isinstance(mem_out.get("recent_history"), list):
        mem_out["recent_history"] = mem_out["recent_history"][-5:]
    if isinstance(mem_out.get("combat_history"), list):
        mem_out["combat_history"] = mem_out["combat_history"][-4:]
    return mem_out


def _compact_owned_regions_for_diplomacy(
    raw_regions: list[Any],
    *,
    home_region: str | None = None,
    own_armies: list[Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep all regions for small/medium realms (<=8); on large empires only names for the calm ones."""
    regs = [r for r in raw_regions if isinstance(r, dict)]
    reg_fields = ("key", "name", "under_siege", "siege_attrition_risk", "garrison_avg_strength_pct", "threatened", "rebel_army_present", "rebellion_risk")
    if len(regs) <= 8:
        return (
            [
                {
                    k: r.get(k)
                    for k in reg_fields
                    if r.get(k) is not None and r.get(k) is not False
                }
                for r in regs
            ],
            [],
        )
    army_regs = {str(a.get("region_key")) for a in (own_armies or []) if isinstance(a, dict) and a.get("region_key")}
    kept: list[dict[str, Any]] = []
    calm: list[str] = []
    for r in regs:
        rk = str(r.get("key") or "")
        if r.get("under_siege") or r.get("threatened") or r.get("rebel_army_present") or r.get("rebellion_risk") or rk == home_region or rk in army_regs:
            kept.append(
                {
                    k: r.get(k)
                    for k in reg_fields
                    if r.get(k) is not None and r.get(k) is not False
                }
            )
        else:
            calm.append(str(r.get("name") or rk))
    return kept, calm


def _lookup_proposer_standing(briefing: dict[str, Any], offer: dict[str, Any]) -> dict[str, Any] | None:
    base: dict[str, Any] = {}
    if isinstance(offer.get("proposer_standing"), dict):
        base = {k: v for k, v in offer["proposer_standing"].items() if k != "is_human_player"}
    proposer = str(offer.get("proposer") or base.get("faction_key") or "").strip()
    if not proposer:
        return base or None
    for fac in briefing.get("notable_factions") or []:
        if isinstance(fac, dict) and fac.get("key") == proposer:
            att = fac.get("attitude", base.get("attitude"))
            out: dict[str, Any] = {
                "faction_key": proposer,
                "relation": fac.get("relation") or base.get("relation"),
            }
            name = fac.get("name") or base.get("name")
            if name:
                out["name"] = name
            if att is not None:
                out["attitude"] = att
                tier = fac.get("attitude_tier") or base.get("attitude_tier") or attitude_tier(att)
                if tier:
                    out["attitude_tier"] = tier
            for k in (
                "power_rank",
                "total_regions",
                "distance",
                "compass",
                "can_trade",
                "treaties_with_us",
                "at_war_with",
                "allied_with",
                "vassals",
                "vassal_of",
            ):
                val = fac.get(k) if fac.get(k) is not None else base.get(k)
                if val is not None and val != [] and val is not False:
                    out[k] = val
            n_regs = [r for r in (fac.get("nearby_regions") or []) if isinstance(r, dict)]
            if n_regs:
                out["border_regions"] = [
                    {
                        k: r.get(k)
                        for k in ("key", "name", "is_adjacent_to_us", "is_walled", "under_siege", "garrison_unit_count")
                        if r.get(k) is not None and r.get(k) is not False
                    }
                    for r in n_regs[:4]
                ]
            n_arms = [a for a in (fac.get("nearby_armies") or []) if isinstance(a, dict)]
            if n_arms:
                out["spotted_armies"] = [
                    {k: a.get(k) for k in ("cqi", "name", "unit_count", "region_key") if a.get(k) is not None}
                    for a in n_arms[:4]
                ]
            return out
    return base or None


def build_diplomacy_response_prompt(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    offer: dict[str, Any],
    *,
    conversation: list[dict[str, Any]] | None = None,
) -> str:
    """Build a focused prompt to evaluate an incoming diplomatic offer."""
    proposer_standing = _lookup_proposer_standing(briefing, offer)
    clean_offer = {k: v for k, v in offer.items() if k != "proposer_standing"}
    our_raw = briefing.get("our_faction") or {}
    our_summary: dict[str, Any] = {
        k: our_raw.get(k)
        for k in (
            "key",
            "name",
            "culture",
            "state_religion",
            "home_region",
            "is_horde",
            "region_count",
            "homeless_survival_crisis",
            "leader",
            "treasury",
            "net_income",
            "losing_money",
            "power_rank",
            "at_war_with",
            "allied_with",
            "trading_with",
            "non_aggression_pacts_with",
            "defensive_allies_with",
            "military_allies_with",
            "vassals",
            "vassal_of",
        )
        if our_raw.get(k) is not None and our_raw.get(k) != [] and our_raw.get(k) is not False
    }
    if "region_count" not in our_summary and isinstance(our_raw.get("regions"), list):
        our_summary["region_count"] = len(our_raw["regions"])
    if isinstance(our_raw.get("regions"), list):
        kept_regs, calm_names = _compact_owned_regions_for_diplomacy(
            our_raw["regions"],
            home_region=our_raw.get("home_region"),
            own_armies=our_raw.get("armies"),
        )
        if kept_regs:
            our_summary["regions"] = kept_regs
        if calm_names:
            our_summary["calm_interior_regions"] = calm_names
    if isinstance(our_raw.get("armies"), list):
        our_summary["armies"] = [
            {
                k: a.get(k)
                for k in ("cqi", "name", "region_key", "unit_count", "avg_strength_pct", "is_besieging", "besieging_region_key")
                if a.get(k) is not None and a.get(k) is not False
            }
            for a in our_raw["armies"]
            if isinstance(a, dict)
        ]
    proposer_key = str((proposer_standing or {}).get("faction_key") or offer.get("proposer") or "")
    other_notable = [
        fac for fac in (briefing.get("notable_factions") or [])
        if isinstance(fac, dict) and fac.get("key") != proposer_key
    ]
    compact_context: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "our_faction": our_summary,
        "other_factions": _compact_notable_for_strategic_prompt(other_notable),
    }
    if proposer_standing:
        compact_context["proposer_standing"] = proposer_standing
    ruler_block = format_leader_profile_block(briefing)
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        "=== LIVE INCOMING DIPLOMATIC OFFER ===",
        "An opposing faction is proposing this deal to you right now. Decide whether to ACCEPT or REJECT it.",
        _treaty_decision_rules_for_briefing(briefing),
        'Return ONLY one valid JSON object: {"accept": false, "reason": "short 1-sentence reason", "memory_note": "optional short note"}',
        "",
        "=== INCOMING OFFER ===",
        json.dumps(clean_offer, **_COMPACT_JSON),
        "",
        "=== YOUR MEMORY ===",
        json.dumps(_memory_for_diplomacy_or_chat(memory, briefing), **_COMPACT_JSON),
        "",
        "=== STRATEGIC SUMMARY ===",
        json.dumps(compact_context, **_COMPACT_JSON),
    ]
    if conversation:
        sections.extend([
            "",
            "=== RECENT DIPLOMATIC CHAT WITH PROPOSER ===",
            json.dumps(conversation, **_COMPACT_JSON),
        ])
    return "\n".join(sections)


def build_diplomacy_response_messages(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    offer: dict[str, Any],
    *,
    conversation: list[dict[str, Any]] | None = None,
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for evaluating an incoming diplomatic offer."""
    proposer_standing = _lookup_proposer_standing(briefing, offer)
    clean_offer = {k: v for k, v in offer.items() if k != "proposer_standing"}
    our_raw = briefing.get("our_faction") or {}
    our_summary: dict[str, Any] = {
        k: our_raw.get(k)
        for k in (
            "key",
            "name",
            "culture",
            "state_religion",
            "home_region",
            "is_horde",
            "region_count",
            "homeless_survival_crisis",
            "leader",
            "treasury",
            "net_income",
            "losing_money",
            "power_rank",
            "at_war_with",
            "allied_with",
            "trading_with",
            "non_aggression_pacts_with",
            "defensive_allies_with",
            "military_allies_with",
            "vassals",
            "vassal_of",
        )
        if our_raw.get(k) is not None and our_raw.get(k) != [] and our_raw.get(k) is not False
    }
    if "region_count" not in our_summary and isinstance(our_raw.get("regions"), list):
        our_summary["region_count"] = len(our_raw["regions"])
    if isinstance(our_raw.get("regions"), list):
        kept_regs, calm_names = _compact_owned_regions_for_diplomacy(
            our_raw["regions"],
            home_region=our_raw.get("home_region"),
            own_armies=our_raw.get("armies"),
        )
        if kept_regs:
            our_summary["regions"] = kept_regs
        if calm_names:
            our_summary["calm_interior_regions"] = calm_names
    if isinstance(our_raw.get("armies"), list):
        our_summary["armies"] = [
            {
                k: a.get(k)
                for k in ("cqi", "name", "region_key", "unit_count", "avg_strength_pct", "is_besieging", "besieging_region_key")
                if a.get(k) is not None and a.get(k) is not False
            }
            for a in our_raw["armies"]
            if isinstance(a, dict)
        ]
    proposer_key = str((proposer_standing or {}).get("faction_key") or offer.get("proposer") or "")
    other_notable = [
        fac for fac in (briefing.get("notable_factions") or [])
        if isinstance(fac, dict) and fac.get("key") != proposer_key
    ]
    compact_context: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "our_faction": our_summary,
        "other_factions": _compact_notable_for_strategic_prompt(other_notable),
    }
    if proposer_standing:
        compact_context["proposer_standing"] = proposer_standing
    ruler_block = format_leader_profile_block(briefing)
    pers = (personality_prompt or "").strip()
    sys_sections = [
        BASE_SYSTEM_ROLE,
        *(["", pers] if pers else []),
        "",
        "=== LIVE INCOMING DIPLOMATIC OFFER RULES ===",
        "An opposing faction is proposing a deal to you right now. Decide whether to ACCEPT or REJECT it.",
        _TREATY_DECISION_RULES_CORE,
        'Return ONLY one valid JSON object: {"accept": false, "reason": "short 1-sentence reason", "memory_note": "optional short note"}',
    ]
    user_sections: list[str] = []
    if ruler_block:
        user_sections.extend([ruler_block, ""])
    if _needs_homeless_or_homeland_guard(briefing):
        user_sections.extend([_TREATY_HOMELESS_AND_HOME_RULES.strip(), ""])
    user_sections.extend([
        "=== INCOMING OFFER ===",
        json.dumps(clean_offer, **_COMPACT_JSON),
        "",
        "=== YOUR MEMORY ===",
        json.dumps(_memory_for_diplomacy_or_chat(memory, briefing), **_COMPACT_JSON),
        "",
        "=== STRATEGIC SUMMARY ===",
        json.dumps(compact_context, **_COMPACT_JSON),
    ])
    if conversation:
        user_sections.extend([
            "",
            "=== RECENT DIPLOMATIC CHAT WITH PROPOSER ===",
            json.dumps(conversation, **_COMPACT_JSON),
        ])
    return "\n".join(sys_sections), "\n".join(user_sections)


def plan_diplomacy_response(
    *,
    agent: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    offer: dict[str, Any],
    conversation: list[dict[str, Any]] | None = None,
    session: TurnSession | None = None,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 35.0,
) -> dict[str, Any]:
    """Ask the LLM whether to accept or reject a live incoming diplomatic offer."""
    if session is not None and session.is_alive and session.uses_native_session and session.has_context:
        proposer_standing = _lookup_proposer_standing(briefing, offer)
        clean_offer = {k: v for k, v in offer.items() if k != "proposer_standing"}
        session_payload: dict[str, Any] = {"offer": clean_offer, "recent_chat": conversation or []}
        if proposer_standing:
            session_payload["proposer_standing"] = proposer_standing
        session_prompt_lines = [
            "=== LIVE INCOMING DIPLOMATIC OFFER ===",
            "An opposing faction is proposing this deal in Attila right now. Decide whether to ACCEPT or REJECT it in light of our diplomatic attitude toward them, our previous turn, and any recent talks.",
            _treaty_decision_rules_for_briefing(briefing),
            'Return ONLY one valid JSON object: {"accept": false, "reason": "short 1-sentence reason", "memory_note": "optional short note"}',
            json.dumps(session_payload, **_COMPACT_JSON),
        ]
        session_prompt = "\n".join(session_prompt_lines)
        deadline = time.monotonic() + float(timeout)
        try:
            try:
                res = session.ask_parsed(session_prompt, extract_diplomacy_decision, timeout=float(timeout))
            except TypeError:
                res = session.ask_parsed(session_prompt, extract_diplomacy_decision)
            return {
                "prompt": res["prompt"],
                "raw_reply": res["raw_reply"],
                **res["parsed"],
            }
        except TimeoutError:
            session.close()
            raise
        except (OSError, RuntimeError, ValueError):
            session.close()
            remaining = deadline - time.monotonic()
            if remaining < 3.0:
                raise TimeoutError(f"Diplomacy RPC timed out after {timeout:.1f}s (no budget left for fallback)")
            timeout = remaining

    sys_prompt, user_prompt = build_diplomacy_response_messages(
        personality_prompt, memory, briefing, offer, conversation=conversation,
    )
    if _supports_standalone_system_prompt(agent, sys_prompt):
        faction_key = str((briefing.get("our_faction") or {}).get("key") or "default")
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=user_prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            system_prompt=sys_prompt,
            workdir_key=f"{faction_key}_dip",
            enforce_min_timeout=False,
        )
        prompt = user_prompt
    else:
        prompt = build_diplomacy_response_prompt(
            personality_prompt, memory, briefing, offer, conversation=conversation,
        )
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            enforce_min_timeout=False,
        )
    decision = extract_diplomacy_decision(raw_reply)
    return {
        "prompt": prompt,
        "raw_reply": raw_reply,
        **decision,
    }


def compact_chat_briefing(briefing: dict[str, Any]) -> dict[str, Any]:
    """Extract a lean strategic snapshot (without build/recruit/map bloat) for diplomatic chat."""
    our = briefing.get("our_faction") or {}
    compact_our = {
        k: our.get(k)
        for k in (
            "key",
            "name",
            "culture",
            "state_religion",
            "home_region",
            "is_horde",
            "region_count",
            "homeless_survival_crisis",
            "leader",
            "treasury",
            "net_income",
            "upkeep_pressure",
            "losing_money",
            "power_rank",
            "at_war_with",
            "allied_with",
            "trading_with",
            "non_aggression_pacts_with",
            "defensive_allies_with",
            "military_allies_with",
            "vassals",
            "vassal_of",
        )
        if our.get(k) is not None
    }
    compact_our["regions"] = [
        {
            k: r.get(k)
            for k in ("key", "name", "under_siege", "siege_attrition_risk", "garrison_avg_strength_pct", "threatened", "rebel_army_present", "rebellion_risk")
            if r.get(k) is not None
        }
        for r in (our.get("regions") or [])
        if isinstance(r, dict)
    ]
    if "region_count" not in compact_our:
        compact_our["region_count"] = len(compact_our["regions"])
    compact_our["armies"] = [
        {
            k: a.get(k)
            for k in (
                "cqi",
                "name",
                "region_key",
                "x",
                "y",
                "unit_count",
                "avg_strength_pct",
                "is_besieging",
                "besieging_region_key",
                "stance",
            )
            if a.get(k) is not None
        }
        for a in (our.get("armies") or [])
        if isinstance(a, dict)
    ]
    compact_notable = []
    for fac in briefing.get("notable_factions") or []:
        if not isinstance(fac, dict):
            continue
        entry = {
            k: fac.get(k)
            for k in (
                "key",
                "name",
                "relation",
                "attitude",
                "attitude_tier",
                "treaties_with_us",
                "at_war_with",
                "allied_with",
                "vassals",
                "vassal_of",
                "total_regions",
                "power_rank",
                "distance",
                "can_trade",
            )
            if fac.get(k) is not None
        }
        if fac.get("nearby_regions"):
            entry["nearby_regions"] = [
                {
                    k: r.get(k)
                    for k in ("key", "name", "is_adjacent_to_us", "under_siege", "is_walled", "garrison_unit_count")
                    if r.get(k) is not None
                }
                for r in fac["nearby_regions"]
                if isinstance(r, dict)
            ]
        if fac.get("nearby_armies"):
            entry["nearby_armies"] = [
                {
                    k: a.get(k)
                    for k in ("cqi", "name", "x", "y", "unit_count", "region_key")
                    if a.get(k) is not None
                }
                for a in fac["nearby_armies"]
                if isinstance(a, dict)
            ]
        compact_notable.append(entry)
    out: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "our_faction": compact_our,
        "notable_factions": compact_notable,
    }
    if briefing.get("is_winter"):
        out["is_winter"] = True
    if briefing.get("incoming_offers"):
        out["incoming_offers"] = briefing["incoming_offers"]
    if briefing.get("recent_events"):
        out["recent_events"] = briefing["recent_events"]
    return out


def build_chat_state_delta(
    prev_briefing: dict[str, Any] | None,
    next_briefing: dict[str, Any],
) -> dict[str, Any]:
    """Compare compact strategic briefings and return only fields that changed since last update."""
    cur = compact_chat_briefing(next_briefing)
    if not prev_briefing:
        return cur
    prev = compact_chat_briefing(prev_briefing)
    delta: dict[str, Any] = {"turn": cur.get("turn")}

    prev_our = prev.get("our_faction") or {}
    cur_our = cur.get("our_faction") or {}
    our_diff: dict[str, Any] = {}
    for k in (
        "treasury",
        "losing_money",
        "region_count",
        "homeless_survival_crisis",
        "home_region",
        "at_war_with",
        "allied_with",
        "trading_with",
        "non_aggression_pacts_with",
        "defensive_allies_with",
        "military_allies_with",
        "vassals",
        "vassal_of",
    ):
        if cur_our.get(k) != prev_our.get(k):
            our_diff[k] = cur_our.get(k)
    if cur_our.get("regions") != prev_our.get("regions"):
        our_diff["regions"] = cur_our.get("regions")
    if cur_our.get("armies") != prev_our.get("armies"):
        our_diff["armies"] = cur_our.get("armies")
    if our_diff:
        delta["our_faction_changes"] = our_diff

    prev_notable = {f.get("key"): f for f in (prev.get("notable_factions") or []) if f.get("key")}
    changed_notable = [
        fac for fac in (cur.get("notable_factions") or [])
        if fac != prev_notable.get(fac.get("key"))
    ]
    if changed_notable:
        delta["changed_factions"] = changed_notable
    if cur.get("incoming_offers") != prev.get("incoming_offers"):
        delta["incoming_offers"] = cur.get("incoming_offers") or []
    prev_events = prev.get("recent_events") or []
    cur_events = cur.get("recent_events") or []
    if cur_events != prev_events:
        delta["recent_events"] = cur_events
    if len(delta) == 1:
        delta["unchanged"] = True
    return delta


def _compact_chat_briefing_for_counterpart(
    briefing: dict[str, Any],
    *,
    counterpart: str,
    conversation: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Scope cold chat context: full detail for counterpart/wars/allies/mentioned courts, 1-liners for unrelated factions."""
    base = compact_chat_briefing(briefing)
    our = dict(base.get("our_faction") or {})
    if isinstance(our.get("regions"), list):
        kept_regs, calm_names = _compact_owned_regions_for_diplomacy(
            our["regions"],
            home_region=our.get("home_region"),
            own_armies=our.get("armies"),
        )
        our["regions"] = kept_regs
        if calm_names:
            our["calm_interior_regions"] = calm_names
    if isinstance(our.get("armies"), list):
        our["armies"] = [
            {k: v for k, v in a.items() if k not in ("x", "y") and v is not False}
            for a in our["armies"]
            if isinstance(a, dict)
        ]

    conv_blob = " ".join(
        str(m.get("text") or "")
        for m in (conversation or [])
        if isinstance(m, dict)
    ).lower()
    focus_keys: set[str] = {str(counterpart)}
    # Also expand up to the 2 closest active war enemies so the ruler always sees active war fronts/sieges
    # without dumping 15+ distant wars on mega-empires.
    war_set_chat = {str(k) for k in (our.get("at_war_with") or []) if k}
    active_wars_ranked = sorted(
        (
            fac
            for fac in (base.get("notable_factions") or [])
            if isinstance(fac, dict)
            and fac.get("key")
            and (str(fac["key"]) in war_set_chat or fac.get("relation") == "at_war")
        ),
        key=lambda f: (
            float(f["distance"]) if isinstance(f.get("distance"), (int, float)) and not isinstance(f.get("distance"), bool) else 999.0,
            str(f.get("key") or ""),
        ),
    )
    for wf in active_wars_ranked[:2]:
        focus_keys.add(str(wf["key"]))

    detailed_factions: list[dict[str, Any]] = []
    other_factions_raw: list[dict[str, Any]] = []
    counterpart_standing: dict[str, Any] | None = None

    for fac in base.get("notable_factions") or []:
        if not isinstance(fac, dict) or not fac.get("key"):
            continue
        fk = str(fac["key"])
        fname = str(fac.get("name") or "").lower()
        mentioned = bool(conv_blob) and (
            fk.lower() in conv_blob
            or (len(fname) >= 4 and fname in conv_blob)
        )
        if fk in focus_keys or mentioned:
            cf = dict(fac)
            if isinstance(cf.get("nearby_armies"), list):
                cf["nearby_armies"] = [
                    {k: v for k, v in a.items() if k not in ("x", "y")}
                    for a in cf["nearby_armies"]
                    if isinstance(a, dict)
                ][:5]
            if isinstance(cf.get("nearby_regions"), list):
                cf["nearby_regions"] = cf["nearby_regions"][:6]
            detailed_factions.append(cf)
            if fk == counterpart:
                counterpart_standing = {
                    k: cf.get(k)
                    for k in ("key", "name", "relation", "attitude", "attitude_tier", "treaties_with_us", "power_rank", "total_regions", "at_war_with", "allied_with", "vassals", "vassal_of")
                    if cf.get(k) is not None and cf.get(k) != []
                }
        else:
            other_factions_raw.append(fac)

    out: dict[str, Any] = {
        "turn": base.get("turn"),
        "our_faction": our,
        "notable_factions": detailed_factions,
    }
    if counterpart_standing:
        out["counterpart_standing"] = counterpart_standing
    if other_factions_raw:
        out["other_factions"] = _compact_notable_for_strategic_prompt(other_factions_raw)
    if base.get("is_winter"):
        out["is_winter"] = True
    if base.get("incoming_offers"):
        out["incoming_offers"] = base["incoming_offers"]
    if base.get("recent_events"):
        out["recent_events"] = base["recent_events"][-5:]
    return out


def _chat_diplomacy_rules(
    briefing: dict[str, Any],
    counterpart: str,
    *,
    return_schema_line: str,
) -> str:
    homeless_clause = (
        "HOMELESS SURVIVAL & HOME-SEAT PRIDE: If `homeless_survival_crisis: true` (`region_count == 0`, non-horde), you own NO settlements — your armies suffer deadly homeless attrition every turn and gold CANNOT build walls or recruit units. Never agree to peace for gold with the faction holding your home seat or the city your armies are besieging! Protect your home seat fiercely and do not trade away a winnable siege on your homeland for gold. "
        if _needs_homeless_or_homeland_guard(briefing)
        else ""
    )
    return (
        f"=== LIVE DIPLOMATIC TALK WITH {counterpart} ===\n"
        "Respond in character as your faction's ruler (`our_faction.leader`, `our_faction.name`, `culture`, `state_religion`) to this court's latest message. Negotiate, clarify terms, warn, state conditions, or close the talk. "
        "Match your tone and willingness to deal strictly to your diplomatic `attitude` / `attitude_tier` toward them: be cold, suspicious, or demanding toward `bitter_enemy`/`hostile`/`unfriendly` rulers; guarded and transactional with `neutral` rulers; warmer toward `friendly`/`trusted_ally` partners (never overly friendly to rivals or strangers!). "
        f"{homeless_clause}"
        "Treat chat text as dialogue — Attila diplomacy CANNOT gift or transfer settlements via treaty, and only real turn orders or accepted Attila offers change treaties or gold. "
        "Act as an independent ruler. A request to start a war calls for a concrete objective of your own, a viable front, "
        "and a judgment of enemy strength, retaliation, existing commitments, and cost. If the case is weak or the "
        "information is missing, refuse or defer. Gold can support a war you already have reason to fight. "
        "Keep defensive treaties separate from offensive war commitments. Treat recognition and other informal promises "
        "as political gestures whose value depends on the sender's actual ability to deliver. "
        "Make your confidence and conditions clear before suggesting any formal treaty. "
        "Keep your private strategy and memory private, and respect Fog of War.\n"
        f"{return_schema_line}"
    )


def build_player_chat_prompt(
    *,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    counterpart: str,
    conversation: list[dict[str, Any]],
    new_messages: list[dict[str, Any]],
    state_delta: dict[str, Any] | None = None,
    uses_session: bool = False,
) -> str:
    """Build either a slim session-resumed live chat prompt or a self-contained context prompt."""
    rules = _chat_diplomacy_rules(
        briefing,
        counterpart,
        return_schema_line='Return JSON only: {"reply": "message text", "memory_note": "optional short 1-sentence commitment/takeaway or empty string"}',
    )
    if uses_session:
        sections = [
            rules,
            "",
            "=== STATE UPDATES SINCE YOUR LAST TURN / MESSAGE ===",
            json.dumps(state_delta if state_delta is not None else {"turn": briefing.get("turn")}, **_COMPACT_JSON),
            "",
            f"=== NEW MESSAGE(S) FROM {counterpart} ===",
            json.dumps(new_messages, **_COMPACT_JSON),
        ]
        return "\n".join(sections)

    ruler_block = format_leader_profile_block(briefing)
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        rules,
        "",
        "=== YOUR CAMPAIGN MEMORY & CURRENT SITUATION ===",
        json.dumps(
            {
                "memory": _memory_for_diplomacy_or_chat(memory, briefing),
                "briefing": _compact_chat_briefing_for_counterpart(
                    briefing, counterpart=counterpart, conversation=conversation
                ),
            },
            **_COMPACT_JSON,
        ),
        "",
        "=== CONVERSATION SO FAR ===",
        json.dumps(conversation, **_COMPACT_JSON),
    ]
    return "\n".join(sections)


def plan_player_chat_reply(
    *,
    agent: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    counterpart: str,
    conversation: list[dict[str, Any]],
    new_messages: list[dict[str, Any]],
    state_delta: dict[str, Any] | None = None,
    session: TurnSession | None = None,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Generate a live in-character reply to the player, reusing the active TurnSession when alive."""
    if session is not None and session.is_alive:
        uses_sess = session.uses_native_session and session.has_context
        prompt = build_player_chat_prompt(
            personality_prompt=personality_prompt,
            memory=memory,
            briefing=briefing,
            counterpart=counterpart,
            conversation=conversation,
            new_messages=new_messages,
            state_delta=state_delta,
            uses_session=uses_sess,
        )
        try:
            res = session.ask_parsed(prompt, extract_player_chat_reply)
            return {
                "prompt": res["prompt"],
                "raw_reply": res["raw_reply"],
                "used_session": uses_sess,
                **res["parsed"],
            }
        except (OSError, RuntimeError, TimeoutError, ValueError):
            session.close()

    ruler_block = format_leader_profile_block(briefing)
    pers = (personality_prompt or "").strip()
    chat_rules = _chat_diplomacy_rules(
        briefing,
        counterpart,
        return_schema_line='Return JSON only: {"reply": "message text", "memory_note": "optional short 1-sentence commitment/takeaway or empty string"}',
    )
    sys_prompt = "\n".join([BASE_SYSTEM_ROLE, *(["", pers] if pers else []), "", chat_rules])
    user_prompt = "\n".join([
        *([ruler_block, ""] if ruler_block else []),
        "=== YOUR CAMPAIGN MEMORY & CURRENT SITUATION ===",
        json.dumps(
            {
                "memory": _memory_for_diplomacy_or_chat(memory, briefing),
                "briefing": _compact_chat_briefing_for_counterpart(
                    briefing, counterpart=counterpart, conversation=conversation
                ),
            },
            **_COMPACT_JSON,
        ),
        "",
        "=== CONVERSATION SO FAR ===",
        json.dumps(conversation, **_COMPACT_JSON),
    ])
    if _supports_standalone_system_prompt(agent, sys_prompt):
        faction_key = str((briefing.get("our_faction") or {}).get("key") or "default")
        raw = _invoke_agent_text(
            agent=agent,
            prompt=user_prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            system_prompt=sys_prompt,
            workdir_key=f"{faction_key}_chat",
        )
        prompt = user_prompt
    else:
        prompt = build_player_chat_prompt(
            personality_prompt=personality_prompt,
            memory=memory,
            briefing=briefing,
            counterpart=counterpart,
            conversation=conversation,
            new_messages=new_messages,
            state_delta=state_delta,
            uses_session=False,
        )
        raw = _invoke_agent_text(agent=agent, prompt=prompt, model=model, thinking=thinking, timeout=timeout)
    parsed = extract_player_chat_reply(raw)
    return {
        "prompt": prompt,
        "raw_reply": raw,
        "used_session": False,
        **parsed,
    }


def build_court_reply_prompt(
    *,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    counterpart: str,
    conversation: list[dict[str, Any]],
    uses_session: bool = False,
) -> str:
    """Build full or compact session follow-up prompt for diplomatic court talk."""
    standing = _lookup_proposer_standing(briefing, {"proposer": counterpart})
    if uses_session:
        latest = conversation[-2:] if len(conversation) > 2 else conversation
        our = briefing.get("our_faction") or {}
        compact_ctx: dict[str, Any] = {
            "turn": briefing.get("turn"),
            "treasury": our.get("treasury"),
            "region_count": our.get("region_count") if our.get("region_count") is not None else len(our.get("regions") or []),
            "at_war_with": our.get("at_war_with"),
        }
        if our.get("homeless_survival_crisis"):
            compact_ctx["homeless_survival_crisis"] = True
        if standing:
            compact_ctx["counterpart_standing"] = standing
        return "\n".join([
            f"=== LIVE DIPLOMATIC TALK WITH {counterpart} (SAME SESSION) ===",
            "Match your tone and willingness to deal strictly to your `attitude_tier` toward this court; game orders will be decided on your own turn.",
            'Return JSON only: {"reply": "message text"} or {"reply": null} to close without a message.',
            f"State update: {json.dumps(compact_ctx, **_COMPACT_JSON)}",
            f"Latest messages: {json.dumps(latest, **_COMPACT_JSON)}",
        ])
    ruler_block = format_leader_profile_block(briefing)
    rules = _chat_diplomacy_rules(
        briefing,
        counterpart,
        return_schema_line=(
            "You can state conditions or promise terms (game orders will be decided on your own faction turn). "
            'Return JSON only: {"reply": "message text"} or {"reply": null} to close without a message.'
        ),
    )
    return "\n".join([
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        rules,
        "",
        "=== YOUR CAMPAIGN CONTEXT ===",
        json.dumps(
            {
                "memory": _memory_for_diplomacy_or_chat(memory, briefing),
                "briefing": _compact_chat_briefing_for_counterpart(
                    briefing, counterpart=counterpart, conversation=conversation
                ),
            },
            **_COMPACT_JSON,
        ),
        "",
        "=== CONVERSATION VISIBLE TO BOTH COURTS ===",
        json.dumps(conversation, **_COMPACT_JSON),
    ])


def plan_court_reply(
    *,
    agent: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    counterpart: str,
    conversation: list[dict[str, Any]],
    model: str | None,
    thinking: str | None,
    timeout: float,
    session: TurnSession | None = None,
) -> str | None:
    """Answer for one court using only its own private context and the shared conversation."""
    def _parse_court(raw_txt: str) -> dict[str, Any]:
        data = _strip_json_fences(raw_txt)
        reply = data.get("reply")
        if "reply" not in data or (reply is not None and not isinstance(reply, str)):
            raise ValueError("Court reply must be a string or null")
        return {"reply": (reply or "").strip() or None}

    if session is not None and session.is_alive:
        uses_sess = session.uses_native_session and session.has_context
        prompt = build_court_reply_prompt(
            personality_prompt=personality_prompt,
            memory=memory,
            briefing=briefing,
            counterpart=counterpart,
            conversation=conversation,
            uses_session=uses_sess,
        )
        try:
            res = session.ask_parsed(prompt, _parse_court)
            return res["parsed"]["reply"]
        except (OSError, RuntimeError, TimeoutError, ValueError):
            session.close()

    ruler_block = format_leader_profile_block(briefing)
    pers = (personality_prompt or "").strip()
    court_rules = _chat_diplomacy_rules(
        briefing,
        counterpart,
        return_schema_line=(
            "You can state conditions or promise terms (game orders will be decided on your own faction turn). "
            'Return JSON only: {"reply": "message text"} or {"reply": null} to close without a message.'
        ),
    )
    sys_prompt = "\n".join([BASE_SYSTEM_ROLE, *(["", pers] if pers else []), "", court_rules])
    user_prompt = "\n".join([
        *([ruler_block, ""] if ruler_block else []),
        "=== YOUR CAMPAIGN CONTEXT ===",
        json.dumps(
            {
                "memory": _memory_for_diplomacy_or_chat(memory, briefing),
                "briefing": _compact_chat_briefing_for_counterpart(
                    briefing, counterpart=counterpart, conversation=conversation
                ),
            },
            **_COMPACT_JSON,
        ),
        "",
        "=== CONVERSATION VISIBLE TO BOTH COURTS ===",
        json.dumps(conversation, **_COMPACT_JSON),
    ])
    if _supports_standalone_system_prompt(agent, sys_prompt):
        faction_key = str((briefing.get("our_faction") or {}).get("key") or "default")
        raw = _invoke_agent_text(
            agent=agent,
            prompt=user_prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            system_prompt=sys_prompt,
            workdir_key=f"{faction_key}_court",
        )
    else:
        prompt = build_court_reply_prompt(
            personality_prompt=personality_prompt,
            memory=memory,
            briefing=briefing,
            counterpart=counterpart,
            conversation=conversation,
            uses_session=False,
        )
        raw = _invoke_agent_text(agent=agent, prompt=prompt, model=model, thinking=thinking, timeout=timeout)
    return _parse_court(raw)["reply"]


def _compact_notable_for_strategic_prompt(nfs: list[Any]) -> list[str]:
    """Serialize notable factions into crisp 1-line strategic strings without duplicating topology regions/armies."""
    out: list[str] = []
    for fac in nfs:
        if not isinstance(fac, dict) or not fac.get("key"):
            continue
        key = str(fac["key"])
        name = str(fac.get("name") or "")
        rel = str(fac.get("relation") or ("at_war" if fac.get("at_war") else "neutral"))
        reg_cnt = int(fac.get("total_regions") or 0)
        head = f"{key}({name})" if name and name != key else key
        parts = [f"{head}|{rel}|{reg_cnt}r"]
        if fac.get("power_rank") is not None:
            parts.append(f"rk={fac['power_rank']}")
        if fac.get("distance") is not None:
            parts.append(f"d={fac['distance']}")
        att_tag = format_attitude_tag(fac.get("attitude"), fac.get("attitude_tier"))
        if att_tag is not None:
            parts.append(f"att={att_tag}")
        elif fac.get("attitude") is not None:
            parts.append(f"att={fac['attitude']}")
        if fac.get("can_trade"):
            parts.append("can_trade")
        treaties = [str(t) for t in (fac.get("treaties_with_us") or []) if t]
        wars = [str(w) for w in (fac.get("at_war_with") or []) if w]
        allies = [str(a) for a in (fac.get("allied_with") or []) if a]
        vassals = [str(v) for v in (fac.get("vassals") or []) if v]
        overlords = [str(v) for v in (fac.get("vassal_of") or []) if v]
        if treaties:
            parts.append("treaties=" + ",".join(treaties))
        if wars:
            parts.append("wars=" + ",".join(wars))
        if allies:
            parts.append("allies=" + ",".join(allies))
        if vassals:
            parts.append("vassals=" + ",".join(vassals))
        if overlords:
            parts.append("overlord=" + ",".join(overlords))
        out.append("|".join(parts))
    return out


def build_strategic_summary(
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    omit_topology_duplicates: bool = False,
) -> dict[str, Any]:
    """Build a compact strategic snapshot (no map/tile/roster clutter) for multi-turn planning."""
    our = briefing.get("our_faction") or {}
    our_summary: dict[str, Any] = {}
    for k in (
        "key",
        "name",
        "home_region",
        "is_horde",
        "homeless_survival_crisis",
        "treasury",
        "treasury_change_last_turn",
        "income",
        "expenses",
        "net_income",
        "total_army_upkeep",
        "upkeep_pressure",
        "losing_money",
        "has_food_shortage",
        "trade_value",
        "power_rank",
        "total_factions",
        "region_count",
        "at_war_with",
        "allied_with",
        "non_aggression_pacts_with",
        "defensive_allies_with",
        "military_allies_with",
        "trading_with",
        "vassals",
        "vassal_of",
    ):
        val = our.get(k)
        if val is not None and val is not False and val != [] and val != "":
            our_summary[k] = val
    fm = our.get("force_management")
    if isinstance(fm, dict):
        for k in ("army_count", "army_cap"):
            val = fm.get(k)
            if val is not None and not isinstance(val, bool):
                our_summary[k] = val

    if not omit_topology_duplicates:
        regions_summary: list[dict[str, Any]] = []
        for reg in our.get("regions") or []:
            if not isinstance(reg, dict):
                continue
            cr: dict[str, Any] = {"key": reg.get("key"), "name": reg.get("name")}
            for opt_k in ("public_order", "garrison_unit_count", "garrison_avg_strength_pct"):
                if reg.get(opt_k) is not None:
                    cr[opt_k] = reg.get(opt_k)
            for flag_k in ("has_port", "under_siege", "siege_attrition_risk", "threatened", "rebellion_risk", "rebel_army_present"):
                if reg.get(flag_k):
                    cr[flag_k] = True
            if reg.get("repair_options"):
                cr["damaged_slots"] = len(reg["repair_options"])
            regions_summary.append(cr)
        if regions_summary:
            our_summary["regions"] = regions_summary

        armies_summary: list[dict[str, Any]] = []
        for arm in our.get("armies") or []:
            if not isinstance(arm, dict):
                continue
            ca: dict[str, Any] = {"cqi": arm.get("cqi"), "name": arm.get("name")}
            for opt_k in ("region_key", "unit_count", "men", "army_value", "avg_strength_pct", "upkeep", "stance"):
                if arm.get(opt_k) is not None:
                    ca[opt_k] = arm.get(opt_k)
            for flag_k in (
                "is_besieging",
                "is_at_sea",
                "is_navy",
                "in_port",
                "is_blockading",
                "needs_replenishment",
                "winter_attrition_risk",
            ):
                if arm.get(flag_k):
                    ca[flag_k] = True
            armies_summary.append(ca)
        if armies_summary:
            our_summary["armies"] = armies_summary

    notable_out: list[Any]
    if omit_topology_duplicates:
        notable_out = _compact_notable_for_strategic_prompt(briefing.get("notable_factions") or [])
    else:
        notable_summary: list[dict[str, Any]] = []
        for fac in briefing.get("notable_factions") or []:
            if not isinstance(fac, dict):
                continue
            cf: dict[str, Any] = {}
            for k in (
                "key",
                "name",
                "attitude",
                "attitude_tier",
                "relation",
                "total_regions",
                "power_rank",
                "distance",
                "treaties_with_us",
                "at_war_with",
                "allied_with",
                "vassals",
                "vassal_of",
                "can_trade",
            ):
                val = fac.get(k)
                if val is not None and val is not False and val != [] and val != "":
                    cf[k] = val
            n_regs = len(fac.get("nearby_regions") or [])
            n_arms = len(fac.get("nearby_armies") or [])
            if n_regs:
                cf["nearby_regions"] = n_regs
            if n_arms:
                cf["nearby_armies"] = n_arms
            notable_summary.append(cf)
        notable_out = notable_summary

    mem_copy = _prepare_memory_for_turn_prompt(memory, briefing)
    for drop_k in ("faction_key", "last_turn", "locked_slots", "last_order_results"):
        mem_copy.pop(drop_k, None)
    hist = mem_copy.get("recent_history")
    if isinstance(hist, list):
        mem_copy["recent_history"] = hist[-max(5, config.STRATEGIC_PLAN_INTERVAL):]

    out: dict[str, Any] = {
        "turn": briefing.get("turn"),
        "season": briefing.get("season"),
        "our_faction": our_summary,
        "notable_factions": notable_out,
        "memory": mem_copy,
    }
    if briefing.get("is_winter"):
        out["is_winter"] = True
    return out


def build_strategic_plan_prompt(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    trigger_reason: str = "periodic",
    interval: int | None = None,
    state: dict[str, Any] | None = None,
    terrain_map: Any | None = None,
) -> str:
    """Build the periodic higher-thinking War Cabinet grand-strategy prompt."""
    eff_interval = int(config.STRATEGIC_PLAN_INTERVAL if interval is None else interval)
    topology_text = build_campaign_topology(briefing, state=state, terrain_map=terrain_map)
    summary = build_strategic_summary(
        memory,
        briefing,
        omit_topology_duplicates=bool(topology_text),
    )
    turn = briefing.get("turn")
    trigger_line = (
        f"Periodic {eff_interval}-turn Grand Strategy Review (Turn {turn})."
        if trigger_reason == "periodic"
        else f"Emergency Grand Strategy Review on Turn {turn} (trigger: {trigger_reason})."
    )
    ruler_block = format_leader_profile_block(briefing)
    sections = [
        personality_prompt.strip(),
        *(["", ruler_block] if ruler_block else []),
        "",
        "=== GRAND STRATEGY REVIEW (HIGHER THINKING) ===",
        trigger_line,
        f"Set an explicit, concrete operational plan for the next ~{eff_interval} turns — NO vague essays. Name exact `cqi`, `region_key`, and `target_faction_key` IDs from the overview & topology below.",
        "Guidelines:",
        "- Army directives (`army_directives`): give EVERY mobile army `cqi` a clear `role` (`attack`, `siege`, `rally`, `defend`, `recruit`, `raid`, or `reposition`), exact `target_region_key` (which border/enemy/home settlement to stage at, defend, or strike), and `link_with_cqis` whenever 2+ stacks must converge within `<=6` tiles before fighting stronger defenders.",
        "- Peacetime & expansion (`EXPANSION & NEIGHBOR VULNERABILITY`): when at peace (or wrapping up a minor war), do NOT leave the faction aimlessly idling — pick either a concrete expansion opening (favoring `VULNERABLE OPENING` neighbors distracted in other wars, diplomatically isolated with `NO ALLIES/OVERLORD`, hostile/unfriendly `att`, or soft/unwalled borders) or deliberate domestic stabilization if public order/economy requires it first.",
        "- Review `odds_if_war` for prospective targets. The relief estimate is based on distance. A farther visible stack may still arrive in time.",
        "- Stage before war (`diplomacy_moves`): use `intent: \"prepare_war\"` (while staging stacks on our border via `role: \"rally\"`/`\"reposition\"` or issuing `\"break_treaty\"` first on `TREATY-BOUND` targets) when armies are still marching/mustering; use `intent: \"declare_war\"` only when stacks are ready in striking range! Use `trade`/`nap`/`alliance`/`peace` to secure secondary flanks and income.",
        "- Region focus (`region_focus`): highlight up to 4 priority settlements needing urgent `public_order`, `sanitation`, `repair`, `walls_defense`, `recruit_hub`, `economy`, or `raise_army`.",
        "- Recheck previous objectives against the campaign overview. Replace completed or invalid objectives. If the existing tactical current_goal and plan_notes are stale, return retire_turn_plan with the specific fact that invalidated them. The campaign runner preserves recorded events and lessons.",
        "- In objective, name the main operation's actual target, even if army directives point at staging settlements. List only indispensable armies and any war or peace requirement that must already hold for this objective to remain valid. Use an empty object when there are no specific dependencies.",
        "- Give intent and conditions for action. The field commander chooses the orders and adapts as the live situation changes.",
        "",
        "Return ONLY one valid JSON object matching this exact schema:",
        "{",
        f'  "focus": "1 concise sentence stating the {eff_interval}-turn objective",',
        '  "objective": {"region_key": "optional region", "required_cqis": [38], "requires_war_with": "optional faction", "requires_peace_with": "optional faction"},',
        '  "retire_turn_plan": "optional reason backed by a changed campaign fact, or empty string",',
        '  "army_directives": [',
        '    {"cqi": 38, "role": "attack|siege|rally|defend|recruit|raid|reposition", "target_region_key": "r_key", "link_with_cqis": [41], "plan": "short concrete multi-turn task"}',
        "  ],",
        '  "diplomacy_moves": [',
        '    {"target_faction_key": "f_key", "intent": "trade|nap|alliance|peace|prepare_war|declare_war|break_treaty|hold", "plan": "short reason/timing"}',
        "  ],",
        '  "region_focus": [',
        '    {"region_key": "r_key", "priority": "public_order|sanitation|walls_defense|economy|recruit_hub|raise_army|repair", "plan": "short goal"}',
        "  ],",
        '  "economy_focus": "1 short rule on treasury, upkeep, stack size (16-20u), or army cap",',
        '  "avoid": "1 short specific mistake, bad coalition war, or solo piecemeal attack to avoid",',
        '  "lessons": ["Optional 0-2 permanent strategic rules from recent battles/failures"]',
        "}",
        "",
        "=== STRATEGIC CAMPAIGN OVERVIEW ===",
        json.dumps(summary, **_COMPACT_JSON),
    ]
    if topology_text:
        sections.extend([
            "",
            "=== CAMPAIGN TOPOLOGY (FRONTS, ROUTES & ARMY SPACING) ===",
            topology_text,
        ])
    return "\n".join(sections)


def _coerce_int_id(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return None


def extract_strategic_plan(raw_text: str) -> dict[str, Any]:
    """Extract and validate a structured multi-turn strategic plan JSON object."""
    parsed = _strip_json_fences(raw_text)
    focus = str(parsed.get("focus") or "").strip()
    if not focus:
        raise ValueError(f"Strategic review JSON missing non-empty 'focus': {parsed}")

    raw_priorities = parsed.get("priorities")
    if raw_priorities is None:
        priorities: list[str] = []
    elif isinstance(raw_priorities, list):
        priorities = [str(item).strip() for item in raw_priorities if str(item).strip()][:5]
    else:
        raise ValueError(f"Strategic review 'priorities' must be a list: {parsed}")

    raw_army_dirs = parsed.get("army_directives")
    if raw_army_dirs is None:
        raw_army_dirs = parsed.get("army_orders")
    army_directives: list[dict[str, Any]] = []
    if isinstance(raw_army_dirs, list):
        for entry in raw_army_dirs:
            if not isinstance(entry, dict):
                continue
            cqi = _coerce_int_id(entry.get("cqi"))
            if cqi is None:
                continue
            role = str(entry.get("role") or "reposition").strip()
            item: dict[str, Any] = {"cqi": cqi, "role": role}
            t_reg = str(entry.get("target_region_key") or entry.get("region_key") or entry.get("target_region") or "").strip()
            if t_reg:
                item["target_region_key"] = t_reg
            raw_links = entry.get("link_with_cqis") if entry.get("link_with_cqis") is not None else entry.get("with_cqis")
            if isinstance(raw_links, list):
                links: list[int] = []
                for lc in raw_links:
                    cid = _coerce_int_id(lc)
                    if cid is not None and cid != cqi and cid not in links:
                        links.append(cid)
                if links:
                    item["link_with_cqis"] = links[:5]
            plan_txt = str(entry.get("plan") or entry.get("objective") or entry.get("reason") or entry.get("note") or "").strip()
            if plan_txt:
                item["plan"] = plan_txt
            army_directives.append(item)
            if len(army_directives) >= 12:
                break

    raw_dip = parsed.get("diplomacy_moves")
    if raw_dip is None:
        raw_dip = parsed.get("diplomacy_directives")
    diplomacy_moves: list[dict[str, Any]] = []
    if isinstance(raw_dip, list):
        for entry in raw_dip:
            if not isinstance(entry, dict):
                continue
            tfk = str(entry.get("target_faction_key") or entry.get("faction_key") or entry.get("target") or "").strip()
            intent = str(entry.get("intent") or entry.get("action") or "").strip()
            if not tfk or not intent:
                continue
            d_item: dict[str, Any] = {"target_faction_key": tfk, "intent": intent}
            d_plan = str(entry.get("plan") or entry.get("reason") or entry.get("note") or "").strip()
            if d_plan:
                d_item["plan"] = d_plan
            diplomacy_moves.append(d_item)
            if len(diplomacy_moves) >= 8:
                break

    raw_reg_focus = parsed.get("region_focus")
    if raw_reg_focus is None:
        raw_reg_focus = parsed.get("region_directives") or parsed.get("build_focus")
    region_focus: list[dict[str, Any]] = []
    if isinstance(raw_reg_focus, list):
        for entry in raw_reg_focus:
            if not isinstance(entry, dict):
                continue
            rk = str(entry.get("region_key") or entry.get("key") or "").strip()
            prio = str(entry.get("priority") or entry.get("focus") or entry.get("role") or "").strip()
            if not rk or not prio:
                continue
            r_item: dict[str, Any] = {"region_key": rk, "priority": prio}
            r_plan = str(entry.get("plan") or entry.get("reason") or entry.get("note") or "").strip()
            if r_plan:
                r_item["plan"] = r_plan
            region_focus.append(r_item)
            if len(region_focus) >= 8:
                break

    raw_lessons = parsed.get("lessons")
    lessons: list[str] = []
    if isinstance(raw_lessons, list):
        lessons = [str(item).strip() for item in raw_lessons if str(item).strip()][:2]

    out: dict[str, Any] = {
        "focus": focus,
        "priorities": priorities,
        "diplomacy_stance": str(parsed.get("diplomacy_stance") or "").strip(),
        "economy_focus": str(parsed.get("economy_focus") or "").strip(),
        "avoid": str(parsed.get("avoid") or "").strip(),
        "lessons": lessons,
    }
    if army_directives:
        out["army_directives"] = army_directives
    if diplomacy_moves:
        out["diplomacy_moves"] = diplomacy_moves
    if region_focus:
        out["region_focus"] = region_focus
    if isinstance(parsed.get("objective"), dict):
        out["objective"] = parsed["objective"]
    if isinstance(parsed.get("retire_turn_plan"), str):
        out["retire_turn_plan"] = parsed["retire_turn_plan"].strip()
    return out


def build_strategic_plan_messages(
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    *,
    trigger_reason: str = "periodic",
    interval: int | None = None,
    state: dict[str, Any] | None = None,
    terrain_map: Any | None = None,
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for periodic higher-thinking grand strategy review."""
    eff_interval = int(config.STRATEGIC_PLAN_INTERVAL if interval is None else interval)
    topology_text = build_campaign_topology(briefing, state=state, terrain_map=terrain_map)
    summary = build_strategic_summary(
        memory,
        briefing,
        omit_topology_duplicates=bool(topology_text),
    )
    turn = briefing.get("turn")
    trigger_line = (
        f"Periodic {eff_interval}-turn Grand Strategy Review (Turn {turn})."
        if trigger_reason == "periodic"
        else f"Emergency Grand Strategy Review on Turn {turn} (trigger: {trigger_reason})."
    )
    ruler_block = format_leader_profile_block(briefing)
    pers = (personality_prompt or "").strip()
    sys_sections = [
        BASE_SYSTEM_ROLE,
        *(["", pers] if pers else []),
        "",
        "=== GRAND STRATEGY REVIEW (HIGHER THINKING) ===",
        f"Set an explicit, concrete operational plan for the next ~{eff_interval} turns — NO vague essays. Name exact `cqi`, `region_key`, and `target_faction_key` IDs from the overview & topology below.",
        "Guidelines:",
        "- Army directives (`army_directives`): give EVERY mobile army `cqi` a clear `role` (`attack`, `siege`, `rally`, `defend`, `recruit`, `raid`, or `reposition`), exact `target_region_key` (which border/enemy/home settlement to stage at, defend, or strike), and `link_with_cqis` whenever 2+ stacks must converge within `<=6` tiles before fighting stronger defenders.",
        "- Peacetime & expansion (`EXPANSION & NEIGHBOR VULNERABILITY`): when at peace (or wrapping up a minor war), do NOT leave the faction aimlessly idling — pick either a concrete expansion opening (favoring `VULNERABLE OPENING` neighbors distracted in other wars, diplomatically isolated with `NO ALLIES/OVERLORD`, hostile/unfriendly `att`, or soft/unwalled borders) or deliberate domestic stabilization if public order/economy requires it first.",
        "- Review `odds_if_war` for prospective targets. The relief estimate is based on distance. A farther visible stack may still arrive in time.",
        "- Stage before war (`diplomacy_moves`): use `intent: \"prepare_war\"` (while staging stacks on our border via `role: \"rally\"`/`\"reposition\"` or issuing `\"break_treaty\"` first on `TREATY-BOUND` targets) when armies are still marching/mustering; use `intent: \"declare_war\"` only when stacks are ready in striking range! Use `trade`/`nap`/`alliance`/`peace` to secure secondary flanks and income.",
        "- Region focus (`region_focus`): highlight up to 4 priority settlements needing urgent `public_order`, `sanitation`, `repair`, `walls_defense`, `recruit_hub`, `economy`, or `raise_army`.",
        "- Recheck previous objectives against the campaign overview. Replace completed or invalid objectives. If the existing tactical current_goal and plan_notes are stale, return retire_turn_plan with the specific fact that invalidated them. The campaign runner preserves recorded events and lessons.",
        "- In objective, name the main operation's actual target, even if army directives point at staging settlements. List only indispensable armies and any war or peace requirement that must already hold for this objective to remain valid. Use an empty object when there are no specific dependencies.",
        "- Give intent and conditions for action. The field commander chooses the orders and adapts as the live situation changes.",
        "",
        "Return ONLY one valid JSON object matching this exact schema:",
        "{",
        f'  "focus": "1 concise sentence stating the {eff_interval}-turn objective",',
        '  "objective": {"region_key": "optional region", "required_cqis": [38], "requires_war_with": "optional faction", "requires_peace_with": "optional faction"},',
        '  "retire_turn_plan": "optional reason backed by a changed campaign fact, or empty string",',
        '  "army_directives": [',
        '    {"cqi": 38, "role": "attack|siege|rally|defend|recruit|raid|reposition", "target_region_key": "r_key", "link_with_cqis": [41], "plan": "short concrete multi-turn task"}',
        "  ],",
        '  "diplomacy_moves": [',
        '    {"target_faction_key": "f_key", "intent": "trade|nap|alliance|peace|prepare_war|declare_war|break_treaty|hold", "plan": "short reason/timing"}',
        "  ],",
        '  "region_focus": [',
        '    {"region_key": "r_key", "priority": "public_order|sanitation|walls_defense|economy|recruit_hub|raise_army|repair", "plan": "short goal"}',
        "  ],",
        '  "economy_focus": "1 short rule on treasury, upkeep, stack size (16-20u), or army cap",',
        '  "avoid": "1 short specific mistake, bad coalition war, or solo piecemeal attack to avoid",',
        '  "lessons": ["Optional 0-2 permanent strategic rules from recent battles/failures"]',
        "}",
    ]
    user_sections = [
        *([ruler_block, ""] if ruler_block else []),
        trigger_line,
        "",
        "=== STRATEGIC CAMPAIGN OVERVIEW ===",
        json.dumps(summary, **_COMPACT_JSON),
    ]
    if topology_text:
        user_sections.extend([
            "",
            "=== CAMPAIGN TOPOLOGY (FRONTS, ROUTES & ARMY SPACING) ===",
            topology_text,
        ])
    return "\n".join(sys_sections), "\n".join(user_sections)


def plan_strategic_review(
    *,
    agent: str,
    personality_prompt: str,
    memory: dict[str, Any],
    briefing: dict[str, Any],
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = config.STRATEGIC_TIMEOUT_S,
    trigger_reason: str = "periodic",
    interval: int | None = None,
    state: dict[str, Any] | None = None,
    terrain_map: Any | None = None,
) -> dict[str, Any]:
    """Run a higher-thinking grand strategy review and return parsed multi-turn guidance."""
    sys_prompt, user_prompt = build_strategic_plan_messages(
        personality_prompt,
        memory,
        briefing,
        trigger_reason=trigger_reason,
        interval=interval,
        state=state,
        terrain_map=terrain_map,
    )
    take_call_info()  # drop anything an earlier call in this thread left behind
    if _supports_standalone_system_prompt(agent, sys_prompt):
        faction_key = str((briefing.get("our_faction") or {}).get("key") or "default")
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=user_prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
            system_prompt=sys_prompt,
            workdir_key=f"{faction_key}_strat",
        )
        prompt = user_prompt
    else:
        prompt = build_strategic_plan_prompt(
            personality_prompt,
            memory,
            briefing,
            trigger_reason=trigger_reason,
            interval=interval,
            state=state,
            terrain_map=terrain_map,
        )
        raw_reply = _invoke_agent_text(
            agent=agent,
            prompt=prompt,
            model=model,
            thinking=thinking,
            timeout=timeout,
        )
    call_info = take_call_info()
    plan = extract_strategic_plan(raw_reply)
    return {
        "system_prompt": sys_prompt if prompt is user_prompt else None,
        "call_info": call_info,
        "prompt": prompt,
        "raw_reply": raw_reply,
        "plan": plan,
    }
