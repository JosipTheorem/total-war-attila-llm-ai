"""Keep several campaigns' AI memory in one profile and pick the right one when a game is attached.

Layer 1 - campaign ID inside the save: the first time a profile meets a campaign, the bridge writes a
random ID into the game with `cm:set_saved_value` (key CAMPAIGN_ID_KEY). The game stores saved values
inside every later save file, so loading any save of that campaign gives back its ID.

Layer 2 - fallback fingerprint: if a save carries no ID (e.g. it was made before the ID was written),
the current region ownership is compared with the fingerprints recorded for each campaign. A slot is
used only on a clear match; otherwise a new campaign slot is started.

Layout of a profile folder (`sessions/<profile>/`):
  memory/, chat/, turn-audit.jsonl, turn-timing.jsonl  -> the ACTIVE campaign (unchanged paths)
  campaign_slots.json                                   -> active campaign ID + known campaigns
  campaigns/<id>/                                       -> parked, inactive campaigns (same layout)
  campaigns/<id>/fingerprints.json and fingerprints.json -> per-turn region-owner fingerprints
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

CAMPAIGN_ID_KEY = "llm_ai_campaign_id"
SLOT_ITEMS = ("memory", "chat", "turn-audit.jsonl", "turn-timing.jsonl", "fingerprints.json")
INDEX_FILE = "campaign_slots.json"
SWAP_FILE = "campaign_slot_swap.json"
MAX_FINGERPRINT_TURNS = 30
MATCH_MIN = 0.90  # a slot must share at least this share of region owners ...
MATCH_MARGIN = 0.05  # ... and beat the next best slot by this much


def region_fingerprint(state: dict[str, Any]) -> list[str]:
    """Sorted short hashes of `region=owner` pairs (compact, game data only)."""
    pairs: set[str] = set()
    for fac in state.get("factions") or []:
        if not isinstance(fac, dict) or not fac.get("key"):
            continue
        for reg in fac.get("regions") or []:
            key = reg.get("key") if isinstance(reg, dict) else reg
            if key:
                pairs.add(hashlib.sha1(f"{key}={fac['key']}".encode("utf-8")).hexdigest()[:8])
    return sorted(pairs)


def similarity(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _valid_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) is not None
        and re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", value) is None
    )


def _quarantine_corrupt(path: Path) -> None:
    try:
        backup = path.with_name(path.name + ".corrupt.bak")
        if backup.exists():
            backup.unlink(missing_ok=True)
        path.replace(backup)
    except OSError:
        pass


def _has_existing_slot_data(folder: Path) -> bool:
    if (folder / "campaigns").is_dir():
        return True
    return any((folder / item).exists() for item in SLOT_ITEMS)


def load_index(folder: Path) -> dict[str, Any]:
    path = folder / INDEX_FILE
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"active": None, "campaigns": {}}
    except (OSError, ValueError, TypeError) as exc:
        if not _has_existing_slot_data(folder):
            _quarantine_corrupt(path)
            return {"active": None, "campaigns": {}}
        raise ValueError(
            f"Campaign slot index is corrupt ({path}). "
            "Use 'AI Memory -> Reset All (New Campaign)' to recover."
        ) from exc
    campaigns = index.get("campaigns") if isinstance(index, dict) else None
    if not isinstance(campaigns, dict) or any(
        not _valid_id(cid) or not isinstance(meta, dict) for cid, meta in campaigns.items()
    ):
        if not _has_existing_slot_data(folder):
            _quarantine_corrupt(path)
            return {"active": None, "campaigns": {}}
        raise ValueError(
            f"Invalid campaign slot index ({path}). "
            "Use 'AI Memory -> Reset All (New Campaign)' to recover."
        )
    active = index.get("active")
    if active is not None and (not _valid_id(active) or active not in campaigns):
        if not _has_existing_slot_data(folder):
            _quarantine_corrupt(path)
            return {"active": None, "campaigns": {}}
        raise ValueError(
            f"Invalid active campaign slot: {active!r}. "
            "Use 'AI Memory -> Reset All (New Campaign)' to recover."
        )
    return index


def load_rivals(folder: Path) -> list[str]:
    """Automatic rivals the ACTIVE campaign had last time."""
    index = load_index(folder)
    keys = (index["campaigns"].get(index.get("active")) or {}).get("rivals")
    return [key for key in keys if isinstance(key, str)] if isinstance(keys, list) else []


def save_rivals(folder: Path, keys: list[str]) -> None:
    index = load_index(folder)
    meta = index["campaigns"].get(index.get("active"))
    if meta is not None and meta.get("rivals") != keys:
        meta["rivals"] = keys
        _write_json(folder / INDEX_FILE, index)


def record_fingerprint(folder: Path, state: dict[str, Any]) -> None:
    """Store this turn's fingerprint for the ACTIVE campaign (keeps the last MAX_FINGERPRINT_TURNS)."""
    turn = state.get("turn")
    if not isinstance(turn, int) or turn <= 0:
        return
    fingerprint = region_fingerprint(state)
    if not fingerprint:
        return
    path = folder / "fingerprints.json"
    prints = _read_json(path, {})
    prints[str(turn)] = fingerprint
    for old in sorted((int(k) for k in prints if k.isdigit()))[:-MAX_FINGERPRINT_TURNS]:
        prints.pop(str(old), None)
    _write_json(path, prints)


