"""Public shop signup: one request creates the shop, and a suspended shop cannot book.

    cd backend && pytest tests/test_public_signup.py -v
"""
import asyncio
import os
import sys

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402
from onboarding import (  # noqa: E402
    AGREEMENT_VERSION,
    INVITE_REQUEST_ATTEMPT_LIMIT,
    INVITE_REQUEST_LIMIT_MESSAGE,
    SIGNUP_ATTEMPT_LIMIT,
    reset_rate_limits,
    resolve_frontend_url,
)


def _match(doc, query):
    for key, expected in query.items():
        if isinstance(expected, dict):
            return False
        if doc.get(key) != expected:
            return False
    return True


def _project(doc, projection):
    out = {k: v for k, v in doc.items() if k != "_id"}
    if not projection:
        return out
    if any(v == 0 for v in projection.values()):
        for key, flag in projection.items():
            if flag == 0:
                out.pop(key, None)
        return out
    return {k: out[k] for k in projection if k in out}


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *args, **kwargs):
        return self

    async def to_list(self, limit):
        return self.docs[:limit]


class _Store:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if _match(doc, query):
                return _project(doc, projection)
        return None

    def find(self, query, projection=None):
        return _Cursor([_project(d, projection) for d in self.docs if _match(d, query)])

    async def update_one(self, query, update):
        for doc in self.docs:
            if _match(doc, query):
                for key, value in update.get("$set", {}).items():
                    doc[key] = value
                return

    async def insert_one(self, doc):
        self.docs.append(dict(doc))


class _DB:
    def __init__(self):
        self.shops = _Store()
        self.shop_users = _Store()
        self.invites = _Store()
        self.email_outbox = _Store()


ROUGH_PIN = {
    "lat": 33.3528,
    "lng": -111.789,
    "formatted_address": "100 W Guadalupe Rd, Gilbert, AZ 85233, USA",
    "in_metro": True,
    "source": "google",
    "partial_match": False,
    "fallback": False,
    "location_type": "GEOMETRIC_CENTER",
}


def _body(**overrides):
    payload = {
        "shop_name": "Jarvis Glass",
        "contact_name": "Ada Glass",
        "mobile": "4805550100",
        "email": "ada@jarvis.example",
        "password": "longenough",
        "address": "100 W Guadalupe Rd, Gilbert, AZ",
        "place_id": "places-gilbert",
        "address_confirmed": False,
        "terms_signature": "Ada Glass",
        "terms_agreed": True,
        "charge_accepted": True,
    }
    payload.update(overrides)
    return payload


def _install(monkeypatch, geo=None):
    reset_rate_limits()
    db = _DB()
    emails = []

    async def send_email(to, subject, html, kind="transactional", meta=None, reply_to=None):
        emails.append({"to": to, "subject": subject, "html": html, "kind": kind})
        return {"delivered": True, "kind": kind}

    async def geocode(address):
        pin = dict(ROUGH_PIN if geo is None else geo)
        pin.setdefault("formatted_address", address)
        return pin

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "send_email", send_email)
    monkeypatch.setattr(server, "geocode_address", geocode)
    monkeypatch.setattr(server, "get_stripe", lambda: None)
    return db, emails


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")


def test_signup_creates_the_shop_user_agreement_and_jwt(monkeypatch):
    db, emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops", json=_body())

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token"]
    assert body["booking_open"] is False
    assert body["stripe_unavailable"] is True
    assert len(db.shops.docs) == 1
    assert len(db.shop_users.docs) == 1
    assert db.invites.docs == []
    shop = db.shops.docs[0]
    user = db.shop_users.docs[0]
    assert shop["signup_source"] == "self_serve"
    assert shop["pricing_tier"] == "standard"
    assert shop["wholesale_schedule"] == "standard"
    assert shop["requires_billing_setup"] is True
    assert shop["status"] == "active"
    assert shop["address"] == ROUGH_PIN["formatted_address"]
    assert user["email"] == "ada@jarvis.example"
    assert user["agreement_version"] == AGREEMENT_VERSION
    assert user["terms_signature"] == "Ada Glass"
    assert user["agreement_text"]
    assert "Triple / Subaru $185" in user["agreement_text"]
    assert user["password_hash"] != "longenough"
    assert server.verify_password("longenough", user["password_hash"])
    assert user["stripe_payment_method_id"] is None
    assert emails and emails[0]["kind"] == "shop_request"
    assert "Gilbert" in emails[0]["html"]
    assert "/requests" in emails[0]["html"]


