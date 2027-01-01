"""Hero and map names. Heroes and roles start from checked-in seeds and merge any newer entries
saved to <data dir>/heroes.json and <data dir>/roles.json during fetch. Maps merge <data dir>/maps.json.
Anything unknown shows its id."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from rivals_atlas.core import config, queries

SEED = Path(__file__).parent.parent / "seed"


def known_heroes(base: Path | None = None) -> dict[str, str]:
    """Seed hero names merged with <base>/heroes.json (defaults to config.data_dir())."""
    f = (base or config.data_dir()) / "heroes.json"
    return _merged_heroes(f, f.stat().st_mtime_ns if f.exists() else 0)


def _heroes() -> dict[str, str]:
    return known_heroes()


@lru_cache(maxsize=4)
def _merged_heroes(f: Path, stamp: int) -> dict[str, str]:
    out = dict(_seed("heroes.json"))
    if stamp:
        out.update({str(k): str(v) for k, v in json.loads(f.read_text()).items() if v})
    return out


def hero_names() -> list[str]:
    """English hero names from the seed list and any synced overrides."""
    return sorted(set(_heroes().values()))


def map_names() -> list[str]:
    return sorted({v for v in _maps().values() if v})


def known_roles(base: Path | None = None) -> dict[str, dict[str, str]]:
    """Seed hero roles merged with <base>/roles.json (defaults to config.data_dir())."""
    f = (base or config.data_dir()) / "roles.json"
    return _merged_roles(f, f.stat().st_mtime_ns if f.exists() else 0)


def _roles() -> dict[str, dict[str, str]]:
    return known_roles()


@lru_cache(maxsize=4)
def _merged_roles(f: Path, stamp: int) -> dict[str, dict[str, str]]:
    out = dict(json.loads((SEED / "roles.json").read_text()))
    if stamp:
        out.update(
            {str(k): v for k, v in json.loads(f.read_text()).items() if isinstance(v, dict) and v.get("role")}
        )
    return out


def save_heroes(
    base: Path,
    heroes: dict[str, str],
    roles: dict[str, dict[str, str]] | None = None,
) -> int:
    """Persist newly discovered hero names and roles to <base>/heroes.json and <base>/roles.json.
    Returns the number of hero names added or updated relative to what is already known."""
    hf = base / "heroes.json"
    current = _merged_heroes(hf, hf.stat().st_mtime_ns if hf.exists() else 0)
    added = sum(1 for k, v in heroes.items() if v and current.get(str(k)) != v)
    if added:
        merged = dict(current)
        merged.update({str(k): str(v) for k, v in heroes.items() if v})
        hf.parent.mkdir(parents=True, exist_ok=True)
        hf.write_text(
            json.dumps(
                dict(sorted(merged.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0)), indent=1
            )
            + "\n"
        )
    if roles:
        rf = base / "roles.json"
        current_roles = _merged_roles(rf, rf.stat().st_mtime_ns if rf.exists() else 0)
        if any(v.get("role") and current_roles.get(str(k)) != v for k, v in roles.items()):
            merged_roles = dict(current_roles)
            merged_roles.update(
                {str(k): v for k, v in roles.items() if isinstance(v, dict) and v.get("role")}
            )
            rf.parent.mkdir(parents=True, exist_ok=True)
            rf.write_text(
                json.dumps(
                    dict(sorted(merged_roles.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0)),
                    indent=1,
                )
                + "\n"
            )
    return added


@lru_cache
def _seed(name: str) -> dict[str, str]:
    return json.loads((SEED / name).read_text())


def _maps() -> dict[str, str]:
    """Seed names, overridden by the user's own <data dir>/maps.json."""
    f = config.data_dir() / "maps.json"
    return _merged_maps(f, f.stat().st_mtime_ns if f.exists() else 0)


@lru_cache(maxsize=4)
def _merged_maps(f: Path, stamp: int) -> dict[str, str]:
    out = dict(_seed("maps.json"))
    if stamp:
        out.update({k: v for k, v in json.loads(f.read_text()).items() if v})
    return out


