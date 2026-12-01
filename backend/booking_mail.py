"""Email copy for a booking, and the US phone check.

The mailer is passed in. This module does not import Resend or the server.
Shop mail stays off until SHOP_EMAILS_ENABLED is true. Owner alerts follow
OWNER_EMAILS_ENABLED, which defaults to on.
"""
import html
import os
import re
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("America/Phoenix")


def normalize_us_phone(value) -> str | None:
    """10-digit US number, or None when the field was left blank.

    Raises ValueError when the shop typed something that is not a phone.
    """
    if value is None or str(value).strip() == "":
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValueError("Enter a 10-digit phone number.")
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


def _as_phoenix(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        instant = value
    else:
        try:
            instant = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(BUSINESS_TZ)


def phoenix_clock(when: datetime) -> str:
    """Wall time in America/Phoenix, with the city named in the sentence."""
    local = _as_phoenix(when)
    if local is None:
        return "—"
    return local.strftime("%a, %b %-d, %Y at %-I:%M %p") + " Phoenix"


def phoenix_date(when) -> str:
    """The Phoenix calendar date, without a clock time."""
    local = _as_phoenix(when)
    if local is None:
        return "—"
    return local.strftime("%a, %b %-d, %Y")


def arrival_window(start, end) -> str:
    """Estimated arrival, Phoenix clock. Same meridiem collapses to one AM/PM."""
    start_local = _as_phoenix(start)
    if start_local is None:
        return "—"
    end_local = _as_phoenix(end)
    if end_local is None or end_local <= start_local:
        return start_local.strftime("%-I:%M %p") + " Phoenix"
    if start_local.strftime("%p") == end_local.strftime("%p"):
        return f"{start_local.strftime('%-I:%M')}–{end_local.strftime('%-I:%M %p')} Phoenix"
    return f"{start_local.strftime('%-I:%M %p')}–{end_local.strftime('%-I:%M %p')} Phoenix"


def _money(price) -> str:
    return f"${float(price):.2f}"


def _row(label: str, value: str) -> str:
    return f"<li>{html.escape(label)}: {html.escape(value)}</li>"


def booking_confirmation_email(
    *, to, reply_to, when, window_end, vehicle, address, calibration, price,
    reference: str, portal_url: str,
) -> dict:
    """One shop note that we have the job. Sent when it is booked, not while it is pending."""
    date_text = phoenix_date(when)
    window = arrival_window(when, window_end)
    ref = reference or "—"
    subject = f"We have your job: {date_text}"
    link = html.escape(portal_url or "", quote=True)
    portal = f'<p><a href="{link}">Open this job in your portal</a></p>' if portal_url else ""
    body = (
        "<p>We have this job.</p>"
        "<ul>"
        + _row("Date", date_text)
        + _row("Arrival window", window)
        + _row("Vehicle", vehicle or "—")
        + _row("Address", address or "—")
        + _row("Ref", ref)
        + _row("Calibration", calibration or "—")
        + _row("Price", _money(price))
        + "</ul>"
        + portal
        + "<p>Reply to this email and it comes to Caleb.</p>"
    )
    return {
        "to": to,
        "reply_to": reply_to,
        "subject": subject,
        "html": body,
        "kind": "booking_confirmation",
    }


def owner_alert_email(
    *, to, reply_to, when, shop_name, vehicle, address, calibration, price,
    pending: bool, same_day: bool, approve_url: str, decline_url: str,
    when_label: str | None = None,
) -> dict:
    """Owner alert for a same-day or before-8:00 booking, with one-tap links.

    `when_label` is the booked window. Exact bookings leave it empty and keep
    the clock.
    """
    when_text = when_label or phoenix_clock(when)
    if same_day and pending:
        why = "Same-day request"
    elif same_day:
        why = "Same-day booking"
    else:
        why = "Before 8:00 AM request"
    status = "pending Caleb's OK" if pending else "confirmed"
    subject = f"{why}: {shop_name}"
    body = (
        f"<p>{html.escape(why)} from {html.escape(shop_name)}. "
        f"It is <strong>{status}</strong>.</p>"
        "<ul>"
        + _row("When", when_text)
        + _row("Vehicle", vehicle)
        + _row("Address", address)
        + _row("Calibration", calibration)
        + _row("Price", _money(price))
        + "</ul>"
        f'<p><a href="{html.escape(approve_url)}">Approve</a></p>'
        f'<p><a href="{html.escape(decline_url)}">Decline</a></p>'
        "<p>Each link opens a confirmation page before it changes the job. "
        "The link works once and then expires.</p>"
    )
    return {
        "to": to,
        "reply_to": reply_to,
        "subject": subject,
        "html": body,
        "kind": "owner_booking_alert",
    }


def _blank(value) -> str:
    if value is None:
        return "—"
    text = str(value).strip()
    return text or "—"


def _vehicle_text(job: dict) -> str:
    parts = []
    for key in ("vehicle_year", "vehicle_make", "vehicle_model"):
        piece = str(job.get(key) or "").strip()
        if piece:
            parts.append(piece)
    return " ".join(parts)


def _customer_text(job: dict) -> str:
    return " ".join(
        piece for piece in (
            str(job.get("customer_first_name") or "").strip(),
            str(job.get("customer_last_name") or "").strip(),
        ) if piece
    )


def _promise_text(job: dict) -> str:
    """The window the shop was promised. An exact job stays a clock.

    An arrival that slides inside the same window is not a new time.
    """
    label = str(job.get("arrival_window_label") or "").strip()
    if label:
        return label
    return _when_text(job.get("scheduled_start"))


def _when_text(value) -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    return phoenix_clock(parsed)


def _price_text(value) -> str:
    try:
        return _money(value)
    except (TypeError, ValueError):
        return _blank(value)


def _price_differs(old, new) -> bool:
    try:
        return float(old) != float(new)
    except (TypeError, ValueError):
        return old != new


_STATUS_WORDS = {
    "booked": "Confirmed",
    "requested": "Pending approval",
    "cancelled": "Cancelled",
    "declined": "Declined",
    "driving": "Driving",
    "on_site": "On site",
    "complete": "Complete",
}


def _status_text(value) -> str:
    if not value:
        return "—"
    return _STATUS_WORDS.get(str(value), str(value).replace("_", " "))


def shop_change_rows(before: dict, after: dict) -> list:
    """Shop-visible edits as (label, old, new). Empty when nothing the shop would notice changed."""
    rows = []

    def add(label: str, old: str, new: str) -> None:
        if old != new:
            rows.append((label, old, new))

    add("Address", _blank(before.get("job_address")), _blank(after.get("job_address")))
    add("Date and time", _promise_text(before), _promise_text(after))
    add("Customer", _blank(_customer_text(before)), _blank(_customer_text(after)))
    add("Phone", _blank(before.get("notification_phone")), _blank(after.get("notification_phone")))
    add("Email", _blank(before.get("notification_email")), _blank(after.get("notification_email")))
    add("Vehicle", _blank(_vehicle_text(before)), _blank(_vehicle_text(after)))
    add("VIN", _blank(before.get("vehicle_vin")), _blank(after.get("vehicle_vin")))
    add(
        "Service",
        _blank(before.get("calibration_label") or before.get("calibration_type")),
        _blank(after.get("calibration_label") or after.get("calibration_type")),
    )
    if _price_differs(before.get("price"), after.get("price")):
        rows.append(("Price", _price_text(before.get("price")), _price_text(after.get("price"))))
    add("Notes", _blank(before.get("notes")), _blank(after.get("notes")))
    if before.get("status") != after.get("status"):
        add("Status", _status_text(before.get("status")), _status_text(after.get("status")))
    return rows


def _change_items(changes) -> str:
    items = []
    for label, old, new in changes:
        items.append(
            f"<li>{html.escape(str(label))}: {html.escape(str(old))} -&gt; {html.escape(str(new))}</li>"
        )
    return "".join(items)


def _portal_line(portal_url: str) -> str:
    link = html.escape(portal_url or "", quote=True)
    if not portal_url:
        return ""
    return f'<p><a href="{link}">Open this job in your portal</a></p>'


def job_updated_email(*, to, reply_to, changes, reference: str = "", portal_url: str = "") -> dict:
    """One shop note listing what changed. Same shell as a booking confirmation."""
    body = (
        "<p>This job was <strong>updated</strong>.</p>"
        "<ul>"
        + _row("Ref", reference or "—")
        + _change_items(changes)
        + "</ul>"
        + _portal_line(portal_url)
        + "<p>Reply to this email and it comes to Caleb.</p>"
    )
    return {
        "to": to,
        "reply_to": reply_to,
        "subject": "Job updated",
        "html": body,
        "kind": "job_updated",
    }


def job_cancelled_email(
    *, to, reply_to, when, window_end, vehicle, address, calibration, price,
    reference: str, portal_url: str, around: str | None = None,
) -> dict:
    """Shop note after the shop cancels its own job. Same fields as a booking confirmation."""
    date_text = phoenix_date(when)
    window = arrival_window(when, window_end)
    if around:
        window = f"{window} (around {around})"
    body = (
        "<p>This job was <strong>cancelled</strong>.</p>"
        "<ul>"
        + _row("Date", date_text)
        + _row("Arrival window", window)
        + _row("Vehicle", vehicle or "—")
        + _row("Address", address or "—")
        + _row("Ref", reference or "—")
        + _row("Calibration", calibration or "—")
        + _row("Price", _money(price))
        + "</ul>"
        + _portal_line(portal_url)
        + "<p>Reply to this email and it comes to Caleb.</p>"
    )
    return {
        "to": to,
        "reply_to": reply_to,
        "subject": "Job cancelled",
        "html": body,
        "kind": "job_cancelled",
    }


def shop_event_email(
    *, to, reply_to, event, when, vehicle, address, calibration, price,
    when_label: str | None = None,
) -> dict:
    """Shop note after the owner approves, declines, reschedules, or cancels.

    `when_label` is the booked window, with "around" for the guessed arrival.
    Exact bookings leave it empty and keep the clock.
    """
    sentences = {
        "approved": "Caleb approved this calibration.",
        "declined": "Caleb declined this calibration.",
        "rescheduled": "This calibration was rescheduled.",
        "cancelled": "This calibration was cancelled.",
    }
    sentence = sentences.get(event) or "This calibration was updated."
    when_text = when_label or phoenix_clock(when)
    subject = f"Calibration {event}: {when_text}"
    body = (
        f"<p>{html.escape(sentence)}</p>"
        "<ul>"
        + _row("When", when_text)
        + _row("Vehicle", vehicle)
        + _row("Address", address)
        + _row("Calibration", calibration)
        + _row("Price", _money(price))
        + "</ul>"
        "<p>Reply to this email and it comes to Caleb.</p>"
    )
    return {
        "to": to,
        "reply_to": reply_to,
        "subject": subject,
        "html": body,
        "kind": f"booking_{event}",
    }


def owner_needs_alert(start: datetime, booking_kind: str, now: datetime) -> bool:
    """Same-day bookings and arrivals before 8:00 AM Phoenix."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = start.astimezone(BUSINESS_TZ)
    if local.time() < time(8, 0):
        return True
    if booking_kind == "addon":
        return True
    return start.astimezone(BUSINESS_TZ).date() == now.astimezone(BUSINESS_TZ).date()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def shop_emails_enabled() -> bool:
    """False until testing is done. A blank value stays off."""
    return _env_flag("SHOP_EMAILS_ENABLED", False)


def owner_emails_enabled() -> bool:
    """Owner alerts send unless this is explicitly turned off."""
    return _env_flag("OWNER_EMAILS_ENABLED", True)


# Invite and password-reset mail may still send to these addresses while shop mail is off.
ALLOWLIST_EMAIL_KINDS = frozenset({"invite", "password_reset"})


def test_email_allowlist() -> frozenset:
    raw = os.environ.get("TEST_EMAIL_ALLOWLIST") or ""
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def mail_route(audience: str, kind: str | None = None, to: str | None = None) -> str:
    """'send' may call Resend. 'hold' must not.

    Shop and customer notices hold while SHOP_EMAILS_ENABLED is false.
    Owner alerts follow OWNER_EMAILS_ENABLED and are independent of the shop flag.
    An invite or password reset to TEST_EMAIL_ALLOWLIST may still send.
    """
    if audience == "owner":
        return "send" if owner_emails_enabled() else "hold"
    if shop_emails_enabled():
        return "send"
    address = (to or "").strip().lower()
    if kind in ALLOWLIST_EMAIL_KINDS and address in test_email_allowlist():
        return "send"
    return "hold"


async def deliver_message(send, message: dict):
    """Call the mailer. A blank recipient is skipped so we never claim a send."""
    if not (message.get("to") or "").strip():
        return None
    return await send(
        message["to"],
        message["subject"],
        message["html"],
        kind=message.get("kind") or "transactional",
        meta=message.get("meta"),
        reply_to=message.get("reply_to"),
    )
