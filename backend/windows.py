"""Arrival windows and a pure day order for one technician.

Shops promise one of three America/Phoenix windows, which overlap on purpose.
A job booked before windows existed, or a time the owner set, stays an exact
arrival: the solver may not move it. Window jobs may move inside their window.

VROOM (https://github.com/VROOM-Project/vroom) solves time windows natively,
but it is a C++ binary plus a routing server. This app's days are under about
ten stops, so a bounded dynamic program in this file is enough and stays free
of a new process, host, or dependency. The pull request records the hosting
cost of running VROOM anyway.

No database, no HTTP, no Google calls. Drive minutes come from a callable the
caller fills from the existing cache.
"""
import hashlib
import math
from datetime import date, datetime, time, timedelta, timezone

from business_time import BUSINESS_TZ, zone_window
from scheduling import block_minutes, drive_minutes

# A 6:00 AM leg is shorter than the same road after 2:00 PM. The pair cache is
# filled once, at the day's departure. A second departure would spend the Maps
# budget, so a leg that leaves at or after 2:00 PM is 15% longer instead.
AFTERNOON_PAD = 1.15
AFTERNOON_FROM = time(14, 0)

# Latest arrival, inclusive. A stop may finish after the window closes.
WINDOWS = (
    {"id": "08-12", "label": "8:00–12:00", "start": time(8, 0), "end": time(12, 0)},
    {"id": "10-14", "label": "10:00–2:00", "start": time(10, 0), "end": time(14, 0)},
    {"id": "13-17", "label": "1:00–5:00", "start": time(13, 0), "end": time(17, 0)},
)

NEW_STOP = "__new__"
# Past this, insertion is the fallback. Ten stops is the working day.
EXHAUSTIVE_LIMIT = 10

DONE_STATUSES = frozenset({"complete", "driving", "on_site"})
SKIP_STATUSES = frozenset({"cancelled", "declined"})
WINDOW_FIELDS = (
    "arrival_window_id",
    "arrival_window_start",
    "arrival_window_end",
    "arrival_window_label",
    "estimated_arrival",
)


def window_by_id(window_id: str) -> dict | None:
    for spec in WINDOWS:
        if spec["id"] == window_id:
            return spec
    return None


def window_bounds(day: date, spec: dict) -> tuple[datetime, datetime]:
    """Inclusive latest arrival. Both ends are UTC instants on `day`."""
    return zone_window(day, spec["start"], spec["end"])


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _parse(value) -> datetime | None:
    if isinstance(value, datetime):
        return _aware(value)
    try:
        return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except (TypeError, ValueError):
        return None


def is_window_job(job: dict) -> bool:
    return bool(job.get("arrival_window_start") and job.get("arrival_window_end"))


def other_stop_times(job: dict) -> tuple:
    """What another shop is allowed to see: the promise, or the exact time.

    The sequenced ETA stays off this pair. Names and coordinates are not added.
    """
    if is_window_job(job):
        return job.get("arrival_window_start"), job.get("arrival_window_end")
    return job.get("scheduled_start"), job.get("scheduled_end")


def other_stop_payload(job: dict, route_order: int) -> dict:
    """Route position and the promised span. No coordinates and no ETA."""
    start, end = other_stop_times(job)
    return {
        "route_order": route_order,
        "arrival_start": start,
        "arrival_end": end,
    }


def stop_from_job(job: dict) -> dict | None:
    """One solver stop. Exact jobs have earliest == latest == scheduled_start."""
    if job.get("job_lat") is None or job.get("job_lng") is None:
        return None
    if is_window_job(job):
        earliest = _parse(job.get("arrival_window_start"))
        latest = _parse(job.get("arrival_window_end"))
        flexible = True
    else:
        earliest = _parse(job.get("scheduled_start"))
        latest = earliest
        flexible = False
    if earliest is None or latest is None:
        return None
    return {
        "id": str(job.get("id") or ""),
        "point": (float(job["job_lat"]), float(job["job_lng"])),
        "duration": block_minutes(job),
        "earliest": earliest,
        "latest": latest,
        "flexible": flexible,
    }


