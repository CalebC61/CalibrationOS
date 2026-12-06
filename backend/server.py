"""CalibrationOS Backend — Phase 1 MVP (Path B: revenue path with mocked integrations)."""
from fastapi import FastAPI, APIRouter, Depends, HTTPException, status, UploadFile, File, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.security import OAuth2PasswordBearer
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReadPreference, ReturnDocument
import os
import asyncio
import html
import logging
import traceback
import uuid
import hashlib
import secrets
import random
import math
import base64
import requests
from urllib.parse import quote, urlencode
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional, Literal
from datetime import datetime, timezone, timedelta, time, date
import jwt
import bcrypt

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')


def _env(name: str, default: str = "") -> str:
    """Read one env var. A missing or blank value uses default."""
    return (os.environ.get(name) or "").strip() or default


def cors_allow_origins() -> list[str]:
    """Comma-separated CORS_ORIGINS, with spaces and empty entries removed.

    A blank setting matches the historical default of '*'. security_self_check warns on that.
    """
    origins = [part.strip() for part in os.environ.get("CORS_ORIGINS", "*").split(",") if part.strip()]
    return origins or ["*"]


mongo_url = os.environ['MONGO_URL']
# Writes always land on the primary. A URI readPreference of secondary (or
# secondaryPreferred) would let an owner list miss a write the primary already
# accepted. Pin the client to the primary. Owner lists also go through
# owner_documents, which pins the collection and does not sort in the query.
client = AsyncIOMotorClient(mongo_url, read_preference=ReadPreference.PRIMARY)
db = client[os.environ['DB_NAME']]

# Stripe + Resend setup
import stripe as stripe_sdk
import resend as resend_sdk

def stripe_secret() -> str:
    """STRIPE_SECRET_KEY is the key to set. STRIPE_API_KEY still works for older deploys."""
    return _env("STRIPE_SECRET_KEY") or _env("STRIPE_API_KEY")


def billing_enabled() -> bool:
    from safety import env_flag
    return env_flag(os.environ.get("BILLING_ENABLED"))


def stripe_configured() -> bool:
    from safety import stripe_key_for_use
    return bool(stripe_key_for_use(stripe_secret(), billing_enabled=billing_enabled()))


def get_stripe():
    from safety import stripe_key_for_use
    key = stripe_key_for_use(stripe_secret(), billing_enabled=billing_enabled())
    if not key:
        return None
    stripe_sdk.api_key = key
    return stripe_sdk.StripeClient(key)


RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
SENDER_EMAIL = _env('SENDER_EMAIL', 'onboarding@resend.dev')
OWNER_PHONE = _env("OWNER_PHONE", "(480) 269-1329")
# Links in owner emails. A blank value uses the public site, not the browser address.
PUBLIC_SITE_URL = _env('PUBLIC_SITE_URL', 'https://www.thecalibrationcrew.us').rstrip('/')
if RESEND_API_KEY:
    resend_sdk.api_key = RESEND_API_KEY

# Xero drafts filed when a job is completed. The card charge path is separate.
from xero_invoice import (
    merge_special_rates, parse_pop, price_updates_for_calibration_change,
    rate_card_label, rate_schedule_name, wholesale_amount,
)
from xero_draft import (
    HttpXeroGateway, draft_is_finished, file_calibration_draft, public_xero, spec_document_name,
    state_from_job,
)
SPECIAL_WHOLESALE = merge_special_rates(None)
# Card charging (real-if-Stripe-configured — see /charge-queue/{job_id}/charge)
from charging import decline_message
from onboarding import (
    AGREEMENT_PARAGRAPHS, AGREEMENT_SECTIONS, AGREEMENT_VERSION, CARD_SETUP_ATTEMPT_LIMIT,
    CHARGE_ACCEPTANCE_TEXT, CONTACT_ATTEMPT_LIMIT, CONTACT_LIMIT_MESSAGE, CONTACT_WINDOW_SECONDS,
    FORGOT_ATTEMPT_LIMIT, FORGOT_LIMIT_MESSAGE, FORGOT_WINDOW_SECONDS,
    GEOCODE_ATTEMPT_LIMIT, GEOCODE_LIMIT_MESSAGE, GEOCODE_WINDOW_SECONDS,
    INVITE_REQUEST_ATTEMPT_LIMIT, INVITE_REQUEST_LIMIT_MESSAGE, INVITE_REQUEST_WINDOW_SECONDS,
    LOGIN_ATTEMPT_LIMIT, LOGIN_LIMIT_MESSAGE, LOGIN_WINDOW_SECONDS,
    PASSWORD_MIN_LENGTH, PASSWORD_RULE, SHOP_REQUEST_ATTEMPT_LIMIT,
    SHOP_REQUEST_LIMIT_MESSAGE, SHOP_REQUEST_WINDOW_SECONDS, SIGNUP_ATTEMPT_LIMIT,
    SIGNUP_WINDOW_SECONDS, agreement_text,
    address_needs_confirmation, addresses_match, address_problem, app_link, billing_view,
    booking_gate, canonical_email, card_on_file_facts, duplicate_fields, invite_email_html, invite_register_url,
    normalize_phone, password_error, pick_billing_user, rate_limit_exceeded, resolve_frontend_url,
    reused_shop_pin, sender_email_problem, shop_card_backfill, shop_contact_errors,
    welcome_email_html,
)
from owner_reads import owner_documents, public_invite, slice_page
from client_views import public_shop as client_shop, public_shop_user, public_staff
# Invite, reset, and portal links. A blank FRONTEND_URL uses the public site.
FRONTEND_URL = resolve_frontend_url(_env("FRONTEND_URL"), PUBLIC_SITE_URL)
from billing import (
    CHARGE_MODE, INVOICE_MODE, TRIP_FEE_REASONS, amount_due, apply_late_fee, apply_trip_fee_only,
    billing_plan, has_invoice, invoice_due_on, is_paid, payment_mode, set_outside_service_area,
    treat_decline_as_invoice,
)
from warranty import (
    SKIP_REASON, WarrantyError, completion_skip_fields, list_warranty_candidates,
    priced_warranty, validate_original,
)
from payments import (
    CardSetupError, PayableInvoiceError,
    charge_job as stripe_charge_job,
    create_anonymous_setup_intent, create_checkout_setup, create_customer as stripe_create_customer,
    create_job_invoice, create_late_fee_invoice, create_paid_job_invoice, create_setup_intent,
    delete_customer, detach_payment_method,
    mark_invoice_paid_out_of_band, retrieve_setup_checkout, retrieve_setup_intent,
    save_payment_method, verified_card,
)
# Google Maps (real-if-configured, else mock — same pattern; see geocode_address()/get_drive_time())
from google_maps import (
    GEOCODE_URL, DISTANCE_MATRIX_URL, ROUTES_COMPUTE_URL, ROUTES_FIELD_MASK, GoogleMapsError,
    address_lookup_queries, geocode_request_params, distance_matrix_request_params,
    parse_geocode_response, parse_distance_matrix_response, parse_routes_response,
    street_line,
    routes_request_body, routes_request_headers, routes_http_failure,
    drive_time_cache_key, departure_bucket, coalesce,
    METRO_LAT_MIN, METRO_LAT_MAX, METRO_LNG_MIN, METRO_LNG_MAX,
)
from address_pin import (
    ADDRESS_NOT_FOUND, OUTSIDE_VALLEY, AddressNotFound,
    came_from_fallback, interpret_live_geocode, pin_refusal,
)
from booking_mail import (
    booking_confirmation_email, job_cancelled_email, job_updated_email, mail_route,
    normalize_us_phone, owner_alert_email, owner_needs_alert, phoenix_clock,
    shop_change_rows, shop_emails_enabled, shop_event_email,
)
from error_alerts import (
    CLIENT_ERROR_IP_LIMIT, CLIENT_ERROR_MAX_BYTES, CLIENT_ERROR_WINDOW_SECONDS,
    prepare_client_report, prepare_server_alert,
)
from days_off import closure_message, holiday_records, jobs_to_flag, parse_range
from owner_links import assess_owner_link, mark_used, mint_owner_link, token_claims
from business_time import (
    BUSINESS_TZ, business_date, business_day_bounds, clamp_start_to_business_day,
    in_business_day, offered_slot_starts, zone_window,
)
from booking_fields import completion_notes, job_customer_fields
from job_edits import changed_keys, prepare_edit, shift_scheduled_end, values_differ
from regeocode import (
    detect_zone, jobs_on_phoenix_day, location_set, regeocode_records,
    regeocode_scope, zone_for_geocode,
)
from routing import (
    assign_technician,
    is_routing_tech, next_tech_color, owner_routing_updates, tech_schedule,
)
from scheduling import (
    BUFFER_MINUTES, DURATION_MINUTES, annotated_drive_queries, block_minutes, candidate_slots,
    insertion_cost, placement_error, round_up, slot_touching_queries,
)
from windows import (
    is_window_job, other_stop_payload, pad_afternoon_minutes, pair_queries, plan_is_stale,
    planning_stops, route_fingerprint, sequence_assignments, sequence_stops, window_bounds,
    window_by_id, window_offers,
)
from route_cost import (
    ESSENTIALS, PRO, apply_rush, cache_ttl_seconds, collapse_queries, default_drive_settings,
    leg_signature, normalize_address, routing_mode,
)
from addons import (
    arrival_band, policy_from_tech, request_kind, same_day_closed_message, slot_decision,
)
# Module 9 — Partner Growth Engine (models only here; routes are wired conditionally near the
# bottom of this file, only when GROWTH_MODULE_ENABLED, to avoid registering unused routes)
from growth.models import PartnerContact, enforce_grid_caps
XERO_CLIENT_ID = os.environ.get('XERO_CLIENT_ID', '')
XERO_CLIENT_SECRET = os.environ.get('XERO_CLIENT_SECRET', '')
XERO_REDIRECT_URI = os.environ.get('XERO_REDIRECT_URI', '')
XERO_SALES_ACCOUNT_CODE = _env('XERO_SALES_ACCOUNT_CODE', '200')
XERO_POST_CONNECT_REDIRECT = _env('XERO_POST_CONNECT_REDIRECT', '/settings')
# Sent on the Xero connect URL. This is not an env var. A token already saved
# keeps the scopes from the last connect until the owner connects again.
# Apps created after 2 March 2026 reject the broad accounting.transactions
# scope. Invoices (including status and the invoice PDF) use accounting.invoices.
# Nothing in this app calls the Payments, Overpayments, or Prepayments endpoints.
XERO_SCOPES = (
    "openid profile email accounting.invoices accounting.contacts "
    "accounting.attachments accounting.settings.read offline_access"
)
XERO_AUTH_URL = "https://login.xero.com/identity/connect/authorize"
XERO_TOKEN_URL = "https://identity.xero.com/connect/token"
XERO_CONNECTIONS_URL = "https://api.xero.com/connections"
XERO_API_BASE = "https://api.xero.com/api.xro/2.0"

GOOGLE_MAPS_API_KEY = os.environ.get('GOOGLE_MAPS_API_KEY', '')

def google_maps_enabled() -> bool:
    return bool(GOOGLE_MAPS_API_KEY)

def xero_enabled() -> bool:
    """True when Xero OAuth credentials are configured."""
    return bool(XERO_CLIENT_ID and XERO_CLIENT_SECRET and XERO_REDIRECT_URI)

# Module 9 — Partner Growth Engine (Power Connector 5+50+100 + Zeely-lite reels — reels deferred).
# No external credentials required (SMS stays on mock_send_sms; email uses deliver_shop_email), so this is a
# plain on/off switch rather than a credential-presence check like xero_enabled() above.
GROWTH_MODULE_ENABLED = os.environ.get('GROWTH_MODULE_ENABLED', 'true').lower() == 'true'

# Module 8 — Admin Assist Engine (natural-language admin copilot, Gemini via google-genai).
# Real-if-configured like Stripe/Resend/Xero: needs GOOGLE_API_KEY (Google AI Studio) to activate,
# plus an explicit kill switch. Without the key the module is inert (routes not registered).
GOOGLE_API_KEY = os.environ.get('GOOGLE_API_KEY', '')
ASSIST_MODULE_ENABLED = bool(GOOGLE_API_KEY) and \
    os.environ.get('ASSIST_MODULE_ENABLED', 'true').lower() == 'true'

def api_docs_enabled() -> bool:
    """Swagger, ReDoc, and /openapi.json.

    On outside production. Off when APP_ENV is production or prod, unless
    ENABLE_API_DOCS is true. ENABLE_API_DOCS=false turns them off in any environment.
    Read on each request so a process that booted with the routes mounted still
    refuses them once the flag is off.
    """
    flag = os.environ.get("ENABLE_API_DOCS", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return True
    if flag in {"0", "false", "no", "off"}:
        return False
    env = os.environ.get("APP_ENV", "development").strip().lower()
    return env not in {"production", "prod"}


def _is_api_doc_path(path: str) -> bool:
    trimmed = (path or "").rstrip("/") or "/"
    return (
        trimmed in {"/docs", "/redoc", "/openapi.json"}
        or (path or "").startswith("/docs/")
        or (path or "").startswith("/redoc/")
    )


class _DocsGuard:
    """404 the interactive docs when api_docs_enabled() is false.

    Pure ASGI so it does not wrap the request body the way BaseHTTPMiddleware does.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and _is_api_doc_path(scope.get("path", "")) and not api_docs_enabled():
            response = JSONResponse(status_code=404, content={"detail": "Not Found"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


_docs_on = api_docs_enabled()
app = FastAPI(
    title="CalibrationOS API",
    docs_url="/docs" if _docs_on else None,
    redoc_url="/redoc" if _docs_on else None,
    openapi_url="/openapi.json" if _docs_on else None,
)
api = APIRouter(prefix="/api")

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

# ---------- Security / deployment posture ----------
# APP_ENV gates production hardening. It defaults to "development" so local runs and the test
# suite (which log in with the seeded dev credentials) behave exactly as before. Set
# APP_ENV=production in Emergent to enforce the checks in security_self_check().
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV in ("production", "prod")

# Seed credentials are env-driven so no real password ships in the repo. When an env password
# is set it is also the source of truth: security-hardened seed_data() rotates an already-seeded
# account whose stored password no longer matches, so the historically-exposed default can be
# fixed by setting OWNER_PASSWORD in Emergent and restarting.
SEED_OWNER_EMAIL = _env("OWNER_EMAIL", "caleb@thecalibrationcrew.us")


def owner_notify_email() -> str:
    return _env("OWNER_EMAIL", "caleb@thecalibrationcrew.us")
SEED_OWNER_PASSWORD = _env("OWNER_PASSWORD")
# Dev-only fallback password: used only outside production when no env password is given, so the
# local dev flow and the existing test suite are unchanged.
_DEV_OWNER_PASSWORD = "Owner123!"

# Demo shops / partner-contacts seed in development by default, never in production unless asked.
SEED_DEMO_DATA = os.environ.get(
    "SEED_DEMO_DATA", "false" if IS_PRODUCTION else "true"
).strip().lower() == "true"

# ---------- Auth helpers ----------
_DEV_JWT_SECRET = "calibrationos-dev-secret-change-me"
JWT_SECRET = os.environ.get('JWT_SECRET', _DEV_JWT_SECRET)
JWT_ALG = "HS256"
JWT_EXP_HOURS = 24 * 7
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()

def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except Exception:
        return False

def make_token(user_id: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXP_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

async def get_current_tech(token: Optional[str] = Depends(oauth2_scheme)):
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        tech = await db.technicians.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not tech:
            raise HTTPException(status_code=401, detail="User not found")
        if tech.get("role") == "contractor":
            raise HTTPException(status_code=403, detail="Contractor accounts are no longer used.")
        return tech
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

async def require_owner(tech=Depends(get_current_tech)):
    if tech["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    return tech

async def require_owner_not_shop(token: Optional[str] = Depends(oauth2_scheme)):
    """Owner only. A shop portal token is 403, the same as any other non-owner login."""
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")
    if payload.get("kind") == "portal":
        raise HTTPException(status_code=403, detail="Owner only")
    tech = await db.technicians.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    if not tech:
        raise HTTPException(status_code=401, detail="User not found")
    if tech.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    return tech

def make_portal_token(shop_user_id: str) -> str:
    payload = {
        "sub": shop_user_id, "kind": "portal",
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXP_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

async def get_current_shop_user(token: Optional[str] = Depends(oauth2_scheme)):
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated (portal)")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        if payload.get("kind") != "portal":
            raise HTTPException(status_code=401, detail="Not a portal token")
        su = await db.shop_users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not su:
            raise HTTPException(status_code=401, detail="Shop user not found")
        if not su.get("is_active", True):
            raise HTTPException(status_code=403, detail="Account disabled")
        return su
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

# ---------- Helpers ----------
def now_utc() -> datetime:
    return datetime.now(timezone.utc)

def iso(dt: datetime) -> str:
    return dt.isoformat()

def gen_id() -> str:
    return str(uuid.uuid4())

# ---------- Mock integrations ----------
# Mock geocoding: simple keyword-based zone lookup with realistic Phoenix-area coordinates
PHOENIX_CITY_COORDS = {
    "goodyear":   (33.4353, -112.3576),
    "avondale":   (33.4356, -112.3496),
    "buckeye":    (33.3703, -112.5838),
    "surprise":   (33.6292, -112.3679),
    "peoria":     (33.5806, -112.2374),
    "glendale":   (33.5387, -112.1860),
    "litchfield": (33.4942, -112.3577),
    "mesa":       (33.4152, -111.8315),
    "chandler":   (33.3062, -111.8413),
    "gilbert":    (33.3528, -111.7890),
    "queen creek":(33.2487, -111.6343),
    "san tan":    (33.1962, -111.6463),
    "apache":     (33.4151, -111.5495),
    "phoenix":    (33.4484, -112.0740),
    "scottsdale": (33.4942, -111.9261),
    "tempe":      (33.4255, -111.9400),
    "paradise":   (33.5722, -111.9509),
}

def mock_geocode(address: str) -> dict:
    """Mock Google Geocoding. Returns lat/lng + formatted address based on city keywords.

    This is a guess. Shop and job saves must not store it. `guessed` is true when
    the address matched no city and the pin is the central-Phoenix default.
    """
    a = address.lower()
    base = None
    for key, coords in PHOENIX_CITY_COORDS.items():
        if key in a:
            base = coords
            break
    guessed = base is None
    if base is None:
        # Default: somewhere in central Phoenix with slight jitter
        base = (33.4484, -112.0740)
    # Small jitter so each address has a unique-ish coordinate
    seed = sum(ord(c) for c in address)
    rng = random.Random(seed)
    lat = base[0] + rng.uniform(-0.04, 0.04)
    lng = base[1] + rng.uniform(-0.04, 0.04)
    # Same bounding box the real geocoder uses (google_maps.py), so mock and live agree on
    # which addresses are in the service area.
    in_metro = METRO_LAT_MIN < lat < METRO_LAT_MAX and METRO_LNG_MIN < lng < METRO_LNG_MAX
    return {
        "lat": round(lat, 6), "lng": round(lng, 6), "formatted_address": address,
        "in_metro": in_metro, "source": "mock", "guessed": guessed,
        "partial_match": False,
        "location_type": "APPROXIMATE" if guessed else "GEOMETRIC_CENTER",
    }

def haversine_miles(lat1, lng1, lat2, lng2) -> float:
    R = 3958.8
    p1 = math.radians(lat1); p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1); dl = math.radians(lng2 - lng1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2 * R * math.asin(math.sqrt(a))

def mock_distance_matrix(o_lat, o_lng, d_lat, d_lng) -> dict:
    """Mock drive time: ~2 min per mile + traffic buffer."""
    miles = haversine_miles(o_lat, o_lng, d_lat, d_lng)
    minutes = max(10, int(miles * 2.2 + 5))
    return {"distance_miles": round(miles, 1), "duration_minutes": minutes}

# ---------- Google Maps real integration (used when google_maps_enabled()) ----------
def _google_geocode_request(address: str) -> dict:
    resp = requests.get(GEOCODE_URL, params=geocode_request_params(address, GOOGLE_MAPS_API_KEY), timeout=10)
    resp.raise_for_status()
    return resp.json()

def _google_distance_matrix_request(o_lat, o_lng, d_lat, d_lng) -> dict:
    resp = requests.get(
        DISTANCE_MATRIX_URL,
        params=distance_matrix_request_params(o_lat, o_lng, d_lat, d_lng, GOOGLE_MAPS_API_KEY),
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()

def _google_routes_request(o_lat, o_lng, d_lat, d_lng, departure_iso: str | None,
                           routing_preference: str) -> dict:
    """computeRoutes. The key stays in a header so it is not part of the URL.

    TRAFFIC_UNAWARE does not send departureTime. A non-2xx response, including
    403, is logged with the response body and the key stripped.
    """
    resp = requests.post(
        ROUTES_COMPUTE_URL,
        headers=routes_request_headers(GOOGLE_MAPS_API_KEY),
        json=routes_request_body(
            o_lat, o_lng, d_lat, d_lng, departure_iso, routing_preference,
        ),
        timeout=10,
    )
    if resp.status_code >= 400:
        detail = routes_http_failure(resp.status_code, resp.text or "", GOOGLE_MAPS_API_KEY)
        logger.warning("[MAPS] Routes computeRoutes failed: %s", detail)
        raise GoogleMapsError(detail)
    return resp.json()

def _cached_geocode(cached: dict, address: str) -> dict:
    """A stored pin. The street line is applied again so an older cache row
    that still starts with a business name is not written onto a shop or a job.
    A unit such as Suite 200 stays on the line.
    """
    raw = (cached.get("formatted_address") or address or "").strip()
    formatted = street_line(raw) or raw
    return {
        "lat": cached["lat"], "lng": cached["lng"],
        "formatted_address": formatted,
        "in_metro": cached.get("in_metro", True),
        "partial_match": bool(cached.get("partial_match")),
        "location_type": cached.get("location_type"),
        "source": cached.get("source") or "google",
    }


async def geocode_address(address: str) -> dict:
    """Geocode an address with Google. Never invents a pin.

    A missing key, a Google error, a partial match, or the central-Phoenix
    guess raises AddressNotFound. A line that starts with a business name is
    looked up once more as the street. A real result outside the valley is
    returned with in_metro false so the caller can refuse the save without
    storing it.
    """
    if not (address or "").strip() or not google_maps_enabled():
        raise AddressNotFound(ADDRESS_NOT_FOUND)
    key = normalize_address(address)
    cache = getattr(db, "geocode_cache", None)
    if cache is not None and key:
        try:
            cached = await cache.find_one({"_id": key})
        except Exception as exc:
            logger.warning("[MAPS] geocode cache read failed: %s", exc)
            cached = None
        if cached and cached.get("lat") is not None:
            geo = _cached_geocode(cached, address)
            if pin_refusal(geo) != ADDRESS_NOT_FOUND:
                return geo
    parsed = None
    last_not_found = None
    for query in address_lookup_queries(address):
        try:
            data = await asyncio.to_thread(_google_geocode_request, query)
        except (requests.RequestException, GoogleMapsError) as exc:
            logger.error("[MAPS] geocode failed: %s", exc)
            raise AddressNotFound(ADDRESS_NOT_FOUND) from exc
        try:
            parsed = interpret_live_geocode(query, lambda payload=data: payload, parse_geocode_response)
            break
        except AddressNotFound as exc:
            last_not_found = exc
            parsed = None
    if parsed is None:
        logger.error("[MAPS] geocode refused for %s", address)
        raise last_not_found or AddressNotFound(ADDRESS_NOT_FOUND)
    if cache is not None and key and pin_refusal(parsed) is None:
        try:
            await cache.update_one(
                {"_id": key},
                {"$set": {**parsed, "cached_at": now_utc()}},
                upsert=True,
            )
        except Exception as exc:
            logger.warning("[MAPS] geocode cache write failed: %s", exc)
    return parsed


def _refuse_unusable_pin(geo: dict) -> None:
    """Raise 400 when this result must not be written onto a shop or a job."""
    refusal = pin_refusal(geo)
    if refusal:
        raise HTTPException(400, refusal)


def mock_geocode_strict(address: str) -> Optional[dict]:
    """City-keyword geocode with no central-Phoenix guess. None when the city is unknown."""
    lowered = address.lower()
    base = None
    for key, coords in PHOENIX_CITY_COORDS.items():
        if key in lowered:
            base = coords
            break
    if base is None:
        return None
    seed = sum(ord(c) for c in address)
    rng = random.Random(seed)
    lat = base[0] + rng.uniform(-0.02, 0.02)
    lng = base[1] + rng.uniform(-0.02, 0.02)
    return {
        "lat": round(lat, 6), "lng": round(lng, 6),
        "formatted_address": address.strip(),
        "in_metro": METRO_LAT_MIN < lat < METRO_LAT_MAX and METRO_LNG_MIN < lng < METRO_LNG_MAX,
        "fallback": False,
    }


async def geocode_shop_address(address: str) -> dict:
    """Locate a shop. A Maps failure is an error. There is no invented pin."""
    if google_maps_enabled():
        try:
            data = await asyncio.to_thread(_google_geocode_request, address)
            parsed = parse_geocode_response(data, address)
            parsed["fallback"] = False
            return parsed
        except (GoogleMapsError, requests.RequestException, KeyError, IndexError) as exc:
            logger.error("[MAPS] shop geocode failed: %s", exc)
            raise HTTPException(400, "Could not locate that address. Check the street and city and try again.")
    geo = mock_geocode_strict(address)
    if not geo:
        raise HTTPException(400, "Could not locate that address inside the Phoenix Valley.")
    return geo


async def geocode_for_regeocode(address: str) -> dict:
    """Geocode one stored address during a repair pass.

    A failed Google call is an error and the caller leaves the existing pin
    alone. With no API key, the mock is the current geocoder. Shop and job
    saves use geocode_address, which refuses a guess instead of storing one.
    """
    if not google_maps_enabled():
        return mock_geocode(address)
    data = await asyncio.to_thread(_google_geocode_request, address)
    return parse_geocode_response(data, address)

# In-flight Routes API calls, keyed like drive_time_cache. Concurrent lookups that share a
# rounded leg and departure bucket await one request instead of each paying for a miss.
_DRIVE_TIME_INFLIGHT: dict = {}
_LOGGED_MISSING_MAPS_KEY = False
_LOGGED_PAST_DEPARTURE = False
_LOGGED_BUDGET: set = set()

def _log_drive_fallback(reason: str):
    global _LOGGED_MISSING_MAPS_KEY, _LOGGED_PAST_DEPARTURE
    if reason == "no-key":
        if _LOGGED_MISSING_MAPS_KEY:
            return
        _LOGGED_MISSING_MAPS_KEY = True
        logger.warning(
            "[MAPS] GOOGLE_MAPS_API_KEY is not set. Using the mileage estimate for drive time."
        )
        return
    if reason == "departure is not in the future":
        if _LOGGED_PAST_DEPARTURE:
            return
        _LOGGED_PAST_DEPARTURE = True
    logger.warning("[MAPS] drive time fell back to the mileage estimate: %s", reason)

def _cache_is_fresh(cached: dict) -> bool:
    raw = cached.get("expires_at") or cached.get("cached_at")
    if isinstance(raw, datetime):
        seen = raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    else:
        try:
            seen = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return False
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
    if cached.get("expires_at"):
        return now_utc() < seen.astimezone(timezone.utc)
    # Older rows only stored cached_at. Treat them as expired so a new mode key is fetched.
    return False

def _departure_for_routes(depart_at: datetime | None) -> datetime | None:
    """A future departure Google will accept, or None when we should not call Routes.

    computeRoutes rejects a departureTime in the past. Callers that omit one
    mean 'leave now'. A past instant (a job that already ended) uses the estimate.
    """
    now = now_utc()
    if depart_at is None:
        depart_at = now + timedelta(minutes=2)
    if depart_at.tzinfo is None:
        depart_at = depart_at.replace(tzinfo=timezone.utc)
    depart_at = depart_at.astimezone(timezone.utc)
    if depart_at <= now + timedelta(seconds=30):
        return None
    return depart_at

def _merge_drive_settings(doc: dict | None) -> dict:
    merged = default_drive_settings()
    for key in merged:
        if doc and doc.get(key) not in (None, ""):
            merged[key] = doc[key]
    return merged


async def load_drive_settings() -> dict:
    store = getattr(db, "app_settings", None)
    if store is None:
        return default_drive_settings()
    try:
        doc = await store.find_one({"_id": "drive"})
    except Exception as exc:
        logger.warning("[MAPS] drive settings unreadable, using defaults: %s", exc)
        return default_drive_settings()
    return _merge_drive_settings(doc)


async def _routes_budget_allows(mode: str, settings: dict) -> bool:
    """Count one Google Routes call for today. False when that mode's daily cap is already hit."""
    limit = int(settings["pro_daily_limit"] if mode == PRO else settings["essentials_daily_limit"])
    field = "pro" if mode == PRO else "essentials"
    day = business_date(now_utc()).isoformat()
    store = getattr(db, "routes_budget", None)
    if store is None:
        return True
    try:
        doc = await store.find_one_and_update(
            {"_id": day},
            {"$inc": {field: 1}, "$setOnInsert": {"date": day}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
    except Exception as exc:
        logger.warning("[MAPS] route budget counter failed open: %s", exc)
        return True
    used = int((doc or {}).get(field) or 0)
    if used <= limit:
        return True
    try:
        await store.update_one({"_id": day}, {"$inc": {field: -1}})
    except Exception:
        pass
    if day + field not in _LOGGED_BUDGET:
        _LOGGED_BUDGET.add(day + field)
        logger.warning(
            "[MAPS] daily %s Routes limit of %s is reached; using the mileage estimate",
            field, limit,
        )
    return False


async def routes_budget_snapshot() -> dict:
    settings = await load_drive_settings()
    day = business_date(now_utc()).isoformat()
    doc = {}
    store = getattr(db, "routes_budget", None)
    if store is not None:
        try:
            doc = await store.find_one({"_id": day}) or {}
        except Exception:
            doc = {}
    return {
        "date": day,
        "pro": int(doc.get("pro") or 0),
        "essentials": int(doc.get("essentials") or 0),
        "pro_limit": int(settings["pro_daily_limit"]),
        "essentials_limit": int(settings["essentials_daily_limit"]),
        "pro_cutoff": settings["pro_cutoff"],
        "rush_multiplier": settings["rush_multiplier"],
        "rush_morning_start": settings["rush_morning_start"],
        "rush_morning_end": settings["rush_morning_end"],
        "rush_evening_start": settings["rush_evening_start"],
        "rush_evening_end": settings["rush_evening_end"],
    }


async def get_drive_time(
    o_lat, o_lng, d_lat, d_lng,
    depart_at: datetime | None = None,
    *,
    mode: str = PRO,
    appointment_day: date | None = None,
    settings: dict | None = None,
) -> dict:
    """One leg. Pro uses TRAFFIC_AWARE and a departure. Essentials does not send one.

    Essentials minutes are multiplied for Phoenix rush hour. A missing key, a
    past Pro departure, a failed call, or a full daily budget uses the mileage
    estimate and logs the reason.
    """
    if (o_lat, o_lng) == (d_lat, d_lng):
        return {"distance_miles": 0.0, "duration_minutes": 0}
    settings = settings or default_drive_settings()
    estimate = mock_distance_matrix(o_lat, o_lng, d_lat, d_lng)
    if not google_maps_enabled():
        _log_drive_fallback("no-key")
        return estimate
    preference = "TRAFFIC_AWARE" if mode == PRO else "TRAFFIC_UNAWARE"
    depart = None
    departure_iso = None
    if mode == PRO:
        depart = _departure_for_routes(depart_at)
        if depart is None:
            _log_drive_fallback("departure is not in the future")
            return estimate
        departure_iso = depart.strftime("%Y-%m-%dT%H:%M:%SZ")
        bucket = departure_bucket(depart)
    else:
        bucket = None
    key = drive_time_cache_key(
        o_lat, o_lng, d_lat, d_lng,
        (appointment_day or business_date(depart_at or now_utc())).isoformat(),
        bucket,
    )
    key = f"{key}|{mode}"

    async def _load():
        cache = getattr(db, "drive_time_cache", None)
        cached = None
        if cache is not None:
            try:
                cached = await cache.find_one({"_id": key})
            except Exception as exc:
                logger.warning("[MAPS] drive-time cache read failed, calling Routes: %s", exc)
        if cached and _cache_is_fresh(cached):
            minutes = int(cached["duration_minutes"])
            if mode == ESSENTIALS:
                minutes = apply_rush(minutes, depart_at, settings)
            return {"distance_miles": cached["distance_miles"], "duration_minutes": minutes}
        if not await _routes_budget_allows(mode, settings):
            return estimate
        try:
            data = await asyncio.to_thread(
                _google_routes_request, o_lat, o_lng, d_lat, d_lng, departure_iso, preference,
            )
            result = parse_routes_response(data)
            expires = now_utc() + timedelta(seconds=cache_ttl_seconds(mode, now_utc(), appointment_day))
            if cache is not None:
                try:
                    await cache.update_one(
                        {"_id": key},
                        {"$set": {
                            **result, "cached_at": now_utc(), "expires_at": expires,
                            "mode": mode, "departure_bucket": bucket,
                        }},
                        upsert=True,
                    )
                except Exception as exc:
                    logger.warning("[MAPS] drive-time cache write failed: %s", exc)
            if mode == ESSENTIALS:
                result = {
                    **result,
                    "duration_minutes": apply_rush(result["duration_minutes"], depart_at, settings),
                }
            return result
        except (GoogleMapsError, requests.RequestException, KeyError, IndexError, ValueError) as exc:
            _log_drive_fallback(str(exc))
            return estimate

    return await coalesce(_DRIVE_TIME_INFLIGHT, key, _load)

async def mock_send_sms(to: str, body: str, kind: str = "generic", job_id: Optional[str] = None):
    """Mock Twilio. Logs to sms_log collection so we can show it in UI."""
    doc = {
        "id": gen_id(), "to": to, "body": body, "kind": kind,
        "job_id": job_id, "sent_at": iso(now_utc()),
    }
    await db.sms_log.insert_one(doc)
    logger.info(f"[MOCK SMS → {to}] {body[:80]}")
    return doc

async def mock_xero_create_invoice(job: dict, shop: dict, vehicle: dict, pricing_label: str) -> dict:
    """Legacy mock writer. Completing a job does not call this.

    A finished job files a real Xero draft, or is marked needs attention.
    It does not invent a successful invoice when Xero is not connected.
    """
    invoice_id = f"XERO-{secrets.token_hex(6).upper()}"
    payload = {
        "invoice_id": invoice_id,
        "provider": "mock",
        "type": "ACCREC",
        "status": "DRAFT",
        "contact_name": shop.get("name"),
        "line_items": [
            {"description": pricing_label, "quantity": 1, "unit_amount": float(job.get("price") or 0),
             "account_code": XERO_SALES_ACCOUNT_CODE},
        ],
        "total": float(job.get("price") or 0),
        "created_at": iso(now_utc()),
        "job_id": job["id"],
    }
    await db.mock_xero_invoices.insert_one(payload.copy())
    logger.info("[MOCK XERO] stored %s (not used for job completion)", invoice_id)
    return payload

# ---------- Xero real integration (used when xero_enabled() and the owner is connected) ----------
def _xero_token_request(form: dict) -> dict:
    """Exchange or refresh tokens at Xero's identity endpoint (Basic-auth client creds)."""
    resp = requests.post(
        XERO_TOKEN_URL, data=form, auth=(XERO_CLIENT_ID, XERO_CLIENT_SECRET),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30,
    )
    resp.raise_for_status()
    return resp.json()

def _xero_connections(access_token: str) -> list:
    resp = requests.get(
        XERO_CONNECTIONS_URL,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()

def _xero_headers(access_token: str, tenant_id: str, json_body: bool = True) -> dict:
    h = {"Authorization": f"Bearer {access_token}", "Xero-tenant-id": tenant_id, "Accept": "application/json"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h

def _xero_get_contact_id(access_token, tenant_id, name) -> Optional[str]:
    safe = name.replace('"', '\\"')
    resp = requests.get(f"{XERO_API_BASE}/Contacts", headers=_xero_headers(access_token, tenant_id),
                        params={"where": f'Name=="{safe}"'}, timeout=30)
    resp.raise_for_status()
    contacts = resp.json().get("Contacts", [])
    return contacts[0]["ContactID"] if contacts else None

def _xero_create_contact(access_token, tenant_id, shop) -> str:
    """Not used. Completing a job never creates a Xero contact."""
    body = {"Contacts": [{
        "Name": shop["name"],
        "EmailAddress": shop.get("contact_email") or "",
        "Phones": [{"PhoneType": "DEFAULT", "PhoneNumber": shop.get("contact_phone") or ""}],
    }]}
    resp = requests.post(f"{XERO_API_BASE}/Contacts", headers=_xero_headers(access_token, tenant_id), json=body, timeout=30)
    resp.raise_for_status()
    return resp.json()["Contacts"][0]["ContactID"]

def _xero_post_invoice(access_token, tenant_id, invoice_body) -> dict:
    resp = requests.post(f"{XERO_API_BASE}/Invoices", headers=_xero_headers(access_token, tenant_id),
                         json={"Invoices": [invoice_body]}, timeout=30)
    resp.raise_for_status()
    return resp.json()["Invoices"][0]

def _xero_attach_pdf(access_token, tenant_id, invoice_id, filename, pdf_bytes) -> dict:
    url = f"{XERO_API_BASE}/Invoices/{invoice_id}/Attachments/{quote(filename)}"
    headers = {"Authorization": f"Bearer {access_token}", "Xero-tenant-id": tenant_id,
               "Accept": "application/json", "Content-Type": "application/pdf"}
    resp = requests.post(url, headers=headers, data=pdf_bytes, timeout=60)
    resp.raise_for_status()
    return resp.json()

def _xero_get_invoice(access_token, tenant_id, invoice_id) -> Optional[dict]:
    resp = requests.get(f"{XERO_API_BASE}/Invoices/{invoice_id}", headers=_xero_headers(access_token, tenant_id), timeout=30)
    resp.raise_for_status()
    invs = resp.json().get("Invoices", [])
    return invs[0] if invs else None

async def _xero_owner() -> Optional[dict]:
    return await db.technicians.find_one({"role": "owner"})

def _xero_token_expired(owner: dict) -> bool:
    exp = owner.get("xero_token_expiry")
    if not exp:
        return True
    try:
        return datetime.fromisoformat(exp) <= now_utc() + timedelta(seconds=60)
    except Exception:
        return True

async def _xero_store_tokens(owner_id, token, tenant_id=None, org_name=None):
    """Persist tokens on the owner record. Xero rotates refresh tokens, so always store the new one."""
    update = {
        "xero_access_token": token.get("access_token"),
        "xero_refresh_token": token.get("refresh_token"),
        "xero_token_expiry": iso(now_utc() + timedelta(seconds=int(token.get("expires_in", 1800)))),
        "xero_connected": True,
        "updated_at": iso(now_utc()),
    }
    if tenant_id:
        update["xero_tenant_id"] = tenant_id
    if org_name is not None:
        update["xero_org_name"] = org_name
    await db.technicians.update_one({"id": owner_id}, {"$set": update})

async def _xero_access_token(owner: dict) -> str:
    """Return a valid access token, refreshing (and persisting the rotated refresh token) if expired."""
    if _xero_token_expired(owner):
        if not owner.get("xero_refresh_token"):
            raise RuntimeError("Xero not connected (no refresh token)")
        token = await asyncio.to_thread(_xero_token_request, {
            "grant_type": "refresh_token", "refresh_token": owner["xero_refresh_token"],
        })
        await _xero_store_tokens(owner["id"], token)
        return token["access_token"]
    return owner["xero_access_token"]

def xero_owner_connected(owner: Optional[dict]) -> bool:
    return bool(owner and owner.get("xero_tenant_id") and (owner.get("xero_access_token") or owner.get("xero_refresh_token")))

def _xero_public_from_job(job: dict) -> dict:
    return {
        "status": job.get("xero_draft_status"),
        "invoice_id": job.get("xero_invoice_id"),
        "invoice_number": job.get("xero_invoice_number"),
        "url": job.get("xero_invoice_url"),
        "reason": job.get("xero_attention_reason"),
    }


async def _latest_scan(job_id: str):
    """Newest uploaded PDF that actually has bytes. Empty placeholder rows are ignored."""
    docs = await db.documents.find({"job_id": job_id}).sort("uploaded_at", -1).to_list(20)
    for doc in docs:
        if not doc.get("data_b64"):
            continue
        name = doc.get("file_name") or ""
        ctype = (doc.get("content_type") or "").lower()
        if not (name.lower().endswith(".pdf") or "pdf" in ctype):
            continue
        try:
            binary = base64.b64decode(doc["data_b64"])
        except Exception:
            continue
        meta = {k: v for k, v in doc.items() if k not in ("data_b64", "_id")}
        return binary, name, meta
    return None, None, None


# Long enough for a slow Xero draft (create, PDF, attachments). A deploy that
# kills the process leaves the lock until this window passes. 3 minutes was
# short enough for a second run to start and file another draft.
XERO_DRAFT_LOCK_MINUTES = 15


async def _acquire_xero_lock(job_id: str) -> Optional[str]:
    """Take the draft lock. The returned token is the only key that can release it."""
    token = gen_id()
    now = now_utc()
    stale = iso(now - timedelta(minutes=XERO_DRAFT_LOCK_MINUTES))
    res = await db.jobs.update_one(
        {"id": job_id, "$or": [
            {"xero_draft_lock": {"$exists": False}},
            {"xero_draft_lock": None},
            {"xero_draft_lock": ""},
            {"xero_draft_lock_at": {"$lt": stale}},
        ]},
        {"$set": {"xero_draft_lock": token, "xero_draft_lock_at": iso(now)}},
    )
    if getattr(res, "modified_count", 0) != 1:
        return None
    return token


async def _release_xero_lock(job_id: str, token: Optional[str] = None) -> None:
    """Release the lock only when this run still owns it."""
    if not token:
        return
    await db.jobs.update_one(
        {"id": job_id, "xero_draft_lock": token},
        {"$unset": {"xero_draft_lock": "", "xero_draft_lock_at": ""}},
    )


async def _save_xero_invoice_id(job_id: str, state: dict) -> None:
    """Persist the invoice id before attachments, so a crash cannot file a second draft."""
    invoice_id = (state or {}).get("invoice_id")
    if not job_id or not invoice_id:
        return
    stored = dict(state or {})
    stored.pop("contact_id_to_save", None)
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "xero_invoice_id": invoice_id,
        "xero_invoice_number": stored.get("invoice_number"),
        "xero_invoice_url": stored.get("url"),
        "xero_draft_state": stored,
        "updated_at": iso(now_utc()),
    }})


async def _save_xero_result(job: dict, shop: dict, result: dict) -> None:
    state = dict(result.get("state") or {})
    state.pop("contact_id_to_save", None)
    fields = {
        "xero_invoice_id": result.get("invoice_id") or state.get("invoice_id"),
        "xero_invoice_number": result.get("invoice_number") or state.get("invoice_number"),
        "xero_invoice_url": result.get("url") or state.get("url"),
        "xero_draft_status": result.get("status") or state.get("status"),
        "xero_attention_reason": result.get("reason"),
        "xero_draft_state": state,
        "updated_at": iso(now_utc()),
    }
    if result.get("learned_vin") and not (job.get("vehicle_vin") or job.get("vin")):
        fields["vehicle_vin"] = result["learned_vin"]
    await db.jobs.update_one({"id": job["id"]}, {"$set": fields})
    contact_id = result.get("contact_id_to_save")
    shop_id = (shop or {}).get("id")
    if contact_id and shop_id:
        await db.shops.update_one(
            {"id": shop_id, "$or": [
                {"xero_contact_id": {"$exists": False}},
                {"xero_contact_id": None},
                {"xero_contact_id": ""},
            ]},
            {"$set": {"xero_contact_id": contact_id, "updated_at": iso(now_utc())}},
        )
    invoice_id = fields["xero_invoice_id"]
    if not invoice_id:
        return
    created_at = state.get("created_at") or iso(now_utc())
    row = {
        "invoice_id": fields["xero_invoice_number"] or invoice_id,
        "xero_invoice_id": invoice_id,
        "provider": "xero",
        "type": "ACCREC",
        "status": "DRAFT" if fields["xero_draft_status"] == "draft" else "NEEDS_ATTENTION",
        "contact_name": (shop or {}).get("name"),
        "total": float(result.get("total") or state.get("total") or 0),
        "invoice_url": fields["xero_invoice_url"],
        "job_id": job["id"],
        "attention_reason": result.get("reason"),
    }
    await db.xero_invoices.update_one(
        {"job_id": job["id"]},
        {"$set": row, "$setOnInsert": {"created_at": created_at}},
        upsert=True,
    )


async def _notify_maddy(job: dict, shop: dict, result: dict) -> None:
    """Tell Maddy the draft number and link. Owner mail, not shop mail."""
    state = result.get("state") or {}
    if result.get("status") != "draft" or not result.get("invoice_number") or state.get("maddy_notified"):
        return
    number = result["invoice_number"]
    url = result.get("url") or ""
    shop_name = " ".join(str((shop or {}).get("name") or "shop").split())
    body = (
        f"<p>Draft {html.escape(number)} for {html.escape(shop_name)} is ready to review.</p>"
        "<p>It is still a draft. CalibrationOS did not send it.</p>"
    )
    if url:
        body += f'<p><a href="{html.escape(url, quote=True)}">Open the draft in Xero</a></p>'
    sent = await _send_booking_message({
        "to": _env("ADMIN_EMAIL", "admin@thecalibrationcrew.us"),
        "subject": f"Xero draft {number} — {shop_name}",
        "html": body,
        "kind": "xero_draft",
        "reply_to": owner_notify_email(),
        "meta": {"job_id": job.get("id"), "invoice_number": number, "url": url},
    }, "owner")
    if not sent or sent.get("error"):
        return
    state = dict(state)
    state["maddy_notified"] = True
    result["state"] = state
    await db.jobs.update_one({"id": job["id"]}, {"$set": {"xero_draft_state": state}})


def _attention(state: dict, reason: str) -> dict:
    state = dict(state)
    state["status"] = "needs_attention"
    state["reason"] = reason
    return {
        "status": "needs_attention",
        "reason": reason,
        "invoice_id": state.get("invoice_id"),
        "invoice_number": state.get("invoice_number"),
        "url": state.get("url"),
        "total": state.get("total"),
        "state": state,
    }


async def create_invoice_for_job(job_id: str) -> dict:
    """File one ACCREC draft for this job, or mark the job needs attention.

    Does not create a Xero contact, authorise an invoice, or email it from Xero.
    A second call reuses the invoice id already stored on the job.
    Card charging is not this function.
    """
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("warranty_eligible"):
        reason = job.get("warranty_skip_reason") or job.get("xero_skipped_reason") or SKIP_REASON
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "xero_draft_status": "skipped",
            "xero_skipped_reason": reason,
        }})
        return {
            "status": "skipped",
            "reason": reason,
            "invoice_id": None,
            "invoice_number": None,
            "url": None,
        }
    state = state_from_job(job)
    shop = await db.shops.find_one({"id": job.get("shop_id")}) or {
        "id": job.get("shop_id"), "name": job.get("shop_name") or "",
    }
    if draft_is_finished(state):
        result = {
            "status": "draft",
            "invoice_id": state.get("invoice_id"),
            "invoice_number": state.get("invoice_number"),
            "url": state.get("url"),
            "reason": None,
            "state": state,
        }
        await _notify_maddy(job, shop, result)
        return public_xero(result)
    lock_token = await _acquire_xero_lock(job_id)
    if not lock_token:
        fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0}) or {}
        if draft_is_finished(state_from_job(fresh)):
            return _xero_public_from_job(fresh)
        return {
            "status": fresh.get("xero_draft_status") or "needs_attention",
            "invoice_id": fresh.get("xero_invoice_id"),
            "invoice_number": fresh.get("xero_invoice_number"),
            "url": fresh.get("xero_invoice_url"),
            "reason": fresh.get("xero_attention_reason") or "The Xero draft is already being filed.",
        }
    try:
        job = await db.jobs.find_one({"id": job_id})
        shop = await db.shops.find_one({"id": job.get("shop_id")}) or shop
        vehicle = await db.vehicles.find_one({"id": job["vehicle_id"]}) if job.get("vehicle_id") else None
        scan_pdf, scan_name, _doc = await _latest_scan(job_id)
        state = state_from_job(job)
        if draft_is_finished(state):
            result = {
                "status": "draft", "invoice_id": state.get("invoice_id"),
                "invoice_number": state.get("invoice_number"), "url": state.get("url"),
                "reason": None, "state": state,
            }
            await _notify_maddy(job, shop, result)
            return public_xero(result)
        owner = await _xero_owner()
        if not xero_enabled() or not xero_owner_connected(owner):
            result = _attention(state, "Xero is not connected.")
            await _save_xero_result(job, shop, result)
            logger.info("[XERO] job %s needs attention: Xero is not connected.", job_id)
            return public_xero(result)
        try:
            access = await _xero_access_token(owner)
        except Exception:
            logger.exception("[XERO] token refresh failed for job %s", job_id)
            result = _attention(state, "Xero is not connected.")
            await _save_xero_result(job, shop, result)
            return public_xero(result)
        standard = {key: float(value["price"]) for key, value in STANDARD_PRICING.items()}
        special = {key: dict(card) for key, card in SPECIAL_WHOLESALE.items()}
        gateway = HttpXeroGateway(access, owner["xero_tenant_id"], XERO_API_BASE)
        loop = asyncio.get_running_loop()

        def persist_invoice(snapshot: dict) -> None:
            fut = asyncio.run_coroutine_threadsafe(
                _save_xero_invoice_id(job_id, snapshot), loop,
            )
            fut.result(timeout=20)

        result = await asyncio.to_thread(
            file_calibration_draft,
            job=job,
            shop=shop,
            vehicle=vehicle,
            calibration_type=job.get("calibration_type"),
            pop=job.get("pop_approved"),
            scan_pdf=scan_pdf,
            scan_name=scan_name,
            standard_prices=standard,
            special_rates=special,
            gateway=gateway,
            state=state,
            persist_invoice=persist_invoice,
        )
        await _save_xero_result(job, shop, result)
        await _notify_maddy(job, shop, result)
        if result.get("status") == "draft":
            logger.info("[XERO] draft %s for job %s", result.get("invoice_number"), job_id)
        else:
            logger.warning("[XERO] job %s needs attention: %s", job_id, result.get("reason"))
        return public_xero(result)
    finally:
        await _release_xero_lock(job_id, lock_token)

