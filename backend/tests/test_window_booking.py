"""Shop windows on the portal, and the day-map privacy that goes with them.

Drive times are injected. No live Mongo and no Google call.
"""
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, time, timedelta, timezone

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402
from business_time import zone_window  # noqa: E402
from onboarding import READY_BILLING  # noqa: E402

HOME = (33.3528, -111.7890)
NEAR = (33.42, -111.83)
FAR = (33.63, -112.37)
NOW = datetime(2026, 11, 12, 17, 0, tzinfo=timezone.utc)  # 10:00 AM Phoenix
AFTER_CUTOFF = datetime(2026, 11, 12, 20, 30, tzinfo=timezone.utc)
DAY = datetime(2026, 11, 18).date()


def _match(doc, query):
    for key, expected in query.items():
        value = doc.get(key)
        if isinstance(expected, dict):
            if "$gte" in expected and not (value is not None and value >= expected["$gte"]):
                return False
            if "$lt" in expected and not (value is not None and value < expected["$lt"]):
                return False
            if "$nin" in expected and value in expected["$nin"]:
                return False
            if "$ne" in expected and value == expected["$ne"]:
                return False
            if "$in" in expected and value not in expected["$in"]:
                return False
        elif value != expected:
            return False
    return True


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *args, **kwargs):
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    async def to_list(self, n):
        return self.docs[:n]


class _Store:
    def __init__(self):
        self.docs = []

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if _match(doc, query):
                return {k: v for k, v in doc.items() if k not in ("_id", "password_hash")}
        return None

    def find(self, query, projection=None):
        return _Cursor([
            {k: v for k, v in doc.items() if k != "password_hash"}
            for doc in self.docs if _match(doc, query)
        ])

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def update_one(self, query, update, upsert=False):
        for doc in self.docs:
            if _match(doc, query):
                doc.update(update.get("$set", {}))
                return
        if upsert:
            self.docs.append({"_id": query.get("_id"), **update.get("$set", {})})

    async def count_documents(self, query):
        return len([doc for doc in self.docs if _match(doc, query)])

    async def delete_one(self, query):
        self.docs = [doc for doc in self.docs if not _match(doc, query)]


class _DB:
    def __init__(self):
        self.technicians = _Store()
        self.shops = _Store()
        self.shop_users = _Store()
        self.jobs = _Store()
        self.vehicles = _Store()
        self.new_booking_alerts = _Store()
        self.email_outbox = _Store()
        self.owner_action_tokens = _Store()
        self.documents = _Store()


def _db():
    db = _DB()
    db.technicians.docs.append({
        "id": "caleb", "name": "Caleb", "role": "owner", "is_active": True, "routes_jobs": True,
        "home_address": "Gilbert, AZ", "home_lat": HOME[0], "home_lng": HOME[1],
        "phone": "480-555-0100", "color": "#FF5F1F", "day_start": "08:00", "day_end": "19:00",
        "email": "caleb@example.com",
    })
    db.shops.docs.append({
        "id": "shop-1", "name": "Preferred Glass", "status": "active",
        "contact_phone": "480-555-0199", "contact_email": "shop@glass.example",
        "address": "100 W Main, Gilbert, AZ", **READY_BILLING,
    })
    db.shops.docs.append({
        "id": "shop-2", "name": "Other Glass", "status": "active",
        "contact_phone": "480-555-0188", "contact_email": "other@glass.example",
        "address": "200 W Main, Mesa, AZ", **READY_BILLING,
    })
    db.shop_users.docs.append({
        "id": "su-1", "shop_id": "shop-1", "is_active": True, "email": "shop@glass.example",
    })
    db.shop_users.docs.append({
        "id": "su-2", "shop_id": "shop-2", "is_active": True, "email": "other@glass.example",
    })
    return db


def _portal(user_id="su-1"):
    return {"Authorization": f"Bearer {server.make_portal_token(user_id)}"}


def _office():
    return {"Authorization": f"Bearer {server.make_token('caleb', 'owner')}"}