def planning_stops(jobs: list, depart_at: datetime) -> tuple[list, list]:
    """Stops the solver may order, and jobs already behind the departure.

    Done work and a window that has already closed stay in the prefix. An
    exact time that has slipped is still a pin: the stored clock is not
    rewritten. Its feasible range runs from departure to 12 hours later, so
    a drive can still reach it and the rest of the day stays solvable.
    """
    depart_at = _aware(depart_at)
    solver = []
    prefix = []
    for job in jobs:
        if job.get("status") in SKIP_STATUSES:
            continue
        if str(job.get("id") or "").startswith("live-"):
            continue
        stop = stop_from_job(job)
        if stop is None:
            continue
        done = job.get("status") in DONE_STATUSES
        if done or (stop["flexible"] and stop["latest"] < depart_at):
            prefix.append(job)
            continue
        if not stop["flexible"] and stop["latest"] < depart_at:
            stop = {**stop, "earliest": depart_at, "latest": depart_at + timedelta(hours=12)}
        elif stop["flexible"] and stop["earliest"] < depart_at:
            stop = {**stop, "earliest": depart_at}
        if stop["earliest"] > stop["latest"]:
            prefix.append(job)
            continue
        solver.append(stop)
    return solver, prefix


def pair_queries(points: list, depart: datetime) -> list:
    """One departure per pair. The caller prefetches these and no others.

    Reusing a single cached leg keeps the solver off extra Maps calls when it
    tries another order or another minute.
    """
    depart = _aware(depart)
    queries = []
    seen = set()
    for origin in points:
        for dest in points:
            if not origin or not dest or origin[0] is None or dest[0] is None:
                continue
            if (origin[0], origin[1]) == (dest[0], dest[1]):
                continue
            key = (origin[0], origin[1], dest[0], dest[1])
            if key in seen:
                continue
            seen.add(key)
            queries.append((origin, dest, depart, None))
    return queries


def _leg(origin, dest, ready, stop, buffer, drive):
    """Minutes, service start, and leave time. None when the window is missed."""
    ready = _aware(ready)
    earliest = _aware(stop["earliest"])
    latest = _aware(stop["latest"])
    minutes = drive_minutes(drive, origin, dest, ready)
    arrive = ready + timedelta(minutes=minutes)
    if arrive < earliest:
        delayed = earliest - timedelta(minutes=minutes)
        if delayed > ready:
            retry = drive_minutes(drive, origin, dest, delayed)
            arrive_later = delayed + timedelta(minutes=retry)
            if arrive_later <= latest:
                minutes = retry
                arrive = arrive_later
    if arrive > latest:
        return None
    start = earliest if arrive < earliest else arrive
    if start > latest:
        return None
    leave = start + timedelta(minutes=int(stop["duration"]) + int(buffer))
    return minutes, start, leave


def _dominates(new_drive, new_leave, old_drive, old_leave) -> bool:
    return new_drive <= old_drive and new_leave <= old_leave


def sequence_stops(stops, *, origin, drive, depart_at, buffer, end_at=None) -> dict | None:
    """Order that lands every arrival inside its window and drives the least.

    `origin` is where the technician is allowed to start (home, or a live
    position). `end_at` is home. Waiting is free. Exact stops have a
    zero-width window.
    """
    depart_at = _aware(depart_at)
    end_at = origin if end_at is None else end_at
    n = len(stops)
    if n == 0:
        back = drive_minutes(drive, origin, end_at, depart_at)
        return {
            "order": [],
            "arrivals": {},
            "legs": {},
            "drive_minutes": back,
            "finish": depart_at + timedelta(minutes=back),
        }
    if n > EXHAUSTIVE_LIMIT:
        return _sequence_insertion(
            stops, origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
        )
    return _sequence_dp(
        stops, origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
    )