def test_self_serve_known_shop_name_stays_on_standard_and_does_not_match_xero(monkeypatch):
    from xero_invoice import contact_search_name, rate_schedule_name

    db, _emails = _install(monkeypatch)
    db.shops.docs.append({
        "id": "real-preferred",
        "name": "Preferred Auto Glass",
        "contact_email": "office@preferred.example",
    })

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops", json=_body(
                shop_name="Preferred Auto Glass",
                email="stranger@example.com",
                contact_name="Pat Stranger",
                second_location=True,
            ))

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    shop = next(doc for doc in db.shops.docs if doc.get("signup_source") == "self_serve")
    assert shop["name"] == "Preferred Auto Glass"
    assert shop["wholesale_schedule"] == "standard"
    assert shop["pricing_tier"] == "standard"
    assert shop["second_location"] is True
    assert rate_schedule_name(shop) == "standard"
    assert contact_search_name(shop) is None
    assert server.shop_price_for(shop, "dynamic") == 125
    assert server.shop_price_for(shop, "triple") == 185
    real = next(doc for doc in db.shops.docs if doc["id"] == "real-preferred")
    assert rate_schedule_name(real) == "preferred"
    assert contact_search_name(real) == "Preferred Auto Glass"


def test_duplicate_email_returns_409_and_points_at_login(monkeypatch):
    db, _emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            first = await client.post("/api/public/shops", json=_body())
            second = await client.post("/api/public/shops", json=_body(
                shop_name="Another Glass", email="Ada@jarvis.example",
            ))
            return first, second

    first, second = asyncio.run(run())
    assert first.status_code == 200, first.text
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["code"] == "duplicate_email"
    assert "Log in" in detail["message"]
    assert detail["login_path"] == "/portal/login"
    assert detail["forgot_path"] == "/portal/forgot"
    assert len(db.shops.docs) == 1


def test_places_selection_skips_the_confirmation_submit(monkeypatch):
    db, _emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            typed = await client.post("/api/public/shops", json=_body(
                email="typed@jarvis.example", place_id=None, address_confirmed=False,
            ))
            picked = await client.post("/api/public/shops", json=_body(
                email="picked@jarvis.example", shop_name="Picked Glass",
                place_id="ChIJ-suggestion", address_confirmed=False,
            ))
            return typed, picked

    typed, picked = asyncio.run(run())
    assert typed.status_code == 409
    assert typed.json()["detail"]["code"] == "needs_confirmation"
    assert picked.status_code == 200, picked.text
    assert len(db.shops.docs) == 1
    assert db.shops.docs[0]["name"] == "Picked Glass"


def test_a_clean_free_typed_address_also_skips_confirmation(monkeypatch):
    clean = dict(ROUGH_PIN)
    clean["location_type"] = "ROOFTOP"
    _install(monkeypatch, geo=clean)

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops", json=_body(
                email="roof@jarvis.example", place_id=None, address_confirmed=False,
            ))

    response = asyncio.run(run())
    assert response.status_code == 200, response.text


def test_suspended_shop_cannot_book(monkeypatch):
    db, _emails = _install(monkeypatch)
    db.shops.docs.append({
        "id": "shop-1",
        "name": "Held Glass",
        "booking_link_token": "tok",
        "status": "suspended",
        "requires_billing_setup": True,
        "lat": 33.35,
        "lng": -111.79,
        "address": "1 Main, Gilbert, AZ",
        "geocode_source": "google",
    })
    db.shop_users.docs.append({
        "id": "su-held",
        "shop_id": "shop-1",
        "is_active": True,
        "agreement_version": AGREEMENT_VERSION,
        "terms_signed_at": "t",
        "terms_signature": "Ada Glass",
        "stripe_payment_method_id": "pm_1",
        "charge_authorization_accepted_at": "t",
    })
    async def run():
        async with _client() as client:
            return await client.post("/api/portal/book", headers={
                "Authorization": f"Bearer {server.make_portal_token('su-held')}",
            }, json={
                "booking_token": "tok",
                "job_address": "1 Main, Gilbert, AZ",
                "scheduled_start": "2026-11-20T17:00:00+00:00",
                "customer_last_name": "Ng",
                "year": 2024,
                "make": "Subaru",
                "model": "Outback",
                "adas_system": "multi_camera",
                "calibration_type": "triple",
                "notification_phone": "4805550100",
            })

    response = asyncio.run(run())
    assert response.status_code == 403
    assert "suspended" in response.json()["detail"].lower()


