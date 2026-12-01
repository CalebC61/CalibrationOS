"""Charge Now uses the same off-session charge as Charge card now.

A charge-mode job is charged before any Stripe invoice is opened. Only a
card decline advances the attempt key and sends the decline email. A network
or other Stripe error keeps that key and is marked for the owner to reconcile.

These tests mock Stripe. They do not turn billing or shop mail on.

    cd backend && pytest tests/test_charge_now.py tests/test_payments.py -v
"""
import asyncio
import os
import re
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402
from billing import charge_idempotency_key  # noqa: E402


def _match(doc, query):
    for key, expected in (query or {}).items():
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

    async def update_one(self, query, update, upsert=False):
        for doc in self.docs:
            if _match(doc, query):
                for key, value in update.get("$set", {}).items():
                    doc[key] = value
                for key in update.get("$unset", {}):
                    doc.pop(key, None)
                for key, value in update.get("$setOnInsert", {}).items():
                    doc.setdefault(key, value)
                return None
        if upsert:
            doc = {k: v for k, v in (query or {}).items() if not isinstance(v, dict)}
            doc.update(update.get("$setOnInsert") or {})
            doc.update(update.get("$set") or {})
            self.docs.append(doc)
        return None


class _DB:
    def __init__(self):
        self.technicians = _Store()
        self.shops = _Store()
        self.shop_users = _Store()
        self.jobs = _Store()
        self.job_invoices = _Store()


class _StripeObj:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return dict(self._data)


class _Intents:
    def __init__(self, script, calls):
        self.script = script
        self.calls = calls

    def create(self, payload, options=None):
        self.calls.append((payload, options))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return _StripeObj(step)


def _client_for(script, calls):
    intents = _Intents(script, calls)
    return type("Client", (), {"v1": type("V1", (), {"payment_intents": intents})()})()


@pytest.fixture
def world(monkeypatch):
    db = _DB()
    db.technicians.docs.append({"id": "tech-1", "role": "owner", "name": "Caleb", "is_active": True})
    db.shops.docs.append({
        "id": "shop-1",
        "name": "Star Windshield",
        "contact_email": "shop@example.com",
        "stripe_customer_id": "cus_ready",
        "stripe_payment_method_id": "pm_ready",
        "card_brand": "visa",
        "card_last4": "4242",
        "card_status": "active",
    })
    db.shop_users.docs.append({
        "id": "su-1", "shop_id": "shop-1", "is_active": True, "email": "shop@example.com",
        "created_at": "2026-01-01T00:00:00+00:00",
    })
    notes = []
    emails = []
    order = []

    async def notify(job, shop, message):
        notes.append({"job_id": job.get("id"), "message": message, "status": job.get("payment_status")})

    async def email(*args, **kwargs):
        emails.append(kwargs or {"args": args})

    def open_invoice(*args, **kwargs):
        order.append("open_invoice")
        return {
            "invoice_id": "in_open",
            "stripe_invoice_id": "in_open",
            "provider": "stripe",
            "status": "open",
            "hosted_url": "https://pay.stripe.test/open",
            "total": 125,
        }

    def paid_invoice(*args, **kwargs):
        order.append("paid_invoice")
        return {
            "invoice_id": "in_paid",
            "stripe_invoice_id": "in_paid",
            "provider": "stripe",
            "status": "paid",
            "hosted_url": "https://pay.stripe.test/paid",
            "total": 125,
        }

    original = server.db
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "_notify_payment_failed", notify)
    monkeypatch.setattr(server, "send_email", email)
    monkeypatch.setattr(server, "_send_booking_message", email)
    monkeypatch.setattr(server, "create_job_invoice", open_invoice)
    monkeypatch.setattr(server, "create_paid_job_invoice", paid_invoice)
    monkeypatch.setattr(server, "mark_invoice_paid_out_of_band", lambda *args, **kwargs: order.append("mark_paid"))
    yield {
        "db": db,
        "notes": notes,
        "emails": emails,
        "order": order,
        "owner": server.make_token("tech-1", "owner"),
    }
    monkeypatch.setattr(server, "db", original)


def _job(**overrides):
    doc = {
        "id": "job-1",
        "shop_id": "shop-1",
        "shop_name": "Star Windshield",
        "status": "complete",
        "price": 100,
        "late_fee": 25,
        "payment_mode": "charge_on_completion",
        "charge_attempts": 0,
        "calibration_label": "Static calibration",
        "actual_completion": "2026-11-19T06:30:00+00:00",
    }
    doc.update(overrides)
    return doc


def _http():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _intent_calls(calls):
    return [call for call in calls if isinstance(call, tuple) and isinstance(call[0], dict)]


