"""Locks for the rules that used to live only in CLAUDE.md.

Shop mail, billing defaults, live Stripe keys, invite and Growth send,
and OWNER_PASSWORD are checked here. secret_scan.py is the committed-secret
check. A failure means the code moved, not that the note should be edited.

    cd backend && pytest tests/test_agent_locks.py -v
"""
import ast
import asyncio
import hashlib
import inspect
import os
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

import server  # noqa: E402
from booking_mail import mail_route, shop_emails_enabled  # noqa: E402
from safety import (  # noqa: E402
    automatic_charge_allowed,
    late_fee_sweep_allowed,
    stripe_key_for_use,
)
from secret_scan import scan_repo, scan_text  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"

# Direct send_email callers that are owner or admin mail, not shop mail.
# A new caller fails this file until it is classified.
OWNER_EMAIL_CALLERS = {
    "_notify_payment_failed",
    "_file_job_invoice",
    "_attach_paid_invoice",
    "_send_signup_finished",
    "public_create_shop",
    "public_contact",
    "create_shop_request",
    "run_late_fee_sweep",
}
OWNER_EMAIL_KINDS = {
    "payment_failed_owner",
    "invoice_notification",
    "signup_finished",
    "shop_request",
    "contact",
    "late_fee",
    "error_alert",
}
MONEY_CALLS = {
    "stripe_charge_job",
    "create_job_invoice",
    "create_paid_job_invoice",
    "create_late_fee_invoice",
}
OWNER_ONLY = (
    ("/api/invites", "POST"),
    ("/api/invites/{invite_id}/resend", "POST"),
    ("/api/shop-requests/{request_id}/approve", "POST"),
    ("/api/growth/touches/{touch_id}/send", "POST"),
    ("/api/growth/intros/{intro_id}/send", "POST"),
    ("/api/charge-queue/{job_id}/charge", "POST"),
    ("/api/jobs/{job_id}/charge-card", "POST"),
)
ANONYMOUS_PROBES = (
    "/api/invites",
    "/api/invites/invite-1/resend",
    "/api/shop-requests/request-1/approve",
    "/api/growth/touches/touch-1/send",
    "/api/growth/intros/intro-1/send",
    "/api/charge-queue/job-1/charge",
    "/api/jobs/job-1/charge-card",
)
# sha256 of test_result.md from the start marker through the end marker.
PROTOCOL_SHA256 = "4bdcb730fff6540d7bdb2bf71e37db0a6f2ab161a5d7a1972953a457359d6802"


def _py_files():
    for path in BACKEND.rglob("*.py"):
        rel = path.relative_to(BACKEND).as_posix()
        if rel.startswith("tests/") or rel.startswith(".venv/"):
            continue
        yield path


