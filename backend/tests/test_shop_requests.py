"""A public shop request is what the owner sees on /requests.

    cd backend && pytest tests/test_shop_requests.py -v
"""
import asyncio
import os
import sys

import httpx
from starlette.requests import Request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402
from onboarding import (  # noqa: E402
    SHOP_REQUEST_ATTEMPT_LIMIT,
    SHOP_REQUEST_LIMIT_MESSAGE,
    reset_rate_limits,
)


def _match(doc, query):
    for key, expected in query.items():
        if doc.get(key) != expected:
            return False
    return True


class _Cursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *args, **kwargs):
        return self

    async def to_list(self, n):
        return self.docs[:n]


class _Store:
    def __init__(self):
        self.docs = []

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if _match(doc, query):
                return {k: v for k, v in doc.items() if k != "_id"}
        return None

    def find(self, query, projection=None):
        return _Cursor([
            {k: v for k, v in doc.items() if k != "_id"}
            for doc in self.docs if _match(doc, query)
        ])

    async def insert_one(self, doc):
        self.docs.append(dict(doc))


class _DB:
    def __init__(self):
        self.shop_requests = _Store()


def _request(ip="203.0.113.80"):
    return Request({
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/public/shop-requests",
        "raw_path": b"/api/public/shop-requests",
        "query_string": b"",
        "headers": [(b"x-forwarded-for", ip.encode())],
        "client": (ip, 12345),
        "server": ("test", 80),
    })


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")


def test_submitted_request_shows_in_the_owner_list(monkeypatch):
    reset_rate_limits()
    db = _DB()
    formatted = "1 E Main St, Gilbert, AZ 85234"

    async def geo(address):
        return {
            "lat": 33.352826, "lng": -111.789027,
            "formatted_address": formatted,
            "in_metro": True, "fallback": False, "source": "google",
        }

    sent = []

    async def fake_send(to, subject, html, kind="transactional", meta=None, reply_to=None):
        sent.append({"to": to, "subject": subject, "kind": kind})
        return {"delivered": True}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "geocode_address", geo)
    monkeypatch.setattr(server, "send_email", fake_send)

    async def run():
        older = {
            "id": "older", "shop_name": "Older Glass", "contact_name": "Bo",
            "mobile": "+14805550199", "email": "bo@older.test",
            "address": formatted, "status": "pending",
            "created_at": "2026-11-01T00:00:00+00:00",
        }
        await db.shop_requests.insert_one(older)
        body = server.ShopRequestIn(
            shop_name="TEST Jarvis Signup Shop",
            contact_name="Ada Glass",
            mobile="4805550100",
            email="Ada@example.com",
            address="1 E Main St, Gilbert, AZ",
            address_confirmed=True,
            confirmed_address=formatted,
        )
        created = await server.create_shop_request(body, _request())
        assert created["ok"] is True
        assert sent and sent[0]["kind"] == "shop_request"
        assert "TEST Jarvis Signup Shop" in sent[0]["subject"]
        page = await server.list_shop_requests(tech={"id": "owner", "role": "owner"})
        rows = page["requests"]
        assert page["total"] == 2
        assert [row["shop_name"] for row in rows] == ["TEST Jarvis Signup Shop", "Older Glass"]
        fresh = rows[0]
        assert fresh["status"] == "pending"
        assert fresh["email"] == "ada@example.com"
        assert fresh["contact_name"] == "Ada Glass"
        assert fresh["address"] == formatted

    asyncio.run(run())


def test_shop_requests_are_limited_per_network(monkeypatch):
    reset_rate_limits()
    db = _DB()
    formatted = "1 E Main St, Gilbert, AZ 85234"
    geo_calls = []
    sent = []

    async def geo(address):
        geo_calls.append(address)
        return {
            "lat": 33.352826, "lng": -111.789027,
            "formatted_address": formatted,
            "in_metro": True, "fallback": False, "source": "google",
            "location_type": "ROOFTOP",
        }

    async def fake_send(to, subject, html, kind="transactional", meta=None, reply_to=None):
        sent.append(subject)
        return {"delivered": True}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "geocode_address", geo)
    monkeypatch.setattr(server, "send_email", fake_send)

    def payload(index):
        return {
            "shop_name": f"Shop {index} Glass",
            "contact_name": "Ada Glass",
            "mobile": "4805550100",
            "email": f"ada{index}@example.com",
            "address": "1 E Main St, Gilbert, AZ",
            "place_id": "places-gilbert",
            "address_confirmed": True,
            "confirmed_address": formatted,
        }

    async def run():
        async with _client() as client:
            first = {"X-Forwarded-For": "203.0.113.90"}
            codes = []
            for index in range(SHOP_REQUEST_ATTEMPT_LIMIT):
                response = await client.post(
                    "/api/public/shop-requests", headers=first, json=payload(index),
                )
                codes.append(response.status_code)
            locked = await client.post(
                "/api/public/shop-requests", headers=first, json=payload(99),
            )
            other = await client.post(
                "/api/public/shop-requests",
                headers={"X-Forwarded-For": "203.0.113.91"},
                json=payload(100),
            )
            return codes, locked, other

    codes, locked, other = asyncio.run(run())
    assert codes == [200] * SHOP_REQUEST_ATTEMPT_LIMIT
    assert locked.status_code == 429
    assert locked.json()["detail"] == SHOP_REQUEST_LIMIT_MESSAGE
    assert other.status_code == 200, other.text
    assert len(db.shop_requests.docs) == SHOP_REQUEST_ATTEMPT_LIMIT + 1
    assert len(sent) == SHOP_REQUEST_ATTEMPT_LIMIT + 1
    assert len(geo_calls) == SHOP_REQUEST_ATTEMPT_LIMIT + 1