# ---------- Constants ----------
STANDARD_PRICING = {
    "static":  {"label": "Static ADAS Calibration",                "price": 125.00},
    "dynamic": {"label": "Dynamic ADAS Calibration",               "price": 125.00},
    "dual":    {"label": "Dual ADAS Calibration",                  "price": 175.00},
    "triple":  {"label": "Triple Camera / Subaru ADAS Calibration","price": 185.00},
    "tesla":   {"label": "Tesla ADAS Calibration",                 "price": 225.00},
}

ZONES = {
    "west": {"name": "West Valley", "slug": "west", "start": "08:00", "end": "14:00",
             "slot_minutes": 45, "max_jobs": 7, "buffer_minutes": 20, "color": "#F97316",
             "lng_min": None, "lng_max": -112.0},
    "east": {"name": "East Valley", "slug": "east", "start": "14:30", "end": "19:00",
             "slot_minutes": 45, "max_jobs": 7, "buffer_minutes": 20, "color": "#3B82F6",
             "lng_min": -111.8, "lng_max": None},
}

CALEB_HOME = {"lat": 33.3528, "lng": -111.7890, "address": "Gilbert, AZ"}

# ---------- Settings persistence (pricing + zones can be edited at runtime) ----------
async def load_settings():
    """Load pricing, zones, and wholesale cards from DB. Idempotent."""
    global SPECIAL_WHOLESALE
    pricing_doc = await db.app_settings.find_one({"_id": "pricing"})
    if pricing_doc and "data" in pricing_doc:
        for k, v in pricing_doc["data"].items():
            if k in STANDARD_PRICING and "price" in v:
                STANDARD_PRICING[k]["price"] = float(v["price"])
                if "label" in v:
                    STANDARD_PRICING[k]["label"] = v["label"]
    zones_doc = await db.app_settings.find_one({"_id": "zones"})
    if zones_doc and "data" in zones_doc:
        for k, v in zones_doc["data"].items():
            if k in ZONES:
                for field in ("start", "end", "max_jobs", "slot_minutes", "buffer_minutes"):
                    if field in v and v[field] is not None:
                        ZONES[k][field] = v[field]
    wholesale_doc = await db.app_settings.find_one({"_id": "wholesale_rates"})
    SPECIAL_WHOLESALE = merge_special_rates((wholesale_doc or {}).get("data") if wholesale_doc else None)

async def save_pricing():
    await db.app_settings.update_one(
        {"_id": "pricing"},
        {"$set": {"data": STANDARD_PRICING, "updated_at": iso(now_utc())}},
        upsert=True,
    )

async def save_zones():
    await db.app_settings.update_one(
        {"_id": "zones"},
        {"$set": {"data": ZONES, "updated_at": iso(now_utc())}},
        upsert=True,
    )

# ---------- Pydantic models ----------
class LoginIn(BaseModel):
    email: EmailStr
    password: str

class TokenOut(BaseModel):
    token: str
    role: str
    name: str
    tech_id: str

class ShopIn(BaseModel):
    name: str
    contact_name: Optional[str] = None
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    address: str
    city: Optional[str] = None
    state: str = "AZ"
    zip: Optional[str] = None
    pricing_tier: Literal["standard", "custom"] = "standard"
    custom_rate_static: Optional[float] = None
    custom_rate_dynamic: Optional[float] = None
    custom_rate_dual: Optional[float] = None
    custom_rate_triple: Optional[float] = None
    custom_rate_tesla: Optional[float] = None
    notes: Optional[str] = None
    terms_signed_by: Optional[str] = None
    address_confirmed: bool = False
    confirmed_address: Optional[str] = None
    acknowledge_duplicate: bool = False
    place_id: Optional[str] = None
    xero_contact_id: Optional[str] = None
    wholesale_schedule: Optional[Literal["auto", "standard", "realfast", "preferred", "custom"]] = None

class ShopUpdate(ShopIn):
    status: Optional[Literal["active", "paused", "inactive", "suspended"]] = None

class AvailabilityIn(BaseModel):
    job_address: str
    date: str  # YYYY-MM-DD

class BookingIn(BaseModel):
    # Older portal screens sent this. It is ignored. The shop comes from the login.
    booking_token: Optional[str] = None
    job_address: str
    scheduled_start: str  # ISO datetime. A window booking still sends the window start.
    arrival_window_id: Optional[str] = None
    customer_last_name: str
    customer_first_name: Optional[str] = Field(default=None, max_length=80)
    notes: Optional[str] = Field(default=None, max_length=4000)
    year: int
    make: str
    model: str
    trim: Optional[str] = None
    vin: Optional[str] = None
    adas_system: Literal["forward_camera", "surround_view", "radar", "multi_camera", "tesla", "other"]
    calibration_type: Literal["static", "dynamic", "dual", "triple", "tesla"]
    notification_phone: Optional[str] = None
    notification_email: Optional[str] = None
    invoice_instead: bool = False
    warranty_of_job_id: Optional[str] = None

class JobEditIn(BaseModel):
    job_address: Optional[str] = None
    customer_first_name: Optional[str] = None
    customer_last_name: Optional[str] = None
    notification_phone: Optional[str] = None
    notification_email: Optional[str] = None
    vehicle_year: Optional[int] = None
    vehicle_make: Optional[str] = None
    vehicle_model: Optional[str] = None
    vehicle_vin: Optional[str] = None
    calibration_type: Optional[Literal["static", "dynamic", "dual", "triple", "tesla"]] = None
    price: Optional[float] = None
    scheduled_start: Optional[str] = None
    zone: Optional[Literal["west", "east"]] = None
    notes: Optional[str] = None
    warranty_of_job_id: Optional[str] = None

class JobStatusUpdate(BaseModel):
    # complete is not a status flip. Completing a job goes through /jobs/{id}/complete,
    # which prices the job, files the invoice, and charges.
    status: Literal["driving", "on_site", "cancelled"]

class JobComplete(BaseModel):
    result: Literal["pass", "fail"]
    notes: Optional[str] = None
    document_name: Optional[str] = "calibration_report.pdf"
    calibration_type: Optional[Literal["static", "dynamic", "dual", "triple", "tesla"]] = None
    pop: Optional[str] = None

class RoutingTechIn(BaseModel):
    name: str
    phone: Optional[str] = None
    home_address: str
    service_radius_miles: Optional[float] = None
    day_start: str = "08:00"
    day_end: str = "19:00"
    slot_minutes: int = 45
    max_jobs: int = 14
    job_duration_minutes: int = 20
    buffer_minutes: int = 15
    same_day_bookings_enabled: bool = True
    same_day_cutoff: str = "13:00"
    same_day_max_extra_drive_minutes: int = 20
    same_day_max_later_finish_minutes: int = 45
    same_day_over_limit: Literal["pending", "hide"] = "pending"

class RoutingTechUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    home_address: Optional[str] = None
    service_radius_miles: Optional[float] = None
    clear_service_radius: bool = False
    day_start: Optional[str] = None
    day_end: Optional[str] = None
    slot_minutes: Optional[int] = None
    max_jobs: Optional[int] = None
    is_active: Optional[bool] = None
    routes_jobs: Optional[bool] = None
    job_duration_minutes: Optional[int] = None
    buffer_minutes: Optional[int] = None
    same_day_bookings_enabled: Optional[bool] = None
    same_day_cutoff: Optional[str] = None
    same_day_max_extra_drive_minutes: Optional[int] = None
    same_day_max_later_finish_minutes: Optional[int] = None
    same_day_over_limit: Optional[Literal["pending", "hide"]] = None

class ReorderIn(BaseModel):
    zone: Optional[Literal["west", "east"]] = None
    technician_id: Optional[str] = None
    date: str  # YYYY-MM-DD
    ordered_job_ids: List[str]

class PricingUpdate(BaseModel):
    static: Optional[float] = None
    dynamic: Optional[float] = None
    dual: Optional[float] = None
    triple: Optional[float] = None
    tesla: Optional[float] = None

class DriveSettingsIn(BaseModel):
    pro_cutoff: Optional[str] = None
    rush_multiplier: Optional[float] = None
    rush_morning_start: Optional[str] = None
    rush_morning_end: Optional[str] = None
    rush_evening_start: Optional[str] = None
    rush_evening_end: Optional[str] = None
    pro_daily_limit: Optional[int] = None
    essentials_daily_limit: Optional[int] = None

class ZoneUpdate(BaseModel):
    start: Optional[str] = None  # "HH:MM"
    end: Optional[str] = None
    max_jobs: Optional[int] = None
    slot_minutes: Optional[int] = None
    buffer_minutes: Optional[int] = None

class RescheduleIn(BaseModel):
    scheduled_start: str  # ISO datetime
    reason: Optional[str] = None

class CancelIn(BaseModel):
    reason: Optional[str] = None

class SkipChargeIn(BaseModel):
    reason: Optional[str] = None

class InviteCreateIn(BaseModel):
    shop_id: str
    recipient_email: EmailStr
    origin: Optional[str] = None  # Frontend passes window.location.origin

class ShopUserRegisterIn(BaseModel):
    invite_token: str
    full_name: str
    password: str
    terms_signature: str
    terms_agreed: bool
    charge_accepted: bool = False
    origin: Optional[str] = None

class ShopUserLoginIn(BaseModel):
    email: EmailStr
    password: str

class ShopRequestIn(BaseModel):
    shop_name: str
    contact_name: str
    mobile: str
    email: str
    address: str
    address_confirmed: bool = False
    confirmed_address: Optional[str] = None
    place_id: Optional[str] = None


class PublicShopIn(BaseModel):
    shop_name: str = Field(max_length=160)
    contact_name: str = Field(max_length=160)
    mobile: str = Field(max_length=32)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    address: str = Field(max_length=300)
    address_confirmed: bool = False
    confirmed_address: Optional[str] = Field(default=None, max_length=300)
    place_id: Optional[str] = Field(default=None, max_length=200)
    terms_signature: str = Field(max_length=160)
    terms_agreed: bool = False
    charge_accepted: bool = False
    second_location: bool = False
    # Ignored. A payment method id is not proof the card was set up for this signup.
    payment_method_id: Optional[str] = Field(default=None, max_length=80)
    setup_intent_id: Optional[str] = Field(default=None, max_length=80)


class SetupIntentCompleteIn(BaseModel):
    setup_intent_id: str = Field(max_length=80)


class ShopFlagIn(BaseModel):
    flagged: bool = True


class ShopSuspendIn(BaseModel):
    suspended: bool = True

class ContactIn(BaseModel):
    shop_name: Optional[str] = None
    name: str
    email: str
    phone: Optional[str] = None
    message: str

class PaymentModeIn(BaseModel):
    mode: Literal["charge_on_completion", "invoice_hold"]

class TripFeeIn(BaseModel):
    reason: Literal["bad_install", "customer_vehicle"]

class OutsideAreaIn(BaseModel):
    enabled: bool = True

class ForgotPasswordIn(BaseModel):
    email: EmailStr

class ResetPasswordIn(BaseModel):
    token: str
    password: str

class PaymentMethodIn(BaseModel):
    setup_intent_id: str = Field(max_length=80)

class AcceptChargeIn(BaseModel):
    accepted: bool = False

# ---------- Auth routes ----------
@api.post("/auth/login", response_model=TokenOut)
async def login(data: LoginIn, request: Request):
    _login_blocked(request, "staff-login", data.email)
    tech = await db.technicians.find_one({"email": data.email.lower()})
    if not tech or not verify_password(data.password, tech.get("password_hash", "")):
        _note_login_failure(request, "staff-login", data.email)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not tech.get("is_active", True):
        raise HTTPException(status_code=403, detail="Account is disabled")
    if tech.get("role") == "contractor":
        raise HTTPException(status_code=403, detail="Contractor accounts are no longer used.")
    token = make_token(tech["id"], tech["role"])
    return TokenOut(token=token, role=tech["role"], name=tech["name"], tech_id=tech["id"])

@api.get("/auth/me")
async def me(tech=Depends(get_current_tech)):
    return public_staff(tech)

# ---------- Reference data ----------
@api.get("/reference/zones")
async def get_zones():
    return list(ZONES.values())

@api.get("/reference/pricing")
async def get_pricing():
    return [{"calibration_type": k, **v} for k, v in STANDARD_PRICING.items()]

# ---------- Geocoding (mock) ----------
@api.post("/geocode")
async def geocode(payload: dict, request: Request):
    _attempt_limited(
        request, "geocode", GEOCODE_ATTEMPT_LIMIT, GEOCODE_WINDOW_SECONDS, GEOCODE_LIMIT_MESSAGE,
    )
    addr = payload.get("address", "")
    try:
        geo = await geocode_address(addr)
    except AddressNotFound as exc:
        raise HTTPException(400, str(exc))
    refusal = pin_refusal(geo)
    if refusal:
        raise HTTPException(400, refusal)
    zone = detect_zone(geo["lng"]) if geo["in_metro"] else None
    return {**geo, "zone": zone}


def _regeocode_counts(result: dict) -> dict:
    return {k: result[k] for k in ("updated", "unchanged", "skipped", "failed")}


@api.post("/admin/regeocode")
async def admin_regeocode(date: Optional[str] = None, tech=Depends(require_owner)):
    """Re-geocode stored pins.

    Omit `date` to refresh every shop and every job. Pass `date=YYYY-MM-DD` to
    refresh only jobs scheduled on that America/Phoenix day (shops are skipped).
    Writes coordinates and zone. Does not change status and does not send SMS or email.
    A Google failure leaves that record unchanged (`failed`). No key uses the mock.
    """
    try:
        scope = regeocode_scope(date)
    except ValueError:
        raise HTTPException(400, "Invalid date. Use YYYY-MM-DD.")

    shop_result = None
    if scope["shops"]:
        shops = await db.shops.find({}, {"_id": 0}).to_list(5000)
        shop_result = await regeocode_records(
            shops, geocode_for_regeocode, "lat", "lng", "address", zone_for_geocode,
        )
    if scope["jobs"] == "all":
        jobs = await db.jobs.find({}, {"_id": 0}).to_list(20000)
    else:
        jobs = await db.jobs.find(jobs_on_phoenix_day(scope["day"]), {"_id": 0}).to_list(20000)
    job_result = await regeocode_records(
        jobs, geocode_for_regeocode, "job_lat", "job_lng", "job_address", zone_for_geocode,
    )

    stamp = iso(now_utc())
    if shop_result:
        for change in shop_result["changes"]:
            await db.shops.update_one(
                {"id": change["id"]}, {"$set": location_set(change["set"], stamp)},
            )
    for change in job_result["changes"]:
        await db.jobs.update_one(
            {"id": change["id"]}, {"$set": location_set(change["set"], stamp)},
        )
    return {
        "date": scope["day"].isoformat() if scope["day"] else None,
        "shops": _regeocode_counts(shop_result) if shop_result else None,
        "jobs": _regeocode_counts(job_result),
    }

# ---------- Shops ----------
@api.get("/shops")
async def list_shops(tech=Depends(require_owner)):
    """Every shop. No status, archived, or owner filter, and no server-side sort."""
    shops = await owner_documents(db.shops, limit=1000, sort_key="name")
    logger.info("[SHOPS] owner list %s", len(shops))
    return [_owner_shop_row(shop) for shop in shops]

async def _duplicate_lists():
    shops = await db.shops.find({}, {"_id": 0, "id": 1, "name": 1, "contact_email": 1}).to_list(5000)
    users_col = getattr(db, "shop_users", None)
    users = []
    if users_col is not None:
        users = await users_col.find({}, {"_id": 0, "shop_id": 1, "email": 1}).to_list(5000)
    return shops, users


async def _checked_shop_address(
    address: str, confirmed: bool, confirmed_address: Optional[str], place_id: Optional[str] = None,
) -> dict:
    try:
        geo = await geocode_address(address)
    except AddressNotFound as exc:
        raise HTTPException(400, str(exc))
    _refuse_unusable_pin(geo)
    problem = address_problem(geo)
    if problem:
        raise HTTPException(400, problem)
    if address_needs_confirmation(
        place_id=place_id, confirmed=confirmed, confirmed_address=confirmed_address, geo=geo,
    ):
        raise HTTPException(status_code=409, detail={
            "code": "needs_confirmation",
            "message": "Confirm the address we found before saving.",
            "formatted_address": geo.get("formatted_address"),
            "lat": geo.get("lat"),
            "lng": geo.get("lng"),
            "in_metro": True,
            "zone": detect_zone(geo["lng"]),
        })
    return geo


def _raise_if_duplicates(name, email, shops, users, acknowledge: bool, ignore_shop_id=None):
    dupes = duplicate_fields(name, email, shops, users, ignore_shop_id=ignore_shop_id)
    if dupes and not acknowledge:
        label = " and ".join(dupes)
        raise HTTPException(status_code=409, detail={
            "code": "duplicate",
            "duplicates": dupes,
            "message": f"A shop with this {label} is already on file. Save anyway only if that is intentional.",
        })


def _shop_document(data: ShopIn, geo: dict) -> dict:
    payload = data.model_dump()
    payload.pop("address_confirmed", None)
    payload.pop("confirmed_address", None)
    payload.pop("acknowledge_duplicate", None)
    payload.pop("terms_signed_by", None)
    payload["name"] = data.name.strip()
    payload["contact_phone"] = normalize_phone(data.contact_phone)
    payload["contact_email"] = canonical_email(data.contact_email)
    payload["address"] = geo.get("formatted_address") or data.address.strip()
    payload["formatted_address"] = geo.get("formatted_address")
    return {
        "id": gen_id(),
        **payload,
        "lat": geo["lat"], "lng": geo["lng"],
        "geocode_source": geo.get("source") or ("google" if google_maps_enabled() else "mock"),
        "zone": detect_zone(geo["lng"]),
        "booking_link_token": secrets.token_hex(16),
        "terms_signed_at": None,
        "terms_signed_by": None,
        "requires_billing_setup": True,
        "status": "active",
        "created_at": iso(now_utc()),
        "updated_at": iso(now_utc()),
    }


@api.post("/shops")
async def create_shop(data: ShopIn, tech=Depends(require_owner)):
    geo = await _checked_shop_address(
        data.address, data.address_confirmed, data.confirmed_address, data.place_id,
    )
    errors = shop_contact_errors(
        name=data.name, phone=data.contact_phone, email=data.contact_email, address=data.address,
    )
    if errors:
        raise HTTPException(400, errors)
    shops, users = await _duplicate_lists()
    _raise_if_duplicates(data.name, data.contact_email, shops, users, data.acknowledge_duplicate)
    shop = _shop_document(data, geo)
    await db.shops.insert_one(shop.copy())
    return client_shop(shop)