def _install(monkeypatch, db, now, calls):
    async def drive(o_lat, o_lng, d_lat, d_lng, depart_at=None, **kwargs):
        calls.append((o_lat, o_lng, d_lat, d_lng))
        if abs(o_lat - FAR[0]) < 0.05 or abs(d_lat - FAR[0]) < 0.05:
            return {"duration_minutes": 400, "distance_miles": 80}
        return {"duration_minutes": 20, "distance_miles": 5}

    async def geo(address):
        text = address.lower()
        point = FAR if "surprise" in text else NEAR
        return {"lat": point[0], "lng": point[1], "formatted_address": address, "in_metro": True, "source": "google"}

    async def quiet_email(*args, **kwargs):
        return {"delivered": False}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "geocode_address", geo)
    monkeypatch.setattr(server, "geocode_for_regeocode", geo)
    monkeypatch.setattr(server, "get_drive_time", drive)
    monkeypatch.setattr(server, "send_email", quiet_email)
    monkeypatch.setattr(server, "now_utc", lambda: now)
    monkeypatch.setenv("SHOP_EMAILS_ENABLED", "false")


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")


PAYLOAD = {
    "customer_last_name": "Ng",
    "year": 2022, "make": "Honda", "model": "Civic",
    "adas_system": "forward_camera", "calibration_type": "static",
    "notification_phone": "480-555-0142",
    "job_address": "Mesa, AZ",
}


def _inside(moment, start_hour, end_hour, day=DAY):
    start, _ = zone_window(day, time(start_hour, 0), time(end_hour, 0))
    end = zone_window(day, time(end_hour, 0), time(end_hour, 0))[0]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return start <= moment <= end


def test_portal_offers_reachable_windows_and_hides_the_rest(monkeypatch):
    db = _db()
    calls = []
    _install(monkeypatch, db, NOW, calls)

    async def run():
        async with _client() as client:
            near = await client.post("/api/portal/availability", headers=_portal(), json={
                "job_address": "Mesa, AZ", "date": DAY.isoformat(),
            })
            assert near.status_code == 200, near.text
            body = near.json()
            assert len(body["slots"]) > 3
            assert all(row.get("start") for row in body["slots"])
            ids = [row["id"] for row in body["windows"]]
            assert ids == ["08-12", "10-14", "13-17"]
            for row in body["windows"]:
                eta = datetime.fromisoformat(row["estimated_arrival"])
                assert datetime.fromisoformat(row["start"]) <= eta <= datetime.fromisoformat(row["end"])
            far = await client.post("/api/portal/availability", headers=_portal(), json={
                "job_address": "Surprise, AZ", "date": DAY.isoformat(),
            })
            assert far.status_code == 200, far.text
            far_ids = [row["id"] for row in far.json()["windows"]]
            assert "08-12" not in far_ids
            assert "10-14" in far_ids
            assert "13-17" in far_ids
            owner = await client.post("/api/shops/shop-1/availability", headers=_office(), json={
                "job_address": "Mesa, AZ", "date": DAY.isoformat(),
            })
            assert owner.status_code == 200, owner.text
            assert len(owner.json()["slots"]) > 3
            assert "windows" not in owner.json()

    asyncio.run(run())


