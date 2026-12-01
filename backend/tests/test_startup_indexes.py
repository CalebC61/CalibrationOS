"""Startup indexes are created once, and a duplicate row does not stop boot.

No live Mongo. create_index is a fake that records the spec:
    cd backend && pytest tests/test_startup_indexes.py -v
"""
import asyncio
import inspect
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402


class _Duplicate(Exception):
    code = 11000

    def __str__(self):
        return "E11000 duplicate key error token=invite-secret-value email=secret@example.com"


class _IndexCollection:
    def __init__(self, calls, fail):
        self.calls = calls
        self.fail = fail

    async def create_index(self, keys, **kwargs):
        self.calls.append((list(keys), dict(kwargs)))
        error = self.fail.get(kwargs.get("name"))
        if error:
            raise error


class _Bare:
    """A collection object that cannot build indexes."""


class _DB:
    def __init__(self, fail=None, bare=()):
        self.fail = fail or {}
        self.bare = set(bare)
        self.calls = []
        self._cols = {}

    def __getattr__(self, name):
        if name.startswith("_") or name in ("fail", "bare", "calls"):
            raise AttributeError(name)
        if name in self.bare:
            return _Bare()
        if name not in self._cols:
            self._cols[name] = _IndexCollection(self.calls, self.fail)
        return self._cols[name]


def test_startup_index_list_covers_the_duplicate_prone_keys():
    names = {options["name"] for _collection, _keys, options in server.STARTUP_INDEXES}
    for required in (
        "jobs_id_unique",
        "shop_users_email_unique",
        "invites_token_unique",
        "job_invoices_job_id_unique",
        "xero_invoices_job_id_unique",
        "password_resets_token_unique",
        "owner_action_tokens_id_unique",
        "documents_job_uploaded",
        "days_off_key_unique",
    ):
        assert required in names
    for collection, keys, options in server.STARTUP_INDEXES:
        assert options.get("sparse") is not True
        if options.get("unique"):
            field = keys[0][0]
            assert keys == [(field, 1)]
            assert options["partialFilterExpression"] == {field: {"$type": "string"}}
            assert options["name"] == f"{collection}_{field}_unique"
        else:
            assert "partialFilterExpression" not in options


def test_ensure_indexes_is_idempotent_and_a_duplicate_does_not_stop_the_rest(caplog):
    caplog.set_level(logging.ERROR)
    db = _DB(fail={"invites_token_unique": _Duplicate("ignored")})

    async def run():
        first = await server.ensure_indexes(db)
        second = await server.ensure_indexes(db)
        return first, second

    first, second = asyncio.run(run())
    assert first == ["invites_token_unique"]
    assert second == ["invites_token_unique"]
    assert len(db.calls) == len(server.STARTUP_INDEXES) * 2
    logged = caplog.text
    assert "invites_token_unique" in logged
    assert "_Duplicate" in logged
    assert "11000" in logged
    assert "invite-secret-value" not in logged
    assert "secret@example.com" not in logged
    created = {kwargs["name"] for _keys, kwargs in db.calls}
    assert "jobs_id_unique" in created
    assert "job_invoices_job_id_unique" in created
    assert "documents_job_uploaded" in created


def test_a_collection_without_create_index_is_logged_and_skipped(caplog):
    caplog.set_level(logging.ERROR)
    db = _DB(bare={"shop_users"})

    failed = asyncio.run(server.ensure_indexes(db))
    assert failed == ["shop_users_id_unique", "shop_users_email_unique", "shop_users_shop_id"]
    assert "shop_users_email_unique" in caplog.text
    assert "has no create_index" in caplog.text
    created = {kwargs["name"] for _keys, kwargs in db.calls}
    assert "jobs_id_unique" in created
    assert "shop_users_email_unique" not in created


def test_startup_calls_ensure_indexes():
    source = inspect.getsource(server.startup)
    assert "ensure_indexes" in source