def _parse(path: Path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _call_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _functions(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _enclosing(node, parents):
    names = []
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(current.name)
    return names


def _parents(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _calls(fn: ast.AST, name: str) -> list[ast.Call]:
    return [node for node in ast.walk(fn) if _call_name(node) == name]


def _loads(fn: ast.AST, names: set[str]) -> list[ast.Name]:
    return [
        node for node in ast.walk(fn)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names
    ]


def _function(tree, name: str):
    for node in _functions(tree):
        if node.name == name:
            return node
    raise AssertionError(f"missing function {name}")


def _kind(call: ast.Call):
    for keyword in call.keywords:
        if keyword.arg == "kind":
            return keyword.value
    return None


def _is_emails_send(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "send":
        return False
    emails = func.value
    return isinstance(emails, ast.Attribute) and emails.attr == "Emails"


def _is_environ_owner_write(node: ast.AST) -> bool:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if _subscript_owner(target):
                return True
    if isinstance(node, ast.AnnAssign) and _subscript_owner(node.target):
        return True
    if isinstance(node, ast.Call) and _call_name(node) in {"setdefault", "putenv", "update"}:
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            if isinstance(arg, ast.Constant) and arg.value == "OWNER_PASSWORD":
                return True
    return False


def _subscript_owner(node: ast.AST) -> bool:
    if not isinstance(node, ast.Subscript):
        return False
    value = node.slice
    if isinstance(value, ast.Constant) and value.value == "OWNER_PASSWORD":
        return True
    return False


def _is_env_read(node: ast.AST, name: str) -> bool:
    if not isinstance(node, ast.Call) or _call_name(node) != "_env":
        return False
    if not node.args:
        return False
    arg = node.args[0]
    return isinstance(arg, ast.Constant) and arg.value == name


class _Outbox:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))


class _DB:
    def __init__(self):
        self.email_outbox = _Outbox()
        self.email_log = _Outbox()
        self.admin_notifications = _Outbox()


def test_unset_shop_emails_are_off_and_hold(monkeypatch):
    monkeypatch.delenv("SHOP_EMAILS_ENABLED", raising=False)
    monkeypatch.delenv("TEST_EMAIL_ALLOWLIST", raising=False)
    assert shop_emails_enabled() is False
    for kind in ("booking_confirmation", "welcome", "job_invoice", "invite", "password_reset", "receipt"):
        assert mail_route("shop", kind, "shop@glass.test") == "hold"
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "qa@example.com")
    assert mail_route("shop", "invite", "qa@example.com") == "send"
    assert mail_route("shop", "password_reset", "qa@example.com") == "send"
    assert mail_route("shop", "welcome", "qa@example.com") == "hold"
    monkeypatch.setenv("SHOP_EMAILS_ENABLED", "true")
    assert shop_emails_enabled() is True
    assert mail_route("shop", "welcome", "shop@glass.test") == "send"


def test_deliver_shop_email_does_not_call_resend_when_unset(monkeypatch):
    monkeypatch.delenv("SHOP_EMAILS_ENABLED", raising=False)
    monkeypatch.delenv("TEST_EMAIL_ALLOWLIST", raising=False)
    monkeypatch.setattr(server, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(server, "db", _DB())
    sent = []
    monkeypatch.setattr(server.resend_sdk.Emails, "send", lambda payload: sent.append(payload) or {"id": "re_test"})

    async def run():
        return await server.deliver_shop_email(
            "shop@glass.test", "Hello", "<p>Held</p>", kind="booking_confirmation",
        )

    held = asyncio.run(run())
    assert sent == []
    assert held["audience"] == "shop"
    assert held["delivered"] is False
    assert server.db.email_outbox.docs[0]["to"] == "shop@glass.test"


def test_shop_email_sends_go_through_the_gate():
    """Resend is only called from send_email, and shop mail only from the gate."""
    problems = []
    for path in _py_files():
        tree = _parse(path)
        parents = _parents(tree)
        rel = path.relative_to(ROOT).as_posix()
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            chain = _enclosing(call, parents)
            if _is_emails_send(call):
                if chain[:1] != ["send_email"] or rel != "backend/server.py":
                    problems.append(f"{rel}:{call.lineno} Emails.send outside send_email")
            if _call_name(call) != "send_email":
                continue
            if chain[:1] == ["_send_booking_message"]:
                continue
            if chain[:2] == ["_run", "schedule_error_alert"]:
                kind = _kind(call)
                if isinstance(kind, ast.Constant) and kind.value not in OWNER_EMAIL_KINDS:
                    problems.append(f"{rel}:{call.lineno} error alert kind {kind.value!r}")
                continue
            caller = chain[0] if chain else ""
            if caller not in OWNER_EMAIL_CALLERS:
                problems.append(f"{rel}:{call.lineno} send_email in {caller or '?'}")
                continue
            kind = _kind(call)
            if not isinstance(kind, ast.Constant) or kind.value not in OWNER_EMAIL_KINDS:
                shown = getattr(kind, "value", None)
                problems.append(f"{rel}:{call.lineno} {caller} kind {shown!r} is not owner mail")
    gate = _function(_parse(BACKEND / "server.py"), "_send_booking_message")
    route_at = [call.lineno for call in _calls(gate, "mail_route")]
    send_at = [call.lineno for call in _calls(gate, "send_email")]
    if not route_at or not send_at or min(route_at) > min(send_at):
        problems.append("_send_booking_message calls send_email before mail_route")
    for node in ast.walk(gate):
        if not isinstance(node, ast.If):
            continue
        if not any(_call_name(child) == "mail_route" for child in ast.walk(node.test)):
            continue
        for stmt in node.body:
            if any(_call_name(child) == "send_email" for child in ast.walk(stmt)):
                problems.append("hold branch of _send_booking_message calls send_email")
    growth = _parse(BACKEND / "growth" / "routes.py")
    deliver = _function(growth, "_deliver_email")
    if _calls(deliver, "send_email"):
        problems.append("growth _deliver_email calls send_email and skips the shop-mail gate")
    if not _calls(deliver, "deliver_shop_email"):
        problems.append("growth _deliver_email does not call deliver_shop_email")
    render = (ROOT / "render.yaml").read_text(encoding="utf-8")
    shop_flag = render.split("SHOP_EMAILS_ENABLED", 1)[1].split("key:", 1)[0]
    if 'value: "false"' not in shop_flag:
        problems.append("render.yaml does not leave SHOP_EMAILS_ENABLED false")
    assert problems == []


def test_billing_defaults_off_and_live_keys_are_ignored(monkeypatch):
    monkeypatch.delenv("BILLING_ENABLED", raising=False)
    assert server.billing_enabled() is False
    assert automatic_charge_allowed(False) is False
    assert late_fee_sweep_allowed(False) is False
    assert stripe_key_for_use("sk_live_example", billing_enabled=False) == ""
    assert stripe_key_for_use("rk_live_example", billing_enabled=False) == ""
    assert stripe_key_for_use("sk_test_example", billing_enabled=False) == "sk_test_example"
    tree = _parse(BACKEND / "server.py")
    settle = _function(tree, "_settle_completed_job")
    sweep = _function(tree, "run_late_fee_sweep")
    charge = _function(tree, "_charge_saved_card")
    assert _calls(settle, "billing_enabled")
    assert min(call.lineno for call in _calls(settle, "billing_enabled")) < min(
        call.lineno for call in _calls(settle, "_charge_saved_card")
    )
    assert _calls(sweep, "billing_enabled")
    assert min(call.lineno for call in _calls(sweep, "billing_enabled")) < min(
        call.lineno for call in _calls(sweep, "get_stripe")
    )
    assert _calls(charge, "get_stripe")
    charge_names = _loads(charge, {"stripe_charge_job"})
    assert charge_names
    assert min(call.lineno for call in _calls(charge, "get_stripe")) < min(
        node.lineno for node in charge_names
    )
    functions = list(_functions(tree))
    money_gaps = []
    for fn in functions:
        if not _loads(fn, MONEY_CALLS):
            continue
        if _calls(fn, "get_stripe"):
            continue
        callers = [other for other in functions if other is not fn and _calls(other, fn.name)]
        if callers and all(_calls(other, "get_stripe") for other in callers):
            continue
        money_gaps.append(fn.name)
    stripe_clients = []
    subscription_uses = []
    for path in _py_files():
        parsed = _parse(path)
        rel = path.relative_to(ROOT).as_posix()
        parents = _parents(parsed)
        for node in ast.walk(parsed):
            if isinstance(node, ast.Call) and _call_name(node) == "StripeClient":
                chain = _enclosing(node, parents)
                if chain[:1] != ["get_stripe"]:
                    stripe_clients.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr == "subscriptions":
                subscription_uses.append(f"{rel}:{node.lineno}")
    assert stripe_clients == []
    assert subscription_uses == []
    assert money_gaps == []
    render = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert 'key: BILLING_ENABLED' in render
    assert 'value: "false"' in render.split("BILLING_ENABLED", 1)[1].split("key:", 1)[0]


def test_no_live_stripe_prefix_is_committed():
    live = [item for item in scan_repo() if item.rule == "stripe_live"]
    assert live == [], "\n".join(item.public() for item in live)
    card = (ROOT / "frontend" / "src" / "components" / "CardSetup.jsx").read_text(encoding="utf-8")
    assert 'startsWith("pk_live_")' in card
    assert "REACT_APP_ALLOW_LIVE_STRIPE" in card


def test_secret_scan_is_clean():
    found = scan_repo()
    assert found == [], "\n".join(item.public() for item in found)


def test_secret_scan_flags_a_planted_key_and_does_not_print_it(tmp_path, capsys):
    """A fake key in a temp file is flagged. The report never contains the key."""
    token = "sk_live_" + "FAKE" + "CHECK00000000"
    planted = tmp_path / "planted.txt"
    planted.write_text("note " + token + "\n", encoding="utf-8")
    assert token in planted.read_text(encoding="utf-8")
    found = scan_text("planted.txt", planted.read_text(encoding="utf-8"))
    assert [item.rule for item in found] == ["stripe_live"]
    assert found[0].line == 1
    for item in found:
        print(item.public())
    printed = capsys.readouterr()
    report = printed.out + printed.err
    assert "secret_scan: stripe_live planted.txt:1 (redacted)" in report
    assert token not in report
    for item in found:
        assert token not in item.public()
        assert token not in item.rule
        assert token not in item.path
        assert token not in str(item.line)


def _http_routes():
    """Paths as the app serves them. FastAPI nests included routers."""
    found = []

    def walk(router, prefix):
        for route in getattr(router, "routes", []):
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None)
            if path and methods:
                if path.startswith("/api") or not prefix:
                    full = path
                else:
                    full = prefix.rstrip("/") + path
                found.append((full, route))
                continue
            ctx = getattr(route, "include_context", None)
            if ctx is not None and ctx.included_router is not router:
                walk(ctx.included_router, prefix + (ctx.prefix or ""))

    walk(server.app, "")
    return found


def _route(path: str, method: str):
    for full, route in _http_routes():
        if full == path and method in getattr(route, "methods", set()):
            return route
    raise AssertionError(f"missing route {method} {path}")


def _requires_owner(route) -> bool:
    for dep in route.dependant.dependencies:
        if getattr(dep.call, "__name__", "") == "require_owner":
            return True
    return False


def test_invite_send_and_charge_routes_are_owner_only():
    for path, method in OWNER_ONLY:
        route = _route(path, method)
        assert _requires_owner(route), path
    public = _route("/api/public/invites/{token}/request-new", "POST")
    assert not _requires_owner(public)
    issue = _function(_parse(BACKEND / "server.py"), "_issue_invite")
    assert _calls(issue, "_send_booking_message")
    assert not _calls(issue, "send_email")


@pytest.mark.parametrize("path", ANONYMOUS_PROBES)
def test_anonymous_send_and_charge_posts_are_rejected(path):
    async def run():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, json={})

    response = asyncio.run(run())
    assert response.status_code == 401