def test_booking_a_window_stores_it_and_keeps_the_eta_inside(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])

    async def run():
        async with _client() as client:
            first = await client.post("/api/portal/book", headers=_portal(), json={
                **PAYLOAD,
                "scheduled_start": zone_window(DAY, time(8, 0), time(12, 0))[0].isoformat(),
                "arrival_window_id": "08-12",
            })
            assert first.status_code == 200, first.text
            body = first.json()
            assert body["status"] == "booked"
            assert body["arrival_window_id"] == "08-12"
            assert body["arrival_window_label"] == "8:00–12:00"
            eta = datetime.fromisoformat(body["estimated_arrival"])
            assert _inside(eta, 8, 12)
            stored = next(job for job in db.jobs.docs if job["id"] == body["job_id"])
            assert stored["arrival_window_start"]
            assert stored["scheduled_start"] == body["estimated_arrival"]
            # The exact clock that was already stored is not required to move.
            assert stored["scheduled_end"]
            second = await client.post("/api/portal/book", headers=_portal("su-2"), json={
                **PAYLOAD, "job_address": "Mesa east, AZ",
                "scheduled_start": zone_window(DAY, time(10, 0), time(14, 0))[0].isoformat(),
                "arrival_window_id": "10-14",
            })
            assert second.status_code == 200, second.text
            assert second.json()["status"] == "booked"
            jobs = [job for job in db.jobs.docs if job.get("status") != "cancelled"]
            assert len(jobs) == 2
            for job in jobs:
                eta = datetime.fromisoformat(job["estimated_arrival"])
                start = datetime.fromisoformat(job["arrival_window_start"])
                end = datetime.fromisoformat(job["arrival_window_end"])
                assert start <= eta <= end
            assert len({job["sequence_order"] for job in jobs}) == 2
            stranger = await client.get(
                f"/api/portal/day-map?date_str={DAY.isoformat()}", headers=_portal("su-2"),
            )
            assert stranger.status_code == 200, stranger.text
            others = stranger.json()["others"]
            assert len(others) == 1
            stop = others[0]
            assert set(stop) == {"route_order", "arrival_start", "arrival_end"}
            assert stop["arrival_start"] == stored["arrival_window_start"]
            assert stop["arrival_end"] == stored["arrival_window_end"]
            assert "estimated_arrival" not in stop
            leaked = ("Preferred Glass", "Ng", "Honda", "Mesa, AZ", stored["id"], "SECRET")
            for secret in leaked:
                assert secret not in str(stop)
            own = stranger.json()["own"]
            assert len(own) == 1
            assert own[0]["arrival_window_id"] == "10-14"
            assert own[0]["estimated_arrival"]
            closed = await client.post("/api/portal/availability", headers=_portal(), json={
                "job_address": "Mesa, AZ", "date": "2026-11-15",
            })
            assert closed.json()["windows"] == []
            assert "Sunday" in closed.json()["message"]
            bad = await client.post("/api/portal/book", headers=_portal(), json={
                **PAYLOAD, "scheduled_start": zone_window(DAY, time(8, 0), time(12, 0))[0].isoformat(),
                "arrival_window_id": "07-08",
            })
            assert bad.status_code == 400

    asyncio.run(run())


def test_same_day_windows_close_after_the_cutoff(monkeypatch):
    db = _db()
    _install(monkeypatch, db, AFTER_CUTOFF, [])

    async def run():
        async with _client() as client:
            closed = await client.post("/api/portal/availability", headers=_portal(), json={
                "job_address": "Mesa, AZ", "date": "2026-11-12",
            })
            assert closed.status_code == 200, closed.text
            assert closed.json()["windows"] == []
            assert "1:00 PM" in closed.json()["message"]

    asyncio.run(run())


def test_an_exact_time_is_still_a_pin_when_a_window_is_added(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])
    nine, _ = zone_window(DAY, time(9, 0), time(17, 0))
    db.jobs.docs.append({
        "id": "exact-1", "technician_id": "caleb", "status": "booked", "shop_id": "shop-2",
        "shop_name": "Other Glass", "scheduled_start": nine.isoformat(),
        "scheduled_end": (nine + timedelta(minutes=20)).isoformat(),
        "duration_minutes": 20, "job_lat": NEAR[0], "job_lng": NEAR[1],
        "customer_last_name": "Pinned", "job_address": "Keep this clock",
    })

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json={
                **PAYLOAD,
                "scheduled_start": zone_window(DAY, time(13, 0), time(17, 0))[0].isoformat(),
                "arrival_window_id": "13-17",
            })
            assert booked.status_code == 200, booked.text
            eta = datetime.fromisoformat(booked.json()["estimated_arrival"])
            assert _inside(eta, 13, 17)
            pinned = next(job for job in db.jobs.docs if job["id"] == "exact-1")
            assert pinned["scheduled_start"] == nine.isoformat()
            assert pinned.get("arrival_window_id") in (None, "")

    asyncio.run(run())


