import json
import math
import random
import time
import urllib.request
from datetime import datetime
from itertools import combinations
from zoneinfo import ZoneInfo

PLAYERS_FILE = "players.json"
DAILY_FILE = "daily.json"
UK_TZ = ZoneInfo("Europe/London")

# Per-position bucket mix for a 5-player slice: (low_goals, mid_goals, high_goals)
BUCKET_MIX = {
    "ATT": (2, 2, 1),
    "MID": (2, 2, 1),
    "DEF": (2, 2, 1),
}


def fetch_tm_career_goals(tm_id: str) -> int | None:
    """
    Attempts to fetch senior competition goals from Transfermarkt's public JSON
    endpoint. Returns None if unavailable so cached stats stay intact.
    """
    url = f"https://www.transfermarkt.co.uk/ceapi/player/{tm_id}/performance"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; GoalLine5Bot/1.0)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            total = sum(
                comp.get("goals", 0)
                for comp in data.get("competitions", [])
                if isinstance(comp.get("goals"), int)
            )
            return total if total > 0 else None
    except Exception:
        return None


def player_weight(player: dict) -> float:
    """
    Computes a sampling weight from appearances and peak market value so boards
    stay recognizable without completely starving lower-league or cult-hero spanners.
    """
    apps = max(1, int(player.get("apps", 150)))
    peak_val = max(0.0, float(player.get("peak_market_value_eur", 0.0)))

    app_score = (apps / 150.0) ** 1.35
    value_score = math.log10(peak_val / 250_000.0 + 10.0) if peak_val > 0 else 1.0
    return max(0.15, app_score * value_score)


def refresh_active_players(players: list[dict], sample_size: int = 12) -> list[dict]:
    """Refreshes a small subset of active, recognizable players each night."""
    active = [p for p in players if not p.get("retired", False) and p.get("tm_id")]
    if not active:
        return players

    weights = [player_weight(p) for p in active]
    count = min(sample_size, len(active))
    chosen = random.choices(active, weights=weights, k=count)

    seen_ids = set()
    for player in chosen:
        tm_id = str(player["tm_id"])
        if tm_id in seen_ids:
            continue
        seen_ids.add(tm_id)

        updated_goals = fetch_tm_career_goals(tm_id)
        if updated_goals is not None and updated_goals >= int(player.get("goals", 0)):
            player["goals"] = updated_goals
        time.sleep(1.2)

    return players


def weighted_sample_without_replacement(pool: list[dict], k: int) -> list[dict]:
    """Weighted sampling without replacement (Efraimidis-Spirakis style)."""
    if len(pool) <= k:
        return list(pool)

    scored = []
    for item in pool:
        w = max(1e-6, player_weight(item))
        u = random.random()
        key = u ** (1.0 / w)
        scored.append((key, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:k]]


def pick_with_spanners(players: list[dict], pos: str, recent_names: set[str]) -> list[dict]:
    """
    Splits a position's eligible pool into low/mid/high career-goal buckets and
    weighted-samples each bucket to inject spanners.
    """
    pool = [p for p in players if p.get("pos") == pos and p.get("name") not in recent_names]
    if len(pool) < 5:
        pool = [p for p in players if p.get("pos") == pos]

    pool.sort(key=lambda p: int(p.get("goals", 0)))
    n = len(pool)

    low_cut = max(1, int(n * 0.35))
    high_cut = max(low_cut + 1, int(n * 0.75))

    low_bucket = pool[:low_cut]
    mid_bucket = pool[low_cut:high_cut] or pool
    high_bucket = pool[high_cut:] or pool

    low_k, mid_k, high_k = BUCKET_MIX[pos]
    picks = []
    used_names = set()

    for bucket, k in ((low_bucket, low_k), (mid_bucket, mid_k), (high_bucket, high_k)):
        candidates = [p for p in bucket if p["name"] not in used_names]
        chosen = weighted_sample_without_replacement(candidates, min(k, len(candidates)))
        picks.extend(chosen)
        used_names.update(p["name"] for p in chosen)

    if len(picks) < 5:
        remaining = [p for p in pool if p["name"] not in used_names]
        picks.extend(weighted_sample_without_replacement(remaining, 5 - len(picks)))

    random.shuffle(picks)
    return picks[:5]


def build_daily_puzzle(players: list[dict], puzzle_number: int, recent_names: set[str]) -> dict:
    atts = pick_with_spanners(players, "ATT", recent_names)
    mids = pick_with_spanners(players, "MID", recent_names)
    defs = pick_with_spanners(players, "DEF", recent_names)

    combo_sums = []
    for a1, a2 in combinations(atts, 2):
        for m1, m2 in combinations(mids, 2):
            for d1 in defs:
                combo_sums.append(
                    int(a1["goals"]) + int(a2["goals"]) + int(m1["goals"]) + int(m2["goals"]) + int(d1["goals"])
                )

    combo_sums.sort()
    low_idx = int(len(combo_sums) * 0.2)
    high_idx = max(low_idx + 1, int(len(combo_sums) * 0.8))
    raw_target = random.choice(combo_sums[low_idx:high_idx])

    rounded_target = round(raw_target / 5) * 5
    closest_exact = min(combo_sums, key=lambda x: abs(x - rounded_target))
    target = (
        rounded_target
        if abs(closest_exact - rounded_target) <= max(5, int(rounded_target * 0.01))
        else closest_exact
    )

    today_uk = datetime.now(UK_TZ).strftime("%Y-%m-%d")

    board = [
        {
            "id": idx,
            "name": p["name"],
            "pos": p["pos"],
            "nat": p.get("nat", "Unknown"),
            "club": p.get("club", "Transfermarkt"),
            "goals": int(p["goals"]),
            "apps": int(p.get("apps", 0)),
            "peakMarketValueEur": int(p.get("peak_market_value_eur", 0)),
        }
        for idx, p in enumerate(atts + mids + defs, start=1)
    ]

    return {
        "puzzleNumber": puzzle_number,
        "date": today_uk,
        "timezone": "Europe/London",
        "target": target,
        "tolerancePct": 5,
        "formation": {"ATT": 2, "MID": 2, "DEF": 1},
        "players": board,
    }


def main():
    with open(PLAYERS_FILE, "r", encoding="utf-8") as f:
        players = json.load(f)

    puzzle_number = 1
    recent_names = set()
    try:
        with open(DAILY_FILE, "r", encoding="utf-8") as f:
            prev = json.load(f)
            puzzle_number = int(prev.get("puzzleNumber", 0)) + 1
            recent_names = {p["name"] for p in prev.get("players", [])}
    except FileNotFoundError:
        pass

    players = refresh_active_players(players, sample_size=12)
    with open(PLAYERS_FILE, "w", encoding="utf-8") as f:
        json.dump(players, f, indent=2, ensure_ascii=False)

    daily_puzzle = build_daily_puzzle(players, puzzle_number, recent_names)
    with open(DAILY_FILE, "w", encoding="utf-8") as f:
        json.dump(daily_puzzle, f, indent=2, ensure_ascii=False)

    print(
        f"Generated Puzzle #{puzzle_number} for {daily_puzzle['date']} "
        f"(Europe/London, Target: {daily_puzzle['target']})"
    )


if __name__ == "__main__":
    main()