@api.get("/shops/{shop_id}")
async def get_shop(shop_id: str, tech=Depends(require_owner)):
    shop = await db.shops.find_one({"id": shop_id}, {"_id": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    gate = await _booking_gate_for_shop(shop)
    user = await _billing_user_for(shop.get("id"))
    shown = client_shop({
        **shop,
        "prices": quoted_prices(shop),
        "booking_open": gate["allowed"],
        "booking_message": gate["message"],
        "rate_label": shop_rate_label(shop),
        "rate_schedule": rate_schedule_name(shop),
    })
    shown["card_on_file"] = card_on_file_facts(shop, user)
    shown["jobs"] = await _owner_shop_jobs(shop_id)
    return shown

@api.put("/shops/{shop_id}")
async def update_shop(shop_id: str, data: ShopUpdate, tech=Depends(require_owner)):
    shop = await db.shops.find_one({"id": shop_id})
    if not shop:
        raise HTTPException(404, "Shop not found")
    update = data.model_dump(exclude_unset=True)
    for flag in ("address_confirmed", "confirmed_address", "acknowledge_duplicate", "terms_signed_by"):
        update.pop(flag, None)
    if "contact_phone" in update:
        phone = normalize_phone(update.get("contact_phone"))
        if not phone:
            raise HTTPException(400, "Enter a 10-digit mobile number.")
        update["contact_phone"] = phone
    if "contact_email" in update:
        email = canonical_email(update.get("contact_email"))
        if not email:
            raise HTTPException(400, "Enter a valid email.")
        update["contact_email"] = email
    if "xero_contact_id" in update:
        update["xero_contact_id"] = (update.get("xero_contact_id") or "").strip() or None
    if update.get("wholesale_schedule") == "auto":
        update["wholesale_schedule"] = None
    if "address" in update and (update["address"] or "").strip() != (shop.get("address") or "").strip():
        try:
            geo = await geocode_for_regeocode(update["address"])
        except (GoogleMapsError, requests.RequestException, AddressNotFound):
            raise HTTPException(400, ADDRESS_NOT_FOUND)
        _refuse_unusable_pin(geo)
        update["lat"] = geo["lat"]
        update["lng"] = geo["lng"]
        update["formatted_address"] = geo.get("formatted_address") or update["address"]
        update["address"] = update["formatted_address"]
        update["geocode_source"] = geo.get("source") or "google"
        zone = zone_for_geocode(geo)
        if zone:
            update["zone"] = zone
    shops, users = await _duplicate_lists()
    _raise_if_duplicates(
        update.get("name", shop.get("name")),
        update.get("contact_email", shop.get("contact_email")),
        shops, users, data.acknowledge_duplicate, ignore_shop_id=shop_id,
    )
    update["updated_at"] = iso(now_utc())
    await db.shops.update_one({"id": shop_id}, {"$set": update})
    fresh = await db.shops.find_one({"id": shop_id}, {"_id": 0})
    return client_shop(fresh)

@api.post("/shops/{shop_id}/regenerate-link")
async def regenerate_link(shop_id: str, tech=Depends(require_owner)):
    token = secrets.token_hex(16)
    await db.shops.update_one({"id": shop_id}, {"$set": {"booking_link_token": token, "updated_at": iso(now_utc())}})
    return {"booking_link_token": token}

# ---------- Booking (portal login, or the owner booking for a shop) ----------
async def _booking_gate_for_shop(shop: dict) -> dict:
    user = await _billing_user_for(shop.get("id"))
    return booking_gate(shop, user)


def shop_rate_label(shop: dict | None) -> str:
    """The wholesale card and headline rates this shop is billed on."""
    standard = {key: float(value["price"]) for key, value in STANDARD_PRICING.items()}
    return rate_card_label(shop or {}, standard, SPECIAL_WHOLESALE)


def _owner_shop_row(shop: dict) -> dict:
    shown = client_shop(shop)
    shown["rate_label"] = shop_rate_label(shop)
    shown["rate_schedule"] = rate_schedule_name(shop)
    return shown


_OPEN_SHOP_JOBS = {"booked", "requested", "driving", "on_site", "dispatched_to_contractor"}
_STATUS_LABELS = {
    "requested": "Pending approval",
    "booked": "Booked",
    "driving": "Driving",
    "on_site": "On site",
    "complete": "Complete",
    "cancelled": "Cancelled",
    "declined": "Declined",
}


def owner_status_label(status) -> str:
    text = str(status or "")
    return _STATUS_LABELS.get(text, text.replace("_", " "))


def _job_instant(value):
    """UTC instant for a stored start. Strings and datetimes both count.

    A space instead of 'T' is still an ISO instant. Naive values are UTC,
    matching the rest of the backend.
    """
    if isinstance(value, datetime):
        parsed = value
    elif not value:
        return None
    else:
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _on_business_day(value, day: date) -> bool:
    instant = _job_instant(value)
    return bool(instant) and in_business_day(instant, day)


def _owner_job_summary(job: dict) -> dict:
    start = job.get("scheduled_start")
    instant = _job_instant(start)
    status = job.get("status") or ""
    return {
        "id": job.get("id"),
        "scheduled_start": start,
        "board_date": business_date(instant).isoformat() if instant else None,
        "status": status,
        "status_label": owner_status_label(status),
        "vehicle": _vehicle_line(job),
        "price": job.get("price"),
        "calibration_label": job.get("calibration_label") or "",
    }


async def _owner_shop_jobs(shop_id: str) -> dict:
    """Upcoming open jobs, then other jobs for this shop, newest recent first."""
    empty = {"upcoming": [], "recent": []}
    jobs_store = getattr(db, "jobs", None)
    if jobs_store is None or not shop_id:
        return empty
    rows = await owner_documents(
        jobs_store, query={"shop_id": shop_id}, limit=500,
        sort_key="scheduled_start", reverse=True,
    )
    today_start, _today_end = business_day_bounds(business_date())
    upcoming = []
    recent = []
    for job in rows:
        instant = _job_instant(job.get("scheduled_start"))
        still_ahead = (
            job.get("status") in _OPEN_SHOP_JOBS
            and instant is not None
            and instant >= today_start
        )
        summary = _owner_job_summary(job)
        if still_ahead:
            upcoming.append(summary)
        else:
            recent.append(summary)
    upcoming.sort(key=lambda row: row.get("scheduled_start") or "")
    recent.sort(key=lambda row: row.get("scheduled_start") or "", reverse=True)
    return {"upcoming": upcoming[:40], "recent": recent[:20]}


def shop_price_for(shop: dict, cal_type: str) -> float:
    """This shop's wholesale rate for the calibration. The $30 trip fee is not included.

    auto follows the shop name (Real Fast, Preferred, custom, otherwise standard).
    An explicit wholesale_schedule of standard, realfast, preferred, or custom wins.
    A public signup or shop request does not inherit Real Fast or Preferred by name.
    """
    standard = {key: float(value["price"]) for key, value in STANDARD_PRICING.items()}
    try:
        return wholesale_amount(shop, cal_type, standard, SPECIAL_WHOLESALE)
    except ValueError:
        return float(STANDARD_PRICING[cal_type]["price"])


def quoted_prices(shop: dict | None) -> dict:
    """The rates a booking screen should show for this shop."""
    return {key: shop_price_for(shop or {}, key) for key in STANDARD_PRICING}

def parse_time_str(t: str) -> time:
    h, m = t.split(":")
    return time(int(h), int(m))

def _round_up_quarter_hour(moment: datetime) -> datetime:
    minute = (moment.minute // 15) * 15
    if moment.minute % 15 != 0 or moment.second > 0 or moment.microsecond > 0:
        minute += 15
    if minute >= 60:
        return moment.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return moment.replace(minute=minute, second=0, microsecond=0)


async def load_routing_techs():
    """Active owners and hired technicians with a home base. Contractors are excluded."""
    people = await db.technicians.find({}, {"_id": 0, "password_hash": 0}).to_list(100)
    return [person for person in people if is_routing_tech(person)]


async def _assigned_tech(lat: float, lng: float):
    chosen = assign_technician(await load_routing_techs(), lat, lng)
    if chosen:
        return chosen
    return await db.technicians.find_one({"role": "owner"}, {"_id": 0, "password_hash": 0})


def _tech_home(tech: dict | None) -> tuple:
    if tech and tech.get("home_lat") is not None and tech.get("home_lng") is not None:
        return (tech["home_lat"], tech["home_lng"])
    return (CALEB_HOME["lat"], CALEB_HOME["lng"])


async def _drive_lookup(queries: list, *, mode: str, same_day: bool, home, appointment_day: date, settings: dict):
    """Minutes for the collapsed legs. Essentials results pick up the rush multiplier per departure."""
    unique = collapse_queries(queries, mode=mode, same_day=same_day, home=home)
    sem = asyncio.Semaphore(8)

    async def one(item):
        origin, dest, depart, signature = item
        async with sem:
            if (origin[0], origin[1]) == (dest[0], dest[1]):
                return signature, 0
            dm = await get_drive_time(
                origin[0], origin[1], dest[0], dest[1],
                depart_at=depart, mode=mode, appointment_day=appointment_day, settings=settings,
            )
            minutes = dm["duration_minutes"]
            # get_drive_time already applies rush for Essentials. Store the raw-to-caller number
            # for Pro, and the unmultiplied API minutes are not available. Re-apply would double.
            # For Essentials the table holds the multiplied value of the prefetch departure.
            # Lookups at a different rush band recompute below from a stored base when present.
            return signature, minutes

    rows = await asyncio.gather(*(one(item) for item in unique)) if unique else []
    table = dict(rows)

    def drive(origin, dest, depart=None):
        if not origin or not dest or origin[0] is None or dest[0] is None:
            return 0
        if (origin[0], origin[1]) == (dest[0], dest[1]):
            return 0
        signature = leg_signature(origin, dest, depart, mode=mode, same_day=same_day, home=home)
        if signature not in table:
            estimate = mock_distance_matrix(origin[0], origin[1], dest[0], dest[1])["duration_minutes"]
            if mode == ESSENTIALS:
                return apply_rush(estimate, depart, settings)
            return estimate
        got = table[signature]
        if mode != ESSENTIALS:
            return got
        # Prefetch stored the rushed minutes for its own departure. Scale back to the
        # base, then apply the rush factor for the departure the slot actually uses.
        base_depart = None
        for origin_q, dest_q, depart_q, sig in unique:
            if sig == signature:
                base_depart = depart_q
                break
        base_factor = apply_rush(100, base_depart, settings) / 100 if base_depart is not None else 1
        raw = got / base_factor if base_factor else got
        return apply_rush(int(round(raw)), depart, settings)

    return drive


async def _route_jobs(tech_id: str, day: date, ignore_job_id: str | None = None):
    day_start, day_end = business_day_bounds(day)
    found = await db.jobs.find({
        "technician_id": tech_id,
        "scheduled_start": {"$gte": iso(day_start), "$lt": iso(day_end)},
        "status": {"$nin": ["cancelled", "declined"]},
    }, {"_id": 0}).to_list(200)
    if ignore_job_id:
        found = [job for job in found if job.get("id") != ignore_job_id]
    return found


def _live_anchor(tech: dict | None, now: datetime):
    """Where the technician is, when a fresh live position is stored. Not a saved job."""
    if not tech or tech.get("live_lat") is None or tech.get("live_lng") is None or not tech.get("live_at"):
        return None
    try:
        seen = datetime.fromisoformat(str(tech["live_at"]).replace("Z", "+00:00"))
    except ValueError:
        return None
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    if abs((now - seen.astimezone(timezone.utc)).total_seconds()) > 45 * 60:
        return None
    return {
        "id": f"live-{tech.get('id')}",
        "job_lat": tech["live_lat"],
        "job_lng": tech["live_lng"],
        "scheduled_start": iso(now),
        "scheduled_end": iso(now),
        "duration_minutes": 0,
        "status": "booked",
    }


def _clocks_for(day: date, schedule: dict, now: datetime, kind: str) -> dict:
    """Public grid, leave-home time, and the early-arrival waiver.

    Advance days offer 6:00 AM–5:00 PM. Leaving home for a normal first stop
    is still the technician's day start (default 8:00). Arrivals before 8:00
    skip that wait. Same-day offers start at the next grid time from now, and
    the drive leaves from now once the normal day has started.
    """
    early_start, offer_end = zone_window(day, time(6, 0), time(17, 0))
    auto_at, _ignored = zone_window(day, time(8, 0), time(17, 0))
    home_leave, _end = zone_window(day, parse_time_str(schedule["day_start"]), time(17, 0))
    if kind == "same_day":
        grid_start = max(early_start, round_up(now))
        if now > home_leave:
            home_leave = now
        # Same-day first stops before 8:00 still skip the home-drive check.
        waive = auto_at
        home_floor = None
    else:
        grid_start = early_start
        waive = None
        # Future day: the technician may leave home at 6:00 AM. A first stop
        # is legal when arrival minus the drive is still at or after 6:00.
        home_floor = early_start
    return {
        "grid_start": grid_start,
        "day_start": home_leave,
        "offer_end": offer_end,
        "earliest_public": early_start,
        "waive_home_drive_before": waive,
        "earliest_home_departure": home_floor,
        "home_ready": home_leave,
    }


async def load_days_off() -> list:
    store = getattr(db, "days_off", None)
    if store is None:
        return []
    try:
        return await store.find({}, {"_id": 0}).to_list(500)
    except Exception as exc:
        logger.warning("days off unreadable: %s", exc)
        return []


def _dates_between(start: date, end: date) -> list:
    days = []
    cursor = start
    while cursor <= end:
        days.append(cursor)
        cursor += timedelta(days=1)
    return days


async def flag_jobs_on_dates(days: list, label: str) -> list:
    """Mark jobs already booked on a newly closed day. Does not cancel them."""
    jobs_store = getattr(db, "jobs", None)
    if jobs_store is None or not days:
        return []
    found = []
    for day in days:
        start, end = business_day_bounds(day)
        try:
            rows = await jobs_store.find({
                "scheduled_start": {"$gte": iso(start), "$lt": iso(end)},
                "status": {"$nin": ["cancelled", "declined", "complete"]},
            }, {"_id": 0}).to_list(500)
        except Exception as exc:
            logger.warning("could not list jobs for %s: %s", day, exc)
            continue
        for job in jobs_to_flag(rows, {day}):
            await jobs_store.update_one({"id": job["id"]}, {"$set": {
                "day_off_conflict": True,
                "day_off_label": label,
                "updated_at": iso(now_utc()),
            }})
            found.append(job)
    return found


async def clear_day_off_flags(days: list) -> None:
    """Drop the flag once every closure covering that Phoenix day is open again."""
    jobs_store = getattr(db, "jobs", None)
    if jobs_store is None:
        return
    records = await load_days_off()
    for day in days:
        if closure_message(day, records):
            continue
        start, end = business_day_bounds(day)
        try:
            rows = await jobs_store.find({
                "scheduled_start": {"$gte": iso(start), "$lt": iso(end)},
                "day_off_conflict": True,
            }, {"_id": 0}).to_list(500)
        except Exception as exc:
            logger.warning("could not clear day-off flags for %s: %s", day, exc)
            continue
        for job in rows:
            await jobs_store.update_one({"id": job["id"]}, {"$set": {
                "day_off_conflict": False,
                "day_off_label": None,
                "updated_at": iso(now_utc()),
            }})


async def ensure_holidays() -> None:
    """Insert this year and next year's holidays the first time we see each one.

    An existing row keeps the owner's blocked flag. A new closed holiday flags
    jobs already on that date and does not cancel them.
    """
    store = getattr(db, "days_off", None)
    if store is None:
        return
    year = business_date().year
    for row in holiday_records(year) + holiday_records(year + 1):
        try:
            existing = await store.find_one({"key": row["key"]})
        except Exception as exc:
            logger.warning("days off unreadable: %s", exc)
            return
        if existing:
            continue
        await store.insert_one(dict(row))
        await flag_jobs_on_dates([date.fromisoformat(row["start"])], row["label"])


async def closed_day_message(day: date) -> str | None:
    """Sunday, a blocked holiday, or a vacation. None when the day can be booked."""
    if day.weekday() == 6:
        return "No availability on Sundays."
    await ensure_holidays()
    return closure_message(day, await load_days_off())


def _window_label(job: dict) -> str:
    return str(job.get("arrival_window_label") or "").strip()


def _around_clock(job: dict) -> str:
    """Phoenix clock of the guessed arrival. Empty when the job has no time."""
    raw = job.get("estimated_arrival") or job.get("scheduled_start")
    if not raw:
        return ""
    return phoenix_clock(_job_when({"scheduled_start": raw}))


def _shop_when_label(job: dict) -> str | None:
    """Booked window plus the guessed arrival. Exact jobs stay a clock."""
    label = _window_label(job)
    if not label:
        return None
    clock = _around_clock(job)
    if clock:
        return f"{label} (around {clock})"
    return label


def _owner_when_label(job: dict) -> str | None:
    """The window the shop booked. The owner does not get only the guessed minute."""
    return _window_label(job) or None


def _job_when(job: dict) -> datetime:
    raw = str(job.get("scheduled_start") or "")
    try:
        instant = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return now_utc()
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant


def _vehicle_line(job: dict) -> str:
    return " ".join(
        str(job.get(key) or "").strip()
        for key in ("vehicle_year", "vehicle_make", "vehicle_model")
    ).strip()


def _shop_email(job: dict | None, shop: dict | None) -> str | None:
    for value in (
        (job or {}).get("notification_email"),
        (shop or {}).get("contact_email"),
    ):
        if value and "@" in str(value):
            return str(value).strip()
    return None


async def _hold_booking_message(message: dict, audience: str) -> dict:
    """Save a shop or owner email that must not be sent. Does not call Resend."""
    doc = {
        "id": gen_id(),
        "to": message["to"],
        "subject": message["subject"],
        "body": message.get("html") or "",
        "created_at": iso(now_utc()),
        "audience": audience,
        "kind": message.get("kind") or "transactional",
        "reply_to": message.get("reply_to"),
        "delivered": False,
    }
    store = getattr(db, "email_outbox", None)
    if store is not None:
        try:
            await store.insert_one(dict(doc))
        except Exception as exc:
            logger.warning("email outbox write failed: %s", exc)
    else:
        logger.info("[EMAIL HELD → %s] %s", message["to"], message["subject"])
    return doc


async def _send_booking_message(message: dict | None, audience: str = "shop"):
    """Send or hold one booking email.

    audience is 'shop' or 'owner'. Shop mail is held while SHOP_EMAILS_ENABLED
    is false, and that path never calls send_email or Resend.
    """
    if not message or not (message.get("to") or "").strip():
        return None
    if mail_route(audience, message.get("kind"), message.get("to")) == "hold":
        return await _hold_booking_message(message, audience)
    return await send_email(
        message["to"], message["subject"], message["html"],
        kind=message.get("kind") or "transactional",
        meta=message.get("meta"),
        reply_to=message.get("reply_to"),
    )


async def deliver_shop_email(to, subject, html, kind="transactional", meta=None, reply_to=None):
    """Shop-audience mail. Held in the outbox while SHOP_EMAILS_ENABLED is off."""
    return await _send_booking_message({
        "to": to,
        "subject": subject,
        "html": html,
        "kind": kind,
        "meta": meta,
        "reply_to": reply_to,
    }, "shop")


def _portal_job_url(job_id: str) -> str:
    if not job_id:
        return ""
    try:
        return app_link(FRONTEND_URL, f"/portal/jobs/{job_id}")
    except ValueError:
        return f"/portal/jobs/{job_id}"


async def email_shop_confirmation(job: dict, shop: dict | None):
    """One confirmation that we have the job. A second call for the same job does not send."""
    job_id = str(job.get("id") or "")
    if await _confirmation_already_sent(job_id):
        return None
    promise_start = job.get("arrival_window_start") or job.get("scheduled_start")
    promise_end = job.get("arrival_window_end") or job.get("scheduled_end")
    message = booking_confirmation_email(
        to=_shop_email(job, shop) or "",
        reply_to=SEED_OWNER_EMAIL,
        when=_job_when({"scheduled_start": promise_start}),
        window_end=promise_end,
        vehicle=_vehicle_line(job),
        address=job.get("job_address") or "",
        calibration=job.get("calibration_label") or job.get("calibration_type") or "",
        price=job.get("price") or 0,
        reference=job_id[:8].upper(),
        portal_url=_portal_job_url(job_id),
    )
    message["meta"] = {"job_id": job.get("id")}
    result = await _send_booking_message(message, audience="shop")
    if result is not None and job_id:
        await _mark_confirmation_sent(job_id)
    return result


async def _confirmation_already_sent(job_id: str) -> bool:
    jobs = getattr(db, "jobs", None)
    if jobs is None or not job_id:
        return False
    try:
        row = await jobs.find_one({"id": job_id}, {"_id": 0, "booking_confirmation_sent_at": 1})
    except Exception as exc:
        logger.warning("booking confirmation lookup failed: %s", exc)
        return False
    return bool(row and row.get("booking_confirmation_sent_at"))


async def _mark_confirmation_sent(job_id: str) -> None:
    jobs = getattr(db, "jobs", None)
    if jobs is None or not job_id:
        return
    try:
        await jobs.update_one(
            {"id": job_id},
            {"$set": {"booking_confirmation_sent_at": iso(now_utc())}},
        )
    except Exception as exc:
        logger.warning("booking confirmation marker failed: %s", exc)


async def _issue_owner_link(job_id: str, action: str) -> dict:
    minted = mint_owner_link(secret=JWT_SECRET, job_id=job_id, action=action, now=now_utc())
    store = getattr(db, "owner_action_tokens", None)
    if store is not None:
        try:
            await store.insert_one(dict(minted["record"]))
        except Exception as exc:
            logger.warning("owner link not stored: %s", exc)
    return minted


async def email_owner_alert(job: dict, shop: dict | None, pending: bool, same_day: bool):
    approve = await _issue_owner_link(job["id"], "approve")
    decline = await _issue_owner_link(job["id"], "decline")
    message = owner_alert_email(
        to=SEED_OWNER_EMAIL,
        reply_to=SEED_OWNER_EMAIL,
        when=_job_when(job),
        shop_name=(shop or {}).get("name") or job.get("shop_name") or "Shop",
        vehicle=_vehicle_line(job),
        address=job.get("job_address") or "",
        calibration=job.get("calibration_label") or "",
        price=job.get("price") or 0,
        pending=pending,
        same_day=same_day,
        approve_url=f"{PUBLIC_SITE_URL}/owner-action/{approve['token']}",
        decline_url=f"{PUBLIC_SITE_URL}/owner-action/{decline['token']}",
        when_label=_owner_when_label(job),
    )
    message["meta"] = {"job_id": job.get("id")}
    return await _send_booking_message(message, audience="owner")


async def email_shop_event(job: dict, shop: dict | None, event: str):
    message = shop_event_email(
        to=_shop_email(job, shop) or "",
        reply_to=SEED_OWNER_EMAIL,
        event=event,
        when=_job_when(job),
        vehicle=_vehicle_line(job),
        address=job.get("job_address") or "",
        calibration=job.get("calibration_label") or "",
        price=job.get("price") or 0,
        when_label=_shop_when_label(job),
    )
    message["meta"] = {"job_id": job.get("id"), "event": event}
    return await _send_booking_message(message, audience="shop")


async def _shop_for_job(job: dict) -> dict | None:
    shops = getattr(db, "shops", None)
    if shops is None or not job.get("shop_id"):
        return None
    try:
        return await shops.find_one({"id": job["shop_id"]}, {"_id": 0})
    except Exception as exc:
        logger.warning("shop lookup failed: %s", exc)
        return None


async def notify_booking_approval(job: dict, event: str) -> None:
    """Email the shop when the owner approves or declines. Does not text.

    Approval sends the same booking confirmation as a portal booking, once.
    Decline still sends the declined note.
    """
    shop = await _shop_for_job(job)
    if event == "approved":
        await email_shop_confirmation(job, shop)
    elif event == "declined":
        await email_shop_event(job, shop, event)
    logger.info(
        "[NOTIFY] booking %s job=%s status=%s kind=%s reason=%s",
        event, job.get("id"), job.get("status"), job.get("booking_kind"), job.get("approval_reason"),
    )


def _too_far_message(extra: int, later: int) -> str:
    return (
        "That time doesn't fit today's route. "
        f"It adds about {extra} minutes of driving and would finish about {later} minutes later."
    )


def _aware_start(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _route_context(tech, day: date, new_point: tuple, jobs: list, now: datetime, duration: int | None = None, slot: datetime | None = None):
    """Drive table and clock window for one address on one technician's day.

    `slot` is set for a book or an edit. Only the legs that touch that arrival
    are fetched. Availability leaves it empty and walks the day, collapsed.
    """
    schedule = tech_schedule(tech)
    kind = request_kind(day, now)
    clocks = _clocks_for(day, schedule, now, kind)
    anchor = _live_anchor(tech, now) if kind == "same_day" else None
    had_route = bool(jobs) or anchor is not None
    planned = list(jobs)
    if anchor:
        planned = planned + [anchor]
    duration = schedule["job_duration_minutes"] if duration is None else int(duration)
    buffer = schedule["buffer_minutes"]
    home = _tech_home(tech)
    settings = await load_drive_settings()
    mode = routing_mode(day, now, settings["pro_cutoff"])
    same_day = kind == "same_day"
    if slot is not None:
        queries = slot_touching_queries(
            start=slot, day_start=clocks["day_start"], home=home, jobs=planned,
            new_point=new_point, duration=duration, buffer=buffer,
            earliest_home_departure=clocks["earliest_home_departure"],
        )
    else:
        queries = annotated_drive_queries(
            day_start=clocks["day_start"], offer_end=clocks["offer_end"], home=home,
            jobs=planned, new_point=new_point, duration=duration, buffer=buffer,
            grid_start=clocks["grid_start"], home_ready=clocks["home_ready"],
            earliest_home_departure=clocks["earliest_home_departure"],
        )
    drive = await _drive_lookup(
        queries, mode=mode, same_day=same_day, home=home,
        appointment_day=day, settings=settings,
    )
    return {
        "schedule": schedule, "kind": kind, "clocks": clocks, "had_route": had_route,
        "jobs": planned, "duration": duration, "buffer": buffer, "drive": drive,
        "home": home, "policy": policy_from_tech(tech), "new_point": new_point,
    }


def _decide_one(ctx: dict, start: datetime, *, allow_outside: bool) -> dict | None:
    """None when the slot must not be offered. Otherwise status and approval fields."""
    start = _aware_start(start)
    clocks = ctx["clocks"]
    message = placement_error(
        start=start, duration=ctx["duration"], buffer=ctx["buffer"],
        day_start=clocks["day_start"], offer_end=clocks["offer_end"], home=ctx["home"],
        jobs=ctx["jobs"], new_point=ctx["new_point"], drive=ctx["drive"],
        allow_after_offer_end=allow_outside,
        earliest_public=clocks["earliest_public"],
        waive_home_drive_before=clocks["waive_home_drive_before"],
        earliest_home_departure=clocks["earliest_home_departure"],
    )
    if message:
        return {"error": message}
    cost = insertion_cost(
        start=start, duration=ctx["duration"], buffer=ctx["buffer"],
        home=ctx["home"], home_ready=clocks["home_ready"], jobs=ctx["jobs"],
        new_point=ctx["new_point"], drive=ctx["drive"],
    )
    had_route = ctx["had_route"] and not cost["empty_route"]
    decision = slot_decision(
        band=arrival_band(start), kind=ctx["kind"], had_route=had_route,
        extra=cost["extra_drive_minutes"], later=cost["later_finish_minutes"],
        policy=ctx["policy"], allow_outside=allow_outside,
    )
    if decision is None:
        return {
            "error": _too_far_message(cost["extra_drive_minutes"], cost["later_finish_minutes"]),
            "hidden": True,
        }
    booking_kind = "addon" if ctx["kind"] == "same_day" else "standard"
    return {
        "error": None,
        "status": decision["status"],
        "requires_approval": decision["requires_approval"],
        "approval_reason": decision["approval_reason"],
        "booking_kind": booking_kind,
        "drive_time_minutes": cost["to_stop_minutes"],
        "extra_drive_minutes": cost["extra_drive_minutes"] if had_route else None,
        "later_finish_minutes": cost["later_finish_minutes"] if had_route else None,
    }


async def compute_available_slots(zone_key: str, day: date, job_lat: float, job_lng: float, tech: dict = None, now: datetime = None):
    """Open arrivals on one technician's route, including gaps between jobs.

    `zone_key` is ignored. East/West no longer has its own clock.
    Returns (slots, message, booking_kind).
    """
    del zone_key
    now = now or now_utc()
    kind = request_kind(day, now)
    policy = policy_from_tech(tech)
    if kind == "same_day":
        closed = same_day_closed_message(now, policy)
        if closed:
            return [], closed, "addon"
    jobs = []
    if tech and tech.get("id"):
        jobs = await _route_jobs(tech["id"], day)
    ctx = await _route_context(tech, day, (job_lat, job_lng), jobs, now)
    raw = candidate_slots(
        day_start=ctx["clocks"]["day_start"], offer_end=ctx["clocks"]["offer_end"],
        home=ctx["home"], jobs=ctx["jobs"], new_point=ctx["new_point"], drive=ctx["drive"],
        duration=ctx["duration"], buffer=ctx["buffer"],
        grid_start=ctx["clocks"]["grid_start"],
        earliest_public=ctx["clocks"]["earliest_public"],
        waive_home_drive_before=ctx["clocks"]["waive_home_drive_before"],
        earliest_home_departure=ctx["clocks"]["earliest_home_departure"],
    )
    slots = []
    hidden = 0
    for slot in raw:
        start = datetime.fromisoformat(slot["start"])
        decided = _decide_one(ctx, start, allow_outside=False)
        if decided.get("error"):
            if decided.get("hidden"):
                hidden += 1
            continue
        label = start.astimezone(BUSINESS_TZ).strftime("%-I:%M %p")
        slots.append({
            "start": slot["start"],
            "end": slot["end"],
            "drive_time_minutes": decided["drive_time_minutes"],
            "label": label,
            "requires_approval": decided["requires_approval"],
        })
    message = None
    if not slots and hidden:
        message = "No times left that fit today's route."
    return slots, message, "addon" if kind == "same_day" else "standard"


def _point_list(*points) -> list:
    cleaned = []
    for point in points:
        if not point or point[0] is None or point[1] is None:
            continue
        cleaned.append((float(point[0]), float(point[1])))
    return cleaned


def _depart_origin(tech, day, now, clocks, kind):
    """When the technician may leave, where that leg starts, and home."""
    home = _tech_home(tech)
    if kind == "same_day":
        depart = now if now > clocks["earliest_public"] else clocks["earliest_public"]
        anchor = _live_anchor(tech, now)
        if anchor is not None:
            return depart, (float(anchor["job_lat"]), float(anchor["job_lng"])), home, anchor
        return depart, home, home, None
    depart = clocks.get("earliest_home_departure") or clocks["day_start"]
    return depart, home, home, None


async def _cached_pair_drive(tech, day, points, depart, now):
    """Minutes for each pair at one departure. Uses the existing cache and budget.

    The solver asks for drive time many times. Every ask uses this same
    departure, so a pair is one cache lookup and not a new Routes call per order.
    """
    home = _tech_home(tech)
    settings = await load_drive_settings()
    mode = routing_mode(day, now, settings["pro_cutoff"])
    same_day = request_kind(day, now) == "same_day"
    drive = await _drive_lookup(
        pair_queries(points, depart), mode=mode, same_day=same_day, home=home,
        appointment_day=day, settings=settings,
    )

    def stable(origin, dest, when=None):
        minutes = drive(origin, dest, depart)
        if when is None:
            return minutes
        return pad_afternoon_minutes(minutes, when)

    return stable


def _window_decision(offer, *, kind, had_route, policy):
    base = offer["base"]
    plan = offer["plan"]
    extra = 0
    later = 0
    if base is not None and had_route:
        extra = max(0, int(plan["drive_minutes"]) - int(base["drive_minutes"]))
        later = max(0, int(round((plan["finish"] - base["finish"]).total_seconds() / 60)))
    decision = slot_decision(
        band="standard", kind=kind, had_route=had_route,
        extra=extra, later=later, policy=policy, allow_outside=False,
    )
    if decision is None:
        return None
    decision["extra_drive_minutes"] = extra if had_route else None
    decision["later_finish_minutes"] = later if had_route else None
    return decision


async def _window_context(tech, day, jobs, new_point, now):
    """Solver inputs for one address. Does not walk the 15-minute grid."""
    now = now or now_utc()
    kind = request_kind(day, now)
    schedule = tech_schedule(tech)
    clocks = _clocks_for(day, schedule, now, "advance" if kind == "past" else kind)
    depart, origin, home, anchor = _depart_origin(tech, day, now, clocks, kind if kind != "past" else "advance")
    solver, prefix = planning_stops(jobs, depart)
    points = _point_list(origin, home, *[stop["point"] for stop in solver], new_point)
    drive = await _cached_pair_drive(tech, day, points, depart, now)
    return {
        "kind": kind,
        "policy": policy_from_tech(tech),
        "schedule": schedule,
        "depart": depart,
        "origin": origin,
        "home": home,
        "anchor": anchor,
        "solver": solver,
        "prefix": prefix,
        "drive": drive,
        "had_route": bool(solver) or anchor is not None,
    }


async def compute_available_windows(day: date, job_lat: float, job_lng: float, tech: dict = None, now: datetime = None):
    """The three shop windows that can still be reached on this day.

    A window is omitted when the new job cannot arrive inside it without
    breaking another job's window or exact time. Returns (windows, message).
    """
    now = now or now_utc()
    kind = request_kind(day, now)
    if kind == "past":
        return [], "That date is in the past."
    policy = policy_from_tech(tech)
    if kind == "same_day":
        closed = same_day_closed_message(now, policy)
        if closed:
            return [], closed
    jobs = []
    if tech and tech.get("id"):
        jobs = await _route_jobs(tech["id"], day)
    ctx = await _window_context(tech, day, jobs, (job_lat, job_lng), now)
    offers = window_offers(
        day=day,
        existing=ctx["solver"],
        new_point=(job_lat, job_lng),
        new_duration=ctx["schedule"]["job_duration_minutes"],
        origin=ctx["origin"],
        drive=ctx["drive"],
        depart_at=ctx["depart"],
        buffer=ctx["schedule"]["buffer_minutes"],
        end_at=ctx["home"],
    )
    rows = []
    for offer in offers:
        decided = _window_decision(
            offer, kind=ctx["kind"], had_route=ctx["had_route"], policy=ctx["policy"],
        )
        if decided is None:
            continue
        rows.append({
            "id": offer["id"],
            "label": offer["label"],
            "start": iso(offer["start"]),
            "end": iso(offer["end"]),
            "estimated_arrival": iso(offer["estimated_arrival"]),
            "requires_approval": decided["requires_approval"],
            "drive_time_minutes": offer["leg_minutes"],
        })
    message = None
    if not rows:
        message = "No arrival windows left that fit that day."
    return rows, message


async def _window_booking_plan(tech, day, spec, new_point, jobs, now, *, skip_same_day_cutoff: bool = False, duration: int | None = None) -> dict:
    """Recheck one chosen window. Raises 400 when it does not fit.

    `skip_same_day_cutoff` is for an edit that keeps the same window. The
    1:00 PM cutoff still blocks a new same-day booking.
    """
    now = now or now_utc()
    kind = request_kind(day, now)
    if kind == "past":
        raise HTTPException(400, "That date is in the past.")
    policy = policy_from_tech(tech)
    if kind == "same_day" and not skip_same_day_cutoff:
        closed = same_day_closed_message(now, policy)
        if closed:
            raise HTTPException(400, closed)
    ctx = await _window_context(tech, day, jobs, new_point, now)
    used = ctx["schedule"]["job_duration_minutes"] if duration is None else int(duration)
    offers = window_offers(
        day=day,
        existing=ctx["solver"],
        new_point=new_point,
        new_duration=used,
        origin=ctx["origin"],
        drive=ctx["drive"],
        depart_at=ctx["depart"],
        buffer=ctx["schedule"]["buffer_minutes"],
        end_at=ctx["home"],
    )
    offer = next((item for item in offers if item["id"] == spec["id"]), None)
    if offer is None:
        raise HTTPException(400, "That arrival window doesn't fit this day's route.")
    decided = _window_decision(
        offer, kind=ctx["kind"], had_route=ctx["had_route"], policy=ctx["policy"],
    )
    if decided is None:
        raise HTTPException(400, "That arrival window doesn't fit this day's route.")
    decided["eta"] = offer["estimated_arrival"]
    decided["duration_minutes"] = used
    decided["booking_kind"] = "addon" if ctx["kind"] == "same_day" else "standard"
    decided["drive_time_minutes"] = offer["leg_minutes"]
    decided["window_start"], decided["window_end"] = window_bounds(day, spec)
    decided["window_label"] = spec["label"]
    return decided


def _iso_value(value):
    if isinstance(value, datetime):
        return iso(value)
    return value


async def _load_day_jobs(day: date) -> list:
    store = getattr(db, "jobs", None)
    if store is None:
        return []
    start, end = business_day_bounds(day)
    try:
        return await store.find({
            "scheduled_start": {"$gte": iso(start), "$lt": iso(end)},
            "status": {"$nin": ["cancelled", "declined"]},
        }, {"_id": 0}).to_list(500)
    except Exception as exc:
        logger.warning("day jobs unreadable: %s", exc)
        return []


# One lock per technician and Phoenix day. Render runs a single instance, so
# this is the booking lock. asyncio.Lock is not reentrant: the holder calls
# _resequence_group, and _resequence_day is the wrapper that acquires it.
_day_locks: dict[tuple[str, str], asyncio.Lock] = {}
_day_locks_guard = asyncio.Lock()


async def _day_lock(tech_id, day: date) -> asyncio.Lock:
    key = (str(tech_id or ""), day.isoformat())
    async with _day_locks_guard:
        lock = _day_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _day_locks[key] = lock
        return lock


_UNSOLVED_RETRY = timedelta(minutes=15)
_unsolved_recent: dict[tuple[str, str, str], datetime] = {}


def _unsolved_is_quiet(tech_id, day: date, fingerprint: str, now: datetime) -> bool:
    """True when this same day already failed less than 15 minutes ago."""
    last = _unsolved_recent.get((str(tech_id or ""), day.isoformat(), fingerprint))
    if last is None:
        return False
    current = _clock_instant(now)
    return current is not None and current - last < _UNSOLVED_RETRY


def _remember_unsolved(tech_id, day: date, fingerprint: str, now: datetime) -> None:
    current = _clock_instant(now)
    if current is None:
        return
    cutoff = current - _UNSOLVED_RETRY
    for key, seen in list(_unsolved_recent.items()):
        if seen < cutoff:
            _unsolved_recent.pop(key, None)
    _unsolved_recent[(str(tech_id or ""), day.isoformat(), fingerprint)] = current


def _note_unsolved_route(tech_id, day: date, stops: int) -> None:
    """The day could not be ordered. Leave the old stamp so a later read retries.

    The note names the technician, the date, and how many stops. It does not
    include a job id or a coordinate. The caller skips this when the same
    fingerprint already failed within 15 minutes.
    """
    logger.warning("[ROUTE] no order for technician %s on %s (%s stops)", tech_id, day.isoformat(), stops)
    schedule_error_alert(prepare_server_alert(
        method="INTERNAL",
        path="/route-plan",
        exc=RuntimeError(f"no order for {day.isoformat()} ({stops} stops)"),
        traceback_text="",
    ))


def _clock_instant(value):
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _arrival_inside_window(job: dict) -> bool:
    if not is_window_job(job):
        return True
    eta = _clock_instant(job.get("estimated_arrival") or job.get("scheduled_start"))
    start = _clock_instant(job.get("arrival_window_start"))
    end = _clock_instant(job.get("arrival_window_end"))
    if eta is None or start is None or end is None:
        return False
    return start <= eta <= end


async def _resequence_group(day: date, tech_id, group: list, now: datetime) -> bool:
    """Order one technician's day. Caller holds that day's lock.

    False means the solver found no order. The jobs keep their previous stamp
    so the next read tries again.
    """
    if not any(is_window_job(job) for job in group):
        return True
    tech = None
    if tech_id:
        tech = await db.technicians.find_one({"id": tech_id}, {"_id": 0, "password_hash": 0})
    if tech is None:
        tech = await db.technicians.find_one({"role": "owner"}, {"_id": 0, "password_hash": 0})
    schedule = tech_schedule(tech)
    kind = request_kind(day, now)
    clocks = _clocks_for(day, schedule, now, kind)
    depart, origin, home, _anchor = _depart_origin(tech, day, now, clocks, kind)
    solver, prefix = planning_stops(group, depart)
    fingerprint = route_fingerprint(group)
    if not plan_is_stale(group, day=day, now=now, fingerprint=fingerprint):
        return True
    if _unsolved_is_quiet(tech_id, day, fingerprint, now):
        return False
    points = _point_list(origin, home, *[stop["point"] for stop in solver])
    drive = await _cached_pair_drive(tech, day, points, depart, now)
    plan = sequence_stops(
        solver, origin=origin, drive=drive, depart_at=depart,
        buffer=schedule["buffer_minutes"], end_at=home,
    )
    if plan is None:
        _remember_unsolved(tech_id, day, fingerprint, now)
        _note_unsolved_route(tech_id, day, len(solver))
        return False
    stamp = iso(now)
    assignments = sequence_assignments(group, solver, prefix, plan)
    seen = set()
    for row in assignments:
        seen.add(row["id"])
        fields = {key: _iso_value(value) for key, value in row["fields"].items()}
        fields["route_fingerprint"] = fingerprint
        fields["route_plan_at"] = stamp
        job = row["job"]
        changed = {key: value for key, value in fields.items() if job.get(key) != value}
        if not changed:
            continue
        await db.jobs.update_one({"id": row["id"]}, {"$set": changed})
        job.update(changed)
    for job in group:
        job_id = str(job.get("id"))
        if job_id in seen:
            continue
        if job.get("route_fingerprint") == fingerprint and job.get("route_plan_at") == stamp:
            continue
        fields = {"route_fingerprint": fingerprint, "route_plan_at": stamp}
        await db.jobs.update_one({"id": job_id}, {"$set": fields})
        job.update(fields)
    return True


async def _resequence_day(day: date, jobs: list, now: datetime = None) -> list:
    """Order window jobs for the day. Exact clocks are left where they are.

    Runs when a job is added and again the night before and the morning of,
    once each. Drive times come from the pair cache, under the existing budget.
    """
    now = now or now_utc()
    if not any(is_window_job(job) and job.get("status") not in ("cancelled", "declined") for job in jobs):
        return jobs
    if request_kind(day, now) == "past":
        return jobs
    groups = {}
    for job in jobs:
        if job.get("status") in ("cancelled", "declined"):
            continue
        groups.setdefault(job.get("technician_id"), []).append(job)
    for tech_id, group in groups.items():
        lock = await _day_lock(tech_id, day)
        async with lock:
            await _resequence_group(day, tech_id, group, now)
    return jobs


async def _arrival_plan(tech, day, start: datetime, new_point: tuple, jobs: list, *, allow_outside: bool, now: datetime = None, duration: int | None = None, skip_same_day_cutoff: bool = False) -> dict:
    """Server-side recheck for a book or an edit. Raises 400 when the time does not fit.

    `skip_same_day_cutoff` is for a shop edit that keeps the same arrival.
    The 1:00 PM cutoff still blocks a new or moved same-day time.
    """
    now = now or now_utc()
    start = _aware_start(start)
    kind = request_kind(day, now)
    if kind == "past" and not allow_outside:
        raise HTTPException(400, "That date is in the past.")
    if kind == "same_day" and not allow_outside and not skip_same_day_cutoff:
        closed = same_day_closed_message(now, policy_from_tech(tech))
        if closed:
            raise HTTPException(400, closed)
    ctx = await _route_context(tech, day, new_point, jobs, now, duration=duration, slot=start)
    decided = _decide_one(ctx, start, allow_outside=allow_outside)
    if decided.get("error"):
        raise HTTPException(400, decided["error"])
    decided["duration_minutes"] = ctx["duration"]
    return decided

async def _pin_for_job(shop: dict, address: str) -> dict:
    """Reuse the shop's signup pin when the job is still at that address."""
    saved = reused_shop_pin(shop, address)
    if saved and not pin_refusal(saved):
        return saved
    try:
        return await geocode_address(address)
    except AddressNotFound as exc:
        raise HTTPException(400, str(exc))


async def _availability_for_shop(shop: dict | None, query: AvailabilityIn, offer: str = "slots"):
    if not shop:
        raise HTTPException(404, "Shop not found")
    if shop.get("status") == "suspended":
        return {"zone": None, "in_metro": True, "slots": [], "booking_open": False,
                "message": "This shop is suspended and cannot book."}
    if shop.get("status") != "active":
        raise HTTPException(400, "Your shop is not active")
    gate = await _booking_gate_for_shop(shop)
    if not gate["allowed"]:
        return {"zone": None, "in_metro": True, "slots": [], "booking_open": False,
                "message": gate["message"]}
    geo = await _pin_for_job(shop, query.job_address)
    if not geo["in_metro"] or pin_refusal(geo):
        return {"zone": None, "in_metro": False, "slots": [],
                "message": OUTSIDE_VALLEY}
    zone = detect_zone(geo["lng"])
    # Parse date
    try:
        day = datetime.strptime(query.date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "Invalid date")
    # Validate: not Sunday, not a day off, not past, not > 21 days out.
    # "Today" is the Phoenix date.
    now = now_utc()
    today = business_date(now)
    closed = await closed_day_message(day)
    if closed:
        return {"zone": zone, "in_metro": True, "slots": [], "message": closed}
    if day < today:
        return {"zone": zone, "in_metro": True, "slots": [], "message": "That date is in the past."}
    if (day - today).days > 21:
        return {"zone": zone, "in_metro": True, "slots": [], "message": "Bookings are only available 21 days out."}
    # One technician covers every in-valley address. Extra technicians split by home base.
    # Today uses the stricter same-day limits. A later date stays on the advance rules.
    tech = await _assigned_tech(geo["lat"], geo["lng"])
    if offer == "windows":
        windows, window_message = await compute_available_windows(
            day, geo["lat"], geo["lng"], tech=tech, now=now,
        )
        # The previous app shell reads `slots`. A shop that still has that
        # shell cached (the field-app service worker) gets the old list too.
        slots, slot_message, _kind = await compute_available_slots(
            zone, day, geo["lat"], geo["lng"], tech=tech, now=now,
        )
        payload = {
            "zone": zone, "in_metro": True, "slots": slots, "windows": windows,
            "job_lat": geo["lat"], "job_lng": geo["lng"],
            "technician_id": tech.get("id") if tech else None,
            "technician_name": tech.get("name") if tech else None,
        }
        if not windows and window_message:
            payload["message"] = window_message
        elif not slots and slot_message:
            payload["message"] = slot_message
        return payload
    slots, closed_message, _kind = await compute_available_slots(
        zone, day, geo["lat"], geo["lng"], tech=tech, now=now,
    )
    payload = {
        "zone": zone, "in_metro": True, "slots": slots,
        "job_lat": geo["lat"], "job_lng": geo["lng"],
        "technician_id": tech.get("id") if tech else None,
        "technician_name": tech.get("name") if tech else None,
    }
    if not slots and closed_message:
        payload["message"] = closed_message
    return payload

async def _withdraw_unplaced_job(job_id: str, vehicle_id: str | None) -> None:
    """The day no longer has room. The job is removed so it cannot overlap."""
    logger.warning("[ROUTE] booking %s did not fit after the day was ordered; it was removed", job_id)
    jobs = db.jobs
    if hasattr(jobs, "delete_one"):
        await jobs.delete_one({"id": job_id})
    else:
        await jobs.update_one({"id": job_id}, {"$set": {"status": "cancelled"}})
    vehicles = getattr(db, "vehicles", None)
    if vehicles is not None and vehicle_id and hasattr(vehicles, "delete_one"):
        await vehicles.delete_one({"id": vehicle_id})


async def _book_job(shop: dict | None, data: BookingIn):
    """Create a job for this shop. The caller has already proved who they are."""
    try:
        data.notification_phone = normalize_us_phone(data.notification_phone)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not shop:
        raise HTTPException(404, "Shop not found")
    if shop.get("status") == "suspended":
        raise HTTPException(403, "This shop is suspended and cannot book.")
    if shop.get("status") != "active":
        raise HTTPException(400, "Your shop is not active")
    gate = await _booking_gate_for_shop(shop)
    if not gate["allowed"]:
        raise HTTPException(403, gate["message"])
    warranty_link = (data.warranty_of_job_id or "").strip()
    warranty_original = None
    if warranty_link:
        warranty_original = await db.jobs.find_one({"id": warranty_link}, {"_id": 0})
        try:
            validate_original(warranty_original, shop["id"])
        except WarrantyError as exc:
            raise HTTPException(400, exc.message) from exc
    geo = await _pin_for_job(shop, data.job_address)
    if not geo["in_metro"] or pin_refusal(geo):
        raise HTTPException(400, OUTSIDE_VALLEY)
    zone = detect_zone(geo["lng"])
    # Parse start
    try:
        start_dt = datetime.fromisoformat(data.scheduled_start.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "Invalid scheduled_start")
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    tech = await _assigned_tech(geo["lat"], geo["lng"])
    now = now_utc()
    route_day = business_date(start_dt)
    closed = await closed_day_message(route_day)
    if closed:
        raise HTTPException(400, closed)
    window_spec = None
    if data.arrival_window_id:
        window_spec = window_by_id(str(data.arrival_window_id).strip())
        if window_spec is None:
            raise HTTPException(400, "Pick an arrival window: 8:00–12:00, 10:00–2:00, or 1:00–5:00.")
    tech_id = tech.get("id") if tech else None
    # Check, insert, and resequence share one lock so two shops cannot take
    # the last seat in a window at the same time.
    lock = await _day_lock(tech_id, route_day)
    async with lock:
        route_jobs = await _route_jobs(tech_id, route_day) if tech_id else []
        if window_spec:
            plan = await _window_booking_plan(
                tech, route_day, window_spec, (geo["lat"], geo["lng"]), route_jobs, now,
            )
            start_dt = plan["eta"]
            end_dt = start_dt + timedelta(minutes=plan["duration_minutes"])
        else:
            plan = await _arrival_plan(
                tech, route_day, start_dt, (geo["lat"], geo["lng"]), route_jobs,
                allow_outside=False, now=now,
            )
            end_dt = start_dt + timedelta(minutes=plan["duration_minutes"])

        # Sequence follows this technician's day, not an East/West zone.
        day_start, day_end = business_day_bounds(route_day)

        # Find owner technician (alerts still go to the owner, not a hired tech)
        owner = await db.technicians.find_one({"role": "owner"})

        customer = job_customer_fields(notes=data.notes, customer_first_name=data.customer_first_name)

        # Create vehicle
        vehicle = {
            "id": gen_id(), "year": data.year, "make": data.make, "model": data.model,
            "trim": data.trim, "vin": data.vin, "adas_system": data.adas_system,
            "shop_id": shop["id"], "customer_last_name": data.customer_last_name,
            "customer_first_name": customer["customer_first_name"],
            "created_at": iso(now_utc()),
        }
        await db.vehicles.insert_one(vehicle.copy())

        # Wholesale for this shop and calibration. The $30 trip fee is added later, on its own.
        # A warranty redo inside 30 Phoenix days replaces that price with $0.
        price = shop_price_for(shop, data.calibration_type)
        warranty_fields = {}
        if warranty_original:
            warranty_fields = priced_warranty(warranty_original, start_dt, price)
            price = warranty_fields["price"]

        # Sequence is this technician's jobs that Phoenix day, on either side of the valley.
        seq_query = {
            "scheduled_start": {"$gte": iso(day_start), "$lt": iso(day_end)},
            "status": {"$nin": ["cancelled", "declined"]},
        }
        if tech_id:
            seq_query["technician_id"] = tech_id
        seq_count = await db.jobs.count_documents(seq_query)

        job = {
            "id": gen_id(),
            "shop_id": shop["id"],
            "shop_name": shop["name"],  # denormalized for fast reads
            "vehicle_id": vehicle["id"],
            "technician_id": tech_id or (owner["id"] if owner else None),
            "technician_name": (tech or owner or {}).get("name"),
            "technician_color": (tech or {}).get("color") or "#FF5F1F",
            "zone": zone,
            "calibration_type": data.calibration_type,
            "calibration_label": STANDARD_PRICING[data.calibration_type]["label"],
            "scheduled_start": iso(start_dt),
            "scheduled_end": iso(end_dt),
            "duration_minutes": plan["duration_minutes"],
            "job_address": data.job_address,
            "job_lat": geo["lat"], "job_lng": geo["lng"],
            "geocode_source": "google" if geo.get("source") in (None, "google") else geo.get("source"),
            "status": plan["status"],
            "booking_kind": plan["booking_kind"],
            "approval_reason": plan["approval_reason"],
            "extra_drive_minutes": plan["extra_drive_minutes"],
            "later_finish_minutes": plan["later_finish_minutes"],
            "drive_time_minutes": plan["drive_time_minutes"],
            "actual_arrival": None, "actual_completion": None,
            "result": None, "notes": customer["notes"],
            "price": price,
            "calibration_price": price,
            "payment_mode": INVOICE_MODE if data.invoice_instead else CHARGE_MODE,
            "invoice_id": None, "invoice_status": "pending",
            "google_calendar_event_id": None,
            "sequence_order": seq_count + 1,
            "notification_phone": data.notification_phone or shop.get("contact_phone"),
            "notification_email": data.notification_email or shop.get("contact_email"),
            "customer_last_name": data.customer_last_name,
            "customer_first_name": customer["customer_first_name"],
            "vehicle_year": data.year, "vehicle_make": data.make, "vehicle_model": data.model, "vehicle_vin": data.vin,
            "created_at": iso(now_utc()), "updated_at": iso(now_utc()),
        }
        if window_spec:
            job["arrival_window_id"] = window_spec["id"]
            job["arrival_window_label"] = window_spec["label"]
            job["arrival_window_start"] = iso(plan["window_start"])
            job["arrival_window_end"] = iso(plan["window_end"])
            job["estimated_arrival"] = iso(start_dt)
        job.update(warranty_fields)
        await db.jobs.insert_one(job.copy())

        placed = True
        if tech_id:
            placed = await _resequence_group(
                route_day, tech_id, await _route_jobs(tech_id, route_day), now,
            )
        stored = await db.jobs.find_one({"id": job["id"]}, {"_id": 0}) or job
        if window_spec and (not placed or not _arrival_inside_window(stored)):
            await _withdraw_unplaced_job(job["id"], vehicle["id"])
            raise HTTPException(409, "That arrival window doesn't fit this day's route.")

    pending = stored["status"] == "requested"
    shop_mail = None if pending else await email_shop_confirmation(stored, shop)
    same_day = stored.get("booking_kind") == "addon" or business_date(start_dt) == business_date(now)
    if owner_needs_alert(start_dt, stored.get("booking_kind") or "", now):
        await email_owner_alert(stored, shop, pending=pending, same_day=same_day)

    if owner:
        await db.new_booking_alerts.insert_one({
            "id": gen_id(),
            "job_id": stored["id"],
            "owner_id": owner["id"],
            "created_at": iso(now_utc()),
            "seen_at": None,
            "shop_name": shop["name"],
            "scheduled_start": stored["scheduled_start"],
            "zone": zone,
            "vehicle": f"{data.year} {data.make} {data.model}",
            "price": price,
        })

    return {
        "job_id": job["id"], "booking_reference": job["id"][:8].upper(),
        "scheduled_start": stored.get("scheduled_start"), "zone": zone, "price": price,
        "status": job["status"],
        "requires_approval": pending,
        "shop_email_delivered": bool(shop_mail and shop_mail.get("delivered")),
        "warranty_of_job_id": job.get("warranty_of_job_id"),
        "warranty_eligible": job.get("warranty_eligible"),
        "warranty_label": job.get("warranty_label"),
        "arrival_window_id": stored.get("arrival_window_id"),
        "arrival_window_label": stored.get("arrival_window_label"),
        "estimated_arrival": stored.get("estimated_arrival"),
    }

async def _job_for_portal_shop(su: dict, job_id: str) -> tuple:
    shop = await db.shops.find_one({"id": su["shop_id"]})
    job = await db.jobs.find_one({"id": job_id, "shop_id": su["shop_id"]}, {"_id": 0})
    if not shop or not job:
        raise HTTPException(404, "Booking not found")
    return shop, job

@api.post("/portal/availability")
async def portal_availability(query: AvailabilityIn, su=Depends(get_current_shop_user)):
    shop = await db.shops.find_one({"id": su["shop_id"]})
    result = await _availability_for_shop(shop, query, offer="windows")
    result.setdefault("windows", [])
    return result

@api.post("/shops/{shop_id}/availability")
async def owner_availability(shop_id: str, query: AvailabilityIn, tech=Depends(require_owner)):
    """Times the owner can offer while booking for this shop. No public token."""
    shop = await db.shops.find_one({"id": shop_id})
    return await _availability_for_shop(shop, query)

@api.post("/shops/{shop_id}/book")
async def owner_book_for_shop(shop_id: str, data: BookingIn, tech=Depends(require_owner)):
    """Owner books a job for a shop. The card and terms checks still apply."""
    shop = await db.shops.find_one({"id": shop_id})
    return await _book_job(shop, data)

_SHOP_EDITABLE_STATUSES = frozenset({"booked", "requested"})
_SHOP_EDIT_LOCKED = "This job can only be edited while it is booked or waiting for approval."


def _refuse_locked_shop_edit(job: dict, who: dict) -> None:
    """Shops can change a job only before anyone starts it. The owner still can."""
    if who.get("kind") != "shop":
        return
    if job.get("status") in _SHOP_EDITABLE_STATUSES:
        return
    raise HTTPException(400, _SHOP_EDIT_LOCKED)


@api.patch("/portal/jobs/{job_id}")
async def portal_job_edit(job_id: str, body: JobEditIn, su=Depends(get_current_shop_user)):
    """This shop edits its own job. Price and zone stay owner-only.

    A real change emails the shop one update. Date, time, address, and service
    are checked like a new booking. Once the job is driving, on site, complete,
    cancelled, or declined, the shop cannot change it. Owner edits use a
    different route and are not limited here.
    """
    shop, job = await _job_for_portal_shop(su, job_id)
    _refuse_locked_shop_edit(job, {"kind": "shop", "id": shop["id"], "name": shop["name"]})
    raw = body.model_dump(exclude_unset=True)
    if "warranty_of_job_id" in raw:
        raise HTTPException(400, "Only the owner can change the warranty link.")
    try:
        fields = prepare_edit(raw, allow_price=False, allow_zone=False)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    fresh = await _apply_job_edit(
        job, fields, {"kind": "shop", "id": shop["id"], "name": shop["name"]},
    )
    await _notify_shop_edit(job, fresh, shop)
    return fresh

@api.post("/portal/jobs/{job_id}/cancel")
async def portal_job_cancel(job_id: str, su=Depends(get_current_shop_user)):
    """Cancel one of this shop's jobs. Emails the shop. Does not text."""
    shop, job = await _job_for_portal_shop(su, job_id)
    if job.get("status") == "cancelled":
        raise HTTPException(400, "Job is already cancelled")
    if job.get("status") == "complete":
        raise HTTPException(400, "A completed job cannot be cancelled here")
    now = iso(now_utc())
    entry = {
        "at": now,
        "who": {"kind": "shop", "id": shop["id"], "name": shop["name"]},
        "fields": ["status"],
    }
    await db.jobs.update_one(
        {"id": job["id"]},
        {"$set": {
            "status": "cancelled",
            "cancellation_reason": "Cancelled by shop",
            "cancelled_at": now,
            "updated_at": now,
        }, "$push": {"edit_history": entry}},
    )
    await dismiss_new_booking_alert(job["id"])
    fresh = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    await _email_shop_job_cancelled(fresh, shop)
    return fresh

# ---------- Jobs (dispatcher + field) ----------
def annotate_at_risk(jobs: List[dict]) -> List[dict]:
    """Mark jobs that are running late or are next-up after a late job."""
    now = now_utc()
    for j in jobs:
        j["is_at_risk"] = False
        j["risk_reason"] = None
        if j["status"] in ("driving", "on_site"):
            sched_end = _job_instant(j.get("scheduled_end"))
            if sched_end and now > sched_end:
                overrun = int((now - sched_end).total_seconds() / 60)
                j["is_at_risk"] = True
                j["risk_reason"] = f"Running {overrun} min over scheduled end"
        elif j["status"] == "booked":
            sched_start = _job_instant(j.get("scheduled_start"))
            if sched_start and now > sched_start + timedelta(minutes=10):
                late = int((now - sched_start).total_seconds() / 60)
                j["is_at_risk"] = True
                j["risk_reason"] = f"Start {late} min past scheduled time"
    return jobs


async def _jobs_for_phoenix_day(day: date, hidden) -> list:
    """Jobs whose start falls on this Phoenix day.

    The shop page dates a job with the same Phoenix calendar day. The desk
    asks for that day. A start stored as a UTC ISO string with 'T' matches a
    string range. A space instead of 'T' sorts before 'T' and falls out of
    that range. A datetime value does not match a string range at all. Read
    a wider string window and a datetime window, then keep the instants that
    are actually on `day`.
    """
    day_start, day_end = business_day_bounds(day)
    pad = timedelta(days=1)
    hidden_q = {"status": {"$nin": list(hidden)}}
    queries = [
        {
            **hidden_q,
            "scheduled_start": {"$gte": iso(day_start - pad), "$lt": iso(day_end + pad)},
        },
        {
            **hidden_q,
            "scheduled_start": {"$gte": day_start, "$lt": day_end},
        },
    ]
    found = []
    seen = set()
    for query in queries:
        try:
            rows = await owner_documents(db.jobs, query=query, limit=500, sort_key="scheduled_start")
        except TypeError:
            continue
        for row in rows or []:
            key = row.get("id")
            if key in seen:
                continue
            if not _on_business_day(row.get("scheduled_start"), day):
                continue
            seen.add(key)
            found.append(row)
    found.sort(key=lambda row: (_job_instant(row.get("scheduled_start")) or datetime.min.replace(tzinfo=timezone.utc)).isoformat())
    return found


@api.get("/jobs")
async def list_jobs(
    date_str: Optional[str] = None,
    include_cancelled: bool = False,
    closed: bool = False,
    tech=Depends(get_current_tech),
):
    """List jobs for a Phoenix date (default: today in America/Phoenix).

    Cancelled and declined jobs stay in the database and are left off the day
    list. Pass include_cancelled=true to put cancelled jobs back in the
    response for a history view. Declined jobs stay out of that history flag.
    Pass closed=true for the owner list of cancelled and declined jobs only,
    across dates, newest update first. That list is owner-only. The shop portal
    list is a different route and is unchanged.
    """
    if closed:
        if tech["role"] != "owner":
            raise HTTPException(403, "Owner only")
        closed_jobs = await owner_documents(
            db.jobs,
            query={"status": {"$in": ["cancelled", "declined"]}},
            limit=1000,
        )
        closed_jobs.sort(
            key=lambda row: str(row.get("updated_at") or row.get("scheduled_start") or ""),
            reverse=True,
        )
        return closed_jobs
    if date_str:
        try:
            d = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(400, "Invalid date")
    else:
        d = business_date()
    hidden = ["declined"] if include_cancelled else ["cancelled", "declined"]
    jobs = await _jobs_for_phoenix_day(d, hidden)
    await _resequence_day(d, jobs)
    return annotate_at_risk(jobs)

@api.get("/jobs/{job_id}")
async def get_job(job_id: str, tech=Depends(get_current_tech)):
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    return job

_VEHICLE_FIELD_MAP = {
    "vehicle_year": "year",
    "vehicle_make": "make",
    "vehicle_model": "model",
    "vehicle_vin": "vin",
    "customer_last_name": "customer_last_name",
    "customer_first_name": "customer_first_name",
}

async def _overlay_warranty(job: dict, fields: dict) -> None:
    """Apply or clear a warranty link. The server sets the price."""
    sent = "warranty_of_job_id" in fields
    if sent:
        raw_link = fields.get("warranty_of_job_id")
        link = str(raw_link).strip() if raw_link else None
        fields["warranty_of_job_id"] = link or None
    else:
        link = job.get("warranty_of_job_id") or None
    if not link:
        if not sent:
            return
        had_warranty = bool(job.get("warranty_of_job_id"))
        fields["warranty_eligible"] = None
        fields["warranty_label"] = None
        fields["warranty_skip_reason"] = None
        fields["warranty_original_completed_on"] = None
        explicit = fields.get("price") if "price" in fields else None
        # A cleared free redo still has $0 in the form. Put the shop rate back
        # unless the owner typed a different price.
        unchanged = "price" not in fields or explicit == job.get("price") or explicit in (0, 0.0)
        if had_warranty and unchanged:
            shop = await db.shops.find_one({"id": job.get("shop_id")}) or {}
            cal = fields.get("calibration_type") or job.get("calibration_type")
            if cal in STANDARD_PRICING:
                price = shop_price_for(shop, cal)
            else:
                price = float(job.get("price") or 0)
            fields["price"] = price
            fields["calibration_price"] = price
        return
    relevant = sent or any(key in fields for key in ("scheduled_start", "calibration_type", "price"))
    if not relevant:
        return
    original = await db.jobs.find_one({"id": link}, {"_id": 0})
    try:
        validate_original(original, job.get("shop_id"), redo_job_id=job.get("id"))
    except WarrantyError as exc:
        raise HTTPException(400, exc.message) from exc
    redo_when = fields.get("scheduled_start") or job.get("scheduled_start")
    shop = await db.shops.find_one({"id": job.get("shop_id")}) or {}
    cal = fields.get("calibration_type") or job.get("calibration_type")
    base = shop_price_for(shop, cal) if cal in STANDARD_PRICING else float(job.get("price") or 0)
    fields.update(priced_warranty(original, redo_when, base))


async def _warranty_completion_updates(job: dict, merged: dict, shop: dict, redo_when: str) -> dict:
    link = merged.get("warranty_of_job_id")
    if not link:
        return {}
    original = await db.jobs.find_one({"id": link}, {"_id": 0})
    try:
        validate_original(original, job.get("shop_id"), redo_job_id=job.get("id"))
    except WarrantyError as exc:
        raise HTTPException(400, exc.message) from exc
    cal = merged.get("calibration_type") or job.get("calibration_type")
    base = shop_price_for(shop, cal) if cal in STANDARD_PRICING else float(job.get("price") or 0)
    decided = priced_warranty(original, redo_when, base)
    if not decided["warranty_eligible"] and job.get("xero_draft_status") == "skipped":
        decided["xero_draft_status"] = None
        decided["xero_skipped_reason"] = None
        decided["charge_skipped"] = None
    return decided


def _reject_free_warranty(job: dict) -> None:
    if job.get("warranty_eligible"):
        raise HTTPException(400, "A free warranty redo is not billed.")


def _merged_start(job: dict, fields: dict) -> datetime:
    raw = fields.get("scheduled_start") or job.get("scheduled_start")
    try:
        start = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Invalid date and time.")
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return start


def _shop_schedule_changed(before: dict, after: dict) -> bool:
    keys = ("scheduled_start", "job_address", "job_lat", "job_lng", "calibration_type")
    return any(values_differ(before.get(key), after.get(key)) for key in keys)


async def _email_shop_job_updated(before: dict, after: dict, shop: dict) -> None:
    """One shop email listing what changed. Held while shop mail is off."""
    rows = shop_change_rows(before, after)
    if not rows:
        return
    job_id = str(after.get("id") or "")
    message = job_updated_email(
        to=_shop_email(after, shop) or "",
        reply_to=SEED_OWNER_EMAIL,
        changes=rows,
        reference=job_id[:8].upper(),
        portal_url=_portal_job_url(job_id),
    )
    message["meta"] = {"job_id": after.get("id")}
    await _send_booking_message(message, audience="shop")


async def _email_shop_job_cancelled(job: dict, shop: dict) -> None:
    job_id = str(job.get("id") or "")
    promise_start = job.get("arrival_window_start") or job.get("scheduled_start")
    promise_end = job.get("arrival_window_end") or job.get("scheduled_end")
    message = job_cancelled_email(
        to=_shop_email(job, shop) or "",
        reply_to=SEED_OWNER_EMAIL,
        when=_job_when({"scheduled_start": promise_start}),
        window_end=promise_end,
        vehicle=_vehicle_line(job),
        address=job.get("job_address") or "",
        calibration=job.get("calibration_label") or job.get("calibration_type") or "",
        price=job.get("price") or 0,
        reference=job_id[:8].upper(),
        portal_url=_portal_job_url(job_id),
        around=_around_clock(job) if _window_label(job) else None,
    )
    message["meta"] = {"job_id": job.get("id")}
    await _send_booking_message(message, audience="shop")


async def _notify_shop_edit(before: dict, fresh: dict, shop: dict) -> None:
    """Shop update mail, plus an owner alert when the edit now needs approval.

    Owner edits do not call this. A save that changes nothing sends nothing.
    """
    await _email_shop_job_updated(before, fresh, shop)
    if fresh.get("status") != "requested":
        return
    if before.get("status") == "requested" and not _shop_schedule_changed(before, fresh):
        return
    start = _job_when(fresh)
    now = now_utc()
    same_day = fresh.get("booking_kind") == "addon" or business_date(start) == business_date(now)
    await email_owner_alert(fresh, shop, pending=True, same_day=same_day)


async def _apply_job_edit(job: dict, fields: dict, who: dict) -> dict:
    """Write a job edit. Does not send SMS or email.

    For a shop, a new date, time, address, or service is checked like a new
    booking. Arrivals before 8:00 AM, and same-day stops past the detour
    limits, become requested. Driving, on site, complete, cancelled, and
    declined keep their status, and a shop cannot edit them. The owner can.
    The caller sends any mail.
    """
    _refuse_locked_shop_edit(job, who)
    if "job_address" in fields and fields["job_address"] != (job.get("job_address") or ""):
        try:
            geo = await geocode_for_regeocode(fields["job_address"])
        except (GoogleMapsError, requests.RequestException, AddressNotFound):
            raise HTTPException(400, ADDRESS_NOT_FOUND)
        _refuse_unusable_pin(geo)
        fields["job_lat"] = geo["lat"]
        fields["job_lng"] = geo["lng"]
        fields["geocode_source"] = "google" if geo.get("source") == "google" else geo.get("source") or "google"
        if "zone" not in fields:
            zone = zone_for_geocode(geo)
            if zone:
                fields["zone"] = zone
        chosen = assign_technician(await load_routing_techs(), geo["lat"], geo["lng"])
        if chosen and chosen.get("id") != job.get("technician_id"):
            fields["technician_id"] = chosen["id"]
            fields["technician_name"] = chosen.get("name")
            fields["technician_color"] = chosen.get("color") or "#FF5F1F"
    if "notification_phone" in fields:
        try:
            fields["notification_phone"] = normalize_us_phone(fields["notification_phone"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if "calibration_type" in fields:
        fields["calibration_label"] = STANDARD_PRICING[fields["calibration_type"]]["label"]
        if (
            who.get("kind") == "shop"
            and "price" not in fields
            and values_differ(job.get("calibration_type"), fields["calibration_type"])
        ):
            shop = await db.shops.find_one({"id": job.get("shop_id")}, {"_id": 0}) or {}
            price = shop_price_for(shop, fields["calibration_type"])
            fields["price"] = price
            fields["calibration_price"] = price
    if "scheduled_start" in fields:
        # The edit form sends the clock it loaded. That is not a new time, even
        # when a resequence has since moved scheduled_start away from the
        # arrival the shop was shown.
        echoed = any(
            not values_differ(job.get(key), fields["scheduled_start"])
            for key in ("scheduled_start", "estimated_arrival")
            if job.get(key)
        )
        if echoed:
            fields.pop("scheduled_start", None)
        else:
            new_start = datetime.fromisoformat(str(fields["scheduled_start"]).replace("Z", "+00:00"))
            if new_start.tzinfo is None:
                new_start = new_start.replace(tzinfo=timezone.utc)
            fields["scheduled_end"] = shift_scheduled_end(job, new_start).isoformat()
    await _overlay_warranty(job, fields)
    changed = changed_keys(job, fields)
    if not changed:
        return job
    schedule_keys = {"scheduled_start", "job_address", "job_lat", "job_lng", "calibration_type"}
    schedule_changed = bool(schedule_keys & set(changed))
    if schedule_changed:
        merged_start = _merged_start(job, fields)
        previous = _job_when(job)
        date_moved = business_date(merged_start) != business_date(previous)
        if date_moved or who.get("kind") == "shop":
            closed = await closed_day_message(business_date(merged_start))
            if closed:
                raise HTTPException(400, closed)
    route_keys = {"scheduled_start", "job_lat", "job_lng", "technician_id"}
    if who.get("kind") == "shop":
        route_keys.add("calibration_type")
    route_touch = route_keys & set(changed)
    if route_touch:
        merged = {**job, **fields}
        try:
            start = datetime.fromisoformat(str(merged["scheduled_start"]).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Invalid date and time.")
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        tech_id = merged.get("technician_id")
        person = await db.technicians.find_one({"id": tech_id}, {"_id": 0, "password_hash": 0}) if tech_id else None
        if person is None:
            person = await _assigned_tech(merged.get("job_lat"), merged.get("job_lng"))
        siblings = await _route_jobs(person["id"], business_date(start), ignore_job_id=job.get("id")) if person else []
        # A window job keeps its promise. Moving the address rechecks that
        # window. The exact-time check would freeze the old ETA and refuse a
        # move the window can still absorb. Changing the clock clears the
        # window below and uses the exact check.
        keep_window = is_window_job(job) and "scheduled_start" not in changed
        if keep_window and request_kind(business_date(start), now_utc()) != "past":
            spec = window_by_id(str(job.get("arrival_window_id") or ""))
            if spec is None:
                raise HTTPException(400, "That arrival window doesn't fit this day's route.")
            plan = await _window_booking_plan(
                person, business_date(start), spec,
                (merged.get("job_lat"), merged.get("job_lng")),
                siblings, now_utc(), skip_same_day_cutoff=True,
                duration=block_minutes(merged),
            )
        else:
            plan = await _arrival_plan(
                person, business_date(start), start,
                (merged.get("job_lat"), merged.get("job_lng")),
                siblings, allow_outside=(who.get("kind") == "owner"),
                duration=block_minutes(merged),
                skip_same_day_cutoff=(
                    who.get("kind") == "shop" and "scheduled_start" not in changed
                ),
            )
        if job.get("status") in ("booked", "requested"):
            if plan["status"] != job.get("status") or plan.get("approval_reason") != job.get("approval_reason"):
                fields["status"] = plan["status"]
                fields["approval_reason"] = plan["approval_reason"]
                fields["booking_kind"] = plan["booking_kind"]
                fields["extra_drive_minutes"] = plan["extra_drive_minutes"]
                fields["later_finish_minutes"] = plan["later_finish_minutes"]
                fields["drive_time_minutes"] = plan["drive_time_minutes"]
        changed = changed_keys(job, fields)
    if "scheduled_start" in changed and is_window_job(job):
        for key in (
            "arrival_window_id", "arrival_window_start", "arrival_window_end",
            "arrival_window_label", "estimated_arrival", "route_fingerprint",
        ):
            fields[key] = None
        changed = changed_keys(job, fields)
    now = iso(now_utc())
    entry = {"at": now, "who": who, "fields": changed}
    await db.jobs.update_one(
        {"id": job["id"]},
        {"$set": {**{key: fields[key] for key in changed}, "updated_at": now},
         "$push": {"edit_history": entry}},
    )
    vehicle_updates = {
        _VEHICLE_FIELD_MAP[key]: fields[key]
        for key in changed if key in _VEHICLE_FIELD_MAP
    }
    if vehicle_updates and job.get("vehicle_id"):
        await db.vehicles.update_one({"id": job["vehicle_id"]}, {"$set": vehicle_updates})
    fresh = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    days = {business_date(_job_when(job))}
    if fresh and fresh.get("scheduled_start"):
        days.add(business_date(_job_when(fresh)))
    for day in days:
        await _resequence_day(day, await _load_day_jobs(day))
    fresh = await db.jobs.find_one({"id": job["id"]}, {"_id": 0}) or fresh
    return fresh

@api.patch("/jobs/{job_id}")
async def patch_job(job_id: str, body: JobEditIn, tech=Depends(require_owner)):
    """Owner edit. A technician cannot change a job. No messages, no status change."""
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    raw = body.model_dump(exclude_unset=True)
    warranty_sent = "warranty_of_job_id" in raw
    warranty_id = raw.pop("warranty_of_job_id", None)
    try:
        fields = prepare_edit(raw, allow_price=True, allow_zone=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if warranty_sent:
        fields["warranty_of_job_id"] = (warranty_id or "").strip() or None
    return await _apply_job_edit(
        job, fields, {"kind": tech["role"], "id": tech["id"], "name": tech["name"]},
    )

@api.post("/jobs/{job_id}/approve")
async def approve_requested_job(job_id: str, tech=Depends(require_owner)):
    """Owner confirms a held time. The shop gets one booking confirmation. No SMS."""
    return await _decide_requested_job(job_id, tech, approve=True)

@api.post("/jobs/{job_id}/decline")
async def decline_requested_job(job_id: str, tech=Depends(require_owner)):
    """Owner turns down a held time and frees it. The shop gets a declined note. No SMS."""
    return await _decide_requested_job(job_id, tech, approve=False)

async def _decide_requested_job(job_id: str, tech: dict, *, approve: bool) -> dict:
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("status") != "requested":
        raise HTTPException(400, "That job is not waiting for approval.")
    now = iso(now_utc())
    status = "booked" if approve else "declined"
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "status": status,
        "approved_at": now if approve else None,
        "approved_by": tech["id"] if approve else None,
        "declined_at": None if approve else now,
        "updated_at": now,
    }})
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not approve:
        await dismiss_new_booking_alert(job_id)
    await notify_booking_approval(fresh, "approved" if approve else "declined")
    return fresh

@api.post("/jobs/{job_id}/payment-mode")
async def set_payment_mode(job_id: str, body: PaymentModeIn, tech=Depends(require_owner)):
    """Only the owner can switch a job between charge-on-completion and invoice hold."""
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("charged_at") or job.get("payment_status") in ("paid", "succeeded"):
        raise HTTPException(400, "This job is already paid.")
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "payment_mode": body.mode, "updated_at": iso(now_utc()),
    }})
    return await db.jobs.find_one({"id": job_id}, {"_id": 0})


def _job_on_phoenix_today(job: dict) -> bool:
    """True when scheduled_start falls on today's America/Phoenix civil date."""
    raw = job.get("scheduled_start")
    if not raw:
        return False
    try:
        start = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return business_date(start) == business_date()


@api.post("/jobs/{job_id}/status")
async def update_status(job_id: str, body: JobStatusUpdate, tech=Depends(get_current_tech)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if tech["role"] != "owner":
        raise HTTPException(403, "Only the owner can change a job.")
    if job.get("status") in ("requested", "declined"):
        raise HTTPException(400, "The owner has to approve this time before the job can move.")
    if body.status in ("driving", "on_site") and not _job_on_phoenix_today(job):
        raise HTTPException(400, "Available on the day of the job")
    update = {"status": body.status, "updated_at": iso(now_utc())}
    if body.status == "driving":
        msg = (f"Your technician is on the way to {job['job_address']}. "
               f"ETA approximately {job.get('drive_time_minutes', 20)} minutes.")
        if job.get("notification_phone"):
            await mock_send_sms(job["notification_phone"], msg, kind="on_my_way", job_id=job_id)
    elif body.status == "on_site":
        update["actual_arrival"] = iso(now_utc())
    elif body.status == "cancelled":
        msg = "Your scheduled calibration has been cancelled. Please contact us to reschedule."
        if job.get("notification_phone"):
            await mock_send_sms(job["notification_phone"], msg, kind="cancelled", job_id=job_id)
    await db.jobs.update_one({"id": job_id}, {"$set": update})
    if body.status == "cancelled":
        await dismiss_new_booking_alert(job_id)
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    return fresh

def _client_ip(request: Request) -> str:
    """Client IP as Render records it.

    Render appends the connecting address to X-Forwarded-For. The left entries
    are whatever the caller sent, so the trusted value is the rightmost one.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    parts = [part.strip() for part in forwarded.split(",") if part.strip()]
    if parts:
        return parts[-1]
    if request.client:
        return request.client.host
    return ""


async def _billing_user_for(shop_id: str):
    """The same shop user the gate and a charge fall back to when the shop has no card yet."""
    col = getattr(db, "shop_users", None)
    if col is None or not shop_id:
        return None
    found = await col.find({"shop_id": shop_id}, {"_id": 0}).to_list(100)
    return pick_billing_user(found)


async def _shop_user_for(shop_id: str):
    return await _billing_user_for(shop_id)


async def _set_unresolved_charge(shop_id: Optional[str], failed: bool) -> None:
    if not shop_id:
        return
    await db.shops.update_one({"id": shop_id}, {"$set": {"unresolved_charge_failure": failed}})


async def _mark_job_invoice_paid(job_id: str, when: str) -> None:
    """The inserted row starts open. A later payment updates that same row."""
    col = getattr(db, "job_invoices", None)
    if col is None or not job_id or not when:
        return
    await col.update_one({"job_id": job_id}, {"$set": {"status": "paid", "paid_at": when}})


async def _record_local_invoice(job, shop, description: str, provider: str, stripe_invoice_id=None, hosted_url=None, total=None) -> dict:
    """One invoice row per job. A second complete does not insert another row.

    The first status is open. That is not the final payment state: a charge or
    invoice.paid webhook updates this same row to paid.
    """
    due = invoice_due_on(job)
    existing = await db.job_invoices.find_one({"job_id": job["id"]}, {"_id": 0})
    if existing:
        if due and not existing.get("due_at"):
            await db.job_invoices.update_one({"job_id": job["id"]}, {"$set": {"due_at": due}})
            existing["due_at"] = due
        return existing
    row = {
        "invoice_id": stripe_invoice_id or f"local-{job['id']}",
        "stripe_invoice_id": stripe_invoice_id,
        "provider": provider,
        "status": "open",
        "contact_name": shop.get("name"),
        "total": total if total is not None else amount_due(job),
        "hosted_url": hosted_url,
        "description": description,
        "created_at": iso(now_utc()),
        "due_at": due,
        "job_id": job["id"],
    }
    await db.job_invoices.update_one({"job_id": job["id"]}, {"$setOnInsert": row}, upsert=True)
    stored = await db.job_invoices.find_one({"job_id": job["id"]}, {"_id": 0})
    return stored or row


async def _email_proof(job, shop, invoice: dict):
    shop_user = await _shop_user_for(job.get("shop_id"))
    to = (shop_user or {}).get("email") or shop.get("contact_email") or job.get("notification_email")
    if not to:
        return
    link = invoice.get("hosted_url") or ""
    mode = payment_mode(job)
    if mode == INVOICE_MODE:
        how = "This job is invoiced. The card is not charged unless you ask us to. You have 7 days before a $25 late fee."
    else:
        how = "The card on file is charged for this completed job. This invoice is your proof of purchase."
    html = (
        f"<p>Invoice for {shop.get('name')} — {job.get('calibration_label')}.</p>"
        f"<p>{job.get('vehicle_year')} {job.get('vehicle_make')} {job.get('vehicle_model')}</p>"
        f"<p>Amount: ${amount_due(job):.2f}</p><p>{how}</p>"
    )
    if link:
        html += f"<p><a href=\"{link}\">View invoice</a></p>"
    await _send_booking_message({
        "to": to, "subject": f"Invoice — {shop.get('name')}", "html": html,
        "kind": "job_invoice", "reply_to": owner_notify_email(),
        "meta": {"job_id": job["id"], "invoice_id": invoice.get("invoice_id")},
    }, "shop")


async def _notify_payment_failed(job, shop, message: str):
    attempt = int(job.get("charge_attempts") or 0)
    if job.get("payment_failure_notified_attempt") == attempt and job.get("payment_status") == "payment_failed":
        return
    card_link = ""
    try:
        card_link = app_link(FRONTEND_URL, "/portal/settings")
    except ValueError:
        card_link = "/portal/settings"
    await send_email(
        owner_notify_email(),
        f"Card declined — {shop.get('name')}",
        f"<p>{shop.get('name')} — {message}</p><p>Job {job.get('id')} is marked payment failed.</p>",
        kind="payment_failed_owner",
        meta={"job_id": job["id"]},
    )
    shop_user = await _shop_user_for(job.get("shop_id"))
    shop_email = (shop_user or {}).get("email") or shop.get("contact_email")
    if shop_email:
        await _send_booking_message({
            "to": shop_email,
            "subject": "Please update the card on file",
            "html": (
                f"<p>We could not charge the card for a completed calibration. {message}</p>"
                f"<p><a href=\"{card_link}\">Update the card</a></p>"
            ),
            "kind": "payment_failed_shop",
            "reply_to": owner_notify_email(),
            "meta": {"job_id": job["id"]},
        }, "shop")
    await db.jobs.update_one({"id": job["id"]}, {"$set": {
        "payment_failure_notified_attempt": attempt,
    }})


UNKNOWN_CHARGE_MESSAGE = (
    "Stripe did not confirm whether this charge went through. "
    "It was not marked as a decline. Check the payment in Stripe before charging again."
)


def _stored_stripe_invoice_id(job) -> str:
    for key in ("stripe_invoice_id", "invoice_id"):
        value = str((job or {}).get(key) or "")
        if value.startswith("in_"):
            return value
    return ""


async def _remember_unknown_charge(job, message: str, payment_intent_id=None):
    """An unknown Stripe result stays on the same attempt. It is not a decline."""
    updates = {
        "payment_status": "charge_unknown",
        "charge_reconcile_required": True,
        "charge_error": message,
        "charge_error_at": iso(now_utc()),
    }
    if payment_intent_id:
        updates["stripe_payment_intent_id"] = payment_intent_id
    await db.jobs.update_one({"id": job["id"]}, {"$set": updates})
    return await db.jobs.find_one({"id": job["id"]}, {"_id": 0})


async def _file_job_invoice(job, shop, description: str, *, allow_stripe: bool, email_shop: bool) -> dict:
    """Store the one invoice row for a job.

    allow_stripe is false in charge mode until the card charge has succeeded or
    declined. A charge that has not finished does not open a payable Stripe invoice.
    """
    job_id = job["id"]
    client = get_stripe() if allow_stripe else None
    shop_user = await _billing_user_for(job.get("shop_id"))
    account = billing_view(shop, shop_user)
    invoice = None
    if client and account.get("stripe_customer_id"):
        try:
            created = await asyncio.to_thread(
                create_job_invoice, client,
                customer_id=account["stripe_customer_id"], job=job, description=description,
                email_customer=shop_emails_enabled() if email_shop else False,
            )
            invoice = await _record_local_invoice(
                job, shop, description, "stripe",
                stripe_invoice_id=created["stripe_invoice_id"],
                hosted_url=created.get("hosted_url"),
                total=created.get("total"),
            )
        except Exception as exc:
            logger.error("[BILLING] Stripe invoice failed for %s (%s)", job_id, type(exc).__name__)
    if invoice is None:
        invoice = await _record_local_invoice(job, shop, description, "local")
    current = await db.jobs.find_one({"id": job_id}, {"_id": 0}) or job
    status = invoice.get("status") or "open"
    # The row is inserted as open. Do not copy that back over a job already paid.
    if status != "paid" and (is_paid(current) or current.get("invoice_status") == "paid"):
        status = "paid"
        await _mark_job_invoice_paid(job_id, current.get("charged_at") or iso(now_utc()))
    due = invoice.get("due_at") or invoice_due_on(current)
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "invoice_id": invoice["invoice_id"],
        "stripe_invoice_id": invoice.get("stripe_invoice_id"),
        "invoice_status": status,
        "invoice_url": invoice.get("hosted_url"),
        "invoice_provider": invoice.get("provider"),
        "invoice_due_at": due,
    }})
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if email_shop:
        await _email_proof(fresh, shop, invoice)
    await send_email(
        _env("ADMIN_EMAIL", "admin@thecalibrationcrew.us"),
        f"Invoice — {shop.get('name')}",
        f"<p>Invoice {invoice['invoice_id']} for {shop.get('name')}, ${amount_due(fresh):.2f}. "
        f"Mode: {payment_mode(fresh).replace('_', ' ')}.</p>",
        kind="invoice_notification",
        meta={"job_id": job_id, "invoice_id": invoice["invoice_id"], "provider": invoice.get("provider")},
    )
    return fresh


async def _attach_paid_invoice(job, shop, client, account) -> dict:
    """After the card charge succeeds, record a paid invoice. Never leave one payable."""
    if _stored_stripe_invoice_id(job):
        return job
    description = job.get("billing_description") or job.get("calibration_label") or "ADAS calibration"
    created = None
    left_payable = False
    if client and account.get("stripe_customer_id"):
        try:
            created = await asyncio.to_thread(
                create_paid_job_invoice, client,
                customer_id=account["stripe_customer_id"], job=job, description=description,
            )
        except PayableInvoiceError as exc:
            logger.error(
                "[CHARGE] job %s paid invoice was not recorded (voided=%s)",
                job["id"], exc.voided,
            )
            if not exc.voided:
                left_payable = True
                await db.jobs.update_one({"id": job["id"]}, {"$set": {
                    "charge_reconcile_required": True,
                    "stripe_invoice_id": exc.invoice_id,
                    "invoice_url": None,
                }})
        except Exception as exc:
            logger.error("[CHARGE] job %s paid invoice was not recorded (%s)", job["id"], type(exc).__name__)
    if created:
        invoice = await _record_local_invoice(
            job, shop, description, "stripe",
            stripe_invoice_id=created["stripe_invoice_id"],
            hosted_url=created.get("hosted_url"),
            total=created.get("total"),
        )
        paid_at = job.get("charged_at") or iso(now_utc())
        invoices = getattr(db, "job_invoices", None)
        if invoices is not None:
            await invoices.update_one({"job_id": job["id"]}, {"$set": {
                "invoice_id": created["stripe_invoice_id"],
                "stripe_invoice_id": created["stripe_invoice_id"],
                "provider": "stripe",
                "hosted_url": created.get("hosted_url"),
                "status": "paid",
                "paid_at": paid_at,
                "total": created.get("total") if created.get("total") is not None else amount_due(job),
            }})
        due = (invoice or {}).get("due_at") or invoice_due_on(job)
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "invoice_id": created["stripe_invoice_id"],
            "stripe_invoice_id": created["stripe_invoice_id"],
            "invoice_status": "paid",
            "invoice_url": created.get("hosted_url"),
            "invoice_provider": "stripe",
            "invoice_due_at": due,
            "charge_reconcile_required": False,
        }})
        fresh = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
        await _email_proof(fresh, shop, {
            "hosted_url": created.get("hosted_url"),
            "invoice_id": created["stripe_invoice_id"],
        })
        await send_email(
            _env("ADMIN_EMAIL", "admin@thecalibrationcrew.us"),
            f"Invoice — {shop.get('name')}",
            f"<p>Invoice {created['stripe_invoice_id']} for {shop.get('name')}, ${amount_due(fresh):.2f}. "
            f"Paid by card.</p>",
            kind="invoice_notification",
            meta={"job_id": job["id"], "invoice_id": created["stripe_invoice_id"], "provider": "stripe"},
        )
        return fresh
    if left_payable or getattr(db, "job_invoices", None) is None:
        return await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    invoice = await _record_local_invoice(job, shop, description, "local", total=amount_due(job))
    paid_at = job.get("charged_at") or iso(now_utc())
    await _mark_job_invoice_paid(job["id"], paid_at)
    due = invoice.get("due_at") or invoice_due_on(job)
    await db.jobs.update_one({"id": job["id"]}, {"$set": {
        "invoice_id": invoice["invoice_id"],
        "invoice_status": "paid",
        "invoice_provider": invoice.get("provider") or "local",
        "invoice_due_at": due,
    }})
    return await db.jobs.find_one({"id": job["id"]}, {"_id": 0})


async def _charge_saved_card(job, shop) -> dict:
    """Off-session charge. Refuses when the job is already paid. One Stripe key per attempt."""
    plan = billing_plan(job)
    if not plan["charge"]:
        return job
    shop_user = await _billing_user_for(job.get("shop_id"))
    account = billing_view(shop, shop_user)
    if not account.get("stripe_customer_id") or not account.get("stripe_payment_method_id"):
        message = "No card on file to charge."
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "payment_status": "payment_failed",
            "charge_error": message,
            "charge_error_at": iso(now_utc()),
        }})
        await _notify_payment_failed({**job, "payment_status": "payment_failed"}, shop, message)
        return await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    client = get_stripe()
    if client is None:
        message = "Stripe is not configured (set STRIPE_SECRET_KEY)."
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "payment_status": "payment_failed", "charge_error": message, "charge_error_at": iso(now_utc()),
        }})
        logger.error("[CHARGE] %s", message)
        return await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    try:
        result = await asyncio.to_thread(
            stripe_charge_job, client,
            job=job, customer_id=account["stripe_customer_id"],
            payment_method_id=account["stripe_payment_method_id"],
            receipt_email=None,
        )
    except stripe_sdk.error.CardError as exc:
        decline_code = getattr(exc.error, "decline_code", None) if getattr(exc, "error", None) else None
        message = decline_message(exc.code, decline_code)
        attempt = int(job.get("charge_attempts") or 0) + 1
        declined = treat_decline_as_invoice(job)
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "payment_status": "payment_failed",
            "payment_mode": declined["payment_mode"],
            "invoiced_after_decline": True,
            "charge_error": message,
            "charge_error_at": iso(now_utc()),
            "charge_attempts": attempt,
        }})
        failed = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
        await _set_unresolved_charge(job.get("shop_id"), True)
        await _notify_payment_failed(failed, shop, message)
        logger.warning("[CHARGE] job %s declined: %s", job["id"], message)
        return failed
    except stripe_sdk.error.StripeError as exc:
        # Connection, API, rate-limit, and idempotency errors are not declines.
        # The same attempt key is kept so a retry cannot create a second charge.
        logger.error("[CHARGE] job %s outcome unknown (%s)", job["id"], type(exc).__name__)
        return await _remember_unknown_charge(job, UNKNOWN_CHARGE_MESSAGE)
    if result.get("outcome") != "succeeded":
        detail = result.get("message") or "Stripe returned a payment that is not paid."
        logger.error("[CHARGE] job %s outcome unknown (%s)", job["id"], result.get("status"))
        return await _remember_unknown_charge(
            job, f"{UNKNOWN_CHARGE_MESSAGE} {detail}", result.get("payment_intent_id"),
        )
    await _set_unresolved_charge(job.get("shop_id"), False)
    paid_at = iso(now_utc())
    await db.jobs.update_one({"id": job["id"]}, {"$set": {
        "charged_at": paid_at,
        "charge_method": "stripe",
        "payment_status": "paid",
        "invoice_status": "paid",
        "stripe_payment_intent_id": result.get("payment_intent_id"),
        "charged_amount": amount_due(job),
        "charge_error": None,
        "charge_reconcile_required": False,
        "updated_at": paid_at,
    }})
    await _mark_job_invoice_paid(job["id"], paid_at)
    paid = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    for invoice_id in (paid.get("stripe_invoice_id"), paid.get("stripe_late_fee_invoice_id")):
        if not invoice_id or not str(invoice_id).startswith("in_"):
            continue
        try:
            await asyncio.to_thread(mark_invoice_paid_out_of_band, client, invoice_id, job["id"])
        except Exception as exc:
            logger.warning("[CHARGE] could not mark invoice %s paid out of band (%s)", invoice_id, type(exc).__name__)
            await db.jobs.update_one({"id": job["id"]}, {"$set": {
                "charge_reconcile_required": True,
                "invoice_url": None,
            }})
    paid = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    if not _stored_stripe_invoice_id(paid):
        paid = await _attach_paid_invoice(paid, shop, client, account)
    logger.info("[CHARGE] job %s charged %s", job["id"], result.get("payment_intent_id"))
    receipt_to = (shop_user or {}).get("email") or shop.get("contact_email")
    if receipt_to:
        await _send_booking_message({
            "to": receipt_to,
            "subject": f"Receipt — {shop.get('name')}",
            "html": f"<p>Paid ${amount_due(paid):.2f} for {paid.get('calibration_label') or 'a calibration'}.</p>",
            "kind": "receipt",
            "reply_to": owner_notify_email(),
            "meta": {"job_id": job["id"]},
        }, "shop")
    return paid


async def _settle_completed_job(job_id: str) -> dict:
    """Invoice a held job, or charge a charge-mode job before any payable invoice.

    A free warranty redo records why the card was not charged and stops there.
    Charge mode charges first. A paid invoice is recorded only after that charge
    succeeds. A decline is the point a payable invoice is opened. An unknown
    Stripe result opens nothing.
    """
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if job and job.get("warranty_eligible"):
        reason = job.get("warranty_skip_reason") or job.get("charge_skipped") or SKIP_REASON
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "charge_skipped": reason,
            "payment_status": "not_charged",
        }})
        return await db.jobs.find_one({"id": job_id}, {"_id": 0})
    shop = await db.shops.find_one({"id": job["shop_id"]}) or {"name": job.get("shop_name"), "id": job.get("shop_id")}
    plan = billing_plan(job)
    description = job.get("billing_description") or job.get("calibration_label") or "ADAS calibration"
    if payment_mode(job) == CHARGE_MODE and plan["charge"]:
        if not billing_enabled():
            await db.jobs.update_one({"id": job_id}, {"$set": {
                "payment_status": "not_charged",
                "charge_skipped": "BILLING_ENABLED is off",
            }})
            logger.info("[BILLING] skipped automatic charge for job %s. BILLING_ENABLED is off.", job_id)
            job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
            if plan["create_invoice"]:
                await _file_job_invoice(job, shop, description, allow_stripe=False, email_shop=False)
            return await db.jobs.find_one({"id": job_id}, {"_id": 0})
        charged = await _charge_saved_card(job, shop)
        if charged.get("invoiced_after_decline") and not has_invoice(charged):
            await _file_job_invoice(charged, shop, description, allow_stripe=True, email_shop=True)
        return await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if plan["create_invoice"]:
        if is_paid(job):
            # The card already went through. Record a paid invoice, not a second bill.
            client = get_stripe()
            shop_user = await _billing_user_for(job.get("shop_id"))
            account = billing_view(shop, shop_user)
            if not _stored_stripe_invoice_id(job):
                await _attach_paid_invoice(job, shop, client, account)
            job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
            if not has_invoice(job):
                await _file_job_invoice(job, shop, description, allow_stripe=False, email_shop=False)
        else:
            await _file_job_invoice(job, shop, description, allow_stripe=True, email_shop=True)
        job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    else:
        due = invoice_due_on(job)
        row = await db.job_invoices.find_one({"job_id": job_id}, {"_id": 0})
        if row is not None and due and not row.get("due_at"):
            await db.job_invoices.update_one({"job_id": job_id}, {"$set": {"due_at": due}})
        if row is not None and due and not job.get("invoice_due_at"):
            await db.jobs.update_one({"id": job_id}, {"$set": {"invoice_due_at": due}})
            job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    return await db.jobs.find_one({"id": job_id}, {"_id": 0})


def _job_already_billed(job: dict) -> bool:
    return bool(
        job.get("invoice_id")
        or job.get("stripe_invoice_id")
        or job.get("charged_at")
        or job.get("payment_status") in ("paid", "succeeded")
    )


@api.post("/jobs/{job_id}/outside-service-area")
async def set_job_outside_service_area(job_id: str, body: OutsideAreaIn, tech=Depends(require_owner)):
    """Add or remove the $30 outside-area trip fee on top of the calibration price."""
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("status") in ("cancelled", "declined"):
        raise HTTPException(400, "That job is closed.")
    _reject_free_warranty(job)
    if _job_already_billed(job):
        raise HTTPException(400, "This job already has an invoice.")
    updated = set_outside_service_area(job, body.enabled)
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "price": updated["price"],
        "calibration_price": updated["calibration_price"],
        "outside_service_area": updated["outside_service_area"],
        "trip_fee": updated["trip_fee"],
        "trip_fee_kind": updated["trip_fee_kind"],
        "updated_at": iso(now_utc()),
    }})
    return await db.jobs.find_one({"id": job_id}, {"_id": 0})


@api.post("/jobs/{job_id}/trip-fee")
async def charge_trip_fee_only(job_id: str, body: TripFeeIn, tech=Depends(require_owner)):
    """Couldn't calibrate. Charge the $30 trip fee through the same invoice path as a completed job."""
    if body.reason not in TRIP_FEE_REASONS:
        raise HTTPException(400, "Pick a trip-fee reason.")
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("status") in ("cancelled", "declined"):
        raise HTTPException(400, "That job is closed.")
    _reject_free_warranty(job)
    if _job_already_billed(job):
        raise HTTPException(400, "This job already has an invoice.")
    priced = apply_trip_fee_only(job, body.reason)
    now = iso(now_utc())
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "price": priced["price"],
        "trip_fee": priced["trip_fee"],
        "trip_fee_reason": priced["trip_fee_reason"],
        "trip_fee_kind": priced["trip_fee_kind"],
        "calibration_not_performed": True,
        "outside_service_area": False,
        "billing_description": priced["billing_description"],
        "status": "complete",
        "result": "not_performed",
        "actual_completion": job.get("actual_completion") or now,
        "payment_mode": job.get("payment_mode") or CHARGE_MODE,
        "updated_at": now,
    }})
    fresh = await _settle_completed_job(job_id)
    await create_invoice_for_job(job_id)
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    return {"job": fresh}