def _slot_prints(folder: Path, campaign_id: str, active: str | None) -> dict[str, list[str]]:
    path = folder / "fingerprints.json" if campaign_id == active else folder / "campaigns" / campaign_id / "fingerprints.json"
    return _read_json(path, {})


def _best_turn_print(prints: dict[str, list[str]], turn: int) -> list[str] | None:
    turns = [int(k) for k in prints if k.isdigit() and int(k) <= turn]
    for ref_turn in sorted(turns, reverse=True):
        fingerprint = prints.get(str(ref_turn))
        if isinstance(fingerprint, list) and fingerprint and all(isinstance(item, str) for item in fingerprint):
            return fingerprint
    return None


def match_by_fingerprint(folder: Path, state: dict[str, Any], candidates: list[str], active: str | None) -> tuple[str | None, dict[str, float]]:
    """Return (campaign_id or None, scores). None = no clear match."""
    turn = int(state.get("turn") or 0)
    current = region_fingerprint(state)
    scores: dict[str, float] = {}
    for cid in candidates:
        ref = _best_turn_print(_slot_prints(folder, cid, active), turn)
        if ref is not None:
            scores[cid] = similarity(current, ref)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked or ranked[0][1] < MATCH_MIN:
        return None, scores
    if len(ranked) > 1 and round(ranked[0][1] - ranked[1][1], 12) < MATCH_MARGIN:
        return None, scores
    return ranked[0][0], scores


def _recover_swap(folder: Path, active: str | None) -> None:
    journal = folder / SWAP_FILE
    try:
        swap = json.loads(journal.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError):
        _quarantine_corrupt(journal)
        return
    if not isinstance(swap, dict):
        _quarantine_corrupt(journal)
        return
    old, new = swap.get("old"), swap.get("new")
    outgoing, incoming = swap.get("outgoing"), swap.get("incoming")
    if (
        (old is not None and not _valid_id(old)) or not _valid_id(new)
        or not isinstance(outgoing, list) or not isinstance(incoming, list)
        or any(name not in SLOT_ITEMS for name in outgoing + incoming)
    ):
        _quarantine_corrupt(journal)
        return

    if active != new:
        # The index never committed. Reverse imports first so the active paths are free for the old slot.
        # Each rename is atomic. The surviving path tells us whether that move needs undoing.
        for name in incoming:
            parked = folder / "campaigns" / new / name
            if not parked.exists():
                (folder / name).rename(parked)
        for name in outgoing:
            parked = folder / "campaigns" / old / name
            if parked.exists():
                target = folder / name
                if target.exists():
                    raise FileExistsError(f"Cannot restore campaign item over {target}")
                parked.rename(target)
    journal.unlink()