def test_moving_a_window_job_too_far_is_refused_and_the_window_stays(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json={
                **PAYLOAD,
                "scheduled_start": zone_window(DAY, time(8, 0), time(12, 0))[0].isoformat(),
                "arrival_window_id": "08-12",
            })
            assert booked.status_code == 200, booked.text
            job_id = booked.json()["job_id"]
            far = await client.patch(f"/api/jobs/{job_id}", headers=_office(), json={
                "job_address": "Surprise, AZ",
            })
            assert far.status_code == 400, far.text
            kept = next(job for job in db.jobs.docs if job["id"] == job_id)
            assert kept["arrival_window_id"] == "08-12"
            assert "Surprise" not in (kept.get("job_address") or "")
            near = await client.patch(f"/api/jobs/{job_id}", headers=_office(), json={
                "job_address": "Mesa east, AZ",
            })
            assert near.status_code == 200, near.text
            moved = next(job for job in db.jobs.docs if job["id"] == job_id)
            assert moved["arrival_window_id"] == "08-12"
            assert _inside(datetime.fromisoformat(moved["estimated_arrival"]), 8, 12)

    asyncio.run(run())


SHOP1 = (33.111111, -111.222222)
JUST_BEFORE = datetime(2026, 11, 18, 19, 59, tzinfo=timezone.utc)  # 12:59 PM Phoenix


def _window_body(window_id, hour, address="Mesa, AZ"):
    start, _end = zone_window(DAY, time(hour, 0), time(17, 0))
    return {**PAYLOAD, "job_address": address, "scheduled_start": start.isoformat(), "arrival_window_id": window_id}


def test_another_shops_job_does_not_appear_in_portal_responses(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])

    async def geo(address):
        text = address.lower()
        if "surprise" in text:
            point = FAR
        elif "shop-one" in text:
            point = SHOP1
        else:
            point = NEAR
        return {"lat": point[0], "lng": point[1], "formatted_address": address, "in_metro": True, "source": "google"}

    monkeypatch.setattr(server, "geocode_address", geo)
    monkeypatch.setattr(server, "geocode_for_regeocode", geo)

    async def run():
        async with _client() as client:
            secret = await client.post("/api/portal/book", headers=_portal(), json=_window_body("08-12", 8, "shop-one Mesa"))
            assert secret.status_code == 200, secret.text
            own = await client.post("/api/portal/book", headers=_portal("su-2"), json=_window_body("10-14", 10, "Mesa east, AZ"))
            assert own.status_code == 200, own.text
            secret_id = secret.json()["job_id"]
            own_id = own.json()["job_id"]
            responses = [
                await client.get(f"/api/portal/day-map?date_str={DAY.isoformat()}", headers=_portal("su-2")),
                await client.get("/api/portal/jobs", headers=_portal("su-2")),
                await client.get(f"/api/portal/jobs/{own_id}", headers=_portal("su-2")),
            ]
            for response in responses:
                assert response.status_code == 200, response.text
                text = json.dumps(response.json())
                assert secret_id not in text
                assert "33.111111" not in text
                assert "-111.222222" not in text
                assert "route_fingerprint" not in text
                assert "route_plan_at" not in text
            stored = next(job for job in db.jobs.docs if job["id"] == own_id)
            digest = stored["route_fingerprint"]
            assert len(digest) == 64
            assert secret_id not in digest
            assert "33.11111" not in digest

    asyncio.run(run())