def _sequence_dp(stops, *, origin, drive, depart_at, buffer, end_at) -> dict | None:
    n = len(stops)
    fronts: list[dict] = [dict() for _ in range(1 << n)]

    def add(mask, last, node):
        bucket = fronts[mask].setdefault(last, [])
        drive_total, leave = node[0], node[1]
        kept = []
        for old in bucket:
            if _dominates(old[0], old[1], drive_total, leave):
                return
            if not _dominates(drive_total, leave, old[0], old[1]):
                kept.append(old)
        kept.append(node)
        fronts[mask][last] = kept

    for index, stop in enumerate(stops):
        leg = _leg(origin, stop["point"], depart_at, stop, buffer, drive)
        if leg is None:
            continue
        minutes, start, leave = leg
        add(1 << index, index, (minutes, leave, (index,), ((index, start),), ((index, minutes),)))

    for mask in range(1 << n):
        items = list(fronts[mask].items())
        for last, nodes in items:
            point = stops[last]["point"]
            for node in nodes:
                drive_total, leave, path, arrivals, legs = node
                for nxt in range(n):
                    if mask & (1 << nxt):
                        continue
                    leg = _leg(point, stops[nxt]["point"], leave, stops[nxt], buffer, drive)
                    if leg is None:
                        continue
                    minutes, start, nxt_leave = leg
                    add(
                        mask | (1 << nxt),
                        nxt,
                        (
                            drive_total + minutes,
                            nxt_leave,
                            path + (nxt,),
                            arrivals + ((nxt, start),),
                            legs + ((nxt, minutes),),
                        ),
                    )

    full = (1 << n) - 1
    best = None
    for last, nodes in fronts[full].items():
        for drive_total, leave, path, arrivals, legs in nodes:
            back = drive_minutes(drive, stops[last]["point"], end_at, leave)
            total = drive_total + back
            finish = leave + timedelta(minutes=back)
            rank = (total, finish, path)
            if best is None or rank < best[0]:
                best = (rank, path, arrivals, legs, total, finish)
    if best is None:
        return None
    _rank, path, arrivals, legs, total, finish = best
    return {
        "order": [stops[index]["id"] for index in path],
        "arrivals": {stops[index]["id"]: start for index, start in arrivals},
        "legs": {stops[index]["id"]: minutes for index, minutes in legs},
        "drive_minutes": total,
        "finish": finish,
    }


def _schedule_order(order, stops_by_id, *, origin, drive, depart_at, buffer, end_at):
    loc = origin
    clock = _aware(depart_at)
    total = 0
    arrivals = {}
    legs = {}
    for stop_id in order:
        stop = stops_by_id[stop_id]
        leg = _leg(loc, stop["point"], clock, stop, buffer, drive)
        if leg is None:
            return None
        minutes, start, clock = leg
        total += minutes
        arrivals[stop_id] = start
        legs[stop_id] = minutes
        loc = stop["point"]
    back = drive_minutes(drive, loc, end_at, clock)
    return {
        "order": list(order),
        "arrivals": arrivals,
        "legs": legs,
        "drive_minutes": total + back,
        "finish": clock + timedelta(minutes=back),
    }


def _sequence_insertion(stops, *, origin, drive, depart_at, buffer, end_at) -> dict | None:
    """Cheapest feasible insertion once the day is past the exhaustive cap."""
    ordered = sorted(stops, key=lambda stop: (not stop["flexible"], stop["earliest"], stop["id"]))
    by_id = {stop["id"]: stop for stop in stops}
    chosen: list[str] = []
    for stop in ordered:
        best = None
        for index in range(len(chosen) + 1):
            trial = chosen[:index] + [stop["id"]] + chosen[index:]
            plan = _schedule_order(
                trial, by_id, origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
            )
            if plan is None:
                continue
            rank = (plan["drive_minutes"], plan["finish"], tuple(trial))
            if best is None or rank < best[0]:
                best = (rank, plan)
        if best is None:
            return None
        chosen = best[1]["order"]
    return _schedule_order(
        chosen, by_id, origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
    )


def window_offers(
    *,
    day: date,
    existing: list,
    new_point: tuple,
    new_duration: int,
    origin: tuple,
    drive,
    depart_at: datetime,
    buffer: int,
    end_at: tuple | None = None,
) -> list:
    """Windows that still fit, each with the ETA the order would give the new job.

    A window the new job cannot reach, or that cannot sit beside the jobs
    already booked, is left out. Overlap is allowed: a 10:00–2:00 job may
    land before or after an 8:00–12:00 job.
    """
    existing = list(existing)
    base = sequence_stops(
        existing, origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
    )
    depart_at = _aware(depart_at)
    offers = []
    for spec in WINDOWS:
        start, end = window_bounds(day, spec)
        earliest = start if start >= depart_at else depart_at
        if earliest > end:
            continue
        candidate = {
            "id": NEW_STOP,
            "point": new_point,
            "duration": int(new_duration),
            "earliest": earliest,
            "latest": end,
            "flexible": True,
        }
        plan = sequence_stops(
            existing + [candidate],
            origin=origin, drive=drive, depart_at=depart_at, buffer=buffer, end_at=end_at,
        )
        if plan is None or NEW_STOP not in plan["arrivals"]:
            continue
        eta = plan["arrivals"][NEW_STOP]
        if eta < start or eta > end:
            continue
        offers.append({
            "id": spec["id"],
            "label": spec["label"],
            "start": start,
            "end": end,
            "estimated_arrival": eta,
            "leg_minutes": plan["legs"].get(NEW_STOP, 0),
            "plan": plan,
            "base": base,
        })
    return offers


