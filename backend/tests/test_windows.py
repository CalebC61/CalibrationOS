"""Window feasibility and the in-app day order.

No Mongo and no Maps. Drive minutes are a callable.
"""
from datetime import date, datetime, time, timedelta, timezone

from business_time import zone_window
from windows import (
    NEW_STOP,
    other_stop_payload,
    other_stop_times,
    pad_afternoon_minutes,
    plan_is_stale,
    planning_stops,
    route_fingerprint,
    sequence_assignments,
    sequence_stops,
    window_offers,
)

DAY = date(2026, 11, 18)  # Wednesday
HOME = (33.35, -111.79)
NEAR = (33.40, -111.80)
FAR = (33.60, -112.40)
EAST = (33.42, -111.70)


def at(hour, minute=0):
    return zone_window(DAY, time(hour, minute), time(17, 0))[0]


def drive_table(table, default=0):
    def drive(origin, dest, depart=None):
        if (origin[0], origin[1]) == (dest[0], dest[1]):
            return 0
        for (left, right), minutes in table.items():
            if _close(origin, left) and _close(dest, right):
                return minutes
        return default
    return drive


def _close(a, b):
    return abs(a[0] - b[0]) < 0.02 and abs(a[1] - b[1]) < 0.02


def stop(stop_id, point, earliest, latest, duration=20, flexible=True):
    return {
        "id": stop_id,
        "point": point,
        "duration": duration,
        "earliest": earliest,
        "latest": latest,
        "flexible": flexible,
    }


