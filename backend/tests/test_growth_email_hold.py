"""Growth email follows SHOP_EMAILS_ENABLED.

While the switch is off, a touch or intro is written to the outbox and is not
marked sent. SMS is unchanged. Resend is not called.

    cd backend && pytest tests/test_growth_email_hold.py -v
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402

import server  # noqa: E402
from growth.routes import build_growth_router  # noqa: E402


class _Col:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if all(doc.get(key) == value for key, value in (query or {}).items()):
                return {key: value for key, value in doc.items() if key != "_id"}
        return None

    async def update_one(self, query, update):
        for doc in self.docs:
            if all(doc.get(key) == value for key, value in (query or {}).items()):
                doc.update(update.get("$set") or {})
                return


class _DB:
    def __init__(self):
        self.touches = _Col()
        self.partner_contacts = _Col()
        self.intros = _Col()
        self.ai_action_log = _Col()
        self.email_outbox = _Col()
        self.email_log = _Col()
        self.admin_notifications = _Col()


def _owner():
    return {"id": "owner", "role": "owner"}


def _client(db, sms):
    app = FastAPI()
    app.include_router(build_growth_router(
        db, _owner, sms, server.send_email, deliver_shop_email=server.deliver_shop_email,
    ), prefix="/api")
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def test_growth_email_is_held_when_shop_mail_is_off_and_sent_when_on(monkeypatch):
    db = _DB()
    sms_calls = []
    resend_calls = []

    async def sms(*args, **kwargs):
        sms_calls.append((args, kwargs))

    def resend(payload):
        resend_calls.append(payload)
        return {"id": "re_test"}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server.resend_sdk.Emails, "send", resend)
    monkeypatch.setattr(server, "RESEND_API_KEY", "re_test_key")
    db.partner_contacts.docs.append({
        "id": "contact-1", "first_name": "Ada", "last_name": "Glass",
        "email": "ada@shop.example", "phone": "+14805550100", "favors_given": 0,
    })
    db.touches.docs.extend([
        {
            "id": "touch-email", "partner_contact_id": "contact-1", "channel": "email",
            "status": "approved", "subject": "Hello Ada", "body": "Line one", "favor_delta": 1,
        },
        {
            "id": "touch-sms", "partner_contact_id": "contact-1", "channel": "sms",
            "status": "approved", "body": "Text", "favor_delta": 1,
        },
    ])

    async def held():
        monkeypatch.setenv("SHOP_EMAILS_ENABLED", "false")
        async with _client(db, sms) as client:
            email = await client.post("/api/growth/touches/touch-email/send")
            text = await client.post("/api/growth/touches/touch-sms/send")
            return email, text

    email, text = asyncio.run(held())
    assert email.status_code == 200, email.text
    assert email.json()["status"] == "approved"
    assert email.json()["error"]
    assert "sent_at" not in email.json() or email.json().get("sent_at") in (None, "")
    assert len(db.email_outbox.docs) == 1
    assert db.email_outbox.docs[0]["to"] == "ada@shop.example"
    assert db.email_outbox.docs[0]["kind"] == "growth_touch"
    assert db.email_outbox.docs[0]["audience"] == "shop"
    assert resend_calls == []
    assert text.status_code == 200, text.text
    assert text.json()["status"] == "sent"
    assert sms_calls
    assert db.partner_contacts.docs[0]["favors_given"] == 1

    async def live():
        monkeypatch.setenv("SHOP_EMAILS_ENABLED", "true")
        db.touches.docs[0]["status"] = "approved"
        db.touches.docs[0].pop("error", None)
        async with _client(db, sms) as client:
            return await client.post("/api/growth/touches/touch-email/send")

    sent = asyncio.run(live())
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"
    assert len(resend_calls) == 1
    assert resend_calls[0]["to"] == ["ada@shop.example"]
    assert len(db.email_outbox.docs) == 1


def test_growth_intro_is_held_for_both_people_when_shop_mail_is_off(monkeypatch):
    db = _DB()
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setenv("SHOP_EMAILS_ENABLED", "false")
    monkeypatch.setattr(server, "RESEND_API_KEY", "re_test_key")

    def resend(_payload):
        raise AssertionError("Resend must not be called while shop mail is off")

    monkeypatch.setattr(server.resend_sdk.Emails, "send", resend)
    db.partner_contacts.docs.extend([
        {"id": "a", "first_name": "Ada", "company_name": "A Co", "email": "a@shop.example", "favors_given": 0},
        {"id": "b", "first_name": "Bo", "company_name": "B Co", "email": "b@shop.example", "favors_given": 0},
    ])
    db.intros.docs.append({
        "id": "intro-1", "a_contact_id": "a", "b_contact_id": "b",
        "status": "approved", "intro_body": "Ada, meet Bo.",
    })

    async def run():
        async with _client(db, lambda *args, **kwargs: None) as client:
            return await client.post("/api/growth/intros/intro-1/send")

    result = asyncio.run(run())
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "approved"
    assert body["error"]
    assert [row["to"] for row in db.email_outbox.docs] == ["a@shop.example", "b@shop.example"]
    assert all(row["kind"] == "growth_intro" for row in db.email_outbox.docs)
    assert db.partner_contacts.docs[0]["favors_given"] == 0
    assert db.partner_contacts.docs[1]["favors_given"] == 0