def pad_afternoon_minutes(minutes: int, when: datetime) -> int:
    """Lengthen a morning-cached leg when the technician leaves at or after 2:00 PM.

    `minutes` is the cached morning lookup. Nothing here calls Maps.
    """
    moment = _aware(when).astimezone(BUSINESS_TZ)
    if moment.time() < AFTERNOON_FROM:
        return int(minutes)
    return int(math.ceil(int(minutes) * AFTERNOON_PAD))


def route_fingerprint(jobs: list) -> str:
    """sha256 of the jobs this order was built for.

    The raw parts include every stop's id and coordinates. Only the hex digest
    is stored or compared, so a shop response cannot carry another shop's stop.
    Uses the stored window or exact clock, not the departure clamp, so a later
    minute on the same day does not look like a new route.
    """
    parts = []
    for job in jobs:
        if job.get("status") in SKIP_STATUSES:
            continue
        if str(job.get("id") or "").startswith("live-"):
            continue
        stop = stop_from_job(job)
        if stop is None:
            continue
        kind = "flex" if stop["flexible"] else "pin"
        parts.append("|".join((
            stop["id"],
            kind,
            stop["earliest"].isoformat(),
            stop["latest"].isoformat(),
            f"{stop['point'][0]:.5f},{stop['point'][1]:.5f}",
            str(stop["duration"]),
            str(job.get("status") or ""),
        )))
    parts.sort()
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def plan_is_stale(jobs: list, *, day: date, now: datetime, fingerprint: str) -> bool:
    """True when the stored order does not match the jobs, or the morning refresh is due.

    Night-before is 5:00 PM Phoenix the previous day. Morning-of is 5:00 AM
    Phoenix on the appointment day. Each fires once, then the stamp matches.
    """
    if not any(is_window_job(job) for job in jobs if job.get("status") not in SKIP_STATUSES):
        return False
    active = [job for job in jobs if job.get("status") not in SKIP_STATUSES]
    if any(job.get("route_fingerprint") != fingerprint for job in active):
        return True
    now = _aware(now)
    from business_time import business_date
    phoenix_today = business_date(now)
    if day == phoenix_today:
        morning, _end = zone_window(day, time(5, 0), time(17, 0))
        if now >= morning and _stamp_before(active, morning):
            return True
    if day == phoenix_today + timedelta(days=1):
        evening, _end = zone_window(phoenix_today, time(17, 0), time(23, 0))
        if now >= evening and _stamp_before(active, evening):
            return True
    return False


def _stamp_before(jobs: list, moment: datetime) -> bool:
    moment = _aware(moment)
    for job in jobs:
        if not is_window_job(job):
            continue
        stamped = _parse(job.get("route_plan_at"))
        if stamped is None or stamped < moment:
            return True
    return False


def sequence_assignments(jobs: list, solver_stops: list, prefix: list, plan: dict | None) -> list:
    """sequence_order for the day. Flexible jobs also receive their ETA.

    Exact jobs keep scheduled_start. A failed plan assigns nothing.
    """
    if plan is None:
        return []
    by_id = {str(job.get("id")): job for job in jobs}
    arrivals = plan["arrivals"]
    ordered = []
    for job in prefix:
        when = _parse(job.get("scheduled_start")) or datetime.max.replace(tzinfo=timezone.utc)
        ordered.append((when, str(job.get("id")), job))
    for stop_id in plan["order"]:
        if stop_id == NEW_STOP or stop_id not in by_id:
            continue
        job = by_id[stop_id]
        when = arrivals.get(stop_id) or _parse(job.get("scheduled_start"))
        ordered.append((when, stop_id, job))
    ordered.sort(key=lambda item: (item[0], item[1]))
    assignments = []
    for position, (_when, stop_id, job) in enumerate(ordered, start=1):
        fields = {"sequence_order": position}
        stop = next((item for item in solver_stops if item["id"] == stop_id), None)
        if stop and stop["flexible"] and stop_id in arrivals:
            eta = arrivals[stop_id]
            fields["estimated_arrival"] = eta
            fields["scheduled_start"] = eta
            fields["scheduled_end"] = eta + timedelta(minutes=block_minutes(job))
            if stop_id in plan.get("legs", {}):
                fields["drive_time_minutes"] = plan["legs"][stop_id]
        assignments.append({"id": stop_id, "job": job, "fields": fields})
    return assignments