async def _owner_charge_saved_card(job_id: str) -> dict:
    """The one owner charge. Money → Charges and Charge card now both use it."""
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("status") != "complete":
        raise HTTPException(400, "Complete the job before charging the card.")
    _reject_free_warranty(job)
    if job.get("charged_at") or job.get("payment_status") in ("paid", "succeeded"):
        raise HTTPException(400, "This job is already paid.")
    shop = await db.shops.find_one({"id": job["shop_id"]}) or {"name": job.get("shop_name"), "id": job.get("shop_id")}
    # A held invoice stays in invoice mode until this charge succeeds. billing_plan
    # only charges charge_on_completion, so this explicit button uses that view.
    fresh = await _charge_saved_card({**job, "payment_mode": CHARGE_MODE}, shop)
    if fresh.get("charged_at") or fresh.get("payment_status") in ("paid", "succeeded"):
        return fresh
    if fresh.get("charge_reconcile_required") or fresh.get("payment_status") == "charge_unknown":
        raise HTTPException(409, fresh.get("charge_error") or UNKNOWN_CHARGE_MESSAGE)
    if fresh.get("payment_status") == "payment_failed":
        raise HTTPException(402, fresh.get("charge_error") or "The card was not charged.")
    raise HTTPException(402, fresh.get("charge_error") or "The card was not charged.")


