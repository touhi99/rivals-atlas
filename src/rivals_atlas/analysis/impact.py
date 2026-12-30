"""Lobby-relative Impact Score, team share, and hidden-MMR proxy computed from stored match_players rows.

Everything here uses the 12-player scoreboard data already in rivals.db (damage, healing, blocked, final hits,
solo kills, hit rate, deaths, rank level, and SR delta) — no external replay API required.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from typing import Any

from rivals_atlas.analysis import stats
from rivals_atlas.core import names
from rivals_atlas.core.filters import Filter

MIN_DURATION = 60
CARRY_THRESHOLD = 62.0
QUIET_THRESHOLD = 42.0


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _z(val: float, values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    var = sum((x - mean) ** 2 for x in values) / len(values)
    sd = math.sqrt(var)
    if sd < 1e-6:
        return 0.0
    return _clamp((val - mean) / sd, -2.5, 2.5)


def _match_impact(
    self_row: sqlite3.Row,
    lobby: list[sqlite3.Row],
    duration: float,
) -> dict[str, Any]:
    scale = 600.0 / max(duration, MIN_DURATION)
    role = names.role_id(self_row["hero_id"])

    # Compare against same-role peers in the lobby when at least 3 exist, otherwise the full lobby.
    peers = [r for r in lobby if names.role_id(r["hero_id"]) == role] if role else []
    pool = peers if len(peers) >= 3 else lobby

    def rate10(row: sqlite3.Row, col: str) -> float:
        return float(row[col] or 0) * scale

    def ka10(row: sqlite3.Row) -> float:
        return float((row["k"] or 0) + (row["a"] or 0)) * scale

    z_dmg = _z(rate10(self_row, "damage"), [rate10(r, "damage") for r in pool])
    z_heal = _z(rate10(self_row, "heal"), [rate10(r, "heal") for r in pool])
    z_blk = _z(rate10(self_row, "taken"), [rate10(r, "taken") for r in pool])
    z_fh = _z(rate10(self_row, "last_kills"), [rate10(r, "last_kills") for r in pool])
    z_d = _z(rate10(self_row, "d"), [rate10(r, "d") for r in pool])
    z_a = _z(rate10(self_row, "a"), [rate10(r, "a") for r in pool])
    z_ka = _z(ka10(self_row), [ka10(r) for r in pool])
    z_hit = _z(float(self_row["hit_rate"] or 0), [float(r["hit_rate"] or 0) for r in pool])

    if role == 2:  # Duelist
        composite = 0.30 * z_fh + 0.25 * z_dmg + 0.20 * z_ka - 0.20 * z_d + 0.05 * z_hit
    elif role == 3:  # Strategist
        composite = 0.35 * z_heal + 0.25 * z_a - 0.25 * z_d + 0.15 * z_dmg
    elif role == 1:  # Vanguard
        composite = 0.30 * z_blk + 0.25 * z_dmg + 0.20 * z_fh - 0.25 * z_d
    else:
        total_out = [rate10(r, "damage") + rate10(r, "heal") + 0.5 * rate10(r, "taken") for r in pool]
        self_out = rate10(self_row, "damage") + rate10(self_row, "heal") + 0.5 * rate10(self_row, "taken")
        composite = 0.25 * _z(self_out, total_out) + 0.25 * z_fh + 0.25 * z_ka - 0.25 * z_d

    score = round(_clamp(50.0 + 18.0 * composite, 0.0, 100.0), 1)

    team = [r for r in lobby if r["camp"] == self_row["camp"]]
    team_dmg = sum(float(r["damage"] or 0) for r in team)
    team_heal = sum(float(r["heal"] or 0) for r in team)
    team_blk = sum(float(r["taken"] or 0) for r in team)
    team_kills = sum(int(r["k"] or 0) for r in team)

    k = int(self_row["k"] or 0)
    a = int(self_row["a"] or 0)
    fh = int(self_row["last_kills"] or 0)

    other_levels = [
        int(r["level"]) for r in lobby if r["player_id"] != self_row["player_id"] and (r["level"] or 0) > 0
    ]
    self_level = int(self_row["level"] or 0)
    lobby_delta = (
        (sum(other_levels) / len(other_levels) - self_level) if (other_levels and self_level > 0) else None
    )

    return {
        "match_uid": self_row["match_uid"],
        "hero_id": int(self_row["hero_id"]),
        "hero": names.hero_name(self_row["hero_id"]),
        "role": names.role_name(self_row["hero_id"]),
        "result": self_row["result"],
        "score": score,
        "dmg_share": round(100.0 * float(self_row["damage"] or 0) / team_dmg, 1) if team_dmg > 0 else 0.0,
        "heal_share": round(100.0 * float(self_row["heal"] or 0) / team_heal, 1) if team_heal > 0 else 0.0,
        "blk_share": round(100.0 * float(self_row["taken"] or 0) / team_blk, 1) if team_blk > 0 else 0.0,
        "kp": round(100.0 * min(1.0, (k + a) / team_kills), 1) if team_kills > 0 else 0.0,
        "fh_conv": round(100.0 * min(1.0, fh / k), 1) if k > 0 else 0.0,
        "d10": round(rate10(self_row, "d"), 2),
        "add_score": self_row["add_score"],
        "lobby_level_delta": round(lobby_delta, 2) if lobby_delta is not None else None,
    }


def summary(con: sqlite3.Connection, f: Filter, recent_n: int = 20) -> dict[str, Any]:
    """Compute overall impact score, per-hero breakdown, carry/quiet rates, and hidden-MMR proxy."""
    where, args = f.cond()
    own_rows = con.execute(
        f"""
        SELECT p.*, m.played_at, m.duration
        FROM match_players p
        JOIN matches m ON m.match_uid = p.match_uid
        WHERE p.is_self = 1 AND m.duration >= ? AND {where}
        ORDER BY m.played_at DESC
        """,
        [MIN_DURATION, *args],
    ).fetchall()

    if not own_rows:
        return {"games": 0, "overall": None, "by_hero": [], "mmr": None, "recent": []}

    uids = [r["match_uid"] for r in own_rows]
    # Fetch all 12-player rows for the filtered matches in chunks (SQLite variable limit safe).
    by_match: dict[str, list[sqlite3.Row]] = defaultdict(list)
    chunk = 500
    for i in range(0, len(uids), chunk):
        part = uids[i : i + chunk]
        ph = ",".join("?" * len(part))
        for r in con.execute(f"SELECT * FROM match_players WHERE match_uid IN ({ph})", part):
            by_match[r["match_uid"]].append(r)

    scored: list[dict[str, Any]] = []
    for r in own_rows:
        lobby = by_match.get(r["match_uid"])
        if not lobby or len(lobby) < 4:
            continue
        item = _match_impact(r, lobby, float(r["duration"] or MIN_DURATION))
        item["played_at"] = r["played_at"]
        scored.append(item)

    if not scored:
        return {"games": 0, "overall": None, "by_hero": [], "mmr": None, "recent": []}

    def _avg(vals: list[float]) -> float | None:
        return round(sum(vals) / len(vals), 1) if vals else None

    wins = [x for x in scored if x["result"] == "win"]
    losses = [x for x in scored if x["result"] == "loss"]
    carry_losses = [x for x in losses if x["score"] >= CARRY_THRESHOLD]
    quiet_wins = [x for x in wins if x["score"] <= QUIET_THRESHOLD]

    overall = {
        "score": _avg([x["score"] for x in scored]),
        "win_score": _avg([x["score"] for x in wins]),
        "loss_score": _avg([x["score"] for x in losses]),
        "recent_score": _avg([x["score"] for x in scored[:recent_n]]),
        "dmg_share": _avg([x["dmg_share"] for x in scored]),
        "heal_share": _avg([x["heal_share"] for x in scored]),
        "blk_share": _avg([x["blk_share"] for x in scored]),
        "kp": _avg([x["kp"] for x in scored]),
        "fh_conv": _avg([x["fh_conv"] for x in scored]),
        "d10": round(sum(x["d10"] for x in scored) / len(scored), 2),
        "carry_losses": len(carry_losses),
        "carry_loss_pct": round(100.0 * len(carry_losses) / len(losses), 1) if losses else 0.0,
        "quiet_wins": len(quiet_wins),
        "quiet_win_pct": round(100.0 * len(quiet_wins) / len(wins), 1) if wins else 0.0,
    }

    hero_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for x in scored:
        hero_groups[x["hero_id"]].append(x)

    by_hero = []
    for hid, items in hero_groups.items():
        by_hero.append(
            {
                "hero_id": hid,
                "hero": names.hero_name(hid),
                "role": names.role_name(hid),
                "games": len(items),
                "wins": sum(1 for x in items if x["result"] == "win"),
                "score": _avg([x["score"] for x in items]),
                "dmg_share": _avg([x["dmg_share"] for x in items]),
                "heal_share": _avg([x["heal_share"] for x in items]),
                "blk_share": _avg([x["blk_share"] for x in items]),
                "kp": _avg([x["kp"] for x in items]),
                "d10": round(sum(x["d10"] for x in items) / len(items), 2),
            }
        )
    by_hero.sort(key=lambda h: (-h["games"], -(h["score"] or 0)))

    # Hidden MMR proxy from ranked SR win/loss asymmetry and lobby rank delta
    win_sr = [float(x["add_score"]) for x in wins if x["add_score"] is not None and x["add_score"] > 0]
    loss_sr = [float(x["add_score"]) for x in losses if x["add_score"] is not None and x["add_score"] < 0]
    recent_win_sr = [
        float(x["add_score"])
        for x in scored[:recent_n]
        if x["result"] == "win" and x["add_score"] is not None and x["add_score"] > 0
    ]
    recent_loss_sr = [
        float(x["add_score"])
        for x in scored[:recent_n]
        if x["result"] == "loss" and x["add_score"] is not None and x["add_score"] < 0
    ]
    deltas = [x["lobby_level_delta"] for x in scored if x["lobby_level_delta"] is not None]

    mmr: dict[str, Any] | None = None
    if win_sr or loss_sr or deltas:
        avg_w = _avg(win_sr)
        avg_l = _avg(loss_sr)
        rec_w = _avg(recent_win_sr)
        rec_l = _avg(recent_loss_sr)
        asym = round(avg_w + avg_l, 1) if (avg_w is not None and avg_l is not None) else None
        rec_asym = round(rec_w + rec_l, 1) if (rec_w is not None and rec_l is not None) else None
        mmr = {
            "avg_win_sr": avg_w,
            "avg_loss_sr": avg_l,
            "sr_asymmetry": asym,
            "recent_win_sr": rec_w,
            "recent_loss_sr": rec_l,
            "recent_sr_asymmetry": rec_asym,
            "lobby_level_delta": round(sum(deltas) / len(deltas), 2) if deltas else None,
            "sr_games": len(win_sr) + len(loss_sr),
        }

    # Impact bands -> actual win rate (shows how strongly impact drives wins)
    band_defs = [
        ("Below avg (< 45)", lambda s: s < 45),
        ("Average (45–52)", lambda s: 45 <= s < 52),
        ("Strong (52–60)", lambda s: 52 <= s < 60),
        ("Carry (60+)", lambda s: s >= 60),
    ]
    bands = []
    for label, pred in band_defs:
        sub = [x for x in scored if pred(x["score"])]
        w = sum(1 for x in sub if x["result"] == "win")
        lo = sum(1 for x in sub if x["result"] == "loss")
        bands.append({"label": label, "games": len(sub), **stats.rate(w, lo)})

    # Rolling 10-game impact trend (chronological, downsampled to <= 80 points)
    chron = list(reversed(scored))
    win_size = min(10, max(3, len(chron) // 10))
    raw_trend = []
    for i in range(len(chron)):
        window = chron[max(0, i - win_size + 1) : i + 1]
        raw_trend.append(
            {
                "t": int(chron[i]["played_at"]),
                "score": round(sum(x["score"] for x in window) / len(window), 1),
                "match": chron[i]["score"],
                "hero": chron[i]["hero"],
                "result": chron[i]["result"],
            }
        )
    if len(raw_trend) > 80:
        step = len(raw_trend) / 80
        trend = [raw_trend[int(i * step)] for i in range(79)] + [raw_trend[-1]]
    else:
        trend = raw_trend

    return {
        "games": len(scored),
        "overall": overall,
        "by_hero": by_hero,
        "mmr": mmr,
        "bands": bands,
        "trend": trend,
        "recent": [
            {
                "match_uid": x["match_uid"],
                "played_at": x["played_at"],
                "hero_id": x["hero_id"],
                "hero": x["hero"],
                "role": x["role"],
                "result": x["result"],
                "score": x["score"],
                "kp": x["kp"],
                "d10": x["d10"],
            }
            for x in scored[:10]
        ],
    }
