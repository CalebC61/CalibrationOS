"""Shop windows on the portal, and the day-map privacy that goes with them.

Drive times are injected. No live Mongo and no Google call.
"""
import asyncio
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
            assert body["slots"] == []
            ids = [row["id"] for row in body["windows"]]
            assert ids == ["08-12", "10-14", "13-17"]
            for row in body["windows"]:
                eta = datetime.fromisoformat(row["estimated_arrival"])
                assert datetime.fromisoformat(row["start"]) <= eta <= datetime.fromisoformat(row["end"])
            near_calls = len(calls)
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
            return near_calls

    near_calls = asyncio.run(run())
    # One cached pair each way. Not the old 15-minute grid.
    assert near_calls <= 8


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
            assert set(stop) == {"route_order", "arrival_start", "arrival_end", "job_lat", "job_lng"}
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
