"""Stripe payload shape for card setup and off-session charges.

stripe-python 16 pins API version 2026-09-30.endive, which rejects
payment_method_types on create. These tests do not call Stripe.

    cd backend && pytest tests/test_payments.py -v
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payments import (  # noqa: E402
    charge_job,
    create_anonymous_setup_intent,
    create_checkout_setup,
    create_setup_intent,
)


class _StripeObject:
    id = "seti_test"
    client_secret = "seti_test_secret"
    url = "https://checkout.stripe.test/session"

    def to_dict(self):
        return {
            "id": self.id,
            "client_secret": self.client_secret,
            "url": self.url,
            "status": "succeeded",
        }


class _Calls:
    def __init__(self, name, calls):
        self.name = name
        self.calls = calls

    def create(self, payload, options=None):
        self.calls.append((self.name, payload, options))
        return _StripeObject()


class _Client:
    def __init__(self):
        self.calls = []
        sessions = _Calls("checkout", self.calls)
        self.v1 = type("V1", (), {
            "setup_intents": _Calls("setup_intent", self.calls),
            "payment_intents": _Calls("payment_intent", self.calls),
            "checkout": type("Checkout", (), {"sessions": sessions})(),
        })()


def _assert_card_only(payload):
    assert payload["allowed_payment_method_types"] == ["card"]
    assert "link" not in payload["allowed_payment_method_types"]
    assert "us_bank_account" not in payload["allowed_payment_method_types"]
    assert "payment_method_types" not in payload
    assert "automatic_payment_methods" not in payload


def test_signup_setup_intent_allows_only_card():
    client = _Client()
    created = create_anonymous_setup_intent(client)
    assert created["client_secret"] == "seti_test_secret"
    name, payload, options = client.calls[0]
    assert name == "setup_intent"
    assert options is None
    assert payload["usage"] == "off_session"
    assert payload["metadata"] == {"purpose": "shop_signup"}
    assert "customer" not in payload
    _assert_card_only(payload)


def test_settings_setup_intent_allows_only_card():
    client = _Client()
    create_setup_intent(client, customer_id="cus_shop", shop_user_id="user-1")
    _, payload, _ = client.calls[0]
    assert payload["customer"] == "cus_shop"
    assert payload["usage"] == "off_session"
    assert payload["metadata"]["shop_user_id"] == "user-1"
    assert payload["metadata"]["purpose"] == "card_on_file"
    assert "shop_id" not in payload["metadata"]
    _assert_card_only(payload)


def test_checkout_setup_allows_only_card_and_hides_link():
    client = _Client()
    url = create_checkout_setup(
        client,
        customer_id="cus_shop",
        shop_user_id="user-1",
        success_url="https://example.test/ok",
        cancel_url="https://example.test/cancel",
    )
    assert url == "https://checkout.stripe.test/session"
    _, payload, _ = client.calls[0]
    assert payload["mode"] == "setup"
    assert payload["customer"] == "cus_shop"
    _assert_card_only(payload)
    assert payload["wallet_options"] == {"link": {"display": "never"}}


def test_job_charge_confirms_the_saved_card_without_payment_method_types():
    client = _Client()
    result = charge_job(
        client,
        job={"id": "job-1", "price": 185, "charge_attempts": 0, "shop_id": "shop-1"},
        customer_id="cus_shop",
        payment_method_id="pm_card",
        receipt_email=None,
    )
    assert result["outcome"] == "succeeded"
    _, payload, options = client.calls[0]
    assert payload["payment_method"] == "pm_card"
    assert payload["customer"] == "cus_shop"
    assert payload["off_session"] is True
    assert payload["confirm"] is True
    assert payload["amount"] == 18500
    assert "payment_method_types" not in payload
    assert "allowed_payment_method_types" not in payload
    assert options["idempotency_key"]


def test_stripe_call_sites_do_not_send_the_removed_parameter():
    backend = Path(__file__).resolve().parents[1]
    for name in ("payments.py", "server.py"):
        text = (backend / name).read_text()
        assert '"payment_method_types"' not in text
        assert "'payment_method_types'" not in text


def test_job_charge_includes_the_late_fee_and_keeps_the_attempt_key():
    client = _Client()
    charge_job(
        client,
        job={"id": "job-9", "price": 100, "late_fee": 25, "charge_attempts": 2, "shop_id": "shop-1"},
        customer_id="cus_shop",
        payment_method_id="pm_card",
        receipt_email=None,
    )
    _, payload, options = client.calls[0]
    assert payload["amount"] == 12500
    assert options["idempotency_key"] == "charge-job-job-9-retry-2"


class _InvoiceObj:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def to_dict(self):
        return dict(self.__dict__)


class _InvoiceClient:
    def __init__(self, pay_error=None, pay_status="paid"):
        self.calls = []
        self.pay_error = pay_error
        self.pay_status = pay_status
        invoices = self

        class _Invoices:
            def create(_self, payload, options=None):
                invoices.calls.append(("invoice.create", payload, options))
                return _InvoiceObj(id="in_new", status="draft")

            def finalize_invoice(_self, invoice_id, params=None, options=None):
                invoices.calls.append(("invoice.finalize", invoice_id, options))
                return _InvoiceObj(
                    id=invoice_id, status="open", hosted_invoice_url="https://pay.stripe.test/open",
                )

            def pay(_self, invoice_id, params=None, options=None):
                invoices.calls.append(("invoice.pay", invoice_id, params, options))
                if invoices.pay_error:
                    raise invoices.pay_error
                return _InvoiceObj(
                    id=invoice_id, status=invoices.pay_status,
                    hosted_invoice_url="https://pay.stripe.test/paid",
                )

            def void_invoice(_self, invoice_id, params=None, options=None):
                invoices.calls.append(("invoice.void", invoice_id, options))
                return _InvoiceObj(id=invoice_id, status="void")

            def send_invoice(_self, *args, **kwargs):
                invoices.calls.append(("invoice.send", args, kwargs))
                return _InvoiceObj(id="in_new", status="open")

        class _Items:
            def create(_self, payload, options=None):
                invoices.calls.append(("item.create", payload, options))
                return _InvoiceObj(id="ii_1")

        self.v1 = type("V1", (), {"invoices": _Invoices(), "invoice_items": _Items()})()


def test_paid_invoice_is_marked_paid_out_of_band_and_not_emailed():
    from payments import create_paid_job_invoice

    client = _InvoiceClient()
    created = create_paid_job_invoice(
        client,
        customer_id="cus_shop",
        job={"id": "job-9", "price": 100, "late_fee": 25, "shop_id": "shop-1"},
        description="Static calibration",
    )
    names = [call[0] for call in client.calls]
    assert names.index("invoice.pay") > names.index("invoice.finalize")
    assert "invoice.send" not in names
    pay = next(call for call in client.calls if call[0] == "invoice.pay")
    assert pay[2]["paid_out_of_band"] is True
    amounts = [call[1]["amount"] for call in client.calls if call[0] == "item.create"]
    assert amounts == [10000, 2500]
    assert created["status"] == "paid"
    assert created["stripe_invoice_id"] == "in_new"
    assert created["hosted_url"] == "https://pay.stripe.test/paid"


def test_unpaid_invoice_is_voided_so_the_shop_cannot_pay_it_too():
    from payments import PayableInvoiceError, create_paid_job_invoice

    client = _InvoiceClient(pay_error=RuntimeError("pay failed"))
    try:
        create_paid_job_invoice(
            client,
            customer_id="cus_shop",
            job={"id": "job-9", "price": 100, "shop_id": "shop-1"},
            description="Static calibration",
        )
        raised = None
    except PayableInvoiceError as exc:
        raised = exc
    assert raised is not None
    assert raised.voided is True
    assert raised.invoice_id == "in_new"
    assert [call[0] for call in client.calls].count("invoice.send") == 0
    assert any(call[0] == "invoice.void" for call in client.calls)