def test_owner_password_is_only_read_from_the_environment():
    problems = []
    for path in _py_files():
        tree = _parse(path)
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if _is_environ_owner_write(node):
                problems.append(f"{rel}:{node.lineno} writes OWNER_PASSWORD")
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "SEED_OWNER_PASSWORD":
                        if not _is_env_read(node.value, "OWNER_PASSWORD"):
                            problems.append(f"{rel}:{node.lineno} SEED_OWNER_PASSWORD is not an env read")
    seed = _function(_parse(BACKEND / "server.py"), "seed_data")
    for call in _calls(seed, "hash_password"):
        if not call.args or not isinstance(call.args[0], ast.Name):
            problems.append(f"seed_data hash_password at {call.lineno} is not the env password")
            continue
        if call.args[0].id not in {"owner_pw", "SEED_OWNER_PASSWORD"}:
            problems.append(f"seed_data hashes {call.args[0].id}")
    example = (BACKEND / ".env.example").read_text(encoding="utf-8")
    for line in example.splitlines():
        if line.startswith("OWNER_PASSWORD=") and line.strip() != "OWNER_PASSWORD=":
            problems.append("backend/.env.example sets OWNER_PASSWORD")
    assert problems == []


def test_no_twilio_client_and_no_npm_lockfile():
    problems = []
    for path in _py_files():
        tree = _parse(path)
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] == "twilio" for name in names):
                problems.append(f"{rel}:{node.lineno} imports twilio")
    assert problems == []
    assert not (ROOT / "frontend" / "package-lock.json").exists()


def test_api_routes_stay_under_api_and_the_protocol_block_stays():
    allowed = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
    stray = []
    for path, _route_obj in _http_routes():
        if path.startswith("/api") or path in allowed:
            continue
        stray.append(path)
    assert stray == []
    text = (ROOT / "test_result.md").read_text(encoding="utf-8")
    start = text.index("# START - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION")
    end = text.index("# END - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION")
    block = text[start:end + len("# END - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION")]
    digest = hashlib.sha256(block.encode("utf-8")).hexdigest()
    assert digest == PROTOCOL_SHA256


def test_require_owner_rejects_a_non_owner():
    source = inspect.getsource(server.require_owner)
    assert 'tech["role"] != "owner"' in source
    assert "403" in source
