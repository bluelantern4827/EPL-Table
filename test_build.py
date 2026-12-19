#!/usr/bin/env python3
"""Offline self-test: builds the page from made-up API responses.

Run with:  python test_build.py
No API key or internet needed.
"""
import json
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import update

HERE = Path(__file__).resolve().parent

# (id, official name, short name, tla) in the style football-data.org uses
TEAMS = [
    (57, "Arsenal FC", "Arsenal", "ARS"), (58, "Aston Villa FC", "Aston Villa", "AVL"),
    (1044, "AFC Bournemouth", "Bournemouth", "BOU"), (402, "Brentford FC", "Brentford", "BRE"),
    (397, "Brighton & Hove Albion FC", "Brighton Hove", "BHA"), (61, "Chelsea FC", "Chelsea", "CHE"),
    (1076, "Coventry City FC", "Coventry City", "COV"), (354, "Crystal Palace FC", "Crystal Palace", "CRY"),
    (62, "Everton FC", "Everton", "EVE"), (63, "Fulham FC", "Fulham", "FUL"),
    (341, "Leeds United FC", "Leeds United", "LEE"), (64, "Liverpool FC", "Liverpool", "LIV"),
    (65, "Manchester City FC", "Man City", "MCI"), (66, "Manchester United FC", "Man United", "MUN"),
    (67, "Newcastle United FC", "Newcastle", "NEW"), (351, "Nottingham Forest FC", "Nottingham", "NOT"),
    (71, "Sunderland AFC", "Sunderland", "SUN"), (73, "Tottenham Hotspur FC", "Tottenham", "TOT"),
    (563, "West Ham United FC", "West Ham", "WHU"), (76, "Wolverhampton Wanderers FC", "Wolverhampton", "WOL"),
]
CFG = json.loads((HERE / "picks.json").read_text(encoding="utf-8"))


def team(tid):
    _, name, short, tla = next(t for t in TEAMS if t[0] == tid)
    return {"id": tid, "name": name, "shortName": short, "tla": tla}


def make_matches(seed=7, matchdays=12):
    rng = random.Random(seed)
    ids = [t[0] for t in TEAMS]
    out = []
    start = datetime(2026, 8, 22, 14, 0, tzinfo=timezone.utc)
    for md in range(matchdays):
        order = ids[:]
        rng.shuffle(order)
        for k in range(0, 20, 2):
            # a few kickoffs at 01:00 UTC the next day: still the previous evening in Chicago
            late = k == 0 and md % 3 == 0
            when = start + timedelta(days=7 * md + (1 if late else 0), hours=-13 if late else 0)
            if k in (2, 4):
                when += timedelta(days=1)
            out.append(
                {
                    "utcDate": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "FINISHED", "matchday": md + 1,
                    "homeTeam": team(order[k]), "awayTeam": team(order[k + 1]),
                    "score": {"fullTime": {"home": rng.randint(0, 4), "away": rng.randint(0, 3)}},
                }
            )
    return out


def standings_from(matches):
    stat = {t[0]: dict(p=0, w=0, d=0, l=0, gf=0, ga=0, pts=0) for t in TEAMS}
    for m in matches:
        h, a = m["homeTeam"]["id"], m["awayTeam"]["id"]
        hg, ag = m["score"]["fullTime"]["home"], m["score"]["fullTime"]["away"]
        for tid, gf, ga in ((h, hg, ag), (a, ag, hg)):
            s = stat[tid]
            s["p"] += 1
            s["gf"] += gf
            s["ga"] += ga
            if gf > ga:
                s["w"] += 1
                s["pts"] += 3
            elif gf == ga:
                s["d"] += 1
                s["pts"] += 1
            else:
                s["l"] += 1
    order = sorted(stat, key=lambda i: (-stat[i]["pts"], -(stat[i]["gf"] - stat[i]["ga"]), -stat[i]["gf"], i))
    table = []
    for pos, tid in enumerate(order, 1):
        s = stat[tid]
        table.append(
            {"position": pos, "team": team(tid), "playedGames": s["p"], "won": s["w"], "draw": s["d"],
             "lost": s["l"], "goalsFor": s["gf"], "goalsAgainst": s["ga"],
             "goalDifference": s["gf"] - s["ga"], "points": s["pts"]}
        )
    return {
        "season": {"startDate": "2026-08-22", "endDate": "2027-05-30"},
        "standings": [{"type": "TOTAL", "table": table}],
    }


def check(cond, msg):
    print(("PASS  " if cond else "FAIL  ") + msg)
    if not cond:
        check.failed += 1


check.failed = 0
TEMPLATE = (HERE / "template.html").read_text(encoding="utf-8")
NOW = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
matches = make_matches()
standings = standings_from(matches)

# 1. Normal run: history rebuilt from match results
page, hist, warns, rows = update.build_site(CFG, standings, {"matches": matches}, [], NOW, TEMPLATE)
check(warns == [], f"replay agrees with the official table (warnings: {warns})")
check([r["points"] for r in rows] == sorted((r["points"] for r in rows), reverse=True), "leaderboard sorted by points")
check(len(hist) == 1 and hist[0]["date"] == "2026-11-14", "today's snapshot recorded")
check("{{" not in page, "no unfilled placeholders")
data = json.loads(page.split("var DATA = ")[1].split(";\n(function")[0].replace("<\\/", "</"))
check(len(data["labels"]) >= 13 and data["labels"][0] == "Start", f"chart has {len(data['labels'])} points starting at Start")
last_pts = {p["initials"]: p["points"][-1] for p in data["players"]}
check(last_pts == {r["initials"]: r["points"] for r in rows}, "last chart point equals the leaderboard")
check(all(p["rank"][0] == 1 for p in data["players"]), "everyone ties for 1st at the start")
check(page.count('class="tag"') == 15, "15 picked teams are tagged in the table")

