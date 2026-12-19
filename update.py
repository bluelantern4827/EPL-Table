#!/usr/bin/env python3
"""Build the Premier League pick'em page.

Pulls the current table (and every finished match, when the API allows it) from
football-data.org, scores each player's picks, and writes site/index.html.

Needs the FOOTBALL_DATA_API_KEY environment variable.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
API = "https://api.football-data.org/v4"
COMPETITION = "PL"

# Common nicknames -> the normalized form of the official name.
ALIASES = {
    "man city": "manchester city",
    "man united": "manchester united",
    "man utd": "manchester united",
    "spurs": "tottenham hotspur",
    "tottenham": "tottenham hotspur",
    "wolves": "wolverhampton wanderers",
    "forest": "nottingham forest",
    "nottm forest": "nottingham forest",
    "villa": "aston villa",
    "palace": "crystal palace",
}
STOPWORDS = {"fc", "afc", "the"}


class ApiError(Exception):
    pass


class PickError(Exception):
    pass


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
def api_get(path, params=None):
    key = os.environ.get("FOOTBALL_DATA_API_KEY")
    if not key:
        raise ApiError("FOOTBALL_DATA_API_KEY is not set")
    try:
        resp = requests.get(
            f"{API}{path}",
            headers={"X-Auth-Token": key},
            params=params,
            timeout=30,
        )
    except requests.RequestException as exc:
        raise ApiError(f"Could not reach football-data.org: {exc.__class__.__name__}") from exc
    if resp.status_code == 429:
        raise ApiError("football-data.org rate limit hit (429); try again in a minute")
    if not resp.ok:
        raise ApiError(f"football-data.org returned {resp.status_code} for {path}: {resp.text[:200]}")
    return resp.json()


# --------------------------------------------------------------------------
# Parsing and picks
# --------------------------------------------------------------------------
def norm(text):
    text = text.lower().replace("&", " ").replace("'", "").replace("\u2019", "")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(w for w in text.split() if w not in STOPWORDS)


def parse_table(data):
    groups = data.get("standings") or []
    total = next((g for g in groups if g.get("type") == "TOTAL"), groups[0] if groups else None)
    if not total or not total.get("table"):
        raise ApiError("The standings response did not contain a table")
    teams = []
    for row in total["table"]:
        t = row["team"]
        teams.append(
            {
                "id": t["id"],
                "full": t["name"],
                "name": t.get("shortName") or t["name"],
                "tla": t.get("tla") or "",
                "pos": row["position"],
                "played": row["playedGames"],
                "won": row["won"],
                "draw": row["draw"],
                "lost": row["lost"],
                "gf": row["goalsFor"],
                "ga": row["goalsAgainst"],
                "gd": row["goalDifference"],
                "pts": row["points"],
            }
        )
    return teams


def season_label(data):
    try:
        s = data["season"]
        return f"{s['startDate'][:4]}\u2013{s['endDate'][2:4]}"
    except (KeyError, TypeError):
        return ""


def resolve_picks(cfg_players, teams):
    keys = {t["id"]: {k for k in (norm(t["full"]), norm(t["name"]), norm(t["tla"])) if k} for t in teams}
    listing = ", ".join(sorted(t["full"] for t in teams))
    players = []
    for index, (initials, picks) in enumerate(cfg_players.items()):
        if len(picks) != 3:
            print(f"WARNING: {initials} has {len(picks)} picks, not 3", file=sys.stderr)
        ids = []
        for pick in picks:
            want = norm(pick)
            want = ALIASES.get(want, want)
            exact = [t for t in teams if want in keys[t["id"]]]
            if len(exact) == 1:
                match = exact[0]
            elif len(exact) > 1:
                raise PickError(f'"{pick}" ({initials}) matches more than one team. Use the full name.')
            else:
                prefix = [t for t in teams if any(k.startswith(want + " ") for k in keys[t["id"]])]
                if len(prefix) != 1:
                    raise PickError(
                        f'Could not find a team matching "{pick}" ({initials}). '
                        f"Teams in the table: {listing}"
                    )
                match = prefix[0]
            if match["id"] in ids:
                raise PickError(f'{initials} picked {match["full"]} twice')
            ids.append(match["id"])
        players.append({"initials": initials, "slot": index, "team_ids": ids})
    return players


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------
def assign_ranks(rows):
    """rows must already be sorted best-first and carry 'points' and 'gd'."""
    for i, row in enumerate(rows):
        if i and (row["points"], row["gd"]) == (rows[i - 1]["points"], rows[i - 1]["gd"]):
            row["rank"] = rows[i - 1]["rank"]
        else:
            row["rank"] = i + 1
    for row in rows:
        row["tied"] = sum(1 for r in rows if r["rank"] == row["rank"]) > 1
    return rows


def leaderboard(players, teams):
    by_id = {t["id"]: t for t in teams}
    rows = []
    for p in players:
        picked = sorted((by_id[i] for i in p["team_ids"]), key=lambda t: -t["pts"])
        rows.append(
            {
                "initials": p["initials"],
                "slot": p["slot"],
                "points": sum(t["pts"] for t in picked),
                "gd": sum(t["gd"] for t in picked),
                "teams": [{"name": t["name"], "pts": t["pts"]} for t in picked],
            }
        )
    rows.sort(key=lambda r: (-r["points"], -r["gd"], r["initials"]))
    return assign_ranks(rows)


def snapshot(key, players, stats):
    return {
        "date": key,
        "players": {
            p["initials"]: {
                "points": sum(stats[i]["pts"] for i in p["team_ids"]),
                "gd": sum(stats[i]["gd"] for i in p["team_ids"]),
            }
            for p in players
        },
    }


def replay(matches, players, tz):
    """Rebuild every player's running total from finished matches."""
    picked = {i for p in players for i in p["team_ids"]}
    by_day = defaultdict(list)
    for m in matches:
        if m.get("status") not in ("FINISHED", "AWARDED"):
            continue
        full = (m.get("score") or {}).get("fullTime") or {}
        if full.get("home") is None or full.get("away") is None:
            continue
        kickoff = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).astimezone(tz)
        by_day[kickoff.date()].append((m["homeTeam"]["id"], m["awayTeam"]["id"], full["home"], full["away"]))
    if not by_day:
        return None
    stats = defaultdict(lambda: {"pts": 0, "gd": 0})
    snaps = [snapshot("start", players, stats)]
    for day in sorted(by_day):
        for home, away, hg, ag in by_day[day]:
            for tid, gf, ga in ((home, hg, ag), (away, ag, hg)):
                if tid not in picked:
                    continue
                stats[tid]["gd"] += gf - ga
                stats[tid]["pts"] += 3 if gf > ga else 1 if gf == ga else 0
        snaps.append(snapshot(day.isoformat(), players, stats))
    return snaps