def test_concurrent_bookings_leave_one_job_in_a_full_window(monkeypatch):
    db = _db()
    db.technicians.docs[0]["job_duration_minutes"] = 240
    _install(monkeypatch, db, NOW, [])

    async def run():
        async with _client() as client:
            async def book(address):
                return await client.post(
                    "/api/portal/book", headers=_portal(), json=_window_body("08-12", 8, address),
                )

            results = await asyncio.gather(
                book("Mesa, AZ"), book("Mesa east, AZ"), book("Mesa west, AZ"),
            )
            codes = [response.status_code for response in results]
            assert codes.count(200) == 1, [response.text for response in results]
            assert all(code in (200, 400, 409) for code in codes)
            live = [job for job in db.jobs.docs if job.get("status") not in ("cancelled", "declined")]
            assert len(live) == 1
            assert _inside(datetime.fromisoformat(live[0]["estimated_arrival"]), 8, 12)

    asyncio.run(run())


def test_a_window_that_fails_the_replan_is_removed(monkeypatch, caplog):
    db = _db()
    sent = []

    async def quiet(*args, **kwargs):
        sent.append(kwargs)
        return {"delivered": False}

    _install(monkeypatch, db, NOW, [])
    monkeypatch.setattr(server, "send_email", quiet)

    async def fail(*args, **kwargs):
        return False

    monkeypatch.setattr(server, "_resequence_group", fail)

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json=_window_body("08-12", 8))
            assert booked.status_code == 409, booked.text
            assert db.jobs.docs == []
            assert db.new_booking_alerts.docs == []

    with caplog.at_level(logging.WARNING):
        asyncio.run(run())
    assert any("did not fit" in record.message for record in caplog.records)
    assert sent == []


def test_an_unsolved_day_is_logged_and_not_stamped(monkeypatch, caplog):
    from error_alerts import reset_alerts
    reset_alerts()
    server._unsolved_recent.clear()
    db = _db()
    _install(monkeypatch, db, NOW, [])
    monkeypatch.setenv("ALERT_EMAIL", "alerts@example.com")
    alerts = []
    monkeypatch.setattr(server, "schedule_error_alert", lambda payload: alerts.append(payload))
    monkeypatch.setattr(server, "sequence_stops", lambda *args, **kwargs: None)
    start, end = zone_window(DAY, time(8, 0), time(12, 0))
    db.jobs.docs.append({
        "id": "flex-1", "technician_id": "caleb", "shop_id": "shop-1", "status": "booked",
        "scheduled_start": start.isoformat(),
        "scheduled_end": (start + timedelta(minutes=20)).isoformat(),
        "duration_minutes": 20, "job_lat": NEAR[0], "job_lng": NEAR[1],
        "arrival_window_id": "08-12", "arrival_window_label": "8:00–12:00",
        "arrival_window_start": start.isoformat(), "arrival_window_end": end.isoformat(),
        "estimated_arrival": start.isoformat(),
    })

    async def run():
        jobs = await server._load_day_jobs(DAY)
        await server._resequence_day(DAY, jobs, NOW)

    with caplog.at_level(logging.WARNING):
        asyncio.run(run())
    stored = db.jobs.docs[0]
    assert "route_plan_at" not in stored
    assert "route_fingerprint" not in stored
    assert alerts and alerts[0]
    blob = json.dumps(alerts[0])
    assert "no order" in blob
    assert "flex-1" not in blob
    assert "33.42" not in blob
    assert any("no order" in record.message for record in caplog.records)
    caplog.clear()

    async def again():
        jobs = await server._load_day_jobs(DAY)
        await server._resequence_day(DAY, jobs, NOW + timedelta(minutes=1))

    with caplog.at_level(logging.WARNING):
        asyncio.run(again())
    assert not any("no order" in record.message for record in caplog.records)
    assert len(alerts) == 1


def test_a_late_exact_job_still_leaves_the_afternoon_windows(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])
    day = NOW.astimezone(server.BUSINESS_TZ).date()
    nine, _end = zone_window(day, time(9, 0), time(17, 0))
    db.jobs.docs.append({
        "id": "exact-late", "technician_id": "caleb", "status": "booked", "shop_id": "shop-2",
        "scheduled_start": nine.isoformat(),
        "scheduled_end": (nine + timedelta(minutes=20)).isoformat(),
        "duration_minutes": 20, "job_lat": NEAR[0], "job_lng": NEAR[1],
    })

    async def run():
        async with _client() as client:
            offered = await client.post("/api/portal/availability", headers=_portal(), json={
                "job_address": "Mesa, AZ", "date": day.isoformat(),
            })
            assert offered.status_code == 200, offered.text
            ids = [row["id"] for row in offered.json()["windows"]]
            assert "10-14" in ids
            assert "13-17" in ids
            pinned = next(job for job in db.jobs.docs if job["id"] == "exact-late")
            assert pinned["scheduled_start"] == nine.isoformat()

    asyncio.run(run())