@api.post("/jobs/{job_id}/charge-card")
async def charge_card_now(job_id: str, tech=Depends(require_owner)):
    """Owner charges the saved card for an invoiced job, or retries a failed charge."""
    return {"job": await _owner_charge_saved_card(job_id)}


@api.post("/jobs/{job_id}/complete")
async def complete_job(job_id: str, body: JobComplete, tech=Depends(get_current_tech)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if tech["role"] != "owner":
        raise HTTPException(403, "Only the owner can complete a job.")

    if body.pop is not None:
        try:
            parse_pop(body.pop)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    already_complete = job.get("status") == "complete"
    updates = {"updated_at": iso(now_utc())}
    redo_when = job.get("actual_completion") if already_complete and job.get("actual_completion") else iso(now_utc())
    # Wholesale price is stored before the local invoice, the admin email,
    # and any card charge. A free warranty redo skips both. Xero runs after those.
    if not job.get("xero_invoice_id"):
        final_type = body.calibration_type or job.get("calibration_type")
        if body.calibration_type:
            updates["calibration_type"] = body.calibration_type
            updates["calibration_label"] = STANDARD_PRICING[body.calibration_type]["label"]
        shop = await db.shops.find_one({"id": job.get("shop_id")}) if job.get("shop_id") else None
        if not shop:
            shop = {"name": job.get("shop_name") or ""}
        if job.get("warranty_of_job_id"):
            updates.update(await _warranty_completion_updates(job, {**job, **updates}, shop, redo_when))
        if not updates.get("warranty_eligible") and final_type:
            standard = {key: float(value["price"]) for key, value in STANDARD_PRICING.items()}
            priced_job = {**job, **updates} if job.get("warranty_of_job_id") else job
            try:
                updates.update(price_updates_for_calibration_change(
                    priced_job, shop, final_type, standard, SPECIAL_WHOLESALE,
                ))
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        if updates.get("warranty_eligible"):
            updates.update(completion_skip_fields())
    if body.pop is not None and not job.get("xero_invoice_id"):
        updates["pop_approved"] = str(body.pop)
    if not already_complete:
        # The uploaded PDF is the post-scan file. Do not insert a second row with no bytes.
        updates.update({
            "status": "complete",
            "actual_completion": job.get("actual_completion") or redo_when,
            "result": body.result,
            "notes": completion_notes(job.get("notes"), body.notes),
            "payment_mode": job.get("payment_mode") or CHARGE_MODE,
        })
    if len(updates) > 1 or not already_complete:
        await db.jobs.update_one({"id": job_id}, {"$set": updates})
    if not already_complete and job.get("notification_phone") and not updates.get("warranty_eligible"):
        msg = (f"ADAS calibration complete on your {job['vehicle_year']} {job['vehicle_make']} {job['vehicle_model']}. "
               f"Your invoice is the proof of purchase. — The Calibration Crew")
        await mock_send_sms(job["notification_phone"], msg, kind="completed", job_id=job_id)

    fresh = await _settle_completed_job(job_id)
    xero = await create_invoice_for_job(job_id)
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    _binary, _name, doc = await _latest_scan(job_id)
    invoice = {
        "invoice_id": fresh.get("invoice_id"),
        "provider": fresh.get("invoice_provider"),
        "status": fresh.get("invoice_status"),
    }
    return {"job": fresh, "invoice": invoice, "document": doc, "xero": xero}


@api.post("/jobs/{job_id}/retry-xero-draft")
async def retry_xero_draft(job_id: str, tech=Depends(require_owner)):
    """File the Xero draft again. Never creates a second invoice for this job."""
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("status") != "complete":
        raise HTTPException(400, "Complete the job before retrying the Xero draft.")
    xero = await create_invoice_for_job(job_id)
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    return {"job": fresh, "xero": xero}

# ---------- Dashboard summary ----------
@api.get("/dashboard/summary")
async def dashboard_summary(date_str: Optional[str] = None, tech=Depends(require_owner)):
    if date_str:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    else:
        d = business_date()
    jobs = await _jobs_for_phoenix_day(d, ["cancelled", "declined"])
    revenue = sum(j["price"] for j in jobs)
    drive_min = sum((j.get("drive_time_minutes") or 0) for j in jobs)
    miles = round(drive_min * 0.5, 1)  # ~30 mph average
    ends = []
    for job in jobs:
        end = job.get("scheduled_end")
        if isinstance(end, datetime):
            ends.append(iso(end if end.tzinfo else end.replace(tzinfo=timezone.utc)))
        elif end:
            ends.append(end)
    done_by = max(ends, default=None)
    annotated = annotate_at_risk(jobs)
    at_risk = sum(1 for j in annotated if j["is_at_risk"])
    return {
        "date": d.isoformat(),
        "job_count": len(jobs),
        "revenue": revenue,
        "estimated_miles": miles,
        "done_by": done_by,
        "at_risk_count": at_risk,
        "shop_emails_enabled": shop_emails_enabled(),
    }

# ---------- Reschedule + cancel (with reason) ----------
@api.post("/jobs/{job_id}/reschedule")
async def reschedule_job(job_id: str, body: RescheduleIn, tech=Depends(require_owner)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] in ("complete", "cancelled"):
        raise HTTPException(400, f"Cannot reschedule a {job['status']} job")
    try:
        new_start = datetime.fromisoformat(body.scheduled_start.replace("Z", "+00:00"))
        if new_start.tzinfo is None:
            new_start = new_start.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(400, "Invalid scheduled_start")
    closed = await closed_day_message(business_date(new_start))
    if closed:
        raise HTTPException(400, closed)
    previous_day = business_date(_job_when(job))
    z = ZONES[job["zone"]]
    new_end = new_start + timedelta(minutes=z["slot_minutes"])
    fields = {"scheduled_start": iso(new_start)}
    await _overlay_warranty(job, fields)
    update = {
        "scheduled_start": iso(new_start),
        "scheduled_end": iso(new_end),
        "reschedule_reason": body.reason,
        "rescheduled_at": iso(now_utc()),
        "updated_at": iso(now_utc()),
    }
    if is_window_job(job):
        # The owner's clock is an exact arrival from here on. The window is cleared.
        update.update({
            "arrival_window_id": None,
            "arrival_window_start": None,
            "arrival_window_end": None,
            "arrival_window_label": None,
            "estimated_arrival": None,
            "route_fingerprint": None,
        })
    for key in (
        "price", "calibration_price", "trip_fee", "trip_fee_kind", "outside_service_area",
        "warranty_eligible", "warranty_label", "warranty_original_completed_on", "warranty_skip_reason",
    ):
        if key in fields:
            update[key] = fields[key]
    await db.jobs.update_one({"id": job_id}, {"$set": update})
    for day in {previous_day, business_date(new_start)}:
        await _resequence_day(day, await _load_day_jobs(day))
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    await email_shop_event(fresh, await _shop_for_job(fresh), "rescheduled")
    return fresh

@api.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, body: CancelIn, tech=Depends(require_owner)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] in ("complete", "cancelled"):
        raise HTTPException(400, f"Already {job['status']}")
    await db.jobs.update_one({"id": job_id}, {"$set": {
        "status": "cancelled",
        "cancellation_reason": body.reason,
        "cancelled_at": iso(now_utc()),
        "updated_at": iso(now_utc()),
    }})
    await dismiss_new_booking_alert(job_id)
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    await email_shop_event(fresh, await _shop_for_job(fresh), "cancelled")
    return fresh

# Rows that exist only because of a job. Invoice rows are not in this list:
# a Xero draft or Stripe invoice stays in its provider and on the invoices page.
_JOB_CHILD_COLLECTIONS = (
    "documents",
    "new_booking_alerts",
    "owner_action_tokens",
)


async def _drop_job_children(job_id: str) -> None:
    for name in _JOB_CHILD_COLLECTIONS:
        store = getattr(db, name, None)
        if store is None or not hasattr(store, "delete_many"):
            continue
        await store.delete_many({"job_id": job_id})


@api.delete("/jobs/{job_id}")
async def delete_job(job_id: str, tech=Depends(require_owner_not_shop)):
    """Remove a job from CalibrationOS.

    This is not cancel or reschedule. It sends no email, SMS, or other
    notification, and it does not call Xero or Stripe. Invoice records stay
    so the invoices list still shows a draft or Stripe invoice that lives
    outside this database.
    """
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    await _drop_job_children(job_id)
    vehicle_id = job.get("vehicle_id")
    await db.jobs.delete_one({"id": job_id})
    if vehicle_id:
        vehicles = getattr(db, "vehicles", None)
        if vehicles is not None and hasattr(vehicles, "delete_many"):
            if hasattr(db.jobs, "count_documents"):
                still_used = await db.jobs.count_documents({"vehicle_id": vehicle_id}) > 0
            else:
                still_used = bool(await db.jobs.find(
                    {"vehicle_id": vehicle_id}, {"_id": 0, "id": 1},
                ).to_list(1000))
            if not still_used:
                await vehicles.delete_many({"id": vehicle_id})
    return {"deleted": True, "id": job_id}

# ---------- Real document upload (replaces mocked filename) ----------
@api.post("/jobs/{job_id}/upload-document")
async def upload_document(job_id: str, file: UploadFile = File(...), tech=Depends(get_current_tech)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if tech["role"] != "owner":
        raise HTTPException(403, "Only the owner can change a job.")
    contents = await file.read()
    if len(contents) > 10 * 1024 * 1024:  # 10 MB limit
        raise HTTPException(400, "File too large (max 10 MB)")
    shop = await db.shops.find_one({"id": job.get("shop_id")}) if job.get("shop_id") else None
    file_name = file.filename or "calibration_report"
    # Spec naming: Customer_SHOP_Make_Model_Year.ext. A missing last name stays a safe filename.
    spec_name = spec_document_name(job, shop, file_name)
    try:
        month_folder = datetime.fromisoformat(str(job.get("scheduled_start"))).strftime("%Y/%B")
    except (TypeError, ValueError):
        month_folder = "undated"
    doc = {
        "id": gen_id(),
        "job_id": job_id,
        "file_name": spec_name,
        "original_name": file_name,
        "content_type": file.content_type or "application/octet-stream",
        "size_bytes": len(contents),
        "data_b64": base64.b64encode(contents).decode(),
        "uploaded_at": iso(now_utc()),
        "uploaded_by": tech["id"],
        "storage_path": f"calibration-docs/Recals/Recal - {(tech or {}).get('name') or 'owner'}/{month_folder}/{spec_name}",
    }
    await db.documents.insert_one(doc.copy())
    # Return without the big data field
    return {k: v for k, v in doc.items() if k != "data_b64"}

@api.get("/jobs/{job_id}/documents")
async def list_job_documents(job_id: str, tech=Depends(get_current_tech)):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    docs = await db.documents.find({"job_id": job_id}, {"_id": 0, "data_b64": 0}).to_list(50)
    return docs

@api.get("/documents/{doc_id}/download")
async def download_document(doc_id: str, tech=Depends(get_current_tech)):
    doc = await db.documents.find_one({"id": doc_id})
    if not doc or "data_b64" not in doc:
        raise HTTPException(404, "Document not found")
    binary = base64.b64decode(doc["data_b64"])
    # RFC 5987 — handles non-Latin-1 filenames (em-dashes, accents, etc.) without crashing
    quoted = quote(doc["file_name"])
    return Response(content=binary, media_type=doc.get("content_type", "application/octet-stream"),
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})

# ---------- Shop scorecard (portal login; this shop only) ----------
@api.get("/portal/scorecard")
async def portal_scorecard(su=Depends(get_current_shop_user)):
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    cutoff = iso(now_utc() - timedelta(days=30))
    jobs = await db.jobs.find(
        {"shop_id": shop["id"], "scheduled_start": {"$gte": cutoff}},
        {"_id": 0, "id": 1, "scheduled_start": 1, "scheduled_end": 1, "status": 1,
         "calibration_label": 1, "price": 1, "vehicle_year": 1, "vehicle_make": 1,
         "vehicle_model": 1, "customer_last_name": 1, "actual_completion": 1, "result": 1,
         "warranty_of_job_id": 1, "warranty_eligible": 1, "warranty_label": 1,
         "warranty_original_completed_on": 1}
    ).sort("scheduled_start", -1).limit(50).to_list(50)
    completed = [j for j in jobs if j["status"] == "complete"]
    upcoming = [j for j in jobs if j["status"] in ("booked", "driving", "on_site", "dispatched_to_contractor")]
    total_spent = sum(j["price"] for j in completed)
    return {
        "shop_name": shop["name"],
        "shop_address": shop.get("address"),
        "zone": shop.get("zone"),
        "stats": {
            "jobs_last_30_days": len(jobs),
            "completed_count": len(completed),
            "upcoming_count": len(upcoming),
            "total_spent_last_30_days": total_spent,
            "last_completion": completed[0]["actual_completion"] if completed else None,
        },
        "upcoming": upcoming,
        "completed": completed,
    }

# ---------- SMS log (for transparency in mock mode) ----------
@api.get("/sms-log")
async def sms_log(limit: int = 50, tech=Depends(require_owner)):
    logs = await db.sms_log.find({}, {"_id": 0}).sort("sent_at", -1).limit(limit).to_list(limit)
    return logs

@api.get("/invoices")
async def list_invoices(tech=Depends(require_owner)):
    real = await db.xero_invoices.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    mock = await db.mock_xero_invoices.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    proof = []
    proof_col = getattr(db, "job_invoices", None)
    if proof_col is not None:
        proof = await proof_col.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    invs = real + mock + proof
    invs.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return invs[:200]

# ---------- Xero OAuth connect / callback / disconnect + integration status & polling ----------
def _xero_state_token(owner_id: str) -> str:
    return jwt.encode(
        {"sub": owner_id, "purpose": "xero_oauth",
         "exp": datetime.now(timezone.utc) + timedelta(minutes=10)},
        JWT_SECRET, algorithm=JWT_ALG,
    )

def _verify_xero_state(state: str) -> Optional[str]:
    try:
        p = jwt.decode(state, JWT_SECRET, algorithms=[JWT_ALG])
        return p.get("sub") if p.get("purpose") == "xero_oauth" else None
    except jwt.PyJWTError:
        return None

@api.get("/auth/xero/connect")
async def xero_connect(tech=Depends(require_owner)):
    """Return the Xero authorize URL for the owner to begin the OAuth flow."""
    if not xero_enabled():
        raise HTTPException(400, "Xero is not configured. Set XERO_CLIENT_ID, XERO_CLIENT_SECRET and XERO_REDIRECT_URI.")
    params = {
        "response_type": "code", "client_id": XERO_CLIENT_ID,
        "redirect_uri": XERO_REDIRECT_URI, "scope": XERO_SCOPES,
        "state": _xero_state_token(tech["id"]),
    }
    return {"authorize_url": f"{XERO_AUTH_URL}?{urlencode(params)}"}

@api.get("/auth/xero/callback")
async def xero_callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    """OAuth redirect target. Exchanges the code, stores tokens + tenant, redirects back to the app."""
    base = (XERO_POST_CONNECT_REDIRECT or "/settings").split("?")[0]

    def _redirect(status_str):
        return RedirectResponse(url=f"{base}?xero={status_str}", status_code=302)

    if error or not code or not state:
        return _redirect("error")
    owner_id = _verify_xero_state(state)
    if not owner_id:
        return _redirect("error")
    try:
        token = await asyncio.to_thread(_xero_token_request, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": XERO_REDIRECT_URI,
        })
        conns = await asyncio.to_thread(_xero_connections, token["access_token"])
        if not conns:
            return _redirect("error")
        await _xero_store_tokens(owner_id, token, tenant_id=conns[0]["tenantId"], org_name=conns[0].get("tenantName"))
        logger.info(f"[XERO] Connected org '{conns[0].get('tenantName')}' for owner {owner_id}")
        return _redirect("connected")
    except Exception as e:
        logger.error(f"[XERO] OAuth callback failed: {e}")
        return _redirect("error")

@api.post("/auth/xero/disconnect")
async def xero_disconnect(tech=Depends(require_owner)):
    await db.technicians.update_one({"id": tech["id"]}, {"$set": {
        "xero_connected": False, "xero_access_token": None, "xero_refresh_token": None,
        "xero_token_expiry": None, "xero_tenant_id": None, "xero_org_name": None,
    }})
    return {"ok": True}

@api.get("/integrations/status")
async def integrations_status(tech=Depends(require_owner)):
    owner = await _xero_owner()
    connected = xero_owner_connected(owner)
    growth_status = {"enabled": False, "contact_count": 0, "counts_by_circle": {}}
    if GROWTH_MODULE_ENABLED:
        counts_by_circle = {}
        for circle in ("top5", "key50", "vital100", "prospect"):
            counts_by_circle[circle] = await db.partner_contacts.count_documents(
                {"circle": circle, "is_active": True})
        growth_status = {
            "enabled": True,
            "contact_count": sum(counts_by_circle.values()),
            "counts_by_circle": counts_by_circle,
        }
    return {
        "xero": {
            "configured": xero_enabled(),
            "connected": connected,
            "org_name": (owner or {}).get("xero_org_name"),
            "mode": "live" if connected else ("ready" if xero_enabled() else "mock"),
        },
        "google_maps": {
            "configured": google_maps_enabled(),
            "connected": google_maps_enabled(),  # API key only — no separate OAuth connect step
            "mode": "live" if google_maps_enabled() else "mock",
            "routes": await routes_budget_snapshot(),
        },
        "twilio": {"configured": False, "connected": False, "mode": "mock"},
        "google_calendar": {"configured": False, "connected": False, "mode": "deferred"},
        "growth": growth_status,
        "assist": {
            "configured": bool(GOOGLE_API_KEY),
            "enabled": ASSIST_MODULE_ENABLED,
            "mode": "live" if ASSIST_MODULE_ENABLED else
                    ("disabled" if GOOGLE_API_KEY else "unconfigured"),
        },
    }

_XERO_STATUS_MAP = {"DRAFT": "draft", "SUBMITTED": "sent", "AUTHORISED": "sent", "PAID": "paid", "VOIDED": "voided"}

@api.post("/integrations/xero/poll")
async def xero_poll(tech=Depends(require_owner)):
    """Poll Xero for invoice status changes (DRAFT→AUTHORISED→PAID) and update jobs. Spec: every ~4h."""
    if not xero_enabled():
        return {"updated": 0, "detail": "Xero not configured"}
    owner = await _xero_owner()
    if not xero_owner_connected(owner):
        return {"updated": 0, "detail": "Xero not connected"}
    try:
        access = await _xero_access_token(owner)
    except Exception as e:
        return {"updated": 0, "detail": f"token error: {e}"}
    tenant = owner["xero_tenant_id"]
    jobs = await db.jobs.find({"invoice_id": {"$nin": [None, ""]}},
                              {"_id": 0, "id": 1, "invoice_id": 1, "invoice_status": 1}).to_list(500)
    updated = 0
    for j in jobs:
        inv_id = j.get("invoice_id") or ""
        if inv_id.startswith("XERO-"):  # mock invoice id — skip
            continue
        try:
            inv = await asyncio.to_thread(_xero_get_invoice, access, tenant, inv_id)
        except Exception as e:
            logger.error(f"[XERO] poll failed for {inv_id}: {e}")
            continue
        if not inv:
            continue
        new_status = _XERO_STATUS_MAP.get(inv.get("Status", ""), j.get("invoice_status"))
        if new_status and new_status != j.get("invoice_status"):
            await db.jobs.update_one({"id": j["id"]}, {"$set": {"invoice_status": new_status, "updated_at": iso(now_utc())}})
            await db.xero_invoices.update_one({"invoice_id": inv_id}, {"$set": {"status": inv.get("Status", "")}})
            updated += 1
    return {"updated": updated}