def upsert(history, snap):
    kept = [s for s in history if s["date"] != snap["date"]]
    kept.append(snap)
    return sorted(kept, key=lambda s: s["date"])


def day_label(key):
    if key == "start":
        return "Start"
    d = date.fromisoformat(key)
    return f"{d:%b} {d.day}"


def chart_data(snaps, players):
    names = [p["initials"] for p in players]
    ranks = []
    for s in snaps:
        if all(n in s["players"] for n in names):
            rows = sorted(
                ({"initials": n, **s["players"][n]} for n in names),
                key=lambda r: (-r["points"], -r["gd"], r["initials"]),
            )
            assign_ranks(rows)
            ranks.append({r["initials"]: r["rank"] for r in rows})
        else:
            ranks.append({})
    return {
        "labels": [day_label(s["date"]) for s in snaps],
        "players": [
            {
                "initials": p["initials"],
                "slot": p["slot"],
                "points": [s["players"].get(p["initials"], {}).get("points") for s in snaps],
                "rank": [r.get(p["initials"]) for r in ranks],
            }
            for p in players
        ],
    }


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------
def esc(value):
    return html.escape(str(value), quote=True)


def fmt_gd(n):
    return f"+{n}" if n > 0 else str(n).replace("-", "\u2212")


def render_leaderboard(rows):
    out = []
    for r in rows:
        teams = " \u00b7 ".join(f'<span class="t">{esc(t["name"])} {t["pts"]}</span>' for t in r["teams"])
        rank = f"{r['rank']}{'=' if r['tied'] else ''}"
        out.append(
            f'<li class="row{" lead" if r["rank"] == 1 else ""}">'
            f'<span class="rk">{rank}</span>'
            f'<div class="who"><span class="name"><i class="dot s{r["slot"] % 5}"></i>{esc(r["initials"])}</span>'
            f"<small>{teams}</small></div>"
            f'<span class="num">{r["points"]}</span>'
            f'<span class="num sub">{fmt_gd(r["gd"])}</span></li>'
        )
    return "\n".join(out)