def test_shop_address_reuses_the_signup_pin(monkeypatch):
    async def boom(address):
        raise AssertionError(address)

    monkeypatch.setattr(server, "geocode_address", boom)
    shop = {
        "address": "100 W Guadalupe Rd, Gilbert, AZ 85233, USA",
        "formatted_address": "100 W Guadalupe Rd, Gilbert, AZ 85233, USA",
        "lat": 33.3528,
        "lng": -111.789,
        "geocode_source": "google",
    }
    pin = asyncio.run(server._pin_for_job(shop, "100 w guadalupe rd gilbert az 85233 usa"))
    assert pin["lat"] == 33.3528
    assert pin["source"] == "google"


def test_request_new_does_not_claim_mail_is_on_the_way_when_held(monkeypatch):
    db, _emails = _install(monkeypatch)
    monkeypatch.setenv("SHOP_EMAILS_ENABLED", "false")
    monkeypatch.delenv("TEST_EMAIL_ALLOWLIST", raising=False)
    monkeypatch.setattr(server, "FRONTEND_URL", "")
    db.shops.docs.append({"id": "shop-1", "name": "Jarvis Glass"})
    db.invites.docs.append({
        "id": "inv-1",
        "token": "expired-token",
        "shop_id": "shop-1",
        "shop_name": "Jarvis Glass",
        "recipient_email": "ada@jarvis.example",
        "status": "expired",
        "expires_at": "2000-01-01T00:00:00+00:00",
    })
    async def run():
        async with _client() as client:
            return await client.post("/api/public/invites/expired-token/request-new")

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["held"] is True
    assert "on the way" not in body["message"].lower()
    created = [row for row in db.invites.docs if row.get("status") == "pending"]
    assert created
    assert created[-1]["register_url"].startswith("https://")
    assert "/portal/invite/" in created[-1]["register_url"]
    assert created[-1]["email_status"] == "held"


def test_request_new_is_limited_per_network(monkeypatch):
    db, _emails = _install(monkeypatch)
    monkeypatch.setenv("SHOP_EMAILS_ENABLED", "false")
    monkeypatch.delenv("TEST_EMAIL_ALLOWLIST", raising=False)
    monkeypatch.setattr(server, "FRONTEND_URL", "")
    db.shops.docs.append({"id": "shop-1", "name": "Jarvis Glass"})
    db.invites.docs.append({
        "id": "inv-1",
        "token": "expired-token",
        "shop_id": "shop-1",
        "shop_name": "Jarvis Glass",
        "recipient_email": "ada@jarvis.example",
        "status": "pending",
        "expires_at": "2000-01-01T00:00:00+00:00",
    })

    async def run():
        async with _client() as client:
            first = {"X-Forwarded-For": "203.0.113.70"}
            codes = []
            for _ in range(INVITE_REQUEST_ATTEMPT_LIMIT):
                response = await client.post(
                    "/api/public/invites/expired-token/request-new", headers=first,
                )
                codes.append(response.status_code)
            locked = await client.post(
                "/api/public/invites/expired-token/request-new", headers=first,
            )
            before_other = len(db.invites.docs)
            other = await client.post(
                "/api/public/invites/expired-token/request-new",
                headers={"X-Forwarded-For": "203.0.113.71"},
            )
            return codes, locked, before_other, other

    codes, locked, before_other, other = asyncio.run(run())
    assert codes == [200] * INVITE_REQUEST_ATTEMPT_LIMIT
    assert locked.status_code == 429
    assert locked.json()["detail"] == INVITE_REQUEST_LIMIT_MESSAGE
    assert before_other == 1 + INVITE_REQUEST_ATTEMPT_LIMIT
    assert other.status_code == 200, other.text
    assert len(db.invites.docs) == before_other + 1


def test_shop_check_ok_does_not_create_a_shop(monkeypatch):
    db, emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops/check", json=_body())

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    assert db.shops.docs == []
    assert db.shop_users.docs == []
    assert emails == []


def test_shop_check_duplicate_email_matches_signup_and_creates_nothing(monkeypatch):
    db, _emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            created = await client.post("/api/public/shops", json=_body())
            checked = await client.post("/api/public/shops/check", json=_body(
                shop_name="Another Glass", email="Ada@jarvis.example",
            ))
            again = await client.post("/api/public/shops", json=_body(
                shop_name="Another Glass", email="Ada@jarvis.example",
            ))
            return created, checked, again

    created, checked, again = asyncio.run(run())
    assert created.status_code == 200, created.text
    assert checked.status_code == 409
    assert again.status_code == 409
    assert checked.json()["detail"] == again.json()["detail"]
    assert checked.json()["detail"]["code"] == "duplicate_email"
    assert set(checked.json().keys()) == {"detail"}
    assert len(db.shops.docs) == 1