def test_five_pm_replans_tomorrow_and_four_fifty_nine_does_not(monkeypatch):
    from windows import route_fingerprint
    db = _db()
    _install(monkeypatch, db, NOW, [])
    start, end = zone_window(DAY, time(8, 0), time(12, 0))
    job = {
        "id": "tomorrow-1", "technician_id": "caleb", "shop_id": "shop-1", "status": "booked",
        "scheduled_start": start.isoformat(),
        "scheduled_end": (start + timedelta(minutes=20)).isoformat(),
        "duration_minutes": 20, "job_lat": NEAR[0], "job_lng": NEAR[1],
        "arrival_window_id": "08-12", "arrival_window_label": "8:00–12:00",
        "arrival_window_start": start.isoformat(), "arrival_window_end": end.isoformat(),
        "estimated_arrival": start.isoformat(),
    }
    job["route_fingerprint"] = route_fingerprint([job])
    stamped = datetime(2026, 11, 17, 19, 0, tzinfo=timezone.utc).isoformat()
    job["route_plan_at"] = stamped
    db.jobs.docs.append(job)
    before = datetime(2026, 11, 17, 23, 59, tzinfo=timezone.utc)
    evening = datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc)

    async def run():
        await server.run_scheduled_replans(before)
        assert db.jobs.docs[0]["route_plan_at"] == stamped
        await server.run_scheduled_replans(evening)

    asyncio.run(run())
    stored = db.jobs.docs[0]
    assert stored["route_plan_at"] != stamped
    assert _inside(datetime.fromisoformat(stored["estimated_arrival"]), 8, 12)


def test_same_day_books_just_before_the_one_oclock_cutoff(monkeypatch):
    db = _db()
    _install(monkeypatch, db, JUST_BEFORE, [])
    day = JUST_BEFORE.astimezone(server.BUSINESS_TZ).date()
    start, _end = zone_window(day, time(13, 0), time(17, 0))

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json={
                **PAYLOAD,
                "scheduled_start": start.isoformat(),
                "arrival_window_id": "13-17",
            })
            assert booked.status_code == 200, booked.text
            assert booked.json()["arrival_window_id"] == "13-17"
            assert _inside(datetime.fromisoformat(booked.json()["estimated_arrival"]), 13, 17, day=day)

    asyncio.run(run())


def test_owner_reschedule_clears_the_window(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])
    new_start, _end = zone_window(DAY, time(15, 0), time(17, 0))

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json=_window_body("08-12", 8))
            assert booked.status_code == 200, booked.text
            job_id = booked.json()["job_id"]
            moved = await client.post(f"/api/jobs/{job_id}/reschedule", headers=_office(), json={
                "scheduled_start": new_start.isoformat(),
                "reason": "shop asked for 3",
            })
            assert moved.status_code == 200, moved.text
            body = moved.json()
            assert not body.get("arrival_window_id")
            assert datetime.fromisoformat(body["scheduled_start"]) == new_start

    asyncio.run(run())


def test_echoing_the_loaded_time_keeps_the_window(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])
    new_start, _end = zone_window(DAY, time(16, 0), time(17, 0))

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json=_window_body("08-12", 8))
            assert booked.status_code == 200, booked.text
            job_id = booked.json()["job_id"]
            stored = next(job for job in db.jobs.docs if job["id"] == job_id)
            echoed = await client.patch(f"/api/jobs/{job_id}", headers=_office(), json={
                "scheduled_start": stored["scheduled_start"],
                "job_address": "Mesa east, AZ",
            })
            assert echoed.status_code == 200, echoed.text
            assert echoed.json()["arrival_window_id"] == "08-12"
            changed = await client.patch(f"/api/jobs/{job_id}", headers=_office(), json={
                "scheduled_start": new_start.isoformat(),
            })
            assert changed.status_code == 200, changed.text
            assert not changed.json().get("arrival_window_id")

    asyncio.run(run())