# ---------- New-booking alerts ----------
async def dismiss_new_booking_alert(job_id: str) -> None:
    """Mark this job's unseen new-booking alerts seen.

    Other jobs' alerts stay unseen. A missing alerts collection is ignored so
    a cancel still succeeds on older doubles that do not mount one.
    """
    if not job_id:
        return
    store = getattr(db, "new_booking_alerts", None)
    if store is None:
        return
    try:
        await store.update_many(
            {"job_id": job_id, "seen_at": None},
            {"$set": {"seen_at": iso(now_utc())}},
        )
    except Exception as exc:
        logger.warning("could not dismiss new-booking alert for %s: %s", job_id, exc)


async def _alerts_for_open_jobs(alerts: list) -> list:
    """Drop notices for jobs that are already cancelled or declined.

    A cancel or decline that happened before this write still leaves seen_at
    empty. Those notices are not new bookings anymore. Other unseen alerts stay.
    """
    if not alerts:
        return []
    ids = [alert.get("job_id") for alert in alerts if alert.get("job_id")]
    jobs_store = getattr(db, "jobs", None)
    closed = set()
    by_id = {}
    if jobs_store is not None and ids:
        try:
            rows = await jobs_store.find(
                {"id": {"$in": ids}},
                {"_id": 0, "id": 1, "status": 1, "scheduled_start": 1, "price": 1,
                 "shop_name": 1, "vehicle_year": 1, "vehicle_make": 1, "vehicle_model": 1},
            ).to_list(len(ids))
        except Exception as exc:
            logger.warning("could not check jobs for new-booking alerts: %s", exc)
            rows = []
        closed = {
            row.get("id") for row in rows
            if row.get("status") in ("cancelled", "declined")
        }
        by_id = {row.get("id"): row for row in rows}
    fresh = []
    for alert in alerts:
        job_id = alert.get("job_id")
        if job_id in closed:
            continue
        fresh.append(_alert_with_current_job(alert, by_id.get(job_id)))
    return fresh


def _alert_with_current_job(alert: dict, job: dict | None) -> dict:
    """The notice the owner sees. Time and status come from the job now.

    The stored alert keeps the time from the original booking. A shop edit
    changes the job and leaves that snapshot alone.
    """
    if not job:
        return alert
    current = dict(alert)
    if job.get("scheduled_start"):
        current["scheduled_start"] = job["scheduled_start"]
    status = job.get("status")
    if status:
        current["status"] = status
        current["status_label"] = owner_status_label(status)
    vehicle = _vehicle_line(job)
    if vehicle:
        current["vehicle"] = vehicle
    if job.get("shop_name"):
        current["shop_name"] = job["shop_name"]
    if job.get("price") is not None:
        current["price"] = job["price"]
    return current


@api.get("/notifications/new-bookings")
async def new_booking_alerts(tech=Depends(require_owner)):
    """Returns unseen new-booking alerts for the owner."""
    alerts = await db.new_booking_alerts.find(
        {"owner_id": tech["id"], "seen_at": None},
        {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    alerts = await _alerts_for_open_jobs(alerts)
    return {"count": len(alerts), "alerts": alerts}

@api.post("/notifications/mark-seen")
async def mark_alerts_seen(tech=Depends(require_owner)):
    """Mark all unseen new-booking alerts as seen for this owner."""
    now = iso(now_utc())
    res = await db.new_booking_alerts.update_many(
        {"owner_id": tech["id"], "seen_at": None},
        {"$set": {"seen_at": now}}
    )
    return {"marked": res.modified_count}

def _tech_public(person: dict) -> dict:
    return public_staff(person)

def _check_routing_fields(fields: dict):
    radius = fields.get("service_radius_miles")
    if radius is not None and float(radius) <= 0:
        raise HTTPException(400, "Service area must be greater than 0 miles, or left blank.")
    slot = fields.get("slot_minutes")
    if slot is not None and int(slot) <= 0:
        raise HTTPException(400, "Slot length must be greater than 0.")
    cap = fields.get("max_jobs")
    if cap is not None and int(cap) <= 0:
        raise HTTPException(400, "Max jobs must be greater than 0.")
    start, end = fields.get("day_start"), fields.get("day_end")
    if start and end and start >= end:
        raise HTTPException(400, "Day start must be before day end.")
    duration = fields.get("job_duration_minutes")
    if duration is not None and not (10 <= int(duration) <= 90):
        raise HTTPException(400, "Job length must be between 10 and 90 minutes.")
    buffer = fields.get("buffer_minutes")
    if buffer is not None and not (0 <= int(buffer) <= 90):
        raise HTTPException(400, "Buffer must be between 0 and 90 minutes.")
    extra = fields.get("same_day_max_extra_drive_minutes")
    if extra is not None and int(extra) < 0:
        raise HTTPException(400, "Extra drive limit cannot be negative.")
    later = fields.get("same_day_max_later_finish_minutes")
    if later is not None and int(later) < 0:
        raise HTTPException(400, "Later-finish limit cannot be negative.")
    cutoff = fields.get("same_day_cutoff")
    if cutoff:
        parts = str(cutoff).split(":")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            raise HTTPException(400, "Cutoff must be HH:MM.")
        hour, minute = int(parts[0]), int(parts[1])
        if hour > 23 or minute > 59:
            raise HTTPException(400, "Cutoff must be HH:MM.")
    over = fields.get("same_day_over_limit")
    if over is not None and over not in ("pending", "hide"):
        raise HTTPException(400, "Choose approval or hide when a same-day time is over the limit.")

@api.put("/settings/drive")
async def update_drive_settings(body: DriveSettingsIn, tech=Depends(require_owner)):
    """Owner limits for Routes spend and the rush-hour multiplier. No messages."""
    incoming = {key: value for key, value in body.model_dump().items() if value is not None}
    if "rush_multiplier" in incoming and not (1 <= float(incoming["rush_multiplier"]) <= 3):
        raise HTTPException(400, "Rush multiplier must be between 1 and 3.")
    for key in ("pro_daily_limit", "essentials_daily_limit"):
        if key in incoming and int(incoming[key]) < 0:
            raise HTTPException(400, "Daily route limit cannot be negative.")
    current = await load_drive_settings()
    current.update(incoming)
    await db.app_settings.update_one({"_id": "drive"}, {"$set": current}, upsert=True)
    return await routes_budget_snapshot()

@api.get("/routing-techs")
async def list_routing_techs_route(tech=Depends(require_owner)):
    people = await db.technicians.find(
        {"role": {"$in": ["owner", "technician"]}},
        {"_id": 0, "password_hash": 0},
    ).to_list(50)
    return [_tech_public(person) for person in people]

@api.post("/routing-techs")
async def create_routing_tech(body: RoutingTechIn, tech=Depends(require_owner)):
    """Add a technician with a geocoded home base. Does not send SMS or email."""
    if not body.name.strip() or not body.home_address.strip():
        raise HTTPException(400, "Name and home address are required.")
    _check_routing_fields(body.model_dump())
    try:
        geo = await geocode_for_regeocode(body.home_address.strip())
    except (GoogleMapsError, requests.RequestException):
        raise HTTPException(400, "Could not locate that home address.")
    used = []
    for person in await db.technicians.find({}, {"_id": 0, "color": 1}).to_list(50):
        if person.get("color"):
            used.append(person["color"])
    tech_id = gen_id()
    doc = {
        "id": tech_id,
        "name": body.name.strip(),
        "email": f"tech-{tech_id}@technicians.invalid",
        "phone": body.phone,
        "role": "technician",
        "home_address": body.home_address.strip(),
        "home_lat": geo["lat"],
        "home_lng": geo["lng"],
        "service_radius_miles": body.service_radius_miles,
        "day_start": body.day_start,
        "day_end": body.day_end,
        "slot_minutes": body.slot_minutes,
        "max_jobs": body.max_jobs,
        "job_duration_minutes": body.job_duration_minutes,
        "buffer_minutes": body.buffer_minutes,
        "same_day_bookings_enabled": body.same_day_bookings_enabled,
        "same_day_cutoff": body.same_day_cutoff,
        "same_day_max_extra_drive_minutes": body.same_day_max_extra_drive_minutes,
        "same_day_max_later_finish_minutes": body.same_day_max_later_finish_minutes,
        "same_day_over_limit": body.same_day_over_limit,
        "is_active": True,
        "routes_jobs": True,
        "color": next_tech_color(used),
        "password_hash": hash_password(secrets.token_urlsafe(24)),
        "created_at": iso(now_utc()),
    }
    await db.technicians.insert_one(doc.copy())
    doc.pop("password_hash", None)
    return _tech_public(doc)

@api.put("/routing-techs/{tech_id}")
async def update_routing_tech(tech_id: str, body: RoutingTechUpdate, tech=Depends(require_owner)):
    """Edit a home base or service area. Only an owner or hired technician. No messages."""
    person = await db.technicians.find_one({"id": tech_id}, {"_id": 0})
    if not person or person.get("role") not in ("owner", "technician"):
        raise HTTPException(404, "Technician not found")
    update = body.model_dump(exclude_unset=True)
    _check_routing_fields(update)
    turning_off = update.get("is_active") is False or update.get("routes_jobs") is False
    if turning_off:
        still = [p for p in await load_routing_techs() if p.get("id") != tech_id]
        if not still:
            raise HTTPException(400, "At least one technician has to cover the valley.")
    if update.get("clear_service_radius"):
        update["service_radius_miles"] = None
    update.pop("clear_service_radius", None)
    if update.get("home_address") and update["home_address"].strip() != (person.get("home_address") or "").strip():
        try:
            geo = await geocode_for_regeocode(update["home_address"].strip())
        except (GoogleMapsError, requests.RequestException):
            raise HTTPException(400, "Could not locate that home address.")
        update["home_address"] = update["home_address"].strip()
        update["home_lat"] = geo["lat"]
        update["home_lng"] = geo["lng"]
    if not update:
        return _tech_public(person)
    update["updated_at"] = iso(now_utc())
    await db.technicians.update_one({"id": tech_id}, {"$set": update})
    fresh = await db.technicians.find_one({"id": tech_id}, {"_id": 0, "password_hash": 0})
    return _tech_public(fresh)

# ---------- Job reorder with drive-time recalc ----------
@api.post("/jobs/reorder")
async def reorder_jobs(data: ReorderIn, tech=Depends(require_owner)):
    if not data.technician_id and not data.zone:
        raise HTTPException(400, "technician_id is required")
    try:
        d = datetime.strptime(data.date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "Invalid date")
    day_start, day_end = business_day_bounds(d)
    if data.technician_id:
        person = await db.technicians.find_one({"id": data.technician_id}, {"_id": 0, "password_hash": 0})
        if not person:
            raise HTTPException(404, "Technician not found")
        schedule = tech_schedule(person)
        origin_home = (
            (person["home_lat"], person["home_lng"])
            if person.get("home_lat") is not None else (CALEB_HOME["lat"], CALEB_HOME["lng"])
        )
        scope = {"technician_id": data.technician_id}
    else:
        schedule = {
            "day_start": ZONES[data.zone]["start"],
            "day_end": ZONES[data.zone]["end"],
            "slot_minutes": ZONES[data.zone]["slot_minutes"],
            "max_jobs": ZONES[data.zone]["max_jobs"],
        }
        origin_home = (CALEB_HOME["lat"], CALEB_HOME["lng"])
        scope = {"zone": data.zone}
    # Fetch jobs in scope
    jobs = await db.jobs.find({
        "id": {"$in": data.ordered_job_ids},
        **scope,
        "scheduled_start": {"$gte": iso(day_start), "$lt": iso(day_end)},
        "status": {"$nin": ["cancelled", "complete", "declined", "requested"]},
    }, {"_id": 0}).to_list(100)
    by_id = {j["id"]: j for j in jobs}
    if set(data.ordered_job_ids) - set(by_id.keys()):
        raise HTTPException(400, "Some job IDs are invalid or not reorderable")
    # Sequential recalc from this technician's day start, anchored at their home.
    cursor, zone_end_dt = zone_window(
        d, parse_time_str(schedule["day_start"]), parse_time_str(schedule["day_end"]),
    )
    origin = origin_home
    updates = []
    for seq, jid in enumerate(data.ordered_job_ids, start=1):
        j = by_id[jid]
        dm = await get_drive_time(origin[0], origin[1], j["job_lat"], j["job_lng"], depart_at=cursor)
        # Earliest start = cursor + drive, rounded up to next 15-min boundary
        earliest = cursor + timedelta(minutes=dm["duration_minutes"])
        minute = (earliest.minute // 15) * 15
        if earliest.minute % 15 != 0 or earliest.second > 0:
            minute += 15
        if minute >= 60:
            earliest = earliest.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        else:
            earliest = earliest.replace(minute=minute, second=0, microsecond=0)
        new_start = clamp_start_to_business_day(earliest, d)
        if new_start is None:
            raise HTTPException(400, "Reorder would place a job outside this day.")
        new_end = new_start + timedelta(minutes=schedule["slot_minutes"])
        if new_end > zone_end_dt:
            raise HTTPException(400, "Reorder would push job past zone end. Try a different order.")
        updates.append({
            "id": jid,
            "scheduled_start": iso(new_start),
            "scheduled_end": iso(new_end),
            "drive_time_minutes": dm["duration_minutes"],
            "sequence_order": seq,
        })
        cursor = new_end
        origin = (j["job_lat"], j["job_lng"])
    # Persist
    for u in updates:
        await db.jobs.update_one({"id": u["id"]}, {"$set": {
            "scheduled_start": u["scheduled_start"], "scheduled_end": u["scheduled_end"],
            "drive_time_minutes": u["drive_time_minutes"], "sequence_order": u["sequence_order"],
            "updated_at": iso(now_utc()),
        }})
    return {"updated": len(updates), "jobs": updates}

# ---------- Editable settings ----------
@api.put("/settings/pricing")
async def update_pricing(body: PricingUpdate, tech=Depends(require_owner)):
    d = body.model_dump(exclude_unset=True)
    for k, v in d.items():
        if k in STANDARD_PRICING and v is not None:
            STANDARD_PRICING[k]["price"] = float(v)
    await save_pricing()
    return [{"calibration_type": k, **v} for k, v in STANDARD_PRICING.items()]

def _wholesale_payload() -> dict:
    from billing import TRIP_FEE_DOLLARS
    keys = ("static", "dynamic", "dual", "triple", "tesla")
    return {
        "standard": {key: STANDARD_PRICING[key]["price"] for key in keys},
        "realfast": dict(SPECIAL_WHOLESALE["realfast"]),
        "preferred": dict(SPECIAL_WHOLESALE["preferred"]),
        "trip_fee": TRIP_FEE_DOLLARS,
    }

class WholesaleCard(BaseModel):
    static: float
    dynamic: float
    dual: float
    triple: float
    tesla: float

class WholesaleUpdate(BaseModel):
    realfast: WholesaleCard
    preferred: WholesaleCard

@api.get("/reference/wholesale-rates")
async def get_wholesale_rates(tech=Depends(require_owner)):
    """Standard booking rates, plus the Real Fast and Preferred wholesale cards."""
    return _wholesale_payload()

@api.put("/settings/wholesale-rates")
async def update_wholesale_rates(body: WholesaleUpdate, tech=Depends(require_owner)):
    """Owner edits the Real Fast and Preferred cards. Standard stays on the pricing screen."""
    global SPECIAL_WHOLESALE
    data = {"realfast": body.realfast.model_dump(), "preferred": body.preferred.model_dump()}
    for card in data.values():
        for value in card.values():
            if float(value) < 0:
                raise HTTPException(400, "Rates cannot be negative.")
    SPECIAL_WHOLESALE = merge_special_rates(data)
    await db.app_settings.update_one(
        {"_id": "wholesale_rates"},
        {"$set": {"data": SPECIAL_WHOLESALE, "updated_at": iso(now_utc())}},
        upsert=True,
    )
    return _wholesale_payload()

@api.put("/settings/zones/{zone_key}")
async def update_zone(zone_key: str, body: ZoneUpdate, tech=Depends(require_owner)):
    if zone_key not in ZONES:
        raise HTTPException(404, "Zone not found")
    d = body.model_dump(exclude_unset=True)
    # A zero or negative length makes offered_slot_starts step by nothing and loop forever.
    if d.get("slot_minutes") is not None and d["slot_minutes"] <= 0:
        raise HTTPException(400, "slot_minutes must be greater than 0")
    for k, v in d.items():
        if k in ZONES[zone_key] and v is not None:
            ZONES[zone_key][k] = v
    await save_zones()
    return list(ZONES.values())

# ---------- Email (Resend) ----------
async def send_email(to: str, subject: str, html: str, kind: str = "transactional", meta: Optional[dict] = None, reply_to: Optional[str] = None):
    """Send transactional email via Resend. Gracefully falls back to DB log if no key.

    Shop and customer mail does not come through here while testing. That mail
    uses _send_booking_message, which holds it in email_outbox.
    reply_to is the address a reply should reach. Blank uses the owner email.
    """
    reply = reply_to if reply_to is not None else owner_notify_email()
    log = {
        "id": gen_id(), "to": to, "from": SENDER_EMAIL, "reply_to": reply, "subject": subject,
        "html": html, "kind": kind, "meta": meta or {}, "sent_at": iso(now_utc()),
        "delivered": False, "provider_id": None, "error": None,
    }
    if not RESEND_API_KEY:
        log["error"] = "No RESEND_API_KEY configured — saved to admin_notifications for manual send"
        await db.admin_notifications.insert_one({**log, "subject": f"[MANUAL SEND] {subject}"})
        logger.info(f"[MOCK EMAIL → {to}] {subject}")
        return log
    try:
        import asyncio
        payload = {"from": SENDER_EMAIL, "to": [to], "subject": subject, "html": html}
        if reply:
            payload["reply_to"] = reply
        result = await asyncio.to_thread(resend_sdk.Emails.send, payload)
        log["delivered"] = True
        log["provider_id"] = result.get("id") if isinstance(result, dict) else None
        await db.email_log.insert_one(log)
        return log
    except Exception as e:
        log["error"] = str(e)
        await db.email_log.insert_one(log)
        logger.error(f"Resend send failed: {e}")
        return log

async def _issue_invite(shop: dict, recipient_email: str, previous_id: Optional[str] = None) -> dict:
    """14-day invite. The link always comes from FRONTEND_URL, never the browser origin."""
    token = secrets.token_urlsafe(24)
    try:
        register_url = invite_register_url(resolve_frontend_url(FRONTEND_URL, PUBLIC_SITE_URL), token)
        link_error = None
    except ValueError as exc:
        register_url = None
        link_error = str(exc)
        logger.error("[EMAIL] %s", link_error)
    invite = {
        "id": gen_id(), "shop_id": shop["id"], "shop_name": shop["name"],
        "recipient_email": recipient_email, "token": token,
        "status": "pending",
        "created_at": iso(now_utc()),
        "expires_at": iso(now_utc() + timedelta(days=14)),
        "registered_at": None, "shop_user_id": None,
        "previous_invite_id": previous_id,
        "email_status": "failed",
        "email_error": link_error,
        "register_url": register_url,
    }
    if register_url:
        log = await _send_booking_message({
            "to": recipient_email,
            "subject": f"Set up {shop['name']} with The Calibration Crew",
            "html": invite_email_html(shop["name"], register_url),
            "kind": "invite",
            "reply_to": owner_notify_email(),
            "meta": {"invite_id": invite["id"], "shop_id": shop["id"]},
        }, "shop")
        if log and log.get("delivered"):
            invite["email_status"] = "sent"
            invite["email_error"] = None
        elif log and log.get("audience"):
            invite["email_status"] = "held"
            invite["email_error"] = None
        else:
            invite["email_status"] = "failed"
            invite["email_error"] = (log or {}).get("error") or "Email was not delivered."
    await db.invites.insert_one(invite.copy())
    return invite


# ---------- Shop user auth + portal endpoints ----------
@api.post("/invites")
async def create_invite(body: InviteCreateIn, tech=Depends(require_owner)):
    shop = await db.shops.find_one({"id": body.shop_id}, {"_id": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    # body.origin is ignored on purpose. A preview URL must not land in a shop inbox.
    return public_invite(await _issue_invite(shop, str(body.recipient_email)))


@api.post("/invites/{invite_id}/resend")
async def resend_invite(invite_id: str, tech=Depends(require_owner)):
    """New 14-day token. The previous token stops working."""
    old = await db.invites.find_one({"id": invite_id})
    if not old:
        raise HTTPException(404, "Invitation not found")
    if old.get("status") == "registered":
        raise HTTPException(400, "This shop already finished registration. Send a password reset instead.")
    shop = await db.shops.find_one({"id": old["shop_id"]}, {"_id": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    await db.invites.update_one({"id": invite_id}, {"$set": {"status": "revoked", "revoked_at": iso(now_utc())}})
    return public_invite(await _issue_invite(shop, old["recipient_email"], previous_id=invite_id))

@api.get("/invites")
async def list_invites(page: int = 1, page_size: int = 50, tech=Depends(require_owner)):
    """Every invite, newest first, one page at a time. The raw token is not included."""
    invites = await owner_documents(db.invites, limit=None, sort_key="created_at", reverse=True)
    rows = [public_invite(row) for row in invites]
    page_rows, total, page, page_size = slice_page(rows, page, page_size)
    held = sum(1 for row in rows if row.get("email_status") == "held")
    logger.info("[INVITES] owner list %s held %s", total, held)
    return {"invites": page_rows, "total": total, "page": page, "page_size": page_size}

def _invite_unusable(inv: dict) -> Optional[dict]:
    if inv.get("status") == "revoked":
        return {"code": "revoked", "message": "This link was replaced. Request a new one."}
    if inv.get("status") not in (None, "pending"):
        return {"code": "used", "message": "This link was already used."}
    if inv.get("expires_at") and inv["expires_at"] < iso(now_utc()):
        return {"code": "expired", "message": "This link has expired."}
    return None


@api.get("/public/invites/{token}")
async def public_invite_lookup(token: str):
    inv = await db.invites.find_one({"token": token}, {"_id": 0})
    if not inv:
        raise HTTPException(404, detail={"code": "missing", "message": "Invitation not found"})
    problem = _invite_unusable(inv)
    if problem:
        raise HTTPException(400, detail=problem)
    shop = await db.shops.find_one({"id": inv["shop_id"]},
        {"_id": 0, "name": 1, "address": 1, "contact_phone": 1})
    return {
        **inv, "shop": shop,
        "agreement_version": AGREEMENT_VERSION,
        "agreement_paragraphs": AGREEMENT_PARAGRAPHS,
        "agreement_sections": AGREEMENT_SECTIONS,
        "owner_phone": OWNER_PHONE,
    }


@api.post("/public/invites/{token}/request-new")
async def request_new_invite(token: str, request: Request):
    _attempt_limited(
        request, "invite-request", INVITE_REQUEST_ATTEMPT_LIMIT, INVITE_REQUEST_WINDOW_SECONDS,
        INVITE_REQUEST_LIMIT_MESSAGE,
    )
    inv = await db.invites.find_one({"token": token})
    if not inv:
        raise HTTPException(404, "Invitation not found")
    shop = await db.shops.find_one({"id": inv["shop_id"]}, {"_id": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    if inv.get("status") == "pending":
        await db.invites.update_one({"id": inv["id"]}, {"$set": {"status": "revoked", "revoked_at": iso(now_utc())}})
    created = await _issue_invite(shop, inv["recipient_email"], previous_id=inv["id"])
    if created.get("email_status") == "failed":
        raise HTTPException(502, detail={
            "code": "email_failed",
            "message": created.get("email_error") or "We could not email a new link.",
            "owner_phone": OWNER_PHONE,
        })
    if created.get("email_status") == "held":
        return {
            "ok": True, "held": True, "owner_phone": OWNER_PHONE,
            "message": "The new link is in Email preview. Shop email is off, so it was not sent.",
        }
    return {"ok": True, "message": "A new link is on the way.", "owner_phone": OWNER_PHONE}


@api.post("/public/invites/{token}/register")
async def register_shop_user(token: str, body: ShopUserRegisterIn, request: Request):
    if not body.terms_agreed:
        raise HTTPException(400, "You must agree to the terms")
    if not (body.terms_signature or "").strip():
        raise HTTPException(400, "Type your name to sign.")
    if not body.charge_accepted:
        raise HTTPException(400, "Accept the charge terms to continue.")
    pw_problem = password_error(body.password)
    if pw_problem:
        raise HTTPException(400, pw_problem)
    inv = await db.invites.find_one({"token": token})
    if not inv:
        raise HTTPException(400, "Invitation invalid or expired")
    problem = _invite_unusable(inv)
    if problem:
        raise HTTPException(400, problem["message"])
    existing = await db.shop_users.find_one({"email": inv["recipient_email"].lower()})
    if existing:
        raise HTTPException(400, "An account already exists for this email")
    user_id = gen_id()
    stripe_customer_id = None
    stripe_error = None
    client = get_stripe()
    if client:
        try:
            stripe_customer_id = await asyncio.to_thread(
                stripe_create_customer, client,
                email=inv["recipient_email"], name=body.full_name, shop_id=inv["shop_id"],
            )
        except Exception as exc:
            stripe_error = str(exc)
            logger.error("[STRIPE] customer create failed: %s", exc)
    else:
        stripe_error = "Stripe is not configured. Set STRIPE_SECRET_KEY to a test key."
        logger.error("[STRIPE] %s", stripe_error)
    signed_at = iso(now_utc())
    su = {
        "id": user_id, "email": inv["recipient_email"].lower(),
        "full_name": body.full_name.strip(),
        "password_hash": hash_password(body.password),
        "shop_id": inv["shop_id"], "shop_name": inv["shop_name"],
        "stripe_customer_id": stripe_customer_id,
        "stripe_payment_method_id": None,
        "card_brand": None, "card_last4": None, "card_exp_month": None, "card_exp_year": None,
        "terms_signature": body.terms_signature.strip(),
        "terms_signed_at": signed_at,
        "agreement_version": AGREEMENT_VERSION,
        "agreement_text": agreement_text(),
        "agreement_ip": _client_ip(request),
        "agreement_user_agent": request.headers.get("user-agent", ""),
        "charge_terms_accepted_at": signed_at,
        "charge_authorization_text": CHARGE_ACCEPTANCE_TEXT,
        "charge_authorization_ip": _client_ip(request),
        "charge_authorization_user_agent": request.headers.get("user-agent", ""),
        "charge_authorization_accepted_at": None,
        "is_active": True,
        "created_at": signed_at,
    }
    await db.shop_users.insert_one(su.copy())
    await db.invites.update_one({"token": token}, {"$set": {
        "status": "registered", "registered_at": signed_at, "shop_user_id": user_id,
    }})
    setup = None
    checkout_url = None
    if client and stripe_customer_id and FRONTEND_URL:
        try:
            setup = await asyncio.to_thread(
                create_setup_intent, client,
                customer_id=stripe_customer_id, shop_user_id=user_id, shop_id=inv["shop_id"],
            )
            checkout_url = await asyncio.to_thread(
                create_checkout_setup, client,
                customer_id=stripe_customer_id, shop_user_id=user_id,
                success_url=app_link(FRONTEND_URL, "/portal/setup-return?session_id={CHECKOUT_SESSION_ID}"),
                cancel_url=app_link(FRONTEND_URL, "/portal/setup-return?cancelled=1"),
            )
        except Exception as exc:
            stripe_error = str(exc)
            logger.error("[STRIPE] card setup was not created: %s", exc)
    token_jwt = make_portal_token(user_id)
    return {
        "shop_user_id": user_id, "token": token_jwt,
        "stripe_client_secret": (setup or {}).get("client_secret"),
        "stripe_checkout_url": checkout_url,
        "stripe_unavailable": not (setup or checkout_url),
        "stripe_error": stripe_error,
        "agreement_version": AGREEMENT_VERSION,
    }


async def _audit_card_change(shop_id, shop_user_id, action, previous_last4, new_last4, brand) -> None:
    """Brand and last4 only. Never a card number, CVC, or client secret."""
    col = getattr(db, "card_changes", None)
    if col is None or not shop_id:
        return
    await col.insert_one({
        "id": gen_id(),
        "shop_id": shop_id,
        "shop_user_id": shop_user_id,
        "action": action,
        "previous_last4": previous_last4,
        "card_last4": new_last4,
        "card_brand": brand,
        "at": iso(now_utc()),
    })


def _card_fields(card: dict, customer_id: Optional[str]) -> dict:
    return {
        "stripe_customer_id": customer_id or card.get("stripe_customer_id"),
        "stripe_payment_method_id": card.get("stripe_payment_method_id"),
        "card_brand": card.get("card_brand"),
        "card_last4": card.get("card_last4"),
        "card_exp_month": card.get("card_exp_month"),
        "card_exp_year": card.get("card_exp_year"),
        "card_status": card.get("card_status") or "active",
        "updated_at": iso(now_utc()),
    }


async def _store_card(su: dict, card: dict, *, action: str = "saved") -> dict:
    """Write the verified card on the shop and on this user. Clears a failed-charge block."""
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0}) or {}
    previous_last4 = shop.get("card_last4") if shop.get("card_last4") is not None else su.get("card_last4")
    customer_id = card.get("stripe_customer_id") or su.get("stripe_customer_id") or shop.get("stripe_customer_id")
    fields = _card_fields(card, customer_id)
    await db.shop_users.update_one({"id": su["id"]}, {"$set": fields})
    await db.shops.update_one({"id": su["shop_id"]}, {"$set": {
        **fields,
        "billing_card_backfilled": True,
        "unresolved_charge_failure": False,
    }})
    await _audit_card_change(
        su["shop_id"], su.get("id"), action, previous_last4, fields.get("card_last4"), fields.get("card_brand"),
    )
    await _apply_pending_charge_acceptance(su)
    return await db.shop_users.find_one({"id": su["id"]}, {"_id": 0, "password_hash": 0})


async def _apply_pending_charge_acceptance(su: dict) -> None:
    """Record charge acceptance once a card exists, the same moment signup uses.

    Signup writes charge_authorization_accepted_at in the create request, and
    only when the shop accepted the charge terms and the card saved. An invite
    accepts those terms on the setup form, then saves the card in a later
    request. The agreement signature is not that acceptance. A shop that already
    signed and already has a card stays unset until they accept in Settings.
    """
    if su.get("charge_authorization_accepted_at") or not su.get("charge_terms_accepted_at"):
        return
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0}) or {}
    if shop.get("charge_authorization_accepted_at"):
        await db.shop_users.update_one({"id": su["id"]}, {"$set": {
            "charge_authorization_accepted_at": shop["charge_authorization_accepted_at"],
        }})
        return
    accepted_at = iso(now_utc())
    await db.shop_users.update_one({"id": su["id"]}, {"$set": {
        "charge_authorization_accepted_at": accepted_at,
        "charge_authorization_text": su.get("charge_authorization_text") or CHARGE_ACCEPTANCE_TEXT,
    }})
    await db.shops.update_one({"id": su["shop_id"]}, {"$set": {
        "charge_authorization_accepted_at": accepted_at,
    }})
    try:
        await _send_signup_finished(
            {**shop, "id": su["shop_id"], "name": shop.get("name") or su.get("shop_name") or "Your shop"},
            su.get("email") or "",
        )
    except Exception as exc:
        logger.error("[EMAIL] welcome after card save failed: %s", exc)


async def _clear_saved_card(shop_id: str, previous_last4, brand) -> None:
    """The card is gone in Stripe. Booking stays closed until a new one is verified."""
    fields = {
        "stripe_payment_method_id": None,
        "card_brand": None,
        "card_last4": None,
        "card_exp_month": None,
        "card_exp_year": None,
        "card_status": "removed",
        "updated_at": iso(now_utc()),
    }
    await db.shops.update_one({"id": shop_id}, {"$set": {**fields, "billing_card_backfilled": True}})
    users_col = getattr(db, "shop_users", None)
    if users_col is not None:
        users = await users_col.find({"shop_id": shop_id}, {"_id": 0}).to_list(50)
        for user in users:
            if user.get("stripe_payment_method_id"):
                await users_col.update_one({"id": user["id"]}, {"$set": fields})
    await _audit_card_change(shop_id, None, "removed", previous_last4, None, brand)


async def _load_setup_intent(client, intent_id: str) -> dict:
    try:
        return await asyncio.to_thread(retrieve_setup_intent, client, intent_id)
    except Exception as exc:
        logger.error("[STRIPE] could not read setup intent: %s", exc)
        raise HTTPException(400, "That card setup could not be confirmed.")


async def _commit_verified_card(client, su: dict, intent: dict, *, action: str = "replaced") -> dict:
    """Attach a succeeded card SetupIntent, make it the default, then detach the previous card."""
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0}) or {}
    customer_id = su.get("stripe_customer_id") or shop.get("stripe_customer_id")
    if not customer_id:
        intent_customer = intent.get("customer")
        if isinstance(intent_customer, dict):
            intent_customer = intent_customer.get("id")
        meta = intent.get("metadata") or {}
        same_shop = meta.get("shop_id") in (None, "", su.get("shop_id"))
        if intent_customer and meta.get("shop_user_id") == su.get("id") and same_shop:
            customer_id = intent_customer
            su = {**su, "stripe_customer_id": customer_id}
        else:
            raise HTTPException(400, "That card setup is not for this shop.")
    try:
        checked = verified_card(intent, customer_id=customer_id, shop_id=su.get("shop_id"))
    except CardSetupError as exc:
        raise HTTPException(400, str(exc))
    previous = shop.get("stripe_payment_method_id") or su.get("stripe_payment_method_id")
    if previous and previous == checked["stripe_payment_method_id"]:
        fresh = await db.shop_users.find_one({"id": su["id"]}, {"_id": 0, "password_hash": 0})
        return fresh or su
    try:
        card = await asyncio.to_thread(
            save_payment_method, client,
            customer_id=customer_id, payment_method_id=checked["stripe_payment_method_id"],
        )
    except Exception as exc:
        logger.error("[STRIPE] could not save card: %s", exc)
        raise HTTPException(502, "Could not save that card.")
    card["stripe_customer_id"] = customer_id
    fresh = await _store_card(su, card, action=action)
    if previous and previous != card.get("stripe_payment_method_id"):
        try:
            await asyncio.to_thread(detach_payment_method, client, previous)
        except Exception as exc:
            logger.warning("[STRIPE] could not detach the previous card: %s", exc)
    return fresh


@api.post("/portal/setup-intent")
async def portal_setup_intent(su=Depends(get_current_shop_user)):
    """Start or replace the card. Creates the Stripe customer if signup could not."""
    client = get_stripe()
    if client is None:
        raise HTTPException(400, "Stripe is not configured. Set STRIPE_SECRET_KEY to a test key.")
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0, "stripe_customer_id": 1}) or {}
    customer_id = su.get("stripe_customer_id") or shop.get("stripe_customer_id")
    if not customer_id:
        try:
            customer_id = await asyncio.to_thread(
                stripe_create_customer, client,
                email=su["email"], name=su.get("full_name") or su["email"], shop_id=su["shop_id"],
            )
        except Exception as exc:
            logger.error("[STRIPE] customer create failed: %s", exc)
            raise HTTPException(502, "Could not start card setup.")
        await db.shop_users.update_one({"id": su["id"]}, {"$set": {"stripe_customer_id": customer_id}})
        await db.shops.update_one({"id": su["shop_id"]}, {"$set": {"stripe_customer_id": customer_id}})
        su = {**su, "stripe_customer_id": customer_id}
    try:
        setup = await asyncio.to_thread(
            create_setup_intent, client,
            customer_id=customer_id, shop_user_id=su["id"], shop_id=su["shop_id"],
        )
    except Exception as exc:
        logger.error("[STRIPE] setup intent failed: %s", exc)
        raise HTTPException(502, "Could not start card setup.")
    return {"client_secret": setup["client_secret"]}


@api.post("/portal/complete-setup-intent")
async def portal_complete_setup_intent(body: SetupIntentCompleteIn, su=Depends(get_current_shop_user)):
    """Save the card after Stripe redirects back from 3-D Secure."""
    client = get_stripe()
    if client is None:
        raise HTTPException(400, "Stripe is not configured.")
    intent = await _load_setup_intent(client, body.setup_intent_id)
    fresh = await _commit_verified_card(client, su, intent, action="replaced")
    return {
        "status": "complete",
        "shop_user": public_shop_user(fresh),
        "needs_acceptance": not (fresh or {}).get("charge_authorization_accepted_at"),
        "acceptance_text": CHARGE_ACCEPTANCE_TEXT,
    }


@api.post("/portal/payment-method")
async def portal_save_payment_method(body: PaymentMethodIn, su=Depends(get_current_shop_user)):
    """Replace the card. The body is a SetupIntent id, not a payment method id."""
    client = get_stripe()
    if client is None:
        raise HTTPException(400, "Card setup is not available yet.")
    intent = await _load_setup_intent(client, body.setup_intent_id)
    fresh = await _commit_verified_card(client, su, intent, action="replaced")
    return {
        "status": "complete",
        "shop_user": public_shop_user(fresh),
        "needs_acceptance": not (fresh or {}).get("charge_authorization_accepted_at"),
        "acceptance_text": CHARGE_ACCEPTANCE_TEXT,
    }


@api.delete("/portal/payment-method")
async def portal_remove_payment_method(su=Depends(get_current_shop_user)):
    """A shop cannot end up with no card. Replacing the card is the only change."""
    raise HTTPException(400, "Replace the card in Settings. A shop cannot remove its only card.")


@api.post("/portal/accept-charge")
async def portal_accept_charge(body: AcceptChargeIn, request: Request, su=Depends(get_current_shop_user)):
    if not body.accepted:
        raise HTTPException(400, "Accept the card agreement to finish setup.")
    shop_card = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0, "stripe_payment_method_id": 1})
    if not su.get("stripe_payment_method_id") and not (shop_card or {}).get("stripe_payment_method_id"):
        raise HTTPException(400, "Save a card before accepting.")
    accepted_at = iso(now_utc())
    await db.shop_users.update_one({"id": su["id"]}, {"$set": {
        "charge_authorization_accepted_at": accepted_at,
        "charge_authorization_text": CHARGE_ACCEPTANCE_TEXT,
        "charge_authorization_ip": _client_ip(request),
        "charge_authorization_user_agent": request.headers.get("user-agent", ""),
    }})
    await db.shops.update_one({"id": su["shop_id"]}, {"$set": {
        "charge_authorization_accepted_at": accepted_at,
    }})
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0})
    fresh = await db.shop_users.find_one({"id": su["id"]}, {"_id": 0, "password_hash": 0})
    if shop and not su.get("charge_authorization_accepted_at"):
        await _send_signup_finished(shop, fresh["email"])
    return {"shop_user": public_shop_user(fresh)}


