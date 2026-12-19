import json

import numpy as np
import pandas as pd

from server.payments import estimate_cost, split_evenly
from server.routing import plan_route, road_km, tour_length
from server.sms import mask_phone, parse_sms
from waterpulse_core.features import _history_features, add_neighbor_features


def test_split_evenly_sums_exactly():
    for total, n in [(100, 3), (150.01, 2), (0.05, 4), (999.99, 7)]:
        parts = split_evenly(total, n)
        assert len(parts) == n and round(sum(parts), 2) == round(total, 2)
        assert max(parts) - min(parts) <= 0.011


def test_cost_guide():
    assert estimate_cost("Hand Pump - India Mark") == 150
    assert estimate_cost("Motorized Pump") == 600
    assert estimate_cost(None) == 200


def test_sms_parser_multilingual():
    assert parse_sms("BROKEN 123 handle snapped").__dict__ == {"action": "broken", "point_id": 123, "note": "handle snapped"}
    assert parse_sms("casse #77").action == "broken"
    assert parse_sms("Imeharibika 5").action == "broken"
    assert parse_sms("inafanya 5").action == "working"
    assert parse_sms("status 9").point_id == 9
    assert parse_sms("broken").action == "unknown"      # needs an ID
    assert parse_sms("").action == "help"
    assert parse_sms("asdf 3").action == "unknown"
    assert mask_phone("+256 712 345 678") == "sms:***678"


def test_history_features_only_count_prior_observations():
    h = json.dumps({"2012-01-01": {"status_id": "No"}, "2015-01-01": {"status_id": "Yes"},
                    "2020-01-01": {"status_id": "No"}})
    n, share = _history_features(h, pd.Timestamp("2020-01-01"))
    assert n == 2 and share == 0.5           # the latest (2020) observation is excluded
    assert _history_features("not json", None)[0] == 0


def test_neighbor_feature_excludes_self():
    d = pd.DataFrame({
        "lat_deg": [0.0, 0.001, 0.002, 1.0], "lon_deg": [0.0, 0.0, 0.0, 1.0],
        "status_id": ["No", "Yes", "Yes", "No"],
    })
    out = add_neighbor_features(d, k=10, radius_km=5)
    assert out.nbr_broken_share[0] == 0.0     # its two neighbours both work
    assert out.nbr_broken_share[1] == 0.5
    assert out.nbr_count_5km[3] == 0 and np.isnan(out.nbr_broken_share[3])


def test_route_respects_budget_and_prefers_value():
    base = (0.0, 0.0)
    cands = [
        {"id": 1, "lat": 0.05, "lon": 0.0, "value": 300},
        {"id": 2, "lat": 0.05, "lon": 0.01, "value": 250},
        {"id": 3, "lat": -0.05, "lon": 0.0, "value": 10},
        {"id": 4, "lat": 2.0, "lon": 2.0, "value": 10000},   # too far
    ]
    r = plan_route(base, cands, max_km=20, max_stops=2)
    assert [s["id"] for s in r["stops"]] in ([1, 2], [2, 1])
    assert r["total_km"] <= 20
    assert abs(r["total_km"] - tour_length(base, r["stops"])) < 0.2
    assert r["people_helped"] == 550


def test_route_two_opt_untangles():
    base = (0.0, 0.0)
    square = [{"id": i, "lat": la, "lon": lo, "value": 100}
              for i, (la, lo) in enumerate([(0.1, 0.0), (0.1, 0.1), (0.0, 0.1), (0.05, 0.05)])]
    r = plan_route(base, square, max_km=200, max_stops=10)
    # optimal tour around the square is close to its perimeter
    assert r["total_km"] <= road_km((0, 0), (0.1, 0)) * 4 * 1.15