def test_an_edit_recheck_uses_the_jobs_own_duration(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])

    async def geo(address):
        text = address.lower()
        point = (33.43, -111.84) if "east" in text else NEAR
        if "surprise" in text:
            point = FAR
        return {"lat": point[0], "lng": point[1], "formatted_address": address, "in_metro": True, "source": "google"}

    monkeypatch.setattr(server, "geocode_address", geo)
    monkeypatch.setattr(server, "geocode_for_regeocode", geo)
    pin, _end = zone_window(DAY, time(11, 30), time(17, 0))
    db.jobs.docs.append({
        "id": "pin-late", "technician_id": "caleb", "shop_id": "shop-2", "status": "booked",
        "scheduled_start": pin.isoformat(),
        "scheduled_end": (pin + timedelta(minutes=20)).isoformat(),
        "duration_minutes": 20, "job_lat": NEAR[0], "job_lng": NEAR[1],
        "job_address": "Pinned late",
    })

    async def run():
        async with _client() as client:
            booked = await client.post("/api/portal/book", headers=_portal(), json=_window_body("08-12", 8))
            assert booked.status_code == 200, booked.text
            job_id = booked.json()["job_id"]
            stored = next(job for job in db.jobs.docs if job["id"] == job_id)
            stored["duration_minutes"] = 200
            refused = await client.patch(f"/api/jobs/{job_id}", headers=_office(), json={
                "job_address": "Mesa east, AZ",
            })
            assert refused.status_code == 400, refused.text
            kept = next(job for job in db.jobs.docs if job["id"] == job_id)
            assert kept["arrival_window_id"] == "08-12"
            assert kept["job_address"] != "Mesa east, AZ"

    asyncio.run(run())


def test_a_legacy_job_without_a_window_stays_exact(monkeypatch):
    db = _db()
    _install(monkeypatch, db, NOW, [])
    start, _end = zone_window(DAY, time(9, 0), time(17, 0))
    db.jobs.docs.append({
        "id": "legacy-1", "shop_id": "shop-1", "shop_name": "Preferred Glass",
        "technician_id": "caleb", "status": "booked", "zone": "east",
        "scheduled_start": start.isoformat(),
        "scheduled_end": (start + timedelta(minutes=45)).isoformat(),
        "job_lat": NEAR[0], "job_lng": NEAR[1], "job_address": "Old stop",
        "customer_last_name": "Old",
    })

    async def run():
        async with _client() as client:
            listed = await client.get(f"/api/jobs?date_str={DAY.isoformat()}", headers=_office())
            assert listed.status_code == 200, listed.text
            row = next(job for job in listed.json() if job["id"] == "legacy-1")
            assert not row.get("arrival_window_id")
            own_map = await client.get(f"/api/portal/day-map?date_str={DAY.isoformat()}", headers=_portal())
            assert own_map.status_code == 200, own_map.text
            own = next(job for job in own_map.json()["own"] if job["id"] == "legacy-1")
            assert not own.get("arrival_window_id")
            assert "route_fingerprint" not in own
            other_map = await client.get(
                f"/api/portal/day-map?date_str={DAY.isoformat()}", headers=_portal("su-2"),
            )
            stop = other_map.json()["others"][0]
            assert set(stop) == {"route_order", "arrival_start", "arrival_end"}
            assert "legacy-1" not in json.dumps(stop)
            edited = await client.patch("/api/jobs/legacy-1", headers=_office(), json={"notes": "gate code"})
            assert edited.status_code == 200, edited.text
            assert not edited.json().get("arrival_window_id")
            assert edited.json().get("notes") == "gate code"

    asyncio.run(run())