@api.get("/portal/stripe-setup-status")
async def portal_stripe_setup_status(session_id: str, su=Depends(get_current_shop_user)):
    """Called after Stripe Checkout redirect to confirm and persist the payment method."""
    client = get_stripe()
    if client is None:
        raise HTTPException(400, "Stripe is not configured.")
    try:
        session = await asyncio.to_thread(retrieve_setup_checkout, client, session_id)
    except Exception as exc:
        logger.error("[STRIPE] could not read setup session: %s", exc)
        raise HTTPException(400, "That card setup could not be confirmed.")
    session_customer = session.get("customer")
    if isinstance(session_customer, dict):
        session_customer = session_customer.get("id")
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0, "stripe_customer_id": 1}) or {}
    expected = su.get("stripe_customer_id") or shop.get("stripe_customer_id")
    if not expected or session_customer != expected:
        raise HTTPException(400, "That card setup is not for this shop.")
    setup_intent = session.get("setup_intent") or {}
    if not isinstance(setup_intent, dict) or setup_intent.get("status") != "succeeded":
        return {"status": "incomplete", "session_status": session.get("status")}
    fresh = await _commit_verified_card(client, su, setup_intent, action="replaced")
    return {
        "status": "complete",
        "shop_user": public_shop_user(fresh),
        "needs_acceptance": not (fresh or {}).get("charge_authorization_accepted_at"),
        "acceptance_text": CHARGE_ACCEPTANCE_TEXT,
    }

@api.post("/portal/auth/login")
async def portal_login(body: ShopUserLoginIn, request: Request):
    _login_blocked(request, "portal-login", body.email)
    su = await db.shop_users.find_one({"email": body.email.lower()})
    if not su or not verify_password(body.password, su.get("password_hash", "")):
        _note_login_failure(request, "portal-login", body.email)
        raise HTTPException(401, "Invalid email or password")
    if not su.get("is_active", True):
        raise HTTPException(403, "Account disabled")
    token = make_portal_token(su["id"])
    return {"token": token, "shop_user_id": su["id"], "full_name": su["full_name"],
            "shop_name": su["shop_name"], "shop_id": su["shop_id"],
            "has_payment_method": bool(su.get("stripe_payment_method_id"))}

@api.get("/portal/me")
async def portal_me(su=Depends(get_current_shop_user)):
    shop = await db.shops.find_one({"id": su["shop_id"]}, {"_id": 0})
    shown = None
    if shop is not None:
        gate = await _booking_gate_for_shop(shop)
        shown = client_shop({
            **shop,
            "prices": quoted_prices(shop),
            "booking_open": gate["allowed"],
            "booking_message": gate["message"],
        })
    return {
        "shop_user": public_shop_user(su),
        "shop": shown,
        "setup": booking_gate(shop or {}, su),
        "site_url": FRONTEND_URL,
    }


@api.post("/portal/auth/forgot-password")
async def portal_forgot_password(body: ForgotPasswordIn, request: Request):
    """Always the same reply. A one-time link is emailed when the account exists."""
    _attempt_limited(
        request, "forgot-password", FORGOT_ATTEMPT_LIMIT, FORGOT_WINDOW_SECONDS,
        FORGOT_LIMIT_MESSAGE, identity=body.email,
    )
    su = await db.shop_users.find_one({"email": body.email.lower()})
    if su:
        token = secrets.token_urlsafe(24)
        await db.password_resets.insert_one({
            "id": gen_id(), "token": token, "shop_user_id": su["id"],
            "email": su["email"], "created_at": iso(now_utc()),
            "expires_at": iso(now_utc() + timedelta(hours=1)), "used_at": None,
        })
        try:
            link = app_link(FRONTEND_URL, f"/portal/reset/{token}")
        except ValueError:
            link = None
            logger.error("[EMAIL] FRONTEND_URL is not set. Password reset was not emailed.")
        if link:
            await _send_booking_message({
                "to": su["email"],
                "subject": "Reset your CalibrationOS password",
                "html": f"<p>This link works once and expires in one hour.</p><p><a href=\"{link}\">Choose a new password</a></p>",
                "kind": "password_reset",
                "reply_to": owner_notify_email(),
            }, "shop")
    return {"ok": True, "message": "If that email has an account, a reset link is on the way."}


@api.post("/portal/auth/reset-password")
async def portal_reset_password(body: ResetPasswordIn):
    pw_problem = password_error(body.password)
    if pw_problem:
        raise HTTPException(400, pw_problem)
    reset = await db.password_resets.find_one({"token": body.token, "used_at": None})
    if not reset or reset.get("expires_at", "") < iso(now_utc()):
        raise HTTPException(400, "This reset link is not valid. Request a new one.")
    await db.shop_users.update_one(
        {"id": reset["shop_user_id"]},
        {"$set": {"password_hash": hash_password(body.password), "updated_at": iso(now_utc())}},
    )
    await db.password_resets.update_one({"id": reset["id"]}, {"$set": {"used_at": iso(now_utc())}})
    return {"ok": True}


@api.get("/public/agreement")
async def public_agreement():
    return {
        "version": AGREEMENT_VERSION,
        "paragraphs": AGREEMENT_PARAGRAPHS,
        "sections": AGREEMENT_SECTIONS,
        "acceptance": CHARGE_ACCEPTANCE_TEXT,
        "password_min_length": PASSWORD_MIN_LENGTH,
        "password_rule": PASSWORD_RULE,
    }


@api.get("/public/site")
async def public_site():
    return {"owner_phone": OWNER_PHONE, "owner_email": owner_notify_email(), "site_url": FRONTEND_URL}


def _attempt_limited(
    request: Request, kind: str, limit: int, window_seconds: int, message: str,
    identity: Optional[str] = None,
) -> None:
    """Counted per network and, when it matters, per email. Every call counts."""
    ip = _client_ip(request) or "unknown"
    if rate_limit_exceeded(f"{kind}:ip:{ip}", limit=limit, window_seconds=window_seconds):
        raise HTTPException(status_code=429, detail=message)
    ident = (identity or "").strip().lower()
    if ident and rate_limit_exceeded(f"{kind}:id:{ident}", limit=limit, window_seconds=window_seconds):
        raise HTTPException(status_code=429, detail=message)


def _login_bucket(request: Request, kind: str, email: str) -> str:
    """Wrong passwords for this email from this network. Not the email alone."""
    ip = _client_ip(request) or "unknown"
    ident = (email or "").strip().lower()
    return f"{kind}:{ip}:{ident}"


def _login_blocked(request: Request, kind: str, email: str) -> None:
    """Stop a network that already failed too often. Does not count this call."""
    if rate_limit_exceeded(
        _login_bucket(request, kind, email),
        limit=LOGIN_ATTEMPT_LIMIT,
        window_seconds=LOGIN_WINDOW_SECONDS,
        record=False,
    ):
        raise HTTPException(status_code=429, detail=LOGIN_LIMIT_MESSAGE)


def _note_login_failure(request: Request, kind: str, email: str) -> None:
    rate_limit_exceeded(
        _login_bucket(request, kind, email),
        limit=LOGIN_ATTEMPT_LIMIT,
        window_seconds=LOGIN_WINDOW_SECONDS,
    )


def _signup_limited(request: Request, kind: str, limit: int) -> None:
    ip = _client_ip(request) or "unknown"
    if rate_limit_exceeded(f"{kind}:{ip}", limit=limit, window_seconds=SIGNUP_WINDOW_SECONDS):
        raise HTTPException(429, "Too many attempts from this network. Wait an hour and try again, or call the office.")


async def _send_signup_finished(shop: dict, email: str) -> None:
    """Welcome the shop and tell the owner. Shop mail still follows SHOP_EMAILS_ENABLED."""
    try:
        portal_url = app_link(FRONTEND_URL, "/portal/login")
    except ValueError:
        portal_url = "/portal/login"
        logger.error("[EMAIL] FRONTEND_URL is not set, welcome email has a relative portal link.")
    await _send_booking_message({
        "to": email,
        "subject": f"You're set — {shop['name']}",
        "html": welcome_email_html(shop["name"], portal_url),
        "kind": "welcome",
        "reply_to": owner_notify_email(),
        "meta": {"shop_id": shop["id"]},
    }, "shop")
    await send_email(
        owner_notify_email(),
        f"{shop['name']} finished signup",
        f"<p>{shop['name']} finished signup. They book from the shop portal after they log in: {portal_url}</p>",
        kind="signup_finished",
        meta={"shop_id": shop["id"]},
    )


@api.post("/public/card-setup")
async def public_card_setup(request: Request):
    """SetupIntent for the signup page. No shop is created."""
    _signup_limited(request, "card-setup", CARD_SETUP_ATTEMPT_LIMIT)
    client = get_stripe()
    if client is None:
        return {
            "stripe_unavailable": True,
            "message": f"Card setup is not available right now. Try again, or call {OWNER_PHONE}.",
        }
    try:
        setup = await asyncio.to_thread(create_anonymous_setup_intent, client)
    except Exception as exc:
        logger.error("[STRIPE] signup setup intent failed: %s", exc)
        return {
            "stripe_unavailable": True,
            "message": f"Card setup did not start. Try again, or call {OWNER_PHONE}.",
        }
    return {"client_secret": setup.get("client_secret"), "setup_intent_id": setup.get("id"), "stripe_unavailable": False}


@api.post("/public/card-setup/complete")
async def public_card_setup_complete(body: SetupIntentCompleteIn, request: Request):
    """Confirm a signup SetupIntent after a redirect. The shop is created by the next call.

    The response does not include a payment method id. POST /public/shops reads
    the SetupIntent itself.
    """
    _signup_limited(request, "card-setup", CARD_SETUP_ATTEMPT_LIMIT)
    client = get_stripe()
    if client is None:
        raise HTTPException(400, "Stripe is not configured.")
    intent = await _load_setup_intent(client, body.setup_intent_id)
    try:
        verified_card(intent, purpose="shop_signup")
    except CardSetupError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "setup_intent_id": body.setup_intent_id}


async def _prepare_public_shop(body: PublicShopIn):
    """Signup checks shared by the pre-check and by create. Does not write or charge.

    Address confirmation is raised before a duplicate email, matching create, so a
    free-typed address does not reveal that the email is already on file.
    """
    if not (body.contact_name or "").strip():
        raise HTTPException(400, {"contact_name": "Contact name is required."})
    if not body.terms_agreed or not (body.terms_signature or "").strip():
        raise HTTPException(400, "Sign the agreement to create the shop.")
    if not body.charge_accepted:
        raise HTTPException(400, "Accept the card charge terms to create the shop.")
    pw_problem = password_error(body.password)
    if pw_problem:
        raise HTTPException(400, pw_problem)
    errors = shop_contact_errors(
        name=body.shop_name, phone=body.mobile, email=body.email, address=body.address,
    )
    if errors:
        raise HTTPException(400, errors)
    email = canonical_email(body.email)
    geo = await _checked_shop_address(
        body.address, body.address_confirmed, body.confirmed_address, body.place_id,
    )
    shops, users = await _duplicate_lists()
    dupes = duplicate_fields(body.shop_name, email, shops, users)
    if "email" in dupes:
        raise HTTPException(status_code=409, detail={
            "code": "duplicate_email",
            "message": "That email already has a shop account. Log in, or reset the password.",
            "login_path": "/portal/login",
            "forgot_path": "/portal/forgot",
        })
    if "name" in dupes and not body.second_location:
        raise HTTPException(status_code=409, detail={
            "code": "duplicate_name",
            "message": "A shop with this name is already on file. Check the box if this is a second location.",
        })
    return email, geo


@api.post("/public/shops/check")
async def public_check_shop(body: PublicShopIn, request: Request):
    """Duplicate email, duplicate name, and address confirmation before the card is confirmed.

    Same status codes and detail objects as POST /public/shops. Uses that route's
    rate limit so this is not a second way to learn whether an email is on file.
    Does not create a shop and does not require a card.
    """
    _signup_limited(request, "public-shop", SIGNUP_ATTEMPT_LIMIT)
    await _prepare_public_shop(body)
    return {"ok": True}


async def _signup_card(client, setup_intent_id: Optional[str], email: str, name: str, shop_id: str) -> dict:
    """Verify the signup SetupIntent, then attach it. Delete the customer if attach fails."""
    if not setup_intent_id:
        raise HTTPException(400, "Save a card to create the shop.")
    intent = await _load_setup_intent(client, setup_intent_id)
    try:
        checked = verified_card(intent, purpose="shop_signup")
    except CardSetupError as exc:
        raise HTTPException(400, str(exc))
    customer_id = None
    try:
        customer_id = await asyncio.to_thread(
            stripe_create_customer, client, email=email, name=name, shop_id=shop_id,
        )
        card = await asyncio.to_thread(
            save_payment_method, client,
            customer_id=customer_id, payment_method_id=checked["stripe_payment_method_id"],
        )
        card["stripe_customer_id"] = customer_id
        return card
    except Exception as exc:
        logger.error("[STRIPE] signup card was not saved: %s", exc)
        if customer_id:
            try:
                await asyncio.to_thread(delete_customer, client, customer_id)
            except Exception as delete_exc:
                logger.error("[STRIPE] could not delete the unused customer: %s", delete_exc)
        raise HTTPException(502, "Could not save that card. Try another card, or call the office.")


@api.post("/public/shops")
async def public_create_shop(body: PublicShopIn, request: Request):
    """Create the shop, the shop user, and the signed agreement. Returns a portal JWT."""
    _signup_limited(request, "public-shop", SIGNUP_ATTEMPT_LIMIT)
    email, geo = await _prepare_public_shop(body)

    client = get_stripe()
    card = None
    stripe_error = None
    stripe_unavailable = client is None
    shop_id = gen_id()
    user_id = gen_id()
    if client is not None:
        card = await _signup_card(client, body.setup_intent_id, email, body.contact_name.strip(), shop_id)

    signed_at = iso(now_utc())
    shop = {
        "id": shop_id,
        "name": body.shop_name.strip(),
        "contact_name": body.contact_name.strip(),
        "contact_phone": normalize_phone(body.mobile),
        "contact_email": email,
        "address": geo.get("formatted_address") or body.address.strip(),
        "formatted_address": geo.get("formatted_address"),
        "city": None, "state": "AZ", "zip": None,
        "lat": geo["lat"], "lng": geo["lng"],
        "geocode_source": geo.get("source") or "google",
        "zone": detect_zone(geo["lng"]),
        "place_id": body.place_id,
        "booking_link_token": secrets.token_hex(16),
        "pricing_tier": "standard",
        "wholesale_schedule": "standard",
        "terms_signed_at": signed_at,
        "terms_signed_by": body.terms_signature.strip(),
        "requires_billing_setup": True,
        "stripe_customer_id": (card or {}).get("stripe_customer_id"),
        "stripe_payment_method_id": (card or {}).get("stripe_payment_method_id"),
        "card_brand": (card or {}).get("card_brand"),
        "card_last4": (card or {}).get("card_last4"),
        "card_exp_month": (card or {}).get("card_exp_month"),
        "card_exp_year": (card or {}).get("card_exp_year"),
        "card_status": "active" if card else None,
        "billing_card_backfilled": True,
        "unresolved_charge_failure": False,
        "charge_authorization_accepted_at": signed_at if card else None,
        "status": "active",
        "signup_source": "self_serve",
        "second_location": bool(body.second_location),
        "flagged": bool(body.second_location),
        "flag_reason": "second_location" if body.second_location else None,
        "notes": None,
        "created_at": signed_at,
        "updated_at": signed_at,
    }
    accepted_at = signed_at if card else None
    su = {
        "id": user_id,
        "email": email,
        "full_name": body.contact_name.strip(),
        "password_hash": hash_password(body.password),
        "shop_id": shop_id,
        "shop_name": shop["name"],
        "stripe_customer_id": (card or {}).get("stripe_customer_id"),
        "stripe_payment_method_id": (card or {}).get("stripe_payment_method_id"),
        "card_brand": (card or {}).get("card_brand"),
        "card_last4": (card or {}).get("card_last4"),
        "card_exp_month": (card or {}).get("card_exp_month"),
        "card_exp_year": (card or {}).get("card_exp_year"),
        "card_status": "active" if card else None,
        "terms_signature": body.terms_signature.strip(),
        "terms_signed_at": signed_at,
        "agreement_version": AGREEMENT_VERSION,
        "agreement_text": agreement_text(),
        "agreement_ip": _client_ip(request),
        "agreement_user_agent": request.headers.get("user-agent", ""),
        "charge_authorization_accepted_at": accepted_at,
        "charge_authorization_text": CHARGE_ACCEPTANCE_TEXT if accepted_at else None,
        "charge_authorization_ip": _client_ip(request) if accepted_at else None,
        "charge_authorization_user_agent": request.headers.get("user-agent", "") if accepted_at else None,
        "is_active": True,
        "created_at": signed_at,
    }
    await db.shops.insert_one(shop.copy())
    await db.shop_users.insert_one(su.copy())
    saved_shop = await db.shops.find_one({"id": shop_id}, {"_id": 0})
    if not saved_shop:
        logger.error("[SHOP SIGNUP] id %s was not readable after insert", shop_id)
        if client is not None and (card or {}).get("stripe_customer_id"):
            try:
                await asyncio.to_thread(delete_customer, client, card["stripe_customer_id"])
            except Exception as exc:
                logger.error("[STRIPE] could not delete the unused customer: %s", exc)
        raise HTTPException(500, "Could not save that shop. Call (480) 269-1329.")
    if card:
        await _audit_card_change(
            shop_id, user_id, "signup", None, card.get("card_last4"), card.get("card_brand"),
        )
    review_url = f"{PUBLIC_SITE_URL}/requests"
    html = (
        f"<p>{shop['contact_name']} created {shop['name']}.</p>"
        f"<ul><li>{shop['contact_phone']}</li><li>{shop['contact_email']}</li><li>{shop['address']}</li></ul>"
        f"<p><a href=\"{review_url}\">Review new shops</a></p>"
    )
    await send_email(
        owner_notify_email(),
        f"New shop — {shop['name']}",
        html, kind="shop_request", meta={"shop_id": shop_id},
    )
    if accepted_at:
        await _send_signup_finished(shop, email)
    token = make_portal_token(user_id)
    return {
        "token": token,
        "shop_user_id": user_id,
        "shop_id": shop_id,
        "shop_name": shop["name"],
        "full_name": su["full_name"],
        "has_payment_method": bool(card),
        "stripe_unavailable": stripe_unavailable,
        "stripe_error": stripe_error,
        "booking_open": booking_gate(shop, su)["allowed"],
        "shop_user": public_shop_user(su),
        "shop": client_shop(shop),
    }


@api.post("/public/contact")
async def public_contact(body: ContactIn, request: Request):
    _attempt_limited(
        request, "public-contact", CONTACT_ATTEMPT_LIMIT, CONTACT_WINDOW_SECONDS,
        CONTACT_LIMIT_MESSAGE, identity=body.email,
    )
    if not (body.name or "").strip() or not (body.message or "").strip():
        raise HTTPException(400, "Name and message are required.")
    if not canonical_email(body.email):
        raise HTTPException(400, "Enter a valid email.")
    html = (
        f"<p>From {body.name} ({canonical_email(body.email)})</p>"
        f"<p>Shop: {body.shop_name or '—'}</p><p>Phone: {body.phone or '—'}</p>"
        f"<p>{body.message}</p>"
    )
    log = await send_email(owner_notify_email(), f"Website message from {body.name}", html, kind="contact")
    return {"ok": True, "delivered": bool(log.get("delivered")), "message": "Caleb has your note."}


@api.post("/public/shop-requests")
async def create_shop_request(body: ShopRequestIn, request: Request):
    _attempt_limited(
        request, "shop-request", SHOP_REQUEST_ATTEMPT_LIMIT, SHOP_REQUEST_WINDOW_SECONDS,
        SHOP_REQUEST_LIMIT_MESSAGE,
    )
    if not (body.contact_name or "").strip():
        raise HTTPException(400, {"contact_name": "Contact name is required."})
    errors = shop_contact_errors(
        name=body.shop_name, phone=body.mobile, email=body.email, address=body.address,
    )
    if errors:
        raise HTTPException(400, errors)
    geo = await _checked_shop_address(
        body.address, body.address_confirmed, body.confirmed_address, body.place_id,
    )
    record = {
        "id": gen_id(),
        "shop_name": body.shop_name.strip(),
        "contact_name": body.contact_name.strip(),
        "mobile": normalize_phone(body.mobile),
        "email": canonical_email(body.email),
        "address": geo.get("formatted_address"),
        "formatted_address": geo.get("formatted_address"),
        "lat": geo["lat"], "lng": geo["lng"],
        "place_id": body.place_id,
        "zone": detect_zone(geo["lng"]),
        "status": "pending",
        "created_at": iso(now_utc()),
    }
    await db.shop_requests.insert_one(record.copy())
    saved = await db.shop_requests.find_one({"id": record["id"]}, {"_id": 0})
    if not saved:
        logger.error("[SHOP REQUEST] id %s was not readable after insert", record["id"])
        raise HTTPException(500, "Could not save that request. Call (480) 269-1329.")
    html = (
        f"<p>{record['contact_name']} at {record['shop_name']} asked for a shop account.</p>"
        f"<ul><li>{record['mobile']}</li><li>{record['email']}</li><li>{record['address']}</li></ul>"
        f"<p>Open Requests in CalibrationOS to approve and send the invite.</p>"
    )
    await send_email(
        owner_notify_email(),
        f"Shop account request — {record['shop_name']}",
        html, kind="shop_request", meta={"request_id": record["id"]},
    )
    return {"ok": True, "message": "Caleb will send your setup link shortly."}


_SHOP_REQUEST_FIELDS = (
    "id", "shop_name", "contact_name", "mobile", "email", "address",
    "formatted_address", "lat", "lng", "place_id", "zone", "status",
    "created_at", "shop_id", "invite_id", "decided_at",
)


def _public_shop_request(doc: dict) -> dict:
    """Plain JSON fields. Drops Mongo types the owner page does not render."""
    out = {}
    for key in _SHOP_REQUEST_FIELDS:
        if key not in doc or doc[key] is None:
            continue
        value = doc[key]
        if key in ("lat", "lng"):
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
        out[key] = value
    return out


@api.get("/shop-requests")
async def list_shop_requests(page: int = 1, page_size: int = 50, tech=Depends(require_owner)):
    """Every shop account request, newest first.

    Do not sort inside the query. A sorted find can use an index and leave out
    documents that are not in that index, which is an empty page for the owner
    even though the insert succeeded. Read the collection, then order here.
    """
    docs = await owner_documents(db.shop_requests, limit=None, sort_key="created_at", reverse=True)
    rows = [_public_shop_request(doc) for doc in docs]
    page_rows, total, page, page_size = slice_page(rows, page, page_size)
    logger.info("[SHOP REQUEST] owner list %s", total)
    return {"requests": page_rows, "total": total, "page": page, "page_size": page_size}


@api.post("/shop-requests/{request_id}/approve")
async def approve_shop_request(request_id: str, tech=Depends(require_owner)):
    """Create the shop and send the invite in one step."""
    req = await db.shop_requests.find_one({"id": request_id}, {"_id": 0})
    if not req:
        raise HTTPException(404, "Request not found")
    if req.get("status") != "pending":
        raise HTTPException(400, f"Request is already {req.get('status')}.")
    data = ShopIn(
        name=req["shop_name"], contact_name=req.get("contact_name"),
        contact_phone=req["mobile"], contact_email=req["email"],
        address=req["address"], address_confirmed=True, confirmed_address=req["address"],
        place_id=req.get("place_id"), acknowledge_duplicate=True,
    )
    geo = {
        "lat": req["lat"], "lng": req["lng"], "formatted_address": req["address"],
        "in_metro": True, "fallback": False,
    }
    shop = _shop_document(data, geo)
    # The owner approved an account, not another shop's card or Xero contact.
    # A name already on file is a second location, so completion will not
    # file the draft under that shop. The owner sets the card and the contact.
    shop["pricing_tier"] = "standard"
    shop["wholesale_schedule"] = "standard"
    shop["signup_source"] = "shop_request"
    shops, users = await _duplicate_lists()
    if "name" in duplicate_fields(shop.get("name"), shop.get("contact_email"), shops, users):
        shop["second_location"] = True
    await db.shops.insert_one(shop.copy())
    invite = await _issue_invite(shop, req["email"])
    await db.shop_requests.update_one({"id": request_id}, {"$set": {
        "status": "approved", "shop_id": shop["id"], "invite_id": invite["id"],
        "decided_at": iso(now_utc()),
    }})
    shown = public_invite(invite)
    logger.info(
        "[SHOPS] approved request %s shop %s invite %s email_status %s",
        request_id, shop.get("id"), invite.get("id"), shown.get("email_status"),
    )
    return {"shop": client_shop(shop), "invite": shown, "register_url": shown.get("register_url")}


@api.post("/shop-requests/{request_id}/decline")
async def decline_shop_request(request_id: str, tech=Depends(require_owner)):
    req = await db.shop_requests.find_one({"id": request_id})
    if not req:
        raise HTTPException(404, "Request not found")
    if req.get("status") != "pending":
        raise HTTPException(400, f"Request is already {req.get('status')}.")
    await db.shop_requests.update_one({"id": request_id}, {"$set": {
        "status": "declined", "decided_at": iso(now_utc()),
    }})
    return {"ok": True}


@api.get("/new-shops")
async def list_new_shops(tech=Depends(require_owner)):
    """Shops that created themselves. Pending requests stay on /shop-requests."""
    shops = await owner_documents(
        db.shops, query={"signup_source": "self_serve"}, limit=200,
        sort_key="created_at", reverse=True,
    )
    return [client_shop(shop) for shop in shops]


@api.post("/shops/{shop_id}/flag")
async def flag_shop(shop_id: str, body: ShopFlagIn, tech=Depends(require_owner)):
    shop = await db.shops.find_one({"id": shop_id})
    if not shop:
        raise HTTPException(404, "Shop not found")
    await db.shops.update_one({"id": shop_id}, {"$set": {
        "flagged": body.flagged,
        "flagged_at": iso(now_utc()) if body.flagged else None,
        "updated_at": iso(now_utc()),
    }})
    return {"id": shop_id, "flagged": body.flagged}


@api.post("/shops/{shop_id}/suspend")
async def suspend_shop(shop_id: str, body: ShopSuspendIn, tech=Depends(require_owner)):
    shop = await db.shops.find_one({"id": shop_id})
    if not shop:
        raise HTTPException(404, "Shop not found")
    status_value = "suspended" if body.suspended else "active"
    await db.shops.update_one({"id": shop_id}, {"$set": {
        "status": status_value, "updated_at": iso(now_utc()),
    }})
    return {"id": shop_id, "status": status_value}


@api.get("/billing/late-fees")
async def list_late_fees(tech=Depends(require_owner)):
    events = await db.billing_events.find({"kind": "late_fee"}, {"_id": 0}).sort("applied_at", -1).to_list(200)
    return {"events": events}


@api.post("/billing/late-fees/run")
async def run_late_fees_now(tech=Depends(require_owner)):
    return await run_late_fee_sweep()


@api.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    secret = _env("STRIPE_WEBHOOK_SECRET")
    if not secret:
        logger.error("[STRIPE] STRIPE_WEBHOOK_SECRET is not set. Refusing unsigned webhook.")
        raise HTTPException(503, "Webhook secret is not configured.")
    payload = await request.body()
    signature = request.headers.get("stripe-signature")
    try:
        event = stripe_sdk.Webhook.construct_event(payload, signature, secret)
    except Exception as exc:
        logger.warning("[STRIPE] webhook signature failed: %s", exc)
        raise HTTPException(400, "Invalid webhook signature.")
    data = event["data"]["object"]
    kind = event["type"]
    logger.info("[STRIPE] webhook %s", kind)
    if kind.startswith("payment_intent."):
        await _apply_payment_intent_event(kind, data)
    elif kind.startswith("invoice."):
        await _apply_invoice_event(kind, data)
    elif kind == "payment_method.detached":
        await _apply_payment_method_detached(data)
    elif kind == "setup_intent.succeeded":
        await _apply_setup_intent_succeeded(data)
    return {"received": True}


async def _apply_payment_method_detached(raw) -> None:
    """Clear the card only when the detached method is the one stored for the shop."""
    data = _stripe_obj(raw)
    pm_id = data.get("id")
    if not pm_id:
        return
    shops = await db.shops.find({"stripe_payment_method_id": pm_id}, {"_id": 0}).to_list(20)
    seen = set()
    for shop in shops:
        seen.add(shop.get("id"))
        await _clear_saved_card(shop["id"], shop.get("card_last4"), shop.get("card_brand"))
    users_col = getattr(db, "shop_users", None)
    if users_col is None:
        return
    users = await users_col.find({"stripe_payment_method_id": pm_id}, {"_id": 0}).to_list(20)
    for user in users:
        shop_id = user.get("shop_id")
        if shop_id and shop_id not in seen:
            seen.add(shop_id)
            await _clear_saved_card(shop_id, user.get("card_last4"), user.get("card_brand"))


async def _apply_setup_intent_succeeded(raw) -> None:
    """Save a card when Stripe says the SetupIntent succeeded for a known customer."""
    data = _stripe_obj(raw)
    customer_id = data.get("customer")
    if isinstance(customer_id, dict):
        customer_id = customer_id.get("id")
    intent_id = data.get("id")
    if not customer_id or not intent_id:
        return
    client = get_stripe()
    if client is None:
        logger.error("[STRIPE] setup_intent.succeeded was not saved. Stripe is not configured.")
        return
    try:
        intent = await asyncio.to_thread(retrieve_setup_intent, client, intent_id)
    except Exception as exc:
        logger.error("[STRIPE] could not read setup intent: %s", exc)
        raise HTTPException(500, "Could not save that card.")
    user = None
    users_col = getattr(db, "shop_users", None)
    if users_col is not None:
        user = await users_col.find_one({"stripe_customer_id": customer_id}, {"_id": 0, "password_hash": 0})
    shop = await db.shops.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
    if user and not shop:
        shop = await db.shops.find_one({"id": user.get("shop_id")}, {"_id": 0})
    if shop and not user:
        user = await _billing_user_for(shop.get("id"))
    if not shop or not user or user.get("shop_id") != shop.get("id"):
        return
    user = {**user, "stripe_customer_id": user.get("stripe_customer_id") or customer_id}
    try:
        await _commit_verified_card(client, user, intent, action="webhook")
    except HTTPException as exc:
        if exc.status_code >= 500:
            raise
        logger.warning("[STRIPE] setup_intent.succeeded ignored: %s", exc.detail)

def _for_portal(job: dict) -> dict:
    """A shop copy. The route hash and its stamp stay on the job, off the wire."""
    return {
        key: value for key, value in job.items()
        if key not in ("route_fingerprint", "route_plan_at")
    }


@api.get("/portal/jobs")
async def portal_jobs(su=Depends(get_current_shop_user)):
    """List ALL of this shop's jobs."""
    jobs = await db.jobs.find({"shop_id": su["shop_id"]}, {"_id": 0}).sort("scheduled_start", -1).to_list(500)
    return annotate_at_risk([_for_portal(job) for job in jobs])

@api.get("/portal/jobs/{job_id}")
async def portal_job_detail(job_id: str, su=Depends(get_current_shop_user)):
    job = await db.jobs.find_one({"id": job_id, "shop_id": su["shop_id"]}, {"_id": 0})
    if not job:
        raise HTTPException(404, "Job not found")
    docs = await db.documents.find({"job_id": job_id}, {"_id": 0, "data_b64": 0}).to_list(50)
    return {"job": _for_portal(job), "documents": docs}

@api.get("/portal/jobs/{job_id}/documents/{doc_id}/download")
async def portal_document_download(job_id: str, doc_id: str, su=Depends(get_current_shop_user)):
    job = await db.jobs.find_one({"id": job_id, "shop_id": su["shop_id"]})
    if not job:
        raise HTTPException(404, "Job not found")
    doc = await db.documents.find_one({"id": doc_id, "job_id": job_id})
    if not doc:
        raise HTTPException(404, "Document not found")
    binary = base64.b64decode(doc["data_b64"])
    quoted = quote(doc["file_name"])
    return Response(content=binary, media_type=doc.get("content_type", "application/octet-stream"),
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})

def _route_sort_key(job: dict):
    sequence = job.get("sequence_order")
    return (sequence is None, sequence if sequence is not None else 0, job.get("scheduled_start") or "")


def _other_stop(job: dict, route_order: int) -> dict:
    """A stop on the owner's route that belongs to another shop.

    The shop day view shows the time window only. Coordinates, the shop, the
    customer, the vehicle, the address, and the job id are left off.
    """
    return other_stop_payload(job, route_order)


@api.get("/portal/day-map")
async def portal_day_map(date_str: Optional[str] = None, su=Depends(get_current_shop_user)):
    """Every stop on the owner's route for one America/Phoenix civil date.

    Omitted, `date_str` is today's Phoenix date. This shop's jobs are returned
    in full. Another shop's stop is a time window and a route position.
    """
    if date_str:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    else:
        d = business_date()
    day_start, day_end = business_day_bounds(d)
    jobs = await db.jobs.find({
        "scheduled_start": {"$gte": iso(day_start), "$lt": iso(day_end)},
        "status": {"$nin": ["cancelled", "declined"]},
    }, {"_id": 0}).to_list(500)
    await _resequence_day(d, jobs)
    jobs.sort(key=_route_sort_key)
    own, others = [], []
    for route_order, job in enumerate(jobs, start=1):
        if job.get("shop_id") == su["shop_id"]:
            shown = _for_portal(job)
            shown["route_order"] = route_order
            own.append(shown)
        else:
            others.append(_other_stop(job, route_order))
    return {"own": annotate_at_risk(own), "others": others, "date": d.isoformat()}

async def _warranty_candidates_for(shop_id: str) -> list:
    found = await db.jobs.find(
        {"shop_id": shop_id, "status": "complete"}, {"_id": 0},
    ).sort("actual_completion", -1).to_list(500)
    return list_warranty_candidates(found, business_date())


@api.get("/portal/warranty-jobs")
async def portal_warranty_jobs(su=Depends(get_current_shop_user)):
    """This shop's completed jobs from the last 90 Phoenix days, for a warranty redo."""
    return await _warranty_candidates_for(su["shop_id"])


@api.get("/shops/{shop_id}/warranty-jobs")
async def owner_warranty_jobs(shop_id: str, tech=Depends(require_owner)):
    """Completed jobs the owner can link while editing one of this shop's jobs."""
    shop = await db.shops.find_one({"id": shop_id}, {"_id": 0, "password_hash": 0})
    if not shop:
        raise HTTPException(404, "Shop not found")
    return await _warranty_candidates_for(shop_id)


@api.post("/portal/book")
async def portal_book(data: BookingIn, su=Depends(get_current_shop_user)):
    """Booking through the portal. A booking-link token in the body is ignored."""
    shop = await db.shops.find_one({"id": su["shop_id"]})
    return await _book_job(shop, data)

# ---------- Owner: charge queue ----------
@api.get("/charge-queue")
async def charge_queue(tech=Depends(require_owner)):
    """Completed jobs from portal shops whose card is on file, not yet charged."""
    shops = await db.shops.find({}, {"_id": 0}).to_list(500)
    users = await db.shop_users.find({}, {"_id": 0, "password_hash": 0}).to_list(2000)
    users_by_shop = {}
    for user in users:
        users_by_shop.setdefault(user.get("shop_id"), []).append(user)
    ready = {}
    for shop in shops:
        user = pick_billing_user(users_by_shop.get(shop.get("id"), []))
        view = billing_view(shop, user)
        if (view.get("stripe_payment_method_id") or "").strip():
            ready[shop["id"]] = {**view, "email": (user or {}).get("email")}
    jobs = await db.jobs.find({
        "status": "complete",
        "shop_id": {"$in": list(ready.keys())},
        "charged_at": {"$exists": False},
    }, {"_id": 0}).sort("actual_completion", -1).to_list(200)
    enriched = []
    for j in jobs:
        if j.get("warranty_eligible"):
            continue
        view = ready.get(j["shop_id"], {})
        enriched.append({
            **j,
            "card_brand": view.get("card_brand"),
            "card_last4": view.get("card_last4"),
            "shop_user_email": view.get("email"),
        })
    return enriched

@api.post("/charge-queue/{job_id}/charge")
async def charge_job(job_id: str, tech=Depends(require_owner)):
    """Charge a completed job's card on file. Same path as Charge card now.

    The amount includes a late fee. The idempotency key is per attempt. A decline
    marks the invoice path; an unknown Stripe result does not.
    """
    fresh = await _owner_charge_saved_card(job_id)
    return {"status": "charged", "job": fresh}

@api.post("/charge-queue/{job_id}/skip")
async def skip_charge(job_id: str, body: SkipChargeIn, tech=Depends(require_owner)):
    """Mark a completed job as billed outside Stripe (e.g. invoiced manually) — leaves the queue."""
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(404, "Job not found")
    if job.get("charged_at"):
        raise HTTPException(400, "Job has already been charged or resolved.")
    await db.jobs.update_one({"id": job_id}, {
        "$set": {
            "charged_at": iso(now_utc()),
            "charge_method": "manual",
            "skip_reason": body.reason,
        },
        "$unset": {"charge_error": "", "charge_error_at": ""},
    })
    fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    return {"status": "skipped", "job": fresh}