def _use_stripe(monkeypatch, script):
    calls = []
    monkeypatch.setattr(server, "get_stripe", lambda: _client_for(script, calls))
    monkeypatch.setattr(server, "stripe_configured", lambda: True)

    def legacy(**kwargs):
        calls.append(("legacy", kwargs))
        return {"id": "pi_legacy", "status": "succeeded"}

    monkeypatch.setattr(server.stripe_sdk.PaymentIntent, "create", legacy)
    return calls


def test_placeholder_stripe_key_is_not_installed_on_import():
    text = Path(server.__file__).read_text()
    assert not re.search(r"stripe_sdk\.api_key\s*=\s*['\"]sk_test_emergent['\"]", text)


def test_charge_now_uses_the_saved_card_path_including_the_late_fee(world, monkeypatch):
    world["db"].jobs.docs.append(_job(invoice_id="in_existing", stripe_invoice_id="in_existing"))
    world["db"].job_invoices.docs.append({
        "invoice_id": "in_existing",
        "stripe_invoice_id": "in_existing",
        "job_id": "job-1",
        "status": "open",
        "total": 125,
    })
    calls = _use_stripe(monkeypatch, [{"id": "pi_1", "status": "succeeded"}])

    async def run():
        async with _http() as client:
            charged = await client.post("/api/charge-queue/job-1/charge", headers=_auth(world["owner"]))
        assert charged.status_code == 200, charged.text
        body = charged.json()
        assert body["status"] == "charged"
        job = body["job"]
        assert job["payment_status"] == "paid"
        assert job["invoice_status"] == "paid"
        assert job["charged_amount"] == 125
        assert job["stripe_payment_intent_id"] == "pi_1"
        row = await world["db"].job_invoices.find_one({"job_id": "job-1"})
        assert row["status"] == "paid"
        assert row["paid_at"]

    asyncio.run(run())
    assert not any(call[0] == "legacy" for call in calls)
    payload, options = _intent_calls(calls)[0]
    assert payload["amount"] == 12500
    assert payload["customer"] == "cus_ready"
    assert payload["payment_method"] == "pm_ready"
    assert options["idempotency_key"] == charge_idempotency_key("job-1", 0)
    assert "open_invoice" not in world["order"]
    assert "mark_paid" in world["order"]


def test_only_a_card_decline_advances_the_attempt_and_emails(world, monkeypatch):
    world["db"].jobs.docs.append(_job(stripe_invoice_id="in_existing", invoice_id="in_existing"))
    decline = server.stripe_sdk.error.CardError(
        "Your card was declined.", "payment_method", "card_declined",
        json_body={"error": {"code": "card_declined", "decline_code": "insufficient_funds", "type": "card_error"}},
    )
    _use_stripe(monkeypatch, [decline])

    async def run():
        async with _http() as client:
            response = await client.post("/api/jobs/job-1/charge-card", headers=_auth(world["owner"]))
        assert response.status_code == 402, response.text
        job = await world["db"].jobs.find_one({"id": "job-1"})
        assert job["charge_attempts"] == 1
        assert job["payment_status"] == "payment_failed"
        assert job["payment_mode"] == "invoice_hold"
        assert job["invoiced_after_decline"] is True
        assert "declin" in (job.get("charge_error") or "").lower()

    asyncio.run(run())
    assert world["notes"]
    assert "declin" in world["notes"][0]["message"].lower()


def test_a_network_error_stays_on_the_same_attempt_without_a_decline_email(world, monkeypatch):
    world["db"].jobs.docs.append(_job())
    calls = _use_stripe(monkeypatch, [
        server.stripe_sdk.error.APIConnectionError("timed out"),
        {"id": "pi_replay", "status": "succeeded"},
    ])

    async def run():
        async with _http() as client:
            first = await client.post("/api/charge-queue/job-1/charge", headers=_auth(world["owner"]))
            job = await world["db"].jobs.find_one({"id": "job-1"})
            second = await client.post("/api/jobs/job-1/charge-card", headers=_auth(world["owner"]))
        assert first.status_code == 409, first.text
        assert job["charge_attempts"] in (0, None)
        assert job["payment_status"] == "charge_unknown"
        assert job["charge_reconcile_required"] is True
        assert job.get("charged_at") in (None, "")
        assert "not marked as a decline" in (job.get("charge_error") or "").lower()
        assert second.status_code == 200, second.text
        paid = second.json()["job"]
        assert paid["payment_status"] == "paid"
        assert paid["charged_amount"] == 125

    asyncio.run(run())
    assert world["notes"] == []
    assert "open_invoice" not in world["order"]
    keys = [options["idempotency_key"] for payload, options in _intent_calls(calls)]
    assert keys == [charge_idempotency_key("job-1", 0), charge_idempotency_key("job-1", 0)]


