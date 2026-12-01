"""The Xero draft lock lasts 15 minutes and only the run that took it can release it.

    cd backend && pytest tests/test_xero_lock.py -v
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402


class _Jobs:
    def __init__(self):
        self.doc = {"id": "job-1"}

    def _clause(self, clause):
        if "xero_draft_lock" in clause:
            expected = clause["xero_draft_lock"]
            if isinstance(expected, dict) and expected.get("$exists") is False:
                return "xero_draft_lock" not in self.doc
            return self.doc.get("xero_draft_lock") == expected
        if "xero_draft_lock_at" in clause:
            cond = clause["xero_draft_lock_at"]
            value = self.doc.get("xero_draft_lock_at")
            if isinstance(cond, dict) and "$lt" in cond:
                return value is not None and value < cond["$lt"]
        return False

    def _match(self, query):
        if query.get("id") != self.doc.get("id"):
            return False
        if "xero_draft_lock" in query and not isinstance(query.get("xero_draft_lock"), dict):
            if self.doc.get("xero_draft_lock") != query["xero_draft_lock"]:
                return False
        choices = query.get("$or")
        if choices is not None:
            return any(self._clause(clause) for clause in choices)
        return True

    async def update_one(self, query, update):
        if not self._match(query):
            return SimpleNamespace(modified_count=0)
        if update.get("$set"):
            self.doc.update(update["$set"])
        for key in (update.get("$unset") or {}):
            self.doc.pop(key, None)
        return SimpleNamespace(modified_count=1)


def test_lock_is_fifteen_minutes_and_only_the_owner_releases_it(monkeypatch):
    jobs = _Jobs()
    monkeypatch.setattr(server, "db", SimpleNamespace(jobs=jobs))
    clock = {"now": datetime(2026, 6, 16, 18, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(server, "now_utc", lambda: clock["now"])

    async def run():
        first = await server._acquire_xero_lock("job-1")
        blocked = await server._acquire_xero_lock("job-1")
        await server._release_xero_lock("job-1", "not-the-owner")
        still_held = jobs.doc.get("xero_draft_lock")
        await server._release_xero_lock("job-1", first)
        released = "xero_draft_lock" not in jobs.doc

        owner = await server._acquire_xero_lock("job-1")
        clock["now"] = clock["now"] + timedelta(minutes=server.XERO_DRAFT_LOCK_MINUTES)
        not_yet = await server._acquire_xero_lock("job-1")
        clock["now"] = clock["now"] + timedelta(seconds=1)
        taken = await server._acquire_xero_lock("job-1")
        await server._release_xero_lock("job-1", owner)
        owner_could_not_clear = jobs.doc.get("xero_draft_lock")
        await server._release_xero_lock("job-1", taken)
        cleared = "xero_draft_lock" not in jobs.doc
        return first, blocked, still_held, released, owner, not_yet, taken, owner_could_not_clear, cleared

    first, blocked, still_held, released, owner, not_yet, taken, owner_could_not_clear, cleared = asyncio.run(run())
    assert server.XERO_DRAFT_LOCK_MINUTES == 15
    assert first
    assert blocked is None
    assert still_held == first
    assert released is True
    assert owner
    assert not_yet is None
    assert taken and taken != owner
    assert owner_could_not_clear == taken
    assert cleared is True


def test_invoice_id_is_stored_as_soon_as_create_returns_it(monkeypatch):
    jobs = _Jobs()
    monkeypatch.setattr(server, "db", SimpleNamespace(jobs=jobs))

    async def run():
        await server._save_xero_invoice_id("job-1", {
            "invoice_id": "inv-1",
            "invoice_number": "INV-0001",
            "url": "https://go.xero.com/AccountsReceivable/View.aspx?InvoiceID=inv-1",
            "contact_id_to_save": "do-not-store",
            "status": "draft",
        })

    asyncio.run(run())
    assert jobs.doc["xero_invoice_id"] == "inv-1"
    assert jobs.doc["xero_invoice_number"] == "INV-0001"
    assert jobs.doc["xero_draft_state"]["invoice_id"] == "inv-1"
    assert "contact_id_to_save" not in jobs.doc["xero_draft_state"]