# ---------- Email log ----------
@api.get("/email-log")
async def email_log(
    page: int = 1,
    page_size: int = 50,
    pending_page: int = 1,
    tech=Depends(require_owner),
):
    logs = await owner_documents(db.email_log, limit=None, sort_key="sent_at", reverse=True)
    pending = await owner_documents(
        db.admin_notifications,
        query={"subject": {"$regex": "^\\[MANUAL SEND\\]"}},
        limit=None,
        sort_key="sent_at",
        reverse=True,
    )
    sent, sent_total, page, page_size = slice_page(logs, page, page_size)
    pending_rows, pending_total, pending_page, _pending_size = slice_page(pending, pending_page, page_size)
    logger.info("[EMAIL LOG] owner list sent %s pending %s", sent_total, pending_total)
    return {
        "sent": sent,
        "pending_manual": pending_rows,
        "sent_total": sent_total,
        "pending_total": pending_total,
        "page": page,
        "page_size": page_size,
        "pending_page": pending_page,
    }

@api.get("/email-outbox")
async def list_email_outbox(page: int = 1, page_size: int = 50, tech=Depends(require_owner)):
    """One page of emails that were held instead of sent. Nothing here sends mail."""
    store = getattr(db, "email_outbox", None)
    if store is None:
        return {"emails": [], "total": 0, "page": 1, "page_size": 50}
    try:
        rows = await owner_documents(store, limit=None, sort_key="created_at", reverse=True)
    except Exception as exc:
        logger.warning("email outbox unreadable: %s", exc)
        return {"emails": [], "total": 0, "page": 1, "page_size": 50}
    shown = [
        {
            "id": row.get("id"),
            "to": row.get("to"),
            "subject": row.get("subject"),
            "body": row.get("body") or "",
            "created_at": row.get("created_at"),
            "audience": row.get("audience"),
            "kind": row.get("kind"),
        }
        for row in rows
    ]
    page_rows, total, page, page_size = slice_page(shown, page, page_size)
    return {"emails": page_rows, "total": total, "page": page, "page_size": page_size}

# ---------- Seed ----------
async def seed_data():
    # Owner — password comes from OWNER_PASSWORD (env). Outside production it falls back to a
    # known dev default so local runs and tests are unchanged; in production it is required.
    # The password is never written to the logs.
    owner_email = SEED_OWNER_EMAIL
    owner_pw = SEED_OWNER_PASSWORD or (None if IS_PRODUCTION else _DEV_OWNER_PASSWORD)
    existing = await db.technicians.find_one({"email": owner_email})
    if not existing:
        if owner_pw is None:
            logger.error(
                "[SECURITY] OWNER_PASSWORD is not set and APP_ENV=production — the owner account "
                "was NOT seeded. Set OWNER_PASSWORD in Emergent env and restart to create it."
            )
        else:
            owner = {
                "id": gen_id(), "name": "Caleb (Owner)", "email": owner_email,
                "phone": "+16025550101", "role": "owner",
                "home_zone": "east", "home_address": "Gilbert, AZ",
                "home_lat": CALEB_HOME["lat"], "home_lng": CALEB_HOME["lng"],
                "is_active": True,
                "password_hash": hash_password(owner_pw),
                "xero_connected": False, "xero_access_token": None, "xero_refresh_token": None,
                "xero_token_expiry": None, "xero_tenant_id": None, "xero_org_name": None,
                "google_calendar_connected": True,  # still mocked (out of scope for Step 1)
                "created_at": iso(now_utc()),
            }
            await db.technicians.insert_one(owner)
            logger.info(f"Seeded owner account: {owner_email}")
    elif SEED_OWNER_PASSWORD and not verify_password(SEED_OWNER_PASSWORD, existing.get("password_hash", "")):
        await db.technicians.update_one(
            {"id": existing["id"]}, {"$set": {"password_hash": hash_password(SEED_OWNER_PASSWORD)}}
        )
        logger.warning(f"[SECURITY] Rotated owner password to match OWNER_PASSWORD env for {owner_email}.")

    # Routing defaults for the owner. Never overwrites a home address they already saved,
    # and does not move existing appointment times.
    owner_doc = await db.technicians.find_one({"role": "owner"})
    if owner_doc:
        routing_updates = owner_routing_updates(owner_doc)
        if routing_updates:
            await db.technicians.update_one({"id": owner_doc["id"]}, {"$set": routing_updates})
        await db.jobs.update_many(
            {"$or": [{"technician_id": None}, {"technician_id": {"$exists": False}}]},
            {"$set": {"technician_id": owner_doc["id"]}},
        )

    # Demo shops (gated: on in dev, off in production unless SEED_DEMO_DATA=true)
    shop_count = await db.shops.count_documents({})
    if SEED_DEMO_DATA and shop_count == 0:
        demo_shops = [
            {"name": "Safelite — Gilbert", "address": "1234 E Williams Field Rd, Gilbert, AZ",
             "contact_name": "Dana", "contact_phone": "+16025550102", "contact_email": "gilbert@safelite.demo"},
            {"name": "AutoGlassNow — Goodyear", "address": "5678 W McDowell Rd, Goodyear, AZ",
             "contact_name": "Marcus", "contact_phone": "+16025550103", "contact_email": "goodyear@agn.demo",
             "pricing_tier": "custom", "custom_rate_static": 115.00, "custom_rate_dynamic": 115.00},
            {"name": "Glass Doctor — Mesa", "address": "9876 E Main St, Mesa, AZ",
             "contact_name": "Priya", "contact_phone": "+16025550104", "contact_email": "mesa@glassdoc.demo"},
        ]
        for s in demo_shops:
            # Deliberately mock, not geocode_address(): these are fake demo addresses (gated off
            # in production by SEED_DEMO_DATA) — no reason to spend a real Maps API call on them.
            geo = mock_geocode(s["address"])
            zone = detect_zone(geo["lng"])
            shop = {
                "id": gen_id(),
                "name": s["name"], "contact_name": s.get("contact_name"),
                "contact_phone": s.get("contact_phone"), "contact_email": s.get("contact_email"),
                "address": s["address"], "city": None, "state": "AZ", "zip": None,
                "lat": geo["lat"], "lng": geo["lng"], "zone": zone,
                "geocode_source": "fallback",
                "booking_link_token": secrets.token_hex(16),
                "pricing_tier": s.get("pricing_tier", "standard"),
                "custom_rate_static": s.get("custom_rate_static"),
                "custom_rate_dynamic": s.get("custom_rate_dynamic"),
                "custom_rate_dual": s.get("custom_rate_dual"),
                "custom_rate_triple": s.get("custom_rate_triple"),
                "custom_rate_tesla": s.get("custom_rate_tesla"),
                "terms_signed_at": iso(now_utc()), "terms_signed_by": "Demo Signer",
                "status": "active", "notes": None,
                "created_at": iso(now_utc()), "updated_at": iso(now_utc()),
            }
            await db.shops.insert_one(shop)
        logger.info(f"Seeded {len(demo_shops)} demo shops")

    # Module 9 seed: partner_contacts grounded in the real demo shops + the owner — not the
    # doc's aspirational 60-tech Phoenix list. key50/vital100 start empty; real partners get
    # added via the Growth UI once live.
    if GROWTH_MODULE_ENABLED:
        if await db.partner_contacts.count_documents({}) == 0:
            rank = 1
            shops_for_seed = await db.shops.find({}, {"_id": 0}).to_list(10)
            for s in shops_for_seed:
                if not s.get("contact_name"):
                    continue
                contact = PartnerContact(
                    shop_id=s["id"], first_name=s["contact_name"], last_name="(Shop Contact)",
                    role="owner", company_name=s["name"], phone=s.get("contact_phone"),
                    email=s.get("contact_email"), ecosystem="glass_shop",
                    circle="top5", circle_rank=rank,
                )
                await db.partner_contacts.insert_one(contact.model_dump())
                rank += 1
            owner_tech = await db.technicians.find_one({"role": "owner"})
            if owner_tech:
                internal = PartnerContact(
                    first_name=owner_tech["name"].split(" ")[0], last_name="(Owner)",
                    role="internal", company_name="Calibration Crew", phone=owner_tech.get("phone"),
                    email=owner_tech.get("email"), ecosystem="internal",
                    circle="top5", circle_rank=rank,
                )
                await db.partner_contacts.insert_one(internal.model_dump())
            logger.info("Seeded partner_contacts for Module 9 (Partner Growth Engine)")
        await enforce_grid_caps(db)  # idempotent safety net, cheap to run every startup

    await ensure_holidays()

def security_self_check():
    """Log deployment security posture at startup; fail closed in production on an unsafe secret."""
    warnings = []
    if JWT_SECRET == _DEV_JWT_SECRET:
        warnings.append("JWT_SECRET is the public dev default — set a strong random JWT_SECRET.")
    from safety import stripe_key_mode
    key_mode = stripe_key_mode(stripe_secret())
    if key_mode == "live" and not billing_enabled():
        logger.error(
            "[STRIPE] A live key is set but BILLING_ENABLED is off. That key will not be used. "
            "Use sk_test_ or rk_test_ until you turn billing on."
        )
        warnings.append("Live Stripe key ignored until BILLING_ENABLED is on. Use a test key.")
    elif not stripe_configured():
        warnings.append("STRIPE_SECRET_KEY is not a test key — card setup and charges stay off until sk_test_ or rk_test_ is set.")
    if not shop_emails_enabled():
        logger.info("[EMAIL] SHOP_EMAILS_ENABLED is off. Shop and customer mail is written to email_outbox.")
    if not billing_enabled():
        logger.info("[BILLING] BILLING_ENABLED is off. Completing a job will not charge a card, and late fees will not run.")
    sender_problem = sender_email_problem(SENDER_EMAIL)
    if sender_problem:
        logger.error("[EMAIL] %s", sender_problem)
        warnings.append(sender_problem)
    if not _env("FRONTEND_URL"):
        logger.info(
            "[EMAIL] FRONTEND_URL is not set. Invite, reset, and portal links use %s.",
            FRONTEND_URL,
        )
    if cors_allow_origins() == ["*"]:
        warnings.append("CORS_ORIGINS is '*' (any site) — set it to your app domain(s).")
    if IS_PRODUCTION and not SEED_OWNER_PASSWORD:
        warnings.append("OWNER_PASSWORD is not set — the owner login has no env-managed password.")

    if not warnings:
        logger.info("[SECURITY] Startup posture OK (env=%s).", APP_ENV)
    else:
        for w in warnings:
            logger.warning("[SECURITY] %s", w)
        # Refuse to expose a production deployment that is still signing tokens with the public
        # dev secret — anyone reading the repo could forge a login. Only trips once APP_ENV is
        # explicitly set to production, so development and CI are never affected.
        if IS_PRODUCTION and JWT_SECRET == _DEV_JWT_SECRET:
            raise RuntimeError(
                "Refusing to start in production with the default JWT_SECRET. "
                "Set JWT_SECRET (and OWNER_PASSWORD, CORS_ORIGINS) in the environment first."
            )


def _stripe_obj(data) -> dict:
    if isinstance(data, dict):
        return data
    if hasattr(data, "to_dict"):
        return data.to_dict()
    return {}


async def _apply_payment_intent_event(kind: str, raw) -> None:
    data = _stripe_obj(raw)
    job_id = (data.get("metadata") or {}).get("job_id")
    if not job_id:
        return
    job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
    if not job:
        return
    if kind == "payment_intent.succeeded":
        if job.get("charged_at"):
            return
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "charged_at": iso(now_utc()),
            "payment_status": "paid",
            "charge_method": "stripe",
            "stripe_payment_intent_id": data.get("id"),
            "charged_amount": round((data.get("amount") or 0) / 100, 2),
        }})
        await _set_unresolved_charge(job.get("shop_id"), False)
        logger.info("[STRIPE] payment_intent.succeeded for job %s", job_id)
        return
    if kind in ("payment_intent.payment_failed", "payment_intent.requires_action"):
        err = data.get("last_payment_error") or {}
        message = err.get("message") or (
            "Card requires authentication. Ask the shop to update the card."
            if kind.endswith("requires_action") else "Card declined."
        )
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "payment_status": "payment_failed",
            "charge_error": message,
            "charge_error_at": iso(now_utc()),
            "stripe_payment_intent_id": data.get("id"),
        }})
        shop = await db.shops.find_one({"id": job.get("shop_id")}) or {"name": job.get("shop_name"), "id": job.get("shop_id")}
        fresh = await db.jobs.find_one({"id": job_id}, {"_id": 0})
        await _set_unresolved_charge(job.get("shop_id"), True)
        await _notify_payment_failed(fresh, shop, message)
        logger.warning("[STRIPE] %s for job %s: %s", kind, job_id, message)


async def _apply_invoice_event(kind: str, raw) -> None:
    data = _stripe_obj(raw)
    meta = data.get("metadata") or {}
    job_id = meta.get("job_id")
    if not job_id:
        return
    if meta.get("kind") == "late_fee":
        if kind in ("invoice.paid", "invoice.payment_succeeded"):
            await db.jobs.update_one({"id": job_id}, {"$set": {"late_fee_paid_at": iso(now_utc())}})
        return
    if kind in ("invoice.paid", "invoice.payment_succeeded"):
        paid_at = iso(now_utc())
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "payment_status": "paid",
            "charged_at": paid_at,
            "invoice_status": "paid",
            "stripe_invoice_id": data.get("id") or None,
            "updated_at": paid_at,
        }})
        await _mark_job_invoice_paid(job_id, paid_at)
        await _set_unresolved_charge((await db.jobs.find_one({"id": job_id}, {"_id": 0, "shop_id": 1}) or {}).get("shop_id"), False)
        logger.info("[STRIPE] invoice paid for job %s", job_id)
    elif kind == "invoice.payment_failed":
        await db.jobs.update_one({"id": job_id}, {"$set": {
            "payment_status": "payment_failed",
            "invoice_status": "payment_failed",
            "charge_error": "Invoice payment failed.",
            "charge_error_at": iso(now_utc()),
        }})
        job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
        shop = await db.shops.find_one({"id": (job or {}).get("shop_id")}) or {"name": "Shop"}
        if job:
            await _set_unresolved_charge(job.get("shop_id"), True)
            await _notify_payment_failed(job, shop, "Invoice payment failed.")
    elif kind == "invoice.finalized":
        updates = {
            "stripe_invoice_id": data.get("id"),
            "invoice_url": data.get("hosted_invoice_url"),
        }
        current = await db.jobs.find_one(
            {"id": job_id},
            {"_id": 0, "invoice_status": 1, "payment_status": 1, "charged_at": 1},
        ) or {}
        if not (is_paid(current) or current.get("invoice_status") == "paid"):
            updates["invoice_status"] = data.get("status") or "open"
        await db.jobs.update_one({"id": job_id}, {"$set": updates})


async def run_late_fee_sweep() -> dict:
    """Add one $25 fee to each unpaid invoice-mode job past the 7-day grace.

    Safe to run every hour. A job that already has late_fee_applied_at is skipped,
    and the write itself requires that field to be missing. The sweep does nothing
    while BILLING_ENABLED is off.
    """
    now = now_utc()
    if not billing_enabled():
        logger.info("[BILLING] late fee sweep skipped. BILLING_ENABLED is off.")
        return {
            "day": business_date(now).isoformat(), "applied": 0, "skipped": True,
            "reason": "BILLING_ENABLED is off",
        }
    day = business_date(now).isoformat()
    jobs = await db.jobs.find({
        "status": "complete",
        "payment_mode": INVOICE_MODE,
    }, {"_id": 0}).to_list(2000)
    applied = []
    for job in jobs:
        updated = apply_late_fee(job, now)
        if not updated:
            continue
        result = await db.jobs.update_one(
            {"id": job["id"], "late_fee_applied_at": {"$exists": False}},
            {"$set": {
                "late_fee": updated["late_fee"],
                "late_fee_applied_at": updated["late_fee_applied_at"],
                "late_fee_reason": updated["late_fee_reason"],
            }},
        )
        if getattr(result, "modified_count", 1) == 0:
            continue
        event = {
            "id": gen_id(), "kind": "late_fee", "job_id": job["id"],
            "shop_id": job.get("shop_id"), "shop_name": job.get("shop_name"),
            "amount": updated["late_fee"], "applied_at": updated["late_fee_applied_at"],
            "reason": updated["late_fee_reason"],
        }
        await db.billing_events.insert_one(event.copy())
        applied.append(event)
        logger.info("[BILLING] $25 late fee on job %s (%s)", job["id"], job.get("shop_name"))
        shop = await db.shops.find_one({"id": job.get("shop_id")}) or {}
        note = (
            f"<p>A $25 late fee was added to the invoice for {job.get('shop_name')} "
            f"({job.get('calibration_label')}). It was unpaid 7 days after the job was completed.</p>"
        )
        await send_email(owner_notify_email(), f"Late fee — {job.get('shop_name')}", note, kind="late_fee")
        shop_email = shop.get("contact_email") or job.get("notification_email")
        if shop_email:
            await _send_booking_message({
                "to": shop_email,
                "subject": "A $25 late fee was added",
                "html": note,
                "kind": "late_fee_shop",
                "reply_to": owner_notify_email(),
            }, "shop")
        client = get_stripe()
        shop_user = await _billing_user_for(job.get("shop_id"))
        account = billing_view(shop, shop_user)
        if client and account.get("stripe_customer_id") and not job.get("stripe_late_fee_invoice_id"):
            try:
                created = await asyncio.to_thread(
                    create_late_fee_invoice, client,
                    customer_id=account["stripe_customer_id"], job=job,
                )
                await db.jobs.update_one({"id": job["id"]}, {"$set": {
                    "stripe_late_fee_invoice_id": created["stripe_invoice_id"],
                }})
            except Exception as exc:
                logger.error("[BILLING] late-fee invoice failed for %s: %s", job["id"], exc)
    logger.info("[BILLING] late fee sweep %s applied %s", day, len(applied))
    await db.billing_runs.update_one(
        {"_id": f"late-fee-{day}"},
        {"$set": {"day": day, "applied": len(applied), "at": iso(now)}},
        upsert=True,
    )
    return {"day": day, "applied": len(applied)}


async def _late_fee_loop():
    await asyncio.sleep(30)
    while True:
        try:
            await run_late_fee_sweep()
        except Exception:
            logger.exception("[BILLING] late fee sweep failed")
        await asyncio.sleep(60 * 60)


async def run_scheduled_replans(now: datetime | None = None) -> list:
    """Replan today from 5:00 AM and tomorrow from 5:00 PM, America/Phoenix.

    plan_is_stale makes each of those fire once. The same per-day lock a
    booking holds wraps the resequence.
    """
    now = now or now_utc()
    local = now.astimezone(BUSINESS_TZ)
    today = business_date(now)
    days = []
    if local.time() >= time(5, 0):
        days.append(today)
    if local.time() >= time(17, 0):
        days.append(today + timedelta(days=1))
    planned = []
    for day in days:
        jobs = await _load_day_jobs(day)
        if not jobs:
            continue
        await _resequence_day(day, jobs, now)
        planned.append(day.isoformat())
    return planned


async def _window_replan_loop():
    await asyncio.sleep(30)
    while True:
        try:
            await run_scheduled_replans()
        except Exception:
            logger.exception("[ROUTE] scheduled replan failed")
        await asyncio.sleep(60)


async def backfill_shop_cards() -> int:
    """Copy each billing user's card onto the shop once. Safe to run on every boot."""
    shops_col = getattr(db, "shops", None)
    if shops_col is None:
        return 0
    shops = await shops_col.find({}, {"_id": 0}).to_list(5000)
    updated = 0
    for shop in shops:
        if not shop.get("id"):
            continue
        user = await _billing_user_for(shop["id"])
        fields = shop_card_backfill(shop, user)
        if not fields:
            continue
        await shops_col.update_one({"id": shop["id"]}, {"$set": fields})
        updated += 1
    if updated:
        logger.info("[BILLING] copied the card onto %s shop(s).", updated)
    return updated


def _unique_string_index(collection: str, field: str) -> tuple:
    """One row per string value. Rows missing the field are not in the index.

    A partial filter keeps a blank or missing value from taking the single
    null slot, which would make the index fail on ordinary incomplete rows.
    """
    return (
        collection,
        [(field, 1)],
        {
            "name": f"{collection}_{field}_unique",
            "unique": True,
            "partialFilterExpression": {field: {"$type": "string"}},
        },
    )


def _query_index(collection: str, keys: list, name: str) -> tuple:
    """A normal index. Not partial: a partial index used for a sorted find can omit rows."""
    return (collection, keys, {"name": name})


# Identity fields that a double submit can duplicate, plus the lookups the
# board, the portal, and the scan reader do on every view. create_index is
# idempotent when the same spec is already there.
STARTUP_INDEXES = (
    _unique_string_index("jobs", "id"),
    _query_index("jobs", [("shop_id", 1), ("scheduled_start", 1)], "jobs_shop_day"),
    _query_index("jobs", [("scheduled_start", 1)], "jobs_scheduled_start"),
    _query_index("jobs", [("technician_id", 1), ("scheduled_start", 1)], "jobs_technician_day"),
    _unique_string_index("shops", "id"),
    _unique_string_index("shop_users", "id"),
    _unique_string_index("shop_users", "email"),
    _query_index("shop_users", [("shop_id", 1)], "shop_users_shop_id"),
    _unique_string_index("invites", "id"),
    _unique_string_index("invites", "token"),
    _unique_string_index("job_invoices", "job_id"),
    _unique_string_index("xero_invoices", "job_id"),
    _unique_string_index("vehicles", "id"),
    _unique_string_index("technicians", "id"),
    _unique_string_index("technicians", "email"),
    _unique_string_index("shop_requests", "id"),
    _unique_string_index("password_resets", "id"),
    _unique_string_index("password_resets", "token"),
    _unique_string_index("owner_action_tokens", "id"),
    _unique_string_index("new_booking_alerts", "id"),
    _query_index(
        "new_booking_alerts",
        [("owner_id", 1), ("seen_at", 1), ("created_at", -1)],
        "new_booking_alerts_unseen",
    ),
    _unique_string_index("documents", "id"),
    _query_index("documents", [("job_id", 1), ("uploaded_at", -1)], "documents_job_uploaded"),
    _unique_string_index("days_off", "key"),
)


async def ensure_indexes(database=None) -> list:
    """Create indexes. One that cannot be built is logged, and boot continues.

    Duplicate rows already in the database make a unique index fail. Those rows
    are left as they are. The exception text is not logged: it can contain an
    invite token, a reset token, or an email address.
    """
    database = db if database is None else database
    failed = []
    for collection_name, keys, options in STARTUP_INDEXES:
        label = options.get("name") or collection_name
        collection = getattr(database, collection_name, None)
        create = getattr(collection, "create_index", None)
        if not callable(create):
            failed.append(label)
            logger.error("[INDEX] %s was not created. %s has no create_index.", label, collection_name)
            continue
        try:
            await create(keys, **options)
        except Exception as exc:
            failed.append(label)
            logger.error(
                "[INDEX] %s was not created (%s, code %s). Existing rows were left in place.",
                label, type(exc).__name__, getattr(exc, "code", None),
            )
    if not failed:
        logger.info("[INDEX] %s indexes are in place.", len(STARTUP_INDEXES))
    return failed


@app.on_event("startup")
async def startup():
    security_self_check()
    await seed_data()
    await load_settings()
    try:
        await backfill_shop_cards()
    except Exception:
        logger.exception("[BILLING] card backfill failed")
    asyncio.create_task(_late_fee_loop())
    asyncio.create_task(_window_replan_loop())
    try:
        await ensure_indexes()
    except Exception:
        logger.error("[INDEX] startup indexes stopped early. Boot is continuing.")
    # Essentials rows live up to 7 days. Pro rows set expires_at two hours out and the
    # reader ignores them after that. Drop the old 2-day cached_at TTL if it is still there,
    # because it would delete a 7-day row early. A conflicting drop is not fatal.
    try:
        await db.drive_time_cache.drop_index("cached_at_1")
    except Exception:
        pass
    await db.drive_time_cache.create_index("expires_at", expireAfterSeconds=0)

class DayOffIn(BaseModel):
    start: str
    end: Optional[str] = None
    label: str = "Vacation"


class DayOffToggle(BaseModel):
    blocked: bool


def _owner_action_job(job: dict) -> dict:
    return {
        "id": job.get("id"),
        "shop_name": job.get("shop_name"),
        "when": job.get("scheduled_start"),
        "vehicle": _vehicle_line(job),
        "address": job.get("job_address"),
        "calibration": job.get("calibration_label"),
        "price": job.get("price"),
        "status": job.get("status"),
    }


async def _assess_saved_link(token: str):
    claims = token_claims(JWT_SECRET, token)
    record = None
    store = getattr(db, "owner_action_tokens", None)
    if claims and store is not None:
        record = await store.find_one({"id": claims["nonce"]}, {"_id": 0})
    decision = assess_owner_link(JWT_SECRET, token, record, now_utc())
    job = None
    if decision.get("ok"):
        job = await db.jobs.find_one({"id": decision["job_id"]}, {"_id": 0})
        if not job:
            decision = {"ok": False, "error": "This link is not valid.", "consumes": False}
    return decision, record, job


@api.get("/public/owner-action/{token}")
async def preview_owner_action(token: str):
    """Show the job. Does not approve, decline, or use up the link."""
    decision, _record, job = await _assess_saved_link(token)
    if not decision["ok"]:
        raise HTTPException(400, decision["error"])
    return {
        "action": decision["action"],
        "requires_confirm": True,
        "job": _owner_action_job(job),
    }


@api.post("/public/owner-action/{token}")
async def confirm_owner_action(token: str):
    """Use the link once. The shop is emailed when the job actually changes."""
    decision, record, job = await _assess_saved_link(token)
    if not decision["ok"]:
        raise HTTPException(400, decision["error"])
    used = mark_used(record, now_utc())
    store = db.owner_action_tokens
    claim = getattr(store, "find_one_and_update", None)
    if claim is not None:
        stored = await claim(
            {"id": record["id"], "used_at": None},
            {"$set": {"used_at": used["used_at"]}},
        )
        if not stored:
            raise HTTPException(400, "This link was already used.")
    else:
        await store.update_one({"id": record["id"]}, {"$set": {"used_at": used["used_at"]}})
    action = decision["action"]
    status = job.get("status")
    changed = False
    if action == "approve" and status == "requested":
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "status": "booked",
            "approved_at": used["used_at"],
            "approved_by": "owner-link",
            "approval_reason": None,
            "declined_at": None,
            "updated_at": used["used_at"],
        }})
        changed = True
        message = "Approved. The shop will get an email."
    elif action == "approve":
        message = "This job is already confirmed." if status == "booked" else "This job can no longer be approved."
    elif action == "decline" and status in ("requested", "booked"):
        await db.jobs.update_one({"id": job["id"]}, {"$set": {
            "status": "declined",
            "declined_at": used["used_at"],
            "approved_at": None,
            "approved_by": None,
            "updated_at": used["used_at"],
        }})
        changed = True
        message = "Declined. The time is free."
        await dismiss_new_booking_alert(job["id"])
    else:
        message = "This job can no longer be declined."
    fresh = await db.jobs.find_one({"id": job["id"]}, {"_id": 0})
    if changed:
        await notify_booking_approval(fresh, "approved" if action == "approve" else "declined")
    return {"ok": True, "message": message, "job": _owner_action_job(fresh or job)}


def _day_off_public(row: dict) -> dict:
    return {key: row.get(key) for key in ("key", "label", "kind", "blocked", "start", "end")}


@api.get("/days-off")
async def get_days_off(tech=Depends(require_owner)):
    """Holidays, custom days off, and jobs already sitting on a closed day."""
    await ensure_holidays()
    records = sorted(await load_days_off(), key=lambda row: (row.get("start") or "", row.get("label") or ""))
    conflicts = []
    jobs_store = getattr(db, "jobs", None)
    if jobs_store is not None:
        try:
            rows = await jobs_store.find({"day_off_conflict": True}, {"_id": 0}).to_list(200)
        except Exception:
            rows = []
        for job in rows:
            if job.get("status") in ("cancelled", "declined", "complete"):
                continue
            conflicts.append({
                "id": job.get("id"),
                "shop_name": job.get("shop_name"),
                "when": job.get("scheduled_start"),
                "vehicle": _vehicle_line(job),
                "address": job.get("job_address"),
                "status": job.get("status"),
                "label": job.get("day_off_label"),
            })
    return {"days": [_day_off_public(row) for row in records], "conflicts": conflicts}


@api.put("/days-off/{key}")
async def toggle_day_off(key: str, body: DayOffToggle, tech=Depends(require_owner)):
    await ensure_holidays()
    store = getattr(db, "days_off", None)
    if store is None:
        raise HTTPException(400, "Days off are not available.")
    row = await store.find_one({"key": key}, {"_id": 0})
    if not row:
        raise HTTPException(404, "That day is not on the list.")
    was_blocked = bool(row.get("blocked", True))
    await store.update_one({"key": key}, {"$set": {"blocked": body.blocked}})
    fresh = await store.find_one({"key": key}, {"_id": 0}) or {**row, "blocked": body.blocked}
    span = _dates_between(date.fromisoformat(fresh["start"]), date.fromisoformat(fresh.get("end") or fresh["start"]))
    if body.blocked and not was_blocked:
        await flag_jobs_on_dates(span, fresh.get("label") or "a day off")
    if not body.blocked and was_blocked:
        await clear_day_off_flags(span)
    return _day_off_public(fresh)


@api.post("/days-off")
async def add_day_off(body: DayOffIn, tech=Depends(require_owner)):
    try:
        start, end = parse_range(body.start, body.end)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    label = (body.label or "").strip() or "Vacation"
    row = {
        "key": "custom-" + secrets.token_hex(6),
        "label": label,
        "kind": "custom",
        "blocked": True,
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    store = getattr(db, "days_off", None)
    if store is None:
        raise HTTPException(400, "Days off are not available.")
    await store.insert_one(dict(row))
    await flag_jobs_on_dates(_dates_between(start, end), label)
    return row


@api.delete("/days-off/{key}")
async def delete_day_off(key: str, tech=Depends(require_owner)):
    store = getattr(db, "days_off", None)
    if store is None:
        raise HTTPException(400, "Days off are not available.")
    row = await store.find_one({"key": key}, {"_id": 0})
    if not row:
        raise HTTPException(404, "That day is not on the list.")
    if row.get("kind") == "holiday":
        raise HTTPException(400, "Holidays stay on the list. Turn the day off if you are working.")
    if hasattr(store, "delete_one"):
        await store.delete_one({"key": key})
    else:
        await store.update_one({"key": key}, {"$set": {"blocked": False}})
    span = _dates_between(date.fromisoformat(row["start"]), date.fromisoformat(row.get("end") or row["start"]))
    await clear_day_off_flags(span)
    return {"deleted": key}


def _pin_row_shop(shop: dict) -> dict:
    return {
        "id": shop.get("id"),
        "name": shop.get("name"),
        "address": shop.get("address"),
        "lat": shop.get("lat"),
        "lng": shop.get("lng"),
    }


def _pin_row_job(job: dict) -> dict:
    return {
        "id": job.get("id"),
        "shop_name": job.get("shop_name"),
        "address": job.get("job_address"),
        "when": job.get("scheduled_start"),
        "vehicle": _vehicle_line(job),
        "status": job.get("status"),
        "lat": job.get("job_lat"),
        "lng": job.get("job_lng"),
    }


class PinRecheckIn(BaseModel):
    kind: Literal["shop", "job"]
    id: str


@api.post("/address-pins/recheck")
async def recheck_address_pin(body: PinRecheckIn, tech=Depends(require_owner)):
    """Look the saved address up again. A guess is not written back."""
    if body.kind == "shop":
        shop = await db.shops.find_one({"id": body.id})
        if not shop:
            raise HTTPException(404, "Shop not found")
        address = shop.get("address") or ""
        try:
            geo = await geocode_address(address)
        except AddressNotFound as exc:
            raise HTTPException(400, str(exc))
        _refuse_unusable_pin(geo)
        zone = detect_zone(geo["lng"]) if geo.get("in_metro") else shop.get("zone")
        await db.shops.update_one({"id": shop["id"]}, {"$set": {
            "lat": geo["lat"], "lng": geo["lng"], "zone": zone,
            "geocode_source": "google", "updated_at": iso(now_utc()),
        }})
        return {"ok": True, "formatted_address": geo.get("formatted_address")}
    job = await db.jobs.find_one({"id": body.id})
    if not job:
        raise HTTPException(404, "Job not found")
    address = job.get("job_address") or ""
    try:
        geo = await geocode_address(address)
    except AddressNotFound as exc:
        raise HTTPException(400, str(exc))
    _refuse_unusable_pin(geo)
    zone = detect_zone(geo["lng"]) if geo.get("in_metro") else job.get("zone")
    await db.jobs.update_one({"id": job["id"]}, {"$set": {
        "job_lat": geo["lat"], "job_lng": geo["lng"], "zone": zone,
        "geocode_source": "google", "updated_at": iso(now_utc()),
    }})
    return {"ok": True, "formatted_address": geo.get("formatted_address")}


@api.get("/address-pins")
async def list_address_pins(tech=Depends(require_owner)):
    """Shops and jobs whose saved coordinates came from a fallback guess."""
    shops = await db.shops.find({}, {"_id": 0}).to_list(5000)
    jobs = await db.jobs.find({}, {"_id": 0}).to_list(20000)
    bad_shops = []
    for shop in shops:
        mock = mock_geocode(shop.get("address") or "")
        if came_from_fallback(shop.get("geocode_source"), shop.get("lat"), shop.get("lng"), mock["lat"], mock["lng"]):
            bad_shops.append(_pin_row_shop(shop))
    bad_jobs = []
    for job in jobs:
        if job.get("status") in ("cancelled", "declined"):
            continue
        mock = mock_geocode(job.get("job_address") or "")
        if came_from_fallback(job.get("geocode_source"), job.get("job_lat"), job.get("job_lng"), mock["lat"], mock["lng"]):
            bad_jobs.append(_pin_row_job(job))
    return {"shops": bad_shops, "jobs": bad_jobs}


HEALTH_PING_TIMEOUT_SECONDS = 2.5
_ALERT_TASKS = set()
_health_client = None


def _database_health_client():
    """Separate client so a dead database fails in a couple of seconds.

    The main client keeps its normal server-selection timeout. A health ping
    on that client would sit there until the driver gave up.
    """
    global _health_client
    if _health_client is None:
        timeout_ms = 2000
        _health_client = AsyncIOMotorClient(
            mongo_url,
            serverSelectionTimeoutMS=timeout_ms,
            connectTimeoutMS=timeout_ms,
            socketTimeoutMS=timeout_ms,
        )
    return _health_client


async def ping_database():
    """One cheap round trip. The health check is the only caller."""
    return await _database_health_client().admin.command("ping")


def schedule_error_alert(payload) -> None:
    """Send after the response. A failure here must not change the response."""
    if not payload:
        return

    async def _run():
        try:
            await asyncio.wait_for(
                send_email(
                    payload["to"],
                    payload["subject"],
                    payload["html"],
                    kind=payload.get("kind") or "error_alert",
                ),
                timeout=8,
            )
        except Exception:
            logger.error("error alert was not sent")

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _ALERT_TASKS.add(task)
        task.add_done_callback(_ALERT_TASKS.discard)
    except Exception:
        logger.error("error alert was not scheduled")


def _alert_route(request: Request) -> str:
    route = request.scope.get("route")
    return str(getattr(route, "path", None) or request.url.path)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """500s email the owner. HTTP errors keep their own handlers."""
    method = request.method
    path = _alert_route(request)
    logger.error("unhandled %s %s %s", method, path, type(exc).__name__)
    try:
        trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        schedule_error_alert(prepare_server_alert(
            method=method, path=path, exc=exc, traceback_text=trace,
        ))
    except Exception:
        logger.error("error alert was not scheduled")
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


@api.post("/client-errors")
async def report_client_error(request: Request):
    """Browser crash report. No login. Small body, and a per-IP cap."""
    declared = request.headers.get("content-length")
    if declared:
        try:
            too_big = int(declared) > CLIENT_ERROR_MAX_BYTES
        except ValueError:
            too_big = True
        if too_big:
            return JSONResponse(status_code=413, content={"ok": False})
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > CLIENT_ERROR_MAX_BYTES:
            return JSONResponse(status_code=413, content={"ok": False})
        chunks.append(chunk)
    raw = b"".join(chunks)
    ip = _client_ip(request) or "unknown"
    if rate_limit_exceeded(
        f"client-error:ip:{ip}",
        limit=CLIENT_ERROR_IP_LIMIT,
        window_seconds=CLIENT_ERROR_WINDOW_SECONDS,
    ):
        return JSONResponse(status_code=429, content={"ok": False})
    try:
        payload = prepare_client_report(raw)
    except ValueError:
        return JSONResponse(status_code=400, content={"ok": False})
    try:
        schedule_error_alert(payload)
    except Exception:
        logger.error("error alert was not scheduled")
    return {"ok": True}


@api.get("/health")
async def health():
    """Unauthenticated readiness probe. 503 when Mongo does not answer."""
    try:
        await asyncio.wait_for(ping_database(), timeout=HEALTH_PING_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("health check failed: database unreachable")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


# Include router
if GROWTH_MODULE_ENABLED:
    from growth.routes import build_growth_router
    api.include_router(build_growth_router(
        db=db, require_owner=require_owner, mock_send_sms=mock_send_sms, send_email=send_email,
        deliver_shop_email=deliver_shop_email,
    ))
if ASSIST_MODULE_ENABLED:
    from assist.routes import build_assist_router
    api.include_router(build_assist_router(db=db, require_owner=require_owner))
    logger.info("[ASSIST] Module 8 Admin Assist Engine enabled (model via GOOGLE_API_KEY)")
app.include_router(api)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=cors_allow_origins(),
    allow_methods=["*"],
    allow_headers=["*"],
)
class _PrivateNoStore:
    """Do not let a browser or CDN store /api responses.

    Safari reuses a GET that has no Cache-Control. The owner then keeps the
    previous Xero connection and the previous draft badge until a full reload.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not str(scope.get("path") or "").startswith("/api"):
            await self.app(scope, receive, send)
            return

        async def send_private(message):
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in (message.get("headers") or [])
                    if key.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"private, no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_private)


# Outermost: production (and ENABLE_API_DOCS=false) never serves /docs, /redoc, or /openapi.json.
app.add_middleware(_DocsGuard)
app.add_middleware(_PrivateNoStore)

@app.on_event("shutdown")
async def shutdown():
    client.close()
    if _health_client is not None:
        _health_client.close()