def same_map_ids(map_id: int) -> tuple[int, ...]:
    """Every map id that shows under the same name. The game gives one map in one game mode a separate id for ranked and for
    quick play, so "Yggsgard · Convoy" has two ids; they are the same map for every purpose except which mode was played."""
    name = map_name(map_id)
    ids = sorted({int(k) for k, v in _maps().items() if v == name} | {int(map_id)})
    return tuple(ids)


def canonical_map_id(map_id: int) -> int:
    """The one id that stands for all ids of the same name (the smallest)."""
    return same_map_ids(map_id)[0]


def hero_name(hero_id: int | str | None) -> str:
    return _heroes().get(str(hero_id), f"Hero {hero_id}")


def map_name(map_id: int | str | None) -> str:
    return _maps().get(str(map_id)) or f"Map {map_id}"


PORTRAIT = (
    "https://rivalsmeta.com/_ipx/w_120&q_70/images/heroes/OriginalSkin/img_heroportrait_{id}0010_portrait.png"
)


def hero_icon(hero_id: int | str | None) -> str | None:
    """Link to the site's portrait (not a copy). Off with RIVALS_ATLAS_IMAGES=off, then the page loads nothing external."""
    if os.environ.get("RIVALS_ATLAS_IMAGES", "on").lower() == "off" or str(hero_id) not in _heroes():
        return None
    return PORTRAIT.format(id=hero_id)


MAP_ART = "https://rivalsmeta.com/_ipx/w_300&q_70/images/Map/{name}.png"


def map_icon(map_id: int | str | None) -> str | None:
    """Link to the site's map banner (not a copy); None when the map has no picture or images are off."""
    name = _seed("map_images.json").get(str(map_id))
    if not name or os.environ.get("RIVALS_ATLAS_IMAGES", "on").lower() == "off":
        return None
    return MAP_ART.format(name=name)


def tier_name(level: int | None) -> str:
    return _seed("tiers.json").get(str(level), f"Tier {level}") if level else "Unranked"


def season_label(season: int | None) -> str:
    """The season as the game numbers it. Stored ids go up by one each half season, from 2 for Season 1."""
    return _seed("seasons.json").get(str(season), f"Season {season / 2:g}") if season is not None else "?"


def season_id(number: float) -> int | None:
    """The stored season id for a season as the game numbers it: 12 or 11.5."""
    wanted = f"Season {float(number):g}"
    known = next((int(key) for key, label in _seed("seasons.json").items() if label == wanted), None)
    later = round(float(number) * 2)
    return known or (later if later > 0 and season_label(later) == wanted else None)


def player_label(con, player_id: str) -> str:
    """The tracked player's local alias for a regular teammate if stored, else a short id."""
    return queries.player_alias(con, player_id) or player_id[:6]


VANGUARD, DUELIST, STRATEGIST = 1, 2, 3
ROLES = {VANGUARD: "Vanguard", DUELIST: "Duelist", STRATEGIST: "Strategist"}
_ROLE_IDS = {name: i for i, name in ROLES.items()}


def role_id(hero_id: int | str | None) -> int | None:
    """1 vanguard, 2 duelist, 3 strategist; None for a hero missing from seed/roles.json."""
    v = _roles().get(str(hero_id))
    return _ROLE_IDS.get(v["role"]) if v else None


def role_name(hero_id: int | str | None) -> str:
    r = role_id(hero_id)
    return ROLES[r] if r else "Unknown role"


def comp_label(comp: str) -> str:
    """'2-2-2' -> '2 Vanguard · 2 Duelist · 2 Strategist' (zero counts left out)."""
    try:
        counts = [int(x) for x in comp.split("-")]
    except ValueError:
        return comp
    return " · ".join(f"{n} {ROLES[i + 1]}" for i, n in enumerate(counts) if n) or comp