def test_shop_check_duplicate_name_and_second_location(monkeypatch):
    _install(monkeypatch)

    async def run():
        async with _client() as client:
            await client.post("/api/public/shops", json=_body())
            checked = await client.post("/api/public/shops/check", json=_body(
                email="other@jarvis.example",
            ))
            allowed = await client.post("/api/public/shops/check", json=_body(
                email="second@jarvis.example", second_location=True,
            ))
            return checked, allowed

    checked, allowed = asyncio.run(run())
    assert checked.status_code == 409
    assert checked.json()["detail"]["code"] == "duplicate_name"
    assert "second location" in checked.json()["detail"]["message"]
    assert allowed.status_code == 200, allowed.text
    assert allowed.json() == {"ok": True}


def test_shop_check_asks_for_address_confirmation_without_creating(monkeypatch):
    db, _emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            checked = await client.post("/api/public/shops/check", json=_body(
                place_id=None, address_confirmed=False,
            ))
            created = await client.post("/api/public/shops", json=_body(
                place_id=None, address_confirmed=False, email="other@jarvis.example",
                shop_name="Other Glass",
            ))
            return checked, created

    checked, created = asyncio.run(run())
    assert checked.status_code == 409
    assert checked.json()["detail"]["code"] == "needs_confirmation"
    assert checked.json()["detail"]["formatted_address"] == ROUGH_PIN["formatted_address"]
    assert checked.json()["detail"] == created.json()["detail"]
    assert db.shops.docs == []


def test_shop_check_confirms_the_address_before_reporting_a_duplicate_email(monkeypatch):
    db, _emails = _install(monkeypatch)
    db.shop_users.docs.append({"email": "ada@jarvis.example", "shop_id": "existing"})

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops/check", json=_body(
                place_id=None, address_confirmed=False,
            ))

    response = asyncio.run(run())
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "needs_confirmation"


def test_shop_check_does_not_require_a_card(monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(server, "get_stripe", lambda: object())

    async def run():
        async with _client() as client:
            return await client.post("/api/public/shops/check", json=_body())

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}


def test_shop_check_shares_the_signup_rate_limit(monkeypatch):
    _install(monkeypatch)

    async def run():
        async with _client() as client:
            codes = []
            for i in range(SIGNUP_ATTEMPT_LIMIT):
                response = await client.post("/api/public/shops/check", json=_body(
                    email=f"user{i}@jarvis.example", shop_name=f"Shop {i} Glass",
                ))
                codes.append(response.status_code)
            blocked_check = await client.post("/api/public/shops/check", json=_body(
                email="blocked@jarvis.example", shop_name="Blocked Glass",
            ))
            blocked_create = await client.post("/api/public/shops", json=_body(
                email="create@jarvis.example", shop_name="Create Glass",
            ))
            return codes, blocked_check.status_code, blocked_create.status_code

    codes, check_status, create_status = asyncio.run(run())
    assert codes == [200] * SIGNUP_ATTEMPT_LIMIT
    assert check_status == 429
    assert create_status == 429


def test_signup_card_setup_accepts_only_cards(monkeypatch):
    _install(monkeypatch)
    created = []

    class _Intent:
        id = "seti_test"
        client_secret = "seti_test_secret"

    class _SetupIntents:
        def create(self, payload):
            created.append(payload)
            return _Intent()

    class _Client:
        def __init__(self):
            self.v1 = type("V1", (), {"setup_intents": _SetupIntents()})()

    monkeypatch.setattr(server, "get_stripe", lambda: _Client())

    async def run():
        async with _client() as client:
            return await client.post("/api/public/card-setup")

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    assert response.json()["client_secret"] == "seti_test_secret"
    assert created[0]["allowed_payment_method_types"] == ["card"]
    assert "payment_method_types" not in created[0]
    assert "automatic_payment_methods" not in created[0]


BUSINESS_ADDRESS = "Downtown Phoenix Inc, 1 E Washington St, Phoenix, AZ 85004, USA"
STREET_ADDRESS = "1 E Washington St, Phoenix, AZ 85004, USA"
DOWNTOWN_COMPONENTS = [
    {
        "long_name": "Downtown Phoenix Inc",
        "short_name": "Downtown Phoenix Inc",
        "types": ["establishment", "point_of_interest"],
    },
    {"long_name": "1", "short_name": "1", "types": ["street_number"]},
    {"long_name": "East Washington Street", "short_name": "E Washington St", "types": ["route"]},
    {"long_name": "Phoenix", "short_name": "Phoenix", "types": ["locality", "political"]},
    {"long_name": "Arizona", "short_name": "AZ", "types": ["administrative_area_level_1", "political"]},
    {"long_name": "85004", "short_name": "85004", "types": ["postal_code"]},
    {"long_name": "United States", "short_name": "US", "types": ["country", "political"]},
]


