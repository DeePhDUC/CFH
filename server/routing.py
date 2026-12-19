"""Repair-trip planner.

This is an *orienteering problem*: a mechanic leaves a base town with a limited driving
budget (km) and a limited number of repairs they can do in a day; choose and order
water points to maximise people who regain water, returning to base.
It is NP-hard, so we use a well-known heuristic: greedy insertion by
value / extra-distance, then 2-opt to shorten the tour, then insert more stops into
the distance saved. Straight-line distance is multiplied by a road-winding factor.
"""
from __future__ import annotations

import math

ROAD_FACTOR = 1.35  # typical ratio of rural road distance to straight-line distance


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def road_km(a, b) -> float:
    return haversine_km(a, b) * ROAD_FACTOR


def tour_length(base, stops) -> float:
    pts = [base] + [(s["lat"], s["lon"]) for s in stops] + [base]
    return sum(road_km(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _two_opt(base, stops):
    improved = True
    best = list(stops)
    best_len = tour_length(base, best)
    while improved:
        improved = False
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                cand = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                L = tour_length(base, cand)
                if L + 1e-9 < best_len:
                    best, best_len, improved = cand, L, True
    return best


def _greedy_insert(base, tour, candidates, max_km, max_stops):
    """Repeatedly insert the candidate with best value per extra km while feasible."""
    tour = list(tour)
    remaining = [c for c in candidates if c["id"] not in {t["id"] for t in tour}]
    cur_len = tour_length(base, tour)
    while remaining and len(tour) < max_stops:
        best = None
        pts = [base] + [(s["lat"], s["lon"]) for s in tour] + [base]
        for c in remaining:
            p = (c["lat"], c["lon"])
            for pos in range(len(pts) - 1):
                extra = road_km(pts[pos], p) + road_km(p, pts[pos + 1]) - road_km(pts[pos], pts[pos + 1])
                if cur_len + extra > max_km:
                    continue
                score = c["value"] / (extra + 0.5)
                if best is None or score > best[0]:
                    best = (score, c, pos, extra)
        if best is None:
            break
        _, c, pos, extra = best
        tour.insert(pos, c)
        cur_len += extra
        remaining = [r for r in remaining if r["id"] != c["id"]]
    return tour


def plan_route(base: tuple[float, float], candidates: list[dict], max_km: float, max_stops: int) -> dict:
    """candidates: dicts with id, lat, lon, value (expected people regaining water)."""
    cands = [c for c in candidates if c.get("value", 0) > 0 and 2 * road_km(base, (c["lat"], c["lon"])) <= max_km]
    tour = _greedy_insert(base, [], cands, max_km, max_stops)
    for _ in range(3):  # alternate shortening and filling the freed budget
        tour = _two_opt(base, tour)
        bigger = _greedy_insert(base, tour, cands, max_km, max_stops)
        if len(bigger) == len(tour):
            break
        tour = bigger
    total = tour_length(base, tour)
    legs, prev = [], base
    for s in tour:
        legs.append(round(road_km(prev, (s["lat"], s["lon"])), 1))
        prev = (s["lat"], s["lon"])
    return {
        "stops": [{**s, "leg_km": legs[i]} for i, s in enumerate(tour)],
        "return_km": round(road_km(prev, base), 1) if tour else 0.0,
        "total_km": round(total, 1),
        "people_helped": int(round(sum(s["value"] for s in tour))),
        "candidates_considered": len(cands),
    }