def test_morning_then_afternoon_when_the_windows_require_it():
    """West-valley morning has to come before an east-valley afternoon."""
    minutes = {
        (HOME, FAR): 40,
        (FAR, HOME): 40,
        (HOME, EAST): 25,
        (EAST, HOME): 25,
        (FAR, EAST): 70,
        (EAST, FAR): 70,
    }
    stops = [
        stop("east", EAST, at(13), at(17)),
        stop("west", FAR, at(8), at(12)),
    ]
    plan = sequence_stops(
        stops, origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    assert plan is not None
    assert plan["order"] == ["west", "east"]
    assert at(8) <= plan["arrivals"]["west"] <= at(12)
    assert at(13) <= plan["arrivals"]["east"] <= at(17)
    # Reverse cannot reach the west window after the afternoon stop.
    flipped = sequence_stops(
        [stop("only-west", FAR, at(8), at(8), flexible=False), stop("east", EAST, at(13), at(13), flexible=False)],
        origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    assert flipped is not None
    assert flipped["arrivals"]["only-west"] == at(8)
    assert flipped["arrivals"]["east"] == at(13)


def test_exact_time_is_not_moved_to_make_room():
    pinned = stop("pinned", NEAR, at(9), at(9), flexible=False)
    visitor = stop("visitor", FAR, at(8), at(12))
    minutes = {
        (HOME, NEAR): 15, (NEAR, HOME): 15,
        (HOME, FAR): 50, (FAR, HOME): 50,
        (NEAR, FAR): 40, (FAR, NEAR): 40,
    }
    plan = sequence_stops(
        [visitor, pinned], origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    assert plan is not None
    assert plan["arrivals"]["pinned"] == at(9)
    assert at(8) <= plan["arrivals"]["visitor"] <= at(12)


def test_unreachable_morning_is_hidden_and_later_windows_remain():
    """Six and a half hours from home arrives at 12:30, after the morning window."""
    minutes = {(HOME, FAR): 390, (FAR, HOME): 390}
    offers = window_offers(
        day=DAY, existing=[], new_point=FAR, new_duration=20,
        origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    ids = [offer["id"] for offer in offers]
    assert "08-12" not in ids
    assert "10-14" in ids
    assert "13-17" in ids
    for offer in offers:
        assert offer["start"] <= offer["estimated_arrival"] <= offer["end"]


def test_overlapping_window_can_slot_before_or_after_another():
    """A 10–2 job still fits beside an 8–12 job because the windows overlap."""
    existing = [stop("morning", NEAR, at(8), at(12))]
    minutes = {
        (HOME, NEAR): 20, (NEAR, HOME): 20,
        (HOME, EAST): 20, (EAST, HOME): 20,
        (NEAR, EAST): 25, (EAST, NEAR): 25,
    }
    offers = window_offers(
        day=DAY, existing=existing, new_point=EAST, new_duration=20,
        origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    by_id = {offer["id"]: offer for offer in offers}
    assert "10-14" in by_id
    eta = by_id["10-14"]["estimated_arrival"]
    assert at(10) <= eta <= at(14)
    order = by_id["10-14"]["plan"]["order"]
    assert set(order) == {"morning", NEW_STOP}
    # The morning job's own ETA stays inside 8–12.
    assert at(8) <= by_id["10-14"]["plan"]["arrivals"]["morning"] <= at(12)


def test_a_long_exact_job_uses_up_the_morning_window():
    existing = [stop("block", FAR, at(8), at(8), duration=240, flexible=False)]
    minutes = {(HOME, FAR): 30, (FAR, HOME): 30}
    offers = window_offers(
        day=DAY, existing=existing, new_point=FAR, new_duration=20,
        origin=HOME, drive=drive_table(minutes, default=30), depart_at=at(6), buffer=15, end_at=HOME,
    )
    ids = [offer["id"] for offer in offers]
    assert "08-12" not in ids
    assert "13-17" in ids
    afternoon = next(offer for offer in offers if offer["id"] == "13-17")
    assert at(13) <= afternoon["estimated_arrival"] <= at(17)
    assert afternoon["plan"]["arrivals"]["block"] == at(8)


def test_two_jobs_share_one_window_when_the_drive_fits():
    first = stop("a", NEAR, at(8), at(12))
    second = stop("b", EAST, at(8), at(12))
    minutes = {
        (HOME, NEAR): 15, (NEAR, HOME): 15,
        (HOME, EAST): 15, (EAST, HOME): 15,
        (NEAR, EAST): 20, (EAST, NEAR): 20,
    }
    plan = sequence_stops(
        [first, second], origin=HOME, drive=drive_table(minutes), depart_at=at(6), buffer=15, end_at=HOME,
    )
    assert plan is not None
    assert plan["arrivals"]["a"] <= at(12)
    assert plan["arrivals"]["b"] <= at(12)
    assert plan["arrivals"]["a"] != plan["arrivals"]["b"]


def test_other_shop_stop_is_the_window_only():
    job = {
        "id": "job-secret",
        "shop_name": "Secret Shop",
        "customer_last_name": "Ng",
        "job_address": "1 Secret St",
        "vehicle_vin": "SECRET",
        "estimated_arrival": at(10, 45).isoformat(),
        "scheduled_start": at(10, 45).isoformat(),
        "scheduled_end": (at(10, 45) + timedelta(minutes=20)).isoformat(),
        "arrival_window_start": at(8).isoformat(),
        "arrival_window_end": at(12).isoformat(),
        "job_lat": 33.111111,
        "job_lng": -111.222222,
    }
    payload = other_stop_payload(job, 2)
    assert set(payload) == {"route_order", "arrival_start", "arrival_end"}
    assert payload["arrival_start"] == at(8).isoformat()
    assert payload["arrival_end"] == at(12).isoformat()
    assert payload["arrival_start"] != job["estimated_arrival"]
    assert "Secret" not in str(payload)
    # An older exact job still shows its stored clock, not a window it never had.
    legacy = {"scheduled_start": "2026-11-18T16:00:00+00:00", "scheduled_end": "2026-11-18T16:20:00+00:00"}
    assert other_stop_times(legacy) == ("2026-11-18T16:00:00+00:00", "2026-11-18T16:20:00+00:00")


def test_assignments_move_window_etas_and_leave_exact_clocks():
    window_job = {
        "id": "flex",
        "status": "booked",
        "job_lat": NEAR[0], "job_lng": NEAR[1],
        "duration_minutes": 20,
        "arrival_window_start": at(8).isoformat(),
        "arrival_window_end": at(12).isoformat(),
        "scheduled_start": at(8).isoformat(),
        "scheduled_end": (at(8) + timedelta(minutes=20)).isoformat(),
    }
    exact_job = {
        "id": "pin",
        "status": "booked",
        "job_lat": FAR[0], "job_lng": FAR[1],
        "duration_minutes": 20,
        "scheduled_start": at(9).isoformat(),
        "scheduled_end": (at(9) + timedelta(minutes=20)).isoformat(),
    }
    depart = at(6)
    solver, prefix = planning_stops([window_job, exact_job], depart)
    assert prefix == []
    assert {stop["id"] for stop in solver} == {"flex", "pin"}
    assert next(stop for stop in solver if stop["id"] == "pin")["flexible"] is False
    minutes = {
        (HOME, NEAR): 15, (NEAR, HOME): 15,
        (HOME, FAR): 20, (FAR, HOME): 20,
        (NEAR, FAR): 30, (FAR, NEAR): 30,
    }
    plan = sequence_stops(
        solver, origin=HOME, drive=drive_table(minutes), depart_at=depart, buffer=15, end_at=HOME,
    )
    assert plan["arrivals"]["pin"] == at(9)
    updates = {row["id"]: row["fields"] for row in sequence_assignments([window_job, exact_job], solver, prefix, plan)}
    assert "scheduled_start" not in updates["pin"]
    assert updates["flex"]["scheduled_start"] == plan["arrivals"]["flex"]
    assert at(8) <= updates["flex"]["estimated_arrival"] <= at(12)
    assert updates["flex"]["sequence_order"] != updates["pin"]["sequence_order"]


def test_morning_refresh_runs_once():
    job = {
        "id": "flex",
        "status": "booked",
        "arrival_window_start": at(8).isoformat(),
        "arrival_window_end": at(12).isoformat(),
        "route_fingerprint": "same",
        "route_plan_at": datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc).isoformat(),
    }
    # 5:00 AM Phoenix is 12:00 UTC. A plan stamped at 11:00 PM the night before is stale.
    morning = datetime(2026, 11, 18, 13, 0, tzinfo=timezone.utc)
    assert plan_is_stale([job], day=DAY, now=morning, fingerprint="same") is True
    job["route_plan_at"] = datetime(2026, 11, 18, 12, 30, tzinfo=timezone.utc).isoformat()
    assert plan_is_stale([job], day=DAY, now=morning, fingerprint="same") is False
    # A different set of jobs is stale even in the afternoon.
    assert plan_is_stale([job], day=DAY, now=morning, fingerprint="changed") is True
    exact = {"id": "pin", "status": "booked", "scheduled_start": at(9).isoformat()}
    assert plan_is_stale([exact], day=DAY, now=morning, fingerprint="whatever") is False


def test_fingerprint_is_a_hash_without_the_stop():
    job = {
        "id": "shop-1-job",
        "status": "booked",
        "job_lat": 33.11111,
        "job_lng": -111.22222,
        "duration_minutes": 20,
        "arrival_window_start": at(8).isoformat(),
        "arrival_window_end": at(12).isoformat(),
        "scheduled_start": at(8).isoformat(),
    }
    digest = route_fingerprint([job])
    assert len(digest) == 64
    assert digest == digest.lower()
    int(digest, 16)
    assert "shop-1-job" not in digest
    assert "33.11111" not in digest
    assert route_fingerprint([job]) == digest


def test_afternoon_legs_are_padded_without_a_new_lookup():
    morning = at(13, 59)
    afternoon = at(14, 0)
    assert pad_afternoon_minutes(20, morning) == 20
    assert pad_afternoon_minutes(20, afternoon) == 23
    assert pad_afternoon_minutes(0, afternoon) == 0


def test_more_than_ten_stops_still_orders_the_day():
    stops = []
    for index in range(11):
        stops.append({
            "id": f"s{index}",
            "point": (33.30 + index * 0.01, -111.80),
            "duration": 15,
            "earliest": at(8),
            "latest": at(17),
            "flexible": True,
        })

    def drive(origin, dest, when=None):
        return 5

    plan = sequence_stops(
        stops, origin=HOME, drive=drive, depart_at=at(6), buffer=10, end_at=HOME,
    )
    assert plan is not None
    assert len(plan["order"]) == 11
    assert set(plan["order"]) == {stop["id"] for stop in stops}
    for stop_id, eta in plan["arrivals"].items():
        assert at(8) <= eta <= at(17)