def activate(folder: Path, index: dict[str, Any], campaign_id: str) -> bool:
    """Switch the active paths and commit their index, rolling back an interrupted swap on retry."""
    active = index.get("active")
    if active == campaign_id:
        _write_json(folder / INDEX_FILE, index)
        return False

    outgoing = [name for name in SLOT_ITEMS if (folder / name).exists()]
    parked = folder / "campaigns" / campaign_id
    incoming = [name for name in SLOT_ITEMS if (parked / name).exists()]
    if active:
        previous = folder / "campaigns" / active
        previous.mkdir(parents=True, exist_ok=True)
        for name in outgoing:
            if (previous / name).exists():
                raise FileExistsError(f"Campaign item already parked: {previous / name}")
    elif outgoing:
        raise ValueError("Existing campaign items have no active campaign slot.")

    journal = folder / SWAP_FILE
    _write_json(journal, {"old": active, "new": campaign_id, "outgoing": outgoing, "incoming": incoming})
    try:
        for name in outgoing:
            (folder / name).rename(previous / name)
        for name in incoming:
            (parked / name).rename(folder / name)
        index["active"] = campaign_id
        _write_json(folder / INDEX_FILE, index)
    except OSError:
        _recover_swap(folder, active)
        raise
    journal.unlink()
    return True


def _adopt_legacy(folder: Path, index: dict[str, Any], state: dict[str, Any]) -> str | None:
    """First run on a profile that already has memory (before slots existed): keep it for the same campaign.

    Only when no slot index exists yet, the old binding names the same campaign and player, and the game
    is past turn 1. Otherwise the old memory is parked as its own slot and the game starts fresh.
    """
    if index.get("active") or index["campaigns"] or not any((folder / item).exists() for item in SLOT_ITEMS):
        return None
    legacy_id = "legacy-" + uuid.uuid4().hex[:8]
    binding = _read_json(folder / "campaign_memory.json", {})
    index["active"] = legacy_id
    index["campaigns"][legacy_id] = {"campaign": binding.get("campaign"), "player": binding.get("player"),
                                     "created_at": time.time(), "legacy": True}
    same = binding.get("campaign") == state.get("campaign_name") and binding.get("player") == state.get("player_faction")
    if same and int(state.get("turn") or 0) > 1:
        return legacy_id
    return None  # parked by activate() when the new slot is chosen


def resolve_campaign(
    folder: Path,
    state: dict[str, Any],
    read_id: Callable[[], str | None],
    write_id: Callable[[str], bool],
    *,
    new_id: Callable[[], str] = lambda: uuid.uuid4().hex[:16],
) -> dict[str, Any]:
    """Pick (and activate) the right campaign slot for the attached game. Never raises on bridge errors."""
    folder.mkdir(parents=True, exist_ok=True)
    index = load_index(folder)
    _recover_swap(folder, index.get("active"))
    campaigns: dict[str, Any] = index["campaigns"]
    try:
        saved_id = read_id()
    except Exception:  # noqa: BLE001 - the bridge may not support saved values; fall back
        saved_id = None
    turn = int(state.get("turn") or 0)
    same_world = [cid for cid, meta in campaigns.items()
                  if meta.get("campaign") == state.get("campaign_name") and meta.get("player") == state.get("player_faction")]

    scores: dict[str, float] = {}
    if not _valid_id(saved_id) or (saved_id in campaigns and saved_id not in same_world):
        saved_id = None
    if saved_id:
        chosen, how = saved_id, ("saved_id" if saved_id in campaigns else "saved_id_new")
    elif turn > 1:
        chosen, scores = match_by_fingerprint(folder, state, same_world, index.get("active"))
        how = "fingerprint" if chosen else "new"
    else:
        chosen, how = None, "new"
    if not index.get("active"):
        legacy = _adopt_legacy(folder, index, state)
        if legacy and not chosen:
            chosen, how = legacy, "adopted_existing_memory"
    if not chosen:
        chosen = new_id()  # a turn-1 game or an unrecognised world never inherits another campaign's memory
    if not _valid_id(chosen):
        raise ValueError(f"Invalid campaign slot ID: {chosen!r}")
    meta = campaigns.setdefault(chosen, {"created_at": time.time()})
    meta.update({"campaign": state.get("campaign_name"), "player": state.get("player_faction"),
                 "last_turn_seen": turn, "last_seen_at": time.time()})
    swapped = activate(folder, index, chosen)
    record_fingerprint(folder, state)
    id_written = bool(saved_id)
    if not saved_id:
        try:
            id_written = bool(write_id(chosen))
        except Exception:  # noqa: BLE001
            id_written = False
    return {"campaign_id": chosen, "how": how, "swapped": swapped, "id_in_save": id_written, "scores": scores}