# 2. Late-night kickoff lands on the Chicago date, not the UTC date
tz = update.ZoneInfo("America/Chicago")
snaps = update.replay([matches[0]], update.resolve_picks(CFG["players"], update.parse_table(standings)), tz)
check(snaps[1]["date"] == "2026-08-22", f"01:00 UTC kickoff counted on {snaps[1]['date']} Chicago time")

# 3. Matches endpoint unavailable: fall back to daily snapshots, no duplicates on a same-day rerun
page1, h1, w1, _ = update.build_site(CFG, standings, None, [], NOW, TEMPLATE)
page2, h2, _, _ = update.build_site(CFG, standings, None, h1, NOW, TEMPLATE)
page3, h3, _, _ = update.build_site(CFG, standings, None, h2, NOW + timedelta(days=1), TEMPLATE)
check(len(h2) == 1 and len(h3) == 2, f"snapshot history: same day {len(h2)}, next day {len(h3)}")
check(any("snapshots" in w for w in w1), "fallback is reported in the log")
d3 = json.loads(page3.split("var DATA = ")[1].split(";\n(function")[0].replace("<\\/", "</"))
check(d3["labels"] == ["Nov 14", "Nov 15"], f"fallback chart labels {d3['labels']}")

# 4. Table disagrees with match results (e.g. a points deduction): warn, trust the table
bad = json.loads(json.dumps(standings))
for row in bad["standings"][0]["table"]:
    if row["team"]["tla"] == "ARS":
        row["points"] -= 3
_, _, w4, rows4 = update.build_site(CFG, bad, {"matches": matches}, [], NOW, TEMPLATE)
check(any("PA" in w for w in w4), "deduction is flagged")
check(next(r for r in rows4 if r["initials"] == "PA")["points"] == next(r for r in rows if r["initials"] == "PA")["points"] - 3,
      "leaderboard follows the official table")

# 5. Tie-break on goal difference
tie = json.loads(json.dumps(standings))
by_tla = {r["team"]["tla"]: r for r in tie["standings"][0]["table"]}
for r in tie["standings"][0]["table"]:
    r["points"], r["goalDifference"] = 10, 0
by_tla["ARS"]["goalDifference"] = 5       # PA: +5
by_tla["MCI"]["goalDifference"] = 3       # BS: +3
_, _, _, rows5 = update.build_site(CFG, tie, None, [], NOW, TEMPLATE)
check(rows5[0]["initials"] == "PA" and rows5[1]["initials"] == "BS", f"equal points, goal difference decides: {[r['initials'] for r in rows5[:2]]}")
check(rows5[0]["rank"] == 1 and rows5[1]["rank"] == 2, "ranks 1 and 2")
check(rows5[2]["rank"] == rows5[3]["rank"] == rows5[4]["rank"] == 3 and rows5[2]["tied"], "exact ties share a rank")

# 6. Bad picks give a clear error
for picks, needle in ((["Arsnal", "Brentford", "Sunderland"], "Teams in the table"), (["Manchester", "Brentford", "Sunderland"], "Could not find")):
    try:
        update.build_site({"players": {"PA": picks}}, standings, None, [], NOW, TEMPLATE)
        check(False, f"{picks[0]} should be rejected")
    except update.PickError as exc:
        check(needle in str(exc), f'"{picks[0]}" rejected: {str(exc)[:60]}...')
try:
    update.build_site({"players": {"PA": ["Arsenal", "Arsenal FC", "Chelsea"]}}, standings, None, [], NOW, TEMPLATE)
    check(False, "duplicate pick should be rejected")
except update.PickError:
    check(True, "duplicate pick rejected")
alias = update.resolve_picks({"X": ["Man City", "spurs", "ARS"]}, update.parse_table(standings))
check(len(alias[0]["team_ids"]) == 3, "nicknames and TLAs resolve")

# 7. Initials are HTML-escaped
evil, _, _, _ = update.build_site({"players": {"<b>": ["Arsenal", "Chelsea", "Everton"]}}, standings, None, [], NOW, TEMPLATE)
check("<b>" not in evil.split("<ol>")[1].split("</ol>")[0], "initials are escaped")

# 8. main() end to end with the API mocked out
tmp = Path(tempfile.mkdtemp())
for name in ("picks.json", "template.html", "history.json"):
    shutil.copy(HERE / name, tmp / name)
update.api_get = lambda path, params=None: standings if path.endswith("standings") else {"matches": matches}
code = update.main(root=tmp, now=NOW)
check(code == 0 and (tmp / "site" / "index.html").exists(), "main() writes site/index.html")
check(len(json.loads((tmp / "history.json").read_text())) == 1, "main() saves history.json")


def broken(path, params=None):
    raise update.ApiError("boom")


update.api_get = broken
(tmp / "site" / "index.html").write_text("old page")
check(update.main(root=tmp, now=NOW) == 1, "main() fails loudly when the API is down")
check((tmp / "site" / "index.html").read_text() == "old page", "a failed run leaves the old page alone")

print(f"\n{check.failed} failure(s)")
sys.exit(1 if check.failed else 0)