def render_table(teams, players):
    owners = defaultdict(list)
    for p in players:
        for tid in p["team_ids"]:
            owners[tid].append(p)
    out = []
    for t in teams:
        tags = "".join(
            f'<span class="tag"><i class="dot s{p["slot"] % 5}"></i>{esc(p["initials"])}</span>'
            for p in owners.get(t["id"], [])
        )
        out.append(
            "<tr>"
            f'<td class="pos">{t["pos"]}</td>'
            f'<td class="team"><span class="tn">{esc(t["name"])}</span>{tags}</td>'
            f'<td>{t["played"]}</td>'
            f'<td class="x">{t["won"]}</td><td class="x">{t["draw"]}</td><td class="x">{t["lost"]}</td>'
            f'<td class="x">{t["gf"]}</td><td class="x">{t["ga"]}</td>'
            f'<td>{fmt_gd(t["gd"])}</td>'
            f'<td class="pts">{t["pts"]}</td>'
            "</tr>"
        )
    return "\n".join(out)


def stamp(now, tz):
    local = now.astimezone(tz)
    return f"{local:%b} {local.day}, {local.hour % 12 or 12}:{local:%M} {local:%p} {local:%Z}"


# --------------------------------------------------------------------------
# Putting it together
# --------------------------------------------------------------------------
def build_site(cfg, standings, matches, history, now, template):
    """Returns (html, new_history, warnings, leaderboard_rows). Raises PickError / ApiError."""
    tz = ZoneInfo(cfg.get("timezone", "America/Chicago"))
    teams = parse_table(standings)
    players = resolve_picks(cfg["players"], teams)
    rows = leaderboard(players, teams)
    warnings = []

    today = {
        "date": now.astimezone(tz).date().isoformat(),
        "players": {r["initials"]: {"points": r["points"], "gd": r["gd"]} for r in rows},
    }
    new_history = upsert(history, today)

    snaps = None
    if matches is not None:
        snaps = replay(matches.get("matches", []), players, tz)
        if snaps:
            final = snaps[-1]["players"]
            for r in rows:
                got = final[r["initials"]]
                if (got["points"], got["gd"]) != (r["points"], r["gd"]):
                    warnings.append(
                        f"{r['initials']}: match results add up to {got['points']} pts / {got['gd']} GD but the "
                        f"table says {r['points']} / {r['gd']} (a points deduction or a missing match?). "
                        "The leaderboard uses the table."
                    )
    if not snaps or len(snaps) < 2:
        snaps = new_history
        warnings.append("Using saved daily snapshots for the graph (match history was not available).")

    page = (
        template.replace("{{TITLE}}", esc(cfg.get("title", "Premier League Pick'em")))
        .replace("{{SEASON}}", esc(season_label(standings)))
        .replace("{{UPDATED}}", esc(stamp(now, tz)))
        .replace("{{LEADERBOARD}}", render_leaderboard(rows))
        .replace("{{TABLE}}", render_table(teams, players))
        .replace("{{CHART_DATA}}", json.dumps(chart_data(snaps, players)).replace("</", "<\\/"))
    )
    if "{{" in page:
        raise RuntimeError("template.html still has an unfilled {{placeholder}}")
    return page, new_history, warnings, rows


def main(root=ROOT, out_dir=None, now=None):
    root = Path(root)
    out_dir = Path(out_dir) if out_dir else root / "site"
    cfg = json.loads((root / "picks.json").read_text(encoding="utf-8"))
    template = (root / "template.html").read_text(encoding="utf-8")
    history_path = root / "history.json"
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
    now = now or datetime.now(timezone.utc)

    try:
        standings = api_get(f"/competitions/{COMPETITION}/standings")
    except ApiError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    try:
        matches = api_get(f"/competitions/{COMPETITION}/matches", {"status": "FINISHED"})
    except ApiError as exc:
        print(f"WARNING: could not load match history ({exc})", file=sys.stderr)
        matches = None

    try:
        page, new_history, warnings, rows = build_site(cfg, standings, matches, history, now, template)
    except (PickError, ApiError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(page, encoding="utf-8")
    history_path.write_text(json.dumps(new_history, indent=1) + "\n", encoding="utf-8")

    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    print("Standings:")
    for r in rows:
        print(f"  {r['rank']}{'=' if r['tied'] else ' '} {r['initials']:<4} {r['points']:>4} pts  GD {fmt_gd(r['gd'])}")
    print(f"Wrote {out_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