def test_a_business_place_passes_the_precheck_and_saves_the_street(monkeypatch):
    reset_rate_limits()
    db = _DB()
    calls = []

    async def send_email(to, subject, html, kind="transactional", meta=None, reply_to=None):
        return {"delivered": True, "kind": kind}

    def fetch(address):
        calls.append(address)
        if address == BUSINESS_ADDRESS:
            return {
                "status": "OK",
                "results": [{
                    "formatted_address": "Phoenix, AZ, USA",
                    "partial_match": True,
                    "geometry": {
                        "location": {"lat": 33.4484, "lng": -112.0740},
                        "location_type": "APPROXIMATE",
                    },
                }],
            }
        return {
            "status": "OK",
            "results": [{
                "formatted_address": BUSINESS_ADDRESS,
                "address_components": DOWNTOWN_COMPONENTS,
                "partial_match": False,
                "geometry": {
                    "location": {"lat": 33.448093, "lng": -112.072849},
                    "location_type": "ROOFTOP",
                },
            }],
        }

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "send_email", send_email)
    monkeypatch.setattr(server, "get_stripe", lambda: None)
    monkeypatch.setattr(server, "google_maps_enabled", lambda: True)
    monkeypatch.setattr(server, "_google_geocode_request", fetch)
    body = _body(
        address=BUSINESS_ADDRESS,
        place_id="ChIJdowntown",
        email="downtown@jarvis.example",
        shop_name="Downtown Glass",
    )

    async def run():
        async with _client() as client:
            checked = await client.post("/api/public/shops/check", json=body)
            created = await client.post("/api/public/shops", json=body)
            return checked, created

    checked, created = asyncio.run(run())
    assert checked.status_code == 200, checked.text
    assert created.status_code == 200, created.text
    assert calls[0] == BUSINESS_ADDRESS
    assert STREET_ADDRESS in calls
    shop = db.shops.docs[0]
    assert shop["address"] == STREET_ADDRESS
    assert shop["formatted_address"] == STREET_ADDRESS
    assert shop["lat"] == 33.448093
    assert shop["lng"] == -112.072849
    assert shop["place_id"] == "ChIJdowntown"


def test_a_plain_street_is_geocoded_once(monkeypatch):
    calls = []

    def fetch(address):
        calls.append(address)
        return {
            "status": "OK",
            "results": [{
                "formatted_address": "1 W Washington St, Phoenix, AZ 85004, USA",
                "partial_match": False,
                "geometry": {
                    "location": {"lat": 33.448135, "lng": -112.074435},
                    "location_type": "ROOFTOP",
                },
            }],
        }

    monkeypatch.setattr(server, "db", type("DB", (), {})())
    monkeypatch.setattr(server, "google_maps_enabled", lambda: True)
    monkeypatch.setattr(server, "_google_geocode_request", fetch)

    geo = asyncio.run(server.geocode_address("1 W Washington St, Phoenix, AZ 85004, USA"))
    assert geo["formatted_address"] == "1 W Washington St, Phoenix, AZ 85004, USA"
    assert calls == ["1 W Washington St, Phoenix, AZ 85004, USA"]


def test_agreement_tells_the_shop_the_password_rule():
    async def run():
        async with _client() as client:
            return await client.get("/api/public/agreement")

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["password_min_length"] == 8
    assert body["password_rule"] == "At least 8 characters."


def test_agreement_ip_uses_the_proxy_appended_forwarded_for(monkeypatch):
    db, _emails = _install(monkeypatch)

    async def run():
        async with _client() as client:
            return await client.post(
                "/api/public/shops",
                json=_body(email="ip@jarvis.example", shop_name="IP Glass"),
                headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.9"},
            )

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    assert db.shop_users.docs[0]["agreement_ip"] == "203.0.113.9"


def test_blank_frontend_url_uses_the_public_site():
    assert resolve_frontend_url("", "") == "https://www.thecalibrationcrew.us"
    assert resolve_frontend_url("", "https://www.thecalibrationcrew.us") == "https://www.thecalibrationcrew.us"
    assert resolve_frontend_url("https://app.example/", "https://www.thecalibrationcrew.us") == "https://app.example"