def test_authentication_required_is_not_treated_as_a_decline(world, monkeypatch):
    world["db"].jobs.docs.append(_job())
    _use_stripe(monkeypatch, [{
        "id": "pi_auth",
        "status": "requires_action",
    }])

    async def run():
        async with _http() as client:
            response = await client.post("/api/jobs/job-1/charge-card", headers=_auth(world["owner"]))
        assert response.status_code == 409, response.text
        job = await world["db"].jobs.find_one({"id": "job-1"})
        assert job["charge_attempts"] in (0, None)
        assert job["payment_status"] == "charge_unknown"
        assert job["payment_mode"] == "charge_on_completion"
        assert job["stripe_payment_intent_id"] == "pi_auth"
        assert not job.get("invoiced_after_decline")

    asyncio.run(run())
    assert world["notes"] == []
    assert "open_invoice" not in world["order"]


def test_charge_mode_charges_before_it_records_a_paid_invoice(world, monkeypatch):
    world["db"].jobs.docs.append(_job(late_fee=0, price=185))
    calls = _use_stripe(monkeypatch, [{"id": "pi_1", "status": "succeeded"}])
    monkeypatch.setattr(server, "billing_enabled", lambda: True)

    async def run():
        settled = await server._settle_completed_job("job-1")
        assert settled["payment_status"] == "paid"
        assert settled["invoice_status"] == "paid"
        assert settled["stripe_invoice_id"] == "in_paid"
        assert settled.get("invoice_url") == "https://pay.stripe.test/paid"
        row = await world["db"].job_invoices.find_one({"job_id": "job-1"})
        assert row["status"] == "paid"
        assert row["stripe_invoice_id"] == "in_paid"

    asyncio.run(run())
    assert "paid_invoice" in world["order"]
    assert "open_invoice" not in world["order"]
    assert _intent_calls(calls)[0][0]["amount"] == 18500
    hosted = " ".join(str(item) for item in world["emails"])
    assert "https://pay.stripe.test/open" not in hosted


def test_a_declined_charge_opens_an_invoice_only_after_the_decline(world, monkeypatch):
    world["db"].jobs.docs.append(_job())
    decline = server.stripe_sdk.error.CardError("Your card was declined.", None, "card_declined")
    calls = _use_stripe(monkeypatch, [decline])
    monkeypatch.setattr(server, "billing_enabled", lambda: True)

    async def run():
        settled = await server._settle_completed_job("job-1")
        assert settled["payment_status"] == "payment_failed"
        assert settled["invoiced_after_decline"] is True
        assert settled.get("stripe_invoice_id") == "in_open"

    asyncio.run(run())
    assert world["order"][0] == "open_invoice"
    assert "paid_invoice" not in world["order"]
    assert _intent_calls(calls)[0][0]["amount"] == 12500
    assert world["notes"]


def test_a_network_error_on_complete_does_not_open_a_payable_invoice(world, monkeypatch):
    world["db"].jobs.docs.append(_job())
    _use_stripe(monkeypatch, [server.stripe_sdk.error.APIConnectionError("timed out")])
    monkeypatch.setattr(server, "billing_enabled", lambda: True)

    async def run():
        settled = await server._settle_completed_job("job-1")
        assert settled["payment_status"] == "charge_unknown"
        assert settled["charge_attempts"] in (0, None)
        assert not settled.get("stripe_invoice_id")
        assert not settled.get("invoice_id")

    asyncio.run(run())
    assert world["order"] == []
    assert world["notes"] == []


def test_billing_off_does_not_open_a_payable_stripe_invoice(world, monkeypatch):
    world["db"].jobs.docs.append(_job(late_fee=0, price=185, invoice_status="pending"))
    monkeypatch.setattr(server, "billing_enabled", lambda: False)
    monkeypatch.setattr(server, "get_stripe", lambda: object())

    async def run():
        settled = await server._settle_completed_job("job-1")
        assert settled["payment_status"] == "not_charged"
        assert settled["invoice_status"] == "open"
        assert not str(settled.get("stripe_invoice_id") or "").startswith("in_")
        row = await world["db"].job_invoices.find_one({"job_id": "job-1"})
        assert row["status"] == "open"
        assert row["provider"] == "local"

    asyncio.run(run())
    assert "open_invoice" not in world["order"]
    assert "paid_invoice" not in world["order"]


def test_deploy_config_does_not_turn_live_stripe_on():
    root = Path(__file__).resolve().parents[2]
    blob = "\n".join(
        (root / name).read_text()
        for name in ("render.yaml", "frontend/vercel.json", "frontend/.env.example", "backend/.env.example")
    )
    assert "REACT_APP_ALLOW_LIVE_STRIPE=true" not in blob
    assert 'BILLING_ENABLED\n        value: "true"' not in blob
    assert "BILLING_ENABLED=true" not in blob
