"""Read-only MCP server on stdio: the tracked player's own results for agents. Teammates and opponents stay out."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from rivals_atlas.analysis import stats
from rivals_atlas.core import config, db, names
from rivals_atlas.core.filters import Filter

MODES = {"ranked": 2, "quick": 1, "all": 0}
LEGACY_VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")
MODERN_VERSION = "2026-07-28"
INFO = {"name": "rivals-atlas", "version": "0.1.0"}
MODE_ARG = {"type": "string", "enum": list(MODES), "description": "ranked (default), quick or all"}


def _con() -> sqlite3.Connection:
    return db.connect_readonly(config.db_path())


def _filter(mode: str) -> Filter:
    return Filter(mode=MODES.get(mode, 2))


def _pct(row: dict[str, Any]) -> str:
    rate = row.get("rate")
    return "no decided games" if rate is None else f"{rate * 100:.0f}% over {row['n']} decided"


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).astimezone().strftime("%a %d %b %H:%M")


def _own_rows(con: sqlite3.Connection, f: Filter, limit: int) -> list[sqlite3.Row]:
    cond, args = f.cond()
    return con.execute(
        "SELECT m.played_at, m.mode_id, m.season, m.map_id, m.duration, p.hero_id, p.result, p.k, p.d, p.a, "
        "p.add_score, p.new_level, (m.mvp_id = p.player_id) mvp, (m.svp_id = p.player_id) svp "
        f"FROM match_players p JOIN matches m USING(match_uid) WHERE p.is_self=1 AND {cond} "
        "ORDER BY m.played_at DESC LIMIT ?",
        [*args, limit],
    ).fetchall()


def overview(mode: str = "ranked") -> str:
    """Current rank, overall win rate, the last ten results and the most played heroes. mode: ranked, quick or all."""
    f = _filter(mode)
    with _con() as con:
        heroes = stats.heroes(con, f)
        wins = sum(h["wins"] for h in heroes)
        losses = sum(h["n"] - h["wins"] for h in heroes)
        total = stats.rate(wins, losses)
        recent = _own_rows(con, f, 10)
        ranked = _own_rows(con, Filter(mode=2), 1)
    lines = [f"Matches: {sum(h['games'] for h in heroes)}, win rate {_pct(total)}."]
    if ranked and ranked[0]["new_level"]:
        lines.append(f"Rank after the last ranked match: {names.tier_name(ranked[0]['new_level'])}.")
    if recent:
        form = " ".join(
            "W" if r["result"] == "win" else "L" if r["result"] == "loss" else "D" for r in recent
        )
        lines.append(
            f"Last {len(recent)}, newest first: {form}. Last played {_when(recent[0]['played_at'])}."
        )
    top = sorted(heroes, key=lambda h: h["games"], reverse=True)[:5]
    lines.append("Most played: " + "; ".join(f"{names.hero_name(h['hero_id'])} {_pct(h)}" for h in top) + ".")
    return "\n".join(lines)


def recent_matches(count: int = 10, mode: str = "ranked") -> str:
    """The latest matches, newest first: time, hero, map, result, K/D/A and rank points. count: 1 to 30."""
    with _con() as con:
        rows = _own_rows(con, _filter(mode), max(1, min(count, 30)))
    if not rows:
        return "No matches found."
    out = []
    for r in rows:
        points = f", {r['add_score']:+.0f} points" if r["mode_id"] == 2 and r["add_score"] else ""
        star = " MVP" if r["mvp"] else " SVP" if r["svp"] else ""
        out.append(
            f"{_when(r['played_at'])}: {r['result']} as {names.hero_name(r['hero_id'])} on "
            f"{names.map_name(r['map_id'])}, {r['k']}/{r['d']}/{r['a']}{points}{star}"
        )
    return "\n".join(out)


def heroes(name: str = "", mode: str = "ranked") -> str:
    """Win rate, games and KDA per hero, most played first. name: one hero to look up, or empty for the top ten."""
    with _con() as con:
        rows = stats.heroes(con, _filter(mode))
    rows.sort(key=lambda h: h["games"], reverse=True)
    if name:
        rows = [h for h in rows if name.lower() in names.hero_name(h["hero_id"]).lower()]
        if not rows:
            return f"No matches on a hero called {name}."
    return "\n".join(
        f"{names.hero_name(h['hero_id'])}: {h['games']} games, {_pct(h)}"
        + (f", KDA {h['kda']:.1f}" if h["kda"] is not None else "")
        for h in rows[:10]
    )


def maps(mode: str = "ranked") -> str:
    """Win rate and games per map, most played first."""
    with _con() as con:
        rows = stats.maps(con, _filter(mode))
    rows.sort(key=lambda m: m["games"], reverse=True)
    return "\n".join(f"{names.map_name(m['map_id'])}: {m['games']} games, {_pct(m)}" for m in rows[:15])


TOOLS: dict[str, tuple[Callable[..., str], dict[str, Any]]] = {
    "overview": (overview, {"mode": MODE_ARG}),
    "recent_matches": (
        recent_matches,
        {"count": {"type": "integer", "minimum": 1, "maximum": 30}, "mode": MODE_ARG},
    ),
    "heroes": (heroes, {"name": {"type": "string"}, "mode": MODE_ARG}),
    "maps": (maps, {"mode": MODE_ARG}),
}


def _listing() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "description": (fn.__doc__ or "").strip(),
            "inputSchema": {"type": "object", "properties": props},
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        }
        for name, (fn, props) in TOOLS.items()
    ]


def _call(params: dict[str, Any]) -> dict[str, Any]:
    fn, props = TOOLS[params["name"]]
    args = {k: v for k, v in (params.get("arguments") or {}).items() if k in props}
    try:
        text, failed = fn(**args), False
    except (TypeError, ValueError, sqlite3.Error) as exc:
        text, failed = f"The tool failed: {exc}", True
    return {"content": [{"type": "text", "text": text}], "isError": failed, "resultType": "complete"}


def answer(request: dict[str, Any]) -> dict[str, Any] | None:
    if "id" not in request:
        return None
    params = request.get("params") or {}
    method = request.get("method")
    result: dict[str, Any]
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[-1]
        result = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": INFO}
    elif method == "server/discover":
        result = {
            "resultType": "complete",
            "supportedVersions": [MODERN_VERSION],
            "capabilities": {"tools": {}},
            "_meta": {"io.modelcontextprotocol/serverInfo": INFO},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _listing(), "resultType": "complete"}
    elif method == "tools/call" and params.get("name") in TOOLS:
        result = _call(params)
    elif method == "tools/call":
        return {"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32602, "message": "Unknown tool"}}
    else:
        return {
            "jsonrpc": "2.0",
            "id": request["id"],
            "error": {"code": -32601, "message": "Method not found"},
        }
    return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def main() -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
        else:
            reply = answer(request)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
