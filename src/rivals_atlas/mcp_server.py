"""Read-only MCP server on stdio for Rivals Atlas match history, stats, patterns, insights, bans, matchups, and squad."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rivals_atlas.analysis import impact as analysis_impact
from rivals_atlas.analysis import insights as analysis_insights
from rivals_atlas.analysis import patterns as analysis_patterns
from rivals_atlas.analysis import stats
from rivals_atlas.core import config, db, names
from rivals_atlas.core.filters import Filter

MODES = {"ranked": 2, "quick": 1, "all": 0}
LEGACY_VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")
MODERN_VERSION = "2026-07-28"
INFO = {"name": "rivals-atlas", "version": "0.2.0"}
MODE_ARG = {"type": "string", "enum": list(MODES), "description": "ranked (default), quick or all"}
SEASON_ARG = {
    "type": "number",
    "description": "Optional season as the game names it, such as 11 or 11.5; omit for all seasons",
}


def _con() -> sqlite3.Connection:
    return db.connect_readonly(config.db_path())


def _filter(mode: str = "ranked", season: int | None = None) -> Filter:
    s = int(season) if season is not None else None
    return Filter(mode=MODES.get(mode, 2), season_from=s, season_to=s)


def _pct(row: dict[str, Any]) -> str:
    rate = row.get("rate")
    return "no decided games" if rate is None else f"{rate * 100:.0f}% over {row['n']} decided"


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).astimezone().strftime("%a %d %b %Y %H:%M")


def _own_rows(con: sqlite3.Connection, f: Filter, limit: int) -> list[sqlite3.Row]:
    cond, args = f.cond()
    return con.execute(
        "SELECT p.match_uid, p.player_id, m.played_at, m.mode_id, m.season, m.map_id, m.duration, p.hero_id, p.result, p.k, p.d, p.a, "
        "p.damage, p.heal, p.taken, p.hit_rate, p.add_score, p.new_level, "
        "(m.mvp_id = p.player_id) mvp, (m.svp_id = p.player_id) svp "
        f"FROM match_players p JOIN matches m USING(match_uid) WHERE p.is_self=1 AND {cond} "
        "ORDER BY m.played_at DESC LIMIT ?",
        [*args, limit],
    ).fetchall()


def overview(mode: str = "ranked", season: int | None = None) -> str:
    """Current rank, overall win rate, recent form, role mix, and most played heroes."""
    f = _filter(mode, season)
    with _con() as con:
        heroes_rows = stats.heroes(con, f)
        wins = sum(h["wins"] for h in heroes_rows)
        losses = sum(h["n"] - h["wins"] for h in heroes_rows)
        total = stats.rate(wins, losses)
        recent = _own_rows(con, f, 10)
        ranked = _own_rows(con, Filter(mode=2), 1)
    lines = [f"Matches: {sum(h['games'] for h in heroes_rows)}, win rate {_pct(total)}."]
    if ranked and ranked[0]["new_level"]:
        lines.append(f"Rank after the last ranked match: {names.tier_name(ranked[0]['new_level'])}.")
    if recent:
        form = " ".join(
            "W" if r["result"] == "win" else "L" if r["result"] == "loss" else "D" for r in recent
        )
        lines.append(
            f"Last {len(recent)}, newest first: {form}. Last played {_when(recent[0]['played_at'])}."
        )
    by_role: dict[str, list[int]] = {}
    for h in heroes_rows:
        role = names.role_name(h["hero_id"]) or "Other"
        bucket = by_role.setdefault(role, [0, 0, 0])
        bucket[0] += h["games"]
        bucket[1] += h["wins"]
        bucket[2] += h["n"]
    if by_role:
        role_parts = [
            f"{role} {g}g ({round(w / n * 100)}%)" if n else f"{role} {g}g"
            for role, (g, w, n) in sorted(by_role.items(), key=lambda p: -p[1][0])
        ]
        lines.append("Roles: " + "; ".join(role_parts) + ".")
    top = sorted(heroes_rows, key=lambda h: h["games"], reverse=True)[:6]
    lines.append("Most played: " + "; ".join(f"{names.hero_name(h['hero_id'])} {_pct(h)}" for h in top) + ".")
    return "\n".join(lines)


def recent_matches(
    count: int = 10,
    mode: str = "ranked",
    season: int | None = None,
    hero: str = "",
) -> str:
    """Latest matches, newest first: time, hero, map, result, K/D/A, damage/heal/blocked, and rank points."""
    with _con() as con:
        rows = _own_rows(con, _filter(mode, season), 200 if hero else max(1, min(count, 50)))
    if hero:
        needle = hero.lower()
        rows = [r for r in rows if needle in names.hero_name(r["hero_id"]).lower()][: max(1, min(count, 50))]
    if not rows:
        return "No matches found."
    out = []
    for r in rows:
        points = f", {r['add_score']:+.0f} pts" if r["mode_id"] == 2 and r["add_score"] else ""
        star = " MVP" if r["mvp"] else " SVP" if r["svp"] else ""
        combat = []
        if r["damage"]:
            combat.append(f"{r['damage'] / 1000:.1f}k dmg")
        if r["heal"]:
            combat.append(f"{r['heal'] / 1000:.1f}k heal")
        if r["taken"]:
            combat.append(f"{r['taken'] / 1000:.1f}k blk")
        extra = f" ({', '.join(combat)})" if combat else ""
        out.append(
            f"{_when(r['played_at'])}: {r['result']} as {names.hero_name(r['hero_id'])} on "
            f"{names.map_name(r['map_id'])}, {r['k']}/{r['d']}/{r['a']}{extra}{points}{star}"
        )
    return "\n".join(out)


def heroes(name: str = "", mode: str = "ranked", season: int | None = None) -> str:
    """Win rate, games, role, KDA, and average damage/healing per hero, most played first."""
    f = _filter(mode, season)
    cond, args = f.cond()
    with _con() as con:
        rows = stats.heroes(con, f)
        avgs = {
            r["hero_id"]: r
            for r in con.execute(
                f"SELECT p.hero_id, AVG(p.damage) dmg, AVG(p.heal) heal, AVG(p.taken) blk "
                f"FROM match_players p JOIN matches m USING(match_uid) WHERE p.is_self=1 AND {cond} "
                "GROUP BY p.hero_id",
                args,
            ).fetchall()
        }
    rows.sort(key=lambda h: h["games"], reverse=True)
    if name:
        rows = [h for h in rows if name.lower() in names.hero_name(h["hero_id"]).lower()]
        if not rows:
            return f"No matches on a hero called {name}."
    out = []
    for h in rows[:25]:
        role = names.role_name(h["hero_id"])
        role_tag = f" [{role}]" if role else ""
        kda = f", KDA {h['kda']:.1f}" if h["kda"] is not None else ""
        avg = avgs.get(h["hero_id"])
        combat = []
        if avg and avg["dmg"]:
            combat.append(f"{avg['dmg'] / 1000:.1f}k dmg")
        if avg and avg["heal"] and avg["heal"] >= 1000:
            combat.append(f"{avg['heal'] / 1000:.1f}k heal")
        if avg and avg["blk"] and avg["blk"] >= 4000:
            combat.append(f"{avg['blk'] / 1000:.1f}k blk")
        extra = f" | {', '.join(combat)}" if combat else ""
        out.append(f"{names.hero_name(h['hero_id'])}{role_tag}: {h['games']} games, {_pct(h)}{kda}{extra}")
    return "\n".join(out)


def maps(mode: str = "ranked", season: int | None = None) -> str:
    """Win rate and games per map, most played first."""
    with _con() as con:
        rows = stats.maps(con, _filter(mode, season))
    rows.sort(key=lambda m: m["games"], reverse=True)
    return "\n".join(f"{names.map_name(m['map_id'])}: {m['games']} games, {_pct(m)}" for m in rows[:25])


def insights(mode: str = "ranked", season: int | None = None, limit: int = 12) -> str:
    """Statistically significant win-rate findings: strongest/weakest heroes, maps, enemies, and allies."""
    with _con() as con:
        data = analysis_insights.compute(con, _filter(mode, season), limit=max(1, min(limit, 25)))
    findings = data.get("findings") or []
    if not findings:
        return "No statistically significant insights found for this filter."
    base = data.get("base")
    header = (
        f"Baseline win rate: {base * 100:.0f}% over {data.get('total', 0)} decided games."
        if base is not None
        else ""
    )
    lines = [header] if header else []
    for fnd in findings:
        direction = "+" if fnd.get("direction") == "up" else "-"
        gap = abs(fnd.get("gap") or 0) * 100
        lines.append(
            f"[{fnd.get('kind')}] {fnd.get('title')}: {fnd['rate'] * 100:.0f}% over {fnd['n']}g "
            f"({direction}{gap:.0f}pp vs {fnd['base'] * 100:.0f}% without)"
        )
    return "\n".join(lines)


def patterns(mode: str = "ranked", season: int | None = None) -> str:
    """Session and habit patterns: time of day, session length/fatigue, win/loss streaks, and match duration."""
    with _con() as con:
        data = analysis_patterns.compute(con, _filter(mode, season))
    cards = data.get("cards") or []
    if not cards:
        return "No pattern data available."
    lines = []
    for card in cards:
        parts = [
            f"{b['label']} {b['rate'] * 100:.0f}% ({b['n']}g)"
            for b in (card.get("buckets") or [])
            if b.get("n")
        ]
        if parts:
            lines.append(f"{card['title']}: " + "; ".join(parts))
    return "\n".join(lines) if lines else "No pattern data available."


SEASONS_SHOWN = 40


def _season_rows(mode: str) -> list[dict[str, Any]]:
    f = _filter(mode)
    cond, args = f.cond()
    with _con() as con:
        rows = con.execute(
            "SELECT m.season, COUNT(*) games, "
            "SUM(CASE WHEN p.result='win' THEN 1 ELSE 0 END) wins, "
            "SUM(CASE WHEN p.result IN ('win','loss') THEN 1 ELSE 0 END) decided, "
            "MAX(p.new_level) peak_level "
            f"FROM match_players p JOIN matches m USING(match_uid) WHERE p.is_self=1 AND m.season IS NOT NULL AND {cond} "
            "GROUP BY m.season ORDER BY m.season DESC LIMIT ?",
            [*args, SEASONS_SHOWN],
        ).fetchall()
        out = []
        for r in rows:
            s_num = r["season"]
            last = con.execute(
                "SELECT p.new_level FROM match_players p JOIN matches m USING(match_uid) "
                f"WHERE p.is_self=1 AND m.season=? AND {cond} ORDER BY m.played_at DESC LIMIT 1",
                [s_num, *args],
            ).fetchone()
            top_h = con.execute(
                "SELECT p.hero_id, COUNT(*) g FROM match_players p JOIN matches m USING(match_uid) "
                f"WHERE p.is_self=1 AND m.season=? AND {cond} GROUP BY p.hero_id ORDER BY g DESC LIMIT 1",
                [s_num, *args],
            ).fetchone()
            out.append(
                {
                    "season": names.season_label(s_num),
                    "win_rate": round(r["wins"] / r["decided"] * 100) if r["decided"] else None,
                    "games": r["games"],
                    "peak": names.tier_name(r["peak_level"]) if r["peak_level"] else None,
                    "end": names.tier_name(last["new_level"]) if last and last["new_level"] else None,
                    "main_hero": names.hero_name(top_h["hero_id"]) if top_h else None,
                    "main_hero_games": top_h["g"] if top_h else None,
                }
            )
    return out


def seasons(mode: str = "ranked") -> str:
    """Per-season breakdown: games, win rate, peak rank, ending rank, and most played hero."""
    lines = []
    for r in _season_rows(mode):
        wr = "n/a" if r["win_rate"] is None else f"{r['win_rate']}%"
        peak = f", peak {r['peak']}" if r["peak"] else ""
        end = f", end {r['end']}" if r["end"] else ""
        hero_s = f", main {r['main_hero']} ({r['main_hero_games']}g)" if r["main_hero"] else ""
        lines.append(f"{r['season']}: {r['games']}g, {wr} WR{peak}{end}{hero_s}")
    return "\n".join(lines) or "No season data found."


SEASON_DAYS = 35


def _running_seasons() -> list[str]:
    """The latest season while it can still be running, going by when its first match was played."""
    with _con() as con:
        row = con.execute(
            "SELECT season, MIN(played_at) began FROM matches GROUP BY season ORDER BY season DESC"
        ).fetchone()
    return (
        [names.season_label(row["season"])]
        if row and time.time() - row["began"] < SEASON_DAYS * 86400
        else []
    )


def _seasons_table(mode: str = "ranked") -> dict[str, Any] | None:
    rows = _season_rows(mode)
    if not rows:
        return None
    return {
        "table": {
            "title": "Seasons, all modes" if mode == "all" else f"{mode.capitalize()} seasons",
            "item": "season",
            "counts": ["season", "seasons"],
            "newest": "first",
            "unfinished": _running_seasons(),
            "complete": len(rows) < SEASONS_SHOWN,
            "rows": rows,
            "labels": {
                "win_rate": {"unit": "%", "best": "highest", "of": "games", "enough": 10},
                "games": {"unit": ["game", "games"], "add": True},
                "peak": {"name": "peak rank"},
                "end": {"name": "final rank"},
                "main_hero": {"name": "most played"},
            },
        }
    }


def matchups(hero: str = "", rel: str = "COUNTER", mode: str = "ranked") -> str:
    """Hero matchup win rates from match graph: COUNTER (against enemy hero) or SYNERGY (with allied hero)."""
    rel_clean = "SYNERGY" if rel.upper().startswith("SYN") else "COUNTER"
    mode_id = MODES.get(mode, 2)
    with _con() as con:
        rows = con.execute(
            "SELECT src, dst, n, wins FROM graph_edges WHERE rel=? AND mode_id=? AND n >= 5 ORDER BY n DESC",
            [rel_clean, mode_id],
        ).fetchall()
    if hero:
        needle = hero.lower()
        rows = [r for r in rows if needle in names.hero_name(r["src"]).lower()]
    if not rows:
        return f"No {rel_clean.lower()} matchup data found."
    if hero:
        by_rate = sorted(rows, key=lambda r: (r["wins"] / r["n"], r["n"]))
        worst = by_rate[:8]
        best = list(reversed(by_rate[-8:]))
        lines = [f"Toughest {rel_clean.lower()}s for {hero}:"]
        lines += [
            f"  {names.hero_name(r['src'])} vs/with {names.hero_name(r['dst'])}: {r['wins'] / r['n'] * 100:.0f}% ({r['n']}g)"
            for r in worst
        ]
        lines.append(f"Best {rel_clean.lower()}s for {hero}:")
        lines += [
            f"  {names.hero_name(r['src'])} vs/with {names.hero_name(r['dst'])}: {r['wins'] / r['n'] * 100:.0f}% ({r['n']}g)"
            for r in best
        ]
        return "\n".join(lines)
    return "\n".join(
        f"{names.hero_name(r['src'])} -> {names.hero_name(r['dst'])} ({rel_clean.lower()}): {r['wins'] / r['n'] * 100:.0f}% ({r['n']}g)"
        for r in rows[:20]
    )


def bans(season: int | None = None, limit: int = 15) -> str:
    """Most banned heroes in ranked lobbies."""
    f = _filter("ranked", season)
    cond, args = f.cond()
    with _con() as con:
        total_row = con.execute(
            f"SELECT COUNT(DISTINCT b.match_uid) n FROM ban_picks b JOIN matches m USING(match_uid) "
            f"JOIN match_players p USING(match_uid) WHERE p.is_self=1 AND b.is_pick=0 AND {cond}",
            args,
        ).fetchone()
        total_games = total_row["n"] if total_row else 0
        if not total_games:
            return "No ban data recorded for this filter."
        rows = con.execute(
            f"SELECT b.hero_id, COUNT(DISTINCT b.match_uid) banned_games "
            f"FROM ban_picks b JOIN matches m USING(match_uid) JOIN match_players p USING(match_uid) "
            f"WHERE p.is_self=1 AND b.is_pick=0 AND b.hero_id IS NOT NULL AND {cond} "
            "GROUP BY b.hero_id ORDER BY banned_games DESC LIMIT ?",
            [*args, max(1, min(limit, 30))],
        ).fetchall()
    lines = [f"Ban rates across {total_games} ranked matches with bans:"]
    lines += [
        f"{names.hero_name(r['hero_id'])}: banned in {r['banned_games']}g ({r['banned_games'] / total_games * 100:.0f}%)"
        for r in rows
    ]
    return "\n".join(lines)


def squad(mode: str = "ranked", min_games: int = 5) -> str:
    """Win rate with regular teammates / stack partners."""
    with _con() as con:
        rows = stats.squad(con, _filter(mode), min_games=max(2, min_games))
    if not rows:
        return "No regular squad teammates found."
    return "\n".join(f"{r['player']}: {r['games']} games, {_pct(r)}" for r in rows[:15])


_UPDATE_MODES = {"ranked": [2], "quick": [1], "both": [2, 1], "all": [2, 1]}
_MODE_NAMES = {2: "ranked", 1: "quick"}


def impact(mode: str = "ranked", season: int | None = None, hero: str = "", limit: int = 10) -> str:
    """Role-weighted Impact Score (0-100, 50 = lobby/role average), team shares, carry-loss rate, and hidden-MMR SR asymmetry."""
    f = _filter(mode, season)
    if hero:
        wanted = hero.lower().strip()
        hid = next((int(k) for k, v in names._heroes().items() if wanted in v.lower()), None)
        if hid is None:
            return f"No hero matching '{hero}'."
        f = Filter(mode=f.mode, season_from=f.season_from, season_to=f.season_to, hero=hid)
    with _con() as con:
        data = analysis_impact.summary(con, f)
    if not data["games"] or not data["overall"]:
        return "No matches with full lobby data for that filter."
    ov = data["overall"]
    lines = [
        f"Impact ({mode}"
        + (f", {names.season_label(season)}" if season is not None else "")
        + f", {data['games']} games):",
        f"Overall: {ov['score']}/100 (last 20: {ov['recent_score']}, wins: {ov['win_score']}, losses: {ov['loss_score']})",
        f"Shares & pace: {ov['dmg_share']}% team dmg · {ov['heal_share']}% heal · {ov['blk_share']}% blk · {ov['kp']}% KP · {ov['d10']} deaths/10m · {ov['fh_conv']}% final-hit conv",
        f"Carry losses (score >= 62): {ov['carry_losses']} ({ov['carry_loss_pct']}% of losses) · Quiet wins (score <= 42): {ov['quiet_wins']} ({ov['quiet_win_pct']}% of wins)",
    ]
    mmr = data["mmr"]
    if mmr and mmr.get("sr_asymmetry") is not None:
        sign = "+" if mmr["sr_asymmetry"] >= 0 else ""
        rec_part = ""
        if mmr.get("recent_sr_asymmetry") is not None:
            rsign = "+" if mmr["recent_sr_asymmetry"] >= 0 else ""
            rec_part = f" (last 20: +{mmr['recent_win_sr']} / {mmr['recent_loss_sr']} = {rsign}{mmr['recent_sr_asymmetry']})"
        lines.append(
            f"MMR proxy ({mmr['sr_games']} SR games): avg win +{mmr['avg_win_sr']} SR, avg loss {mmr['avg_loss_sr']} SR "
            f"(net {sign}{mmr['sr_asymmetry']}){rec_part}"
        )
    if not hero and data["by_hero"]:
        lines.append("By hero (top by games):")
        for h in data["by_hero"][: max(1, min(int(limit), 20))]:
            wr = round(100 * h["wins"] / h["games"]) if h["games"] else 0
            lines.append(
                f"- {h['hero']} ({h['role']}): {h['score']}/100 over {h['games']}g ({wr}% WR, {h['kp']}% KP, {h['d10']} d/10m)"
            )
    return "\n".join(lines)


def _status_path() -> Path:
    return config.data_dir() / "update_status.json"


def _read_status() -> dict[str, Any] | None:
    try:
        raw = json.loads(_status_path().read_text())
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def _write_status(data: dict[str, Any]) -> None:
    path = _status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _run_background_update(modes: list[int], limit: int | None) -> None:
    from rivals_atlas import openssl_fix  # noqa: F401
    from rivals_atlas.ingest import fetch

    base = config.data_dir()
    st = config.load_settings(base)
    profile = str(st.get("profile_id") or "")
    names_list = [_MODE_NAMES.get(m, str(m)) for m in modes]
    state: dict[str, Any] = {
        "pid": os.getpid(),
        "state": "running",
        "modes": names_list,
        "current_mode": names_list[0] if names_list else "",
        "stage": "starting",
        "message": "Starting update…",
        "started_at": time.time(),
        "finished_at": None,
        "results": [],
        "error": "",
    }
    _write_status(state)
    try:
        for idx, mode_id in enumerate(modes):
            label = _MODE_NAMES.get(mode_id, str(mode_id))
            state["current_mode"] = label
            state["stage"] = "fetching"
            state["message"] = f"Fetching {label} matches…"
            _write_status(state)

            def _progress(p: dict[str, Any], _label: str = label) -> None:
                state["current_mode"] = _label
                state["stage"] = str(p.get("stage") or "fetching")
                state["message"] = str(p.get("message") or "")
                _write_status(state)

            res = fetch.run(
                profile,
                mode_id,
                base,
                limit,
                pace="gentle",
                refresh=(idx == 0),
                progress=_progress,
            )
            state["results"].append(f"{label}: {res}")
            _write_status(state)
        state["state"] = "done"
        state["stage"] = "done"
        state["message"] = "; ".join(state["results"]) or "Up to date."
        state["finished_at"] = time.time()
        _write_status(state)
    except Exception as exc:  # noqa: BLE001 - background update must record any failure in status
        state["state"] = "error"
        state["stage"] = "error"
        state["error"] = str(exc)
        state["message"] = f"Stopped: {exc}"
        state["finished_at"] = time.time()
        _write_status(state)


def update_data(mode: str = "ranked", limit: int | None = None) -> str:
    """Start a background update of latest Rivals Atlas match history, hero meta, and new hero names/roles from rivalsmeta for ranked, quick, or both."""
    chosen = _UPDATE_MODES.get(mode.lower().strip())
    if not chosen:
        return "Choose mode: ranked, quick, or both."
    base = config.data_dir()
    st = config.load_settings(base)
    if not st.get("profile_id") or not st.get("consent_at"):
        return "No saved Rivals Atlas profile or consent yet. Run `rivals-atlas fetch --profile <id> --yes` once first."
    existing = _read_status()
    if existing and existing.get("state") == "running" and _pid_alive(existing.get("pid")):
        return (
            f"An update is already running for {', '.join(existing.get('modes') or [])} "
            f"({existing.get('current_mode', '')}: {existing.get('message', 'working')})."
        )
    cmd = [
        sys.executable,
        "-m",
        "rivals_atlas.mcp_server",
        "--bg-update",
        ",".join(str(m) for m in chosen),
    ]
    if limit is not None and int(limit) > 0:
        cmd += ["--limit", str(int(limit))]
    proc = subprocess.Popen(
        cmd,
        cwd=str(base.parent),
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    label = "ranked and quick" if len(chosen) > 1 else _MODE_NAMES[chosen[0]]
    return (
        f"Started updating Rivals Atlas data in the background for {label} matches (PID {proc.pid}). "
        "It will fetch new matches, sync any new hero names/roles, import them, and rebuild the graph; "
        "ask for update_status to check progress."
    )


def update_status() -> str:
    """Check whether a background Rivals Atlas data update is running, finished, or failed, with latest progress."""
    st = _read_status()
    if not st:
        return "No background update has been run yet."
    state = str(st.get("state") or "unknown")
    modes = ", ".join(st.get("modes") or [])
    if state == "running" and not _pid_alive(st.get("pid")):
        state = "stopped"
    if state == "running":
        return f"Updating ({modes}) — {st.get('current_mode', '')}: {st.get('message', 'working')}."
    if state == "done":
        when = _when(st["finished_at"]) if st.get("finished_at") else "recently"
        return f"Last update ({modes}) finished {when}: {st.get('message', 'done')}."
    if state == "error":
        return f"Last update ({modes}) stopped with an error: {st.get('error') or st.get('message', 'unknown error')}."
    return f"Last update ({modes}) ended unexpectedly (last message: {st.get('message', 'none')})."


TOOLS: dict[str, tuple[Callable[..., str], dict[str, Any]]] = {
    "overview": (overview, {"mode": MODE_ARG, "season": SEASON_ARG}),
    "recent_matches": (
        recent_matches,
        {
            "count": {"type": "integer", "minimum": 1, "maximum": 50},
            "mode": MODE_ARG,
            "season": SEASON_ARG,
            "hero": {"type": "string", "description": "Optional hero name filter"},
        },
    ),
    "heroes": (heroes, {"name": {"type": "string"}, "mode": MODE_ARG, "season": SEASON_ARG}),
    "maps": (maps, {"mode": MODE_ARG, "season": SEASON_ARG}),
    "insights": (
        insights,
        {
            "mode": MODE_ARG,
            "season": SEASON_ARG,
            "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        },
    ),
    "patterns": (patterns, {"mode": MODE_ARG, "season": SEASON_ARG}),
    "seasons": (seasons, {"mode": MODE_ARG}),
    "matchups": (
        matchups,
        {
            "hero": {"type": "string", "description": "Hero name to inspect best/worst matchups for"},
            "rel": {
                "type": "string",
                "enum": ["COUNTER", "SYNERGY"],
                "description": "COUNTER (enemy) or SYNERGY (ally)",
            },
            "mode": MODE_ARG,
        },
    ),
    "bans": (
        bans,
        {
            "season": SEASON_ARG,
            "limit": {"type": "integer", "minimum": 1, "maximum": 30},
        },
    ),
    "squad": (
        squad,
        {
            "mode": MODE_ARG,
            "min_games": {"type": "integer", "minimum": 2, "maximum": 100},
        },
    ),
    "impact": (
        impact,
        {
            "mode": MODE_ARG,
            "season": SEASON_ARG,
            "hero": {"type": "string", "description": "Optional hero name filter"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
    ),
    "update_data": (
        update_data,
        {
            "mode": {
                "type": "string",
                "enum": ["ranked", "quick", "both"],
                "description": "Which match mode to fetch: ranked (default), quick, or both",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "description": "Optional maximum number of new matches to fetch per mode",
            },
        },
    ),
    "update_status": (update_status, {}),
}


TABLES: dict[str, Callable[..., dict[str, Any] | None]] = {"seasons": _seasons_table}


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


def _in_season(fn: Callable[..., str], args: dict[str, Any]) -> str:
    asked = f"Season {float(args['season']):g}"
    season = names.season_id(args["season"])
    mode = args.get("mode", "ranked")
    kind = "" if mode == "all" else f"{mode} "
    with _con() as con:
        played = season is not None and bool(_own_rows(con, _filter(mode, season), 1))
        latest = _own_rows(con, _filter(mode), 1)
    if played:
        return f"{asked}, {kind}matches only.\n" + fn(**{**args, "season": season})
    if not latest:
        return f"No {kind}matches stored."
    return (
        f"No {kind}matches stored for {asked}. The latest {kind}match was "
        f"{_when(latest[0]['played_at'])}, in {names.season_label(latest[0]['season'])}."
    )


def _call(params: dict[str, Any]) -> dict[str, Any]:
    fn, props = TOOLS[params["name"]]
    args = {k: v for k, v in (params.get("arguments") or {}).items() if k in props}
    try:
        text, failed = _in_season(fn, args) if args.get("season") is not None else fn(**args), False
        table = TABLES[params["name"]](**args) if params["name"] in TABLES else None
    except (TypeError, ValueError, sqlite3.Error) as exc:
        text, failed, table = f"The tool failed: {exc}", True, None
    labelled = {"structuredContent": table} if table else {}
    return {
        "content": [{"type": "text", "text": text}],
        **labelled,
        "isError": failed,
        "resultType": "complete",
    }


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
    if len(sys.argv) >= 3 and sys.argv[1] == "--bg-update":
        modes = [int(x) for x in sys.argv[2].split(",") if x.strip().isdigit()]
        limit = int(sys.argv[4]) if len(sys.argv) >= 5 and sys.argv[3] == "--limit" else None
        _run_background_update(modes or [2], limit)
        return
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


if __name__ == "__main__":
    main()
